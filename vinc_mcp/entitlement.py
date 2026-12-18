# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from typing import Any

from . import account_link, hubhttp

_POS_TTL = 60.0
_NEG_TTL = 5.0
_TIMEOUT = 4.0

_CACHE_MAX = 4096

_cache: dict[str, tuple[float, dict | None]] = {}
_lock = threading.Lock()
_inflight: dict[tuple[str, str], "_Flight"] = {}
_last_sweep: dict[str, float] = {}


class _Flight:
    __slots__ = ("done", "value", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None


def _lookup(cache: dict, ckey: str, now: float) -> tuple[bool, Any]:
    hit = cache.pop(ckey, None)
    if hit is None or hit[0] <= now:
        return False, None
    cache[ckey] = hit
    return True, hit[1]


def _store(name: str, cache: dict, ckey: str, expiry: float, value: Any, now: float) -> None:
    cache.pop(ckey, None)
    cache[ckey] = (expiry, value)
    if len(cache) <= _CACHE_MAX:
        return
    if now - _last_sweep.get(name, 0.0) >= _NEG_TTL:
        _last_sweep[name] = now
        for k in [k for k, v in cache.items() if v[0] <= now]:
            del cache[k]
    while len(cache) > _CACHE_MAX:
        del cache[next(iter(cache))]


def _cached(name: str, cache: dict, ckey: str, fetch, ok) -> Any:
    fkey = (name, ckey)
    now = time.time()
    with _lock:
        found, value = _lookup(cache, ckey, now)
        if found:
            return value
        flight = _inflight.get(fkey)
        leader = flight is None
        if leader:
            flight = _inflight[fkey] = _Flight()
    if not leader:
        flight.done.wait()
        if isinstance(flight.error, VerificationUnavailable):
            raise VerificationUnavailable() from None
        if flight.error is not None:
            raise flight.error
        return flight.value
    try:
        value = fetch()
    except BaseException as exc:
        flight.error = exc
        with _lock:
            _inflight.pop(fkey, None)
        flight.done.set()
        raise
    flight.value = value
    with _lock:
        _store(name, cache, ckey, now + (_POS_TTL if ok(value) else _NEG_TTL), value, time.time())
        _inflight.pop(fkey, None)
    flight.done.set()
    return value

_log = logging.getLogger("vinc.mcp.entitlement")


class VerificationUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Account verification is temporarily unavailable.")


def _verification_failure(exc: Exception) -> None:
    status = exc.status if isinstance(exc, hubhttp.HubHTTPError) else None
    if status == 404:
        return
    kind = type(exc.cause if isinstance(exc, hubhttp.HubHTTPError) and status is None else exc).__name__
    _log.warning("account verification unavailable: kind=%s status=%s", kind, status)
    raise VerificationUnavailable() from None

PLANS = ("free", "premium")

PAID_PLANS = ("premium",)

RETIRED_PLANS = {"curious": "free", "genius": "premium", "pro": "free", "team": "premium"}

KEY_PREFIXES = ("vinc_sk_", "vinc_ro_")

_PLAN_TTL_DEFAULT = 300.0


def plan_ttl() -> float:
    try:
        return float(os.environ.get("VINC_PLAN_TTL_S") or _PLAN_TTL_DEFAULT)
    except ValueError:
        return _PLAN_TTL_DEFAULT


def normalize_plan(raw: object, *, source: str) -> str:
    if isinstance(raw, str) and raw in PLANS:
        return raw
    if isinstance(raw, str) and raw in RETIRED_PLANS:
        return RETIRED_PLANS[raw]
    if raw is not None:
        _log.warning("unknown plan %r from %s — treating as 'free' "
                     "(hub older than account?)", raw, source)
    return "free"


def _team_plan_field(body: dict, *, source: str) -> dict:
    raw = body.get("team_plan")
    if raw is None:
        return {}
    return {"team_plan": normalize_plan(raw, source=source)}


def normalize_scope(raw: object, key: str) -> str:
    if raw == "full":
        return "full"
    if raw is None:
        return "full" if key.startswith("vinc_sk_") else "read"
    if raw != "read":
        _log.warning("unknown key scope %r from verify-key — treating as 'read' "
                     "(hub older than account?)", raw)
    return "read"


VERIFY_KEY_TYP = "verify-key"
TEAM_MEMBERSHIP_TYP = "team-membership"
SPACES_TYP = "spaces"
PLAN_TYP = "plan"


def _post(seed: bytes, path: str, typ: str, payload: dict) -> Any:
    return account_link.post(seed, path, typ, account_link.encode(payload), timeout=_TIMEOUT).json()


def enabled() -> bool:
    return account_link.hub_seed() is not None


def verify_key(raw: str, team: str | None = None) -> dict | None:
    if not raw or not raw.startswith(KEY_PREFIXES):
        return None
    seed = account_link.hub_seed()
    if seed is None:
        return None

    ckey = "key-space-v2|" + hashlib.sha256(raw.encode("utf-8")).hexdigest() + "|" + (team or "")
    return _cached("verify", _cache, ckey, lambda: _fetch_key(seed, raw, team), bool)


def _fetch_key(seed: bytes, raw: str, team: str | None) -> dict | None:
    result: dict | None = None
    try:
        body = _post(seed, "/internal/mcp/verify-key", VERIFY_KEY_TYP,
                     {"key": raw, **({"team": team} if team else {})})
        sub = body.get("sub")
        if isinstance(sub, str) and sub:
            plan = normalize_plan(body.get("plan"), source="verify-key")
            scope = normalize_scope(body.get("scope"), raw)
            if team:
                if (body.get("key_space") or "personal") not in ("personal", team):
                    raise ValueError("key bound to another team")
                go, role = body.get("graph_owner"), body.get("role")
                if (isinstance(go, str) and go.startswith("team:")
                        and isinstance(role, str) and role):
                    result = {"owner": go, "plan": plan, "scope": scope,
                              "role": role, "member": f"user:{sub}",
                              **_team_plan_field(body, source="verify-key")}
            else:
                if (body.get("key_space") or "personal") != "personal":
                    raise ValueError("team credential cannot access personal graph")
                result = {"owner": f"user:{sub}", "plan": plan, "scope": scope}
        if result is None:
            raise ValueError("invalid verification response")
    except Exception as exc:
        _verification_failure(exc)
    return result


def verify_member(sub: str, team: str) -> dict | None:
    if not sub or not team:
        return None
    seed = account_link.hub_seed()
    if seed is None:
        return None

    ckey = "member|" + sub + "|" + team
    return _cached("verify", _cache, ckey, lambda: _fetch_member(seed, sub, team), bool)


def _fetch_member(seed: bytes, sub: str, team: str) -> dict | None:
    result: dict | None = None
    try:
        body = _post(seed, "/internal/mcp/team-membership", TEAM_MEMBERSHIP_TYP,
                     {"sub": sub, "team": team})
        go, role = body.get("graph_owner"), body.get("role")
        if (isinstance(go, str) and go.startswith("team:")
                and isinstance(role, str) and role):
            result = {"owner": go, "role": role, "member": f"user:{sub}",
                      **_team_plan_field(body, source="team-membership")}
        if result is None:
            raise ValueError("invalid membership response")
    except Exception as exc:
        _verification_failure(exc)
    return result


_spaces_cache: dict[str, tuple[float, list | None]] = {}
_communities_cache: dict[str, tuple[float, list | None]] = {}


def list_spaces(sub: str) -> list[dict] | None:
    if not sub:
        return None
    seed = account_link.hub_seed()
    if seed is None:
        return None

    return _cached("spaces", _spaces_cache, "spaces|" + sub,
                   lambda: _fetch_spaces(seed, sub), lambda rows: rows is not None)


def _fetch_spaces(seed: bytes, sub: str) -> list[dict] | None:
    rows: list[dict] | None = None
    try:
        body = _post(seed, "/internal/mcp/spaces", SPACES_TYP, {"sub": sub})
        raw = body.get("spaces")
        if isinstance(raw, list):
            rows = []
            for r in raw:
                if not isinstance(r, dict):
                    continue
                rid, name, role = r.get("id"), r.get("name"), r.get("role")
                if not (isinstance(rid, str) and rid and isinstance(role, str) and role):
                    continue
                if rid.startswith("community:"):
                    continue
                row = {"id": rid, "name": name if isinstance(name, str) else "", "role": role}
                if r.get("plan") is not None:
                    row["plan"] = normalize_plan(r["plan"], source="spaces")
                rows.append(row)
    except Exception:
        rows = None
    return rows


def list_communities(sub: str) -> list[dict] | None:
    seed = account_link.hub_seed()
    if not sub or seed is None:
        return None
    return _cached("communities", _communities_cache, sub,
                   lambda: _fetch_communities(seed, sub), lambda rows: rows is not None)


def _fetch_communities(seed: bytes, sub: str) -> list[dict] | None:
    from . import community
    rows = None
    try:
        body = _post(seed, "/internal/mcp/spaces", SPACES_TYP, {"sub": sub})
        raw = body.get("communities")
        if isinstance(raw, list):
            rows = [{"id": r["id"].lower(), "name": r.get("name") if isinstance(r.get("name"), str) else "",
                     "role": r["role"]} for r in raw if isinstance(r, dict)
                    and community.is_space(r.get("id")) and r.get("role") in ("reader", "operator")]
    except Exception:
        rows = None
    return rows


def lookup_plan(sub: str) -> str | None:
    if not sub:
        return None
    seed = account_link.hub_seed()
    if seed is None:
        return None
    try:
        body = _post(seed, "/internal/mcp/plan", PLAN_TYP, {"sub": sub})
    except Exception:
        return None
    if body.get("sub") != sub:
        return None
    raw = body.get("plan")
    if not isinstance(raw, str) or not raw:
        return None
    return normalize_plan(raw, source="plan-lookup")
