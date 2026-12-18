# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import entitlement                     # noqa: E402
from vinc_mcp import community_tools, tools           # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        if path == "/roles":
            return {"executed": True, "roles": [], "next_offset": None}
        return {"executed": False, "echo": path}


READ_TOOLS = sorted(t["name"] for t in tools.TOOLS
                    if tools.tool_tier(t["name"]) == "viewer")
WRITE_TOOLS = sorted(t["name"] for t in tools.TOOLS
                     if tools.tool_tier(t["name"]) != "viewer")


def test_registry_split_is_total():
    assert set(READ_TOOLS) | set(WRITE_TOOLS) == {t["name"] for t in tools.TOOLS}
    assert set(READ_TOOLS) & set(WRITE_TOOLS) == set()
    assert READ_TOOLS and WRITE_TOOLS


def _min_args(name: str) -> dict:
    sch = next(t for t in tools.TOOLS if t["name"] == name)["inputSchema"]
    out: dict = {}
    if name in community_tools.READ_TOOLS:
        out["space"] = "community:0198c0de-1111-7222-8333-444455556666"
        for req in sch.get("required", []):
            out[req] = {"integer": 1, "object": {}}.get(sch["properties"][req].get("type"),
                                                       "0198c0de-2222-7222-8333-444455556666")
        return out
    if name == "vinc_edges":
        out["node"] = "concept:x"
    if name == "vinc_topic_nodes":
        out["topic"] = "x"
    if name == "vinc_decide_paths":
        return {"paths": ["vinc:api/sync.py"]}
    for req in sch.get("required", []):
        p = (sch.get("properties") or {}).get(req) or {}
        typ = p.get("type")
        out[req] = {"integer": 1, "number": 1.0, "array": [],
                    "object": {}, "boolean": True}.get(typ, "x")
    return out


def _vk(raw, team=None):
    return ({"owner": "user:ro", "plan": "free", "scope": "read"}
            if raw == "vinc_ro_key" else
            {"owner": "user:full", "plan": "free", "scope": "full"}
            if raw == "vinc_sk_key" else None)


class _Srv:
    def __init__(self, app):
        self.httpd = make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        self.t = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.t.start()

    def post(self, path, obj, token):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(obj).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {token}"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    def stop(self):
        self.httpd.shutdown()


def _call(srv, name, token):
    return srv.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name,
                                        "arguments": _min_args(name)}}, token)


def _is_ro_refusal(reply: dict) -> bool:
    parts = ((reply.get("result") or {}).get("content")) or []
    text = " ".join(str(p.get("text") or "") for p in parts)
    return bool((reply.get("result") or {}).get("isError")) \
        and "read-only" in text


@pytest.fixture()
def srv():
    bridge = _StubBridge()
    s = _Srv(MCPHTTPApp(bridge, verify_key=_vk,
        verify_community=lambda subject, space: {"owner": space, "visibility": "public", "role": "reader"},
        community_read=lambda *args, **kwargs: {"executed": True, "read": True}))
    s.bridge = bridge
    yield s
    s.stop()


def test_readonly_key_denies_every_write_tool_before_the_bridge(srv):
    for name in WRITE_TOOLS:
        status, reply = _call(srv, name, "vinc_ro_key")
        assert status == 200
        assert _is_ro_refusal(reply), f"{name}: 읽기 전용 키가 거부되지 않았다"
    assert srv.bridge.calls == [], "거부된 쓰기가 브리지에 닿았다"


