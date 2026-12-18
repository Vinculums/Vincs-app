# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import rpc, tools                         # noqa: E402
from vinc_mcp.bridge import Bridge                      # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402
from vinc_mcp.oauth import OAuthGate, _s256             # noqa: E402
from vinc_mcp.hub_state import Store                        # noqa: E402


class _StubBridge(Bridge):
    def __init__(self, payload=None):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.payload = payload if payload is not None else {"ok": True}
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        if callable(self.payload):
            return self.payload(method, path, params, body)
        return self.payload


def _cimd(url: str) -> dict:
    assert url == "https://chatgpt.com/oauth/client.json"
    return {"client_id": url, "client_name": "ChatGPT",
            "redirect_uris": ["https://chatgpt.com/connector/oauth/callback"],
            "token_endpoint_auth_methods_supported": ["none"]}


def test_hub_lists_search_and_fetch_desktop_does_not():
    desktop = {s["name"] for s in tools.specs()}
    hub = {s["name"] for s in tools.specs(hub=True)}
    assert "search" not in desktop and "fetch" not in desktop
    assert {"search", "fetch"} <= hub
    search = next(s for s in tools.specs(hub=True) if s["name"] == "search")
    fetch = next(s for s in tools.specs(hub=True) if s["name"] == "fetch")
    for spec in (search, fetch):
        ann = spec["annotations"]
        assert ann["readOnlyHint"] is True
        assert ann["openWorldHint"] is False
        assert ann["destructiveHint"] is False
        assert "outputSchema" in spec


def test_search_maps_rows_and_nodes_to_citable_results():
    payload = {
        "rows": [{"doc_id": "vinc.plan.x", "doc_title": "Listing plan",
                  "snippet": "```mermaid flowchart TB\nmore"},
                 {"doc_id": "vinc.plan.x", "snippet": "duplicate"},
                 {"doc_id": "", "snippet": "no id"}],
        "node_hits": [{"id": "concept:vinc-mcp", "title": "Vinc MCP server"}],
    }
    out = tools.call("search", {"query": "chatgpt"}, _StubBridge(payload),
                     hub=True)
    assert [r["id"] for r in out["results"]] == ["doc:vinc.plan.x", "concept:vinc-mcp"]
    assert out["results"][0]["title"] == "Listing plan"
    assert out["results"][1]["title"] == "Vinc MCP server"
    assert out["results"][0]["url"] == "https://vincs.io/app/?space=personal#view/doc/vinc.plan.x"
    assert out["results"][1]["url"] == "https://vincs.io/app/?space=personal#view/trace/concept:vinc-mcp"


def test_search_without_a_doc_title_falls_back_to_the_id_not_the_snippet():
    payload = {"rows": [{"doc_id": "vinc.canon.mcp-contract",
                         "snippet": "--- doc_id: vinc.canon.mcp-contract layer: canon"}],
               "node_hits": []}
    out = tools.call("search", {"query": "MCP contract"}, _StubBridge(payload),
                     hub=True)
    assert out["results"][0]["title"] == "vinc.canon.mcp-contract"


@pytest.mark.parametrize("limit", [1, 3, 20])
def test_search_limit_counts_documents_and_nodes_together(limit):
    rows = [{"doc_id": f"d{i}", "doc_title": f"D{i}", "snippet": "s"} for i in range(20)]
    hits = [{"id": f"concept:c{i}", "title": f"C{i}"} for i in range(14)]
    b = _StubBridge({"rows": rows, "node_hits": hits})
    out = tools.call("search", {"query": "x", "limit": limit}, b, hub=True)
    assert len(out["results"]) == limit
    assert b.calls[0][2]["top_k"] == limit
    if limit >= 2:
        assert [r["id"] for r in out["results"][:2]] == ["doc:d0", "concept:c0"]


def test_search_never_emits_ids_fetch_cannot_open():
    hits = [{"id": "domain:vinc/engineering", "title": "engineering"},
            {"id": "bridge:x", "title": "Bridge"},
            {"id": "record:r", "title": "R"},
            {"id": "decision:d", "title": "D"},
            {"id": "episode:e", "title": "E"},
            {"id": "concept:c", "title": "C"}]
    out = tools.call("search", {"query": "x"}, _StubBridge({"rows": [], "node_hits": hits}),
                     hub=True)
    ids = [r["id"] for r in out["results"]]
    assert ids == ["record:r", "decision:d", "episode:e", "concept:c"]
    for r in out["results"]:
        assert set(r) == {"id", "title", "url"}


