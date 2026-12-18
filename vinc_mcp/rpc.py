# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from typing import Callable, NamedTuple

from . import __version__
from . import builtin_prompts, community, community_tools, encoding, events, modern, roles, run_tasks, selfhost
from . import tools
from . import toolcall
from .bridge import Bridge

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
LATEST_PROTOCOL_VERSION = PROTOCOL_VERSIONS[0]


def _tool_specs(hub: bool = False) -> list[dict]:
    return tools.specs(hub=hub)


def _capabilities(modern_era: bool = False) -> dict:
    caps: dict = {"tools": {}, "prompts": {}}
    if modern_era:
        caps["resources"] = {}
        caps["events"] = {}
        caps["extensions"] = {roles.SKILLS_EXTENSION: {}, events.EXTENSION: {},
                              run_tasks.EXTENSION: {}}
    return caps


_SKILL_METHODS = ("skills/list", "skills/get", "resources/list", "resources/read")
_EVENT_METHODS = ("events/list", "events/poll", "events/subscribe", "events/unsubscribe")


class _Route(NamedTuple):
    handler: Callable[..., dict]
    modern_only: bool = False


WHAT_VINC_IS_FOR = (
    "Vinc is a knowledge-graph long-term memory shared across sessions and tools: it keeps "
    "original documents alongside a two-layer graph of concepts, records, episodes, valid-dated "
    "decisions, and entity relations with read-time inference, linking claims to source passages "
    "and surfacing ambiguity or conflicts instead of guessing. "
    "Save notes, decisions, and documents with vinc_ingest and vinc_doc_put, ask across them via "
    "hybrid search and graph traversal (vinc_brief, vinc_search), and keep agent roles, "
    "procedures, and policies as graph nodes (vinc_role, vinc_procedure, vinc_policy) rather than "
    "one-off prompts. "
    "Default rules and starter roles are ready to use; vinc_conventions holds the house rules that "
    "writes follow, and vinc_search finds existing ids to reuse.")


FIRST_VISIT = (" vinc_conventions carries the usage guide, and vinc_whoami "
               "adds a start brief.")


WHOAMI_FIRST = (" For what the person has or can do, vinc_whoami's situation block "
                "is the source.")


def _access_line(forced_owner: str, caller) -> str:
    from . import access
    got = access.describe(caller, forced_owner)
    return " " + got["text"] if got else ""


def _where_am_i(forced_owner: str | None, caller: dict | None = None) -> str | None:
    if not forced_owner:
        return None
    if forced_owner.startswith("team:"):
        return (WHAT_VINC_IS_FOR + " You are connected at a team address, so every call in this session "
                "acts on that team's shared graph (" + forced_owner + ") and the "
                "`space` argument is ignored. vinc_whoami confirms it."
                + _access_line(forced_owner, caller) + FIRST_VISIT + WHOAMI_FIRST)
    line = (WHAT_VINC_IS_FOR + " You are connected to your personal graph (" + forced_owner + "). "
            "Every call acts here unless you pass `space` with a team id, so a write "
            "with no `space` lands in your personal graph even if you meant a team. "
            "A public community is space='community:<uuid>' and can be read without joining. "
            "vinc_whoami lists every id you can pass and your role in each."
            + _access_line(forced_owner, caller))
    from . import entitlement
    try:
        rows = entitlement.list_spaces(forced_owner.split(":", 1)[1])
    except Exception:
        rows = None
    if rows:
        named = ", ".join(
            (r.get("name") or "team") + " (" + r["id"] + ", " + r["role"] + ")"
            for r in rows)
        line += " Teams you can reach: " + named + "."
    elif rows is None:
        line += " The team list could not be fetched right now; vinc_whoami retries it."
    try:
        joined = entitlement.list_communities(forced_owner.split(":", 1)[1])
    except Exception:
        joined = None
    if joined:
        line += " Communities you belong to: " + ", ".join(
            (r.get("name") or "community") + " (" + r["id"] + ", " + r["role"] + ")"
            for r in joined) + "."
    elif joined is None:
        line += " The community list could not be fetched right now; vinc_whoami retries it."
    return line + FIRST_VISIT + WHOAMI_FIRST


