from __future__ import annotations

import json
import logging
import math
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, fields
from typing import Any, Callable, ContextManager

from . import community, community_tools, selfhost, tools, viewurl

_log = logging.getLogger("vinc.mcp.failure")

UNREADABLE_ANSWER = "The graph service returned an unreadable answer."
ACCOUNT_URL = "https://vincs.io/account"
PREVIEW_NEEDS_FULL_KEY = frozenset({"vinc_tokens_import", "vinc_ingest_rows", "vinc_doc_extract",
                                    "vinc_doc_extract_preview", "vinc_doc_extract_apply"})
OAUTH_HIDDEN_TOOLS = frozenset({"vinc_community_pack_share", "vinc_community_pack_withdraw",
                                "vinc_community_share_create", "vinc_community_share_version",
                                "vinc_community_share_withdraw"})
REFUSAL_CODES = {"on_device": "on_device_space", "space_not_found": "space_not_found",
                 "role_denied": "role_forbidden", "read_only": "read_only_key",
                 "key_required": "full_access_key_required"}
PREVIEW_RATE_TOOLS = frozenset({"vinc_doc_extract_preview"})
PREVIEW_WINDOW_S = 60.0


def read_only_message(name: str) -> str:
    if name in PREVIEW_NEEDS_FULL_KEY:
        return (f"this key is read-only: {name} writes to the graph, and its previews and dry runs also "
                f"need a full-access key. Mint a full-access key at {ACCOUNT_URL}")
    return f"this key is read-only: {name} writes to the graph. Mint a full-access key at {ACCOUNT_URL}"


def key_required_message(name: str) -> str:
    return (f"{name} needs a full-access API key: an OAuth sign-in cannot publish or withdraw in a "
            f"community. Mint a full-access key at {ACCOUNT_URL} and connect with it as a Bearer token.")


def is_oauth(auth: dict | None) -> bool:
    return isinstance(auth, dict) and auth.get("source") == "oauth"


def oauth_hidden(name: str, auth: dict | None) -> bool:
    return name in OAUTH_HIDDEN_TOOLS and is_oauth(auth)


class _OwnerRate:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._calls: dict[str, list[float]] = {}

    def wait(self, owner: str, limit: int, window_s: float, now: float) -> float:
        with self._lock:
            if len(self._calls) > 10_000:
                self._calls = {k: v for k, v in self._calls.items() if v and now - v[-1] < window_s}
            kept = [t for t in self._calls.get(owner, ()) if now - t < window_s]
            if len(kept) >= limit:
                self._calls[owner] = kept
                return kept[0] + window_s - now
            kept.append(now)
            self._calls[owner] = kept
            return 0.0

    def clear(self) -> None:
        with self._lock:
            self._calls.clear()


PREVIEW_RATE = _OwnerRate()


def _preview_denial(name: str, owner: str) -> dict | None:
    limit = tools.doc_extract_preview_per_minute()
    wait = PREVIEW_RATE.wait(owner, limit, PREVIEW_WINDOW_S, time.monotonic())
    if wait <= 0:
        return None
    secs = max(1, int(math.ceil(wait)))
    text = (f"Too many previews in a short time: {name} allows {limit} calls a minute per owner. "
            f"Nothing was run. Try again in {secs}s.")
    return {"content": [{"type": "text", "text": text}], "isError": True,
            "_meta": {"vinc_rate": {"limit": limit, "window_s": int(PREVIEW_WINDOW_S),
                                    "retry_after_s": secs}}}


def log_failure(kind: str, name: str, owner: str | None, exc: BaseException) -> str:
    from .owner_tag import owner_tag as _owner_tag
    request_id = uuid.uuid4().hex[:16]
    _log.warning("%s failure tool=%s owner=%s error=%s request_id=%s", kind, name or "-",
                 _owner_tag(owner) or "-", type(exc).__name__, request_id)
    if _log.isEnabledFor(logging.DEBUG):
        frames = "".join(traceback.format_tb(exc.__traceback__))
        _log.debug("%s failure request_id=%s error=%s\n%s", kind, request_id,
                   type(exc).__name__, frames)
    return request_id


@dataclass(frozen=True)
class Outcome:
    kind: str
    result: dict | None = None
    auth: dict | None = None
    message: str = ""
    error: Exception | None = None


