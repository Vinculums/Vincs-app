# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt
import itertools

from store import validity
from store import failure_codes as fc, hub_contract, path_index, pkns
from store.backend import open_store, rel_type
from store.config import load_config
from store.querybase import QueryPlan, _props_to_obj, execute

from .diagnose import MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX, _clamp_limit, _path_covers, _retired_claim
from .graph_rank import attach_ppr
from .graph_read import (
    _GRAPH_READ_PLANS,
    _order_graph_result,
    decision_seed_rows_plan,
    graph_rows_for_ids_plan,
    record_relation_rows_plan,
    record_rows_plan,
    record_subgraph_ids_plan,
    seed_lookup_plan,
    shape_graph,
    subgraph_ids_plan,
)
from .node_schema import normalize_subject_path, split_subject
from .query_base import (
    _DIRECTED_RELS,
    _GRAPH_READ_PAIRS,
    _REVERSED_RELS,
    _SEMANTIC_PK,
    _store_scope,
    near_nodes,
)


DECIDE_PATHS_MAX = hub_contract.DECIDE_PATHS_MAX
_GATE_MATCH_ORDER = {"exact": 0, "directory": 1, "related": 2}


def _gate_subjects(props: dict, keys: tuple[str, ...] = ("subject_path",)) -> list[str]:
    values = []
    for key in keys:
        raw = props.get(key)
        for v in raw if isinstance(raw, list) else [raw]:
            if isinstance(v, str):
                values.append(v.partition("#")[0] if key == "code_ref" else v)
    return [s for s in dict.fromkeys(normalize_subject_path(v) for v in values) if s]


def _gate_validity(valid_from: str, today: str) -> str:
    return "not_yet" if valid_from and valid_from[:10] > today else "current"


def decide_paths(paths, *, owner: str | None = None, cfg=None, store=None,
                 limit: int | None = None) -> dict:
    base = {"kind": "decide_paths", "executed": False, "verdict": "pass", "paths": [],
            "path_count": 0, "flagged_paths": 0, "governing_count": 0,
            "retired_excluded": 0, "results_excluded": 0, "unqualified_paths": []}
    if (not isinstance(paths, list) or not paths
            or any(not isinstance(p, str) or not p.strip() for p in paths)):
        base["error"] = "invalid paths: send a nonempty list of repo:path strings"
        base[fc.KEY] = fc.INVALID_PATHS
        return base
    touched = list(dict.fromkeys(normalize_subject_path(p) for p in paths))
    if len(touched) > DECIDE_PATHS_MAX:
        base["error"] = (f"invalid paths: at most {DECIDE_PATHS_MAX} paths per call; "
                         "split the list")
        base[fc.KEY] = fc.INVALID_PATHS
        return base
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        today = _dt.date.today().isoformat()
        params = {"owner": owner} if owner else {}
        anchors: list[dict] = []
        retired = results = 0
        record_rows, decision_rows = _gate_candidates(store, touched, owner, params)
        for r in record_rows:
            props = _props_to_obj(r.get("props"))
            subjects = _gate_subjects(props, ("subject_path", "code_ref"))
            if not subjects:
                continue
            if _retired_claim(r, today):
                retired += 1
                continue
            if props.get("claim_kind") == "result":
                results += 1
                continue
            rid = pkns.strip(r.get("id") or "")
            anchors.append({"id": rid, "kind": "record", "title": r.get("title") or rid,
                            "subjects": subjects,
                            "valid_from": str(r.get("valid_from") or ""),
                            "valid_until": str(r.get("valid_until") or ""),
                            "measured_at": str(props.get("measured_at") or ""),
                            "measured_ref": str(props.get("measured_ref") or "")})
        for d in decision_rows:
            props = _props_to_obj(d.get("props"))
            subjects = _gate_subjects(props, ("subject_path", "code_ref"))
            if not subjects:
                continue
            if _retired_claim(d, today):
                retired += 1
                continue
            did = pkns.strip(d.get("id") or "")
            anchors.append({"id": did, "kind": "decision", "title": d.get("title") or did,
                            "subjects": subjects,
                            "valid_from": str(d.get("valid_from") or ""),
                            "valid_until": str(d.get("valid_until") or "")})

        def item(node: dict, match: str, **extra) -> dict:
            out = {"id": node["id"], "kind": node["kind"], "title": node["title"],
                   "match": match, **extra,
                   "valid_from": node["valid_from"], "valid_until": node["valid_until"],
                   "validity": _gate_validity(node["valid_from"], today)}
            for k in ("measured_at", "measured_ref"):
                if node.get(k):
                    out[k] = node[k]
            return out

        hits: dict[str, dict[str, dict]] = {p: {} for p in touched}
        for p in touched:
            for a in anchors:
                covering = [s for s in a["subjects"] if _path_covers(s, p)]
                subject = p if p in covering else next(iter(covering), None)
                if subject is not None:
                    hits[p][a["id"]] = item(a, "exact" if subject == p else "directory",
                                            subject_path=subject)
        related, related_note = _gate_related_decisions(
            store, sorted({i for h in hits.values() for i in h}), owner=owner, today=today)
        for p in touched:
            for via in sorted(hits[p], key=lambda i: (_GATE_MATCH_ORDER[hits[p][i]["match"]], i)):
                for dec in related.get(via, []):
                    if dec["id"] not in hits[p]:
                        hits[p][dec["id"]] = item(dec, "related", via=via,
                                                  relation=dec["relation"])
        lim = _clamp_limit(limit, MEMBER_LIMIT_DEFAULT, MEMBER_LIMIT_MAX)
        out_paths, governing = [], set()
        for p in touched:
            rows = sorted(hits[p].values(), key=lambda x: x["id"])
            rows.sort(key=lambda x: x.get("measured_at", ""), reverse=True)
            rows.sort(key=lambda x: (_GATE_MATCH_ORDER[x["match"]], x["kind"] != "decision"))
            governing.update(x["id"] for x in rows)
            out_paths.append({"path": p, "governed_by": rows[:lim], "count": len(rows),
                              "truncated": len(rows) > lim})
        flagged = sum(1 for x in out_paths if x["count"])
        base.update(executed=True, verdict="flag" if flagged else "pass", paths=out_paths,
                    path_count=len(touched), flagged_paths=flagged,
                    governing_count=len(governing), retired_excluded=retired,
                    results_excluded=results,
                    unqualified_paths=[p for p in touched if not split_subject(p)[0]],
                    scanned={"records": len(record_rows), "decisions": len(decision_rows)})
        if related_note:
            base["related_note"] = related_note
        if base["unqualified_paths"]:
            base["unqualified_note"] = ("these paths name no repository, so they only match "
                                        "claims that name none either; send repo:path")
    return base