def test_fetch_reads_a_document_and_a_node():
    def _payload(method, path, params, body):
        if path == "/doc":
            return {"title": "Plan", "text": "body", "verified": True}
        if path == "/brief":
            return {"status": "resolved", "one_liner": "A connector.",
                    "node": {"id": "concept:vinc-mcp", "title": "Vinc MCP server",
                             "kind": "concept"},
                    "excerpts": [{"excerpt": "quoted"}]}
        return {}

    b = _StubBridge(_payload)
    doc = tools.call("fetch", {"id": "doc:vinc.plan.x"}, b, hub=True)
    assert doc["id"] == "doc:vinc.plan.x"
    assert doc["title"] == "Plan" and doc["text"] == "body"
    assert doc["url"] == "https://vincs.io/app/?space=personal#view/doc/vinc.plan.x"
    node = tools.call("fetch", {"id": "concept:vinc-mcp"}, b, hub=True)
    assert node["title"] == "Vinc MCP server"
    assert "A connector." in node["text"] and "quoted" in node["text"]
    assert node["url"] == "https://vincs.io/app/?space=personal#view/trace/concept:vinc-mcp"


def _fetch_missing(method, path, params, body):
    if path == "/doc":
        return {"kind": "doc.get", "executed": False, "doc_id": params["id"],
                "error": "unknown doc_id", "hint": "doc_id must match exactly."}
    if path == "/brief":
        return {"status": "none", "executed": True, "candidates": [],
                "unreadable": [{"id": params["query"],
                                "note": "unknown node: " + params["query"]}]}
    return {}


@pytest.mark.parametrize("ident", ["doc:vinc.plan.nope", "gabia.cloud-docs.user-guide",
                                   "concept:does-not-exist-audit-probe"])
def test_fetch_of_a_missing_id_is_a_tool_error_not_an_empty_text(ident):
    d = rpc.Dispatcher(_StubBridge(_fetch_missing), hub=True)
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "fetch", "arguments": {"id": ident}}})
    assert "error" not in r, r
    assert r["result"]["isError"] is True
    assert "structuredContent" not in r["result"]
    text = r["result"]["content"][0]["text"]
    assert text.startswith("NotFound:") and ident in text


def test_fetch_does_not_answer_a_node_id_with_another_node():
    b = _StubBridge({"status": "resolved", "one_liner": "Other.",
                     "node": {"id": "concept:other", "title": "Other"}})
    with pytest.raises(tools.NotFound):
        tools.call("fetch", {"id": "concept:asked"}, b, hub=True)


def test_search_and_fetch_carry_structured_content():
    d = rpc.Dispatcher(
        _StubBridge({"rows": [{"doc_id": "d1", "snippet": "T"}], "node_hits": []}),
        hub=True)
    r = d.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "search", "arguments": {"query": "x"}}})
    assert r["result"]["isError"] is False
    body = json.loads(r["result"]["content"][0]["text"])
    assert r["result"]["structuredContent"] == body
    assert body["results"][0]["id"] == "doc:d1"


def test_as_metadata_advertises_cimd():
    meta = OAuthGate("https://mcp.example", None).as_metadata()
    assert meta["client_id_metadata_document_supported"] is True
    assert "none" in meta["token_endpoint_auth_methods_supported"]


