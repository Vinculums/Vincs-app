from __future__ import annotations

import json
import math
import re
import secrets
from dataclasses import dataclass, replace
from typing import Callable
from urllib.parse import parse_qs, urlparse

from . import bridge, community, community_tools, entitlement, guards, hub_http, rest_routes, spaces, toolcall, tools
from store import failure_codes, request_timing
from store.envflag import truthy_strict

MAX_RESULT_BYTES = 16 * 1024 * 1024


_SCHEMAS = {**{item["name"]: item["inputSchema"] for item in tools.specs(hub=True, rest_only=True)},
            **{name: spec["inputSchema"] for name, spec in community_tools.REST.items()}}


def _tier(route_tool: str) -> str:
    rest = community_tools.REST.get(route_tool)
    return rest["tier"] if rest else tools.tool_tier(route_tool)

_BODY_REFUSALS = {
    "too_large": (413, "payload_too_large", "The request body exceeds 4 MB."),
    "bad_length": (400, "invalid_argument", "Invalid Content-Length."),
    "not_object": (400, "invalid_argument", "The body must be a JSON object."),
}


def _message(result: dict | None) -> str:
    if not isinstance(result, dict):
        return "The request could not be completed."
    error = result.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "The request failed.")
    if error:
        return str(error)
    for part in result.get("content") or []:
        if isinstance(part, dict) and part.get("text"):
            return str(part["text"])
    return "The request could not be completed."


def _coerce(value: str, spec: dict):
    kind = spec.get("type")
    if kind == "integer":
        if not re.fullmatch(r"-?\d+", value):
            raise ValueError("must be an integer")
        return int(value)
    if kind == "number":
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError("must be a number") from exc
        if not (number == number and abs(number) != float("inf")):
            raise ValueError("must be a finite number")
        return number
    if kind == "boolean":
        parsed = truthy_strict(value)
        if parsed is None:
            raise ValueError("must be true or false")
        return parsed
    if kind == "array":
        return value.split(",") if value else []
    return value


def _check_json_type(name: str, value, spec: dict) -> None:
    kind = spec.get("type")
    valid = {
        "string": lambda v: isinstance(v, str),
        "boolean": lambda v: isinstance(v, bool),
        "integer": lambda v: type(v) is int,
        "number": lambda v: type(v) in (int, float),
        "array": lambda v: isinstance(v, list),
        "object": lambda v: isinstance(v, dict),
    }.get(kind)
    if valid and not valid(value):
        raise ValueError(f"{name} must be {kind}")
    if kind == "number" and not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")


def _arguments(route: rest_routes.Route, path_fields: dict[str, str],
               query: dict[str, str | list[str]], body: dict) -> dict:
    schema = _SCHEMAS[route.tool].get("properties") or {}
    cleaned = guards.strip_client_authority(body)
    extras = (set(query) - set(route.query) - {"space"}) | (set(cleaned) - set(route.body))
    if extras:
        raise ValueError("unknown parameter: " + ", ".join(sorted(extras)))
    args = {arg: path_fields[field] for field, arg in route.path_args}
    for key in route.query:
        if key in query and key in route.repeatable:
            args[key] = list(query[key])
        elif key in query:
            try:
                args[key] = _coerce(query[key], schema.get(key) or {})
            except ValueError as exc:
                raise ValueError(f"{key} {exc}") from exc
    for key in route.body:
        if key in cleaned:
            _check_json_type(key, cleaned[key], schema.get(key) or {})
            args[key] = cleaned[key]
    if query.get("space"):
        args["space"] = query["space"]
    return args


def _auth_space(space: str) -> str | None:
    if space == "personal" or community.is_space(space):
        return None
    return space


def _send_raw(ctx: toolcall.CallContext, raw: dict, space) -> toolcall.CallContext:
    write, read = ctx.community_write, ctx.community_read
    return replace(
        ctx, community_write=(lambda _args: write(dict(raw))) if write else None,
        community_read=(lambda _args: read({**raw, "space": space})) if read else None)


