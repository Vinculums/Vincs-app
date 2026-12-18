# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from engines import domain_hierarchy
from store import failure_codes as fc, identifiers as ididx, pkns
from store.backend import open_store, rel_type
from store.config import load_config
from store.querybase import DOC_MIRROR_PREFIX
from store.embedded_schema import INDEX_RELS, wiki_pairs_open

from . import graphmd
from .query_base import (
    SYNC_EDGE_RELS,
    WIKI_EDGE_RELS,
    _CC_RELS,
    _FRAGMENT_EDGE_TO_REL,
    _OWNER_SCOPED_LABELS,
    _SEED_TABLES,
    _SEMANTIC_LABELS,
    _seed_table,
    _store_scope,
)


_NODE_PK = {"Concept": "concept_id", "Episode": "episode_id", "Record": "record_id",
            "Bridge": "bridge_id", "Entity": "entity_id", "Decision": "decision_id"}


def rename_domain(*, owner: str, old: str, new: str, store=None, cfg=None) -> dict:
    base: dict = {"kind": "domain.rename", "executed": False,
                  "old": old, "new": new, "moved": 0}
    if not owner:
        base["error"] = "owner required — 무스코프 도메인 변경은 전 사용자에 영향(SEC-1)"
        return base
    if not old:
        base["error"] = "old domain required"
        return base
    if old == new:
        base.update(executed=True, note="no-op (same domain)")
        return base
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["error"] = "no reachable store"
            return base
        from . import revstamp
        moved = 0
        per_label: dict[str, int] = {}
        for label, pk in domain_hierarchy.DOMAIN_LABELS.items():
            rows = store.run(
                f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.domain = $old "
                f"RETURN n.{pk} AS id, n.rev AS rev", {"o": owner, "old": old}) or []
            for r in rows:
                st = revstamp.make_stamp(store, {"rev": r.get("rev"), "owner": owner})
                store.run(
                    f"MATCH (n:{label}) WHERE n.{pk} = $id AND n.owner_id = $o "
                    "SET n.domain = $new, n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
                    {"id": pkns.key(owner, r["id"]), "o": owner, "new": new,
                     "ua": st["updated_at"], "rev": st["rev"],
                     "seq": st["sync_seq"]})
                domain_hierarchy.link_node(store, label, pkns.key(owner, r["id"]), new)
                moved += 1
            if rows:
                per_label[label] = len(rows)
        base.update(executed=True, moved=moved, by_label=per_label)
        if moved == 0:
            base["note"] = f"no nodes in domain {old!r} for this owner"
        return base


def _write_tombstone(store, node_id: str, label: str, owner: str | None) -> None:
    if label not in _OWNER_SCOPED_LABELS:
        return
    from . import revstamp
    pk = _NODE_PK[label]
    rows = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id "
                     "RETURN n.rev AS rev, n.updated_at AS ua, n.owner_id AS owner",
                     {"id": pkns.key(owner, node_id)})
    if not rows:
        return
    own = owner or rows[0].get("owner") or "user:local"
    store.run("MERGE (t:_Tombstone {node_id: $id}) SET t.label = $l, t.owner_id = $o, "
              "t.deleted_at = $da, t.rev = $rev, t.sync_seq = $seq, t.origin = 'local'",
              {"id": pkns.key(own, node_id), "l": label, "o": own,
               "da": revstamp.hlc_now(store), "rev": int(rows[0].get("rev") or 0),
               "seq": revstamp.next_seq(store, own)})


def sync_edge_spec(rel: str):
    carrier, subtype = rel, None
    if rel.startswith("TYPED:"):
        sub = rel.split(":", 1)[1]
        return ("TYPED", sub, _TYPED_DELETE_PAIRS) if sub else None
    if rel.startswith("ATTACHES_TO:"):
        carrier, subtype = rel.split(":", 1)
        if subtype not in {"relates_to", "prerequisite_of", "derives_from", "inherits_from"}:
            return None
    pairs = SYNC_EDGE_RELS.get(carrier)
    return (carrier, subtype, pairs) if pairs else None


