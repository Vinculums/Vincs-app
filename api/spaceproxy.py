# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import logging
import time
import urllib.parse

from vinc_mcp import hubhttp

DEFAULT_BASE = "https://vincs.io"

PREFIX = "/api/graph"

_TIMEOUT = 45.0


def _safe_path(path: str) -> str | None:
    if not path or not path.startswith("/") or path.startswith("//"):
        return None
    if "?" in path or "#" in path:
        return None
    parsed = urllib.parse.urlsplit(path)
    if parsed.scheme or parsed.netloc:
        return None
    decoded = urllib.parse.unquote(path)
    if ".." in decoded or "\\" in decoded:
        return None
    return path


def call(*, token: str, team: str, method: str, path: str,
         params: dict | None = None, body: object = None,
         base: str | None = None) -> tuple[int, dict]:
    if not token:
        return 400, {"error": "missing field: token (member key)"}
    safe = _safe_path(path)
    if safe is None:
        return 400, {"error": f"bad path: {path!r}"}

    q = {k: str(v) for k, v in (params or {}).items() if v not in (None, "")}
    q.pop("team", None)
    if team:
        q["team"] = team
    url = (base or DEFAULT_BASE).rstrip("/") + PREFIX + safe
    if q:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q)

    data = None
    if method.upper() == "POST":
        data = json.dumps(body if body is not None else {}).encode("utf-8")
    started = time.monotonic()

    def log_failure(status: int, failure: str) -> None:
        if safe == "/search":
            logging.getLogger(__name__).warning(
                "account proxy failed status=%d path=%s duration_ms=%.1f failure=%s",
                status, PREFIX + safe, (time.monotonic() - started) * 1000, failure)

    is_write = method.upper() == "POST"

    def unreachable(status: int, failure: str, detail: str, *, sent: bool) -> tuple[int, dict]:
        log_failure(status, failure)
        return status, {"error": "account_unreachable", "detail": detail, "sent": sent}

    def write_pending(failure: str, detail: str) -> tuple[int, dict]:
        log_failure(504, failure)
        out: dict = {"error": "graph_write_pending", "applied": "unknown", "sent": True,
                     "detail": detail}
        op = body.get("operation_id") if isinstance(body, dict) else None
        if isinstance(op, str) and op:
            out["operation_id"] = op
            out["operation_status"] = (PREFIX + "/operation-status?"
                                       + urllib.parse.urlencode({"operation_id": op}))
        return 504, out

    try:
        resp = hubhttp.request(url, method=method.upper(), token=token, data=data,
                               timeout=_TIMEOUT)
    except hubhttp.HubHTTPError as e:
        if e.status is not None:
            if is_write and _gateway_non_json_after_send(e):
                return write_pending("upstream", f"sent, non-JSON gateway status {e.status}")
            log_failure(e.status, "upstream")
            return e.status, _upstream_answer(e)
        cause = type(e.cause).__name__
        if is_write and not hubhttp.never_sent(e):
            return write_pending("transport", f"sent, no answer: {cause}")
        return unreachable(502, "transport", cause, sent=not hubhttp.never_sent(e))
    except Exception as e:  # noqa: BLE001
        if is_write:
            return write_pending("response", f"sent, no usable answer: {type(e).__name__}")
        return unreachable(502, "response", type(e).__name__, sent=True)
    if is_write and not (resp.text or "").strip():
        return write_pending("response", "sent, no usable answer: empty body")
    try:
        return resp.status, json.loads(resp.text or "{}")
    except ValueError as e:
        if is_write:
            return write_pending("response", f"sent, answer not JSON: {type(e).__name__}")
        return unreachable(502, "response", type(e).__name__, sent=True)


_NON_JSON_CODES = {404: "not_found", 413: "too_large", 429: "rate_limited"}


def _retry_after(headers) -> int | str | None:
    raw = headers.get("Retry-After") if headers is not None else None
    if raw is None or not str(raw).strip():
        return None
    raw = str(raw).strip()
    if raw.isascii() and raw.isdigit():
        try:
            return int(raw)
        except ValueError:
            return raw
    return raw


def _parse_json_body(raw: str):
    if not (raw or "").strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _gateway_non_json_after_send(e: "hubhttp.HubHTTPError") -> bool:
    status = int(e.status)
    if status not in (502, 504) and not (520 <= status <= 529):
        return False
    return _parse_json_body(e.body or "") is None


def _upstream_answer(e: "hubhttp.HubHTTPError") -> dict:
    status = int(e.status)
    raw = e.body or ""
    parsed = _parse_json_body(raw)
    if parsed is not None:
        if status == 429 and isinstance(parsed, dict) and "retry_after" not in parsed:
            after = _retry_after(e.headers)
            if after is not None:
                parsed["retry_after"] = after
        return parsed
    if status in (502, 503, 504):
        code = "account_unreachable"
    else:
        code = _NON_JSON_CODES.get(status, f"upstream_{status}")
    out: dict = {"error": code, "detail": raw[:200] if raw.strip() else "empty body"}
    if status == 429:
        after = _retry_after(e.headers)
        if after is not None:
            out["retry_after"] = after
    return out
