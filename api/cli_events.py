from __future__ import annotations

import ipaddress
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MIN_INTERVAL = 5.0
FORWARD_TIMEOUT_S = 10.0
FORWARD_TOKEN_ENV = "VINC_FORWARD_TOKEN"
_LOOPBACK_NAMES = ("localhost",)


def read_cursor(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read().strip()
    except FileNotFoundError:
        return None
    return text or None


def write_cursor(path: str, cursor: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(cursor + "\n")
    os.replace(tmp, path)


def check_forward_url(url: str) -> str | None:
    parts = urllib.parse.urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if not host:
        return "--forward must be an absolute https URL"
    if parts.username or parts.password:
        return "--forward must not carry credentials; put the token in " + FORWARD_TOKEN_ENV
    if parts.scheme == "https":
        return None
    if parts.scheme == "http":
        if _is_loopback(url):
            return None
    return "--forward must be an https URL (plain http only to this machine)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):

    def redirect_request(self, *_args, **_kwargs):
        return None


def _is_loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host in _LOOPBACK_NAMES


def post_event(url: str, event: dict, token: str | None) -> int:
    body = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "vinc-events-forward",
               "Idempotency-Key": str(event.get("eventId") or "")}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    handlers = [_NoRedirect()] + ([urllib.request.ProxyHandler({})] if _is_loopback(url) else [])
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=FORWARD_TIMEOUT_S) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)
    except (urllib.error.URLError, OSError, ValueError):
        return 0


def _deliver(events: list, url: str, post) -> str | None:
    token = os.environ.get(FORWARD_TOKEN_ENV) or None
    for event in events:
        status = post(url, event, token)
        if not 200 <= status < 300:
            return f"forward of {event.get('eventId') or 'an event'} failed with status {status or 'no response'}"
    return None


def _ok(result) -> bool:
    return isinstance(result, dict) and result.get("executed") is True and not result.get("error")


def tail(args, call, emit, *, sleep=time.sleep, out=None, post=None) -> int:
    out = out or sys.stdout
    post = post or post_event
    forward = getattr(args, "forward", None)
    if forward:
        problem = check_forward_url(forward)
        if problem:
            sys.stderr.write(json.dumps({"kind": "events", "executed": False,
                                         "error": "invalid_forward_url", "note": problem}) + "\n")
            return 2
    if args.since is None and args.cursor_file:
        args.since = read_cursor(args.cursor_file)
    if args.once:
        result, code = call()
        if result is None:
            return code or 2
        if forward and code is None and _ok(result):
            failed = _deliver(result.get("events") or [], forward, post)
            if failed:
                emit({**result, "executed": False, "error": "forward_failed", "note": failed})
                return 1
            result = {**result, "forwarded": len(result.get("events") or [])}
        if code is None and args.cursor_file and _ok(result) and result.get("cursor"):
            write_cursor(args.cursor_file, result["cursor"])
        rendered = emit(result)
        return code if code is not None else rendered
    interval = max(MIN_INTERVAL, float(args.interval or 30))
    try:
        while True:
            result, code = call()
            if result is None:
                return code or 2
            if code is not None or not _ok(result):
                sys.stderr.write(json.dumps(result, ensure_ascii=False) + "\n")
                return code if code is not None else 1
            if forward:
                failed = _deliver(result.get("events") or [], forward, post)
                if failed:
                    sys.stderr.write(json.dumps({"kind": "events", "executed": False,
                                                 "error": "forward_failed", "note": failed}) + "\n")
                    return 1
            for event in result.get("events") or []:
                out.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
            out.flush()
            cursor = result.get("cursor")
            if cursor:
                args.since = cursor
                if args.cursor_file:
                    write_cursor(args.cursor_file, cursor)
            if not result.get("has_more"):
                sleep(interval)
    except KeyboardInterrupt:
        return 0
