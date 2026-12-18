# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt
import re

from store import validity
from store import failure_codes as fc, pkns, querybase
from store.backend import open_store
from store.config import load_config
from store.querybase import _classify_chunk_error, _props_to_obj, mirror_id

from store import domain_hierarchy as _dh

from .graph_layout import _domain_path
from .node_read import node_context
from .node_schema import _gen as _schema_gen, normalize_subject_path, normalize_time
from .query_base import _store_scope, domains


def _owner_concept_ids(store, owner: str | None, *, entities: bool = False) -> set[str] | None:
    if not owner:
        return None
    rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $owner "
                     "RETURN c.concept_id AS id", {"owner": owner})
    ids = {r["id"] for r in rows if r.get("id")}
    drows = store.run("MATCH (d:Decision) WHERE d.owner_id = $owner "
                      "RETURN d.decision_id AS id", {"owner": owner})
    ids |= {r["id"] for r in drows if r.get("id")}
    if entities:
        erows = store.run("MATCH (e:Entity) WHERE e.owner_id = $owner "
                          "RETURN e.entity_id AS id", {"owner": owner}) or []
        ids |= {pkns.strip(r["id"]) for r in erows if r.get("id")}
    return ids


def _topic_description_mirrors(store, owner: str | None) -> set[str]:
    from api import topic_description
    params: dict = {"origin": topic_description.ORIGIN}
    where = ""
    if owner:
        where = "AND d.owner_id = $owner "
        params["owner"] = owner
    rows = store.run("MATCH (d:_DocMeta) WHERE d.origin = $origin " + where
                     + "RETURN d.doc_id AS doc_id", params) or []
    return {mirror_id(str(r["doc_id"])) for r in rows if r.get("doc_id")}


def _ambiguous_algo_ids(rows, scope: set[str] | None) -> list[str]:
    seen: dict = {}
    for r in rows or []:
        cid = r.get("id")
        if not cid or (scope is not None and cid not in scope):
            continue
        seen.setdefault(cid, set()).add(r.get("value"))
    return sorted(cid for cid, vals in seen.items() if len(vals) > 1)


ALGO_REL_TABLES = ("RELATED_TO", "PREREQUISITE_OF", "DERIVES_FROM",
                   "INHERITS_FROM", "ABOUT", "ATTACHES_TO")
from store.embedded_schema import _LOUVAIN_PROJECTED_LABELS as _LOUVAIN_LABELS  # noqa: E402


def _algo_graph(store, owner: str | None, rel_tables: tuple,
                labels: tuple | None = None) -> tuple[list[str], list[tuple]]:
    from store import embedded_schema as _es
    pks = {lbl: spec["pk"] for lbl, spec in _es.node_table_specs().items()}
    want = set(rel_tables)
    pairs = [(sp["label"], sp["from"], sp["to"]) for sp in _es.rel_table_specs()
             if sp["label"] in want and sp["from"] in pks and sp["to"] in pks
             and (labels is None or (sp["from"] in labels and sp["to"] in labels))]
    labels: list[str] = []
    for _rel, a, b in pairs:
        for lbl in (a, b):
            if lbl not in labels:
                labels.append(lbl)
    params = {"o": owner} if owner else None
    nodes: list[str] = []
    for lbl in labels:
        where = "WHERE n.owner_id = $o " if owner else ""
        for r in store.run(f"MATCH (n:{lbl}) {where}RETURN n.{pks[lbl]} AS id", params) or []:
            if r.get("id"):
                nodes.append(pkns.strip(r["id"]))
    def pk_of(var: str, lbls: list[str]) -> str:
        keys = list(dict.fromkeys(pks[lbl] for lbl in lbls))
        if len(keys) == 1:
            return f"{var}.{keys[0]}"
        return "coalesce(" + ", ".join(f"{var}.{k}" for k in keys) + ")"

    where = "WHERE x.owner_id = $o AND y.owner_id = $o " if owner else ""
    edges: list[tuple] = []
    for rel in dict.fromkeys(p[0] for p in pairs):
        froms = list(dict.fromkeys(a for r, a, _b in pairs if r == rel))
        tos = list(dict.fromkeys(b for r, _a, b in pairs if r == rel))
        for r in store.run(f"MATCH (x:{':'.join(froms)})-[:{rel}]->(y:{':'.join(tos)}) {where}"
                           f"RETURN {pk_of('x', froms)} AS a, {pk_of('y', tos)} AS b",
                           params) or []:
            if r.get("a") and r.get("b"):
                edges.append((pkns.strip(r["a"]), pkns.strip(r["b"])))
    return nodes, edges