_RECORD_COLS = ("n.record_id AS id, n.title AS title, n.props AS props, "
                + validity.expr("n", "from") + " AS valid_from, " + validity.expr("n", "until") + " AS valid_until")
_DECISION_COLS = ("n.decision_id AS id, n.title AS title, n.props AS props, "
                  + validity.expr("n", "from") + " AS valid_from, " + validity.expr("n", "until") + " AS valid_until")


def _gate_candidates(store, touched: list[str], owner: str | None,
                     params: dict) -> tuple[list[dict], list[dict]]:
    own = "WHERE n.owner_id = $owner " if owner else ""
    if path_index.enabled(store) and (owner or not pkns.enabled()):
        keys = sorted({path_index.key(owner, step) for p in touched
                       for step in path_index.chain(p)})
        q = ("UNWIND $keys AS k MATCH (p:Path {{key: k}})<-[:GOVERNS]-(n:{label}) " + own
             + "RETURN DISTINCT {cols}")
        args = {**params, "keys": keys}
        return (store.run(q.format(label="Record", cols=_RECORD_COLS), args) or [],
                store.run(q.format(label="Decision", cols=_DECISION_COLS), args) or [])
    return (store.run("MATCH (n:Record) " + own + "RETURN " + _RECORD_COLS, params) or [],
            store.run("MATCH (n:Decision) " + own + "RETURN " + _DECISION_COLS, params) or [])