def test_readonly_key_serves_every_read_tool(srv, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    for name in READ_TOOLS:
        status, reply = _call(srv, name, "vinc_ro_key")
        assert status == 200
        assert not (reply.get("result") or {}).get("isError"), \
            f"{name}: 읽기 전용 키로 실패했다: {reply}"
    assert srv.bridge.calls, "읽기 순회가 브리지에 한 번도 닿지 않았다"


def test_full_key_regression_no_tool_is_refused(srv):
    for name in READ_TOOLS + WRITE_TOOLS:
        status, reply = _call(srv, name, "vinc_sk_key")
        assert status == 200
        assert not _is_ro_refusal(reply), f"{name}: 전권 키가 거부됐다"


def test_readonly_key_can_read_prompts(srv):
    status, reply = srv.post("/mcp", {"jsonrpc": "2.0", "id": 1,
                                      "method": "prompts/list"}, "vinc_ro_key")
    assert status == 200
    assert "error" not in reply


def test_sync_push_is_gated_but_pull_is_not(srv):
    st_push, body = srv.post("/sync/push", {"bundle": {}}, "vinc_ro_key")
    assert st_push == 403 and "read-only" in body["error"]
    st_docs, body2 = srv.post("/sync/docs-push", {"payload": {}}, "vinc_ro_key")
    assert st_docs == 403 and "read-only" in body2["error"]
    st_pull, _ = srv.post("/sync/pull", {"since": 0}, "vinc_ro_key")
    assert st_pull == 200
    st_full, _ = srv.post("/sync/push", {"bundle": {}}, "vinc_sk_key")
    assert st_full == 200


def test_resolve_auth_scope_missing_falls_to_read():
    app = MCPHTTPApp(_StubBridge(),
                     verify_key=lambda raw, team=None: {"owner": "user:u1",
                                                        "plan": "free"})
    assert app.resolve_auth("Bearer vinc_sk_x")["scope"] == "read"


def test_resolve_auth_accepts_ro_prefix():
    seen = {}

    def vk(raw, team=None):
        seen["raw"] = raw
        return {"owner": "user:u1", "plan": "free", "scope": "read"}

    app = MCPHTTPApp(_StubBridge(), verify_key=vk)
    got = app.resolve_auth("Bearer vinc_ro_abc")
    assert got["ok"] and got["scope"] == "read" and seen["raw"] == "vinc_ro_abc"


def test_resolve_auth_static_and_oauthless_scope():
    app = MCPHTTPApp(_StubBridge(), static_token="S")
    assert app.resolve_auth("Bearer S")["scope"] == "full"
    assert app.resolve_auth("Bearer nope")["scope"] is None


def test_normalize_scope_full_exact_match_only():
    assert entitlement.normalize_scope("full", "vinc_ro_x") == "full"
    assert entitlement.normalize_scope("read", "vinc_sk_x") == "read"


def test_normalize_scope_absent_is_full_only_for_legacy_sk_prefix():
    assert entitlement.normalize_scope(None, "vinc_sk_x") == "full"
    assert entitlement.normalize_scope(None, "vinc_ro_x") == "read"


def test_normalize_scope_unknown_degrades_to_read_but_warns(caplog):
    with caplog.at_level(logging.WARNING, logger="vinc.mcp.entitlement"):
        assert entitlement.normalize_scope("write-plus", "vinc_sk_x") == "read"
    assert any("write-plus" in r.getMessage() for r in caplog.records), \
        "미지 스코프 강등이 조용하면 안 된다"


class _Resp:
    def __init__(self, body):
        self._b = body

    def read(self):
        return json.dumps(self._b).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _with_account(monkeypatch, responder):
    monkeypatch.setattr(entitlement.account_link, "hub_seed", lambda: b"\x01" * 32)
    monkeypatch.setattr(entitlement.hubhttp, "urlopen",
                        lambda req, timeout=None: responder(req))
    entitlement._cache.clear()


def test_verify_key_carries_scope_from_account(monkeypatch):
    _with_account(monkeypatch,
                  lambda req: _Resp({"sub": "u1", "plan": "free", "scope": "read"}))
    try:
        got = entitlement.verify_key("vinc_ro_k")
        assert got == {"owner": "user:u1", "plan": "free", "scope": "read"}
    finally:
        entitlement._cache.clear()


def test_verify_key_legacy_account_without_scope(monkeypatch):
    _with_account(monkeypatch, lambda req: _Resp({"sub": "u1", "plan": "free"}))
    try:
        assert entitlement.verify_key("vinc_sk_k")["scope"] == "full"
        entitlement._cache.clear()
        assert entitlement.verify_key("vinc_ro_k")["scope"] == "read"
    finally:
        entitlement._cache.clear()


def test_verify_key_cache_keeps_scope(monkeypatch):
    hits = {"n": 0}

    def responder(req):
        hits["n"] += 1
        return _Resp({"sub": "u1", "plan": "free", "scope": "read"})

    _with_account(monkeypatch, responder)
    try:
        first = entitlement.verify_key("vinc_ro_k")
        second = entitlement.verify_key("vinc_ro_k")
        assert hits["n"] == 1, "두 번째 호출은 캐시여야 한다"
        assert second == first and second["scope"] == "read"
    finally:
        entitlement._cache.clear()


def test_verify_key_team_answer_carries_scope(monkeypatch):
    _with_account(monkeypatch,
                  lambda req: _Resp({"sub": "u1", "plan": "team", "scope": "read",
                                     "graph_owner": "team:t1", "role": "editor", "key_space": "t1"}))
    try:
        got = entitlement.verify_key("vinc_ro_k", "t1")
        assert got["owner"] == "team:t1" and got["scope"] == "read"
    finally:
        entitlement._cache.clear()


def _team_answer(key_space):
    body = {"sub": "u1", "plan": "team", "scope": "full", "graph_owner": "team:t1", "role": "admin"}
    if key_space != "absent":
        body["key_space"] = key_space
    return body


@pytest.mark.parametrize("key_space", ["absent", None, "personal", "t1"])
def test_team_question_accepts_its_own_team_key_and_a_personal_key(monkeypatch, key_space):
    _with_account(monkeypatch, lambda req: _Resp(_team_answer(key_space)))
    try:
        got = entitlement.verify_key("vinc_sk_fixture", "t1")
        assert got["owner"] == "team:t1" and got["role"] == "admin"
    finally:
        entitlement._cache.clear()


def test_team_question_refuses_a_key_bound_to_another_team(monkeypatch):
    _with_account(monkeypatch, lambda req: _Resp(_team_answer("t2")))
    with pytest.raises(entitlement.VerificationUnavailable):
        entitlement.verify_key("vinc_sk_fixture", "t1")
    assert not entitlement._cache


@pytest.mark.parametrize("key_space", ["absent", "personal"])
def test_personal_question_accepts_a_personal_key(monkeypatch, key_space):
    body = {"sub": "u1", "plan": "free", "scope": "full"}
    if key_space != "absent":
        body["key_space"] = key_space
    _with_account(monkeypatch, lambda req: _Resp(body))
    try:
        assert entitlement.verify_key("vinc_sk_fixture")["owner"] == "user:u1"
    finally:
        entitlement._cache.clear()


def test_team_credential_never_resolves_as_personal(monkeypatch):
    _with_account(monkeypatch, lambda req: _Resp({"sub":"u1", "plan":"free", "scope":"full", "key_space":"t1"}))
    with pytest.raises(entitlement.VerificationUnavailable):
        entitlement.verify_key("vinc_sk_fixture")
    assert not entitlement._cache


def test_sync_pull_all_flag_reaches_the_sidecar():
    bridge = _StubBridge()
    s = _Srv(MCPHTTPApp(bridge, verify_key=_vk))
    try:
        s.post("/sync/pull", {"since": 0, "all": True}, "vinc_sk_key")
        s.post("/sync/docs-pull", {"since": 0, "all": True}, "vinc_sk_key")
        s.post("/sync/pull", {"since": 0}, "vinc_sk_key")
    finally:
        s.stop()
    got = [(path, (params or {}).get("all")) for _, path, params, _ in bridge.calls]
    assert got == [("/sync/pull-delta", "1"), ("/sync/docs-export", "1"),
                   ("/sync/pull-delta", None)]
