# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns
from store.backend import Seed
from store.querybase import dialect_plan, traversal_plan

from .graph_read import graph_rows_for_ids_plan, seed_lookup_plan, shape_graph
from .query_base import QueryPlan, _RECORD_RELS, _edge_cost, _seed_table, execute, near_nodes


def shortest_path_plan(a_id: str, b_id: str, *, max_depth: int = 6,
                       owner: str | None = None) -> QueryPlan:
    depth = max(1, min(int(max_depth), 8))
    a_label, _ = _seed_table(a_id)
    b_label, _ = _seed_table(b_id)
    rels = "RELATED_TO|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM|RETURNS_TO|SUPERSEDES|TYPED"
    if a_label == b_label == "Record":
        rels = "|".join(_RECORD_RELS)
    return traversal_plan("shortest_path", note=f"all-shortest path (≤{depth})",
                     traversal=("path", (Seed(a_label, a_id), Seed(b_label, b_id)),
                                {"rels": tuple(rels.split("|")), "max_depth": depth,
                                 "owner": owner}))


def _node_seq(ns) -> list[dict]:
    out = []
    for n in ns or []:
        if isinstance(n, dict):
            cid = (n.get("concept_id") or n.get("entity_id") or n.get("decision_id")
                   or n.get("record_id") or n.get("id"))
            if cid:
                out.append({"id": cid, "title": n.get("title") or cid})
    return out


PATH_TIE_EPS = 1e-9
PATH_LIMIT = 25


def weighted_paths(edges: list[dict], a_id: str, b_id: str, *, max_hops: int = 6,
                   limit: int = PATH_LIMIT) -> list[dict]:
    import heapq

    adj: dict[str, dict[str, float]] = {}
    for e in edges or []:
        s, t = e.get("source"), e.get("target")
        if not s or not t or s == t:
            continue
        w = _edge_cost(e)
        for u, v in ((s, t), (t, s)):
            m = adj.setdefault(u, {})
            if v not in m or w < m[v]:
                m[v] = w
    if a_id not in adj or b_id not in adj:
        return []
    hops_cap = max(1, min(int(max_hops), 8))
    INF = float("inf")
    best: dict[tuple[str, int], float] = {(a_id, 0): 0.0}
    pq: list[tuple[float, int, str]] = [(0.0, 0, a_id)]
    while pq:
        d, h, u = heapq.heappop(pq)
        if d > best.get((u, h), INF) + PATH_TIE_EPS or h >= hops_cap:
            continue
        for v in sorted(adj.get(u, {})):
            nd, nh = d + adj[u][v], h + 1
            if nd + PATH_TIE_EPS < best.get((v, nh), INF):
                best[(v, nh)] = nd
                heapq.heappush(pq, (nd, nh, v))
    reached = [c for (n, _h), c in best.items() if n == b_id]
    if not reached:
        return []
    opt = min(reached)
    out: list[dict] = []
    seen_paths: set[tuple[str, ...]] = set()

    def _walk(u: str, h: int, c: float, path: list[str], visited: set[str]) -> None:
        if len(out) >= limit:
            return
        if u == b_id and abs(c - opt) <= PATH_TIE_EPS:
            key = tuple(path)
            if key not in seen_paths:
                seen_paths.add(key)
                out.append({"ids": list(path), "cost": round(c, 6), "length": len(path) - 1})
            return
        if h >= hops_cap:
            return
        for v in sorted(adj.get(u, {})):
            if v in visited:
                continue
            nd, nh = c + adj[u][v], h + 1
            if abs(best.get((v, nh), INF) - nd) > PATH_TIE_EPS or nd > opt + PATH_TIE_EPS:
                continue
            visited.add(v); path.append(v)
            _walk(v, nh, nd, path, visited)
            path.pop(); visited.discard(v)

    _walk(a_id, 0, 0.0, [a_id], {a_id})
    out.sort(key=lambda p: (p["cost"], p["length"], p["ids"]))
    return out[:limit]