def _gate_related_decisions(store, ids: list[str], *, owner: str | None,
                            today: str) -> tuple[dict[str, list[dict]], str]:
    out: dict[str, list[dict]] = {}
    if not ids:
        return out, ""
    rels = "|".join(_GRAPH_READ_PAIRS.get(
        ("Decision", "decision_id", "Decision", "decision_id"), ()))
    own = " AND s.owner_id = $owner AND d.owner_id = $owner" if owner else ""
    ret = ("RETURN s.{spk} AS via, d.decision_id AS id, d.title AS title, d.props AS props, "
           + validity.expr("d", "from") + " AS valid_from, " + validity.expr("d", "until") + " AS valid_until, "
           "{rel} AS relation")
    arms = [("MATCH (s:Record)-[e:ATTACHES_TO]->(d:Decision) "
             f"WHERE s.record_id IN $ids{own} "
             + ret.format(spk="record_id", rel="e.type"))]
    if rels:
        arms.append(f"MATCH (s:Decision)-[e:{rels}]->(d:Decision) "
                    f"WHERE s.decision_id IN $ids{own} "
                    + ret.format(spk="decision_id", rel=rel_type(store, "e")))
        arms.append(f"MATCH (d:Decision)-[e:{rels}]->(s:Decision) "
                    f"WHERE s.decision_id IN $ids{own} "
                    + ret.format(spk="decision_id", rel=rel_type(store, "e")))
    params: dict = {"ids": pkns.keys(owner, ids)}
    if owner:
        params["owner"] = owner
    failed = 0
    for cypher in arms:
        try:
            rows = store.run(cypher, params) or []
        except Exception:      # noqa: BLE001 — 증강 팔 하나의 실패가 문 전체를 죽이지 않는다
            failed += 1
            continue
        for row in rows:
            if _retired_claim(row, today):
                continue
            did = pkns.strip(row.get("id") or "")
            via = pkns.strip(row.get("via") or "")
            if not did or did == via:
                continue
            out.setdefault(via, []).append({
                "id": did, "kind": "decision", "title": row.get("title") or did,
                "relation": str(row.get("relation") or "").lower(),
                "valid_from": str(row.get("valid_from") or ""),
                "valid_until": str(row.get("valid_until") or "")})
    for via, decs in out.items():
        seen: dict[str, dict] = {}
        for dec in sorted(decs, key=lambda x: (x["id"], x["relation"])):
            seen.setdefault(dec["id"], dec)
        out[via] = list(seen.values())
    note = (f"{failed} of {len(arms)} relation lookups failed; decisions one hop from the "
            "matched claims may be missing" if failed else "")
    return out, note


def decide_topic_resolve_plan(topic: str, *, owner: str | None = None,
                              label: str = "Concept") -> QueryPlan:
    params: dict = {"topic": topic, "tkey": pkns.key(owner, topic)}
    pk = {**_SEMANTIC_PK, "Record": "record_id"}[label]
    where = (f"(c.{pk} = $tkey "
             "OR lower(coalesce(c.title,'')) = lower($topic))")
    if owner:
        where += " AND c.owner_id = $owner"
        params["owner"] = owner
    cypher = f"MATCH (c:{label}) WHERE {where} RETURN c.{pk} AS id LIMIT 1"
    return QueryPlan("decide_resolve", cypher, params,
                     note=f"resolve topic → {label.lower()} seed")


