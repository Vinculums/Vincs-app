# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os

from . import hubhttp

DEFAULT_REMOTE_URL = "https://mcp.vincs.io/mcp"


def endpoint() -> str:
    return (os.environ.get("VINC_REMOTE_MCP_URL") or DEFAULT_REMOTE_URL).rstrip("/")


def call(name: str, args: dict, *, timeout: float = 60) -> dict:
    token = os.environ.get("VINC_REMOTE_MCP_TOKEN") or ""
    if not token:
        return {"error": "the hub call requires a key — set VINC_REMOTE_MCP_TOKEN "
                         "(get one at https://vincs.io/account).", "isError": True}
    payload = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name,
                   "arguments": {k: v for k, v in (args or {}).items()
                                 if k not in ("owner", "target")}},
    }
    try:
        data = hubhttp.post_json(endpoint(), token=token, payload=payload, timeout=timeout)
    except hubhttp.HubHTTPError as e:
        if e.status is None:
            return {"error": f"remote unreachable: {type(e.cause).__name__}: {e.cause}", "isError": True}
        hint = " (key invalid or expired — reconnect at vincs.io/account)" if e.status == 401 else ""
        return {"error": f"remote HTTP {e.status}{hint}", "isError": True}
    except Exception as e:  # noqa: BLE001 — 네트워크/파싱 실패 전부 강등
        return {"error": f"remote unreachable: {type(e).__name__}: {e}", "isError": True}
    if data.get("error"):
        err = data["error"]
        return {"error": err.get("message", str(err)) if isinstance(err, dict) else str(err),
                "isError": True}
    result = data.get("result") or {}
    content = result.get("content") or []
    if content and content[0].get("type") == "text":
        try:
            return json.loads(content[0]["text"])
        except Exception:
            return {"text": content[0].get("text", ""), "isError": result.get("isError", False)}
    return result
