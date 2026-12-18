# -*- coding: utf-8 -*-
from __future__ import annotations

import collections
import json
import tempfile
from pathlib import Path

from engines import domain_hierarchy, mentions_link
from store import bulk_csv, identifiers as ididx, path_index, pkns, validity
from store.embedded_schema import wiki_pairs_open
from store.querybase import DOC_MIRROR_PREFIX, _props_to_obj

from . import edge_routing, fragment, node_schema, revstamp, role_contract, type_activation, type_cache

_node_tables = (
    ("Concept", "concept_id", "concept"),
    ("Record", "record_id", "record"),
    ("Episode", "episode_id", "episode"),
    ("Decision", "decision_id", "decision"),
    ("Bridge", "bridge_id", "bridge"),
    ("Entity", "entity_id", "entity"),
)
_label_pk = {lbl: pk for lbl, pk, _ in _node_tables}
_derived_labels = frozenset({"Concept", "Record", "Decision"})
_semantic_rel = {
    "relates_to": "RELATED_TO",
    "derives_from": "DERIVES_FROM",
    "inherits_from": "INHERITS_FROM",
    "prerequisite_of": "PREREQUISITE_OF",
    "returns_to": "RETURNS_TO",
}
_default_patch_chunk = 2500


def _label_of(ntype: str) -> tuple[str, str, bool]:
    if fragment._is_open(ntype):
        return "Entity", "entity_id", True
    lbl, pk = node_schema.NODE_MAP[ntype]
    return lbl, pk, False


def _existing_state(store, owner: str) -> tuple[dict[str, set[str]], dict[str, str], bool, set[str], set[tuple[str, str]], set[str]]:
    existing_by_label: dict[str, set[str]] = {}
    existing_types: dict[str, str] = {}
    owner_has_nodes = False
    prefix = f"{owner}{pkns.SEP}"
    for label, pk, kind in _node_tables:
        if label == "Entity":
            rows = store.run(
                f"MATCH (n:{label}) RETURN n.{pk} AS id, n.owner_id AS o, n.type AS t",
                raw=True,
            ) or []
            ids: set[str] = set()
            for r in rows:
                raw_id = str(r.get("id") or "")
                if not raw_id:
                    continue
                ids.add(raw_id)
                row_owner = str(r.get("o") or "")
                mine = raw_id.startswith(prefix) if pkns.enabled() else (row_owner == owner)
                if mine:
                    owner_has_nodes = True
                    existing_types[pkns.strip(raw_id)] = str(r.get("t") or "entity")
            existing_by_label[label] = ids
        else:
            rows = store.run(
                f"MATCH (n:{label}) RETURN n.{pk} AS id, n.owner_id AS o",
                raw=True,
            ) or []
            ids = set()
            for r in rows:
                raw_id = str(r.get("id") or "")
                if not raw_id:
                    continue
                ids.add(raw_id)
                row_owner = str(r.get("o") or "")
                mine = raw_id.startswith(prefix) if pkns.enabled() else (row_owner == owner)
                if mine:
                    owner_has_nodes = True
                    existing_types[pkns.strip(raw_id)] = kind
            existing_by_label[label] = ids
    dom_rows = store.run("MATCH (d:Domain) RETURN d.name AS n") or []
    existing_domains = {str(r["n"]) for r in dom_rows if r.get("n")}
    po_rows = store.run("MATCH (a:Domain)-[:PARENT_OF]->(b:Domain) RETURN a.name AS a, b.name AS b") or []
    existing_parent_of = {(str(r["a"]), str(r["b"])) for r in po_rows if r.get("a") and r.get("b")}
    id_rows = store.run("MATCH (i:_IdentifierIndex) WHERE i.owner_id = $o RETURN i.entry_id AS id", {"o": owner}) or []
    existing_idents = {str(r["id"]) for r in id_rows if r.get("id")}
    return existing_by_label, existing_types, owner_has_nodes, existing_domains, existing_parent_of, existing_idents


def _domain_prefixes(dom: str) -> list[str]:
    norm = domain_hierarchy.normalize(dom)
    if not norm:
        return []
    parts = [p for p in norm.split("/") if p]
    return ["/".join(parts[:i + 1]) for i in range(len(parts))]


