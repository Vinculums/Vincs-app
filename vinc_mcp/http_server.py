# -*- coding: utf-8 -*-
from __future__ import annotations

from contextlib import contextmanager
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from collections import OrderedDict
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from store import failure_codes, graph_access, httpbody, hub_contract
from store.envflag import truthy

from . import account_assertion, account_link, burst, edverify, entitlement, first_success, guards, hub_auth, hub_quota, mcp_post, modern, proxy_ops, spaces, toolcall, tools, viewurl, weekly_metrics

from . import bridge as bridge_mod
from .bridge import Bridge
from .hub_auth import _team_plan  # noqa: F401
from .hub_quota import (  # noqa: F401
    _DAY_S, _LEGACY_TEAM_PLAN, _PLANS_URL, _WARN_RATIO, _WINDOW, _burst_denial, _current_plan,
    _reset_phrase, _utc_iso, _with_quota_meta)
from .mcp_post import _ROLE_READS, _caller_of, _events_auth  # noqa: F401
from .oauth import CONNECT_TTL, OAuthGate
from .owner_tag import owner_tag
from .proxy_ops import (  # noqa: F401
    _ACCOUNT_ONLY_OPS, _ADMIN_OPS, _CAPPED_PROXY_OPS, _COMMUNITY_AGENT_DOC_RE, _COMMUNITY_AGENT_NODE_RE,
    _COMMUNITY_OBJECT_UUID, _COMMUNITY_PACK_DOC_RE, _COMMUNITY_PACK_NODE_RE, _COMMUNITY_PAGE_NODE_RE,
    _COMMUNITY_PROJECT_OPS, _COMMUNITY_PROJECTOR_SUB, _COMMUNITY_READ_OPS, _COMMUNITY_SOCIAL_DOC_RE,
    _COMMUNITY_SOCIAL_NODE_RE, _COMMUNITY_WIKI_RELS, _EDITOR_OPS, _JOB_ID_RE, _PROXY_OPS, _PURE_POST_OPS,
    _TEAM_REFUSED_OPS, _TEAM_ROLES, _community_page_node, _role_allows, team_role_tiers)
from .rpc import PROTOCOL_VERSIONS, Dispatcher
from .hub_http import MAX_BODY


