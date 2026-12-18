# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q                     # noqa: E402
from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp import http_server as hs         # noqa: E402
from vinc_mcp.bridge import Bridge             # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp    # noqa: E402
from vinc_mcp.hub_state import Store               # noqa: E402

ACCT_SEED = bytes((i * 11 + 5) & 0xFF for i in range(32))
BODY = b"{}"


class _StatsStore:

    def __init__(self, by_label: dict[str, list[tuple[str, int]]], docs: list[tuple[str, str]],
                 entities: list[dict] | None = None):
        self.by_label, self.docs, self.entities = by_label, docs, entities or []
        self.calls: list[str] = []

    def run(self, cypher: str, params=None):
        self.calls.append(cypher)
        if "_DocMeta" in cypher:
            return [{"owner": o, "doc_id": d} for o, d in self.docs]
        if "e.types AS ts" in cypher:
            return list(self.entities)
        if "-[r:" in cypher:
            return []
        label = cypher.split("(n:", 1)[1].split(")", 1)[0]
        return [{"owner": o, "c": c, "current": c} for o, c in self.by_label.get(label, [])]


def test_owner_stats_counts_every_owner_per_label():
    store = _StatsStore(
        {"Concept": [("user:a", 5), ("team:t", 2)], "Record": [("user:a", 3)],
         "Episode": [("user:a", 1)], "Decision": [("team:t", 4)],
         "Entity": [("user:a", 7)], "Bridge": [("", 1)]},
        docs=[("user:a", "d1"), ("user:a", "d2"), ("team:t", "d3")])
    out = q.owner_stats(store=store)

    assert out["executed"]
    a, t = out["owners"]["user:a"], out["owners"]["team:t"]
    assert (a["concepts"], a["records"], a["episodes"], a["decisions"]) == (5, 3, 1, 0)
    assert a["nodes"] == 9 and a["entities"] == 7 and a["docs"] == 2
    assert t["nodes"] == 6 and t["docs"] == 1
    assert out["owners"][""]["bridges"] == 1
    assert all("$o" not in cy and "owner_id =" not in cy for cy in store.calls)


def test_owner_stats_leaves_the_conventions_document_out():
    from api import graphmd

    conv = graphmd.LEGACY_CONVENTIONS_DOC_ID
    store = _StatsStore({}, docs=[("user:a", conv), ("user:a", "d1")])
    assert q.owner_stats(store=store)["owners"]["user:a"]["docs"] == 1


def test_owner_stats_reports_a_failed_read_instead_of_zero():
    class _Boom:
        def run(self, *_a, **_k):
            raise RuntimeError("disk gone")

    out = q.owner_stats(store=_Boom())
    assert not out["executed"] and "disk gone" in out["error"]
    assert "owners" not in out, "읽지 못한 것을 빈 목록으로 내면 데이터가 사라진 것처럼 보인다"


class _StatsBridge(Bridge):
    def __init__(self, reply: dict | None = None):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []
        self.reply = reply if reply is not None else {
            "kind": "owner.stats", "executed": True,
            "owners": {"user:a": {"nodes": 9, "docs": 2, "edges": 4, "starter": 1},
                       "team:t": {"nodes": 6, "docs": 1, "edges": 0}}}

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        self.calls.append((method, path))
        return self.reply


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _usage_assertion(seed=ACCT_SEED, raw=BODY, **over):
    now = int(time.time())
    body = {"typ": "usage", "iss": "account", "aud": "mcp", "sub": "operator",
            "iat": now, "exp": now + 120, "bh": _bh(raw), "jti": uuid.uuid4().hex}
    body.update(over)
    return ev.sign_assertion(seed, body)


_QCFG = {"free_limit": 2000, "exempt_owners": frozenset({"user:me"})}
T0 = 1_760_000_000.0


@pytest.fixture
def app():
    store = Store(":memory:")
    for _ in range(3):
        store.quota_check("user:a", limit=10, window_s=86400, lock_s=43200, now=T0 - 60)
    for _ in range(5):
        store.quota_check("user:old", limit=10, window_s=86400, lock_s=43200,
                          now=T0 - 2 * 86400)
    for _ in range(3):
        store.quota_check("user:locked", limit=2, window_s=3600, lock_s=86400 * 3,
                          now=T0 - 2 * 86400)
    return MCPHTTPApp(_StatsBridge(), static_token="t", store=store, quota_config=_QCFG,
                      account_public=ev.secret_to_public(ACCT_SEED))