def path_candidates_plan(seed: str, *, depth: int = 6,
                         owner: str | None = None) -> QueryPlan:
    depth = max(1, min(int(depth), 8))
    s_label, _ = _seed_table(seed)
    if s_label == "Record":
        return traversal_plan("path_candidates", note=f"weighted-path candidate set (depth={depth})",
                         traversal=("reach", (Seed("Record", seed), depth),
                                    {"rels": _RECORD_RELS, "target_labels": ("Record",),
                                     "owner": owner}))
    return traversal_plan("path_candidates", note=f"weighted-path candidate set (depth={depth})",
                     traversal=("reach", (Seed(s_label, seed), depth),
                                {"target_labels": ("Concept", "Entity", "Decision"),
                                 "owner": owner}))


WEIGHT_HOPS = "hops"
WEIGHT_CONFIDENCE = "confidence"

_NON_CONCEPT_PREFIXES = ("record:", "decision:", "episode:", "domain:", "bridge:")
_NON_PATH_PREFIXES = ("episode:", "domain:", "bridge:")


def _weighted_shortest_path(a_id: str, b_id: str, *, max_depth: int, owner: str | None,
                            cfg, store) -> dict:
    base = {"kind": "shortest_path", "executed": False, "found": False,
            "a": a_id, "b": b_id, "length": None, "paths": [], "count": 0,
            "weight": WEIGHT_CONFIDENCE, "cost": None}
    wrong = [x for x in (a_id, b_id) if x.lower().startswith(_NON_PATH_PREFIXES)]
    if wrong:
        base["executed"] = True
        return _concept_only_refusal(base, wrong)
    ids_res = execute(path_candidates_plan(a_id, depth=max_depth, owner=owner),
                      cfg, store=store)
    if not ids_res.get("executed"):
        base["note"] = ids_res.get("note", "")
        return base
    ids = sorted({a_id, *(r["id"] for r in ids_res.get("rows", []) if r.get("id"))})
    base["executed"] = True
    if b_id not in ids:
        return base
    all_rows: list[dict] = []
    concept_ids = [i for i in ids if _seed_table(i)[0] == "Concept"]
    if concept_ids:
        rows_res = execute(graph_rows_for_ids_plan(concept_ids, owner=owner), cfg, store=store)
        if not rows_res.get("executed"):
            base["executed"] = False
            base["note"] = rows_res.get("note", "")
            return base
        all_rows.extend(rows_res.get("rows", []))
    typed_pairs = (
        ("Entity", "entity_id", "Entity", "entity_id"),
        ("Entity", "entity_id", "Concept", "concept_id"),
        ("Concept", "concept_id", "Entity", "entity_id"),
        ("Entity", "entity_id", "Decision", "decision_id"),
        ("Decision", "decision_id", "Entity", "entity_id"),
    )
    own_ab = " AND a.owner_id = $owner AND b.owner_id = $owner" if owner else ""
    edge_params: dict = {"ids": pkns.keys(owner, ids)}
    if owner:
        edge_params["owner"] = owner
    extra_arms = [
        f"MATCH (a:{sl})-[r:TYPED]->(b:{dl}) WHERE a.{sp} IN $ids AND b.{dp} IN $ids{own_ab} "
        f"RETURN a.{sp} AS id, a.title AS label, b.{dp} AS target, b.title AS target_label, "
        "r.type AS rel, r.confidence AS confidence"
        for sl, sp, dl, dp in typed_pairs
    ]
    if any(_seed_table(i)[0] == "Decision" for i in ids):
        dec_pairs = (
            ("Decision", "decision_id", "Concept", "concept_id", "RELATED_TO|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM"),
            ("Concept", "concept_id", "Decision", "decision_id", "RELATED_TO|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM"),
            ("Decision", "decision_id", "Decision", "decision_id", "RELATED_TO|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM|SUPERSEDES"),
        )
        extra_arms.extend(
            f"MATCH (a:{sl})-[r:{rels}]->(b:{dl}) WHERE a.{sp} IN $ids AND b.{dp} IN $ids{own_ab} "
            f"RETURN a.{sp} AS id, a.title AS label, b.{dp} AS target, b.title AS target_label, "
            "{rel} AS rel, r.confidence AS confidence"
            for sl, sp, dl, dp, rels in dec_pairs
        )
    if any(_seed_table(i)[0] == "Record" for i in ids):
        extra_arms.append(
            f"MATCH (a:Record)-[r:{'|'.join(_RECORD_RELS)}]->(b:Record) "
            f"WHERE a.record_id IN $ids AND b.record_id IN $ids{own_ab} "
            "RETURN a.record_id AS id, a.title AS label, b.record_id AS target, "
            "b.title AS target_label, {rel} AS rel, r.confidence AS confidence")
    joined = " UNION ALL ".join(extra_arms)
    extra_res = execute(dialect_plan("weighted_path_edges",
                                     lambda rt: joined.replace("{rel}", rt("r")),
                                  edge_params,
                                  note="TYPED, decision and record edges for weighted path"),
                        cfg, store=store)
    if not extra_res.get("executed"):
        base["executed"] = False
        base["note"] = extra_res.get("note", "")
        return base
    all_rows.extend(extra_res.get("rows", []))
    shaped = shape_graph(all_rows)
    keep = set(ids)
    edges = [e for e in shaped["edges"] if e["source"] in keep and e["target"] in keep]
    title_of = {n["id"]: n.get("label") or n["id"] for n in shaped["nodes"]}
    paths = weighted_paths(edges, a_id, b_id, max_hops=max_depth)
    if not paths:
        return base
    base.update(found=True, count=len(paths), cost=paths[0]["cost"],
                length=paths[0]["length"],
                paths=[{"ids": p["ids"], "titles": [title_of.get(i, i) for i in p["ids"]],
                        "length": p["length"], "cost": p["cost"]} for p in paths])
    return base


