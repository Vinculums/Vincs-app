# -*- coding: utf-8 -*-
from __future__ import annotations

from . import community, community_tools, entitlement, events, modern, run_tasks, spaces, toolcall, tools
from .hub_quota import _with_quota_meta
from .rpc import PROTOCOL_VERSIONS

_ROLE_READS = ("prompts/", "skills/", "resources/")


def answer(handler, auth: dict, space: str | None, profile: str | None):
    msg = handler._take_body()
    batch = isinstance(msg, list)
    msgs = msg if batch else [msg]
    if not msgs or any(not isinstance(m, dict) or not m for m in msgs):
        return handler._json(400, {"error": "expected a JSON-RPC message"})
    modern_version = None
    if not batch:
        modern_version, rej = modern.classify(msg, PROTOCOL_VERSIONS)
        rej = rej or modern.check_headers(handler.headers, msg, modern_version)
        if rej is not None:
            return handler._json(rej.status, rej.reply(msg.get("id")))
    session = handler.headers.get("Mcp-Session-Id") or "default"
    if hasattr(handler.app, "note_mcp_call"):
        handler._client, handler._tool = handler.app.note_mcp_call(auth, session, msgs, batch)
    def _gate_for(m):
        method = m.get("method")
        if str(method or "").startswith("events/"):
            params = m.get("params") or {}
            args = params.get("arguments") if isinstance(params, dict) else None
            return toolcall.preflight(
                "vinc_events", args if isinstance(args, dict) else {}, base_auth=auth,
                address_space=space,
                authenticate=lambda want: handler._auth(want, presented_at="/mcp"),
                valid_space=spaces.valid_space)
        is_task = method in run_tasks.METHODS
        if not is_task and method != "tools/call" and not str(method or "").startswith(_ROLE_READS):
            return toolcall.Outcome("ok", auth=auth)
        params = m.get("params") or {}
        if method == "tools/call" and community_tools.removed_message(params.get("name") or ""):
            return toolcall.Outcome("ok", auth=auth)
        if is_task:
            probe = "vinc_runs" if method == "tasks/get" else "vinc_ingest"
            args = params if isinstance(params, dict) else {}
        else:
            probe = (params.get("name") or "") if method == "tools/call" else "vinc_role"
            args = params.get("arguments") or (params if method != "tools/call" else {})
        out = toolcall.preflight(
            probe, args, base_auth=auth,
            address_space=space,
            authenticate=lambda want: handler._auth(want, presented_at="/mcp"),
            valid_space=spaces.valid_space)
        if not is_task:
            return out
        if out.kind not in ("on_device", "space_not_found") and community.is_space((out.auth or auth).get("owner")):
            return toolcall.Outcome("role_denied", auth=out.auth or auth,
                                    message="tasks are not served in community spaces")
        if out.kind != "ok":
            return toolcall.Outcome(out.kind, auth=out.auth, message=(out.message or "").replace(probe, method))
        return out

    try:
        gated = [(m, _gate_for(m)) for m in msgs]
    except entitlement.VerificationUnavailable:
        return handler._verification_unavailable()

    def _refusal_reply(m, message, kind=""):
        if m.get("id") is None or str(m.get("method") or "").startswith("notifications/"):
            return None
        if str(m.get("method") or "").startswith(("events/", "tasks/")):
            return {"jsonrpc": "2.0", "id": m.get("id"), "error": {
                "code": events.FORBIDDEN, "message": message}}
        params = m.get("params") if isinstance(m.get("params"), dict) else {}
        result = toolcall.refusal_result(kind if m.get("method") == "tools/call" else "", message,
                                         str(params.get("name") or ""))
        if modern.classify(m, PROTOCOL_VERSIONS)[0]:
            result = modern.complete(result)
        return {"jsonrpc": "2.0", "id": m.get("id"), "result": result}

    refusal_kinds = ("on_device", "space_not_found", "role_denied", "read_only", "key_required")
    denied = None
    for kind in refusal_kinds:
        denied = next(((m, g) for m, g in gated if g.kind == kind), None)
        if denied is not None:
            break
    if denied is not None:
        if not batch:
            reply = _refusal_reply(denied[0], denied[1].message, denied[1].kind)
            if reply is None:
                handler.send_response(202)
                handler.send_header("Content-Length", "0")
                handler.end_headers()
                return None
            return handler._json(200, reply)
        replies = []
        for m, g in gated:
            refused = g.kind in refusal_kinds
            text = g.message if refused else "not run: batch refused"
            reply = _refusal_reply(m, text, g.kind if refused else "")
            if reply is not None:
                replies.append(reply)
        if not replies:
            handler.send_response(202)
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return None
        return handler._json(200, replies, {"Mcp-Session-Id": session})
    pairs = [(m, g.auth) for m, g in gated]
    d = handler.app.dispatcher()

    def _run(m, a):
        spent: dict = {}
        reply = d.handle(m, ctx=handler.app.call_context(a, spent, profile=profile))
        if m.get("method") != "tools/call":
            return reply
        return _with_quota_meta(reply, handler.app.quota_meta(spent))

    replies = [r for r in (_run(m, a) for m, a in pairs) if r is not None]
    if not replies:
        handler.send_response(202)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return None
    if modern_version:
        code = (replies[0].get("error") or {}).get("code")
        return handler._json(404 if code == -32601 else 200, replies[0])
    return handler._json(200, replies if batch else replies[0],
                         {"Mcp-Session-Id": session})


def _caller_of(a: dict) -> dict:
    owner = a.get("owner") or ""
    shared = owner.startswith("team:") or community.is_space(owner)
    return {"principal": (a.get("member") if shared else owner) or None,
            "role": (a.get("role") or None) if shared else None, "source": a.get("source"),
            "scope": a.get("scope")}


def _events_auth(a: dict) -> dict:
    owner = a.get("owner") or ""
    team = owner.startswith("team:")
    principal = a.get("member") if team else (owner or None)
    can_write = a.get("scope") == "full" and (
        not team or tools.role_allows(a.get("role") or "", "vinc_ingest"))
    return {"principal": principal, "can_write": bool(principal and can_write)}