def _merge_in_memory(prev: dict, incoming: dict) -> dict:
    merged = dict(prev)
    for k, v in incoming.items():
        if v is None:
            continue
        if k == "props" and isinstance(prev.get("props"), dict) and isinstance(v, dict):
            merged["props"] = {**prev["props"], **v}
        else:
            merged[k] = v
    return merged


def _plan_new_row(
    store,
    node: dict,
    owner: str,
    *,
    owner_explicit: bool,
    theme_id: str,
    theme_explicit: bool,
    default_day: str,
    now_hlc: str,
    next_seq,
    warnings: list[str],
) -> tuple[str, str, str, str, dict, dict] | None:
    node = fragment._with_type(node)
    ntype = (node.get("type") or "").strip()
    nid = (node.get("id") or "").strip()
    skip = fragment._screen_node(node)
    if skip:
        warnings.append(skip)
        return None
    label, pk, is_entity = _label_of(ntype)
    fragment._warn_unkept_fields(node, label, nid, warnings)
    owner_scoped = label in node_schema.OWNER_SCOPED_LABELS
    key = pkns.key(owner, nid) if owner_scoped else nid
    if is_entity:
        plan, pwarns = fragment._plan_entity(
            node, ntype, nid, owner, {},
            matched=False, owner_explicit=owner_explicit,
            theme_id=theme_id, theme_explicit=theme_explicit,
            now=now_hlc,
        )
    else:
        plan, pwarns = fragment._plan_authored(
            store, node, label, ntype, nid, owner, {},
            matched=False, owner_explicit=owner_explicit,
            default_day=default_day, now=now_hlc,
        )
    warnings.extend(pwarns)
    params = dict(plan)
    sets = [f"n.{c} = ${c}" for c in params]
    tracked = revstamp.tracked_fields(label)
    if tracked:
        params["updated_at"] = now_hlc
        params["rev"] = 1
        params["sync_seq"] = next_seq()
    fragment._validity_columns(label, sets, params)
    for vcol in ("valid_from_date", "valid_until_date"):
        if vcol in params and params[vcol] == "":
            params[vcol] = None
    row: dict = {pk: key, **params}
    if label == "Episode":
        row.setdefault("pinned", False)
        row.setdefault("access_count", 0)
    return label, nid, ntype, key, row, plan