def _write_edge_tombstone(store, src: str, rel: str, dst: str, owner: str | None) -> None:
    from . import revstamp
    own = owner
    if not own:
        for sl, sp, _dl, _dp in sync_edge_spec(rel)[2]:
            rows = store.run(f"MATCH (n:{sl}) WHERE n.{sp} = $id RETURN n.owner_id AS o",
                             {"id": pkns.key(owner, src)})
            if rows:
                own = rows[0].get("o")
                break
        own = own or "user:local"
    store.run("MERGE (t:_EdgeTombstone {ekey: $k}) SET t.src = $s, t.rel = $r, "
              "t.dst = $d, t.owner_id = $o, t.deleted_at = $da, t.sync_seq = $seq, "
              "t.origin = 'local'",
              {"k": pkns.ekey(own, src, rel, dst), "s": src, "r": rel, "d": dst, "o": own,
               "da": revstamp.hlc_now(store), "seq": revstamp.next_seq(store, own)})


_TYPED_DELETE_PAIRS: tuple[tuple[str, str, str, str], ...] = (
    ("Entity", "entity_id", "Entity", "entity_id"),
    ("Entity", "entity_id", "Concept", "concept_id"),
    ("Concept", "concept_id", "Entity", "entity_id"),
    ("Entity", "entity_id", "Decision", "decision_id"),
    ("Decision", "decision_id", "Entity", "entity_id"),
)


def _resolve_delete_edge(src: str, edge_type: str, dst: str, *,
                         wiki: bool = False, subtype: str | None = None) -> tuple[str, str | None]:
    raw = (edge_type or "").strip()
    low = raw.lower()
    sub = (subtype or "").strip() or None
    if raw and ("Entity" in (_seed_table(src)[0], _seed_table(dst)[0]) or raw.upper() == "TYPED"):
        return "TYPED", (sub if raw.upper() == "TYPED" else raw)
    rel = _FRAGMENT_EDGE_TO_REL.get(low, raw.upper())
    if (not wiki and src.startswith("record:") and _seed_table(dst)[0] in _SEMANTIC_LABELS
            and low in {"relates_to", "prerequisite_of", "derives_from", "inherits_from"}):
        return "ATTACHES_TO", low
    return rel, (sub if rel == "ATTACHES_TO" else None)