def _record_pair_refusal(base: dict, a_id: str, b_id: str) -> dict:
    rec = a_id if a_id.lower().startswith("record:") else b_id
    other = b_id if rec == a_id else a_id
    base["executed"] = True
    base["error"] = (f"a record paths only to another record: {rec} cannot path to {other}")
    base["hint"] = ("A record walks only to other records (relates_to, derives_from, supersedes); "
                    "what it attaches to is not a path edge, and a path between other nodes never "
                    "passes through a record. Use vinc_neighbors on the record to see what it "
                    "attaches to, then path between those nodes.")
    return base


def _concept_only_refusal(base: dict, wrong: list[str]) -> dict:
    base["error"] = ("this tool walks the concept, decision, entity and record layer only: "
                     + ", ".join(wrong) + " is not a pathable node id")
    base["hint"] = ("Shortest paths are computed between `concept:`, `decision:` and open entity "
                    "nodes (using concept relations and TYPED edges), and between records through "
                    "relates_to, derives_from and supersedes. An episode, bridge or domain attaches "
                    "to nodes rather than sitting on the path graph, so it can never be an endpoint "
                    "here even when it exists and is well connected. Use vinc_neighbors on that id "
                    "to see what it attaches to, then path between those nodes.")
    return base


def _unknown_node_refusal(base: dict, missing: list[str], *, owner, store) -> dict:
    base["error"] = "unknown node: " + ", ".join(missing)
    cands = [c for x in missing for c in near_nodes(store, x, owner=owner)]
    base["hint"] = ("Node ids are exact and type-prefixed (e.g. `concept:view`). "
                    + ("Did you mean: "
                       + ", ".join(dict.fromkeys(c["id"] for c in cands)) + "? "
                       if cands else "")
                    + "Use vinc_search to find the id first.")
    if cands:
        base["candidates"] = cands[:3]
    return base


def _probe_node(x: str, *, owner, cfg, store) -> dict | None:
    probe = execute(seed_lookup_plan(x, owner=owner), cfg, store=store)
    if not probe.get("executed"):
        return {"_unknown": True, "note": probe.get("note", "")}
    return next((r for r in probe.get("rows", []) if r.get("id") == x), None)


def _same_endpoint_path(x: str, *, weight: str, owner, cfg, store) -> dict:
    base = {"kind": "shortest_path", "executed": True, "found": False,
            "a": x, "b": x, "length": None, "paths": [], "count": 0, "weight": weight}
    if weight == WEIGHT_CONFIDENCE:
        base["cost"] = None
    if x.lower().startswith(_NON_PATH_PREFIXES):
        return _concept_only_refusal(base, [x])
    row = _probe_node(x, owner=owner, cfg=cfg, store=store)
    if row is not None and row.get("_unknown"):
        base["executed"] = False
        base["note"] = row.get("note", "")
        return base
    if row is None:
        return _unknown_node_refusal(base, [x], owner=owner, store=store)
    if _seed_table(x)[0] not in ("Concept", "Entity", "Decision", "Record"):
        return _concept_only_refusal(base, [x])
    path = {"ids": [x], "titles": [row.get("title") or x], "length": 0}
    if weight == WEIGHT_CONFIDENCE:
        path["cost"] = 0.0
        base["cost"] = 0.0
    base.update(found=True, length=0, paths=[path], count=1)
    return base