def test_metadata_advertises_offline_access_and_a_scoped_request_still_refreshes():
    gate = OAuthGate("https://mcp.example", "adminkey", store=Store(":memory:"),
                     cimd_fetch=_cimd)
    assert "offline_access" in gate.as_metadata()["scopes_supported"]
    assert "offline_access" in gate.resource_metadata("/t/abc/mcp")["scopes_supported"]
    loc = gate.authorize({
        "client_id": "https://chatgpt.com/oauth/client.json",
        "redirect_uri": "https://chatgpt.com/connector/oauth/callback",
        "response_type": "code", "scope": "offline_access",
        "code_challenge": _s256("v" * 48), "code_challenge_method": "S256",
        "key": "adminkey",
    })
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)["code"][0]
    tok = gate.token({"grant_type": "authorization_code", "code": code, "scope": "offline_access",
                      "client_id": "https://chatgpt.com/oauth/client.json",
                      "redirect_uri": "https://chatgpt.com/connector/oauth/callback",
                      "code_verifier": "v" * 48})
    again = gate.token({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
    assert gate.verify(again["access_token"]) and again["refresh_token"] != tok["refresh_token"]


def test_cimd_authorizes_without_registering_a_client():
    gate = OAuthGate("https://mcp.example", "adminkey", store=Store(":memory:"),
                     cimd_fetch=_cimd)
    loc = gate.authorize({
        "client_id": "https://chatgpt.com/oauth/client.json",
        "redirect_uri": "https://chatgpt.com/connector/oauth/callback",
        "response_type": "code",
        "code_challenge": _s256("v" * 48),
        "code_challenge_method": "S256",
        "key": "adminkey",
        "resource": "https://mcp.example/mcp",
    })
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
    tok = gate.token({
        "grant_type": "authorization_code",
        "code": qs["code"][0],
        "client_id": "https://chatgpt.com/oauth/client.json",
        "redirect_uri": "https://chatgpt.com/connector/oauth/callback",
        "code_verifier": "v" * 48,
        "resource": "https://mcp.example/mcp",
    })
    assert tok["resource"] == "https://mcp.example/mcp"
    rec = gate.resolve(tok["access_token"])
    assert rec["resource"] == "https://mcp.example/mcp"
    assert gate.store.get_client("https://chatgpt.com/oauth/client.json") is None


def test_cimd_rejects_a_redirect_that_is_not_in_the_document():
    gate = OAuthGate("https://mcp.example", "adminkey", store=Store(":memory:"),
                     cimd_fetch=_cimd)
    with pytest.raises(ValueError, match="redirect_uri"):
        gate.authorize({
            "client_id": "https://chatgpt.com/oauth/client.json",
            "redirect_uri": "https://evil.example/cb",
            "response_type": "code",
            "code_challenge": _s256("v" * 48),
            "code_challenge_method": "S256",
            "key": "adminkey",
        })


def test_a_loopback_redirect_may_use_any_port_but_nothing_else_moves():
    doc = {"client_id": "https://claude.ai/oauth/claude-code-client-metadata",
           "client_name": "Claude Code",
           "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"]}
    gate = OAuthGate("https://mcp.example", "adminkey", store=Store(":memory:"),
                     cimd_fetch=lambda url: doc)

    def ask(redirect):
        return gate.authorize({
            "client_id": doc["client_id"], "redirect_uri": redirect,
            "response_type": "code", "code_challenge": _s256("v" * 48),
            "code_challenge_method": "S256", "key": "adminkey",
        })

    assert ask("http://localhost:33418/callback").startswith("http://localhost:33418/callback?")
    assert ask("http://127.0.0.1:5173/callback").startswith("http://127.0.0.1:5173/callback?")
    for bad in ("http://localhost:33418/other", "https://localhost:33418/callback",
                "http://localhost.evil.example:33418/callback", "http://[::1]:1/callback",
                "http://evil.example/callback"):
        with pytest.raises(ValueError, match="redirect_uri"):
            ask(bad)


def test_cimd_rejects_http_client_ids():
    with pytest.raises(ValueError, match="https"):
        from vinc_mcp.oauth import fetch_cimd
        fetch_cimd("http://chatgpt.com/oauth/client.json")


def test_cimd_fetch_names_itself_instead_of_python_urllib(monkeypatch):
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from vinc_mcp import oauth
    seen = {}

    class _H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):  # noqa: N802
            seen["ua"] = self.headers.get("User-Agent")
            raw = json.dumps({"redirect_uris": ["http://localhost/callback"]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(oauth, "_cimd_resolve", lambda host, port, *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))])
        monkeypatch.setattr(oauth, "_cimd_connect", lambda ip, port, host, timeout:
                            socket.create_connection(srv.server_address, timeout=timeout))
        oauth.fetch_cimd("https://claude.ai/oauth/claude-code-client-metadata")
    finally:
        srv.shutdown()
        srv.server_close()
    assert seen["ua"] and not seen["ua"].startswith("Python-urllib")
    assert seen["ua"].startswith("Vinc-MCP/")


def test_resource_mismatch_is_rejected_at_token_exchange():
    gate = OAuthGate("https://mcp.example", "adminkey", store=Store(":memory:"))
    reg = gate.register({"redirect_uris": ["https://claude.ai/cb"]})
    loc = gate.authorize({
        "client_id": reg["client_id"], "redirect_uri": "https://claude.ai/cb",
        "response_type": "code", "code_challenge": _s256("v" * 48),
        "code_challenge_method": "S256", "key": "adminkey",
        "resource": "https://mcp.example/mcp",
    })
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)["code"][0]
    with pytest.raises(ValueError, match="resource"):
        gate.token({
            "grant_type": "authorization_code", "code": code,
            "client_id": reg["client_id"], "redirect_uri": "https://claude.ai/cb",
            "code_verifier": "v" * 48,
            "resource": "https://other.example/mcp",
        })


def test_legacy_token_without_resource_still_works():
    gate = OAuthGate("https://mcp.example", None, store=Store(":memory:"))
    gate.store.add_token("old", "cid", "user:u1", "free", exp=9e9)
    rec = gate.resolve("old")
    assert rec["owner"] == "user:u1"
    assert not rec.get("resource")
    app = MCPHTTPApp(_StubBridge(), oauth=gate)
    got = app.resolve_auth("Bearer old")
    assert got["ok"] and got["owner"] == "user:u1"


