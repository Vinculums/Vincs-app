# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from store import pkns

from . import query as q

TITLE_CAP = 200


class StoreFailed(RuntimeError):
    pass


def run_plan(plan: q.QueryPlan, store) -> list[dict]:
    res = q.execute(plan, None, store=store)
    if not res.get("executed"):
        raise StoreFailed(res.get("error") or res.get("note") or "store query failed")
    return list(res.get("rows") or [])


def props(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return out if isinstance(out, dict) else {}


def title(value) -> str:
    return str(value or "")[:TITLE_CAP]


def clamp_limit(value, *, default: int, maximum: int) -> int:
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("invalid_limit: expected an integer") from None
    if not 1 <= n <= maximum:
        raise ValueError(f"invalid_limit: expected 1..{maximum}")
    return n


def superseded_by(store, owner: str, label: str, pk: str, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = run_plan(q.QueryPlan(
        f"events_supersedes_{label}",
        f"MATCH (a:{label})-[:SUPERSEDES]->(b:{label}) WHERE b.{pk} IN $ids "
        f"AND a.owner_id = $owner AND b.owner_id = $owner RETURN a.{pk} AS by, b.{pk} AS id",
        {"ids": pkns.keys(owner, ids), "owner": owner}), store)
    out: dict[str, str] = {}
    for r in rows:
        out.setdefault(pkns.strip(r["id"]), pkns.strip(r["by"]))
    return out