class _AuthForbidden(Exception):
    pass


class Dispatcher:
    hub = False
    client = ""

    def __init__(self, bridge: Bridge, *, hub: bool = False):
        self.bridge = bridge
        self.initialized = False
        self.hub = hub
        self.client = ""
        self.events = None

    def handle(self, msg: dict, forced_owner: str | None = None,
               plan: str | None = None, quota=None, quota_view=None,
               entitlements: dict | None = None, community_write=None, community_read=None,
               events_auth: dict | None = None, profile: str | None = None, *,
               ctx: toolcall.CallContext | None = None) -> dict | None:
        ctx = toolcall.context_of(ctx, forced_owner=forced_owner, plan=plan, quota=quota,
                                  quota_view=quota_view, entitlements=entitlements,
                                  community_write=community_write, community_read=community_read,
                                  events_auth=events_auth, profile=profile)
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        if method is None:
            return None
        if method.startswith("notifications/"):
            if method == "notifications/initialized":
                self.initialized = True
            return None
        version, bad = modern.classify(msg, PROTOCOL_VERSIONS)
        if bad is not None:
            return None if msg_id is None else bad.reply(msg_id)
        try:
            result = self._dispatch(method, params, ctx=ctx, modern_version=version)
        except events.EventsError as e:
            return None if msg_id is None else e.reply(msg_id)
        except _AuthForbidden as e:
            return None if msg_id is None else error_reply(msg_id, events.FORBIDDEN, str(e))
        except modern.MissingClientCapability as e:
            return None if msg_id is None else e.rejection().reply(msg_id)
        except _MethodNotFound:
            return error_reply(msg_id, -32601, f"method not found: {method}")
        except _QuotaDenied as e:
            return error_reply(msg_id, -32603, str(e))
        except (KeyError, ValueError) as e:
            return error_reply(msg_id, -32602, str(e))
        except Exception as e:
            return error_reply(msg_id, -32603, f"{type(e).__name__}: {e}")
        if msg_id is None:
            return None
        if version is not None:
            result = modern.complete(result)
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _dispatch(self, method: str, params: dict, *, ctx: toolcall.CallContext | None = None,
                  modern_version: str | None = None) -> dict:
        ctx = ctx if ctx is not None else toolcall.CallContext()
        return self._handler(method, modern_version)(method, params, ctx, modern_version)

    def _handler(self, method: str, modern_version: str | None):
        route = self._ROUTES.get(method)
        if route is None or (route.modern_only and modern_version is None):
            raise _MethodNotFound(method)
        return route.handler.__get__(self, type(self))

    def _discover(self, _method, _params, ctx, _modern_version) -> dict:
        forced_owner = ctx.forced_owner
        out = {"supportedVersions": modern.supported_versions(PROTOCOL_VERSIONS),
               "capabilities": _capabilities(modern_era=True),
               "ttlMs": modern.DISCOVER_TTL_MS,
               "cacheScope": "private" if forced_owner else "public"}
        txt = _where_am_i(forced_owner, ctx.caller)
        if txt:
            out["instructions"] = txt
        return out

    def _initialize(self, _method, params, ctx, _modern_version) -> dict:
        forced_owner = ctx.forced_owner
        if not self.hub:
            from . import run_protocol
            self.client = run_protocol.client_label(params.get("clientInfo"))
        want = params.get("protocolVersion")
        negotiated = want if want in PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
        info: dict = {"name": "vinc", "version": __version__}
        icon_base, website = "https://mcp.vincs.io", "https://vincs.io"
        if selfhost.enabled():
            icon_base = website = selfhost.public_url()
        if negotiated >= "2025-11-25" and icon_base:
            info["icons"] = [
                {"src": f"{icon_base}/favicon.png",
                 "mimeType": "image/png", "sizes": ["128x128"]},
                {"src": f"{icon_base}/favicon.svg",
                 "mimeType": "image/svg+xml", "sizes": ["any"]},
            ]
            info["websiteUrl"] = website
        out = {
            "protocolVersion": negotiated,
            "capabilities": _capabilities(),
            "serverInfo": info,
        }
        txt = _where_am_i(forced_owner, ctx.caller)
        if txt:
            out["instructions"] = txt
        return out

    def _ping(self, _method, _params, _ctx, _modern_version) -> dict:
        return {}

    def _tools_list(self, method, _params, ctx, modern_version) -> dict:
        profile = ctx.profile
        listed = _tool_specs(self.hub)
        if toolcall.is_oauth(ctx.caller):
            listed = [s for s in listed if s["name"] not in toolcall.OAUTH_HIDDEN_TOOLS]
        if profile is not None and profile != "all":
            listed = [s for s in listed if tools.in_profile(s["name"], profile)]
        out = {"tools": listed}
        return modern.with_cache_hints(out, method) if modern_version else out

    def _tools_call(self, _method, params, ctx, modern_version) -> dict:
        profile = ctx.profile
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        gone = community_tools.removed_message(name)
        if gone:
            return _tool_result(gone, name, is_error=True)
        if not tools.in_profile(name, profile):
            return _tool_result(_profile_refusal(name, profile), name, is_error=True)
        if (modern_version is not None and name == run_tasks.SUBMIT_TOOL
                and isinstance(args, dict) and "inputResponses" in params):
            answer = run_tasks.answer_of(params.get("inputResponses"))
            keep = {k: args[k] for k in ("space", "owner") if k in args}
            args = {**keep, "run": args.get("run"), **({"answer": answer} if answer else {})}
            name = run_tasks.SUBMIT_TOOL if answer else "vinc_runs"
        if not self.hub and self.client:
            from . import run_protocol
            args = run_protocol.with_host(name, args, self.client)
        outcome = toolcall.execute(name, args, self.bridge, ctx, hub=self.hub)
        if outcome.kind == "protocol_error":
            raise outcome.error
        if outcome.kind != "ok":
            return outcome.result
        if name in community_tools.ALL and outcome.result.get("isError"):
            return _tool_result(encoding.serialize_result(outcome.result), name, is_error=True)
        if modern_version is not None and name == run_tasks.SUBMIT_TOOL:
            carried = run_tasks.carry(outcome.result, params, args)
            if carried is not None:
                return carried
        toolcall.note_read(ctx, name, outcome.result)
        result = encoding.public_result(outcome.result)
        return _result_text(_mcp_text(name, args, result), name, args, result=result)

    def _skills(self, method, params, ctx, _modern_version) -> dict:
        forced_owner, plan, quota = ctx.forced_owner, ctx.plan, ctx.quota
        if community.is_space(forced_owner):
            raise PermissionError("Community roles are data. Add a role to your own graph before using it as a skill.")
        if quota is not None and forced_owner:
            denial = quota(forced_owner, plan)
            if denial is not None:
                raise _QuotaDenied(_denial_text(denial))
        if method == "skills/list":
            out = roles.list_skills(self.bridge, forced_owner, params.get("cursor"))
        elif method == "skills/get":
            out = roles.get_skill(self.bridge, params.get("uri"), forced_owner)
        elif method == "resources/list":
            out = roles.list_skill_resources(self.bridge, forced_owner, params.get("cursor"))
        else:
            out = roles.read_skill_resource(self.bridge, params.get("uri"), forced_owner)
        return modern.with_cache_hints(out, method)

    def _prompts(self, method, params, ctx, modern_version) -> dict:
        forced_owner, plan, quota = ctx.forced_owner, ctx.plan, ctx.quota
        if community.is_space(forced_owner):
            raise PermissionError("Community roles are data. Add a role to your own graph before using it as a prompt.")
        if quota is not None and forced_owner:
            denial = quota(forced_owner, plan)
            if denial is not None:
                raise _QuotaDenied(_denial_text(denial))
        if method == "prompts/list":
            listed = roles.list_prompts(self.bridge, forced_owner=forced_owner)
            out = {"prompts": builtin_prompts.listed() + listed["prompts"]}
            return modern.with_cache_hints(out, method) if modern_version else out
        name = params.get("name") or ""
        if builtin_prompts.is_builtin(name):
            return builtin_prompts.get(name, params.get("arguments") or {})
        return roles.get_prompt(name,
                                params.get("arguments") or {},
                                self.bridge, forced_owner=forced_owner)

    def _events(self, method: str, params: dict, ctx: toolcall.CallContext,
                _modern_version: str | None = None) -> dict:
        forced_owner, plan, quota, events_auth = ctx.forced_owner, ctx.plan, ctx.quota, ctx.events_auth
        if method == "events/list":
            return modern.with_cache_hints(
                {"events": events.definitions(webhook=self.events is not None)}, method)
        if method not in ("events/poll", "events/subscribe", "events/unsubscribe"):
            raise _MethodNotFound(method)
        owner = forced_owner or self.bridge.owner
        if community.is_space(owner):
            raise events.EventsError(events.FORBIDDEN, "events are not served in community spaces")
        if method == "events/poll":
            self._spend(quota, forced_owner, plan)
            return events.poll(self.bridge, params, owner=owner)
        principal = (events_auth or {}).get("principal")
        if method == "events/unsubscribe":
            if self.events is None:
                return {}
            if not forced_owner or not principal:
                raise events.EventsError(events.FORBIDDEN,
                                         "webhook subscriptions need an authenticated account")
            return self.events.unsubscribe(params, principal=principal)
        if self.events is None:
            raise events.EventsError(events.UNSUPPORTED,
                                     "webhook delivery is not enabled on this server",
                                     {"feature": "deliveryMode", "value": "webhook"})
        if not forced_owner or not principal:
            raise events.EventsError(events.FORBIDDEN,
                                     "webhook subscriptions need an authenticated account")
        self._spend(quota, forced_owner, plan)
        return self.events.subscribe(params, principal=principal, owner=forced_owner,
                                     can_write=bool((events_auth or {}).get("can_write")))

    def _tasks(self, method: str, params: dict, ctx: toolcall.CallContext,
               _modern_version: str | None = None) -> dict:
        forced_owner, plan, quota, events_auth = ctx.forced_owner, ctx.plan, ctx.quota, ctx.events_auth
        if not run_tasks.tasks_declared(run_tasks.client_capabilities(params)):
            raise modern.MissingClientCapability({"extensions": {run_tasks.EXTENSION: {}}})
        owner = forced_owner or self.bridge.owner
        if community.is_space(owner):
            raise _AuthForbidden("tasks are not served in community spaces")
        if method != "tasks/get" and forced_owner and not (events_auth or {}).get("can_write"):
            role = (events_auth or {}).get("role") or (ctx.caller or {}).get("role") or ""
            scope = (events_auth or {}).get("scope") or (ctx.caller or {}).get("scope") or ""
            if str(forced_owner).startswith("team:") and not tools.role_allows(role, "vinc_ingest"):
                if scope == "full" or role:
                    raise _AuthForbidden(f"role {role!r} may not call {method}")
            raise _AuthForbidden(
                f"this key is read-only: {method} writes to the graph. "
                "Mint a full-access key at https://vincs.io/account")
        self._spend(quota, forced_owner, plan)
        if method == "tasks/get":
            return run_tasks.get(self.bridge, owner, params,
                                 lambda view: _tool_result(encoding.serialize_result(view),
                                                           run_tasks.SUBMIT_TOOL, is_error=False))
        if method == "tasks/update":
            return run_tasks.update(self.bridge, owner, params)
        return run_tasks.cancel(self.bridge, owner, params)

    @staticmethod
    def _spend(quota, owner: str | None, plan) -> None:
        if quota is not None and owner:
            denial = quota(owner, plan)
            if denial is not None:
                raise _QuotaDenied(_denial_text(denial))

    _ROUTES = {
        **dict.fromkeys(run_tasks.METHODS, _Route(_tasks, modern_only=True)),
        **dict.fromkeys(_EVENT_METHODS, _Route(_events, modern_only=True)),
        "server/discover": _Route(_discover, modern_only=True),
        "initialize": _Route(_initialize),
        "ping": _Route(_ping),
        "tools/list": _Route(_tools_list),
        "tools/call": _Route(_tools_call),
        **dict.fromkeys(_SKILL_METHODS, _Route(_skills, modern_only=True)),
        "prompts/list": _Route(_prompts),
        "prompts/get": _Route(_prompts),
    }