def _partial_search(name: str, result: dict) -> dict:
    if not result.get("error") or name != "vinc_search":
        return result
    return toolcall.partial_search(result) or result


_ACCOUNT_CODE_RE = re.compile(r"[a-z][a-z0-9_]*")


def _account_details(error) -> dict:
    if isinstance(error, dict):
        details = {key: value for key, value in error.items() if key not in ("code", "message", "request_id")}
        if error.get("code"):
            details["account_code"] = str(error["code"])
        if error.get("request_id"):
            details["account_request_id"] = str(error["request_id"])
        return details
    if isinstance(error, str) and _ACCOUNT_CODE_RE.fullmatch(error):
        return {"account_code": error}
    return {}


@dataclass(frozen=True)
class _Facts:
    name: str
    result: dict
    by_id: bool
    error: str
    note: str
    reason: str
    code: str = ""


_CODE_PREFIX_RE = re.compile(r"[a-z][a-z0-9_]*(?=:|$)")


def _code_of(result: dict, error: str) -> str:
    explicit = result.get(failure_codes.KEY)
    if isinstance(explicit, str) and explicit:
        return explicit
    match = _CODE_PREFIX_RE.match(error)
    return match.group(0) if match else ""


_ERROR_CODE = object()

CODE, SHAPE, TEXT = "code", "shape", "text"


@dataclass(frozen=True)
class _FailureRow:
    basis: str
    when: Callable[[_Facts], bool]
    status: int | None
    code: str | object | None = None
    message: Callable[[_Facts], str] | None = None
    details: Callable[[_Facts], dict] | None = None

    def __post_init__(self):
        if self.basis not in (CODE, SHAPE, TEXT):
            raise ValueError(f"unknown failure row basis: {self.basis!r}")


def _note_or_error(f: _Facts) -> str:
    return f.note or f.error


def _error_or_note(f: _Facts) -> str:
    return f.error or f.note


def _error(f: _Facts) -> str:
    return f.error


def _fixed(text: str) -> Callable[[_Facts], str]:
    return lambda _f: text


def _pick(*keys: str) -> Callable[[_Facts], dict]:
    return lambda f: {k: f.result[k] for k in keys if k in f.result}


def _executed_false_with(*terms: str) -> Callable[[_Facts], bool]:
    return lambda f: f.result.get("executed") is False and any(term in f.reason for term in terms)


def _executed_false_coded(codes) -> Callable[[_Facts], bool]:
    return lambda f: f.result.get("executed") is False and f.code in codes


_COMMUNITY_TOOLS = community_tools.ALL
_ACCOUNT_STATUS_CODES = ((400, "invalid_argument"), (401, "not_authenticated"), (403, "role_forbidden"),
                         (404, "not_found"), (409, "conflict"), (410, "gone"), (429, "quota_exceeded"))
_NOT_APPLIED = {"retryable": True, "write_may_have_applied": False}
_WRITE_UNCONFIRMED = dict(
    status=503, code="upstream_unavailable",
    message=_fixed("The write could not be confirmed; verify before retrying."),
    details=lambda _f: {"retryable": False, "write_may_have_applied": True},
)

_ROWS_TOO_LARGE = ("too_many_rows", "text_too_large")
_ROWS_INVALID = ("bad_rows", "invalid_map", "invalid_rows_request", "invalid_text", "invalid_csv",
                 "missing_header", "invalid_header", "no_rows")

_ROWS_TYPE = ("type_not_aligned",)

_REQUIRED_FIELDS = "missing_types_or_valid_from"

_TOKENS_STORED = ("ambiguous_token_set", "inconsistent_token_set")
_TOKENS_INVALID = ("invalid_tokens_request", "invalid_dtcg", "unsupported_dtcg_feature",
                   "unsupported_resolver_feature")
