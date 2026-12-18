# -*- coding: utf-8 -*-
from __future__ import annotations

from store import validity
from store import failure_codes as fc, pkns

from . import query as q, readkit

CARD_PREFIX = "record:eval-card-"
DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def role_address(value) -> str | None:
    text = str(value or "").strip()
    if text.startswith("concept:"):
        text = text[len("concept:"):]
    if not text:
        return None
    return "concept:" + (text if text.startswith("agent-") else "agent-" + text)


def clamp_limit(value) -> int:
    return readkit.clamp_limit(value, default=DEFAULT_LIMIT, maximum=MAX_LIMIT)


def list_cards(store, *, owner: str, role: str | None, limit: int = DEFAULT_LIMIT) -> dict:
    base = {"kind": "eval_cards", "executed": False}
    rid = role_address(role)
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    if not rid:
        return {**base, "error": "role is required", fc.KEY: fc.ROLE_REQUIRED}
    try:
        rows = readkit.run_plan(q.QueryPlan(
            "eval_cards",
            "MATCH (r:Record)-[:ATTACHES_TO]->(c:Concept) WHERE r.owner_id = $owner "
            "AND c.owner_id = $owner AND c.concept_id = $role "
            "AND r.record_id STARTS WITH $prefix "
            "RETURN r.record_id AS id, r.title AS title, r.props AS props, "
            + validity.expr("r", "from") + " AS valid_from, " + validity.expr("r", "until") + " AS valid_until",
            {"owner": owner, "role": pkns.key(owner, rid),
             "prefix": pkns.key(owner, CARD_PREFIX)}), store)
    except readkit.StoreFailed as exc:
        return {**base, "error": str(exc)}
    cards = []
    for row in rows:
        props = readkit.props(row.get("props"))
        until = str(row.get("valid_until") or "")
        card = {"id": pkns.strip(row["id"]), "title": str(row.get("title") or ""),
                "role": rid, "date": str(props.get("date") or row.get("valid_from") or ""),
                "current": not until, "valid_until": until,
                "suite": props.get("suite") or {}, "results": props.get("results") or [],
                "frontier": props.get("frontier") or [],
                "harness_version": props.get("harness_version") or "",
                "store_fingerprint": props.get("store_fingerprint") or ""}
        if isinstance(props.get("trace_ref"), dict) and props["trace_ref"]:
            card["trace_ref"] = props["trace_ref"]
        cards.append(card)
    cards.sort(key=lambda c: (c["date"], c["id"]), reverse=True)
    return {"kind": "eval_cards", "executed": True, "role": rid, "cards": cards[:limit],
            "total": len(cards), "truncated": len(cards) > limit}
