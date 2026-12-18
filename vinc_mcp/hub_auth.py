# -*- coding: utf-8 -*-
from __future__ import annotations

import secrets

from . import community, entitlement, selfhost, tools
from .hub_quota import _LEGACY_TEAM_PLAN, _current_plan


def _team_plan(resp: dict) -> str:
    raw = resp.get("team_plan")
    if raw is None:
        return _LEGACY_TEAM_PLAN
    return entitlement.normalize_plan(raw, source="team-plan")


def resolve_auth(app, header: str | None, space: str | None = None,
                 *, presented_at: str = "/mcp") -> dict:
    miss = {"ok": False, "owner": None, "plan": None, "scope": None, "source": None}
    if not header or not header.startswith("Bearer "):
        return miss
    if selfhost.enabled():
        return app._resolve_self_hosted(header, space, presented_at, miss)
    if community.is_space(space):
        from store import pkns
        if not pkns.enabled() or app.verify_community is None:
            return miss
        base = app.resolve_auth(header, presented_at=presented_at)
        actor = base.get("owner") or ""
        if not base.get("ok") or not actor.startswith("user:"):
            return miss
        resolved = app.verify_community(actor[5:], space.lower())
        if (not resolved or resolved.get("owner") != space.lower()
                or resolved.get("visibility") != "public"
                or resolved.get("role") not in ("reader", "operator")):
            return miss
        return {**base, "owner": space.lower(), "role": resolved["role"],
                "member": actor, "visibility": "public"}
    if space:
        tok = header[7:].strip()
        if tok.startswith(entitlement.KEY_PREFIXES):
            if app.verify_key is None:
                return miss
            ent = app.verify_key(tok, space)
            if not ent or not str(ent.get("owner") or "").startswith("team:"):
                return miss
            return {"ok": True, "owner": ent["owner"], "plan": _team_plan(ent),
                    "scope": ent.get("scope") or "read",
                    "source": "apikey", "role": ent.get("role"),
                    "member": ent.get("member")}
        if app.oauth is None or app.verify_member is None:
            return miss
        rec = app.oauth.resolve(tok)
        owner = (rec or {}).get("owner") or ""
        if not owner.startswith("user:"):
            return miss
        if not app._resource_ok(rec, presented_at):
            return miss
        mem = app.verify_member(owner.split(":", 1)[1], space)
        if not mem or not str(mem.get("owner") or "").startswith("team:"):
            return miss
        if not mem.get("role"):
            return miss
        return {"ok": True, "owner": mem["owner"], "plan": _team_plan(mem),
                "scope": "full", "source": "oauth", "role": mem["role"],
                "member": mem.get("member")}
    token = header[len("Bearer "):].strip()
    if app.static_token and secrets.compare_digest(token, app.static_token):
        return {"ok": True, "owner": None, "plan": None, "scope": "full",
                "source": "static"}
    if token.startswith(entitlement.KEY_PREFIXES) and app.verify_key is not None:
        ent = app.verify_key(token)
        if ent:
            return {"ok": True, "owner": ent["owner"],
                    "plan": ent.get("plan"),
                    "scope": ent.get("scope") or "read",
                    "source": "apikey"}
        return miss
    if app.oauth is not None:
        rec = app.oauth.resolve(token)
        if rec:
            if not app._resource_ok(rec, presented_at):
                return miss
            owner = rec.get("owner")
            return {"ok": True, "owner": owner,
                    "plan": app._fresh_plan(owner, rec.get("plan")),
                    "scope": "full", "source": "oauth"}
    return miss


def _resolve_self_hosted(app, header: str, space: str | None, presented_at: str,
                         miss: dict) -> dict:
    if space:
        return {**miss, "reason": selfhost.NO_SPACES}
    token = header[len("Bearer "):].strip()
    source = None
    if app.static_token and secrets.compare_digest(token, app.static_token):
        source = "static"
    elif app.oauth is not None:
        rec = app.oauth.resolve(token)
        if rec and app._resource_ok(rec, presented_at):
            source = "oauth"
    if source is None:
        return miss
    return {"ok": True, "owner": selfhost.owner(), "plan": None, "scope": "full",
            "source": source}


def _resource_ok(app, rec: dict, presented_at: str) -> bool:
    bound = (rec.get("resource") or "").strip()
    if not bound:
        return True
    want = app.oauth.issuer + presented_at
    return bound == want or bound in {f"{want}?profile={p}" for p in tools.TOOL_PROFILES}


def _fresh_plan(app, owner: str | None, frozen: str | None) -> str | None:
    frozen = _current_plan(frozen)
    if not owner or app.store is None or not owner.startswith("user:"):
        return frozen
    cached, age = app.store.get_owner_plan_age(owner)
    cached = _current_plan(cached)
    if cached is not None and age is not None and age < entitlement.plan_ttl():
        return cached
    fresh = entitlement.lookup_plan(owner[len("user:"):])
    if fresh is None:
        return cached if cached is not None else frozen
    app.store.set_owner_plan(owner, fresh)
    return fresh
