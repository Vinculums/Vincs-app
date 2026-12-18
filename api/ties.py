# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns
from store.querybase import QueryPlan, execute

from .graph_read import graph_plan
from .merge_candidates import _norm_title, pair_score
from .paths import _NON_CONCEPT_PREFIXES
from .query_base import _bridge_owner_pred, near_nodes
from .write_hints import DUPLICATE_MIN, _is_mirror, _rejected_pairs


def bridge_neighbors_plan(node: str, *, owner: str) -> QueryPlan:
    cypher = (
        "MATCH (x:Concept)<-[:CONNECTS]-(b:Bridge)-[:CONNECTS]->(y:Concept) "
        f"WHERE x.concept_id = $node AND {_bridge_owner_pred('b')} "
        "AND y.owner_id = $owner "
        "RETURN DISTINCT y.concept_id AS id"
    )
    return QueryPlan("bridge_neighbors", cypher,
                     {"node": pkns.key(owner, node), "owner": owner},
                     note="bridge-mediated neighbors (tie-suggest exclusion)")


def concept_meta_plan(*, owner: str) -> QueryPlan:
    cypher = (
        "MATCH (c:Concept) WHERE c.owner_id = $owner "
        "RETURN c.concept_id AS id, c.title AS title, c.domain AS domain, "
        "coalesce(c.tags, []) AS tags ORDER BY id"
    )
    return QueryPlan("concept_meta", cypher, {"owner": owner},
                     note="concept metadata for tie suggestions")


_TIE_TAG_MAX = 2.0
_TIE_DOMAIN_W = 1.0
_TIE_LINK_W = 1.5
_TIE_LINK_CAP = 4
_TIE_TITLE_W = 10.0
TIE_SCORE_FORMULA = ("score = sum(2·ln(N/df) / ln(N) for shared tags) "
                     "+ 1.0 (same domain) + 1.5·min(common neighbors, 4) "
                     "+ 10·title (merge_candidates.pair_score of the titles, at least 0.6); "
                     "a title match ranks first")


def _title_match(shapes: list, probes: set[str], title: str) -> tuple[float, str | None]:
    low = title.lower()
    if not any(p in low for p in probes):
        return 0.0, None
    other = _norm_title(title)
    if not other[1]:
        return 0.0, None
    best: tuple[float, str | None] = (0.0, None)
    for shape in shapes:
        score, reason = pair_score(shape, other, min_score=DUPLICATE_MIN)
        if reason and (score, reason == "exact_title") > (best[0], best[1] == "exact_title"):
            best = (score, reason)
    return best


def _tag_weights(rows: list[dict]) -> dict[str, float]:
    import math
    n = len(rows)
    df: dict[str, int] = {}
    for r in rows:
        for t in set(r.get("tags") or []):
            df[t] = df.get(t, 0) + 1
    if n <= 1:
        return {t: _TIE_TAG_MAX for t in df}
    den = math.log(n)
    out = {}
    for t, d in df.items():
        out[t] = max(0.0, _TIE_TAG_MAX * math.log(n / max(1, d)) / den)
    return out