def delete_edge(src: str, edge_type: str, dst: str, *, owner: str | None = None,
                cfg=None, store=None, subtype: str | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        wiki = wiki_pairs_open(owner)
        rel, subtype = _resolve_delete_edge(src, edge_type, dst, wiki=wiki, subtype=subtype)
        base = {"kind": "delete_edge", "executed": False, "found": False,
                "src": src, "rel": rel, "dst": dst}
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        if rel != "TYPED" and rel not in SYNC_EDGE_RELS:
            base["executed"] = True
            base["note"] = (f"unsupported edge type {edge_type!r} — deletable: "
                            f"{sorted(_FRAGMENT_EDGE_TO_REL)} or TYPED (with its authored type)")
            base[fc.KEY] = fc.UNSUPPORTED_EDGE_TYPE
            return base
        scope_a = scope_b = ""
        params: dict = {"s": pkns.key(owner, src), "d": pkns.key(owner, dst)}
        qualifier = " AND r.type = $subtype" if subtype is not None else ""
        if subtype is not None:
            params["subtype"] = subtype
        if owner:
            scope_a, scope_b = " AND a.owner_id = $owner", " AND b.owner_id = $owner"
            params["owner"] = owner
        try:
            pairs = [(src, dst)]
            if rel == "RELATED_TO":
                pairs.append((dst, src))
            deleted = 0
            rel_pairs = _TYPED_DELETE_PAIRS if rel == "TYPED" else (
                WIKI_EDGE_RELS if wiki else SYNC_EDGE_RELS)[rel]
            for sl, sp, dl, dp in rel_pairs:
                for s_, d_ in pairs:
                    if rel != "TYPED" and (sl, dl) != (_seed_table(s_)[0], _seed_table(d_)[0]):
                        continue
                    p = {**params, "s": pkns.key(owner, s_), "d": pkns.key(owner, d_)}
                    cnt = store.run(
                        f"MATCH (a:{sl})-[r:{rel}]->(b:{dl}) "
                        f"WHERE a.{sp} = $s AND b.{dp} = $d{scope_a}{scope_b}{qualifier} "
                        "RETURN count(r) AS c", p)
                    if cnt and int(cnt[0].get("c") or 0):
                        store.run(
                            f"MATCH (a:{sl})-[r:{rel}]->(b:{dl}) "
                            f"WHERE a.{sp} = $s AND b.{dp} = $d{scope_a}{scope_b}{qualifier} DELETE r", p)
                        deleted += int(cnt[0].get("c") or 0)
            base["executed"] = True
            if not deleted:
                base["note"] = "edge not found"
                return base
            base["found"] = True
            base["deleted"] = {"edges": deleted}
            marker = rel + ":" + subtype if subtype is not None else rel
            if rel != "TYPED" or subtype:
                _write_edge_tombstone(store, src, marker, dst, owner)
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base


def _drop_node_shadows(store, node_id: str, owner: str | None, physical_id: str,
                       held_owner: str | None = None) -> None:
    from . import node_mirror
    from store.embedded_backend import vector_write_owners
    vec_owner = owner or held_owner or ""

    def drop_mirror_row(vid):
        with vector_write_owners([vec_owner]):
            store.run("MATCH (v:NodeVec) WHERE v.vec_id = $vid DELETE v", {"vid": vid})
    failures: list[Exception] = []
    for drop in (
            lambda: drop_mirror_row(node_mirror.vec_id(vec_owner, node_id)),
            lambda: store.run("MATCH (b:_SyncBase) WHERE b.node_id = $id DELETE b", {"id": physical_id})):
        try:
            drop()
        except Exception as exc:
            failures.append(exc)
    if failures:
        raise failures[0]


def _drop_node_identifiers(store, node_id: str, owner: str | None) -> None:
    if owner:
        ididx.delete_target_identifiers(store, owner, node_id)
    else:
        store.run("MATCH (i:_IdentifierIndex) WHERE i.target_id = $tid AND i.kind <> 'doc' DELETE i",
                  {"tid": node_id})


def _delete_preview_edges(store, node_id: str, label: str, pk: str,
                          owner: str | None) -> list[dict]:
    from store import embedded_schema as es
    nodes = es.node_table_specs()
    seen, edges = set(), []
    for spec in es.rel_table_specs():
        if spec["label"] in es.INDEX_RELS:
            continue
        for direction in ("out", "in"):
            own_end, other_end = (("from", "to") if direction == "out" else ("to", "from"))
            if spec[own_end] != label:
                continue
            other_label = spec[other_end]
            other_pk = nodes[other_label]["pk"]
            pattern = (f"(n:{label})-[r:{spec['label']}]->(o:{other_label})" if direction == "out" else
                       f"(o:{other_label})-[r:{spec['label']}]->(n:{label})")
            cols = nodes[other_label]["cols"]
            has_owner = "owner_id" in cols
            visible = "o.owner_id = $owner" if owner and has_owner else "true"
            subtype = "r.type" if spec["label"] in {"ATTACHES_TO", "TYPED"} else "''"
            params = {"id": pkns.key(owner, node_id), "owner": owner or ""}
            scope = " AND n.owner_id = $owner" if owner else ""
            rows = store.run(f"MATCH {pattern} WHERE n.{pk} = $id{scope} "
                             f"RETURN id(r) AS ek, o.{other_pk} AS other, {visible} AS visible, "
                             f"{subtype} AS subtype", params)
            for row in rows:
                key = json.dumps(row["ek"], sort_keys=True)
                if key in seen:
                    continue
                seen.add(key)
                other = pkns.strip(str(row["other"])) if row.get("visible") else None
                edge = {"from": node_id if direction == "out" else other,
                        "to": other if direction == "out" else node_id,
                        "type": spec["label"], "dir": direction}
                if row.get("subtype"):
                    edge["subtype"] = row["subtype"]
                if other is None:
                    edge["endpoint_unavailable"] = True
                edges.append(edge)
    return sorted(edges, key=lambda e: json.dumps(e, sort_keys=True))


def delete_node(node_id: str, *, owner: str | None = None, cfg=None, store=None,
                dry_run: bool = False, stray_type: str | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "delete", "executed": False, "found": False, "node": node_id}
        if type(dry_run) is not bool:
            base["error"] = "dry_run must be a boolean"
            return base
        if dry_run:
            base["dry_run"] = True
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        _dom = domain_hierarchy.parse_id(node_id)
        if _dom:
            base["executed"] = True
            base["note"] = (f"refused: domains are a shared coordinate, not a deletable "
                            f"node ({node_id}). To clear it from your own nodes use "
                            f"domain rename with an empty target (old={_dom!r}, new='').")
            return base
        if pkns.SEP in node_id:
            base["executed"] = True
            base["note"] = (f"refused: the id contains U+001F (reserved for PK namespacing), which no "
                            f"node id has. Nothing was deleted ({node_id!r}).")
            return base
        prefix = node_id.split(":", 1)[0] if ":" in node_id else ""
        label_pk = _SEED_TABLES.get(prefix)
        stray = None
        if stray_type is not None:
            stray = _SEED_TABLES.get(stray_type) if isinstance(stray_type, str) else None
            if stray is None or label_pk is None or stray == label_pk:
                base["executed"] = True
                base["note"] = (f"refused: stray_type must name a type other than the id prefix "
                                f"({node_id}). Without it the prefix picks the table.")
                return base
            label_pk = stray
        if label_pk is None and stray is None and prefix and store.run(
                "MATCH (n:Entity) WHERE n.entity_id = $id"
                + (" AND n.owner_id = $owner" if owner else "") + " RETURN count(n) AS c",
                {"id": pkns.key(owner, node_id), "owner": owner})[0].get("c"):
            label_pk = ("Entity", "entity_id")
        try:
            if label_pk is None:
                base["executed"] = True
                base["note"] = f"unknown id prefix — cannot resolve table for {node_id!r}"
                return base
            label, pk = label_pk
            scope = ""
            params: dict = {"id": pkns.key(owner, node_id)}
            if owner and label in _OWNER_SCOPED_LABELS:
                scope = " AND n.owner_id = $owner"
                params["owner"] = owner
            elif owner:
                base["executed"] = True
                base["note"] = f"refused: {label} is not owner-scoped ({node_id})"
                return base
            exists = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} = $id{scope} RETURN count(n) AS c", params)
            base["executed"] = True
            if not (exists and exists[0].get("c")):
                base["note"] = f"node not found: {node_id}"
                return base
            base["found"] = True
            from store import run_state
            if stray is None and label == "Episode" and run_state.run_id(node_id) == node_id:
                held = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id{scope} RETURN n.props AS props",
                                 params)
                if held and run_state.unfinished(held[0].get("props")):
                    base.update(executed=False, error=run_state.CODE,
                                note=run_state.delete_refusal(node_id, held[0].get("props")))
                    return base
            deg = store.run(
                f"MATCH (n:{label})-[r]-() WHERE n.{pk} = $id{scope} AND NOT {rel_type(store, 'r')} IN $index_rels "
                "RETURN count(DISTINCT r) AS c", {**params, "index_rels": list(INDEX_RELS)})
            edges = int(deg[0].get("c")) if deg else 0
            if dry_run:
                preview = _delete_preview_edges(store, node_id, label, pk, owner)
                if len(preview) != edges:
                    base.update(executed=False, error="delete preview changed during read; try again")
                    return base
                if len(json.dumps(preview, ensure_ascii=False).encode("utf-8")) > 48000:
                    base.update(executed=False, error="delete preview exceeds response budget",
                                edge_count=edges, preview_complete=False)
                    return base
                base["preview"] = {"node": 1, "edges": preview, "edge_count": edges,
                                   "complete": True}
                return base
            held_owner = None
            if stray is None and not owner and label in _OWNER_SCOPED_LABELS:
                held = store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id RETURN n.owner_id AS o",
                                 params) or []
                held_owner = (held[0].get("o") or None) if held else None
            if stray is None:
                _write_tombstone(store, node_id, label, owner)
                _drop_node_identifiers(store, node_id, owner)
            store.run(f"MATCH (n:{label}) WHERE n.{pk} = $id{scope} DETACH DELETE n", params)
            if stray is None:
                _drop_node_shadows(store, node_id, owner, params["id"], held_owner)
            else:
                base["stray_type"] = stray_type
            base["deleted"] = {"node": 1, "edges": edges}
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base