_TOKENS_TAKEN = ("token_set_exists", "token_exists", "prefix_mismatch", "token_id_changed")
_TOKENS_TOOLS = ("vinc_tokens_export", "vinc_tokens_import")

_FAILURES: tuple[_FailureRow, ...] = (
    *(_FailureRow(SHAPE, lambda f, s=status: f.name in _COMMUNITY_TOOLS and f.result.get("status") == s,
                  status, code, lambda f: _message(f.result),
                  lambda f: _account_details(f.result.get("error")))
      for status, code in _ACCOUNT_STATUS_CODES),
    _FailureRow(SHAPE, lambda f: f.name == "vinc_operation_status" and f.result.get("executed") is True, None),
    _FailureRow(CODE, lambda f: f.result.get("status") == "conflict"
                or f.error in ("write_conflict", "preview_conflict", "operation_id_conflict"),
                409, _ERROR_CODE, _fixed("The saved state no longer matches this request."),
                _pick("node_id", "current_rev", "current_content_hash", "operation_id")),
    _FailureRow(CODE, lambda f: f.error == "role_changed", 409, "role_changed",
                _fixed("The role changed since it was pinned."), _pick("id", "rev", "hash")),
    _FailureRow(CODE, lambda f: f.error == "run_state_protected", 403, "run_state_protected", _note_or_error),
    _FailureRow(CODE, lambda f: f.error == _REQUIRED_FIELDS, 422, _REQUIRED_FIELDS, _note_or_error,
                _pick("missing", "missing_count")),
    _FailureRow(CODE, lambda f: f.error == "host_adapter_owner_only", 403, "host_adapter_owner_only", _note_or_error),
    _FailureRow(CODE, lambda f: f.name == "vinc_ingest_rows" and f.error in _ROWS_TOO_LARGE, 413,
                "payload_too_large", _note_or_error, _pick("error", "limit", "rows", "items", "bytes")),
    _FailureRow(CODE, lambda f: f.name == "vinc_ingest_rows" and f.error in _ROWS_INVALID, 400,
                "invalid_argument", _note_or_error, _pick("error", "rows", "field", "line", "position", "dry_run")),
    _FailureRow(CODE, lambda f: f.name == "vinc_ingest_rows" and f.error in _ROWS_TYPE, 409,
                "conflict", _note_or_error, _pick("error", "type", "unratified", "dry_run")),
    _FailureRow(CODE, lambda f: f.name == "vinc_tokens_export" and f.error == "no_token_set",
                404, "not_found", _note_or_error),
    _FailureRow(CODE, lambda f: f.name in _TOKENS_TOOLS and f.error in _TOKENS_STORED,
                409, "conflict", _note_or_error, _pick("error")),
    _FailureRow(CODE, lambda f: f.name == "vinc_tokens_export" and f.error == "too_many_tokens",
                413, "payload_too_large", _note_or_error),
    _FailureRow(CODE, lambda f: f.name == "vinc_tokens_import" and f.error == "dtcg_too_large",
                413, "payload_too_large", _note_or_error),
    _FailureRow(CODE, lambda f: f.name == "vinc_tokens_import" and f.error in _TOKENS_INVALID,
                400, "invalid_argument", _note_or_error, _pick("error", "feature", "file", "line", "dry_run")),
    _FailureRow(CODE, lambda f: f.name == "vinc_tokens_import" and f.error in _TOKENS_TAKEN,
                409, "conflict", _note_or_error, _pick("error", "set", "tokens", "path", "ids", "id_count")),
    _FailureRow(CODE, lambda f: f.error == "token_mirror_read_only",
                409, "conflict", _note_or_error, _pick("error", "nodes", "node_count", "next")),
    _FailureRow(CODE, lambda f: f.error == "request_expired", 410, "request_expired", _note_or_error),
    _FailureRow(CODE, lambda f: f.error == "invalid_expires_in", 400, "invalid_argument", _note_or_error),
    _FailureRow(CODE, lambda f: f.error == "invalid_export_format", 400, "invalid_argument", _note_or_error),
    _FailureRow(CODE, lambda f: f.error == "role_contract_too_large", 400, "role_contract_too_large",
                lambda f: f.note or "The role contract exceeds the read limit.",
                _pick("id", "bytes", "limit", "compact")),
    _FailureRow(CODE, lambda f: f.error in ("write_target_unavailable", "document_unavailable",
                                            "preview_target_unavailable"),
                404, "not_found", _fixed("The requested graph item was not found.")),
    _FailureRow(CODE, lambda f: f.error.startswith("preview_")
                and f.error not in ("preview_read_unavailable", "preview_boundary_unavailable"),
                400, _ERROR_CODE, _fixed("A complete supported preview is required before applying.")),
    _FailureRow(SHAPE, lambda f: f.result.get("status") in ("invalid_request", "unsupported_kind"),
                400, _ERROR_CODE, _error),
    _FailureRow(CODE, lambda f: f.error == "store_busy", 503, "upstream_unavailable",
                lambda f: f.note or "Store maintenance is in progress.",
                lambda _f: {"retryable": True, "retry_after_s": 1}),
    _FailureRow(CODE, lambda f: f.error == "write_timeout_not_started", 503, "upstream_unavailable",
                _fixed("The write timed out before starting and was not applied. Retry safely."),
                lambda _f: {"retryable": True, "write_may_have_applied": False, "retry_after_s": 1}),
    _FailureRow(CODE, lambda f: f.code == failure_codes.SIDECAR_WRITE_UNCONFIRMED, **_WRITE_UNCONFIRMED),
    _FailureRow(SHAPE, lambda f: bool(f.error) and f.result.get("write_may_have_applied") is True,
                **_WRITE_UNCONFIRMED),
    _FailureRow(TEXT, lambda f: f.error.startswith("sidecar write unconfirmed"), **_WRITE_UNCONFIRMED),
    _FailureRow(CODE, lambda f: f.result.get("code") == "invalid_argument",
                400, "invalid_argument", _error_or_note),
    _FailureRow(CODE, lambda f: f.result.get("code") == "transfer_refused",
                409, "conflict", _error_or_note),
    _FailureRow(CODE, lambda f: f.error == "internal_error", 500, "internal",
                _fixed("An internal error occurred.")),
    _FailureRow(CODE, lambda f: f.code == failure_codes.SIDECAR_SERVER_ERROR,
                503, "upstream_unavailable", _fixed("The graph service is temporarily unavailable.")),
    _FailureRow(TEXT, lambda f: f.error.startswith("sidecar HTTP 5") or f.error.startswith("sidecar unreachable"),
                503, "upstream_unavailable", _fixed("The graph service is temporarily unavailable.")),
    _FailureRow(CODE, lambda f: f.error == "domain_limit_reached", 409, "domain_limit_reached",
                _fixed("The space has reached its topic limit."), _pick("limit", "current", "attempted")),
    _FailureRow(CODE, lambda f: f.error.startswith(("invalid_cursor", "stale_cursor")),
                400, "invalid_argument", _error),
    _FailureRow(CODE, lambda f: f.code == failure_codes.UNSUPPORTED_EDGE_TYPE,
                400, "invalid_argument", _note_or_error),
    _FailureRow(TEXT, lambda f: f.name == "vinc_delete_edge" and "unsupported edge type" in f.reason,
                400, "invalid_argument", _note_or_error),
    _FailureRow(CODE, lambda f: f.code in (failure_codes.MERGE_PAIR_NOT_CONCEPTS, failure_codes.MERGE_PAIR_SAME_NODE),
                400, "invalid_argument", _error_or_note),
    _FailureRow(TEXT, lambda f: f.name == "vinc_merge_nodes"
                and any(term in f.reason for term in ("supports concept", "same node")),
                400, "invalid_argument", _error_or_note),
    _FailureRow(SHAPE, lambda f: f.name == "vinc_doc_get" and f.result.get("verified") is False,
                503, "upstream_unavailable", _fixed("document chunks could not be verified")),
    _FailureRow(SHAPE, lambda f: f.name == "vinc_brief" and f.result.get("status") == "none"
                and (f.by_id or bool(f.result.get("unreadable"))),
                404, "not_found", lambda f: f.error or "The requested graph item was not found."),
    _FailureRow(SHAPE, lambda f: f.name == "vinc_brief" and f.result.get("status") == "none", None),
    _FailureRow(SHAPE, lambda f: f.result.get("found") is False, 404, "not_found",
                lambda f: f.error or "The requested graph item was not found."),
    _FailureRow(CODE, _executed_false_coded(failure_codes.NOT_FOUND), 404, "not_found", _error_or_note),
    _FailureRow(CODE, _executed_false_coded(failure_codes.INVALID), 400, "invalid_argument", _error_or_note),
    _FailureRow(CODE, _executed_false_coded(failure_codes.UNAVAILABLE), 503, "upstream_unavailable",
                _error_or_note),
    _FailureRow(TEXT, _executed_false_with("unknown", "not found", "no such", "missing doc"),
                404, "not_found", _error_or_note),
    _FailureRow(TEXT, _executed_false_with("invalid", "required", "malformed", "stale"),
                400, "invalid_argument", _error_or_note),
    _FailureRow(TEXT, _executed_false_with("unavailable", "unreachable", "no store", "no reachable store"),
                503, "upstream_unavailable", _error_or_note),
    _FailureRow(SHAPE, lambda f: f.result.get("executed") is False, 500, "internal",
                _fixed("An internal error occurred.")),
    _FailureRow(SHAPE, lambda f: bool(f.result.get("isError")) or bool(f.error), 500, "internal",
                _fixed("An internal error occurred.")),
)


