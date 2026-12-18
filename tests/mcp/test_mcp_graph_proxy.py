# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import sys
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp.bridge import Bridge             # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp    # noqa: E402

ACCT_SEED = bytes((i * 9 + 4) & 0xFF for i in range(32))


class _CapBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"ok": True}


_BH_EMPTY = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()


def _assertion(op="search", sub="u-1", seed=ACCT_SEED, **over):
    now = int(time.time())
    body = {"typ": "proxy", "iss": "account", "aud": "mcp",
            "sub": sub, "op": op, "iat": now, "exp": now + 120,
            "bh": _BH_EMPTY, "jti": uuid.uuid4().hex}
    body.update(over)
    return ev.sign_assertion(seed, body)


@pytest.fixture
def app():
    return MCPHTTPApp(_CapBridge(), static_token="t",
                      account_public=ev.secret_to_public(ACCT_SEED))


def test_read_op_forces_owner_into_params(app):
    app.graph_owner_request(_assertion(op="search"), {"query": "x", "top_k": 20})
    method, path, params, body = app.bridge.calls[0]
    assert (method, path) == ("GET", "/search")
    assert params["owner"] == "user:u-1"
    assert params["query"] == "x" and body is None


def test_node_read_op_forces_owner_into_params(app):
    app.graph_owner_request(_assertion(op="node"),
                            {"node_id": "record:claims", "owner": "user:victim"})
    assert app.bridge.calls == [("GET", "/node", {
        "node_id": "record:claims", "owner": "user:u-1"}, None)]


def test_node_edges_stamps_owner_and_preserves_batch(app):
    app.graph_owner_request(_assertion(op="node-edges"),
                            {"nodes": '["concept:a","concept:b"]',
                             "dir": "out", "type": "PREREQUISITE_OF", "owner": "evil"})
    method, path, params, body = app.bridge.calls[0]
    assert (method, path) == ("GET", "/node-edges")
    assert params["owner"] == "user:u-1"
    assert params["nodes"] == '["concept:a","concept:b"]'
    assert params["dir"] == "out" and params["type"] == "PREREQUISITE_OF"
    assert body is None


def test_roles_stamps_owner_without_expanding_the_graph(app):
    app.graph_owner_request(_assertion(op="roles"), {"role":"agent-dev-core", "owner":"evil"})
    method, path, params, body = app.bridge.calls[0]
    assert (method, path) == ("GET", "/roles")
    assert params["owner"] == "user:u-1" and params["role"] == "agent-dev-core"
    assert body is None


def test_debug_is_stripped_on_the_web_plane(app):
    app.graph_owner_request(_assertion(op="domains"), {"debug": "true"})
    _m, _p, params, _b = app.bridge.calls[0]
    assert "debug" not in params


def test_search_pagination_params_pass_through(app):
    app.graph_owner_request(_assertion(op="search"),
                            {"query": "x", "top_k": 10,
                             "cursor": "CUR123", "detail": "summary"})
    method, path, params, body = app.bridge.calls[0]
    assert (method, path) == ("GET", "/search")
    assert params["cursor"] == "CUR123"
    assert params["detail"] == "summary"
    assert params["owner"] == "user:u-1"


def test_write_op_forces_owner_into_body(app):
    app.graph_owner_request(_assertion(op="delete"), {"node": "concept:x"})
    method, path, params, body = app.bridge.calls[0]
    assert (method, path) == ("POST", "/delete")
    assert body == {"node": "concept:x", "owner": "user:u-1"}


def test_client_supplied_owner_is_ignored(app):
    app.graph_owner_request(_assertion(op="graph", sub="alice"),
                            {"owner": "user:bob", "domain": "d"})
    _, _, params, _ = app.bridge.calls[0]
    assert params["owner"] == "user:alice"


def test_ingest_fragment_stamps_owner_at_top_level(app):
    app.graph_owner_request(_assertion(op="ingest-fragment"),
                            {"nodes": [{"id": "concept:a", "type": "concept"}], "edges": []})
    method, path, _, body = app.bridge.calls[0]
    assert (method, path) == ("POST", "/ingest/fragment")
    assert body["owner"] == "user:u-1"
    assert body["nodes"][0]["id"] == "concept:a"


