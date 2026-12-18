# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from store import diagnostics, failure_codes, graph_access, request_timing
from store.procutil import pid_alive as _pid_alive

DEFAULT_BASE = "http://127.0.0.1:8787"
DEFAULT_OWNER = "tenant:local"


class SidecarUnreachable(RuntimeError):
    pass


def _pick_free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _session_path() -> str | None:
    try:
        explicit = os.environ.get("MEMORY_DATA_DIR")
        if explicit:
            return os.path.join(os.path.dirname(explicit) or ".", "session.json")
        from store.config import vinc_home
        return str(vinc_home() / "session.json")
    except Exception:
        return None


_NEVER_ARRIVED = (ConnectionRefusedError, socket.gaierror)


def _retryable(exc: BaseException, method: str) -> bool:
    inner = getattr(exc, "reason", None)
    if isinstance(exc, _NEVER_ARRIVED) or isinstance(inner, _NEVER_ARRIVED):
        return True
    if method != "GET":
        return False
    return isinstance(exc, (urllib.error.URLError, OSError, TimeoutError)) or \
        isinstance(inner, (OSError, TimeoutError))


class Bridge:
    def __init__(self, base: str | None = None, token: str | None = None,
                 owner: str | None = None):
        self._base_explicit = bool(base or os.environ.get("VINC_SIDECAR_BASE"))
        self.base = (base or os.environ.get("VINC_SIDECAR_BASE") or DEFAULT_BASE).rstrip("/")
        self.token = token or os.environ.get("VINC_SIDECAR_TOKEN") or ""
        self.owner = owner or os.environ.get("VINC_OWNER") or DEFAULT_OWNER
        self._child: subprocess.Popen | None = None

    @request_timing.timed("bridge")
    def request(self, method: str, path: str, params: dict | None = None,
                body: dict | None = None, timeout: float = 60,
                retries: int = 2, retry_delay: float = 0.3) -> dict:
        url = self.base + path
        if params:
            qs = urllib.parse.urlencode(
                {k: v for k, v in params.items() if v not in (None, "")})
            if qs:
                url += "?" + qs
        data = json.dumps(body).encode("utf-8") if body is not None else None

        attempt = 0
        while True:
            started = time.perf_counter()
            status, request_id = "network_error", ""
            req = urllib.request.Request(url, data=data, method=method)
            if method in ("GET", "POST") and request_timing.active():
                req.add_header(request_timing.HEADER, request_timing.VALUE)
            if self.token:
                req.add_header("Authorization", f"Bearer {self.token}")
            if data is not None:
                req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    if request_timing.active():
                        headers = getattr(resp, "headers", {})
                        request_timing.merge_sidecar(headers.get("Server-Timing", ""))
                    status = getattr(resp, "status", 200)
                    request_id = (
                        (resp.headers.get("Vinc-Request-Id", "") or resp.headers.get("X-Request-Id", ""))
                        if hasattr(resp, "headers") else ""
                    )
                    graph_access.note_response(status, getattr(resp, "headers", None))
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                status = e.code
                request_id = (
                    (e.headers.get("Vinc-Request-Id", "") or e.headers.get("X-Request-Id", ""))
                    if e.headers else ""
                )
                graph_access.note_response(status, e.headers)
                try:
                    return json.loads(e.read().decode("utf-8"))
                except Exception:
                    return {"error": f"sidecar HTTP {e.code}",
                            **({failure_codes.KEY: failure_codes.SIDECAR_SERVER_ERROR}
                               if e.code >= 500 else {})}
            except Exception as exc:
                if not _retryable(exc, method):
                    if method != "GET":
                        return {"error": f"sidecar write unconfirmed: "
                                         f"{type(exc).__name__}: {exc}",
                                "retryable": False,
                                "note": ("the write may already have been applied; "
                                         "verify before retrying"),
                                failure_codes.KEY: failure_codes.SIDECAR_WRITE_UNCONFIRMED}
                    raise
                attempt += 1
                if attempt > retries:
                    raise
                time.sleep(retry_delay * attempt)
            finally:
                diagnostics.trace(method, url, status, started, request_id=request_id, transport="attached")

    def health(self) -> bool:
        started = time.perf_counter()
        status = "network_error"
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=3) as r:
                status = r.status
                return r.status == 200
        except Exception:
            return False
        finally:
            diagnostics.trace("GET", "/health", status, started, transport="attached")

    def health_detail(self, *, live: bool = False) -> dict | None:
        try:
            url = self.base + ("/health?live=1" if live else "/health")
            headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=3) as r:
                if r.status != 200:
                    return None
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            return None

    def _read_session(self) -> dict | None:
        path = _session_path()
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return None
        port = int(d.get("port") or 0)
        if not port:
            return None
        pid = d.get("pid")
        if pid is not None and not _pid_alive(int(pid)):
            return None
        return {"port": port, "token": d.get("token") or None}

    def ensure(self, *, spawn: bool = True, wait: float = 20.0) -> "Bridge":
        if self._base_explicit and self.health():
            return self
        if not self._base_explicit:
            sess = self._read_session()
            if sess:
                self.base = f"http://127.0.0.1:{sess['port']}"
                if sess["token"]:
                    self.token = sess["token"]
                if self.health():
                    self._child = None
                    return self
                self.base = DEFAULT_BASE
        if self.health():
            return self
        if not spawn:
            deadline = time.time() + wait
            while time.time() < deadline:
                time.sleep(0.3)
                if self.health():
                    return self
            raise SidecarUnreachable(f"sidecar unreachable: {self.base}")
        if not self.token:
            self.token = secrets.token_urlsafe(24)
        port = _pick_free_port()
        self.base = f"http://127.0.0.1:{port}"
        cmd = ([sys.executable, "--target", "local", "serve"] if getattr(sys, "frozen", False)
               else [sys.executable, "-m", "api.cli", "--target", "local", "serve"])
        cmd += ["--port", str(port), "--token=" + self.token,
                "--parent-pid", str(os.getpid())]
        self._child = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.health():
                return self
            time.sleep(0.3)
        self.close()
        raise RuntimeError("sidecar failed to start")

    def close(self) -> None:
        if self._child is not None:
            self._child.terminate()
            self._child = None