@dataclass(frozen=True)
class CallContext:
    forced_owner: str | None = None
    plan: str | None = None
    quota: Callable[[str, str | None], dict | None] | None = None
    quota_view: Callable[[str, str | None], dict | None] | None = None
    entitlements: dict | None = None
    community_write: Callable[[dict], Any] | None = None
    community_read: Callable[[dict], Any] | None = None
    events_auth: dict | None = None
    profile: str | None = None
    caller: dict | None = None
    after_read: Callable[[str, Any], Any] | None = None


def note_read(ctx: CallContext | None, name: str, result: Any) -> None:
    hook = ctx.after_read if ctx is not None else None
    if hook is None:
        return
    try:
        hook(name, result)
    except Exception:  # noqa: BLE001
        pass


def context_of(ctx: CallContext | None, **keywords) -> CallContext:
    unknown = set(keywords) - {f.name for f in fields(CallContext)}
    if unknown:
        raise TypeError("unknown call context field: " + ", ".join(sorted(unknown)))
    given = {key: value for key, value in keywords.items() if value is not None}
    if ctx is None:
        return CallContext(**given)
    if given:
        raise TypeError("pass ctx or the separate keywords, not both: " + ", ".join(sorted(given)))
    return ctx


def preflight(name: str, args: dict, *, base_auth: dict,
              address_space: str | None, authenticate: Callable[[str], dict],
              valid_space: Callable[[str], bool]) -> Outcome:
    auth = base_auth
    if not address_space:
        want = str(args.get("space") or "").strip().lower()
        if not want and args.get("url"):
            want = viewurl.space_of(str(args["url"]))
            if want == viewurl.LOCAL:
                return Outcome("on_device", message=(
                    "that address points at a graph kept on one device (the desktop app "
                    "in local mode), which this hosted connector cannot read. Use the "
                    "desktop app's own connector on that device."))
        if want and want != viewurl.PERSONAL:
            if selfhost.enabled():
                return Outcome("space_not_found", message=selfhost.NO_SPACES)
            if not valid_space(want):
                return Outcome("space_not_found", message=(
                    "no such space. Call vinc_whoami to see the spaces you can reach."))
            auth = authenticate(want)
            if not auth["ok"]:
                return Outcome("space_not_found", message=(
                    "no such space. Call vinc_whoami to see the spaces you can reach."))
    is_community = community.is_space(auth.get("owner"))
    if name in community.RETIRED_TOOLS:
        return Outcome("ok", auth=auth)
    if is_community and tools.tool_tier(name) != "viewer" and not community_tools.is_write(name):
        return Outcome("role_denied", auth=auth,
                       message=("Community mutations require a vinc_community_<action> write tool and an "
                                "explicit community space."))
    if str(auth.get("owner") or "").startswith("team:"):
        role = auth.get("role") or ""
        if not tools.role_allows(role, name):
            return Outcome("role_denied", auth=auth,
                           message=f"role {role!r} may not call {name}")
    if auth.get("scope") != "full" and tools.tool_tier(name) != "viewer":
        return Outcome("read_only", auth=auth, message=read_only_message(name))
    if oauth_hidden(name, auth):
        return Outcome("key_required", auth=auth, message=key_required_message(name))
    if community_tools.is_write(name) and not is_community:
        return Outcome("role_denied", auth=auth,
                       message="Community writes require an explicit community:<uuid> space.")
    if community_tools.is_read(name) and not is_community:
        return Outcome("role_denied", auth=auth,
                       message="Community reads require an explicit community:<uuid> space.")
    return Outcome("ok", auth=auth)


def refusal_result(kind: str, message: str, name: str = "") -> dict:
    out: dict = {"isError": True, "content": [{"type": "text", "text": message}]}
    if kind == "key_required" or (kind == "read_only" and name in PREVIEW_NEEDS_FULL_KEY):
        out["_meta"] = {"vinc_refusal": {"code": REFUSAL_CODES[kind]}}
    return out


