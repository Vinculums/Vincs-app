from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import toolcall  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402

TEAM = "0198c0de-1111-7222-8333-444455556666"
COMMUNITY = "community:0198c0de-3333-7444-8555-666677778888"
PERSONAL = {"id": "personal", "kind": "personal"}
TEAM_SPACE = {"id": TEAM, "kind": "team"}


class Bridge:
    owner = "user:local"

    def request(self, method, path, params=None, body=None, **_kw):
        if path == "/search":
            return {"kind": "search", "executed": True, "rows": [],
                    "has_more": False, "next_cursor": None}
        return {"executed": True, "rows": []}


@pytest.fixture
def server():
    def verify(token, team=None):
        if token != "vinc_sk_good":
            return None
        if team:
            return {"owner": "team:" + team, "role": "editor", "scope": "full",
                    "member": "user:u1", "plan": "team"}
        return {"owner": "user:u1", "scope": "full", "plan": "free"}

    app = MCPHTTPApp(Bridge(), verify_key=verify,
                     verify_community=lambda subject, space: {
                         "owner": space, "visibility": "public", "role": "reader"},
                     community_read=lambda *a, **k: {"executed": True, "feed": []})
    httpd = make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def request(method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method, headers={
            "Content-Type": "application/json", "Authorization": "Bearer vinc_sk_good",
            "MCP-Protocol-Version": "2025-06-18"})
        try:
            response = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.loads(response.read() or b"{}")

    yield request
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def mcp_reply(request, name, **args):
    status, body = request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": name, "arguments": args}})
    assert status == 200
    assert not body["result"]["isError"], body
    return json.loads(body["result"]["content"][0]["text"])


@pytest.mark.parametrize("args,expected", [
    ({}, PERSONAL),
    ({"space": "personal"}, PERSONAL),
    ({"space": TEAM}, TEAM_SPACE),
    ({"space": TEAM.upper()}, TEAM_SPACE),
])
@pytest.mark.parametrize("name,extra", [
    ("vinc_search", {"query": "x"}),
    ("vinc_domains", {}),
    ("vinc_node", {"node_id": "concept:a"}),
])
def test_mcp_read_names_the_answering_space(server, name, extra, args, expected):
    assert mcp_reply(server, name, **extra, **args)["space"] == expected


def test_mcp_community_read_names_the_community(server, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "1")
    reply = mcp_reply(server, "vinc_search", query="x", space=COMMUNITY)
    assert reply["space"] == {"id": COMMUNITY, "kind": "community"}


@pytest.mark.parametrize("query,expected", [("", PERSONAL), (f"?space={TEAM}", TEAM_SPACE)])
def test_rest_read_names_the_answering_space(server, query, expected):
    status, body = server("POST", "/v1/search" + query, {"query": "x"})
    assert status == 200
    assert body["space"] == expected
    status, body = server("GET", "/v1/domains" + query)
    assert status == 200
    assert body["space"] == expected


def test_the_space_never_carries_the_account(server):
    status, body = server("POST", "/v1/search", {"query": "x"})
    assert status == 200
    assert "u1" not in json.dumps(body["space"])


def test_writes_and_local_calls_keep_their_shape():
    assert toolcall.with_space("vinc_ingest", {"ok": True}, "user:u1") == {"ok": True}
    assert toolcall.with_space("vinc_search", {"rows": []}, None) == {"rows": []}
    error = {"content": [], "isError": True}
    assert toolcall.with_space("vinc_search", error, "user:u1") is error
    assert toolcall.with_space("vinc_search", {"rows": [1]}, "user:u1") == {
        "rows": [1], "space": PERSONAL}
