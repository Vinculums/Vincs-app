# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from typing import IO, Any

from . import __version__, hubhttp, modern, run_protocol
from .remote import endpoint
from .rpc import LATEST_PROTOCOL_VERSION, PROTOCOL_VERSIONS, error_reply

TIMEOUT_S = 90.0
ERR_ACCOUNT = -32001

SIGN_IN = ("Vinc is in account mode, but this computer has no MCP key. "
           "Sign in to the Vinc app, then restart this AI host.")
REFUSED = ("Your Vinc account refused this computer's MCP key (HTTP {code}). "
           "Sign in to the Vinc app again, then restart this AI host.")
UNREACHABLE = "Cannot reach your Vinc account right now ({why}). Try again in a moment."


def wants_account_mode(*, base: str | None, token: str | None, owner: str | None,
                       env: Mapping[str, str] | None = None,
                       config: dict | None = None) -> bool:
    if base or token or owner:
        return False
    envmap: Mapping[str, str] = os.environ if env is None else env
    forced = str(envmap.get("VINC_MCP_MODE") or "").strip().lower()
    if forced in ("account", "local"):
        return forced == "account"
    if config is None:
        from store.config import read_local_config
        config = read_local_config()
    return str((config or {}).get("mode") or "") == "account"


def _fail(msg_id: Any, message: str) -> list[dict]:
    reply = error_reply(msg_id, ERR_ACCOUNT, message)
    return [reply] if reply else []


def _is_request(msg: Any) -> bool:
    return isinstance(msg, dict) and "id" in msg and "method" in msg


class Proxy:
    def __init__(self, token: str, url: str | None = None, *, timeout: float = TIMEOUT_S):
        self.token = (token or "").strip()
        self.url = (url or endpoint()).rstrip("/")
        self.timeout = timeout
        self.session_id: str | None = None
        self.protocol: str | None = None
        self.client = ""

    def _signed_out(self, msg: Any) -> list[dict]:
        if not _is_request(msg):
            return []
        method = msg.get("method")
        if method == "initialize":
            want = (msg.get("params") or {}).get("protocolVersion")
            negotiated = want if want in PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
            return [{"jsonrpc": "2.0", "id": msg["id"], "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "vinc", "version": __version__},
                "instructions": SIGN_IN,
            }}]
        if method == "ping":
            return [{"jsonrpc": "2.0", "id": msg["id"], "result": {}}]
        return _fail(msg["id"], SIGN_IN)

    def handle(self, msg: Any) -> list[dict]:
        if not self.token:
            return self._signed_out(msg)
        msg = self._stamp_host(msg)
        body = json.dumps(msg, ensure_ascii=False).encode("utf-8")
        extra = modern.request_headers(msg) if isinstance(msg, dict) else {}
        if not extra:
            if self.session_id:
                extra["Mcp-Session-Id"] = self.session_id
            if self.protocol:
                extra["MCP-Protocol-Version"] = self.protocol
        msg_id = msg.get("id") if isinstance(msg, dict) else None
        try:
            resp = hubhttp.request(self.url, token=self.token, data=body, timeout=self.timeout,
                                   accept="application/json, text/event-stream", headers=extra)
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw = resp.text
        except Exception as e:  # noqa: BLE001 — 네트워크·시간 초과는 전부 요청의 오류로
            if isinstance(e, hubhttp.HubHTTPError):
                if e.status is not None:
                    return self._http_error(msg, msg_id, e)
                e = e.cause
            print(f"vinc-mcp: hosted MCP unreachable: {type(e).__name__}: {e}", file=sys.stderr)
            return _fail(msg_id, UNREACHABLE.format(why=type(e).__name__)) if _is_request(msg) else []
        replies = _parse(raw, ctype)
        if isinstance(msg, dict) and msg.get("method") == "initialize":
            for r in replies:
                pv = ((r.get("result") or {}).get("protocolVersion")
                      if isinstance(r, dict) else None)
                if pv:
                    self.protocol = pv
        return replies

    def _stamp_host(self, msg: Any) -> Any:
        if not isinstance(msg, dict):
            return msg
        params = msg.get("params")
        if not isinstance(params, dict):
            return msg
        if msg.get("method") == "initialize":
            self.client = run_protocol.client_label(params.get("clientInfo"))
            return msg
        if msg.get("method") != "tools/call" or not self.client:
            return msg
        args = run_protocol.with_host(params.get("name") or "", params.get("arguments"), self.client)
        if args is params.get("arguments"):
            return msg
        return {**msg, "params": {**params, "arguments": args}}

    def _http_error(self, msg: Any, msg_id: Any, e: hubhttp.HubHTTPError) -> list[dict]:
        raw = e.body
        passed = [r for r in _parse(raw, ((e.headers or {}).get("Content-Type") or "").lower())
                  if isinstance(r, dict) and r.get("jsonrpc") == "2.0"]
        if passed:
            return passed if _is_request(msg) else []
        if not _is_request(msg):
            return []
        if e.status in (401, 403):
            return _fail(msg_id, REFUSED.format(code=e.status))
        return _fail(msg_id, UNREACHABLE.format(why=f"HTTP {e.status}"))


def _parse(raw: str, ctype: str) -> list[dict]:
    if not raw.strip():
        return []
    if "text/event-stream" in ctype:
        out: list[dict] = []
        for event in raw.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].lstrip() for line in event.split("\n")
                             if line.startswith("data:"))
            if data.strip():
                try:
                    out.extend(_as_list(json.loads(data)))
                except ValueError:
                    print("vinc-mcp: skipping a non-JSON event from the hosted MCP", file=sys.stderr)
        return out
    try:
        return _as_list(json.loads(raw))
    except ValueError:
        print("vinc-mcp: the hosted MCP answered with a non-JSON body", file=sys.stderr)
        return []


def _as_list(x: Any) -> list[dict]:
    return [m for m in (x if isinstance(x, list) else [x]) if isinstance(m, dict)]


def serve_remote(token: str, *, url: str | None = None,
                 stdin: IO[str] | None = None, stdout: IO[str] | None = None) -> int:
    proxy = Proxy(token, url)
    src = stdin or sys.stdin
    dst = stdout or sys.stdout
    if not proxy.token:
        print("vinc-mcp: account mode without a key; answering with a sign-in message",
              file=sys.stderr)
    for line in src:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            print("vinc-mcp: skipping non-JSON line", file=sys.stderr)
            continue
        for reply in proxy.handle(msg):
            dst.write(json.dumps(reply, ensure_ascii=False) + "\n")
            dst.flush()
    return 0