def test_usage_merges_graph_counts_with_the_current_window(app):
    out = app.usage_request(_usage_assertion(), raw_body=BODY, now=T0)

    assert out["executed"] and out["kind"] == "usage.dump"
    assert app.bridge.calls == [("GET", "/owner-stats")]
    rows = {r["owner"]: r for r in out["owners"]}
    assert rows["user:a"]["graph"] == {"nodes": 9, "docs": 2, "edges": 4, "starter": 1}
    assert rows["team:t"]["graph"]["edges"] == 0
    assert rows["user:a"]["calls"]["count"] == 3
    assert rows["user:a"]["calls"]["window_start"] is not None
    assert rows["user:old"]["calls"]["count"] == 0
    assert rows["user:old"]["calls"]["window_start"] is None
    assert rows["user:locked"]["calls"]["count"] == 2
    assert rows["user:locked"]["calls"]["locked_until"].endswith("Z")
    assert rows["team:t"]["calls"] == {"count": 0, "window_start": None, "locked_until": None}
    assert rows["user:old"]["graph"] == {}
    q_ = out["quota"]
    assert (q_["free_limit"], q_["team_limit"], q_["window_s"]) == (2000, None, 86400.0)
    assert q_["exempt_owners"] == ["user:me"]
    assert out["generated_at"].endswith("Z")
    assert set(rows["user:a"]) == {"owner", "graph", "calls"}


@pytest.mark.parametrize("assertion", [
    lambda: _usage_assertion(seed=bytes(32)),
    lambda: _usage_assertion(iat=1, exp=2),
    lambda: _usage_assertion(typ="purge"),
    lambda: _usage_assertion(typ="proxy"),
    lambda: _usage_assertion(iss="mcp"),
    lambda: _usage_assertion(bh=""),
    lambda: _usage_assertion(jti=""),
    lambda: _usage_assertion(raw=b'{"x":1}'),
])
def test_usage_refuses_anything_but_a_fresh_signed_usage_request(app, assertion):
    with pytest.raises(PermissionError):
        app.usage_request(assertion(), raw_body=BODY, now=T0)
    assert app.bridge.calls == [], "거부된 요청은 사이드카에 닿으면 안 된다"


def test_a_captured_usage_assertion_cannot_be_replayed(app):
    a = _usage_assertion()
    app.usage_request(a, raw_body=BODY, now=T0)
    with pytest.raises(PermissionError):
        app.usage_request(a, raw_body=BODY, now=T0)
    assert len(app.bridge.calls) == 1


def test_usage_disabled_without_account_public():
    app = MCPHTTPApp(_StatsBridge(), static_token="t")
    with pytest.raises(PermissionError):
        app.usage_request(_usage_assertion(), raw_body=BODY)


def test_an_unreadable_graph_is_an_error_not_zero_nodes():
    app = MCPHTTPApp(_StatsBridge({"executed": False, "error": "no reachable store"}),
                     static_token="t", account_public=ev.secret_to_public(ACCT_SEED))
    with pytest.raises(RuntimeError, match="no reachable store"):
        app.usage_request(_usage_assertion(), raw_body=BODY)


def test_the_web_proxy_cannot_reach_the_all_owner_counts():
    assert all(path != "/owner-stats" for _m, path in hs._PROXY_OPS.values())


def _post(port: int, assertion: str | None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if assertion is not None:
        headers["X-Vinc-Assertion"] = assertion
    conn.request("POST", "/internal/usage", body=BODY, headers=headers)
    resp = conn.getresponse()
    return resp.status, json.loads(resp.read() or b"{}")


def test_http_route_answers_only_a_signed_request(app):
    httpd = hs.make_server(app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        assert _post(port, None)[0] == 401
        assert _post(port, _usage_assertion(typ="purge"))[0] == 401
        assert app.bridge.calls == []
        status, body = _post(port, _usage_assertion())
        assert status == 200 and body["kind"] == "usage.dump"
        assert {r["owner"] for r in body["owners"]} >= {"user:a", "team:t"}
    finally:
        httpd.shutdown()


@pytest.fixture
def mirror_store(tmp_path, monkeypatch):
    from store.embedded_backend import import_driver
    if import_driver()[0] is None:
        pytest.fail("the embedded driver is required")
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path / "q"))
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    st = open_store(cfg)
    st.provision(dim=cfg.embedding_dim)
    for cy in ("CREATE (:_DocMeta {doc_id:'d1', owner_id:'user:a', origin:''})",
               "CREATE (:_DocMeta {doc_id:'t1', owner_id:'user:b', origin:'vinc:topic-description'})",
               "CREATE (:Concept {concept_id:'concept:doc.d1', owner_id:'user:a'})",
               "CREATE (:Concept {concept_id:'concept:doc.t1', owner_id:'user:b', domain:'m'})",
               "CREATE (:Concept {concept_id:'concept:c1', owner_id:'user:a'})",
               "CREATE (:Concept {concept_id:'concept:c2', owner_id:'user:b', domain:'m'})"):
        st.run(cy)
    yield st, cfg
    close = getattr(st, "close", None)
    if close:
        close()