def _failure(name: str, result: dict, *, by_id: bool = False) -> tuple | None:
    error = str(result.get("error") or "")
    note = str(result.get("note") or "")
    facts = _Facts(name, result, by_id, error, note, (error + " " + note).lower(), _code_of(result, error))
    for row in _FAILURES:
        if not row.when(facts):
            continue
        if row.status is None:
            return None
        code = error if row.code is _ERROR_CODE else row.code
        message = row.message(facts)
        if row.details is None:
            return row.status, code, message
        return row.status, code, message, row.details(facts)
    return None


def handle(handler, method: str) -> bool:
    if handler.headers.get(request_timing.HEADER) == request_timing.VALUE:
        selected = rest_routes.find_route(method, urlparse(handler.path).path)
        if selected and _tier(selected[0].tool) == "viewer":
            with request_timing.capture():
                return _handle(handler, method)
    return _handle(handler, method)


def _handle(handler, method: str) -> bool:
    url = urlparse(handler.path)
    if not (url.path == "/v1" or url.path.startswith("/v1/")):
        return False
    request_id = "req_" + secrets.token_hex(12)
    authenticated = False

    def send(status: int, value: dict, extra: dict | None = None):
        from .encoding import serialize_result
        raw = serialize_result(value).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Vinc-Request-Id", request_id)
        timing = request_timing.header("rest") if authenticated else ""
        if timing:
            handler.send_header("Server-Timing", timing)
        for key, val in (extra or {}).items():
            handler.send_header(key, str(val))
        handler.end_headers()
        handler.wfile.write(raw)

    def fail(status: int, code: str, message: str, *, details: dict | None = None,
             extra: dict | None = None):
        send(status, {"error": {"code": code, "message": message,
                                "request_id": request_id, "details": details or {}}}, extra)

    if url.path == "/v1/openapi.json":
        if method != "GET":
            fail(405, "method_not_allowed", "Use GET for this route.", extra={"Allow": "GET"})
        else:
            from .openapi_v1 import document
            send(200, document())
        return True
    selected = rest_routes.find_route(method, url.path)
    if selected is None:
        allowed = rest_routes.allowed_methods(url.path)
        if allowed:
            fail(405, "method_not_allowed", "Method not allowed for this route.",
                 extra={"Allow": ", ".join(sorted(allowed))})
        else:
            fail(404, "route_not_found", "No such v1 route.")
        return True
    route, fields = selected
    handler._tool = route.tool
    parsed_query = parse_qs(url.query, keep_blank_values=True)
    repeated = sorted(key for key, values in parsed_query.items()
                      if len(values) > 1 and key not in route.repeatable)
    if repeated:
        fail(400, "invalid_argument", "repeated parameter: " + ", ".join(repeated))
        return True
    query = {key: (values if key in route.repeatable else values[0])
             for key, values in parsed_query.items()}
    if "space" in query:
        query["space"] = query["space"].strip().lower()
    space = query.get("space") or "personal"
    if space != "personal" and not spaces.valid_space(space):
        fail(404, "space_not_found", "No such space.")
        return True
    header = handler.headers.get("Authorization") or ""
    if not (header.startswith("Bearer ") and header[7:].strip().startswith(entitlement.KEY_PREFIXES)):
        fail(401, "not_authenticated", "A member API key is required.",
             extra={"WWW-Authenticate": "Bearer"})
        return True
    try:
        with request_timing.measure("auth"):
            auth = handler._auth(_auth_space(space), presented_at="/mcp")
    except Exception:
        fail(503, "upstream_unavailable", "API key verification is unavailable.",
             details=dict(_NOT_APPLIED), extra={"Retry-After": "1"})
        return True
    if not auth.get("ok") or auth.get("source") != "apikey":
        fail(401, "not_authenticated", "The API key was not accepted.",
             extra={"WWW-Authenticate": "Bearer"})
        return True

    def _after_auth():
        nonlocal authenticated
        body = {}
        if method in ("POST", "PUT"):
            try:
                body = hub_http.read_json_body(handler.headers, handler.rfile)
            except hub_http.BodyRefused as exc:
                fail(*_BODY_REFUSALS[exc.reason])
                return True
        try:
            args = _arguments(route, fields, query, body)
            name, args = rest_routes.tool_for(route, args)
            raw = None
            if name in community_tools.REST:
                name, args, raw = community_tools.from_rest(name, args)
                problem = community.payload_problem(raw["action"], raw["payload"])
                if problem:
                    raise ValueError(
                        f"Invalid argument: {problem} for {raw['action']}. Nothing was run.")
        except ValueError as exc:
            fail(400, "invalid_argument", str(exc))
            return True
        try:
            with request_timing.measure("gate"):
                gated = toolcall.preflight(
                    name, args, base_auth=auth, address_space=None,
                    authenticate=lambda want: handler._auth(want, presented_at="/mcp"),
                    valid_space=spaces.valid_space)
        except Exception:
            fail(503, "upstream_unavailable", "Space membership verification is unavailable.",
                 details=dict(_NOT_APPLIED), extra={"Retry-After": "1"})
            return True
        if gated.kind != "ok":
            status = {"on_device": 400, "space_not_found": 404}.get(gated.kind, 403)
            code = toolcall.REFUSAL_CODES[gated.kind]
            fail(status, code, gated.message)
            return True
        resolved = gated.auth or auth
        authenticated = True
        return _execute_rest_tool(handler, route, name, args, raw, resolved, send, fail)

    owner_slot = getattr(handler, "_owner_slot", None)
    if owner_slot is None:
        return _after_auth()
    try:
        with owner_slot(auth.get("owner")):
            return _after_auth()
    except Exception as exc:
        if type(exc).__name__ == "_OwnerSlotBusy":
            authenticated = True
            fail(429, "too_many_concurrent_requests",
                 "Too many concurrent requests for this owner.",
                 details={"retry_after_s": 2}, extra={"Retry-After": "2"})
            return True
        raise


