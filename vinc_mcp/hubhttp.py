# -*- coding: utf-8 -*-
from __future__ import annotations

import http.client
import io
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlsplit


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def urlopen(request, *, timeout: float):
    return _OPENER.open(request, timeout=timeout)


KEEPALIVE_IDLE_S = 15.0
_USER_AGENT = f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}"


class _KeptResponse:
    def __init__(self, status: int, reason: str, headers, body: bytes):
        self.status, self.reason, self.headers, self._body = status, reason, headers, body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class KeepAlive:
    def __init__(self, idle_s: float = KEEPALIVE_IDLE_S):
        self.idle_s = idle_s
        self.opened = 0
        self._idle: dict[tuple, tuple[http.client.HTTPConnection, float]] = {}
        self._lock = threading.Lock()

    def _proxied(self, scheme: str, host: str) -> bool:
        return scheme in urllib.request.getproxies() and not urllib.request.proxy_bypass(host)

    def _checkout(self, key: tuple, timeout: float) -> http.client.HTTPConnection:
        with self._lock:
            kept = self._idle.pop(key, None)
        if kept is not None:
            conn, since = kept
            if time.monotonic() - since <= self.idle_s:
                conn.timeout = timeout
                if conn.sock is not None:
                    conn.sock.settimeout(timeout)
                return conn
            conn.close()
        scheme, host, port = key
        cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        self.opened += 1
        return cls(host, port, timeout=timeout)

    def _checkin(self, key: tuple, conn: http.client.HTTPConnection) -> None:
        with self._lock:
            old = self._idle.pop(key, None)
            self._idle[key] = (conn, time.monotonic())
        if old is not None:
            old[0].close()

    def close(self) -> None:
        with self._lock:
            kept, self._idle = list(self._idle.values()), {}
        for conn, _ in kept:
            conn.close()

    def open(self, request: urllib.request.Request, *, timeout: float):
        parts = urlsplit(request.full_url)
        if parts.scheme not in ("http", "https") or self._proxied(parts.scheme, parts.hostname or ""):
            return urlopen(request, timeout=timeout)
        key = (parts.scheme, parts.hostname, parts.port)
        target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        headers = {"User-Agent": _USER_AGENT, **dict(request.header_items())}
        conn = self._checkout(key, timeout)
        try:
            conn.request(request.get_method(), target, body=request.data, headers=headers)
        except OSError as exc:
            conn.close()
            raise urllib.error.URLError(exc) from None
        try:
            resp = conn.getresponse()
            body = resp.read()
        except BaseException:
            conn.close()
            raise
        if resp.will_close:
            conn.close()
        else:
            self._checkin(key, conn)
        if resp.status >= 300:
            raise urllib.error.HTTPError(request.full_url, resp.status, resp.reason, resp.headers,
                                         io.BytesIO(body))
        return _KeptResponse(resp.status, resp.reason, resp.headers, body)


KEEPALIVE = KeepAlive()


def keepalive_urlopen(request, *, timeout: float):
    return KEEPALIVE.open(request, timeout=timeout)


class HubHTTPError(urllib.error.URLError):
    def __init__(self, url: str, status: int | None, *, body: str = "",
                 headers: Mapping[str, str] | None = None, cause: BaseException | None = None):
        super().__init__(f"HTTP {status}" if status is not None else type(cause).__name__)
        self.url, self.status, self.body, self.headers, self.cause = url, status, body, headers, cause

    def __str__(self) -> str:
        return f"{self.reason} from {self.url}"


def never_sent(err: BaseException) -> bool:
    if isinstance(err, HubHTTPError):
        if err.status is not None:
            return False
        err = err.cause
    return isinstance(err, urllib.error.URLError) and not isinstance(err, urllib.error.HTTPError)


@dataclass(frozen=True)
class Response:
    status: int
    headers: Any
    text: str

    def json(self) -> Any:
        return json.loads(self.text)


def request(url: str, *, method: str = "POST", token: str | None = None,
            data: bytes | None = None, timeout: float = 60.0,
            accept: str | None = "application/json",
            headers: Mapping[str, str] | None = None) -> Response:
    h: dict[str, str] = {}
    if data is not None:
        h["Content-Type"] = "application/json"
    if accept:
        h["Accept"] = accept
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = getattr(resp, "status", None) or 200
            got = getattr(resp, "headers", None)
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 — 오류 본문을 못 읽어도 상태는 말한다
            body = ""
        raise HubHTTPError(url, e.code, body=body, headers=e.headers) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise HubHTTPError(url, None, cause=e) from e
    return Response(status, got, raw.decode("utf-8"))


def encode_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def post_json(url: str, *, token: str | None, payload: Any, timeout: float = 60.0,
              accept: str | None = "application/json",
              headers: Mapping[str, str] | None = None) -> Any:
    body = encode_json(payload)
    return request(url, token=token, data=body, timeout=timeout, accept=accept,
                   headers=headers).json()


def get_json(url: str, *, token: str | None, timeout: float = 60.0,
             accept: str | None = "application/json",
             headers: Mapping[str, str] | None = None) -> Any:
    return request(url, method="GET", token=token, timeout=timeout, accept=accept,
                   headers=headers).json()