def test_usage_dump_leaves_document_and_topic_mirrors_out_of_concepts(mirror_store):
    st, cfg = mirror_store
    bridge = _StatsBridge(q.owner_stats(store=st, cfg=cfg))
    app_ = MCPHTTPApp(bridge, static_token="t", store=Store(":memory:"), quota_config=_QCFG,
                      account_public=ev.secret_to_public(ACCT_SEED))
    out = app_.usage_request(_usage_assertion(), raw_body=BODY, now=T0)
    rows = {r["owner"]: r["graph"] for r in out["owners"]}
    doc, topic = rows["user:a"], rows["user:b"]
    assert (doc["concepts"], doc["nodes"], doc["docs"], doc["doc_mirrors"]) == (1, 1, 1, 1)
    assert (topic["concepts"], topic["nodes"], topic["docs"], topic["doc_mirrors"]) == (1, 1, 1, 1)


def test_owner_stats_and_usage_report_entity_types_with_five_space_threshold(monkeypatch):
    from api import space_templates
    patched = dict(space_templates.TEMPLATES)
    patched["shared_test"] = {
        "id": "shared_test", "draft": False,
        "types": [{"id": "concept:type.supplier", "type": "concept", "props": {"starter": True}}],
    }
    monkeypatch.setattr(space_templates, "TEMPLATES", patched)
    entities = [
        {"owner": "user:1", "t": "entity", "ts": ["entity"]},
        {"owner": "user:1", "t": "supplier", "ts": ["supplier"]},
        {"owner": "user:1", "t": "SecretWidget", "ts": ["SecretWidget"]},
        {"owner": "user:2", "t": "SecretWidget", "ts": ["SecretWidget"]},
        {"owner": "user:3", "t": "SecretWidget", "ts": ["SecretWidget"]},
        {"owner": "user:4", "t": "SecretWidget", "ts": ["SecretWidget"]},
        {"owner": "user:1", "t": "Customer", "ts": ["Customer"]},
        {"owner": "user:2", "t": "customer", "ts": ["customer"]},
        {"owner": "user:3", "t": "Customer", "ts": ["Customer"]},
        {"owner": "user:4", "t": "Customer", "ts": ["Customer"]},
        {"owner": "team:5", "t": "Customer", "ts": ["Customer"]},
        {"owner": "user:1", "t": "owner", "ts": ["owner"]},
        {"owner": "user:2", "t": "owner", "ts": ["owner"]},
        {"owner": "user:3", "t": "owner", "ts": ["owner"]},
        {"owner": "user:4", "t": "owner", "ts": ["owner"]},
        {"owner": "team:5", "t": "owner", "ts": ["owner"]},
        {"owner": "user:1", "t": "", "ts": []},
    ]
    store = _StatsStore({}, docs=[], entities=entities)
    stats = q.owner_stats(store=store)
    assert stats["executed"]
    assert stats["entities_by_type"] == {"customer": 5, "entity": 1, "other": 10, "supplier": 1}
    assert "secretwidget" not in stats["entities_by_type"]
    assert "owner" not in stats["entities_by_type"]

    bridge = _StatsBridge(stats)
    app_ = MCPHTTPApp(bridge, static_token="t", store=Store(":memory:"), quota_config=_QCFG,
                      account_public=ev.secret_to_public(ACCT_SEED))
    dump = app_.usage_request(_usage_assertion(), raw_body=BODY, now=T0)
    assert dump["entities_by_type"] == {"customer": 5, "entity": 1, "other": 10, "supplier": 1}
