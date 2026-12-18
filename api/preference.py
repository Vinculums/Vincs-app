# -*- coding: utf-8 -*-
from __future__ import annotations

from . import revstamp
from store import pkns
from store.config import load_config
from . import query as _query
from .query import QueryPlan, execute


def _stamp_sets(stamp: dict | None, params: dict) -> list[str]:
    if not stamp:
        return []
    params.update({"__ua": stamp["updated_at"], "__rev": stamp["rev"],
                   "__seq": stamp["sync_seq"]})
    return ["e.updated_at = $__ua", "e.rev = $__rev", "e.sync_seq = $__seq"]


def _ep_scope(owner: str | None, params: dict) -> str:
    if not owner:
        return ""
    params["owner"] = owner
    return " AND e.owner_id = $owner"


def pin_plan(episode_id: str, *, pinned: bool = True, stamp: dict | None = None,
             owner: str | None = None) -> QueryPlan:
    params: dict = {"id": pkns.key(owner, episode_id), "pinned": bool(pinned)}
    scope = _ep_scope(owner, params)
    sets = ["e.pinned = $pinned"] + _stamp_sets(stamp, params)
    cypher = (
        f"MATCH (e:Episode) WHERE e.episode_id = $id{scope} SET {', '.join(sets)} "
        "RETURN e.episode_id AS id, e.pinned AS pinned"
    )
    return QueryPlan("pin", cypher, params, note="preference signal: pin")


def tag_union(current: list[str] | None, tags: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for t in list(current or []) + list(tags):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def tag_plan(episode_id: str, tags: list[str], *, current: list[str] | None = None,
             stamp: dict | None = None, owner: str | None = None) -> QueryPlan:
    params: dict = {"id": pkns.key(owner, episode_id), "tags": tag_union(current, tags)}
    scope = _ep_scope(owner, params)
    sets = ["e.tags = $tags"] + _stamp_sets(stamp, params)
    cypher = (
        f"MATCH (e:Episode) WHERE e.episode_id = $id{scope} SET {', '.join(sets)} "
        "RETURN e.episode_id AS id, e.tags AS tags"
    )
    return QueryPlan("tag", cypher, params, note="preference signal: tags")


def touch_plan(episode_id: str, *, now: str | None = None,
               owner: str | None = None) -> QueryPlan:
    sets = ["e.access_count = coalesce(e.access_count, 0) + 1"]
    params: dict = {"id": pkns.key(owner, episode_id)}
    scope = _ep_scope(owner, params)
    if now:
        sets.append("e.last_access = $now")
        params["now"] = now
    cypher = (
        f"MATCH (e:Episode) WHERE e.episode_id = $id{scope} "
        f"SET {', '.join(sets)} "
        "RETURN e.episode_id AS id, e.access_count AS access_count, e.last_access AS last_access"
    )
    return QueryPlan("touch", cypher, params, note="preference signal: access frequency")


def _current(store, episode_id: str, field: str, owner: str | None = None) -> dict | None:
    if store is None:
        return None
    params = {"id": pkns.key(owner, episode_id)}
    scope = _ep_scope(owner, params)
    rows = store.run(
        f"MATCH (e:Episode) WHERE e.episode_id = $id{scope} "
        f"RETURN e.{field} AS val, e.rev AS rev, e.owner_id AS owner", params)
    return rows[0] if rows else None


def pin(episode_id: str, *, pinned: bool = True, owner: str | None = None,
        cfg=None, store=None) -> dict:
    cur = _current(store, episode_id, "pinned", owner)
    stamp = (revstamp.make_stamp(store, cur)
             if cur and bool(cur.get("val")) != bool(pinned) else None)
    return execute(pin_plan(episode_id, pinned=pinned, stamp=stamp, owner=owner), cfg, store=store)


def tag(episode_id: str, tags: list[str], *, owner: str | None = None,
        cfg=None, store=None) -> dict:
    owns = store is None
    if owns:
        store = _query.open_store(cfg or load_config())
    try:
        cur = _current(store, episode_id, "tags", owner)
        changed = bool(cur) and not set(tags) <= set(cur.get("val") or [])
        stamp = revstamp.make_stamp(store, cur) if changed else None
        plan = tag_plan(episode_id, tags, current=(cur or {}).get("val") or [],
                        stamp=stamp, owner=owner)
        return execute(plan, cfg, store=store)
    finally:
        if owns and store is not None:
            store.close()


def touch(episode_id: str, *, now: str | None = None, owner: str | None = None,
          cfg=None, store=None) -> dict:
    return execute(touch_plan(episode_id, now=now, owner=owner), cfg, store=store)