def test_activate_strips_client_out_path(app):
    app.graph_owner_request(_assertion(op="activate"),
                            {"query": "q", "out": "/etc/evil"})
    _, _, _, body = app.bridge.calls[0]
    assert "out" not in body and body["owner"] == "user:u-1"


def test_job_op_validates_id(app):
    app.graph_owner_request(_assertion(op="job"), {"id": "abc123_-", "owner": "user:victim"})
    method, path, params, _ = app.bridge.calls[0]
    assert (method, path) == ("GET", "/jobs/abc123_-")
    assert params == {"owner": "user:u-1"}


def test_job_op_refuses_an_empty_owner(app):
    for blank in ("", "  ", None):
        with pytest.raises(ValueError):
            app.proxy_op("job", {"id": "job-1"}, blank, actor="user:u-1")
    assert app.bridge.calls == []


def test_job_op_rejects_path_injection(app):
    for bad in ("../secret", "a/b", "", "x" * 65, "a b"):
        with pytest.raises(ValueError):
            app.graph_owner_request(_assertion(op="job"), {"id": bad})
    assert app.bridge.calls == []


def test_unknown_op_refused(app):
    for bad in ("themes", "themes-activate", "sync", "backup", "nope", "", None):
        with pytest.raises(ValueError):
            app.graph_owner_request(_assertion(op=bad), {})
    assert app.bridge.calls == [], "거부된 op 는 사이드카로 나가면 안 된다"


def test_rejects_forged_expired_typ_and_iss(app):
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(seed=bytes(32)), {})
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(iat=1, exp=2), {})
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(typ="purge"), {})
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(iss="mcp"), {})
    with pytest.raises(ValueError):
        app.graph_owner_request(_assertion(sub=""), {})
    assert app.bridge.calls == []


def test_disabled_without_account_public():
    app = MCPHTTPApp(_CapBridge(), static_token="t")
    assert not app.graph_enabled()
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(), {})


def test_assertion_without_a_body_digest_is_refused(app):
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(bh=""), {})
    assert app.bridge.calls == []


def test_assertion_without_a_nonce_is_refused(app):
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(jti=""), {})
    assert app.bridge.calls == []


def test_a_captured_assertion_cannot_be_replayed(app):
    token = _assertion(op="search")
    app.graph_owner_request(token, {"query": "x"})
    assert len(app.bridge.calls) == 1
    with pytest.raises(PermissionError):
        app.graph_owner_request(token, {"query": "x"})
    assert len(app.bridge.calls) == 1


def test_a_body_that_does_not_match_the_digest_is_refused(app):
    with pytest.raises(PermissionError):
        app.graph_owner_request(_assertion(op="search"), {"query": "x"},
                                raw_body=b'{"query":"attacker chose this"}')
    assert app.bridge.calls == []


@pytest.mark.parametrize("length", ["abc", "1.5", "-5"])
def test_a_content_length_that_is_not_a_count_is_400_on_the_internal_route(app, length):
    import http.client
    import json
    import threading
    from vinc_mcp.http_server import make_server

    httpd = make_server(app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.putrequest("POST", "/internal/graph-owner")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", length)
        conn.putheader("X-Vinc-Assertion", _assertion(op="search"))
        conn.endheaders(b"{}")
        resp = conn.getresponse()
        assert (resp.status, json.loads(resp.read())) == (400, {"error": "invalid Content-Length"})
    finally:
        httpd.shutdown()
    assert app.bridge.calls == []


def test_an_oversized_body_is_413_not_an_auth_failure(app):
    import http.client
    import threading
    from vinc_mcp.http_server import MAX_BODY, make_server

    httpd = make_server(app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=5)
        conn.putrequest("POST", "/internal/graph-owner")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(MAX_BODY + 1))
        conn.putheader("X-Vinc-Assertion", _assertion(op="ingest-pack"))
        conn.endheaders(b"{}")
        assert conn.getresponse().status == 413
    finally:
        httpd.shutdown()
    assert app.bridge.calls == []