def _route_new_edge(
    e: dict,
    *,
    owner: str,
    src_type: str,
    dst_type: str,
    now_hlc: str,
    keep_origin: bool,
    wiki: bool,
    seen_edges: set[tuple],
    rel_buckets: dict[tuple[str, str, str], list[dict]],
    warnings: list[str],
) -> bool:
    if pkns.has_sep(e):
        warnings.append(
            f"edge contains U+001F (reserved for PK namespacing) — skipped ({e.get('from')}→{e.get('to')})")
        return False
    etype = str(e.get("type") or "").strip()
    src = str(e.get("from") or "").strip()
    dst = str(e.get("to") or "").strip()
    if not etype or not src or not dst:
        return False
    route = edge_routing.edge_route(src_type, dst_type, etype, wiki=wiki)
    if isinstance(route, edge_routing.EdgeRefusal):
        return False
    sl, _, _ = _label_of(src_type)
    dl, _, _ = _label_of(dst_type)
    ksrc = pkns.key(owner, src) if sl in node_schema.OWNER_SCOPED_LABELS else src
    kdst = pkns.key(owner, dst) if dl in node_schema.OWNER_SCOPED_LABELS else dst
    raw_ev = e.get("evidence")
    ev = str(raw_ev) if raw_ev is not None else None
    conf: float | None = None
    if e.get("confidence") is not None:
        try:
            conf = float(e["confidence"])
        except (TypeError, ValueError):
            warnings.append(f"edge confidence not a number — ignored ({src}→{dst})")
            conf = None
    ecreated = str(e.get("created") or "") or now_hlc
    raw_origin = e.get("origin")
    eff_origin = raw_origin if (keep_origin and isinstance(raw_origin, str)) else None

    if route.route == edge_routing.TYPED:
        ekey = ("TYPED", sl, ksrc, dl, kdst, etype)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        p_raw = e.get("props")
        p_s = json.dumps(p_raw, ensure_ascii=False, sort_keys=True) if isinstance(p_raw, dict) and p_raw else ""
        rel_buckets[("TYPED", sl, dl)].append({
            "from": ksrc, "to": kdst, "type": etype, "evidence": ev,
            "confidence": conf, "props": p_s, "created": ecreated, "origin": eff_origin,
        })
        return True

    if route.route == edge_routing.ABOUT:
        ekey = ("ABOUT", sl, ksrc, dl, kdst)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[("ABOUT", sl, dl)].append({
            "from": ksrc, "to": kdst, "evidence": ev, "confidence": conf,
            "created": ecreated, "origin": eff_origin,
        })
        return True

    if route.route == edge_routing.CONNECTS:
        role = str(e.get("role") or "").strip() or None
        ekey = ("CONNECTS", sl, ksrc, dl, kdst, role)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[("CONNECTS", sl, dl)].append({
            "from": ksrc, "to": kdst, "role": role, "created": ecreated,
        })
        return True

    if route.route == edge_routing.SUPERSEDES:
        if (src == dst
                or (src_type == "concept" and not (src.startswith(DOC_MIRROR_PREFIX)
                                                   and dst.startswith(DOC_MIRROR_PREFIX)))
                or not isinstance(raw_ev, str) or not raw_ev.strip()):
            return False
        ekey = ("SUPERSEDES", sl, ksrc, dl, kdst)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[("SUPERSEDES", sl, dl)].append({
            "from": ksrc, "to": kdst, "evidence": ev, "confidence": conf,
            "created": ecreated, "origin": eff_origin,
        })
        return True

    if route.route == edge_routing.RECORD_RELATION:
        if src == dst or not isinstance(raw_ev, str) or not raw_ev.strip():
            return False
        rname = _semantic_rel.get(etype)
        if not rname:
            return False
        if rname == "RELATED_TO":
            a_k, b_k = (ksrc, kdst) if ksrc <= kdst else (kdst, ksrc)
            ekey = (rname, sl, a_k, dl, b_k)
        else:
            ekey = (rname, sl, ksrc, dl, kdst)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[(rname, sl, dl)].append({
            "from": ksrc, "to": kdst, "evidence": ev, "confidence": conf,
            "created": ecreated, "origin": eff_origin,
        })
        return True

    if route.route == edge_routing.SEMANTIC:
        if etype == edge_routing.RETURNS_TO_EDGE:
            if (src == dst
                    or not role_contract.is_role_id(src)
                    or not role_contract.is_role_id(dst)
                    or not isinstance(raw_ev, str) or not raw_ev.strip()):
                return False
        rname = _semantic_rel.get(etype)
        if not rname:
            return False
        if rname == "RELATED_TO":
            a_k, b_k = (ksrc, kdst) if ksrc <= kdst else (kdst, ksrc)
            ekey = (rname, sl, a_k, dl, b_k)
        else:
            ekey = (rname, sl, ksrc, dl, kdst)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[(rname, sl, dl)].append({
            "from": ksrc, "to": kdst, "evidence": ev, "confidence": conf,
            "created": ecreated, "origin": eff_origin,
        })
        return True

    if route.route == edge_routing.RECORD:
        ekey = ("ATTACHES_TO", "Record", ksrc, dl, kdst, etype)
        if ekey in seen_edges:
            return False
        seen_edges.add(ekey)
        rel_buckets[("ATTACHES_TO", "Record", dl)].append({
            "from": ksrc, "to": kdst, "type": etype, "evidence": ev,
            "confidence": conf, "created": ecreated, "origin": eff_origin,
        })
        return True

    return False


