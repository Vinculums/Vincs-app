# -*- coding: utf-8 -*-
from __future__ import annotations

import math
import time

from . import community, entitlement

_LEGACY_TEAM_PLAN = "premium"

_DAY_S = 86400.0
_WINDOW = "utc_day"


def _current_plan(plan: str | None) -> str | None:
    return entitlement.RETIRED_PLANS.get(plan, plan) if plan is not None else None


_WARN_RATIO = 0.8
_PLANS_URL = "https://vincs.io/pricing"


def _reset_phrase(resets_at: float, now: float) -> str:
    secs = max(0, int(math.ceil(resets_at - now)))
    hh, mm = secs // 3600, (secs % 3600) // 60
    return f"at {time.strftime('%H:%M', time.gmtime(resets_at))} UTC, in {hh}h {mm:02d}m"


def _burst_denial(limit: int, window_s: float, wait: float) -> dict:
    secs = max(1, int(math.ceil(wait)))
    text = (f"Too many calls in a short time: each space allows {limit} tool calls a minute "
            f"on every plan. Try again in {secs}s.")
    return {"content": [{"type": "text", "text": text}], "isError": True,
            "_meta": {"vinc_rate": {"limit": limit, "window_s": int(window_s),
                                    "retry_after_s": secs}}}


def _with_quota_meta(reply: dict | None, meta: dict | None) -> dict | None:
    result = reply.get("result") if isinstance(reply, dict) else None
    if not meta or not isinstance(result, dict) or result.get("isError"):
        return reply
    result.setdefault("_meta", {})["vinc_quota"] = meta
    if (meta.get("warning") and isinstance(result.get("content"), list)
            and "structuredContent" not in result):
        result["content"].append({"type": "text", "text": meta["warning"]})
    return reply


def _utc_iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def quota_snapshot(app, owner: str, plan: str | None) -> dict | None:
    if not app.quota_config or app.store is None or not owner:
        return None
    cfg = app.quota_config
    if owner in cfg.get("exempt_owners", ()):
        return {"count": 0, "remaining": None, "exempt": True}
    if _current_plan(plan) in entitlement.PAID_PLANS:
        return {"count": 0, "remaining": None, "limit": None, "exempt": False,
                "unmetered": True}
    limit = cfg["free_limit"]
    return {**app.store.quota_snapshot(owner, limit=limit, window_s=_DAY_S, aligned=True),
            "limit": limit, "exempt": False}


def quota_view(app, owner: str, plan: str | None) -> dict | None:
    if plan is None and owner.startswith("team:"):
        plan = _LEGACY_TEAM_PLAN
    snap = app.quota_snapshot(owner, plan)
    if snap is None:
        return None
    if snap.get("exempt"):
        return {"metered": False, "exempt": True}
    if snap.get("limit") is None:
        return {"metered": False, "exempt": False, "plan": _current_plan(plan)}
    limit, used, left, resets_at = (snap["limit"], snap["count"], snap["remaining"],
                                    snap["resets_at"])
    view = {"metered": True, "exempt": False, "plan": "free", "window": _WINDOW,
            "limit": limit, "used": used, "remaining": left,
            "resets_at": _utc_iso(resets_at) if resets_at else None}
    if used >= limit * _WARN_RATIO:
        when = f" They reset {_reset_phrase(resets_at, time.time())}." if resets_at else ""
        view["warning"] = (f"You have used {used:,} of {limit:,} tool calls today on the "
                           f"Free plan, {left:,} left.{when} Plans: {_PLANS_URL}")
        view["upgrade_url"] = _PLANS_URL
    return view


def quota_meta(app, spent: dict) -> dict | None:
    if not spent:
        return None
    view = app.quota_view(spent["owner"], spent["plan"])
    return view if view and view.get("metered") else None


def quota_check(app, owner: str, plan: str | None) -> dict | None:
    if not app.quota_config or app.store is None or not owner:
        return None
    cfg = app.quota_config
    if owner in cfg.get("exempt_owners", ()):
        return None
    if app.burst is not None:
        wait = app.burst.take(owner)
        if wait:
            return _burst_denial(app.burst.limit, app.burst.window_s, wait)
    if _current_plan(plan) in entitlement.PAID_PLANS:
        return None
    limit = cfg["free_limit"]
    r = app.store.quota_check(owner, limit=limit, window_s=_DAY_S, lock_s=0,
                              aligned=True)
    if r["allowed"]:
        return None
    secs = r["retry_after_s"]
    now = time.time()
    resets_at = r.get("resets_at") or now + secs
    text = (f"Daily limit reached on the Free plan: {limit} tool calls a day "
            f"across MCP, CLI and API. It resets {_reset_phrase(resets_at, now)}. "
            f"Plans: {_PLANS_URL}")
    return {"content": [{"type": "text", "text": text}], "isError": True,
            "_meta": {"vinc_quota": {
                "limit": limit, "retry_after_s": secs,
                "resets_at": _utc_iso(resets_at) if resets_at else None,
                "upgrade_url": "https://vincs.io/account"}}}


def quota_for(app, auth: dict, spent: dict | None = None):
    in_community = community.is_space(auth.get("owner"))

    def spend(owner, plan):
        if in_community:
            owner, plan = auth.get("member"), auth.get("plan")
        denial = app.quota_check(owner, plan)
        if denial is None and spent is not None and owner:
            spent.update(owner=owner, plan=plan)
        return denial
    return spend