def merge_nodes(keep_id: str, drop_id: str, *, owner: str | None = None,
                cfg=None, store=None) -> dict:
    cfg = cfg or load_config()
    base = {"kind": "merge", "executed": False, "keep": keep_id, "drop": drop_id}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        try:
            kp = keep_id.split(":", 1)[0] if ":" in keep_id else ""
            dp = drop_id.split(":", 1)[0] if ":" in drop_id else ""
            if kp != "concept" or dp != "concept":
                base["executed"] = True
                base["error"] = ("merge_nodes v0.1.7 supports concept↔concept only "
                                 f"(got keep={kp or '?'}, drop={dp or '?'})")
                base[fc.KEY] = fc.MERGE_PAIR_NOT_CONCEPTS
                return base
            if keep_id == drop_id:
                base["executed"] = True
                base["error"] = "keep and drop are the same node"
                base[fc.KEY] = fc.MERGE_PAIR_SAME_NODE
                return base

            osc = bool(owner)
            oscope = (lambda var: f" AND {var}.owner_id = $owner") if osc else (lambda var: "")
            bscope = (lambda var: f" AND ({var}.owner_id = $owner OR {var}.owner_id = '')"
                      ) if osc else (lambda var: "")
            op = {"owner": owner} if osc else {}
            def _k(v: str) -> str:
                return pkns.key(owner, v)

            def _exists(cid: str) -> bool:
                r = store.run(
                    f"MATCH (c:Concept) WHERE c.concept_id = $id{oscope('c')} "
                    "RETURN count(c) AS c", {"id": _k(cid), **op})
                return bool(r and r[0].get("c"))

            base["executed"] = True
            if not (_exists(keep_id) and _exists(drop_id)):
                base["found"] = False
                base["note"] = "keep or drop not found"
                return base
            base["found"] = True

            from . import dtcg_mirror
            blocked = dtcg_mirror.merge_refusal(store, [keep_id, drop_id], owner)
            if blocked:
                base.update(blocked)
                return base

            repointed = skipped = 0

            from .role_contract import is_role_id
            if is_role_id(keep_id) or is_role_id(drop_id):
                role_returns = store.run(
                    "MATCH (a:Concept)-[r:RETURNS_TO]->(b:Concept) "
                    "WHERE (a.concept_id IN $ids OR b.concept_id IN $ids)"
                    f"{oscope('a')}{oscope('b')} RETURN count(r) AS c",
                    {"ids": [_k(keep_id), _k(drop_id)], **op})
                if role_returns and role_returns[0].get("c"):
                    base["error"] = "role return paths require explicit review before merging nodes"
                    return base

            def _cc_exists(rel: str, s: str, d: str) -> bool:
                r = store.run(
                    f"MATCH (a:Concept)-[:{rel}]->(b:Concept) "
                    f"WHERE a.concept_id = $s AND b.concept_id = $d{oscope('a')}{oscope('b')} "
                    "RETURN count(*) AS c",
                    {"s": _k(s), "d": _k(d), **op})
                return bool(r and r[0].get("c"))

            def _others(rel: str, incoming: bool) -> set:
                if incoming:
                    cy = (f"MATCH (x:Concept)-[:{rel}]->(d:Concept) "
                          f"WHERE d.concept_id = $id{oscope('d')}{oscope('x')} "
                          "RETURN DISTINCT x.concept_id AS other")
                else:
                    cy = (f"MATCH (d:Concept)-[:{rel}]->(x:Concept) "
                          f"WHERE d.concept_id = $id{oscope('d')}{oscope('x')} "
                          "RETURN DISTINCT x.concept_id AS other")
                return {row["other"] for row in store.run(cy, {"id": _k(drop_id), **op})
                        if row.get("other")}

            for rel in _CC_RELS:
                for incoming in (False, True):
                    for other in _others(rel, incoming):
                        if other in (keep_id, drop_id):
                            skipped += 1
                            continue
                        s, d = (other, keep_id) if incoming else (keep_id, other)
                        dup = _cc_exists(rel, s, d)
                        if not dup and rel == "RELATED_TO":
                            dup = _cc_exists(rel, d, s)
                        if dup:
                            skipped += 1
                            continue
                        store.run(
                            "MATCH (a:Concept),(b:Concept) "
                            f"WHERE a.concept_id = $s AND b.concept_id = $d{oscope('a')}{oscope('b')} "
                            f"MERGE (a)-[:{rel}]->(b)", {"s": _k(s), "d": _k(d), **op})
                        repointed += 1

            for row in store.run(
                    "MATCH (r:Record)-[a:ATTACHES_TO]->(d:Concept) "
                    f"WHERE d.concept_id = $id{oscope('d')}{oscope('r')} "
                    "RETURN DISTINCT r.record_id AS other, a.type AS type",
                    {"id": _k(drop_id), **op}):
                other = row.get("other")
                if not other:
                    continue
                etype = row.get("type")
                same = "e.type = $t" if etype is not None else "e.type IS NULL"
                tp = {"t": etype} if etype is not None else {}
                ex = store.run(
                    "MATCH (r:Record)-[e:ATTACHES_TO]->(k:Concept) "
                    f"WHERE r.record_id = $r AND k.concept_id = $k AND {same}"
                    f"{oscope('r')}{oscope('k')} RETURN count(*) AS c",
                    {"r": _k(other), "k": _k(keep_id), **tp, **op})
                if ex and ex[0].get("c"):
                    skipped += 1
                    continue
                if etype is not None:
                    store.run(
                        "MATCH (r:Record),(k:Concept) "
                        f"WHERE r.record_id = $r AND k.concept_id = $k{oscope('r')}{oscope('k')} "
                        "MERGE (r)-[e:ATTACHES_TO {type: $t}]->(k)",
                        {"r": _k(other), "k": _k(keep_id), "t": etype, **op})
                else:
                    store.run(
                        "MATCH (r:Record),(k:Concept) "
                        f"WHERE r.record_id = $r AND k.concept_id = $k{oscope('r')}{oscope('k')} "
                        "CREATE (r)-[e:ATTACHES_TO]->(k)",
                        {"r": _k(other), "k": _k(keep_id), **op})
                repointed += 1

            for row in store.run(
                    "MATCH (b:Bridge)-[c:CONNECTS]->(d:Concept) "
                    f"WHERE d.concept_id = $id{oscope('d')}{bscope('b')} "
                    "RETURN DISTINCT b.bridge_id AS other, c.role AS role",
                    {"id": _k(drop_id), **op}):
                other = row.get("other")
                if not other:
                    continue
                ex = store.run(
                    "MATCH (b:Bridge)-[:CONNECTS]->(k:Concept) "
                    f"WHERE b.bridge_id = $b AND k.concept_id = $k{oscope('k')}{bscope('b')} "
                    "RETURN count(*) AS c",
                    {"b": _k(other), "k": _k(keep_id), **op})
                if ex and ex[0].get("c"):
                    skipped += 1
                    continue
                if row.get("role") is not None:
                    store.run(
                        "MATCH (b:Bridge),(k:Concept) "
                        f"WHERE b.bridge_id = $b AND k.concept_id = $k{oscope('k')}{bscope('b')} "
                        "MERGE (b)-[e:CONNECTS]->(k) SET e.role = $role",
                        {"b": _k(other), "k": _k(keep_id), "role": row["role"], **op})
                else:
                    store.run(
                        "MATCH (b:Bridge),(k:Concept) "
                        f"WHERE b.bridge_id = $b AND k.concept_id = $k{oscope('k')}{bscope('b')} "
                        "MERGE (b)-[e:CONNECTS]->(k)",
                        {"b": _k(other), "k": _k(keep_id), **op})
                repointed += 1

            _write_tombstone(store, drop_id, "Concept", owner)
            _drop_node_identifiers(store, drop_id, owner)
            store.run(f"MATCH (c:Concept) WHERE c.concept_id = $id{oscope('c')} DETACH DELETE c",
                      {"id": _k(drop_id), **op})
            _drop_node_shadows(store, drop_id, owner, _k(drop_id))
            base["repointed"] = repointed
            base["skipped"] = skipped
            base["dropped"] = drop_id
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base


