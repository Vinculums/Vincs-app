# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import tools                          # noqa: E402
from vinc_mcp.bridge import Bridge                  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402
from vinc_mcp.oauth import OAuthGate                # noqa: E402
from vinc_mcp.hub_state import Store                    # noqa: E402


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"executed": False, "echo": path}


def _app(**kw):
    return MCPHTTPApp(_StubBridge(), **kw)


def test_resolve_auth_static():
    app = _app(static_token="S")
    assert app.resolve_auth("Bearer S") == {"ok": True, "owner": None, "plan": None,
                                            "scope": "full", "source": "static"}
    assert app.resolve_auth("Bearer nope")["ok"] is False
    assert app.resolve_auth(None)["ok"] is False
    assert app.resolve_auth("Basic x")["ok"] is False


def test_resolve_auth_apikey_via_verify_key():
    seen = {}

    def vk(raw):
        seen["raw"] = raw
        return {"owner": "user:u1", "plan": "team"} if raw == "vinc_sk_good" else None

    app = _app(static_token="S", verify_key=vk)
    ok = app.resolve_auth("Bearer vinc_sk_good")
    assert ok == {"ok": True, "owner": "user:u1", "plan": "team", "scope": "read",
                  "source": "apikey"}
    assert seen["raw"] == "vinc_sk_good"
    assert app.resolve_auth("Bearer vinc_sk_bad")["ok"] is False


def test_resolve_auth_apikey_disabled_when_no_verify_key():
    app = _app(static_token="S")
    assert app.resolve_auth("Bearer vinc_sk_x")["ok"] is False


def test_resolve_auth_oauth_carries_owner_plan():
    gate = OAuthGate("http://i", admin_key=None, store=Store(":memory:"))
    gate.store.add_token("tokA", "cid", "user:member7", "free", exp=9e9)
    app = _app(oauth=gate)
    got = app.resolve_auth("Bearer tokA")
    assert got["ok"] and got["owner"] == "user:member7" and got["plan"] == "free"
    assert got["source"] == "oauth"


def test_forced_owner_overrides_client_owner():
    b = _StubBridge()
    tools.call("vinc_recall", {"owner": "user:victim"}, b, forced_owner="user:me")
    assert b.calls[0][2]["owner"] == "user:me"


def test_forced_owner_stamps_ingest_write():
    b = _StubBridge()
    tools.call("vinc_ingest", {"nodes": [{"id": "c:x", "type": "concept"}],
                               "owner": "user:victim"}, b, forced_owner="user:me")
    assert b.calls[0][3]["owner"] == "user:me"


def test_no_forced_owner_preserves_legacy():
    b = _StubBridge()
    tools.call("vinc_recall", {"owner": "user:alice"}, b)
    assert b.calls[0][2]["owner"] == "user:alice"
    tools.call("vinc_domains", {}, b)
    assert b.calls[1][2]["owner"] == "user:local"


class _Srv:
    def __init__(self, app):
        self.httpd = make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()

    def post(self, obj, token):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/mcp",
            data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())

    def stop(self):
        self.httpd.shutdown()


_QCFG = {"free_limit": 3}


def _quota_app(plan="free"):
    return MCPHTTPApp(
        _StubBridge(), store=Store(":memory:"), quota_config=_QCFG,
        verify_key=lambda raw: {"owner": "user:u1", "plan": plan})


def test_quota_allows_then_denies_with_human_message():
    app = _quota_app("free")
    for _ in range(3):
        assert app.quota_check("user:u1", "free") is None
    denial = app.quota_check("user:u1", "free")
    assert denial["isError"] is True
    q = denial["_meta"]["vinc_quota"]
    assert q["limit"] == 3 and 0 < q["retry_after_s"] <= 86400
    assert "vincs.io/account" in q["upgrade_url"]
    assert "Daily limit reached on the Free plan" in denial["content"][0]["text"]


def test_quota_exempt_owner_is_never_denied_while_others_still_count():
    cfg = dict(_QCFG, exempt_owners=frozenset({"user:owner"}))
    app = MCPHTTPApp(_StubBridge(), store=Store(":memory:"), quota_config=cfg,
                     verify_key=lambda raw: {"owner": "user:owner", "plan": "free"})
    for _ in range(3):
        assert app.quota_check("user:u1", "free") is None
    assert app.quota_check("user:u1", "free")["isError"] is True
    for _ in range(20):
        assert app.quota_check("user:owner", "free") is None


def test_quota_paid_plan_has_no_daily_ceiling():
    for plan in ("premium", "genius"):
        app = _quota_app(plan)
        for _ in range(50):
            assert app.quota_check("user:u1", plan) is None
        assert app.store.usage_rows() == []


def test_quota_unlimited_without_config_or_owner():
    app = MCPHTTPApp(_StubBridge(), static_token="S")
    assert app.quota_check("user:u1", "free") is None
    app2 = _quota_app("free")
    assert app2.quota_check("", None) is None


def test_http_quota_blocks_tools_call_but_ping_stays_free():
    app = _quota_app("free")
    srv = _Srv(app)
    try:
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "vinc_domains", "arguments": {}}}
        for _ in range(3):
            _, r = srv.post(call, token="vinc_sk_k")
            assert r["result"]["isError"] is False
        status, r = srv.post(call, token="vinc_sk_k")
        assert status == 200 and r["result"]["isError"] is True
        assert r["result"]["_meta"]["vinc_quota"]["retry_after_s"] > 0
        _, r = srv.post({"jsonrpc": "2.0", "id": 9, "method": "ping"}, token="vinc_sk_k")
        assert r["result"] == {}
    finally:
        srv.stop()


def test_http_apikey_owner_is_stamped_end_to_end():
    stub = _StubBridge()
    app = MCPHTTPApp(stub, verify_key=lambda raw:
                     {"owner": "user:u1", "plan": "team"} if raw == "vinc_sk_k" else None)
    srv = _Srv(app)
    try:
        status, reply = srv.post({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "vinc_recall",
                                             "arguments": {"owner": "user:attacker"}}},
                                 token="vinc_sk_k")
        assert status == 200 and reply["result"]["isError"] is False
        recall = [c for c in stub.calls if c[1] == "/recall"][0]
        assert recall[2]["owner"] == "user:u1"
        try:
            srv.post({"jsonrpc": "2.0", "id": 2, "method": "ping"}, token="vinc_sk_bad")
            assert False, "expected 401"
        except urllib.error.HTTPError as e:
            assert e.code == 401
    finally:
        srv.stop()


def _raw_post(port: int, body: bytes, token: str = "S"):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/mcp", data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, json.loads(r.read().decode())


def test_http_non_utf8_body_is_400_not_a_reset():
    srv = _Srv(MCPHTTPApp(_StubBridge(), static_token="S"))
    try:
        bad = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"q":"\xb9\xab"}}'
        try:
            _raw_post(srv.port, bad)
            assert False, "expected 400"
        except urllib.error.HTTPError as e:
            assert e.code == 400
            assert json.loads(e.read().decode())["error"] == "expected a JSON-RPC message"
        status, reply = _raw_post(
            srv.port, json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}).encode())
        assert status == 200 and reply["id"] == 2
    finally:
        srv.stop()
