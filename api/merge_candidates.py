# -*- coding: utf-8 -*-
from __future__ import annotations

import re

from store import failure_codes as fc
from store.backend import open_store
from store.querybase import DOC_MIRROR_PREFIX, QueryPlan, execute

from .query_base import _store_scope


_MERGE_TOKEN_RE = re.compile(r"[0-9a-z가-힣]+")


def _norm_title(title: str) -> tuple[str, frozenset]:
    toks = [t for t in _MERGE_TOKEN_RE.findall((title or "").lower())]
    return ("".join(toks), frozenset(toks))


def _structural_role(cid: str) -> str:
    return "doc" if cid.startswith(DOC_MIRROR_PREFIX) else ""


def _is_structural_nonduplicate(a_id: str, b_id: str) -> bool:
    return "doc" in (_structural_role(a_id), _structural_role(b_id))


def rejection_pair_key(owner: str, a_id: str, b_id: str) -> str:
    lo, hi = sorted((a_id or "", b_id or ""))
    return f"{owner or ''}|{lo}|{hi}"


def _rejected_set(pairs) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for p in pairs or ():
        if isinstance(p, dict):
            a, b = p.get("a_id") or "", p.get("b_id") or ""
        else:
            a, b = (list(p) + ["", ""])[:2]
        if a and b:
            lo, hi = sorted((a, b))
            out.add((lo, hi))
    return out


def pair_score(a: tuple[str, frozenset], b: tuple[str, frozenset], *,
               min_score: float = 0.6) -> tuple[float, str | None]:
    if a[0] and a[0] == b[0]:
        return 1.0, "exact_title"
    jac = len(a[1] & b[1]) / (len(a[1] | b[1]) or 1)
    if a[1] <= b[1] or b[1] <= a[1]:
        return 0.8 + 0.2 * jac, "subset"
    if jac >= min_score:
        return jac, "token_overlap"
    return 0.0, None


def merge_candidates_detail(rows: list[dict], *, min_score: float = 0.6,
                            limit: int = 20, include_structural: bool = False,
                            rejected=None) -> dict:
    prepped = []
    for r in rows:
        cid = r.get("id")
        if not cid:
            continue
        norm, toks = _norm_title(r.get("title") or "")
        if not toks:
            continue
        prepped.append({"id": cid, "title": r.get("title") or cid,
                        "domain": r.get("domain") or "", "norm": norm, "toks": toks})
    prepped.sort(key=lambda x: x["id"])
    rej = _rejected_set(rejected)
    out = []
    n_struct = n_rej = 0
    for i in range(len(prepped)):
        a = prepped[i]
        for j in range(i + 1, len(prepped)):
            b = prepped[j]
            score, reason = pair_score((a["norm"], a["toks"]), (b["norm"], b["toks"]),
                                       min_score=min_score)
            if not reason:
                continue
            if not include_structural and _is_structural_nonduplicate(a["id"], b["id"]):
                n_struct += 1
                continue
            if (a["id"], b["id"]) in rej:
                n_rej += 1
                continue
            out.append({"a_id": a["id"], "a_title": a["title"],
                        "b_id": b["id"], "b_title": b["title"],
                        "score": round(score, 4), "reason": reason,
                        "same_domain": bool(a["domain"] and a["domain"] == b["domain"])})
    out.sort(key=lambda c: (not c["same_domain"], -c["score"], c["a_id"], c["b_id"]))
    return {"candidates": out[:max(1, int(limit))],
            "suppressed": {"structural": n_struct, "rejected": n_rej},
            "total": len(out)}


def merge_candidates(rows: list[dict], *, min_score: float = 0.6,
                     limit: int = 20, include_structural: bool = False,
                     rejected=None) -> list[dict]:
    return merge_candidates_detail(rows, min_score=min_score, limit=limit,
                                   include_structural=include_structural,
                                   rejected=rejected)["candidates"]


def _merge_rejection_rows(store, owner: str | None) -> list[dict]:
    if store is None:
        return []
    try:
        return store.run(
            "MATCH (r:_MergeRejection) WHERE r.owner_id = $o "
            "RETURN r.a_id AS a_id, r.b_id AS b_id, r.rejected_at AS rejected_at, "
            "r.note AS note ORDER BY a_id, b_id", {"o": owner or ""})
    except Exception:
        return []


def list_merge_rejections(*, owner: str | None = None, cfg=None, store=None) -> dict:
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            return {"kind": "merge_rejections", "executed": False, "rejections": [],
                    "count": 0, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}
        rows = _merge_rejection_rows(store, owner)
        return {"kind": "merge_rejections", "executed": True,
                "rejections": [dict(r) for r in rows], "count": len(rows)}


def reject_merge_pair(*, owner: str, a_id: str, b_id: str, note: str = "",
                      undo: bool = False, cfg=None, store=None) -> dict:
    base = {"kind": "merge_reject", "executed": False,
            "a_id": a_id, "b_id": b_id, "undo": bool(undo)}
    if not owner or not isinstance(owner, str):
        base["error"] = base["note"] = "refusing to record a rejection without an owner"
        return base
    if not a_id or not b_id or a_id == b_id:
        base["error"] = base["note"] = "two distinct node ids are required"
        base[fc.KEY] = fc.DISTINCT_NODE_IDS_REQUIRED
        return base
    with _store_scope(store, cfg, open_store) as store:
        try:
            if store is None:
                base["error"] = base["note"] = "no reachable store"
                base[fc.KEY] = fc.NO_REACHABLE_STORE
                return base
            key = rejection_pair_key(owner, a_id, b_id)
            lo, hi = sorted((a_id, b_id))
            if undo:
                store.run("MATCH (r:_MergeRejection) WHERE r.pair_key = $k DELETE r", {"k": key})
            else:
                import datetime as _dt
                ts = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds")
                store.run(
                    "MERGE (r:_MergeRejection {pair_key: $k}) SET r.owner_id = $o, "
                    "r.a_id = $a, r.b_id = $b, r.rejected_at = $ts, r.note = $n",
                    {"k": key, "o": owner, "a": lo, "b": hi, "ts": ts, "n": str(note or "")})
            base["executed"] = True
            base["pair_key"] = key
            base["count"] = len(_merge_rejection_rows(store, owner))
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
    return base


def suggest_merge_candidates(*, owner: str | None = None, min_score: float = 0.6,
                             limit: int = 20, include_structural: bool = False,
                             cfg=None, store=None) -> dict:
    where = "WHERE c.owner_id = $owner " if owner else ""
    params = {"owner": owner} if owner else None
    plan = QueryPlan("merge_candidates",
                     "MATCH (c:Concept) " + where +
                     "RETURN c.concept_id AS id, c.title AS title, c.domain AS domain",
                     params or {}, note="concept dup candidates (read-only)")
    with _store_scope(store, cfg, open_store) as store:
        res = execute(plan, cfg, store=store)
        if not res.get("executed"):
            return {"kind": "merge_candidates", "executed": False,
                    "candidates": [], "count": 0, "total": 0,
                    "suppressed": {"structural": 0, "rejected": 0},
                    "note": res.get("note", "")}
        det = merge_candidates_detail(
            res.get("rows", []), min_score=min_score, limit=limit,
            include_structural=include_structural,
            rejected=_merge_rejection_rows(store, owner))
    return {"kind": "merge_candidates", "executed": True,
            "candidates": det["candidates"], "count": len(det["candidates"]),
            "total": det["total"], "suppressed": det["suppressed"]}