def compute_links_indexed(chunks: list[dict], targets: list[dict]) -> list[dict]:
    prepped: list[dict] = []
    by_token: dict[str, list[int]] = collections.defaultdict(list)
    by_base: dict[str, list[int]] = collections.defaultdict(list)
    by_stem: dict[str, list[int]] = collections.defaultdict(list)
    phrase_only: list[int] = []

    for c in targets:
        cid = c.get("concept_id")
        if not cid:
            continue
        title = c.get("title") or ""
        title_toks = mentions_link.tokens(title)[:mentions_link.MAX_TITLE_TOKENS]
        guarded, phrase = mentions_link._title_phrase(title)
        tset = set(title_toks)
        has_title = (phrase is not None) if guarded else bool(title_toks)
        base = mentions_link._basename(c.get("source_file") or "")
        stem = (c.get("stem") or "").lower().strip()
        idx = len(prepped)
        prepped.append({
            "id": cid,
            "base": base,
            "title_toks": tset,
            "has_title": has_title,
            "phrase": phrase,
            "stem": stem,
        })
        if has_title:
            if tset:
                anchor = max(tset, key=len)
                by_token[anchor].append(idx)
            elif phrase is not None:
                phrase_only.append(idx)
        if base:
            by_base[base].append(idx)
        if stem and len(stem) >= 2:
            by_stem[stem].append(idx)

    out: list[dict] = []
    if not prepped:
        return out

    for ch in chunks:
        chid = ch.get("chunk_id")
        if not chid:
            continue
        ch_base = mentions_link._basename(ch.get("source_file") or "")
        text = ch.get("text") or ""
        toks = mentions_link._ChunkTokens(text)
        positions = toks.positions
        ch_tokset = toks.tokset

        cand_idxs: set[int] = set(phrase_only)
        for tok in ch_tokset:
            if tok in by_token:
                cand_idxs.update(by_token[tok])
            if tok in by_stem:
                cand_idxs.update(by_stem[tok])
        if ch_base and ch_base in by_base:
            cand_idxs.update(by_base[ch_base])

        for idx in cand_idxs:
            c = prepped[idx]
            method = None
            if (c["has_title"] and c["title_toks"] <= ch_tokset
                    and mentions_link._within_window(positions, c["title_toks"])
                    and (c["phrase"] is None or c["phrase"].search(toks.low()))):
                method = "title"
            elif ch_base and c["base"] and ch_base == c["base"]:
                method = "source"
            elif c["stem"] and len(c["stem"]) >= 2 and c["stem"] in ch_tokset:
                method = "stem"
            if method:
                out.append({"chunk_id": chid, "concept_id": c["id"], "method": method})

    out.sort(key=lambda r: (r["chunk_id"], r["concept_id"]))
    return out


def bulk_relink(store, *, owner: str, include_entities: bool = False) -> dict:
    if not bulk_csv.supports_bulk_csv(store):
        return mentions_link.relink_all(store, owner=owner)

    existing_body: set[tuple[str, str, str]] = set()
    for lbl, pk in (("Concept", "concept_id"), ("Decision", "decision_id"), ("Entity", "entity_id")):
        try:
            rows = store.run(
                f"MATCH (c:Chunk)-[m:MENTIONS]->(t:{lbl}) WHERE c.owner_id = $o AND m.method = 'body' "
                f"RETURN c.chunk_id AS cid, t.{pk} AS tid",
                {"o": owner},
                raw=True,
            ) or []
        except Exception:
            rows = []
        for r in rows:
            existing_body.add((lbl, str(r["cid"]), str(r["tid"])))

    where = "WHERE c.owner_id = $o AND (m.method IS NULL OR m.method <> 'body') "
    store.run("MATCH (c:Chunk)-[m:MENTIONS]->() " + where + "DELETE m", {"o": owner})

    chunks = mentions_link._fetch_chunks(store, owner)
    targets = mentions_link.fetch_concepts(store, owner)
    label_of = {c["concept_id"]: (c.get("label") or "Concept") for c in targets}

    links = compute_links_indexed(chunks, targets)
    buckets: dict[str, list[dict]] = collections.defaultdict(list)
    by_method: dict[str, int] = collections.Counter()
    for lk in links:
        lbl = label_of.get(lk["concept_id"], "Concept")
        src_k = pkns.key(owner, lk["chunk_id"])
        dst_k = pkns.key(owner, lk["concept_id"])
        if (lbl, src_k, dst_k) in existing_body:
            continue
        buckets[lbl].append({"from": src_k, "to": dst_k, "method": lk["method"]})
        by_method[lk["method"]] += 1

    entity_links = 0
    entity_count = 0
    if include_entities:
        erows = store.run(
            "MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.entity_id AS concept_id, e.title AS title",
            {"o": owner},
        ) or []
        etargets = [{"concept_id": r["concept_id"], "title": r.get("title") or "",
                     "stem": "", "source_file": "", "label": "Entity"}
                    for r in erows if r.get("concept_id")]
        entity_count = len(etargets)
        elinks = compute_links_indexed(chunks, etargets)
        for lk in elinks:
            src_k = pkns.key(owner, lk["chunk_id"])
            dst_k = pkns.key(owner, lk["concept_id"])
            if ("Entity", src_k, dst_k) in existing_body:
                continue
            buckets["Entity"].append({"from": src_k, "to": dst_k, "method": lk["method"]})
            entity_links += 1

    total_written = 0
    with tempfile.TemporaryDirectory(prefix="vinc_bulk_relink_") as td:
        td_path = Path(td)
        for dst_lbl, rows in sorted(buckets.items()):
            if not rows:
                continue
            rep = bulk_csv.copy_rels(
                store, "MENTIONS", "Chunk", dst_lbl, rows,
                ensure_pair=(dst_lbl == "Entity"),
                tmp_dir=td_path,
            )
            total_written += rep["rows"]

    return {
        "owner": owner,
        "chunks": len(chunks),
        "concepts": len(targets),
        "links": total_written - entity_links,
        "entity_targets": entity_count,
        "entity_links": entity_links,
        "by_method": dict(by_method),
    }


