from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
import json
import math
import os
import time
import uuid
from store import diagnostics
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request

from vinc_mcp import community, community_tools, rest_routes
from vinc_mcp.hubhttp import keepalive_urlopen as urlopen
from vinc_mcp.entitlement import KEY_PREFIXES

_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})
DEFAULT_TIMEOUT_S = 30.0
EXIT_MAY_HAVE_APPLIED = 7
_GATEWAY_TIMEOUTS = frozenset({504, 524})
_REQUEST_ID_HEADERS = ("Vinc-Request-Id", "X-Request-Id")
_timeout: ContextVar[float | None] = ContextVar("vinc_api_timeout", default=None)


def seconds(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"not a number of seconds: {value!r}") from None
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"not a positive number of seconds: {value!r}")
    return number


def configure_timeout(value: float | None) -> None:
    _timeout.set(value)


def timeout_s() -> float:
    chosen = _timeout.get()
    if chosen is not None:
        return chosen
    raw = (os.environ.get("VINC_API_TIMEOUT") or "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        return seconds(raw)
    except ValueError:
        raise RemoteFailure(_error("invalid_argument",
            "VINC_API_TIMEOUT must be a positive number of seconds."), 2) from None


def api_key() -> str | None:
    key = os.environ.get("VINC_API_KEY")
    if key:
        return key
    legacy = os.environ.get("VINC_REMOTE_MCP_TOKEN") or ""
    return legacy if legacy.startswith(KEY_PREFIXES) else None


def _segment(value) -> str:
    text = quote(str(value), safe="")
    return text.replace(".", "%2E") if text in (".", "..") else text


def _base_url(base_url: str | None) -> str:
    base = (base_url or os.environ.get("VINC_API_URL") or "https://mcp.vincs.io").rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in _LOOPBACK):
        return base
    raise RemoteFailure(_error("invalid_argument",
        "VINC_API_URL must use https (http is allowed only for localhost)."), 2)


def _http_error_code(status: int) -> str:
    return {401: "not_authenticated", 403: "forbidden", 404: "not_found",
            413: "payload_too_large", 429: "quota_exceeded"}.get(
        status, "upstream_unavailable" if status >= 500 else "invalid_argument")


@dataclass
class RemoteFailure(Exception):
    result: dict
    exit_code: int


def _error(code: str, message: str, request_id: str = "") -> dict:
    return {"error": {"code": code, "message": message, "request_id": request_id, "details": {}}}


def _header_request_id(headers) -> str:
    if not headers:
        return ""
    for name in _REQUEST_ID_HEADERS:
        value = headers.get(name)
        if value:
            return str(value).strip()
    return ""


def _receipted(route: rest_routes.Route, args: dict) -> bool:
    if "operation_id" not in route.body and "operation_id" not in route.query:
        return False
    if args.get("dry_run"):
        return False
    return route.tool != "vinc_doc_extract" or bool(args.get("apply"))


def _may_have_applied(operation_id: str, space: str, wait: float, cause: str, *,
                      http_status: int | None = None, request_id: str = "") -> RemoteFailure:
    command = f"vinc operation status {operation_id} --target account"
    if space != "personal":
        command += f" --space {space}"
    details = {"operation_id": operation_id, "timeout_s": wait, "next": command}
    if http_status is not None:
        details["http_status"] = http_status
    return RemoteFailure({"error": {
        "code": "outcome_unknown",
        "message": (f"{cause}; the write may have applied. Operation id: {operation_id}. "
                    f"Check it with `{command}` before retrying; a retry with "
                    f"--operation-id {operation_id} applies at most once."),
        "request_id": request_id,
        "details": details}},
        EXIT_MAY_HAVE_APPLIED)


def _said_not_applied(payload: dict) -> bool:
    details = payload["error"].get("details")
    return isinstance(details, dict) and details.get("write_may_have_applied") is False


def _route(tool: str, args: dict) -> rest_routes.Route:
    if tool in community_tools.ALL:
        tool = community.REST_WRITE if community_tools.is_write(tool) else community.REST_READ
    if tool in rest_routes.DOC_EXTRACT_SPLIT.values():
        tool = "vinc_doc_extract"
    candidates = [route for route in rest_routes.ROUTES if route.tool == tool]
    if not candidates:
        raise ValueError(f"no v1 route for {tool}")
    if tool == "vinc_doc_put":
        method = "PUT" if args.get("doc_id") else "POST"
        return next(r for r in candidates if r.method == method)
    if tool == "vinc_graph":
        method = "GET" if args.get("seed_id") and not args.get("url") else "POST"
        return next(r for r in candidates if r.method == method)
    if tool == "vinc_edges":
        if args.get("nodes") is not None:
            return next(r for r in candidates if r.method == "POST")
        if args.get("node") is not None:
            return next(r for r in candidates if r.path == "/v1/nodes/{id}/edges")
        return next(r for r in candidates if r.path == "/v1/edges")
    if tool in ("vinc_role", "vinc_procedure", "vinc_policy", "vinc_runs"):
        field = "run" if tool == "vinc_runs" else tool[len("vinc_"):]
        return next(r for r in candidates if bool(r.path_args) == bool(args.get(field)))
    if tool == "vinc_brief":
        return next(r for r in candidates if r.method == "POST")
    return candidates[0]


def _connection_error(exc: BaseException) -> bool:
    if isinstance(exc, HTTPError):
        return False
    cause = exc.reason if isinstance(exc, URLError) else exc
    return isinstance(cause, OSError) and not isinstance(cause, TimeoutError)


