from __future__ import annotations

import json
import re

from . import account_link, hubhttp

OWNER_RE = re.compile(
    r"community:[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
RETIRED_TOOLS = ("vinc_community_read", "vinc_community_write")
REST_READ = "community_read"
REST_WRITE = "community_write"
READ_ACTIONS = ("agent_list", "agent_detail", "agent_export", "agent_take_preview", "agent_take_result")
ACTIONS = (
    "moderate", "appoint_operator", "resolve_report", "community_edit",
    "share_create", "share_version", "share_withdraw", "share_moderate", "pack_share", "agent_take",
    "topic_save",
)
WEB_READ_ACTIONS = ("feed", "post", "topics")
WEB_ACTIONS = ("page_save", "page_revert", "react", "report", "social_edit", "post_create", "post_reply")

_JS_SPACE = ("\t\n\v\f\r            "
             "      　﻿")
_TOPIC_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*(?:/[a-z0-9]+(?:-[a-z0-9]+)*){0,3}")
_MUTATION_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_TOPIC_KEYS = ("path", "nameEn", "nameKo", "order", "featured", "status")
UNIFIED_WRITES = ("topic_save",)


def _trim(v: str) -> str:
    return v.strip(_JS_SPACE)


def _units(v: str) -> int:
    return len(v.encode("utf-16-le", "surrogatepass")) // 2


def _topic(v, *, empty_ok: bool) -> bool:
    if not isinstance(v, str):
        return False
    t = re.sub(r"^/+|/+$", "", _trim(v).lower())
    return (empty_ok and not t) or (len(t) <= 200 and bool(_TOPIC_RE.fullmatch(t)))


def _topic_entry(p: dict) -> str | None:
    if any(k not in _TOPIC_KEYS for k in p if k != "mutationId"):
        return "payload takes only path, nameEn, nameKo, order, featured and status; a path cannot be renamed"
    if not _topic(p.get("path"), empty_ok=False):
        return "payload.path must be a topic path such as physics/energy"
    name = p.get("nameEn")
    if not isinstance(name, str) or not 1 <= _units(_trim(name)) <= 120:
        return "payload.nameEn must be text of 1..120 characters"
    if "nameKo" in p and not (isinstance(p["nameKo"], str) and _units(_trim(p["nameKo"])) <= 120):
        return "payload.nameKo must be text of at most 120 characters"
    order = p.get("order", 0)
    if (isinstance(order, bool) or not isinstance(order, (int, float))
            or (isinstance(order, float) and not order.is_integer()) or abs(order) > 1_000_000):
        return "payload.order must be an integer from -1000000 to 1000000"
    if "featured" in p and not isinstance(p["featured"], bool):
        return "payload.featured must be true or false"
    if p.get("status", "active") not in ("active", "hidden"):
        return "payload.status must be active or hidden"
    return None


_SEARCH_KEYS = ("query", "q", "search", "keyword", "keywords")


def _search_key(action, payload: dict) -> str | None:
    if action not in READ_ACTIONS or action == "agent_list":
        return None
    asked = sorted(k for k in payload if k in _SEARCH_KEYS)
    if not asked:
        return None
    return (f"payload.{asked[0]} is not accepted: {action} does not search. "
            "To find a subject use vinc_search or search with this community as space")


def payload_problem(action, payload: dict) -> str | None:
    if action in UNIFIED_WRITES and "mutationId" in payload and not (
            isinstance(payload["mutationId"], str) and _MUTATION_RE.fullmatch(payload["mutationId"])):
        return "payload.mutationId must be a UUID"
    if action == "topic_save":
        return _topic_entry(payload)
    return _search_key(action, payload)


def is_space(value) -> bool:
    return isinstance(value, str) and bool(OWNER_RE.fullmatch(value))


def unavailable_write(args, bridge):
    raise PermissionError("Community writes require an authenticated account connector.")


def unavailable_read(args, bridge):
    raise PermissionError("Community reads require an authenticated account connector.")


class WriteUnconfirmed(RuntimeError):
    def __init__(self):
        super().__init__("Community write outcome is not confirmed. Keep the mutationId and read history before retrying.")


def _request(path, body, purpose, *, write=False):
    from . import entitlement
    seed = account_link.hub_seed()
    if seed is None:
        raise entitlement.VerificationUnavailable()
    raw = account_link.encode(body, allow_nan=False)
    try:
        result = account_link.post(seed, path, purpose, raw, sub=body["sub"],
                                   timeout=30 if write else 4).json()
        if not isinstance(result, dict):
            raise ValueError("invalid account result")
        return result
    except hubhttp.HubHTTPError as exc:
        if not write and purpose == "community-read" and path.endswith("community-resolve") and exc.status == 404:
            return None
        if exc.status in (400, 401, 403, 404, 409, 429):
            try:
                result = json.loads(exc.body)
            except (ValueError, UnicodeDecodeError):
                result = {}
            return {"executed": False, "isError": True, "status": exc.status,
                    "error": result.get("error", "community_request_refused") if isinstance(result, dict) else "community_request_refused"}
        if write:
            raise WriteUnconfirmed() from None
        raise entitlement.VerificationUnavailable() from None
    except Exception:
        if write:
            raise WriteUnconfirmed() from None
        raise entitlement.VerificationUnavailable() from None


def resolve(sub: str, space: str):
    from . import entitlement
    if not is_space(space) or not sub:
        return None
    result = _request("/internal/mcp/community-resolve", {"sub": sub, "community": space[10:].lower()}, "community-read")
    if result is None:
        return None
    owner = result.get("graph_owner")
    if (not isinstance(owner, str) or owner.lower() != space.lower()
            or result.get("visibility") != "public" or result.get("role") not in ("reader", "operator")):
        raise entitlement.VerificationUnavailable()
    return {"owner": owner.lower(), "role": result["role"], "member": "user:" + sub,
            "visibility": "public"}


def write(auth: dict, args: dict):
    owner, member = auth.get("owner"), auth.get("member")
    if not is_space(owner) or args.get("action") not in ACTIONS:
        raise PermissionError("Community writes require an explicit community space and one of the "
                              "vinc_community_<action> write tools.")
    if (not isinstance(member, str) or not member.startswith("user:") or auth.get("scope") != "full"):
        raise PermissionError("A full-access authenticated community request is required.")
    action, payload = args.get("action"), args.get("payload")
    if action in ("share_create", "share_version", "pack_share") and not (
            action == "pack_share" and isinstance(payload, dict) and payload.get("operation") == "withdraw"):
        from .community_preflight import pack_problem, problem
        hit = pack_problem(payload) if action == "pack_share" else problem(payload)
        if hit:
            return {"executed": False, "isError": True, "status": 422, "error": "preflight_sensitive_source"}
    return _request("/internal/mcp/community", {
        "sub": member[5:], "community": owner[10:], "action": args["action"],
        "payload": args["payload"], "client_name": args["client_name"].strip(),
        "channel": "mcp", "scope": "full",
    }, "community-write", write=True)


def read(auth: dict, args: dict):
    owner, member = auth.get("owner"), auth.get("member")
    if (not is_space(owner) or not isinstance(member, str) or not member.startswith("user:")
            or not member[5:] or args.get("action") not in READ_ACTIONS):
        raise PermissionError("Community reads require an authenticated explicit community space.")
    return _request("/internal/mcp/community-read", {"sub": member[5:], "community": owner[10:],
        "action": args["action"], "payload": args["payload"]}, "community-read")