def _execute_rest_tool(handler, route, name, args, raw, resolved, send, fail):
    spent: dict = {}
    ctx = handler.app.call_context(resolved, spent)
    if raw is not None:
        ctx = _send_raw(ctx, raw, args.get("space"))
    outcome = toolcall.execute(name, args, handler.app.bridge, ctx, hub=True)
    if outcome.kind == "invalid_argument":
        fail(400, "invalid_argument", _message(outcome.result))
        return True
    if outcome.kind == "quota" and "vinc_rate" in (outcome.result or {}).get("_meta", {}):
        rate = outcome.result["_meta"]["vinc_rate"]
        fail(429, "rate_limited", _message(outcome.result), details=rate,
             extra={"Retry-After": rate["retry_after_s"]})
        return True
    if outcome.kind == "quota":
        quota = (outcome.result or {}).get("_meta", {}).get("vinc_quota", {})
        wait = int(quota.get("retry_after_s") or 0)
        fail(429, "quota_exceeded", _message(outcome.result),
             details={"limit": quota.get("limit"), "retry_after_s": wait,
                      "resets_at": quota.get("resets_at")},
             extra={"Retry-After": wait, "Vinc-Quota-Limit": quota.get("limit") or "",
                    "Vinc-Quota-Remaining": 0, "Vinc-Quota-Reset": quota.get("resets_at") or ""})
        return True
    meta = handler.app.quota_meta(spent)
    quota_headers = ({"Vinc-Quota-Limit": meta["limit"], "Vinc-Quota-Remaining": meta["remaining"],
                      "Vinc-Quota-Reset": meta["resets_at"] or ""} if meta else {})
    if outcome.kind != "ok":
        error = outcome.error
        message = _message(outcome.result) if outcome.result else str(error)
        if isinstance(error, community.WriteUnconfirmed):
            fail(503, "upstream_unavailable", message,
                 details={"retryable": False, "write_may_have_applied": True})
            return True
        if isinstance(error, json.JSONDecodeError):
            fail(503, "upstream_unavailable", toolcall.UNREADABLE_ANSWER)
            return True
        if (isinstance(error, (bridge.SidecarUnreachable, ConnectionError, TimeoutError, OSError))
                or "sidecar unreachable" in message):
            fail(503, "upstream_unavailable", "The graph service is temporarily unavailable.")
        else:
            fail(500, "internal", "An internal error occurred.")
        return True
    result = outcome.result or {}
    if not isinstance(result, dict):
        fail(502, "upstream_unavailable", "The graph service returned an unreadable answer.",
             extra=quota_headers)
        return True
    result = _partial_search(name, result)
    failure = _failure(name, result, by_id=bool(route.path_args))
    if failure:
        status, code, message, *rest = failure
        fail(status, code, message, details=rest[0] if rest else None,
             extra={**quota_headers, **({"Retry-After": "1"}
                                        if result.get("error") in ("store_busy", "write_timeout_not_started")
                                        else {})})
        return True
    from .encoding import serialize_result
    size = len(serialize_result(result).encode("utf-8"))
    if size > MAX_RESULT_BYTES:
        fail(500, "internal", f"The result is too large to return ({size:,} bytes). "
             "The tool ran; narrow the request to read its result.",
             details={"bytes": size, "limit": MAX_RESULT_BYTES,
                      "tool_ran": True, "writes": tools.tool_tier(name) != "viewer"})
        return True
    status = (201 if route.tool == "vinc_doc_put" and result.get("created")
              else route.success)
    toolcall.note_read(ctx, name, result)
    send(status, result, quota_headers)
    return True
