import json
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from vinc_mcp import http_server as hs

PERSON = "0191f0aa-1111-7abc-8def-0123456789ab"
TEAM_ID = "0191f0aa-2222-7abc-8def-0123456789ab"
SHARED_OWNER_ID = "user:test-owner-123"
SHARED_OWNER_TAG = "9458572b9540"
MCP_ACCEPT = "application/json, text/event-stream"


class _Bridge:
    owner = None

    def request(self, method, path, params=None, body=None, **kw):
        if path == "/search":
            return {"executed": True, "node_hits": [], "chunk_hits": []}
        if path == "/domains":
            return {"executed": True, "domains": []}
        return {"executed": True}


@pytest.fixture
def hub(monkeypatch):
    app = hs.MCPHTTPApp(_Bridge(), static_token="t")

    def resolve(header, space=None, presented_at=None):
        if header == "Bearer vinc_sk_restkey":
            owner = f"team:{space}" if space else f"user:{PERSON}"
            return {"ok": True, "owner": owner, "plan": "free", "scope": "full",
                    "source": "apikey", "role": "editor", "member": f"user:{PERSON}"}
        if header == "Bearer tok":
            owner = f"team:{space}" if space else f"user:{PERSON}"
            return {"ok": True, "owner": owner, "plan": "free", "scope": "full", "source": "oauth"}
        return {"ok": False, "owner": None, "plan": None, "scope": None, "source": None}

    monkeypatch.setattr(app, "resolve_auth", resolve)
    server = ThreadingHTTPServer(("127.0.0.1", 0), hs._Handler)
    server.app = app
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _request(method, url, body=None, headers=None):
    raw = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if raw is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=raw, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers)


def _lines(capsys):
    time.sleep(0.15)
    return [l for l in capsys.readouterr().out.splitlines() if l.startswith("[http]")]


def test_shared_owner_tag_vector():
    assert hs._owner_tag(SHARED_OWNER_ID) == SHARED_OWNER_TAG


def test_client_tag_normalization():
    assert hs._client_tag({"name": "Claude Code", "version": "2.0"}) == "claude-code"
    assert hs._client_tag({"name": "  Cursor / 1.2 (macOS)  "}) == "cursor-1.2-macos"
    assert hs._client_tag({"name": "A" * 80}) == "a" * 32
    assert hs._client_tag({"name": "!!!"}) == "unknown"
    assert hs._client_tag({}) == "unknown"
    assert hs._client_tag(None) == "unknown"


def test_mcp_session_with_client_info_logs_client_and_tool(hub, capsys):
    hdrs = {"Authorization": "Bearer tok", "Accept": MCP_ACCEPT, "Mcp-Session-Id": "sess-claude"}
    init_body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "Claude Code", "version": "2.1"}},
    }
    assert _request("POST", hub + "/mcp", init_body, hdrs)[0] == 200
    list_body = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    assert _request("POST", hub + "/mcp", list_body, hdrs)[0] == 200
    call_body = {
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "vinc_search", "arguments": {"query": "SECRET_QUERY_TEXT", "space": TEAM_ID}},
    }
    assert _request("POST", hub + "/mcp", call_body, hdrs)[0] == 200
    batch_body = [
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "vinc_search", "arguments": {"query": "BATCH_SECRET"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "ping", "params": {}},
    ]
    assert _request("POST", hub + "/mcp", batch_body, hdrs)[0] == 200

    lines = _lines(capsys)
    assert len(lines) == 4
    assert "client=claude-code tool=-" in lines[0]
    assert "client=claude-code tool=-" in lines[1]
    assert "client=claude-code tool=vinc_search" in lines[2]
    assert "client=claude-code tool=-" in lines[3]
    for line in lines:
        assert "SECRET_QUERY_TEXT" not in line
        assert "BATCH_SECRET" not in line
        assert TEAM_ID not in line


def test_mcp_session_without_client_info_logs_unknown(hub, capsys):
    hdrs = {"Authorization": "Bearer tok", "Accept": MCP_ACCEPT, "Mcp-Session-Id": "sess-anon"}
    init_body = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
    }
    assert _request("POST", hub + "/mcp", init_body, hdrs)[0] == 200
    call_body = {
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {"name": "vinc_domains", "arguments": {}},
    }
    assert _request("POST", hub + "/mcp", call_body, hdrs)[0] == 200

    lines = _lines(capsys)
    assert len(lines) == 2
    assert "client=unknown tool=-" in lines[0]
    assert "client=unknown tool=vinc_domains" in lines[1]


def test_rest_v1_logs_route_name_and_no_arguments(hub, capsys):
    hdrs = {"Authorization": "Bearer vinc_sk_restkey"}
    status, _ = _request(
        "POST", f"{hub}/v1/search?space={TEAM_ID}",
        {"query": "TOP_SECRET_REST_QUERY"}, hdrs,
    )
    assert status == 200
    lines = _lines(capsys)
    assert len(lines) == 1
    assert f"owner={hs._owner_tag('team:' + TEAM_ID)} channel=agent" in lines[0]
    assert "tool=vinc_search" in lines[0]
    assert "client=" not in lines[0]
    assert "TOP_SECRET_REST_QUERY" not in lines[0]
    assert TEAM_ID not in lines[0]