def _purge_labels() -> list[str]:
    from store.embedded_schema import owner_scoped_labels
    return owner_scoped_labels() + ["_Tombstone", "_EdgeTombstone", "_DocMeta",
                                    "_DocTombstone", "_MergeRejection", "_IdentifierIndex"]


def _purge_sync_base(store, owner: str) -> int:
    if not pkns.enabled():
        return 0
    p = owner + pkns.SEP
    cnt = store.run(
        "MATCH (b:_SyncBase) WHERE b.node_id STARTS WITH $p RETURN count(b) AS c", {"p": p})
    n = int(cnt[0].get("c")) if cnt else 0
    if n:
        store.run("MATCH (b:_SyncBase) WHERE b.node_id STARTS WITH $p DELETE b", {"p": p})
    return n


def _purge_sync_meta(store, owner: str) -> int:
    s = ":" + owner
    cnt = store.run(
        "MATCH (m:_SyncMeta) WHERE m.key ENDS WITH $s RETURN count(m) AS c", {"s": s})
    n = int(cnt[0].get("c")) if cnt else 0
    if n:
        store.run("MATCH (m:_SyncMeta) WHERE m.key ENDS WITH $s DELETE m", {"s": s})
    return n


def purge_owner(owner: str, *, cfg=None, store=None) -> dict:
    cfg = cfg or load_config()
    base = {"kind": "purge", "executed": False, "owner": owner}
    if not owner or not isinstance(owner, str):
        base["error"] = base["note"] = "refusing to purge without an owner"
        return base
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            return base
        deleted: dict[str, int] = {}
        try:
            for label in _purge_labels():
                cnt = store.run(
                    f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN count(n) AS c", {"o": owner})
                n = int(cnt[0].get("c")) if cnt else 0
                if n:
                    store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o DETACH DELETE n", {"o": owner})
                deleted[label] = n
            deleted["_SyncBase"] = _purge_sync_base(store, owner)
            deleted["_SyncMeta"] = _purge_sync_meta(store, owner)
            base["executed"] = True
            base["deleted"] = deleted
            base["total"] = sum(deleted.values())
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base


_OWNER_STAT_LABELS = (("Concept", "concepts"), ("Record", "records"),
                      ("Episode", "episodes"), ("Decision", "decisions"),
                      ("Entity", "entities"), ("Bridge", "bridges"))
_OWNER_STAT_NODE_KEYS = ("concepts", "records", "episodes", "decisions")


def owner_stats(*, cfg=None, store=None, today: str | None = None) -> dict:
    cfg = cfg or load_config()
    base: dict = {"kind": "owner.stats", "executed": False}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            return base

        retired_keys = ("disallowed_tools", "tool_servers")

        def slot(owner: str) -> dict:
            return owners.setdefault(owner, {**{k: 0 for _l, k in _OWNER_STAT_LABELS},
                                             "docs": 0, "doc_mirrors": 0, "edges": 0, "docs_superseded": 0,
                                             **{k: 0 for k in ("starter", "expired", "superseded")},
                                             **{k: 0 for k in retired_keys},
                                             **{f"nested_{k}": 0 for k in retired_keys}})

        def _owner_stat_query(label: str) -> str:
            node = label in ("Concept", "Record", "Episode", "Decision")
            mirror = "(n.concept_id STARTS WITH $mirror OR n.concept_id CONTAINS $mirror_ns)" if label == "Concept" else "false"
            starter = "(coalesce(n.props, '') CONTAINS $starter OR coalesce(n.props, '') CONTAINS $starter_c)" if node else "false"
            expired = "coalesce(n.valid_until_date <= date($today), false)" if label in ("Concept", "Record", "Decision", "Entity") else "false"
            superseded = "EXISTS { MATCH ()-[:SUPERSEDES]->(n) }" if label in ("Concept", "Record", "Decision") else "false"
            authored = f"NOT {mirror}"
            return (f"MATCH (n:{label}) RETURN n.owner_id AS owner, count(*) AS c, "
                    f"sum(CASE WHEN {mirror} THEN 1 ELSE 0 END) AS mirrors, "
                    f"sum(CASE WHEN {authored} AND {starter} THEN 1 ELSE 0 END) AS starter, "
                    f"sum(CASE WHEN {authored} AND {expired} THEN 1 ELSE 0 END) AS expired, "
                    f"sum(CASE WHEN {authored} AND {superseded} THEN 1 ELSE 0 END) AS superseded, "
                    f"sum(CASE WHEN {authored} AND NOT {starter} AND NOT {expired} AND NOT {superseded} "
                    "THEN 1 ELSE 0 END) AS current")

        def _owner_edge_queries() -> list[str]:
            from store import embedded_schema as es

            owned = set(es.owner_scoped_labels())

            def labels(spec) -> set[str]:
                if isinstance(spec, str):
                    return {spec}
                return {x for item in spec for x in ((item,) if isinstance(item, str) else item)}

            out = []
            for name, src, dst, _cols in es._REL_TABLES:
                froms, tos = (labels(src), labels(dst)) if dst is not None else (
                    {p[0] for p in src}, {p[1] for p in src})
                side = "a" if froms <= owned else "b" if tos <= owned else ""
                if side:
                    out.append(f"MATCH (a)-[r:{name}]->(b) RETURN {side}.owner_id AS owner, count(r) AS c")
            return out

        owners: dict[str, dict] = {}
        day = today or datetime.now(timezone.utc).date().isoformat()
        params = {"mirror": DOC_MIRROR_PREFIX, "mirror_ns": pkns.SEP + DOC_MIRROR_PREFIX,
                  "starter": '"starter": true', "starter_c": '"starter":true', "today": day}

        def nested(value) -> set[str]:
            found: set[str] = set()
            stack = [v for v in value.values()] if isinstance(value, dict) else []
            while stack:
                item = stack.pop()
                if isinstance(item, dict):
                    found.update(k for k in retired_keys if item.get(k))
                    stack.extend(item.values())
                elif isinstance(item, list):
                    stack.extend(item)
            return found

        def count_retired(label: str) -> None:
            cypher = (f"MATCH (n:{label}) WHERE coalesce(n.props, '') CONTAINS $k0 "
                      "OR coalesce(n.props, '') CONTAINS $k1 RETURN n.owner_id AS owner, n.props AS props")
            for row in store.run(cypher, {"k0": retired_keys[0], "k1": retired_keys[1]}) or []:
                try:
                    props = json.loads(row.get("props") or "{}")
                except (TypeError, ValueError):
                    continue
                if not isinstance(props, dict):
                    continue
                s = slot(row.get("owner") or "")
                for k in retired_keys:
                    s[k] += 1 if props.get(k) else 0
                for k in nested(props):
                    s[f"nested_{k}"] += 1

        def count_entities_by_type() -> dict[str, int]:
            from store import entity_types
            from . import space_templates, type_contract
            prohibited = frozenset({
                "owner", "owners", "public_id", "email", "username", "password",
                "token", "secret", "tag", "signature", "assertion", "actor", "actors",
            })
            owner_tag = re.compile(r"[0-9a-f]{12}")
            type_key = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
            builtin = {"entity"} | {type_contract.slug(k) for k in type_contract.BUILTIN_KINDS}
            for template in space_templates.TEMPLATES.values():
                for node in template.get("types") or ():
                    nid = str((node if isinstance(node, dict) else {}).get("id") or "")
                    if type_contract.is_type_id(nid):
                        s = type_contract.slug(nid[len(type_contract.TYPE_PREFIX):])
                        if s:
                            builtin.add(s)
            builtin = {n for n in builtin if n and n not in prohibited}
            counts: dict[str, int] = {}
            spaces: dict[str, set[str]] = {}
            other = 0
            rows = store.run("MATCH (e:Entity) RETURN e.owner_id AS owner, e.type AS t, e.types AS ts") or []
            for row in rows:
                owner = str(row.get("owner") or "")
                raw = entity_types.members(row.get("ts") if isinstance(row.get("ts"), list) else [], row.get("t"))
                slugs: list[str] = []
                for item in raw:
                    s = type_contract.slug(item)
                    if s and s not in slugs:
                        slugs.append(s)
                if not slugs:
                    other += 1
                    continue
                for s in slugs:
                    if s == "other" or s in prohibited or owner_tag.search(s) or not type_key.match(s):
                        other += 1
                    else:
                        counts[s] = counts.get(s, 0) + 1
                        if owner:
                            spaces.setdefault(s, set()).add(owner)
            out: dict[str, int] = {}
            for name, n in sorted(counts.items()):
                if name in builtin or len(spaces.get(name, ())) >= 5:
                    out[name] = n
                else:
                    other += n
            if other > 0:
                out["other"] = other
            return dict(sorted(out.items()))
        try:
            for label, key in _OWNER_STAT_LABELS:
                for row in store.run(_owner_stat_query(label), params) or []:
                    s = slot(row.get("owner") or "")
                    mirrors = int(row.get("mirrors") or 0)
                    s["doc_mirrors"] += mirrors
                    if key in _OWNER_STAT_NODE_KEYS:
                        s[key] += int(row.get("current") or 0)
                        for k in ("starter", "expired", "superseded"):
                            s[k] += int(row.get(k) or 0)
                    else:
                        s[key] += int(row.get("c") or 0) - mirrors
            for label in ("Concept", "Decision"):
                count_retired(label)
            for row in store.run("MATCH (d:_DocMeta) RETURN d.owner_id AS owner, "
                                 "d.doc_id AS doc_id, d.superseded_by AS superseded_by") or []:
                if not graphmd.is_conventions_doc_id(row.get("doc_id") or ""):
                    gone = bool(row.get("superseded_by"))
                    slot(row.get("owner") or "")["docs_superseded" if gone else "docs"] += 1
            for cypher in _owner_edge_queries():
                for row in store.run(cypher) or []:
                    slot(row.get("owner") or "")["edges"] += int(row.get("c") or 0)
            for s in owners.values():
                s["nodes"] = sum(s[k] for k in _OWNER_STAT_NODE_KEYS)
            base["entities_by_type"] = count_entities_by_type()
            base["executed"] = True
            base["owners"] = owners
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base