def shortest_path(a_id: str, b_id: str, *, max_depth: int = 6,
                  owner: str | None = None, weight: str = WEIGHT_HOPS,
                  cfg=None, store=None, entity_type=None, rel_type=None, infer=None, include_inferred=None, as_of=None) -> dict:
    from . import type_reads
    if type_reads.asked(entity_type, rel_type, infer, include_inferred):
        return type_reads.dispatch(shortest_path, locals(), ("a_id", "b_id"), lambda st, spec, res: type_reads.path_apply(st, owner, a_id, b_id, res, spec, max_depth), drop_as_of=True)
    if as_of not in (None, ""):
        raise ValueError("as_of on shortest_path requires a type parameter (entity_type, rel_type, infer, or include_inferred)")
    confidence = (weight or "").strip().lower() == WEIGHT_CONFIDENCE
    if a_id == b_id:
        return _same_endpoint_path(a_id, weight=WEIGHT_CONFIDENCE if confidence
                                   else WEIGHT_HOPS, owner=owner, cfg=cfg, store=store)
    records = sum(x.lower().startswith("record:") for x in (a_id, b_id))
    if records == 1 and not any(x.lower().startswith(_NON_PATH_PREFIXES) for x in (a_id, b_id)):
        base = {"kind": "shortest_path", "found": False, "a": a_id, "b": b_id, "length": None,
                "paths": [], "count": 0,
                "weight": WEIGHT_CONFIDENCE if confidence else WEIGHT_HOPS}
        if confidence:
            base["cost"] = None
        return _record_pair_refusal(base, a_id, b_id)
    if confidence:
        return _weighted_shortest_path(a_id, b_id, max_depth=max_depth, owner=owner,
                                       cfg=cfg, store=store)
    res = execute(shortest_path_plan(a_id, b_id, max_depth=max_depth, owner=owner),
                  cfg, store=store)
    base = {"kind": "shortest_path", "executed": res.get("executed", False),
            "found": False, "a": a_id, "b": b_id, "length": None,
            "paths": [], "count": 0, "weight": WEIGHT_HOPS}
    if not res.get("executed"):
        base["note"] = res.get("note", "")
        return base
    keys = ("record_id",) if records == 2 else ("concept_id", "entity_id", "decision_id")
    seqs = []
    for r in res.get("rows", []):
        ns = r.get("ns") or []
        if not ns or any(not (isinstance(n, dict) and any(n.get(k) for k in keys)) for n in ns):
            continue
        seq = _node_seq(ns)
        if len(seq) >= 2:
            seqs.append({"ids": [s["id"] for s in seq],
                         "titles": [s["title"] for s in seq],
                         "length": len(seq) - 1})
    uniq: dict = {}
    for s in sorted(seqs, key=lambda s: (s["length"], s["ids"])):
        uniq.setdefault(tuple(s["ids"]), s)
    paths = list(uniq.values())
    if paths:
        paths = [p for p in paths if p["length"] == paths[0]["length"]]
    base.update(found=bool(paths), paths=paths, count=len(paths),
                length=paths[0]["length"] if paths else None)
    if not paths:
        wrong = [x for x in (a_id, b_id) if x.lower().startswith(_NON_PATH_PREFIXES)]
        if wrong:
            return _concept_only_refusal(base, wrong)
        missing = [x for x in (a_id, b_id)
                   if _probe_node(x, owner=owner, cfg=cfg, store=store) is None]
        if missing:
            return _unknown_node_refusal(base, missing, owner=owner, store=store)
        base["error"] = f"no path within max_depth={max_depth}"
        base["hint"] = ("Both nodes exist but nothing connects them within this "
                        "depth. Raise `max_depth`, or use vinc_neighbors on each "
                        "end to see what they do connect to.")
    return base