def partial_search(result) -> dict | None:
    if not isinstance(result, dict) or not result.get("node_hits"):
        return None
    error = str(result.get("error") or "")
    if not error and result.get("executed") is not False:
        return None
    if error == "store_busy" or error.startswith(("invalid_", "stale_cursor")):
        return None
    out = {key: value for key, value in result.items() if key != "error"}
    out["search_error"] = error or "chunk search did not run"
    out["executed"] = True
    return out


def _whoami_quota(result: dict, owner: str | None, plan: str | None,
                  view: Callable[[str, str | None], dict | None]) -> dict:
    if not owner or community.is_space(owner):
        return result
    out = dict(result)
    here = view(owner, plan)
    if here is not None:
        out["quota"] = here
    if isinstance(out.get("spaces"), list):
        rows = []
        for row in out["spaces"]:
            q = (here if row.get("id") == "personal"
                 else view("team:" + str(row.get("id")), row.get("plan")))
            rows.append({**row, "quota": q} if q is not None else row)
        out["spaces"] = rows
    return out


def call(name: str, args: dict | None, bridge: Any = None, *,
         open_bridge: Callable[[], ContextManager] | None = None, **keywords) -> dict:
    if open_bridge is not None and bridge is not None:
        raise TypeError("pass bridge or open_bridge, not both")
    tools.validate_args(name, args)
    if open_bridge is None:
        return tools.call(name, args, bridge, **keywords)
    with open_bridge() as opened:
        return tools.call(name, args, opened, **keywords)


def execute(name: str, args: dict | None, bridge: Any, ctx: CallContext | None = None, *,
            hub: bool = False, forced_owner: str | None = None, plan: str | None = None,
            quota: Callable[[str, str | None], dict | None] | None = None,
            quota_view: Callable[[str, str | None], dict | None] | None = None,
            entitlements: dict | None = None,
            community_write=None, community_read=None) -> Outcome:
    ctx = context_of(ctx, forced_owner=forced_owner, plan=plan, quota=quota, quota_view=quota_view,
                     entitlements=entitlements, community_write=community_write,
                     community_read=community_read)
    args = args or {}
    try:
        tools.validate_args(name, args)
    except tools.InvalidArgument as exc:
        return Outcome("invalid_argument", result=exc.result(), error=exc)
    if oauth_hidden(name, ctx.caller):
        return Outcome("key_required", result=refusal_result("key_required", key_required_message(name), name))
    if name in PREVIEW_RATE_TOOLS:
        owner = ctx.forced_owner or args.get("owner") or getattr(bridge, "owner", None) or "local"
        denial = _preview_denial(name, str(owner))
        if denial is not None:
            return Outcome("quota", result=denial)
    if ctx.quota is not None and ctx.forced_owner:
        denial = ctx.quota(ctx.forced_owner, ctx.plan)
        if denial is not None:
            return Outcome("quota", result=denial)
    try:
        result = tools.call(name, args, bridge, hub=hub, ctx=ctx)
    except tools.InvalidArgument as exc:
        return Outcome("invalid_argument", result=exc.result(), error=exc)
    except Exception as exc:  # noqa: BLE001
        log_failure("tool", name, ctx.forced_owner, exc)
        if isinstance(exc, json.JSONDecodeError):
            text = f"upstream_unavailable: {UNREADABLE_ANSWER}"
        else:
            text = f"{type(exc).__name__}: {exc}"
        return Outcome("error", result={"content": [{"type": "text", "text": text}],
                                        "isError": True}, error=exc)
    if name == "vinc_whoami" and ctx.quota_view is not None and isinstance(result, dict):
        result = _whoami_quota(result, ctx.forced_owner, ctx.plan, ctx.quota_view)
    return Outcome("ok", result=with_space(name, result, ctx.forced_owner))


def answering_space(owner: str | None) -> dict | None:
    owner = str(owner or "").strip().lower()
    if not owner:
        return None
    if owner.startswith("team:"):
        return {"id": owner[len("team:"):], "kind": "team"}
    if community.is_space(owner):
        return {"id": owner, "kind": "community"}
    return {"id": viewurl.PERSONAL, "kind": "personal"}


def with_space(name: str, result: Any, owner: str | None) -> Any:
    if (tools.tool_tier(name) != "viewer" or not isinstance(result, dict)
            or result.get("isError") or "space" in result):
        return result
    named = answering_space(owner)
    if named is None:
        return result
    return {**result, "space": named}