MAX_RESULT_CHARS = 72_000
_MARKER_RESERVE = 1_000

_NARROW_HINT = {
    **dict.fromkeys(community_tools.READ_TOOLS, "use authenticated POST /v1/community/read for the whole result; for an Agent use the selected version's website export"),
    "vinc_graph": "the seed node itself is larger than the limit; read it with "
                  "vinc_brief or its document with vinc_doc_get, and its ring with "
                  "vinc_neighbors",
    "vinc_decide": "lower `depth` (e.g. 1)",
    "vinc_recall": "lower `limit` and continue with `next_cursor`, or narrow by "
                   "`domain`/`tags`",
    "vinc_search": "lower `limit`, use detail:'summary' (the default), or continue "
                   "with `next_cursor`",
    "vinc_brief": "lower `max_excerpts`, or ask a narrower question",
    "vinc_domains": "this owner has an unusually large domain set",
    "vinc_suggest_ties": "lower `limit`",
    "vinc_events": "lower `limit` and continue from the returned `cursor`",
}


def _tool_result(text: str, name: str, *, is_error: bool) -> dict:
    out = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if not is_error and name in ("search", "fetch"):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            out["structuredContent"] = payload
    return out


def _profile_refusal(name: str, profile: str) -> str:
    return (f"{name or 'This tool'} is not in this connection's tool profile '{profile}', so it "
            "did not run. For the full tool list, connect with profile=all on the MCP URL "
            "(or remove the profile parameter).")