def test_bound_resource_must_match_this_server():
    gate = OAuthGate("https://mcp.example", None, store=Store(":memory:"))
    gate.store.add_token("tok", "cid", "user:u1", "free", exp=9e9,
                         resource="https://other.example/mcp")
    app = MCPHTTPApp(_StubBridge(), oauth=gate)
    assert app.resolve_auth("Bearer tok")["ok"] is False
    gate.store.add_token("oktok", "cid", "user:u1", "free", exp=9e9,
                         resource="https://mcp.example/mcp")
    assert app.resolve_auth("Bearer oktok")["ok"] is True


def test_a_personal_token_can_still_name_a_team_with_the_space_argument():
    team = "01a074fe-5709-7735-b2a3-56228be26497"
    gate = OAuthGate("https://mcp.example", None, store=Store(":memory:"))
    gate.store.add_token("tok", "cid", "user:u1", "free", exp=9e9,
                         resource="https://mcp.example/mcp")
    app = MCPHTTPApp(_StubBridge(), oauth=gate,
                     verify_member=lambda sub, sp: {"owner": f"team:{sp}",
                                                    "role": "admin", "member": sub})
    got = app.resolve_auth("Bearer tok", team)
    assert got["ok"] is True
    assert got["owner"] == f"team:{team}"
    assert got["role"] == "admin"


def test_a_team_address_token_is_refused_at_a_different_team_address():
    a = "01a074fe-5709-7735-b2a3-56228be26497"
    b = "01a05206-553c-7cad-97e7-69d6230c12b7"
    gate = OAuthGate("https://mcp.example", None, store=Store(":memory:"))
    gate.store.add_token("tok", "cid", "user:u1", "free", exp=9e9,
                         resource=f"https://mcp.example/t/{a}/mcp")
    app = MCPHTTPApp(_StubBridge(), oauth=gate,
                     verify_member=lambda sub, sp: {"owner": f"team:{sp}",
                                                    "role": "admin", "member": sub})
    ok = app.resolve_auth("Bearer tok", a, presented_at=f"/t/{a}/mcp")
    assert ok["ok"] is True
    bad = app.resolve_auth("Bearer tok", b, presented_at=f"/t/{b}/mcp")
    assert bad["ok"] is False
    assert app.resolve_auth("Bearer tok")["ok"] is False


def test_the_space_argument_reaches_a_team_through_the_real_http_path():
    team = "01a074fe-5709-7735-b2a3-56228be26497"
    gate = OAuthGate("https://mcp.example", None, store=Store(":memory:"))
    gate.store.add_token("tok", "cid", "user:u1", "free", exp=9e9,
                         resource="https://mcp.example/mcp")
    app = MCPHTTPApp(_StubBridge(), oauth=gate,
                     verify_member=lambda sub, sp: {"owner": f"team:{sp}",
                                                    "role": "admin", "member": sub})
    httpd = make_server(app, "127.0.0.1", 0)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "vinc_whoami",
                                      "arguments": {"space": team}}}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp", data=body, method="POST",
            headers={"Authorization": "Bearer tok", "Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(req, timeout=5) as r:
            raw = r.read().decode()
        line = [l for l in raw.replace("data: ", "").splitlines() if l.strip().startswith("{")][-1]
        got = json.loads(line)
        assert "no such space" not in json.dumps(got), got
    finally:
        httpd.shutdown()


class _Srv:
    def __init__(self, env=None):
        self._old = os.environ.get("VINC_OPENAI_APPS_CHALLENGE")
        if env is None:
            os.environ.pop("VINC_OPENAI_APPS_CHALLENGE", None)
        else:
            os.environ["VINC_OPENAI_APPS_CHALLENGE"] = env
        app = MCPHTTPApp(_StubBridge(), static_token="tok",
                         oauth=OAuthGate("https://mcp.example", None))
        self.httpd = make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def get(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get("Content-Type"), e.read()

    def stop(self):
        self.httpd.shutdown()
        if self._old is None:
            os.environ.pop("VINC_OPENAI_APPS_CHALLENGE", None)
        else:
            os.environ["VINC_OPENAI_APPS_CHALLENGE"] = self._old


def test_openai_apps_challenge_is_missing_until_configured():
    s = _Srv(None)
    try:
        code, ctype, body = s.get("/.well-known/openai-apps-challenge")
        assert code == 404
        assert "json" in (ctype or "")
        assert b"not configured" in body
    finally:
        s.stop()


def test_openai_apps_challenge_returns_the_exact_token():
    s = _Srv("challenge-token-xyz")
    try:
        code, ctype, body = s.get("/.well-known/openai-apps-challenge")
        assert code == 200
        assert ctype.startswith("text/plain")
        assert body == b"challenge-token-xyz"
    finally:
        s.stop()
