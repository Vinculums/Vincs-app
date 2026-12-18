# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt

from store import pkns
from store.querybase import dialect_plan

from .query_base import QueryPlan, _edge_cost, execute


PPR_EDGE_WEIGHTS = {
    "CONNECTS": 2.0,
    "PREREQUISITE_OF": 1.5, "DERIVES_FROM": 1.5, "INHERITS_FROM": 1.5,
}
PPR_DEFAULT_WEIGHT = 1.0


def ppr_scores(nodes: list[dict], edges: list[dict], seeds: list[str], *,
               alpha: float = 0.15, iters: int = 30,
               edge_weights: dict | None = None) -> dict[str, float]:
    ids = [n["id"] for n in nodes if n.get("id")]
    if not ids:
        return {}
    idx = {nid: i for i, nid in enumerate(ids)}
    n = len(ids)
    ew = {**PPR_EDGE_WEIGHTS, **(edge_weights or {})}
    out: list[dict[int, float]] = [dict() for _ in range(n)]
    for e in edges or []:
        s, t = e.get("source"), e.get("target")
        if s not in idx or t not in idx or s == t:
            continue
        w = ew.get(e.get("type") or "", PPR_DEFAULT_WEIGHT)
        si, ti = idx[s], idx[t]
        out[si][ti] = out[si].get(ti, 0.0) + w
        out[ti][si] = out[ti].get(si, 0.0) + w
    seed_idx = [idx[s] for s in seeds if s in idx]
    p = [0.0] * n
    if seed_idx:
        for i in seed_idx:
            p[i] = 1.0 / len(seed_idx)
    else:
        for i in range(n):
            p[i] = 1.0 / n
    r = list(p)
    for _ in range(max(1, int(iters))):
        nr = [alpha * p[i] for i in range(n)]
        dangling = 0.0
        for i in range(n):
            deg = sum(out[i].values())
            if deg <= 0:
                dangling += r[i]
                continue
            share = (1.0 - alpha) * r[i]
            for j, w in out[i].items():
                nr[j] += share * (w / deg)
        if dangling:
            for i in range(n):
                nr[i] += (1.0 - alpha) * dangling * p[i]
        r = nr
    total = sum(r) or 1.0
    return {ids[i]: r[i] / total for i in range(n)}


PPR_RECENCY_HALF_LIFE_DAYS = 90.0
PPR_RECENCY_WEIGHT = 0.5


def _node_date(ts: str | None) -> _dt.date | None:
    v = (ts or "").strip()
    if len(v) < 10:
        return None
    try:
        return _dt.date.fromisoformat(v[:10])
    except ValueError:
        return None


def ppr_recent(nodes: list[dict], scores: dict[str, float], *,
               half_life_days: float = PPR_RECENCY_HALF_LIFE_DAYS,
               weight: float = PPR_RECENCY_WEIGHT) -> dict[str, float]:
    hl = max(1e-6, float(half_life_days))
    w = min(1.0, max(0.0, float(weight)))
    dates = {nd.get("id"): _node_date(nd.get("ts")) for nd in nodes}
    newest = max((d for d in dates.values() if d), default=None)
    rec: dict[str, float | None] = {
        nid: None if d is None else 0.5 ** ((newest - d).days / hl)
        for nid, d in dates.items()}
    known = [v for v in rec.values() if v is not None]
    neutral = sum(known) / len(known) if known else 1.0
    raw = {nid: scores.get(nid, 0.0) * ((1.0 - w) + w * (neutral if r is None else r))
           for nid, r in rec.items() if nid}
    total = sum(raw.values()) or 1.0
    return {nid: v / total for nid, v in raw.items()}


def attach_ppr(shaped: dict, seeds: list[str], *, alpha: float = 0.15,
               iters: int = 30, recent: bool = False) -> dict:
    nodes = shaped.get("nodes") or []
    if not nodes:
        return shaped
    scores = ppr_scores(nodes, shaped.get("edges") or [], seeds,
                        alpha=alpha, iters=iters)
    mixed = ppr_recent(nodes, scores) if recent else {}
    for nd in nodes:
        nd["ppr"] = round(scores.get(nd.get("id"), 0.0), 6)
        if recent:
            nd["ppr_recent"] = round(mixed.get(nd.get("id"), 0.0), 6)
    return shaped


def prize_subgraph(nodes: list[dict], edges: list[dict], prizes: dict[str, float],
                   root: str, budget: int) -> list[str]:
    ids = {n.get("id") for n in nodes if n.get("id")}
    if root not in ids:
        return []
    adj: dict[str, dict[str, float]] = {i: {} for i in ids}
    for e in edges or []:
        a, b = e.get("source"), e.get("target")
        if a in ids and b in ids and a != b:
            c = _edge_cost(e)
            adj[a][b] = min(c, adj[a].get(b, c))
            adj[b][a] = min(c, adj[b].get(a, c))
    chosen = [root]
    inside = {root}
    frontier: dict[str, float] = dict(adj[root])
    while frontier and len(chosen) < max(1, int(budget)):
        best = min(frontier, key=lambda v: (-prizes.get(v, 0.0), frontier[v], v))
        chosen.append(best)
        inside.add(best)
        frontier.pop(best)
        for u, c in adj[best].items():
            if u not in inside:
                frontier[u] = min(c, frontier.get(u, c))
    return chosen


PRIZE_REACH_CAP = 600


def concept_edge_ids_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = "c.concept_id IN $ids AND d.concept_id IN $ids"
    if owner:
        where += " AND c.owner_id = $owner AND d.owner_id = $owner"
        params["owner"] = owner
    render = lambda rt: (f"MATCH (c:Concept)-[r]->(d:Concept) WHERE {where} "  # noqa: E731
                         "RETURN c.concept_id AS source, d.concept_id AS target, "
                         f"{rt('r')} AS type, r.confidence AS confidence")
    return dialect_plan("concept_edge_ids", render, params,
                     note="concept to concept edges inside the id set (ids only)")


def _prize_pick(seed: str, reach_rows: list[dict], max_nodes: int, *, owner: str,
                cfg, store) -> tuple[list[str] | None, str]:
    ids = sorted({seed, *(r["id"] for r in reach_rows)})
    res = execute(concept_edge_ids_plan(ids, owner=owner), cfg, store=store)
    if not res.get("executed"):
        return None, "the edge lookup for prize selection did not run"
    edges = [e for e in res.get("rows", []) if e.get("source") and e.get("target")]
    nodes = [{"id": i} for i in ids]
    prizes = ppr_scores(nodes, edges, [seed])
    ranked = sum(v > 0 for v in prizes.values()) - 1
    reach = len(ids) - 1
    if ranked <= int(max_nodes):
        return None, (f"only {ranked} of the {reach} concepts in reach link to the seed "
                      f"through concepts, and the budget of {max_nodes} holds them all, "
                      "leaving prize nothing to rank")
    left = reach - ranked
    note = (f"the {ranked} concepts in reach that link to the seed through concepts were "
            "ranked by ppr and the connected set with the most was kept, with what is "
            "attached to it")
    if left:
        note += (f"; {left} concepts reached only through records, episodes, bridges, "
                 "decisions or topics were not candidates and were left out")
    return prize_subgraph(nodes, edges, prizes, seed, int(max_nodes) + 1), note