def bulk_import_fragment(
    frag: dict,
    *,
    store,
    owner: str | None = None,
    strict_empty: bool = False,
    relink: bool = False,
    relink_entities: bool = False,
    compile_tbox: bool = True,
    patch_chunk_size: int = _default_patch_chunk,
    origin: str = "bulk_import",
    keep_origin: bool = False,
    authored: bool = False,
) -> dict:
    eff_owner = owner or fragment.DEFAULT_OWNER
    owner_explicit = owner is not None
    if not bulk_csv.supports_bulk_csv(store):
        if strict_empty:
            raise RuntimeError("store backend does not support bulk CSV COPY FROM")
        fb_frag = {**frag, **({"owner": owner} if owner is not None else {})}
        res = fragment.merge_fragment(fb_frag, store=store, arrival=origin, keep_origin=keep_origin, authored=authored)
        if relink:
            res["relink"] = mentions_link.relink_all(store, owner=eff_owner)
        if compile_tbox:
            type_cache.taxonomy(store, eff_owner)
        return res

    raw_nodes = list(frag.get("nodes") or [])
    raw_edges = list(frag.get("edges") or [])
    theme_id = (frag.get("theme_id") or "").strip() if frag else ""
    theme_explicit = bool(theme_id)
    warnings: list[str] = []

    existing_by_label, existing_types, owner_has_nodes, existing_domains, existing_parent_of, existing_idents = (
        _existing_state(store, eff_owner)
    )
    if strict_empty and owner_has_nodes:
        raise ValueError(f"bulk import strict_empty refused: space {eff_owner!r} is not empty")

    all_nodes, act_notes, _ = type_activation.activate(
        store, raw_nodes, raw_edges, owner=eff_owner, path=origin,
    )
    warnings.extend(act_notes)

    dedup_nodes: dict[tuple[str, str], dict] = {}
    conflict_nodes: list[dict] = []
    conflict_ids: set[str] = set()
    explicit_domains: set[str] = set()
    for raw_n in all_nodes:
        if not isinstance(raw_n, dict):
            continue
        norm_n = fragment._with_type(raw_n)
        nid = (norm_n.get("id") or "").strip()
        ntype = (norm_n.get("type") or "").strip()
        if not nid or not ntype:
            skip = fragment._screen_node(norm_n)
            if skip:
                warnings.append(skip)
            continue
        if fragment.prefix_mismatch(ntype, nid):
            skip = fragment._screen_node(norm_n)
            if skip:
                warnings.append(skip)
            continue
        label, _, _ = _label_of(ntype)
        if label == "Domain":
            skip = fragment._screen_node(norm_n)
            if skip:
                warnings.append(skip)
                continue
            explicit_domains.add(nid)
            continue
        key = pkns.key(eff_owner, nid) if label in node_schema.OWNER_SCOPED_LABELS else nid
        if key in existing_by_label.get(label, set()) or nid in conflict_ids:
            conflict_ids.add(nid)
            conflict_nodes.append(raw_n)
            continue
        dkey = (label, nid)
        if dkey in dedup_nodes:
            dedup_nodes[dkey] = _merge_in_memory(dedup_nodes[dkey], norm_n)
        else:
            dedup_nodes[dkey] = dict(norm_n)

    now_hlc = revstamp.hlc_now(store)
    seq_key = f"seq:{eff_owner or 'user:local'}"
    seq_state = [int(revstamp.meta_get(store, seq_key, "0"))]
    seq_initial = seq_state[0]

    def _alloc_seq() -> int:
        seq_state[0] += 1
        return seq_state[0]

    default_day = fragment._kind_default_day(authored=authored, owner=eff_owner)
    by_label_rows: dict[str, list[dict]] = collections.defaultdict(list)
    new_types: dict[str, str] = {}
    new_keys_by_label: dict[str, list[tuple[str, str, dict]]] = collections.defaultdict(list)
    new_domains: set[str] = set()
    new_parent_of: set[tuple[str, str]] = set()
    in_domain_by_label: dict[str, list[dict]] = collections.defaultdict(list)
    ident_rows: dict[str, dict] = {}

    for raw_dom in sorted(explicit_domains):
        if raw_dom not in existing_domains:
            new_domains.add(raw_dom)

    for (_, _), node in dedup_nodes.items():
        planned = _plan_new_row(
            store, node, eff_owner,
            owner_explicit=owner_explicit,
            theme_id=theme_id,
            theme_explicit=theme_explicit,
            default_day=default_day,
            now_hlc=now_hlc,
            next_seq=_alloc_seq,
            warnings=warnings,
        )
        if planned is None:
            continue
        label, nid, ntype, key, row, plan = planned
        by_label_rows[label].append(row)
        new_types[nid] = ntype
        new_keys_by_label[label].append((nid, key, plan))

        dom = row.get("domain")
        if dom and label in domain_hierarchy.DOMAIN_LABELS:
            chain = _domain_prefixes(dom)
            for d in chain:
                if d not in existing_domains:
                    new_domains.add(d)
            for a, b in zip(chain, chain[1:]):
                if (a, b) not in existing_parent_of:
                    new_parent_of.add((a, b))
            if chain:
                in_domain_by_label[label].append({"from": key, "to": chain[-1]})

        if label != "Domain" and not nid.startswith(DOC_MIRROR_PREFIX):
            kind_tag = "entity" if label == "Entity" else label.lower()
            entries = ididx.build_node_entries(
                eff_owner, kind_tag, nid,
                title=str(row.get("title") or ""),
                props=row.get("props"),
                one_liner=str(row.get("one_liner") or ""),
                summary=str(row.get("summary") or ""),
            )
            for ent in entries:
                eid = ent["eid"]
                if eid not in existing_idents and eid not in ident_rows:
                    ident_rows[eid] = {
                        "entry_id": eid,
                        "owner_id": ent["o"],
                        "term": ent["term"],
                        "kind": ent["kind"],
                        "target_id": ent["tid"],
                        "chunk_id": ent["cid"],
                        "field": ent["field"],
                        "count": int(ent["cnt"]),
                    }

    if seq_state[0] != seq_initial:
        revstamp.meta_set(store, seq_key, seq_state[0])

    rel_buckets: dict[tuple[str, str, str], list[dict]] = collections.defaultdict(list)
    seen_edges: set[tuple] = set()
    conflict_edges: list[dict] = []
    edges_created = 0
    wiki = wiki_pairs_open(eff_owner)

    for e in raw_edges:
        if not isinstance(e, dict):
            continue
        src = str(e.get("from") or "").strip()
        dst = str(e.get("to") or "").strip()
        if not src or not dst:
            continue
        if src in conflict_ids or dst in conflict_ids or src in existing_types or dst in existing_types:
            conflict_edges.append(e)
            continue
        st_type = new_types.get(src)
        dt_type = new_types.get(dst)
        if not st_type or not dt_type:
            continue
        if _route_new_edge(
            e,
            owner=eff_owner,
            src_type=st_type,
            dst_type=dt_type,
            now_hlc=now_hlc,
            keep_origin=keep_origin,
            wiki=wiki,
            seen_edges=seen_edges,
            rel_buckets=rel_buckets,
            warnings=warnings,
        ):
            edges_created += 1

    created_count = 0
    patched_fields = 0
    with tempfile.TemporaryDirectory(prefix="vinc_bulk_import_") as td:
        td_path = Path(td)
        for label, _, _ in _node_tables:
            rows = by_label_rows.get(label)
            if not rows:
                continue
            rep = bulk_csv.copy_nodes(
                store, label, rows,
                pk_col=_label_pk[label],
                chunk_size=patch_chunk_size,
                tmp_dir=td_path,
            )
            created_count += rep["rows"]
            patched_fields += rep["patched_fields"]

        if new_domains:
            bulk_csv.copy_nodes(
                store, "Domain", [{"name": d} for d in sorted(new_domains)],
                pk_col="name", tmp_dir=td_path,
            )
        if new_parent_of:
            bulk_csv.copy_rels(
                store, "PARENT_OF", "Domain", "Domain",
                [{"from": a, "to": b} for a, b in sorted(new_parent_of)],
                ensure_pair=False, tmp_dir=td_path,
            )
        for label, id_rows in sorted(in_domain_by_label.items()):
            if id_rows:
                bulk_csv.copy_rels(
                    store, "IN_DOMAIN", label, "Domain", id_rows,
                    ensure_pair=False, tmp_dir=td_path,
                )
        if ident_rows:
            bulk_csv.copy_nodes(
                store, "_IdentifierIndex", list(ident_rows.values()),
                pk_col="entry_id", tmp_dir=td_path,
            )
        for (rname, sl, dl), rows in sorted(rel_buckets.items()):
            if not rows:
                continue
            bulk_csv.copy_rels(
                store, rname, sl, dl, rows,
                ensure_pair=True, tmp_dir=td_path,
            )

    if path_index.enabled(store):
        for label in _derived_labels:
            pk = _label_pk[label]
            for nid, key, plan in new_keys_by_label.get(label, ()):
                props = _props_to_obj(plan.get("props"))
                if path_index.subjects(props):
                    derived = {**plan, "owner_id": eff_owner}
                    try:
                        path_index.sync_written(store, label, pk, key, derived)
                    except Exception as exc:
                        warnings.append(f"path index not updated (id={nid}): {exc}")

    merged_conflicts = {"created": 0, "matched": 0, "edges_created": 0}
    if conflict_nodes or conflict_edges:
        fb = fragment.merge_fragment(
            {"nodes": conflict_nodes, "edges": conflict_edges,
             **({"owner": owner} if owner is not None else {}),
             **({"theme_id": theme_id} if theme_id else {})},
            store=store,
            arrival=origin,
            keep_origin=keep_origin,
            authored=authored,
        )
        fb_merged = fb.get("merged") or {}
        fb_nodes = fb_merged.get("nodes") or {}
        fb_edges = fb_merged.get("edges") or {}
        merged_conflicts["created"] = int(fb_nodes.get("created") or 0)
        merged_conflicts["matched"] = int(fb_nodes.get("matched") or 0)
        merged_conflicts["edges_created"] = int(fb_edges.get("created") or 0)
        warnings.extend(fb.get("warnings") or [])

    relink_rep = None
    if relink:
        relink_rep = bulk_relink(store, owner=eff_owner, include_entities=relink_entities)

    tbox_types = 0
    if compile_tbox:
        tax = type_cache.taxonomy(store, eff_owner)
        tbox_types = len(tax.types)

    return {
        "bulk": True,
        "owner": eff_owner,
        "created": created_count + merged_conflicts["created"],
        "bulk_created": created_count,
        "matched": merged_conflicts["matched"],
        "edges_created": edges_created + merged_conflicts["edges_created"],
        "bulk_edges_created": edges_created,
        "patched_fields": patched_fields,
        "domains_created": len(new_domains),
        "identifiers_created": len(ident_rows),
        "tbox_types": tbox_types,
        "relink": relink_rep,
        "warnings": warnings,
    }