def _run_algo(store, algo: str, *, rel_tables: tuple | None = None,
              owner: str | None = None, graph_out: dict | None = None,
              labels: tuple | None = None):
    from . import graph_algo as ga
    fns = {"weakly_connected_components": ga.weakly_connected_components,
           "leiden": ga.leiden}
    fn = fns.get(algo)
    if fn is None:
        return None, f"algo_unsupported: {algo!r} (지원: {sorted(fns)})"
    try:
        nodes, edges = _algo_graph(store, owner, tuple(rel_tables or ALGO_REL_TABLES), labels)
        assign = fn(nodes, edges)
        if graph_out is not None:
            graph_out.update(nodes=nodes, edges=edges, assign=assign)
    except Exception as exc:
        return None, f"{_classify_chunk_error(exc)}: {type(exc).__name__}: {exc}"
    return [{"id": n, "value": v} for n, v in assign.items()], None


MEMBER_LIMIT_DEFAULT = 50
MEMBER_LIMIT_MAX = 1000


def _clamp_limit(val, default: int, cap: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, cap)) if n > 0 else default


def domain_root_diagnosis(*, owner: str, cfg=None, store=None,
                          member_limit: int | None = None) -> dict:
    if not owner:
        return {"kind": "domain_root_diagnosis", "executed": False,
                "note": "an owner is required", fc.KEY: fc.OWNER_REQUIRED}
    census = domains(owner=owner, cfg=cfg, store=store)
    if not census.get("executed"):
        return dict(census, kind="domain_root_diagnosis")
    counts: dict[str, int] = {}
    assigned, unassigned = [], 0
    for row in census.get("rows", []):
        path = _domain_path(row["domain"]) if row["domain"] != "(none)" else ()
        if not path:
            unassigned += row["total"]
            continue
        root = path[0]
        counts[root] = counts.get(root, 0) + row["total"]
        assigned.append(dict(row, root=root))
    total = sum(counts.values())
    roots = [{"root": root, "nodes": n, "share": n / total if total else 0}
             for root, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
    largest = roots[0]["root"] if roots and (len(roots) == 1 or
              roots[0]["nodes"] > roots[1]["nodes"]) else None
    outside = [r for r in assigned if largest and r["root"] != largest]
    outside.sort(key=lambda r: (-r["total"], r["domain"]))
    limit = _clamp_limit(member_limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
    return {"kind": "domain_root_diagnosis", "executed": True,
            "counted_kinds": ["concept", "decision", "record", "episode"],
            "roots": roots, "largest_root": largest, "assigned_nodes": total,
            "unassigned_nodes": unassigned,
            "outside_largest_root": outside[:limit],
            "outside_domain_count": len(outside),
            "outside_node_count": sum(r["total"] for r in outside),
            "members_truncated": len(outside) > limit,
            "note": "Review unexpected topic roots; multiple roots can be intentional. "
                    "This census does not reject writes or change the layout."}


def component_diagnosis(*, owner: str | None = None, cfg=None, store=None,
                        member_limit: int | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "component_diagnosis", "executed": False,
                "components": [], "orphans": [], "component_count": 0, "orphan_count": 0}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        rows, note = _run_algo(store, "weakly_connected_components",
                               rel_tables=ALGO_REL_TABLES + ("TYPED",), owner=owner)
        if rows is None:
            base["note"] = note
            return base
        scope = _owner_concept_ids(store, owner, entities=True)
        ambiguous = _ambiguous_algo_ids(rows, scope)
        drop = set(ambiguous)
        mirrors = _topic_description_mirrors(store, owner)
        excluded: set[str] = set()
        groups: dict = {}
        full_size: dict = {}
        for r in rows:
            cid, grp = r.get("id"), r.get("value")
            if not cid or cid in drop or grp is None:
                continue
            if cid not in mirrors:
                full_size[grp] = full_size.get(grp, 0) + 1
            if scope is not None and cid not in scope:
                continue
            if cid in mirrors:
                excluded.add(cid)
                continue
            groups.setdefault(grp, []).append(cid)
        mlim = _clamp_limit(member_limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        comps = [{"group": g, "size": len(m), "members": sorted(m)[:mlim],
                  "members_truncated": len(m) > mlim}
                 for g, m in groups.items()]
        comps.sort(key=lambda c: (-c["size"], str(c["group"])))
        orphans = sorted(m[0] for g, m in groups.items()
                         if len(m) == 1 and full_size.get(g, 1) == 1)
        from .type_contract import starter_ids
        starters = starter_ids(store, owner, orphans)
        orphans = [o for o in orphans if o not in starters]
        base.update(executed=True, components=comps, orphans=orphans,
                    component_count=len(comps), orphan_count=len(orphans),
                    ambiguous=ambiguous, ambiguous_count=len(ambiguous),
                    topic_descriptions_excluded=len(excluded))
        if ambiguous:
            base["ambiguous_note"] = (
                "these ids exist in more than one space, so this diagnosis cannot tell "
                "which node is yours and leaves them out of components and orphans")
    return base


def _entity_edge_counts(store, owner: str | None,
                        ids: list[tuple[str | None, str]]) -> dict[tuple[str | None, str], int]:
    if not ids:
        return {}
    params: dict = {"ids": [k for o, nid in ids for k in pkns.keys(o, [nid])]}
    own = ""
    if owner:
        own = " AND e.owner_id = $o AND x.owner_id = $o"
        params["o"] = owner
    counts: dict[tuple[str | None, str], int] = {}
    for pattern in ("(e:Entity)-[r:TYPED]->(x)", "(x)-[r:TYPED]->(e:Entity)"):
        for r in store.run(f"MATCH {pattern} WHERE e.entity_id IN $ids{own} "
                           "RETURN e.owner_id AS o, e.entity_id AS id, count(r) AS n", params) or []:
            if r.get("id"):
                k = (r.get("o"), pkns.strip(r["id"]))
                counts[k] = counts.get(k, 0) + int(r.get("n") or 0)
    return counts


def entity_list(*, owner: str | None = None, cfg=None, store=None,
                limit: int | None = None, cursor: str | None = None) -> dict:
    from vinc_rag.retrieval import cursor_decode, cursor_encode, query_fingerprint
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "entity_list", "executed": False, "entities": [], "count": 0,
                "total_count": 0, "by_type": {}, "has_more": False, "next_cursor": None}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        qh = query_fingerprint("entity_list", owner, None, "summary")
        off = 0
        if cursor:
            try:
                data = cursor_decode(cursor)
            except ValueError as exc:
                base["note"] = str(exc)
                return base
            raw = data.get("off", 0)
            if data.get("qh") != qh or not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
                base["note"] = "invalid_cursor: cursor was issued for a different query or scope"
                return base
            off = raw
        where = "WHERE e.owner_id = $o " if owner else ""
        rows = store.run(f"MATCH (e:Entity) {where}RETURN e.entity_id AS id, e.owner_id AS o, "
                         "e.type AS type, e.title AS title", {"o": owner} if owner else None) or []
        found = sorted(((pkns.strip(r["id"]), r) for r in rows if r.get("id")),
                       key=lambda pair: pair[0])
        by_type: dict[str, int] = {}
        for _nid, r in found:
            t = str(r.get("type") or "")
            by_type[t] = by_type.get(t, 0) + 1
        size = _clamp_limit(limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        page = found[off:off + size]
        edges = _entity_edge_counts(store, owner, [(r.get("o"), nid) for nid, r in page])
        total = len(found)
        nxt = off + len(page)
        base.update(executed=True, count=len(page), total_count=total,
                    by_type=dict(sorted(by_type.items(), key=lambda kv: (-kv[1], kv[0]))),
                    entities=[{"id": nid, "type": r.get("type") or "", "title": r.get("title") or "",
                               "edges": edges.get((r.get("o"), nid), 0)} for nid, r in page],
                    has_more=nxt < total,
                    next_cursor=(cursor_encode({"v": 1, "off": nxt, "tc": total, "qh": qh})
                                 if nxt < total else None))
    return base


_PATH_TOKEN = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)+[\w.-]+\.[A-Za-z]{1,5}(?![\w/])")
_URLISH = re.compile(r"\w+://\S+")
_NOT_A_SUBJECT = re.compile(
    r"(^|/)(\.venv|venv|node_modules|dist|build|__pycache__|\.git|target)(/|$)")
_CLAIM_TEXT_KEYS = ("note", "ko", "state", "summary")


def _path_hint(props: dict, title: str) -> str:
    parts = [title] + [str(props.get(k) or "") for k in _CLAIM_TEXT_KEYS]
    text = _URLISH.sub(" ", "\n".join(parts))
    for m in _PATH_TOKEN.finditer(text):
        if not _NOT_A_SUBJECT.search(m.group(0)):
            return m.group(0)
    return ""


def claim_diagnosis(*, owner: str | None = None, cfg=None, store=None,
                    limit: int | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "claim_diagnosis", "executed": False, "conflicts": [],
                "stale": [], "stale_count": 0,
                "conflict_count": 0, "unanchored": [], "unanchored_count": 0,
                "unanchored_truncated": False, "anchored_count": 0,
                "results_excluded": 0, "scanned": 0}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        where = "WHERE r.owner_id = $owner " if owner else ""
        rows = store.run(
            f"MATCH (r:Record) {where}"
            "RETURN r.record_id AS id, r.title AS title, r.props AS props, "
            + validity.expr("r", "until") + " AS valid_until",
            {"owner": owner} if owner else {})
        lim = _clamp_limit(limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        stale = _stale_claims(store, rows, owner=owner)
        today = _dt.date.today().isoformat()
        by_path: dict[str, list[dict]] = {}
        unanchored: list[dict] = []
        anchored = 0
        results = 0
        for r in rows:
            props = _props_to_obj(r.get("props"))
            rid = pkns.strip(r.get("id") or "")
            title = r.get("title") or rid
            retired = _retired_claim(r, today)
            sp = str(props.get("subject_path") or "").strip()
            if sp:
                anchored += 1
                if retired:
                    continue
                if props.get("claim_kind") == "result":
                    results += 1
                    continue
                by_path.setdefault(sp, []).append({
                    "id": rid, "title": title,
                    "measured_at": str(props.get("measured_at") or ""),
                    "measured_ref": str(props.get("measured_ref") or "")})
                continue
            if retired:
                continue
            hint = _path_hint(props, title)
            if hint:
                unanchored.append({"id": rid, "title": title, "path_hint": hint})
        conflicts = []
        for sp, items in by_path.items():
            if len(items) < 2:
                continue
            items.sort(key=lambda i: (i["measured_at"] or "", i["id"]), reverse=True)
            newest = items[0]
            for other in items[1:]:
                if other["measured_at"] == newest["measured_at"]:
                    continue
                conflicts.append({"subject_path": sp, "newer": newest, "older": other})
        conflicts.sort(key=lambda c: (c["newer"]["measured_at"], c["subject_path"]),
                       reverse=True)
        unanchored.sort(key=lambda u: (u["path_hint"], u["id"]))
        base.update(executed=True,
                    conflicts=conflicts[:lim], conflict_count=len(conflicts),
                    unanchored=unanchored[:lim], unanchored_count=len(unanchored),
                    unanchored_truncated=len(unanchored) > lim,
                    anchored_count=anchored, results_excluded=results,
                    stale=stale[:lim], stale_count=len(stale),
                    stale_truncated=len(stale) > lim,
                    scanned=len(rows))
    return base


_SHA = re.compile(r"[0-9a-f]{7,40}")


def _path_covers(subject: str, changed: str) -> bool:
    return changed == subject or changed.startswith(subject.rstrip("/") + "/")


def _retired_claim(row: dict, today: str) -> bool:
    until = str(row.get("valid_until") or "")
    return bool(until) and until <= today


def _stale_claims(store, record_rows: list[dict], *, owner: str | None) -> list[dict]:
    where = "WHERE e.owner_id = $owner " if owner else ""
    changes = []
    for e in store.run(f"MATCH (e:Episode) {where}"
                       "RETURN e.episode_id AS id, e.title AS title, e.date AS date, "
                       "e.props AS props", {"owner": owner} if owner else {}):
        props = _props_to_obj(e.get("props"))
        files = props.get("files")
        date = str(e.get("date") or props.get("date") or "")
        if not isinstance(files, list) or not files or not date:
            continue
        changes.append({"id": pkns.strip(e.get("id") or ""), "title": e.get("title") or "",
                        "date": date, "head_sha": str(props.get("head_sha") or ""),
                        "files": [normalize_subject_path(f) for f in files if isinstance(f, str)]})
    if not changes:
        return []
    today = _dt.date.today().isoformat()
    out = []
    for r in record_rows:
        if _retired_claim(r, today):
            continue
        props = _props_to_obj(r.get("props"))
        sp = str(props.get("subject_path") or "").strip()
        at = str(props.get("measured_at") or "")
        ref = str(props.get("measured_ref") or "")
        if not sp or not at:
            continue
        reviewed = normalize_time(props.get("reviewed_at"))
        def same_commit(sha: str) -> bool:
            if not (ref and sha):
                return False
            if _SHA.fullmatch(ref) and _SHA.fullmatch(sha):
                return sha.startswith(ref) or ref.startswith(sha)
            return sha == ref
        hits = [c for c in changes
                if c["date"] >= at and not (reviewed and c["date"] <= reviewed)
                and not same_commit(c["head_sha"])
                and any(_path_covers(sp, f) for f in c["files"])]
        if not hits:
            continue
        latest = max(hits, key=lambda c: (c["date"], c["id"]))
        rid = pkns.strip(r.get("id") or "")
        claim = {"id": rid, "title": r.get("title") or rid, "subject_path": sp,
                 "measured_at": at, "measured_ref": ref}
        if reviewed:
            claim["reviewed_at"] = reviewed
        out.append({"claim": claim,
                    "change": {k: latest[k] for k in ("id", "title", "date", "head_sha")},
                    "changes_since": len(hits),
                    "same_day": latest["date"] == at})
    out.sort(key=lambda x: (x["change"]["date"], x["claim"]["id"]), reverse=True)
    return out


def communities(*, owner: str | None = None, cfg=None, store=None,
                member_limit: int | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "communities", "executed": False,
                "communities": [], "community_count": 0}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        _g: dict = {}
        rows, note = _run_algo(store, "leiden", rel_tables=("RELATED_TO",), owner=owner,
                               labels=_LOUVAIN_LABELS,
                               graph_out=_g)
        if rows is None:
            base["note"] = note
            return base
        from . import graph_algo as _ga
        _quality = _ga.community_quality(_g.get("nodes") or [], _g.get("edges") or [],
                                         _g.get("assign") or {})
        scope = _owner_concept_ids(store, owner)
        ambiguous = _ambiguous_algo_ids(rows, scope)
        drop = set(ambiguous)
        dwhere = "WHERE c.owner_id = $owner " if owner else ""
        dparams = {"owner": owner} if owner else None
        drows = store.run("MATCH (c:Concept) " + dwhere +
                          "RETURN c.concept_id AS id, c.domain AS domain", dparams)
        domain_of = {r["id"]: (r.get("domain") or "") for r in drows}
        groups: dict = {}
        for r in rows:
            cid, com = r.get("id"), r.get("value")
            if not cid or com == -1 or cid in drop \
                    or (scope is not None and cid not in scope):
                continue
            groups.setdefault(com, []).append(cid)
        out = []
        for com, members in groups.items():
            dom_counts: dict = {}
            for cid in members:
                d = domain_of.get(cid, "")
                if d:
                    dom_counts[d] = dom_counts.get(d, 0) + 1
            dominant = max(dom_counts.items(), key=lambda kv: (kv[1], kv[0]))[0] \
                if dom_counts else ""
            _ml = _clamp_limit(member_limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
            out.append({"community": com, "size": len(members),
                        "dominant_domain": dominant,
                        "quality": {k: v for k, v in (_quality.get(com) or {}).items()
                                    if k != "size"},
                        "members": sorted(members)[:_ml],
                        "members_truncated": len(members) > _ml})
        out.sort(key=lambda c: (-c["size"], str(c["community"])))
        base.update(executed=True, communities=out, community_count=len(out),
                    algorithm="leiden", ambiguous=ambiguous, ambiguous_count=len(ambiguous))
        if ambiguous:
            base["ambiguous_note"] = (
                "these ids exist in more than one space, so this diagnosis cannot tell "
                "which node is yours and leaves them out of the communities")
    return base


COMMUNITY_REPRESENTATIVE_CAP = 5


def community_context(*, owner: str | None = None, node: str, cfg=None, store=None,
                      member_limit: int | None = None) -> dict:
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "community-context", "executed": False, "node": node,
                "community": None, "size": 0, "dominant_domain": "",
                "representatives": [], "members": [], "members_truncated": False}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        _g: dict = {}
        rows, note = _run_algo(store, "leiden", rel_tables=("RELATED_TO",), owner=owner,
                               labels=_LOUVAIN_LABELS,
                               graph_out=_g)
        if rows is None:
            base["note"] = note
            return base
        scope = _owner_concept_ids(store, owner)
        ambiguous = set(_ambiguous_algo_ids(rows, scope))
        if node in ambiguous:
            base["note"] = (f"{node} exists in more than one space, so this cannot tell "
                            "which node is yours")
            base["ambiguous"] = True
            return base
        assign = {r["id"]: r["value"] for r in rows
                  if r.get("id") and r["id"] not in ambiguous}
        com = assign.get(node)
        if com is None or com == -1 or (scope is not None and node not in scope):
            base["note"] = f"unknown or isolated node: {node}"
            return base
        members = [cid for cid, c in assign.items()
                  if c == com and (scope is None or cid in scope)]

        dwhere = "WHERE c.owner_id = $owner " if owner else ""
        dparams = {"owner": owner} if owner else None
        drows = store.run("MATCH (c:Concept) " + dwhere +
                          "RETURN c.concept_id AS id, c.title AS title, "
                          "c.domain AS domain, c.owner_id AS owner_id", dparams) or []
        title_of = {r["id"]: (r.get("title") or r["id"]) for r in drows}
        domain_of = {r["id"]: (r.get("domain") or "") for r in drows}
        owner_of = {r["id"]: (r.get("owner_id") or "") for r in drows}
        dom_counts: dict = {}
        for cid in members:
            d = domain_of.get(cid, "")
            if d:
                dom_counts[d] = dom_counts.get(d, 0) + 1
        dominant = max(dom_counts.items(), key=lambda kv: (kv[1], kv[0]))[0] \
            if dom_counts else ""

        mrows = store.run(
            "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) WHERE c.concept_id IN $ids "
            "RETURN c.concept_id AS id, count(ch) AS n",
            {"ids": [pkns.key(owner or owner_of.get(cid, ""), cid)
                     for cid in members]}) or []
        mentions = {r["id"]: int(r.get("n") or 0) for r in mrows}
        ranked = sorted(members, key=lambda cid: (-mentions.get(cid, 0), cid))

        reps = []
        day = querybase._today()
        for cid in ranked[:COMMUNITY_REPRESENTATIVE_CAP]:
            ctx = node_context(owner=owner or owner_of.get(cid, ""), node=cid,
                               cfg=cfg, store=store, now=day)
            excerpt = (ctx.get("excerpts") or [{}])[0].get("excerpt", "")
            reps.append({"id": cid, "title": title_of.get(cid, cid),
                        "one_liner": ctx.get("one_liner") or "", "excerpt": excerpt})

        mlim = _clamp_limit(member_limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        rest = ranked[COMMUNITY_REPRESENTATIVE_CAP:]
        member_list = [{"id": cid, "title": title_of.get(cid, cid)}
                       for cid in sorted(rest)[:max(0, mlim - len(reps))]]
        from . import graph_algo as _ga
        _quality = _ga.community_quality(_g.get("nodes") or [], _g.get("edges") or [],
                                         _g.get("assign") or {}).get(com) or {}
        base.update(executed=True, community=com, size=len(members), algorithm="leiden",
                    quality={k: v for k, v in _quality.items() if k != "size"},
                    dominant_domain=dominant, representatives=reps,
                    members=member_list,
                    members_truncated=len(members) > len(reps) + len(member_list))
    return base


def _axiom_ends(rel: str) -> list[tuple[str, str]]:
    return [tuple(p) for p in _schema_gen.AXIOM_EDGE_ENDS.get(rel, ())]


def _axiom_scope(var: str, label: str, owner: str | None) -> str | None:
    if not owner:
        return None
    if _schema_gen.AXIOM_LABELS[label][1]:
        return f"{var}.owner_id = $owner"
    if label == "Domain":
        return (f"EXISTS {{ MATCH ({var})-[:PARENT_OF*0..{_dh.MAX_DEPTH}]->(:Domain)"
                f"<-[:IN_DOMAIN]-(o_{var}) WHERE o_{var}.owner_id = $owner }}")
    return "false"


def _axiom_match(a: str, rel: str, b: str, owner: str | None,
                 tail: str, extra: str = "") -> tuple[str, str, str]:
    ka, kb = _schema_gen.AXIOM_LABELS[a][0], _schema_gen.AXIOM_LABELS[b][0]
    conds = [c for c in (_axiom_scope("a", a, owner), _axiom_scope("b", b, owner), extra) if c]
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    return f"MATCH (a:{a})-[:{rel}]->(b:{b}){tail}{where}", f"a.{ka}", f"b.{kb}"


def _decision_about_entity_count(store, owner: str | None) -> int:
    where = " AND a.owner_id = $owner" if owner else ""
    rows = store.run("MATCH (a:Decision)-[r:TYPED]->(:Entity) "
                     f"WHERE r.type = 'about'{where} RETURN count(r) AS n",
                     {"owner": owner} if owner else {})
    return int(rows[0]["n"]) if rows else 0


def axiom_diagnosis(*, owner: str | None = None, cfg=None, store=None,
                    member_limit: int | None = None, as_of: str | None = None) -> dict:
    started = _dt.datetime.now()
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        base = {"kind": "axiom_diagnosis", "executed": False, "violations": [],
                "violation_count": 0, "counts": {}}
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        rels = _schema_gen.AXIOM_RELATIONS
        params = {"owner": owner} if owner else {}
        found: list[dict] = []

        from . import type_repair

        def add(axiom, rel, ids):
            row = {"axiom": axiom, "relation": rel, "nodes": [pkns.strip(str(i)) for i in ids]}
            found.append({**row, "repair": type_repair.for_axiom_row(row)})

        for rel, ax in rels.items():
            if ax.get("derived"):
                continue
            pairs = _axiom_ends(rel)
            for a, b in pairs:
                if ax.get("irreflexive") and a == b:
                    ka, kb = _schema_gen.AXIOM_LABELS[a][0], _schema_gen.AXIOM_LABELS[b][0]
                    m, ia, ib = _axiom_match(a, rel, b, owner, "", f"a.{ka} = b.{kb}")
                    for r in store.run(m + f" RETURN {ia} AS x", params):
                        add("irreflexive", rel, [r["x"]])
                if (ax.get("asymmetric") or ax.get("symmetric")) and (b, a) in pairs:
                    ka, kb = _schema_gen.AXIOM_LABELS[a][0], _schema_gen.AXIOM_LABELS[b][0]
                    m, ia, ib = _axiom_match(a, rel, b, owner, f", (b)-[:{rel}]->(a)",
                                             f"a.{ka} <> b.{kb}")
                    for r in store.run(m + f" RETURN {ia} AS x, {ib} AS y", params):
                        if (a, str(r["x"])) < (b, str(r["y"])):
                            add("asymmetric" if ax.get("asymmetric") else "symmetric_stored_twice",
                                rel, [r["x"], r["y"]])
            side = ax.get("at_most_one")
            if side:
                for a, b in pairs:
                    m, ia, ib = _axiom_match(a, rel, b, owner, "")
                    one, other = (ib, ia) if side == "parent" else (ia, ib)
                    rows = store.run(m + f" WITH {one} AS x, count(DISTINCT {other}) AS k, "
                                     f"collect(DISTINCT {other}) AS ys WHERE k > 1 "
                                     "RETURN x, ys", params)
                    for r in rows:
                        ys = sorted(str(y) for y in (r["ys"] or []))
                        if len(ys) > 1:
                            add(f"at_most_one_{side}", rel, [r["x"], *ys])
        types_as_of = None
        if owner:
            from . import type_axioms
            typed_found, types_as_of = type_axioms.diagnose(store, owner, as_of=as_of)
            found.extend(typed_found)
        found.sort(key=lambda v: (v["relation"], v["axiom"], v["nodes"]))
        counts: dict[str, int] = {}
        for v in found:
            k = f"{v['relation']}.{v['axiom']}"
            counts[k] = counts.get(k, 0) + 1
        held = _decision_about_entity_count(store, owner)
        lim = _clamp_limit(member_limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        took = (_dt.datetime.now() - started).total_seconds()
        return {"kind": "axiom_diagnosis", "executed": True, "violations": found[:lim],
                "violation_count": len(found), "counts": counts,
                "decision_about_entity_typed": held, "types_as_of": types_as_of,
                "members_truncated": len(found) > lim, "elapsed_ms": round(took * 1000, 1),
                "note": "Stored edges that break a schema axiom. This report never blocks a write."}