def decide(topic: str, *, depth: int = 2, owner: str | None = None,
           cfg=None, store=None) -> dict:
    base = {"kind": "decide", "executed": False, "topic": topic, "depth": depth,
            "found": False, "nodes": [], "edges": [], "conflicts": [],
            "cross_domain": []}
    res = execute(decide_topic_resolve_plan(topic, owner=owner), cfg, store=store)
    if not res.get("executed"):
        base["note"] = res.get("note", "")
        return base
    base["executed"] = True
    seed_label = "Concept"
    seed = next((r["id"] for r in res.get("rows", []) if r.get("id")), None)
    if not seed:
        dres = execute(decide_topic_resolve_plan(topic, owner=owner, label="Decision"),
                       cfg, store=store)
        seed = next((r["id"] for r in dres.get("rows", []) if r.get("id")), None)
        seed_label = "Decision"
    if not seed:
        rres = execute(decide_topic_resolve_plan(topic, owner=owner, label="Record"),
                       cfg, store=store)
        seed = next((r["id"] for r in rres.get("rows", []) if r.get("id")), None)
        seed_label = "Record"
    if not seed:
        cands = near_nodes(store, topic, owner=owner)
        base["note"] = f"topic not found: {topic}"
        base["error"] = f"topic not found: {topic}"
        base["hint"] = ("`topic` matches exactly on a concept, decision or record id "
                        "(e.g. `concept:view`), or a full concept, decision or record title "
                        "— not a substring. "
                        + ("Did you mean: " + ", ".join(c["id"] for c in cands) + "? "
                           if cands else "")
                        + "Use vinc_search to find the id first.")
        if cands:
            base["candidates"] = cands
        return base
    base["found"] = True
    ids_res = execute(record_subgraph_ids_plan(seed, depth=depth, owner=owner)
                      if seed_label == "Record" else
                      subgraph_ids_plan(seed, depth=depth, owner=owner, seed_label=seed_label),
                      cfg, store=store)
    ids = sorted({seed, *(r["id"] for r in ids_res.get("rows", []) if r.get("id"))})
    rows_res = execute(graph_rows_for_ids_plan(ids, owner=owner), cfg, store=store)
    rows = list(rows_res.get("rows", []))
    keep = set(ids)
    if seed_label == "Decision":
        sr = execute(seed_lookup_plan(seed, owner=owner), cfg, store=store)
        rows += [{**r, "label": r.get("title"), "kind": "decision"}
                 for r in sr.get("rows", [])]
        for plan in (decision_seed_rows_plan(
                         seed, owner=owner,
                         rels="ABOUT|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM"),
                     decision_seed_rows_plan(seed, owner=owner, outgoing=False)):
            rows += execute(plan, cfg, store=store).get("rows", [])
    elif seed_label == "Record":
        sr = execute(seed_lookup_plan(seed, owner=owner), cfg, store=store)
        rows += [{**r, "label": r.get("title"), "kind": "record"}
                 for r in sr.get("rows", [])]
        rows += execute(record_relation_rows_plan(ids, owner=owner), cfg,
                        store=store).get("rows", [])
        if owner:
            att = execute(record_rows_plan(owner=owner, ids=ids), cfg, store=store)
            for r in att.get("rows", []) if att.get("executed") else []:
                rows.append(r)
                if r.get("target"):
                    keep.add(r["target"])
    elif owner:
        for plan_fn in _GRAPH_READ_PLANS:
            ax = execute(plan_fn(owner=owner, ids=ids), cfg, store=store)
            if not ax.get("executed"):
                continue
            for r in ax.get("rows", []):
                rows.append(r)
                if r.get("id"):
                    keep.add(r["id"])
                if r.get("target"):
                    keep.add(r["target"])
    shaped = shape_graph(rows)
    shaped["edges"] = [e for e in shaped["edges"] if e["source"] in keep and e["target"] in keep]
    shaped["nodes"] = [n for n in shaped["nodes"] if n["id"] in keep]
    attach_ppr(shaped, [seed])
    _order_graph_result(shaped)
    dec_res = execute(decisions_about_plan(ids, owner=owner), cfg, store=store)
    decisions = list(dec_res.get("rows", [])) if dec_res.get("executed") else []
    decisions, retired = _current_decisions(decisions, _dt.date.today().isoformat())
    conflicts, cut = _decide_conflicts(shaped["edges"], decisions)
    out = {**base, "nodes": shaped["nodes"], "edges": shaped["edges"],
           "conflicts": conflicts,
           "cross_domain": [{"source": e["source"], "target": e["target"],
                             "type": e["type"]}
                            for e in shaped["edges"] if e.get("cross_domain")]}
    if cut:
        out["conflicts_truncated"] = True
    if retired:
        out["retired_decisions_excluded"] = retired
    return out


def decisions_about_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = "c.concept_id IN $ids"
    if owner:
        where += " AND c.owner_id = $owner AND d.owner_id = $owner"
        params["owner"] = owner
    cypher = (f"MATCH (d:Decision)-[:ABOUT]->(c:Concept) WHERE {where} "
              "RETURN d.decision_id AS id, d.title AS title, c.concept_id AS subject, "
              "d.props AS props, " + validity.expr("d", "until") + " AS valid_until")
    return QueryPlan("decisions_about", cypher, params,
                     note="decisions attached to the id set")


def _current_decisions(rows: list[dict], today: str) -> tuple[list[dict], int]:
    keep: list[dict] = []
    retired = 0
    for r in rows:
        until = r.get("valid_until")
        if until is None:
            props = _props_to_obj(r.get("props")) or {}
            until = props.get("valid_until") if isinstance(props, dict) else None
        if _retired_claim({"valid_until": until}, today):
            retired += 1
            continue
        keep.append(r)
    return keep, retired


