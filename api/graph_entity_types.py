# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns

from .query_base import QueryPlan, execute


def entity_types_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = "e.entity_id IN $ids"
    if owner:
        where += " AND e.owner_id = $owner"
        params["owner"] = owner
    return QueryPlan("entity_types",
                     f"MATCH (e:Entity) WHERE {where} "
                     "RETURN e.entity_id AS id, e.type AS t, e.types AS ts", params,
                     note="entity type membership for graph nodes (same columns as type_reads)")


def entity_types_of(row: dict) -> list[str]:
    out: list[str] = []
    for t in [row.get("t"), *(row.get("ts") or [])]:
        if t and t not in out:
            out.append(t)
    return out


def _attach_entity_types(shaped: dict, owner: str | None, cfg, store,
                         entity_ids: frozenset[str] = frozenset()) -> None:
    ents = [n for n in shaped.get("nodes", [])
            if n.get("kind") == "entity" or n.get("id") in entity_ids]
    if not ents:
        return
    for n in ents:
        n["types"] = []
    res = execute(entity_types_plan(sorted({n["id"] for n in ents}), owner=owner), cfg, store=store)
    if not res.get("executed"):
        return
    by_id = {pkns.strip(r["id"]): entity_types_of(r) for r in res.get("rows", []) if r.get("id")}
    for n in ents:
        n["types"] = list(by_id.get(n["id"], []))