def _open(request: Request, wait: float, *, idempotent: bool):
    try:
        return urlopen(request, timeout=wait)
    except (URLError, OSError) as exc:
        if not idempotent or not _connection_error(exc):
            raise
    return urlopen(request, timeout=wait)


def call(tool: str, arguments: dict, *, space: str = "personal",
         key: str | None = None, base_url: str | None = None) -> dict:
    key = key if key is not None else api_key()
    if not key:
        raise RemoteFailure(_error("not_authenticated",
            "Set VINC_API_KEY for the account target, or pass --target local."), 4)
    base = _base_url(base_url)
    wait = timeout_s()
    args = {k: v for k, v in arguments.items()
            if k not in {"owner", "target", "debug", "space"} and v is not None}
    if tool in rest_routes.DOC_EXTRACT_SPLIT.values():
        args["apply"] = tool == rest_routes.DOC_EXTRACT_SPLIT[True]
    route = _route(tool, args)
    if tool in community_tools.ALL and not ({"action", "payload"} & set(args)):
        args = {k: v for k, v in community_tools.backend_args(tool, args).items() if v is not None}
    operation_id = None
    if _receipted(route, args):
        args.setdefault("operation_id", str(uuid.uuid4()))
        operation_id = args["operation_id"]
    path = route.path
    path_keys = set()
    for field, arg in route.path_args:
        if not args.get(arg):
            raise ValueError(f"{arg} is required for {tool}")
        path = path.replace("{" + field + "}", _segment(args[arg]))
        path_keys.add(arg)
    allowed = set(route.query) | set(route.body) | path_keys
    extras = set(args) - allowed
    if tool == "vinc_graph" and args.get("seed_id"):
        extras.discard("url")
    if extras:
        raise ValueError("not available on this v1 route: " + ", ".join(sorted(extras)))
    query = {name: args[name] for name in route.query if name in args}
    if space != "personal":
        query["space"] = space
    if query:
        query = {k: ",".join(v) if isinstance(v, list) else
                 ("true" if v else "false") if isinstance(v, bool) else v
                 for k, v in query.items()}
        path += "?" + urlencode(query)
    body = {name: args[name] for name in route.body if name in args}
    request = Request(base + path, data=json.dumps(body, ensure_ascii=False).encode("utf-8")
                      if route.method in ("POST", "PUT") else None,
                      headers={"Authorization": "Bearer " + key,
                               "Accept": "application/json",
                               "Content-Type": "application/json"},
                      method=route.method)
    started = time.perf_counter()
    status, request_id = "network_error", ""
    try:
        with _open(request, wait, idempotent=route in rest_routes.READ_ROUTES) as response:
            status = getattr(response, "status", 200)
            request_id = _header_request_id(getattr(response, "headers", None))
            raw = response.read()
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            if operation_id:
                raise _may_have_applied(operation_id, space, wait,
                                        f"The API answered HTTP {status} with an unreadable body",
                                        http_status=status, request_id=request_id) from None
            raise RemoteFailure(_error("upstream_unavailable",
                                      "Account API returned invalid JSON.", request_id), 5) from exc
    except HTTPError as exc:
        status = exc.code
        request_id = _header_request_id(exc.headers)
        if 300 <= exc.code < 400:
            raise RemoteFailure(_error("upstream_unavailable",
                f"The API answered a redirect (HTTP {exc.code}); it was not followed.",
                request_id), 5) from None
        if operation_id and exc.code in _GATEWAY_TIMEOUTS:
            raise _may_have_applied(operation_id, space, wait,
                                    f"The gateway timed out (HTTP {exc.code})",
                                    request_id=request_id) from None
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = _error(_http_error_code(exc.code), f"HTTP {exc.code}", request_id)
        if not isinstance(payload, dict) or not isinstance(payload.get("error"), dict):
            payload = _error(_http_error_code(exc.code), f"HTTP {exc.code}", request_id)
        request_id = str(payload["error"].get("request_id") or request_id)
        payload["error"]["request_id"] = request_id
        if operation_id and exc.code >= 500 and not _said_not_applied(payload):
            raise _may_have_applied(operation_id, space, wait,
                                    f"The API answered HTTP {exc.code}",
                                    http_status=exc.code,
                                    request_id=request_id) from None
        wait = exc.headers.get("Retry-After") if exc.code == 429 and exc.headers else None
        details = payload["error"].setdefault("details", {})
        if wait and "retry_after_s" not in details:
            details["retry_after_s"] = int(wait) if wait.isdigit() else wait
        code = 4 if exc.code == 401 else 6 if exc.code == 429 else \
               5 if exc.code >= 500 else 1
        raise RemoteFailure(payload, code) from None
    except URLError as exc:
        raise RemoteFailure(_error("upstream_unavailable",
                                  f"Account API unavailable: {type(exc).__name__}"), 5) from None
    except OSError as exc:
        if operation_id:
            cause = (f"No answer within {wait:g} s" if isinstance(exc, TimeoutError)
                     else f"The connection broke after the request was sent ({type(exc).__name__})")
            raise _may_have_applied(operation_id, space, wait, cause) from None
        raise RemoteFailure(_error("upstream_unavailable",
                                  f"Account API unavailable: {type(exc).__name__}"), 5) from None
    except (ValueError, UnicodeDecodeError) as exc:
        raise RemoteFailure(_error("upstream_unavailable",
                                  "Account API returned invalid JSON.", request_id), 5) from exc
    finally:
        diagnostics.trace(route.method, path, status, started, request_id=request_id, transport="account")