_CONFLICT_CAP = 50


def _decide_conflicts(edges: list[dict],
                      decisions: list[dict]) -> tuple[list[dict], bool]:
    structural = _flow_conflicts(edges)
    by_title_out: list[dict] = []
    same_subject: list[dict] = []

    by_subject: dict[str, set[str]] = {}
    titles: dict[str, str] = {}
    for r in decisions:
        did, subj = str(r.get("id") or ""), str(r.get("subject") or "")
        if not did or not subj:
            continue
        by_subject.setdefault(subj, set()).add(did)
        titles[did] = str(r.get("title") or "")
    for subj, dec_ids in sorted(by_subject.items()):
        for a, b in itertools.combinations(sorted(dec_ids), 2):
            same_subject.append({"source": a, "target": b, "type": "ABOUT",
                                 "reason": "decisions_on_same_subject", "subject": subj})

    by_title: dict[str, set[str]] = {}
    for did, title in titles.items():
        key = " ".join(title.split()).casefold()
        if key:
            by_title.setdefault(key, set()).add(did)
    for key, dec_ids in sorted(by_title.items()):
        if len(dec_ids) < 2:
            continue
        for a, b in itertools.combinations(sorted(dec_ids), 2):
            by_title_out.append({"source": a, "target": b, "type": "",
                                 "reason": "duplicate_decision_title", "title": titles[a]})

    out = structural + by_title_out + same_subject
    return out[:_CONFLICT_CAP], len(out) > _CONFLICT_CAP


def _flow_conflicts(edges: list[dict]) -> list[dict]:
    flow: dict[tuple[str, str], set[str]] = {}
    for e in edges:
        rel = str(e.get("type") or "")
        s, t = str(e.get("source") or ""), str(e.get("target") or "")
        if rel not in _DIRECTED_RELS or not s or not t or s == t:
            continue
        u, v = (t, s) if rel in _REVERSED_RELS else (s, t)
        flow.setdefault((u, v), set()).add(rel)

    out: list[dict] = []
    for (s, t), fwd in sorted(flow.items()):
        back = flow.get((t, s))
        if back and s < t:
            out.append({"source": s, "target": t, "type": sorted(fwd)[0],
                        "reason": "opposite_direction",
                        "reverse_type": sorted(back)[0]})

    succ: dict[str, list[str]] = {}
    for (u, v) in flow:
        succ.setdefault(u, []).append(v)
        succ.setdefault(v, [])
    for k in succ:
        succ[k].sort()
    for comp in _strongly_connected(succ):
        if len(comp) < 3:
            continue
        members = sorted(comp)
        path = _shortest_cycle(members[0], succ, set(members))
        out.append({"source": path[0], "target": path[1],
                    "type": sorted(flow[(path[0], path[1])])[0],
                    "reason": "cycle", "nodes": path, "members": members})
    return out


def _strongly_connected(succ: dict[str, list[str]]) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    comps: list[list[str]] = []
    counter = 0
    for root in sorted(succ):
        if root in index:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, i = work[-1]
            nbrs = succ.get(node, [])
            if i < len(nbrs):
                work[-1] = (node, i + 1)
                nxt = nbrs[i]
                if nxt not in index:
                    index[nxt] = low[nxt] = counter
                    counter += 1
                    stack.append(nxt)
                    on_stack.add(nxt)
                    work.append((nxt, 0))
                elif nxt in on_stack:
                    low[node] = min(low[node], index[nxt])
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                comps.append(comp)
    comps.sort(key=lambda c: min(c))
    return comps


def _shortest_cycle(start: str, succ: dict[str, list[str]], within: set[str]) -> list[str]:
    prev: dict[str, str] = {}
    queue = [start]
    seen = {start}
    head = 0
    while head < len(queue):
        node = queue[head]
        head += 1
        for nxt in succ.get(node, []):
            if nxt not in within:
                continue
            if nxt == start:
                path = [node]
                while path[-1] != start:
                    path.append(prev[path[-1]])
                return list(reversed(path))
            if nxt not in seen:
                seen.add(nxt)
                prev[nxt] = node
                queue.append(nxt)
    return [start]