def _mcp_text(name: str, args: dict, result) -> str:
    lean = tools.lean_result(name, args, result)
    if lean is result:
        return encoding.serialize_result(result)
    return json.dumps(lean, ensure_ascii=False, separators=(",", ":"))


def _result_text(text: str, name: str, args: dict, result=None) -> dict:
    if len(text) <= MAX_RESULT_CHARS:
        return _tool_result(text, name, is_error=False)
    shrink = tools.SHRINKERS.get(name)
    if shrink is not None:
        projected = tools.lean_project(name, args, result) if result is not None else None
        try:
            slim = shrink(projected if projected is not None else json.loads(text),
                          MAX_RESULT_CHARS - _MARKER_RESERVE)
        except Exception:
            slim = None
        if slim is not None:
            if projected is not None:
                slim_text = json.dumps(tools.lean_finish(name, slim, result),
                                       ensure_ascii=False, separators=(",", ":"))
            else:
                slim_text = _mcp_text(name, args, slim)
            if len(slim_text) <= MAX_RESULT_CHARS:
                return _tool_result(slim_text, name, is_error=False)
    hint = _NARROW_HINT.get(name, "request a narrower slice")
    msg = (f"Result too large: {len(text):,} characters (limit {MAX_RESULT_CHARS:,}). "
           f"Nothing was changed. Narrow the request — {hint}.")
    return {"content": [{"type": "text", "text": msg}], "isError": True,
            "_meta": {"vinc_too_large": {"chars": len(text),
                                         "limit": MAX_RESULT_CHARS, "tool": name}}}


class _MethodNotFound(Exception):
    pass


class _QuotaDenied(Exception):
    pass


def _denial_text(denial: dict) -> str:
    for part in denial.get("content") or []:
        if part.get("text"):
            return str(part["text"])
    return "rate limit reached"


def error_reply(msg_id, code: int, message: str) -> dict | None:
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id,
            "error": {"code": code, "message": message}}