_TEAM_OWNER_RE = re.compile(
    r"team:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_COMMUNITY_OWNER_RE = re.compile(
    r"community:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class PurgeNotExecuted(RuntimeError):
    pass


class PurgeFailed(RuntimeError):
    def __init__(self, owner: str, cause: BaseException, *, deleted: bool | None):
        super().__init__(f"{type(cause).__name__}")
        self.owner = owner
        self.cause = cause
        self.deleted = deleted


def _snapshot_failing(snap: object) -> bool:
    if not isinstance(snap, dict):
        return False
    if snap.get("failing"):
        return True
    state = snap.get("state")
    if isinstance(state, str) and state.startswith("fenced:"):
        return True
    age = snap.get("age_s")
    every = snap.get("every_s")
    if (snap.get("pending_write")
            and isinstance(age, (int, float)) and not isinstance(age, bool)
            and isinstance(every, (int, float)) and not isinstance(every, bool)
            and every > 0 and age > 5 * every):
        return True
    return False


def _purge_answer(out) -> tuple[int, dict]:
    if isinstance(out, dict) and out.get("executed") is True:
        return 200, out
    body = dict(out) if isinstance(out, dict) else {"result": out}
    if not isinstance(body.get("error"), str) or not body["error"]:
        body["error"] = "purge not executed"
    if body.get(failure_codes.KEY) == failure_codes.SIDECAR_WRITE_UNCONFIRMED:
        body.setdefault("cause", "failed_partway")
        body.setdefault("deleted", None)
        return 503, body
    body.setdefault("cause", "refused")
    body.setdefault("deleted", False)
    return 502, body


def _purge_failure(exc: BaseException, request_id: str) -> tuple[int, dict]:
    cause = exc.cause if isinstance(exc, PurgeFailed) else exc
    deleted = exc.deleted if isinstance(exc, PurgeFailed) else None
    name = type(cause).__name__
    if deleted:
        kind, text = "failed_partway", f"purge failed partway after the graph was deleted: {name}"
    elif isinstance(cause, json.JSONDecodeError):
        kind, text = "failed_partway", "purge failed partway: the graph service returned an unreadable answer"
    elif isinstance(cause, TimeoutError):
        kind, text = "unreachable", f"sidecar unreachable: {name}"
    elif isinstance(cause, (bridge_mod.SidecarUnreachable, ConnectionError, OSError)):
        kind, text, deleted = "unreachable", f"sidecar unreachable: {name}", False
    else:
        kind, text = "failed_partway", f"purge failed: {name}"
    return 502, {"error": text, "cause": kind, "deleted": deleted, "request_id": request_id}


_QUOTA_VIEW_MAX = 32
_QUOTA_OWNER_RE = re.compile(r"(user|team):[A-Za-z0-9_-]+")


_SPACE_PATH_RE = re.compile(r"\A/t/(" + spaces.UUID + r")(/.*)?\Z")

_ON_DEVICE: dict = {"ok": False, "on_device": True}


def profile_query(query: str) -> tuple[str | None, bool]:
    vals = urllib.parse.parse_qs(query or "", keep_blank_values=True).get("profile")
    if not vals:
        return None, False
    if len(vals) != 1 or vals[0] not in tools.TOOL_PROFILES:
        return None, True
    return vals[0], False


def _with_profile(meta: dict, profile: str | None) -> dict:
    if not profile:
        return meta
    return {**meta, "resource": meta["resource"] + "?profile=" + profile}


def split_space(path: str) -> tuple[str | None, str]:
    m = _SPACE_PATH_RE.match(path or "")
    if not m:
        return None, path
    return m.group(1).lower(), (m.group(2) or "/")


_FAVICON_PNG = base64.b64decode(
    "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"
)

_FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><style>.b{fill:#17171A}.p{fill:#4A4F8C}@media (prefers-color-scheme: dark){.b{fill:#EDEDEB}.p{fill:#8F96D9}}</style><path class="b" fill="#17171A" d="M13.46 18.97C14.21 19.62 14.92 19.88 15.81 20.35C16.89 20.92 17.72 21.57 18.91 21.89C19.97 20.99 20.85 19.81 21.99 18.97C25.17 16.61 29.7 15.58 33.61 15.85C34.88 15.94 36.04 16.43 37.28 16.56C38.45 14.94 39.34 12.38 40.21 10.5C41 8.79 42.11 7.09 42.56 5.28C41.34 4.37 39.73 3.83 38.27 3.34C36.54 2.76 34.73 2.26 32.9 2.15C28.06 1.83 21.64 4.04 18.31 7.63C16.56 9.51 15.54 11.77 14.7 14.16C14.16 15.68 13.49 17.36 13.46 18.97Z"/><path class="b" fill="#17171A" d="M10.03 26.14C8.68 27.29 7.44 29.08 6.29 30.48C5.25 31.74 4.14 33.11 3.38 34.55C2.95 35.36 2.7 36.27 2.48 37.15C1.77 39.99 1.85 42.09 3.87 44.41C4.98 45.68 6.86 46.78 8.3 47.66C10.38 48.92 12.98 50.26 15.25 51.08C16.65 50.02 19.33 46.69 19.93 45.03C19.3 43.93 18.3 42.91 17.53 41.85C15.9 39.6 14.99 36.63 14.9 33.87C14.87 33.09 14.84 32.14 14.93 31.37C15.08 30.25 15.42 29.29 15.37 28.17C14.06 27.25 11.63 26.5 10.03 26.14Z"/><path class="b" fill="#17171A" d="M59.26 29.31C56.71 29.53 53.24 30.61 50.77 31.43C50.43 31.54 49.6 31.72 49.36 31.92C49.2 32.04 49.16 32.16 49.12 32.35C49 32.91 49.1 33.75 49.08 34.35C49.05 35.21 48.88 36.23 48.69 37.07C47.42 42.83 42.98 47.05 37.49 48.88C36.46 49.22 35.17 49.62 34.09 49.69C32.5 49.81 30.91 49.64 29.36 49.3C28.3 49.08 27.25 48.73 26.2 48.67C24.95 50.04 22.34 54.45 21.87 56.22C22.81 57.54 24.34 58.44 25.74 59.28C27.88 60.57 30.49 61.68 33 61.83C39.71 62.22 46.89 58.87 52.24 55.04C54.46 53.45 56.71 51.75 58.38 49.56C62.2 44.55 62.97 37.49 60.47 31.75C60.09 30.87 59.79 30.09 59.26 29.31Z"/><path class="p" fill="#4A4F8C" d="M48.94 9.16C47.57 10.47 46.43 12.9 45.38 14.56C44.7 15.63 42.37 18.61 42.27 19.67C42.22 20.19 43.92 21.93 44.36 22.39C45.05 23.11 46.63 25.86 47.21 26.17C47.88 26.53 52.97 24.04 53.94 23.64C54.77 23.31 55.71 23.05 56.49 22.61C57.23 22.2 56.2 22.77 56.82 22.26C56.5 20.55 55.61 18.98 54.82 17.44C53.39 14.65 51.5 11.02 48.94 9.16Z"/></svg>"""

_GOOGLE_CONNECTED_APPS = Path(__file__).with_name("google_connected_apps.json")


def _google_connected_apps_tokens() -> list[str]:
    try:
        raw = json.loads(_GOOGLE_CONNECTED_APPS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    tokens = raw.get("verification_tokens") if isinstance(raw, dict) else None
    if not isinstance(tokens, list):
        return []
    return [t.strip() for t in tokens if isinstance(t, str) and t.strip()]


class MCPHTTPApp:
    def __init__(self, bridge: Bridge, *, static_token: str | None = None,
                 oauth: OAuthGate | None = None, verify_key=None,
                 verify_member=None, verify_community=None, community_write=None, community_read=None,
                 store=None, quota_config: dict | None = None,
                 mcp_seed: bytes | None = None, account_public: bytes | None = None,
                 connect_url: str | None = None, free_max_domains: int | None = None):
        if not static_token and oauth is None and verify_key is None:
            raise ValueError("no auth configured: static token, OAuth, or verify_key")
        self.bridge = bridge
        self.static_token = static_token or None
        self.oauth = oauth
        self.mcp_seed = mcp_seed
        self.account_public = account_public
        self.connect_url = (connect_url or "").rstrip("/") or None
        self.verify_key = verify_key
        self.verify_member = verify_member
        self.verify_community = verify_community
        self.community_write = community_write
        self.community_read = community_read
        self.store = store if store is not None else (oauth.store if oauth else None)
        self.quota_config = quota_config
        per_minute = (quota_config or {}).get("burst_per_minute") or 0
        self.burst = burst.BurstLimiter(per_minute) if per_minute > 0 else None
        self.free_max_domains = free_max_domains
        self.selfhost = None
        self._selfhost_lock = threading.Lock()
        self._session_clients: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._session_clients_lock = threading.Lock()
        self._dispatcher = Dispatcher(self.bridge, hub=True)
        self.first_success = (first_success.Tracker(self.store)
                              if self.store is not None and hasattr(self.store, "record_first_success") else None)
        from . import events
        if events.webhook_enabled():
            self._dispatcher.events = events.Runtime(self.bridge)
        from . import team_notify
        self.notifier = team_notify.Notifier(self.bridge) if team_notify.enabled() else None
        if self.notifier is not None:
            self.notifier.start()

    def selfhost_state(self, make):
        with self._selfhost_lock:
            if self.selfhost is None:
                self.selfhost = make()
            return self.selfhost

    def remember_client(self, principal: str, session: str, client: str) -> None:
        key = (principal, session)
        with self._session_clients_lock:
            self._session_clients[key] = client
            self._session_clients.move_to_end(key)
            while len(self._session_clients) > 4096:
                self._session_clients.popitem(last=False)

    def session_client(self, principal: str, session: str) -> str:
        key = (principal, session)
        with self._session_clients_lock:
            client = self._session_clients.get(key)
            if client is not None:
                self._session_clients.move_to_end(key)
                return client
            return "unknown"

    def note_mcp_call(self, auth: dict, session: str, msgs: list[dict], batch: bool) -> tuple[str, str]:
        principal = str(auth.get("member") or auth.get("owner") or "")
        for m in msgs:
            if m.get("method") == "initialize":
                params = m.get("params")
                info = params.get("clientInfo") if isinstance(params, dict) else None
                self.remember_client(principal, session, _client_tag(info))
        client = self.session_client(principal, session)
        if batch or len(msgs) != 1 or msgs[0].get("method") != "tools/call":
            return client, "-"
        params = msgs[0].get("params")
        name = params.get("name") if isinstance(params, dict) else None
        return client, _tool_tag(name)

    def quota_snapshot(self, owner: str, plan: str | None) -> dict | None:
        return hub_quota.quota_snapshot(self, owner, plan)

    def quota_view(self, owner: str, plan: str | None) -> dict | None:
        return hub_quota.quota_view(self, owner, plan)

    def quota_meta(self, spent: dict) -> dict | None:
        return hub_quota.quota_meta(self, spent)

    def quota_check(self, owner: str, plan: str | None) -> dict | None:
        return hub_quota.quota_check(self, owner, plan)

    def entitlements_for(self, plan: str | None) -> dict:
        if self.free_max_domains is None or _current_plan(plan) in entitlement.PAID_PLANS:
            return {}
        return {"max_domains": self.free_max_domains}

    def quota_for(self, auth: dict, spent: dict | None = None):
        return hub_quota.quota_for(self, auth, spent)

    def record_activity(self, owner: str | None, actor: str | None, name: str, result, *,
                        now: float | None = None) -> None:
        if self.store is None or not owner or not weekly_metrics.is_successful(result):
            return
        stag = weekly_metrics.activity_tag(owner)
        if not stag:
            return
        atag = weekly_metrics.activity_tag(actor or owner)
        try:
            self.store.record_activity(
                stag, atag,
                verified_query=weekly_metrics.is_verified_query(name, result),
                now=now)
        except Exception:  # noqa: BLE001
            pass

    def call_context(self, auth: dict, spent: dict | None = None, *,
                     profile: str | None = None) -> toolcall.CallContext:
        owner, plan = auth.get("owner"), auth.get("plan")
        actor = auth.get("member") or owner

        def _after(name, result):
            if getattr(self, "first_success", None) is not None and owner:
                self.first_success.note_read(owner, name, result)
            if owner:
                self.record_activity(owner, actor, name, result)

        return toolcall.CallContext(
            forced_owner=owner, plan=plan, quota=self.quota_for(auth, spent), quota_view=self.quota_view,
            entitlements=self.entitlements_for(plan) if owner else None,
            community_write=(lambda args: self.community_write(auth, args))
            if self.community_write is not None else None,
            community_read=(lambda args: self.community_read(auth, args))
            if self.community_read is not None else None,
            events_auth=_events_auth(auth), profile=profile, caller=_caller_of(auth),
            after_read=_after if owner and (getattr(self, "first_success", None) is not None
                                            or self.store is not None) else None)

    def dispatcher(self) -> Dispatcher:
        return self._dispatcher

    def resolve_auth(self, header: str | None, space: str | None = None,
                     *, presented_at: str = "/mcp") -> dict:
        return hub_auth.resolve_auth(self, header, space, presented_at=presented_at)

    def _resolve_self_hosted(self, header: str, space: str | None, presented_at: str,
                             miss: dict) -> dict:
        return hub_auth._resolve_self_hosted(self, header, space, presented_at, miss)

    def _resource_ok(self, rec: dict, presented_at: str) -> bool:
        return hub_auth._resource_ok(self, rec, presented_at)

    def _fresh_plan(self, owner: str | None, frozen: str | None) -> str | None:
        return hub_auth._fresh_plan(self, owner, frozen)

    def authorized(self, header: str | None) -> bool:
        return self.resolve_auth(header)["ok"]

    def member_connect_enabled(self) -> bool:
        return bool(self.oauth and self.mcp_seed and self.account_public and self.connect_url)

    def begin_member_connect(self, params: dict) -> str:
        if not self.member_connect_enabled():
            raise PermissionError("member connect is not configured")
        req_id, meta = self.oauth.begin_connect(params)
        cra = account_link.connect_request(self.mcp_seed, req_id, meta, CONNECT_TTL)
        return f"{self.connect_url}#req={urllib.parse.quote(req_id)}&cra={cra}"

    def complete_member_connect(self, params: dict) -> str:
        if not self.member_connect_enabled():
            raise PermissionError("member connect is not configured")
        req = params.get("req") or ""
        payload = edverify.verify_assertion(self.account_public, params.get("aa") or "",
                                            max_age=120)
        if (not payload or payload.get("typ") != "aa" or payload.get("iss") != "account"
                or payload.get("aud") != "mcp"):
            raise PermissionError("invalid or expired approval")
        if payload.get("req") != req or not req:
            raise PermissionError("approval does not match this request")
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub:
            raise ValueError("approval is missing a subject")
        plan = entitlement.normalize_plan(payload.get("plan"), source="account-assertion")
        return self.oauth.complete_connect(req, owner=f"user:{sub}", plan=plan)

    def purge_enabled(self) -> bool:
        return bool(self.account_public)

    def _purge_oauth_state(self, out, owner: str):
        if isinstance(out, dict) and out.get("executed") and self.store is not None:
            try:
                out["oauth"] = self.store.purge_owner(owner)
            except Exception as exc:
                raise PurgeFailed(owner, exc, deleted=True) from exc
        return out

    def _purge_graph(self, owner: str, label: str):
        try:
            out = self.bridge.request("POST", "/sync/purge-owner", body={"owner": owner})
        except Exception as exc:
            raise PurgeFailed(owner, exc, deleted=None) from exc
        if not (isinstance(out, dict) and out.get("executed") is True):
            code = out.get(failure_codes.KEY) if isinstance(out, dict) else None
            toolcall.log_failure("purge", label, owner, PurgeNotExecuted(str(code or "refused")))
        return self._purge_oauth_state(out, owner)

    def purge_owner_request(self, assertion: str, raw_body: bytes | None = None) -> dict:
        if not self.purge_enabled():
            raise PermissionError("purge is not configured")
        payload = account_assertion.verify(
            self.account_public, assertion, raw_body, ("purge",),
            refusal="invalid or expired purge request", once=self._claim_jti)
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub:
            raise ValueError("purge request is missing a subject")
        owner = f"user:{sub}"
        return self._purge_graph(owner, "purge-owner")

    def purge_team_request(self, assertion: str, raw_body: bytes | None = None) -> dict:
        if not self.purge_enabled():
            raise PermissionError("purge is not configured")
        payload = account_assertion.verify(
            self.account_public, assertion, raw_body, ("purge-team",),
            refusal="invalid or expired team purge request", once=self._claim_jti)
        graph_owner = payload.get("graph_owner")
        if not isinstance(graph_owner, str) or not _TEAM_OWNER_RE.fullmatch(graph_owner):
            raise ValueError("team purge request has an invalid graph owner")
        return self._purge_graph(graph_owner, "purge-team")

    def notify_request(self, op: str, assertion: str, raw_body: bytes | None = None) -> dict:
        from . import team_notify
        if not self.account_public:
            raise PermissionError("notify is not configured")
        typ = {"test": team_notify.TEST_TYP, "invalidate": team_notify.INVALIDATE_TYP}[op]
        account_assertion.verify(self.account_public, assertion, raw_body, (typ,),
                                 refusal="invalid or expired notify request", once=self._claim_jti)
        team, channel = team_notify.parse_request(raw_body, with_channel=op == "test")
        notifier = getattr(self, "notifier", None)
        if notifier is None or not team_notify.enabled():
            return {"status": "off", "error": "team_notify_off"}
        if op == "invalidate":
            notifier.invalidate(team)
            return {"status": "ok", "team": team}
        return {"status": "ok", **notifier.test(team, channel)}

    def notify_status(self, graph_owner: str) -> dict:
        from . import team_notify
        notifier = getattr(self, "notifier", None)
        if notifier is None or not team_notify.enabled():
            return {"kind": "notify.status", "executed": True, "on": False, "channels": None,
                    "failing": None}
        return notifier.status(graph_owner)

    def quota_request(self, assertion: str, raw_body: bytes | None = None) -> dict:
        if not self.account_public:
            raise PermissionError("quota view is not configured")
        account_assertion.verify(
            self.account_public, assertion, raw_body, ("quota",),
            refusal="invalid or expired quota request", once=None)
        try:
            spaces = json.loads(raw_body or b"{}").get("spaces")
        except (ValueError, AttributeError):
            raise ValueError("the body must be a JSON object") from None
        if not isinstance(spaces, list) or len(spaces) > _QUOTA_VIEW_MAX:
            raise ValueError(f"spaces must be a list of at most {_QUOTA_VIEW_MAX}")
        out = []
        for space in spaces:
            owner = space.get("owner") if isinstance(space, dict) else None
            if not isinstance(owner, str) or not _QUOTA_OWNER_RE.fullmatch(owner):
                raise ValueError("each space needs an owner of the form user:<id> or team:<id>")
            raw = space.get("plan")
            plan = None if raw is None else entitlement.normalize_plan(raw, source="quota-view")
            out.append({"owner": owner, "quota": self.quota_view(owner, plan)})
        return {"kind": "quota.view", "executed": True, "spaces": out}

    def usage_request(self, assertion: str, raw_body: bytes | None = None,
                      *, now: float | None = None) -> dict:
        if not self.account_public:
            raise PermissionError("usage dump is not configured")
        account_assertion.verify(
            self.account_public, assertion, raw_body, ("usage",),
            refusal="invalid or expired usage request", once=self._claim_jti)
        stats = self.bridge.request("GET", "/owner-stats")
        if not stats.get("executed"):
            raise RuntimeError(stats.get("error") or stats.get("note")
                               or "owner stats unavailable")
        t = time.time() if now is None else now
        cfg = self.quota_config or {}
        window_s = _DAY_S if self.quota_config else 0.0
        calls: dict[str, dict] = {}
        rows = self.store.usage_rows() if self.store is not None else []
        for row in rows:
            start, until = float(row["window_start"] or 0), float(row["locked_until"] or 0)
            active = bool(window_s) and (t - start) < window_s
            locked = until > t
            calls[row["owner"]] = {
                "count": int(row["count"] or 0) if (active or locked) else 0,
                "window_start": _utc_iso(start) if active else None,
                "locked_until": _utc_iso(until) if locked else None}
        graph = stats.get("owners") or {}
        owners = [{"owner": o, "graph": graph.get(o) or {},
                   "calls": calls.get(o) or {"count": 0, "window_start": None,
                                             "locked_until": None}}
                  for o in sorted(set(graph) | set(calls))]
        entities_by_type = stats.get("entities_by_type")
        return {"kind": "usage.dump", "executed": True, "generated_at": _utc_iso(t),
                "quota": {"enabled": bool(self.quota_config),
                          "window_s": window_s or None,
                          "free_limit": cfg.get("free_limit"),
                          "team_limit": None,
                          "exempt_owners": sorted(cfg.get("exempt_owners") or ())},
                "owners": owners,
                "entities_by_type": dict(entities_by_type) if isinstance(entities_by_type, dict) else {}}

    def retired_tool_keys_request(self, assertion: str, raw_body: bytes | None = None) -> dict:
        if not self.account_public:
            raise PermissionError("retired tool key count is not configured")
        account_assertion.verify(
            self.account_public, assertion, raw_body, ("usage",),
            refusal="invalid or expired usage request", once=self._claim_jti)
        stats = self.bridge.request("GET", "/owner-stats")
        if not stats.get("executed"):
            raise RuntimeError(stats.get("error") or stats.get("note")
                               or "owner stats unavailable")
        keys = ("disallowed_tools", "tool_servers", "nested_disallowed_tools", "nested_tool_servers")
        spaces = []
        for space, row in sorted((stats.get("owners") or {}).items()):
            counts = {k: int((row or {}).get(k) or 0) for k in keys}
            if any(counts.values()):
                spaces.append({"space": space, **counts})
        return {"kind": "retired_tool_keys.count", "executed": True,
                "total": {k: sum(r[k] for r in spaces) for k in keys},
                "spaces": spaces}

    def weekly_metrics_request(self, assertion: str, raw_body: bytes | None = None, *,
                               now: float | None = None) -> dict:
        if not self.account_public:
            raise PermissionError("weekly metrics are not configured")
        account_assertion.verify(
            self.account_public, assertion, raw_body, ("usage",),
            refusal="invalid or expired weekly metrics request", once=self._claim_jti)
        body: dict = {}
        if raw_body and raw_body.strip():
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("weekly metrics body must be valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("weekly metrics body must be a JSON object")
            body = parsed
        cfg = self.quota_config or {}
        exempt = list(cfg.get("exempt_owners") or ())
        return weekly_metrics.aggregate(
            self.store,
            exempt_owners=exempt,
            week=body.get("week"),
            week_start=body.get("week_start"),
            now=now)

    def graph_enabled(self) -> bool:
        return bool(self.account_public)

    _seen_jti: dict

    def _claim_jti(self, payload: dict) -> bool:
        seen = getattr(self, "_seen_jti", None)
        if seen is None:
            seen = self._seen_jti = {}
        return account_assertion.claim_jti(seen, payload)

    _body_matches = staticmethod(account_assertion.body_matches)

    def graph_owner_request(self, assertion: str, args: dict,
                            raw_body: bytes | None = None, seen: list | None = None) -> dict:
        if not self.graph_enabled():
            raise PermissionError("graph proxy is not configured")
        payload = account_assertion.verify(
            self.account_public, assertion, raw_body,
            ("proxy", "proxy-team", "proxy-conversion", "proxy-community"),
            refusal="invalid or expired proxy request", once=self._claim_jti)
        typ = payload.get("typ")
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub:
            raise ValueError("proxy request is missing a subject")
        op = payload.get("op")
        graph_access.note_op(op)
        host_admin = False
        if typ == "proxy-team" and op == "notify-status":
            graph_owner = payload.get("graph_owner")
            if not isinstance(graph_owner, str) or not _TEAM_OWNER_RE.fullmatch(graph_owner):
                raise ValueError("team proxy request has an invalid graph owner")
            return self.notify_status(graph_owner.lower())
        if typ == "proxy-conversion":
            actions = {"topic-conversion:" + a: a for a in ("preflight", "inventory-status", "stage", "status", "release", "cancel")}
            action = actions.get(op) if isinstance(op, str) else None
            if action is None:
                raise PermissionError("unsupported conversion capability")
            from uuid import UUID
            try:
                UUID(sub)
            except ValueError:
                raise PermissionError("invalid conversion subject") from None
            body = dict(args or {})
            for field in ("owner", "target", "run", "action", "_entitlements"):
                body.pop(field, None)
            body.update(owner=f"user:{sub}", action=action)
            if action not in ("preflight", "inventory-status"):
                target, run = payload.get("target"), payload.get("run")
                if not isinstance(target, str) or not _TEAM_OWNER_RE.fullmatch(target):
                    raise PermissionError("invalid conversion target")
                try:
                    UUID(run)
                except (ValueError, TypeError, AttributeError):
                    raise PermissionError("invalid conversion run") from None
                body.update(target=target, run=run)
            return self.bridge.request("POST", "/topic-conversion", body=body)
        route = _PROXY_OPS.get(op) if isinstance(op, str) else None
        if route is None:
            raise ValueError(f"unsupported proxy op: {op!r}")
        if op == "community-agent-import" and payload.get("scope") != "full":
            raise PermissionError("community Agent imports require full-access account authorization")
        method, path = route

        if typ == "proxy-community":
            from store import pkns
            if not pkns.enabled():
                raise PermissionError("community graphs require owner namespaced node keys")
            graph_owner = payload.get("graph_owner")
            if not isinstance(graph_owner, str) or not _COMMUNITY_OWNER_RE.fullmatch(graph_owner):
                raise ValueError("community proxy request has an invalid graph owner")
            role = payload.get("role")
            if payload.get("visibility") != "public" or role not in ("reader", "operator", "projector"):
                raise PermissionError("invalid public community capability")
            if role == "projector":
                if sub != _COMMUNITY_PROJECTOR_SUB or op not in _COMMUNITY_PROJECT_OPS:
                    raise PermissionError("invalid community projection capability")
                if op == "delete":
                    node = str(args.get("node") or "")
                    if not any(p.fullmatch(node) for p in (
                            _COMMUNITY_SOCIAL_NODE_RE, _COMMUNITY_AGENT_NODE_RE, _COMMUNITY_PACK_NODE_RE)):
                        if not _community_page_node(node) or args.get("stray_type") is not None:
                            raise PermissionError(
                                "only projected social, Agent metadata or wiki page nodes may be deleted")
                if op == "doc-delete":
                    ident = str(args.get("id") or "")
                    agent = _COMMUNITY_AGENT_DOC_RE.fullmatch(ident) or _COMMUNITY_PACK_DOC_RE.fullmatch(ident)
                    if not _COMMUNITY_SOCIAL_DOC_RE.fullmatch(ident) and not (
                            agent and agent.group(1).lower() == graph_owner[10:].lower()):
                        raise PermissionError("only projected social or owned Agent metadata documents may be deleted")
                if op == "delete-edge":
                    ends = (args.get("from"), args.get("to"))
                    rel = str(args.get("type") or "").strip().lower()
                    attach = rel == "attaches_to" and str(ends[0] or "").startswith("record:")
                    if (any(not _community_page_node(n) for n in ends)
                            or (rel not in _COMMUNITY_WIKI_RELS and not attach)):
                        raise PermissionError("only projected wiki page relations may be deleted")
            elif op not in _COMMUNITY_READ_OPS:
                raise PermissionError("community mutations must go through account revisions")
            owner = graph_owner.lower()
        elif typ == "proxy-team":
            graph_owner = payload.get("graph_owner")
            if not isinstance(graph_owner, str) or not _TEAM_OWNER_RE.fullmatch(graph_owner):
                raise ValueError("team proxy request has an invalid graph owner")
            if op in _TEAM_REFUSED_OPS:
                raise PermissionError(f"{op!r} is not available in a team graph")
            role = payload.get("role")
            if not isinstance(role, str) or not _role_allows(role, op):
                raise PermissionError(f"role {role!r} may not perform {op!r}")
            if role != "admin" and op not in proxy_ops.team_role_tiers()["viewer"] and hub_contract.ROLE_HOST_PREFIX in json.dumps(args or {}):
                raise PermissionError("only a team admin may change a host adapter")
            owner = graph_owner
            host_admin = role == "admin"
        else:
            owner = f"user:{sub}"
        if seen is not None:
            seen.append((owner, f"user:{sub}"))
        via = payload.get("via") if typ in ("proxy", "proxy-team") and payload.get("via") == "session" else None
        out = self.proxy_op(op, args, owner, actor=f"user:{sub}", plan=payload.get("plan"),
                            host_admin=host_admin, via=via)
        tracker = getattr(self, "first_success", None)
        if tracker is not None:
            tracker.note_write(owner, via=via, op=op, result=out)
        is_projector = (typ == "proxy-community"
                        and (payload.get("role") == "projector" or sub == _COMMUNITY_PROJECTOR_SUB))
        if not is_projector:
            self.record_activity(owner, f"user:{sub}", op, out)
        return out

    def proxy_op(self, op: str, args: dict | None, owner: str, *, actor: str,
                 plan: str | None = None, host_admin: bool = False, via: str | None = None,
                 ratify_origin: str | None = None) -> dict:
        return proxy_ops.proxy_op(self, op, args, owner, actor=actor, plan=plan, host_admin=host_admin,
                                  via=via, ratify_origin=ratify_origin)


READ_TIMEOUT = max(1, int(os.environ.get("VINC_MCP_READ_TIMEOUT") or 30))

MAX_CONNECTIONS = max(1, int(os.environ.get("VINC_MCP_MAX_CONNECTIONS") or 64))
HEALTH_RESERVED_SLOTS = max(1, int(os.environ.get("VINC_MCP_HEALTH_SLOTS") or 8))
MAX_OWNER_SLOTS = max(1, int(os.environ.get("VINC_MCP_MAX_OWNER_SLOTS") or 12))
PROBE_READ_TIMEOUT = min(5.0, float(READ_TIMEOUT))
_PROBE_PATHS = ("/health", "/readyz")
_PROBE_STATE = threading.local()


class _OwnerSlots:
    def __init__(self, limit: int = MAX_OWNER_SLOTS):
        self.limit = max(1, int(limit))
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}

    def acquire(self, owner: str) -> bool:
        with self._lock:
            n = self._counts.get(owner, 0)
            if n >= self.limit:
                return False
            self._counts[owner] = n + 1
            return True

    def release(self, owner: str) -> None:
        with self._lock:
            n = self._counts.get(owner, 0)
            if n <= 1:
                self._counts.pop(owner, None)
            else:
                self._counts[owner] = n - 1


class _OwnerSlotBusy(RuntimeError):
    pass
HOLD_S = max(1.0, float(os.environ.get("VINC_MCP_HOLD_S") or 90))


def _handoff_refused() -> str:
    try:
        from store.handoff import refused_here
        return refused_here()
    except Exception:   # noqa: BLE001
        return ""


class _Handler(BaseHTTPRequestHandler):
    server_version = "vinc-mcp"
    sys_version = ""
    timeout = READ_TIMEOUT

    def version_string(self) -> str:
        return self.server_version

    @property
    def app(self) -> MCPHTTPApp:
        return self.server.app  # type: ignore[attr-defined]

    def setup(self):
        if getattr(_PROBE_STATE, "probe_only", False):
            self.timeout = PROBE_READ_TIMEOUT
        super().setup()

    def handle_one_request(self):
        try:
            self.raw_requestline = self.rfile.readline(65537)
            if len(self.raw_requestline) > 65536:
                self.requestline = ""
                self.request_version = ""
                self.command = ""
                self.send_error(414)
                return
            if not self.raw_requestline:
                self.close_connection = True
                return
            if not self.parse_request():
                return
            if getattr(_PROBE_STATE, "probe_only", False):
                path = urllib.parse.urlparse(self.path).path
                if self.command != "GET" or path not in _PROBE_PATHS:
                    self.close_connection = True
                    self._json(503, {"error": "server_busy", "retryable": True, "retry_after_s": 5},
                               {"Retry-After": "5", "Connection": "close"})
                    return
            mname = "do_" + self.command
            if not hasattr(self, mname):
                self.send_error(501, f"Unsupported method ({self.command!r})")
                return
            getattr(self, mname)()
            self.wfile.flush()
        except TimeoutError:
            self.log_error("Request timed out")
            self.close_connection = True

    def _held(self) -> bool:
        ready = getattr(self.server, "ready", None)
        if ready is None or ready.is_set():
            return False
        if urllib.parse.urlparse(self.path).path in _PROBE_PATHS:
            refused = _handoff_refused()
            if refused:
                self._json(503, {"status": "unhealthy", "hold": True, "handoff": refused})
            else:
                self._json(200, {"status": "starting", "hold": True})
            return True
        if ready.wait(getattr(self.server, "hold_s", HOLD_S)):
            return False
        self._json(503, {"error": "starting", "retryable": True, "retry_after_s": 5},
                   {"Retry-After": "5"})
        return True

    _CORS_ORIGINS = ("https://claude.ai", "https://claude.com",
                     "https://chatgpt.com", "https://chat.openai.com",
                     "https://gemini.google.com",
                     "http://localhost:6274", "http://127.0.0.1:6274")

    def _cors_headers(self) -> dict:
        origin = self.headers.get("Origin")
        if not origin or origin not in self._CORS_ORIGINS:
            return {}
        return {"Access-Control-Allow-Origin": origin,
                "Vary": "Origin",
                "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                "Access-Control-Allow-Headers":
                    "Authorization, Content-Type, Mcp-Session-Id, Mcp-Protocol-Version, "
                    "Mcp-Method, Mcp-Name",
                "Access-Control-Expose-Headers": "Mcp-Session-Id, WWW-Authenticate",
                "Access-Control-Max-Age": "86400"}

    def _origin_rejected(self) -> bool:
        origin = self.headers.get("Origin")
        return bool(origin) and origin not in self._CORS_ORIGINS

    def _protocol_version_rejected(self) -> dict | None:
        want = self.headers.get("MCP-Protocol-Version")
        if want is None or want in PROTOCOL_VERSIONS or want in modern.MODERN_VERSIONS:
            return None
        return modern.unsupported(want, PROTOCOL_VERSIONS).reply(None)

    def do_OPTIONS(self):  # noqa: N802
        if self._held():
            return
        from . import rest_api
        if rest_api.handle(self, "OPTIONS"):
            return
        self.send_response(204)
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, code: int, obj: dict | list, headers: dict | None = None) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _plain(self, code: int, text: str, headers: dict | None = None) -> None:
        raw = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return None

    def _unauthorized(self, resource_path: str = "", profile: str | None = None) -> None:
        base = f'{self._issuer()}/.well-known/oauth-protected-resource'
        meta = base + (resource_path if resource_path.startswith("/") else "")
        if profile:
            meta += "?profile=" + profile
        self._json(401, {"error": "unauthorized"},
                   {"WWW-Authenticate": f'Bearer resource_metadata="{meta}"'})

    def _issuer(self) -> str:
        if self.app.oauth is not None:
            return self.app.oauth.issuer
        host = self.headers.get("Host") or "127.0.0.1"
        return f"http://{host}"

    def _basic_client_id(self) -> str:
        header = self.headers.get("Authorization") or ""
        if header[:6].lower() != "basic ":
            return ""
        try:
            raw = base64.b64decode(header[6:].strip()).decode("utf-8")
        except Exception:
            return ""
        return urllib.parse.unquote(raw.split(":", 1)[0]) if ":" in raw else ""

    def _take_body(self) -> dict:
        peeked = getattr(self, "_peeked_body", None)
        if peeked is not None:
            self._peeked_body = None
            return peeked
        return self._body()

    def _body(self) -> dict:
        self._raw_body = b""
        self._body_too_large = False
        try:
            rawb = httpbody.read_body(self.headers, self.rfile, MAX_BODY)
        except httpbody.BodyTooLarge:
            self._body_too_large = True
            self.close_connection = True
            return {}
        self._raw_body = rawb
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        try:
            if ctype == "application/x-www-form-urlencoded":
                return {k: v[0] for k, v in urllib.parse.parse_qs(rawb.decode("utf-8")).items()}
            return httpbody.parse_json(rawb)
        except ValueError:
            return {}

    def do_GET(self):  # noqa: N802
        if self._held():
            return
        from . import selfhost_web
        if selfhost_web.handle(self, "GET"):
            return
        from . import selfhost_static
        if selfhost_static.handle(self, "GET"):
            return
        from . import rest_api
        if rest_api.handle(self, "GET"):
            return
        url = urllib.parse.urlparse(self.path)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        gate = self.app.oauth
        if url.path in ("/favicon.ico", "/favicon.png"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_FAVICON_PNG)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(_FAVICON_PNG)
            return
        if url.path == "/favicon.svg":
            raw = _FAVICON_SVG.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "public, max-age=86400")
            self.end_headers()
            self.wfile.write(raw)
            return
        if url.path.startswith("/.well-known/oauth-protected-resource"):
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            rest = url.path[len("/.well-known/oauth-protected-resource"):]
            prof = profile_query(url.query)[0]
            if not rest or rest == "/":
                return self._json(200, _with_profile(gate.resource_metadata(), prof))
            rspace, rpath = split_space(rest)
            if rpath != "/mcp":
                return self._json(404, {"error": "no such resource"})
            return self._json(200, _with_profile(gate.resource_metadata(
                f"/t/{rspace}/mcp" if rspace else "/mcp"), prof))
        if url.path == "/.well-known/oauth-authorization-server":
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            return self._json(200, gate.as_metadata())
        if url.path == "/.well-known/openai-apps-challenge":
            token = (os.environ.get("VINC_OPENAI_APPS_CHALLENGE") or "").strip()
            if not token:
                return self._json(404, {"error": "openai apps challenge not configured"})
            return self._plain(200, token)
        if url.path == "/.well-known/google-connected-apps":
            tokens = _google_connected_apps_tokens()
            if not tokens:
                return self._json(404, {"error": "google connected apps verification not configured"})
            return self._json(200, {"verification_tokens": tokens})
        if url.path == "/authorize":
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            try:
                if params.get("key") or not self.app.member_connect_enabled():
                    location = gate.authorize(params)
                else:
                    location = self.app.begin_member_connect(params)
            except PermissionError as e:
                return self._json(403, {"error": str(e)})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            return self._redirect(location)
        if url.path == "/authorize/complete":
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            try:
                location = self.app.complete_member_connect(params)
            except PermissionError as e:
                return self._json(403, {"error": str(e)})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            return self._redirect(location)
        if url.path == "/mcp":
            return self._json(405, {"error": "SSE stream not provided; POST JSON-RPC"},
                              {"Allow": "POST, DELETE, OPTIONS"})
        if url.path in _PROBE_PATHS:
            body: dict = {"status": "ok"}
            store = getattr(self.app.oauth, "store", None)
            health = getattr(store, "health", None)
            if callable(health):
                try:
                    body["oauth_state"] = health()
                except Exception as exc:   # noqa: BLE001 — 진단이 헬스를 죽이지 않게
                    body["oauth_state"] = {"error": f"{type(exc).__name__}: {exc}"}
            bridge = getattr(self.app, "bridge", None)
            if bridge is not None:
                t0 = time.time()
                if not hasattr(bridge, "health_detail"):
                    detail = None
                elif truthy(urllib.parse.parse_qs(url.query).get("live", [""])[0]):
                    detail = bridge.health_detail(live=True)
                else:
                    detail = bridge.health_detail()
                body["sidecar"] = {"reachable": detail is not None,
                                   "check_ms": round((time.time() - t0) * 1000)}
                if detail:
                    if detail.get("status") and detail["status"] != "ok":
                        body["sidecar"]["store"] = detail["status"]
                        for k in ("provision_error", "error"):
                            if detail.get(k):
                                body["sidecar"][k] = detail[k]
                    if isinstance(detail.get("embed"), dict):
                        body["embed"] = detail["embed"]
                    if detail.get("snapshot") is not None:
                        body["graph_snapshot"] = detail["snapshot"]
                        snap = detail["snapshot"]
                        if _snapshot_failing(snap):
                            body["status"] = "degraded"
                            body["snapshot_failing"] = True
                    if isinstance(detail.get("schema"), dict):
                        body["schema"] = detail["schema"]
                    mirror = detail.get("node_mirror")
                    if isinstance(mirror, dict):
                        body["node_mirror"] = {k: mirror[k] for k in
                                               ("state", "reason", "index_ok") if k in mirror}
                    bg_jobs = detail.get("background_jobs")
                    if isinstance(bg_jobs, dict):
                        body["background_jobs"] = bg_jobs
                        if detail.get("background_jobs_failing") or any(
                                isinstance(v, dict) and v.get("failing")
                                for v in bg_jobs.values()):
                            body["background_jobs_failing"] = True
                    boot_failures = detail.get("boot_failures")
                    if isinstance(boot_failures, list) and boot_failures:
                        body["boot_failures"] = boot_failures
                    degraded: list[str] = []
                    if isinstance(body.get("embed"), dict) and body["embed"].get("state") == "gave_up":
                        degraded.append("embed_gave_up")
                    if isinstance(body.get("node_mirror"), dict) and body["node_mirror"].get("state") == "failed":
                        degraded.append("node_mirror_failed")
                    if degraded:
                        body["status"] = "degraded"
                        body["degraded_reasons"] = degraded
            return self._json(200, body)
        return self._json(404, {"error": f"no such route: GET {url.path}"})

    def do_POST(self):  # noqa: N802
        try:
            self._post()
        except httpbody.BadContentLength as exc:
            self._json(400, {"error": str(exc)})

    def _post(self):
        self._peeked_body = None
        if self._held():
            return
        from . import selfhost_web
        if selfhost_web.handle(self, "POST"):
            return
        from . import rest_api
        if rest_api.handle(self, "POST"):
            return
        url = urllib.parse.urlparse(self.path)
        gate = self.app.oauth
        if url.path == "/register":
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            try:
                key = urllib.parse.parse_qs(url.query).get("key", [""])[0]
                rebind = bool(gate.admin_key) and key == gate.admin_key
                return self._json(201, gate.register(self._body(), rebind=rebind))
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        if url.path == "/token":
            if gate is None:
                return self._json(404, {"error": "oauth disabled"})
            try:
                form = self._body()
                if isinstance(form, dict) and not form.get("client_id"):
                    form["client_id"] = self._basic_client_id()
                return self._json(200, gate.token(form))
            except ValueError as e:
                keys = ",".join(sorted(form)) if isinstance(form, dict) else "?"
                sys.stdout.write("[oauth] token rejected: %s (fields=%s)\n" % (e, keys))
                return self._json(400, {"error": "invalid_grant", "error_description": str(e)})
        space, spath = split_space(url.path)
        if spath == "/mcp":
            if self._origin_rejected():
                return self._json(403, {"error": "origin not allowed"})
            bad = self._protocol_version_rejected()
            if bad:
                msg = self._body()
                self._peeked_body = msg
                if not (isinstance(msg, dict) and msg.get("method") == "initialize"):
                    return self._json(400, bad)
            profile, bad_profile = profile_query(url.query)
            if bad_profile:
                return self._json(400, {"error": "unknown tool profile: use profile=read, "
                                                 "profile=core or profile=all"})
            try:
                auth = self._auth(space, presented_at=f"/t/{space}/mcp" if space else "/mcp")
            except entitlement.VerificationUnavailable:
                return self._verification_unavailable()
            if not auth["ok"]:
                if space:
                    return self._json(404, {"error": "no such route: POST "
                                                     + url.path})
                return self._unauthorized(profile=profile)
            try:
                with self._owner_slot(auth.get("owner")):
                    return mcp_post.answer(self, auth, space, profile)
            except _OwnerSlotBusy:
                return self._owner_rate_limited()
        if url.path in ("/sync/push", "/sync/pull", "/sync/docs-push", "/sync/docs-pull"):
            return self._sync(url.path)
        if url.path == "/internal/purge-owner":
            return self._internal_purge()
        if url.path == "/internal/purge-team":
            return self._internal_purge_team()
        if url.path == "/internal/graph-owner":
            return self._internal_graph()
        if url.path == "/internal/usage":
            return self._internal_usage()
        if url.path == "/internal/quota":
            return self._internal_quota()
        if url.path == "/internal/retired-tool-keys":
            return self._internal_retired_tool_keys()
        if url.path == "/internal/weekly-metrics":
            return self._internal_weekly_metrics()
        if url.path in ("/internal/notify/test", "/internal/notify/invalidate"):
            return self._internal_notify(url.path.rsplit("/", 1)[1])
        return self._json(404, {"error": f"no such route: POST {url.path}"})

    def do_PUT(self):  # noqa: N802
        if self._held():
            return
        from . import rest_api
        if rest_api.handle(self, "PUT"):
            return
        self.send_error(501, "Unsupported method ('PUT')")

    def do_DELETE(self):  # noqa: N802
        if self._held():
            return
        from . import rest_api
        if rest_api.handle(self, "DELETE"):
            return
        url = urllib.parse.urlparse(self.path)
        if url.path != "/mcp":
            return self._json(404, {"error": f"no such route: DELETE {url.path}"})
        if self._origin_rejected():
            return self._json(403, {"error": "origin not allowed"})
        try:
            ok = self.app.authorized(self.headers.get("Authorization"))
        except entitlement.VerificationUnavailable:
            return self._verification_unavailable()
        if not ok:
            return self._unauthorized()
        self.send_response(204)
        for k, v in self._cors_headers().items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return None

    def _internal_purge(self):
        if not self.app.purge_enabled():
            return self._json(503, {"error": "purge_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.purge_owner_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            owner = e.owner if isinstance(e, PurgeFailed) else None
            cause = e.cause if isinstance(e, PurgeFailed) else e
            request_id = toolcall.log_failure("purge", "purge-owner", owner, cause)
            return self._json(*_purge_failure(e, request_id))
        return self._json(*_purge_answer(out))

    def _internal_purge_team(self):
        if not self.app.purge_enabled():
            return self._json(503, {"error": "purge_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.purge_team_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            owner = e.owner if isinstance(e, PurgeFailed) else None
            cause = e.cause if isinstance(e, PurgeFailed) else e
            request_id = toolcall.log_failure("purge", "purge-team", owner, cause)
            return self._json(*_purge_failure(e, request_id))
        return self._json(*_purge_answer(out))

    def _internal_graph(self):
        if not self.app.graph_enabled():
            return self._json(503, {"error": "graph_proxy_disabled"})
        if httpbody.content_length(self.headers) > MAX_BODY:
            return self._json(413, {"error": "request body is too large"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        args = self._body()
        seen: list[str] = []
        started = time.perf_counter()
        with graph_access.capture() as access:
            try:
                out = self.app.graph_owner_request(assertion, args, raw_body=self._raw_body, seen=seen)
            except PermissionError:
                return self._json(401, {"error": "unauthorized"})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            except Exception as e:
                sys.stdout.write(f"[graph-owner] sidecar unreachable: {type(e).__name__}: {e}\n")
                sys.stdout.flush()
                return self._json(502, {"error": f"sidecar unreachable: {type(e).__name__}"})
        graph_access.emit(access, (time.perf_counter() - started) * 1000.0)
        if seen:
            self._owner_tag, self._channel = _owner_tag(seen[-1][0]), "web"
            self._actor = _actor_tag(seen[-1][1], seen[-1][0])
        return self._json(200, out)

    def _internal_quota(self):
        if not self.app.account_public:
            return self._json(503, {"error": "quota_view_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.quota_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        return self._json(200, out)

    def _internal_notify(self, op: str):
        if not self.app.account_public:
            return self._json(503, {"error": "notify_disabled", "status": "off"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.notify_request(op, assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except LookupError as e:
            return self._json(404, {"error": str(e)})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        return self._json(503 if out.get("status") == "off" else 200, out)

    def _internal_usage(self):
        if not self.app.account_public:
            return self._json(503, {"error": "usage_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.usage_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            sys.stdout.write(f"[usage] owner stats unavailable: {type(e).__name__}: {e}\n")
            sys.stdout.flush()
            return self._json(502, {"error": f"owner stats unavailable: {type(e).__name__}"})
        sys.stdout.write(f"[usage] dump served: owners={len(out.get('owners') or [])}\n")
        sys.stdout.flush()
        return self._json(200, out)

    def _internal_retired_tool_keys(self):
        if not self.app.account_public:
            return self._json(503, {"error": "usage_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.retired_tool_keys_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            return self._json(502, {"error": f"owner stats unavailable: {type(e).__name__}"})
        return self._json(200, out)

    def _internal_weekly_metrics(self):
        if not self.app.account_public:
            return self._json(503, {"error": "usage_disabled"})
        assertion = self.headers.get("X-Vinc-Assertion") or ""
        self._body()
        try:
            out = self.app.weekly_metrics_request(assertion, raw_body=self._raw_body)
        except PermissionError:
            return self._json(401, {"error": "unauthorized"})
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            return self._json(502, {"error": f"weekly metrics unavailable: {type(e).__name__}"})
        return self._json(200, out)

    def _sync(self, path: str):
        try:
            auth = self._auth()
        except entitlement.VerificationUnavailable:
            return self._verification_unavailable()
        if not auth["ok"]:
            return self._unauthorized()
        owner = auth["owner"]
        if not owner:
            return self._json(400, {"error": "sync requires a member-scoped key "
                                             "(static-token auth has no owner)"})
        try:
            with self._owner_slot(owner):
                return self._sync_with_slot(path, auth, owner)
        except _OwnerSlotBusy:
            return self._owner_rate_limited()

    def _sync_with_slot(self, path: str, auth: dict, owner: str):
        if path in ("/sync/push", "/sync/docs-push") and auth.get("scope") != "full":
            return self._json(403, {"error": "this key is read-only: sync push "
                                             "writes to the graph"})
        body = self._body()
        if self._body_too_large:
            return self._json(413, {"error": "request body is too large"},
                              headers={"Connection": "close"})
        try:
            if path == "/sync/pull":
                params = {"owner": owner, "since": int(body.get("since") or 0)}
                if body.get("all") is True:
                    params["all"] = "1"
                handles = body.get("handles")
                if isinstance(handles, list) and "entity" in handles:
                    params["entity"] = "1"
                    if body.get("only") == "entity":
                        params["only"] = "entity"
                out = self.app.bridge.request("GET", "/sync/pull-delta", params=params)
            elif path == "/sync/docs-pull":
                params = {"owner": owner, "since": int(body.get("since") or 0)}
                if body.get("all") is True:
                    params["all"] = "1"
                out = self.app.bridge.request("GET", "/sync/docs-export", params=params)
            elif path == "/sync/docs-push":
                out = self.app.bridge.request("POST", "/sync/docs-apply", body={
                    "owner": owner, "payload": body.get("payload") or {}})
            else:
                from . import run_state
                out = run_state.push(self.app.bridge, owner, body.get("bundle") or {})
        except Exception as e:
            return self._json(502, {"error": f"sidecar unreachable: {type(e).__name__}"})
        return self._json(200, out)

    def _verification_unavailable(self):
        return self._json(503, {"error": "verification_unavailable"},
                          headers={"Retry-After": "1"})

    def _owner_rate_limited(self):
        return self._json(429, {"error": "too_many_concurrent_requests", "retryable": True, "retry_after_s": 2},
                          {"Retry-After": "2"})

    @contextmanager
    def _owner_slot(self, owner: str | None):
        slots = getattr(self.server, "_owner_slots", None)
        key = str(owner or "").strip()
        if slots is None or not key:
            yield
            return
        if not slots.acquire(key):
            raise _OwnerSlotBusy(key)
        try:
            yield
        finally:
            slots.release(key)

    def _auth(self, space: str | None = None, *, presented_at: str | None = None) -> dict:
        auth = self.app.resolve_auth(self.headers.get("Authorization"), space,
                                     presented_at=presented_at or "/mcp")
        self._owner_tag = _owner_tag(auth.get("owner")) if auth.get("ok") else None
        self._channel = "agent" if self._owner_tag else None
        self._actor = _actor_tag(auth.get("member"), auth.get("owner")) if self._owner_tag else None
        return auth

    def log_message(self, fmt, *args):
        sys.stdout.write("[http] %s %s\n" % (self.address_string(), fmt % args))
        sys.stdout.flush()

    def log_request(self, code="-", size="-"):
        tag, self._owner_tag = getattr(self, "_owner_tag", None), None
        channel, self._channel = getattr(self, "_channel", None), None
        actor, self._actor = getattr(self, "_actor", None), None
        client, self._client = getattr(self, "_client", None), None
        tool, self._tool = getattr(self, "_tool", None), None
        try:
            n = int(code)
        except (TypeError, ValueError):
            n = 0
        if n and n < 400 and not tag:
            return
        line = (self.requestline or "").split("?")[0]
        suffix = ""
        if tag:
            suffix = f" owner={tag} channel={channel or 'agent'}"
            if actor:
                suffix += f" actor={actor}"
            if client:
                suffix += f" client={client}"
            if tool:
                suffix += f" tool={tool}"
        self.log_message('"%s" %s %s%s', line, code, size, suffix)


_SAFE_LOG_TOKEN = re.compile(r"[^a-z0-9._-]+")


def _client_tag(info) -> str:
    if not isinstance(info, dict):
        return "unknown"
    raw = info.get("name")
    if not isinstance(raw, str):
        return "unknown"
    cleaned = _SAFE_LOG_TOKEN.sub("-", raw.strip().lower()).strip("._-")[:32].strip("._-")
    return cleaned or "unknown"


def _tool_tag(name) -> str:
    if not isinstance(name, str):
        return "-"
    cleaned = _SAFE_LOG_TOKEN.sub("-", name.strip().lower()).strip("._-")[:64].strip("._-")
    return cleaned or "-"


def _actor_tag(member: str | None, owner: str | None, now: float | None = None) -> str | None:
    secret = os.environ.get("VINC_ACTOR_TAG_SECRET") or ""
    if not secret or not isinstance(member, str) or not member.startswith("user:"):
        return None
    if not isinstance(owner, str) or owner.lower().startswith("user:"):
        return None
    month = time.strftime("%Y-%m", time.gmtime(time.time() if now is None else now))
    key = hmac.new(secret.encode(), month.encode(), hashlib.sha256).digest()
    return hmac.new(key, member.encode(), hashlib.sha256).hexdigest()[:12]


_owner_tag = owner_tag


class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, max_connections: int = MAX_CONNECTIONS,
                 health_slots: int = HEALTH_RESERVED_SLOTS,
                 max_owner_slots: int = MAX_OWNER_SLOTS, **kwargs):
        super().__init__(*args, **kwargs)
        self._slots = threading.BoundedSemaphore(max_connections)
        self._health_slots = threading.BoundedSemaphore(health_slots)
        self._owner_slots = _OwnerSlots(max_owner_slots)
        self._probe_lock = threading.Lock()
        self._probe_requests: set[int] = set()

    def process_request(self, request, client_address):
        if self._slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except Exception:
                self._slots.release()
                raise
            return
        hs = getattr(self, "_health_slots", None)
        if hs is not None and hs.acquire(blocking=False):
            try:
                request.settimeout(PROBE_READ_TIMEOUT)
            except Exception:
                pass
            rid = id(request)
            with self._probe_lock:
                self._probe_requests.add(rid)
            try:
                super().process_request(request, client_address)
            except Exception:
                with self._probe_lock:
                    self._probe_requests.discard(rid)
                hs.release()
                raise
            return
        try:
            request.sendall(
                b"HTTP/1.1 503 Service Unavailable\r\n"
                b"Retry-After: 5\r\n"
                b"Content-Length: 0\r\n"
                b"Connection: close\r\n\r\n")
        except OSError:
            pass
        self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        lock = getattr(self, "_probe_lock", None)
        is_probe = False
        if lock is not None:
            rid = id(request)
            with lock:
                if rid in self._probe_requests:
                    self._probe_requests.remove(rid)
                    is_probe = True
        _PROBE_STATE.probe_only = is_probe
        try:
            super().process_request_thread(request, client_address)
        finally:
            _PROBE_STATE.probe_only = False
            if is_probe:
                self._health_slots.release()
            else:
                self._slots.release()


def make_server(app: MCPHTTPApp, host: str = "127.0.0.1", port: int = 8790,
                *, max_connections: int = MAX_CONNECTIONS,
                health_slots: int = HEALTH_RESERVED_SLOTS,
                max_owner_slots: int = MAX_OWNER_SLOTS) -> ThreadingHTTPServer:
    httpd = BoundedHTTPServer((host, port), _Handler, max_connections=max_connections,
                              health_slots=health_slots, max_owner_slots=max_owner_slots)
    httpd.app = app  # type: ignore[attr-defined]
    return httpd


class _HeldHTTPServer(BoundedHTTPServer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.app = None
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.hold_s = HOLD_S

    def shutdown(self):
        self.stopping.set()
        super().shutdown()

    def server_close(self):
        self.stopping.set()
        super().server_close()


def make_held_server(bridge: Bridge, build, *, host: str = "127.0.0.1", port: int = 8790,
                     hold_s: float | None = None, retry_s: float = 1.0) -> _HeldHTTPServer:
    httpd = _HeldHTTPServer((host, port), _Handler, max_connections=MAX_CONNECTIONS)
    if hold_s is not None:
        httpd.hold_s = hold_s
    started = time.monotonic()

    def assemble() -> None:
        last = None
        while True:
            try:
                kwargs = build()
                break
            except Exception as exc:                          # noqa: BLE001 — 준비될 때까지 다시
                why = f"{type(exc).__name__}: {exc}"
                if why != last:
                    print(f"[mcp] hold — not ready: {why}", file=sys.stderr, flush=True)
                    last = why
                if httpd.stopping.wait(retry_s):
                    return
        httpd.app = MCPHTTPApp(bridge, **kwargs)
        httpd.ready.set()
        print(json.dumps({"host": host, "port": httpd.server_address[1], "hold": True,
                          "ready_after_s": round(time.monotonic() - started, 1)}), flush=True)

    threading.Thread(target=assemble, name="vinc-mcp-hold", daemon=True).start()
    return httpd


def serve_http_held(bridge: Bridge, build, *, host: str = "127.0.0.1", port: int = 8790,
                    hold_s: float | None = None) -> int:
    httpd = make_held_server(bridge, build, host=host, port=port, hold_s=hold_s)
    from . import run_protocol, selfhost_seats
    selfhost_seats.start_checker()
    run_protocol.start_closing_person_waits(bridge)
    print(json.dumps({"host": host, "port": httpd.server_address[1], "hold": True,
                      "hold_s": httpd.hold_s}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        bridge.close()
    return 0


def serve_http(bridge: Bridge, *, host: str = "127.0.0.1", port: int = 8790,
               static_token: str | None = None, oauth: OAuthGate | None = None,
               verify_key=None, verify_member=None, verify_community=None, community_write=None, community_read=None,
               quota_config: dict | None = None,
               mcp_seed: bytes | None = None, account_public: bytes | None = None,
               connect_url: str | None = None, free_max_domains: int | None = None) -> int:
    app = MCPHTTPApp(bridge, static_token=static_token, oauth=oauth,
                     verify_key=verify_key, verify_member=verify_member,
                     verify_community=verify_community, community_write=community_write, community_read=community_read,
                     quota_config=quota_config,
                     mcp_seed=mcp_seed, account_public=account_public,
                     connect_url=connect_url, free_max_domains=free_max_domains)
    httpd = make_server(app, host, port)
    from . import run_protocol, selfhost_seats
    selfhost_seats.start_checker()
    run_protocol.start_closing_person_waits(bridge)
    modes = [m for m, on in (("static", static_token), ("oauth", oauth),
                             ("apikey", verify_key),
                             ("member", app.member_connect_enabled())) if on]
    print(json.dumps({"host": host, "port": httpd.server_address[1],
                      "auth": "+".join(modes) or "none",
                      "quota": bool(quota_config),
                      "free_max_domains": free_max_domains}), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
        bridge.close()
    return 0