def suggest_ties(*, owner: str, node: str, limit: int = 5, cfg=None, store=None,
                 titles=()) -> dict:
    meta = execute(concept_meta_plan(owner=owner), cfg, store=store)
    if not meta.get("executed"):
        return {"kind": "suggest_ties", "executed": False, "node": node,
                "suggestions": [], "total": 0, "truncated": False,
                "formula": TIE_SCORE_FORMULA, "note": meta.get("note", "")}
    rows = meta.get("rows", [])
    me = next((r for r in rows if r.get("id") == node), None)
    if me is None:
        if node.lower().startswith(_NON_CONCEPT_PREFIXES):
            return {"kind": "suggest_ties", "executed": True, "found": False,
                    "node": node, "suggestions": [], "total": 0, "truncated": False,
                    "formula": TIE_SCORE_FORMULA,
                    "error": f"suggest_ties walks the concept layer only: {node} is not a concept id",
                    "hint": ("Tie scores are computed between `concept:` nodes (tag overlap, "
                             "domain, shared neighbours). A record, decision or episode attaches "
                             "to concepts rather than being tied to them, so it is never a tie "
                             "endpoint here. Use vinc_neighbors on that id to see its attachments.")}
        cands = [c for c in near_nodes(store, node, owner=owner) if c.get("id") != node]
        return {"kind": "suggest_ties", "executed": True, "found": False,
                "node": node, "suggestions": [], "total": 0, "truncated": False,
                "formula": TIE_SCORE_FORMULA,
                "note": f"unknown concept: {node}",
                "error": f"unknown concept: {node}",
                "hint": ("Node ids are exact and type-prefixed (e.g. `concept:view`). "
                         + ("Did you mean: " + ", ".join(c["id"] for c in cands) + "? "
                            if cands else "")
                         + "Use vinc_search to find the id first."),
                **({"candidates": cands} if cands else {})}
    g = execute(graph_plan(owner=owner), cfg, store=store)
    linked = {node}
    adj: dict[str, set[str]] = {}
    for r in g.get("rows", []):
        a, b = r.get("id"), r.get("target")
        if not a or not b:
            continue
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
        if a == node:
            linked.add(b)
        elif b == node:
            linked.add(a)
    bn = execute(bridge_neighbors_plan(node, owner=owner), cfg, store=store)
    if bn.get("executed"):
        linked.update(r["id"] for r in bn.get("rows", []) if r.get("id"))
    my_tags = set(me.get("tags") or [])
    my_domain = me.get("domain") or ""
    my_nbrs = adj.get(node, set())
    weights = _tag_weights(rows)
    shapes = sorted({sh for sh in (_norm_title(t) for t in (me.get("title") or "", *titles)
                                                       if isinstance(t, str)) if sh[1]},
                    key=lambda sh: sh[0])
    probes = set().union(*(sh[1] for sh in shapes))
    rejected = _rejected_pairs(store, owner) if shapes else set()
    me_id = pkns.strip(node)
    out = []
    for r in rows:
        cid = r.get("id")
        if not cid or cid in linked:
            continue
        title_s, title_why = 0.0, None
        bare = pkns.strip(cid)
        if shapes and not (_is_mirror(me_id) and _is_mirror(bare)) \
                and frozenset((me_id, bare)) not in rejected:
            title_s, title_why = _title_match(shapes, probes, r.get("title") or "")
            title_s *= _TIE_TITLE_W
        shared = sorted(my_tags & set(r.get("tags") or []))
        tag_s = sum((weights.get(t, _TIE_TAG_MAX) for t in shared), 0.0)
        dom_s = _TIE_DOMAIN_W if my_domain and r.get("domain") == my_domain else 0.0
        common = sorted(my_nbrs & adj.get(cid, set()))
        link_s = _TIE_LINK_W * min(len(common), _TIE_LINK_CAP)
        score = tag_s + dom_s + link_s + title_s
        if score <= 0:
            continue
        reason = "same_title" if title_why else max(
            (("shared_neighbors", link_s), ("shared_tags", tag_s), ("same_domain", dom_s)),
            key=lambda kv: kv[1])[0]
        item = {"id": cid, "title": r.get("title") or cid,
                "domain": r.get("domain") or "", "shared_tags": shared,
                "score": round(score, 4), "reason": reason,
                "signals": {"tags": round(tag_s, 4), "domain": dom_s,
                            "neighbors": round(link_s, 4),
                            "common_neighbors": len(common), "title": round(title_s, 4)},
                "shared_neighbors": common[:3]}
        if title_why:
            item["title_match"] = title_why
        out.append(item)
    out.sort(key=lambda s: (-s["signals"]["title"], -s["score"], s["id"]))
    n = max(1, int(limit))
    return {"kind": "suggest_ties", "executed": True, "node": node,
            "suggestions": out[:n], "total": len(out),
            "truncated": len(out) > n, "formula": TIE_SCORE_FORMULA}
