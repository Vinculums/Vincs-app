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

ACCT_SEED = bytes((i * 13 + 7) & 0xFF for i in range(32))
BODY = b"{}"
SECRET_WORDS = ("mcp__claude_ai_Gmail__send_message", "Agent", "never merge", "gmail")
ROLE_PROPS = json.dumps({"disallowed_tools": ["mcp__claude_ai_Gmail__send_message", "Agent"],
                         "tool_servers": {"gmail": "mail"}, "mission": "never merge"},
                        sort_keys=True)
CLEARED = json.dumps({"disallowed_tools": None, "tool_servers": {}}, sort_keys=True)
EMPTY = json.dumps({"disallowed_tools": [], "x": 1}, sort_keys=True)
NESTED_CASES = (
    ("team:nested-only", json.dumps({"sources": {"x": {"disallowed_tools": ["Agent"]}}}), (0, 1)),
    ("team:top-full-nested-empty",
     json.dumps({"disallowed_tools": ["Agent"], "sources": {"x": {"disallowed_tools": []}}}), (1, 0)),
    ("team:top-empty-nested-full",
     json.dumps({"disallowed_tools": [], "sources": {"x": {"disallowed_tools": ["Agent"]}}}), (0, 1)),
    ("team:compact-empty", json.dumps({"disallowed_tools": []}, separators=(",", ":")), (0, 0)),
)


class _Bridge(Bridge):
    def __init__(self, reply: dict):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.reply, self.calls = reply, []

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        self.calls.append((method, path))
        return self.reply


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _assertion(seed=ACCT_SEED, raw=BODY, **over):
    now = int(time.time())
    body = {"typ": "usage", "iss": "account", "aud": "mcp", "sub": "operator",
            "iat": now, "exp": now + 120, "bh": _bh(raw), "jti": uuid.uuid4().hex}
    body.update(over)
    return ev.sign_assertion(seed, body)


@pytest.fixture(scope="module")
def stats(tmp_path_factory):
    import os
    from store.embedded_backend import import_driver
    if import_driver()[0] is None:
        pytest.fail("the embedded driver is required")
    tmp = tmp_path_factory.mktemp("retired-keys")
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL", "VINC_QPLAN_DIR")
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update(MEMORY_STORE_BACKEND="embedded", MEMORY_DATA_DIR=str(tmp / "s"),
                      MEMORY_EMBEDDING_MODEL="local-en", VINC_QPLAN_DIR=str(tmp / "q"))
    try:
        from store.backend import open_store
        from store.config import load_config
        cfg = load_config()
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        for cid, owner, props in (("concept:r1", "team:a", ROLE_PROPS),
                                  ("concept:r2", "team:a", ROLE_PROPS),
                                  ("concept:r3", "team:b", CLEARED),
                                  ("concept:r4", "team:b", EMPTY),
                                  ("concept:r5", "user:c", ROLE_PROPS),
                                  *(("concept:n", o, p) for o, p, _e in NESTED_CASES)):
            st.run("CREATE (:Concept {concept_id:$c, owner_id:$o, props:$p})",
                   {"c": f"{owner}\x1f{cid}", "o": owner, "p": props})
        out = q.owner_stats(store=st, cfg=cfg, today="2026-12-03")
        close = getattr(st, "close", None)
        if close:
            close()
        yield out
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _app(stats):
    return MCPHTTPApp(_Bridge(stats), static_token="t",
                      account_public=ev.secret_to_public(ACCT_SEED))


def test_counts_stored_keys_per_space_and_skips_cleared_values(stats):
    assert stats["executed"], stats
    owners = stats["owners"]
    assert (owners["team:a"]["disallowed_tools"], owners["team:a"]["tool_servers"]) == (2, 2)
    assert (owners["team:b"]["disallowed_tools"], owners["team:b"]["tool_servers"]) == (0, 0)
    assert owners["user:c"]["disallowed_tools"] == 1


@pytest.mark.parametrize("owner,_props,expected", NESTED_CASES)
def test_top_level_and_nested_copies_are_counted_apart(stats, owner, _props, expected):
    row = stats["owners"][owner]
    assert (row["disallowed_tools"], row["nested_disallowed_tools"]) == expected
    assert (row["tool_servers"], row["nested_tool_servers"]) == (0, 0)


def test_operator_gets_per_space_counts_and_no_content(stats):
    app = _app(stats)
    out = app.retired_tool_keys_request(_assertion(), raw_body=BODY)
    zero = {"nested_disallowed_tools": 0, "nested_tool_servers": 0}
    assert [r for r in out["spaces"] if r["space"] in ("team:a", "user:c")] == [
        {"space": "team:a", "disallowed_tools": 2, "tool_servers": 2, **zero},
        {"space": "user:c", "disallowed_tools": 1, "tool_servers": 1, **zero}]
    assert "team:compact-empty" not in {r["space"] for r in out["spaces"]}
    assert out["total"] == {"disallowed_tools": 4, "tool_servers": 3,
                            "nested_disallowed_tools": 2, "nested_tool_servers": 0}
    text = json.dumps(out)
    assert not any(w in text for w in SECRET_WORDS)


@pytest.mark.parametrize("assertion", [
    lambda: _assertion(seed=bytes(32)),
    lambda: _assertion(iat=1, exp=2),
    lambda: _assertion(typ="purge"),
    lambda: _assertion(typ="proxy"),
    lambda: _assertion(iss="mcp"),
    lambda: _assertion(bh=""),
    lambda: _assertion(raw=b'{"x":1}'),
    lambda: "",
])
def test_non_operator_is_refused_before_the_graph_is_read(stats, assertion):
    app = _app(stats)
    with pytest.raises(PermissionError):
        app.retired_tool_keys_request(assertion(), raw_body=BODY)
    assert app.bridge.calls == []


def test_refused_without_account_public(stats):
    app = MCPHTTPApp(_Bridge(stats), static_token="t")
    with pytest.raises(PermissionError):
        app.retired_tool_keys_request(_assertion(), raw_body=BODY)
    assert app.bridge.calls == []


def test_an_unreadable_graph_is_an_error_not_zero(stats):
    app = MCPHTTPApp(_Bridge({"executed": False, "error": "no reachable store"}),
                     static_token="t", account_public=ev.secret_to_public(ACCT_SEED))
    with pytest.raises(RuntimeError, match="no reachable store"):
        app.retired_tool_keys_request(_assertion(), raw_body=BODY)


def _post(port, headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/internal/retired-tool-keys", body=BODY,
                 headers={"Content-Type": "application/json", **headers})
    resp = conn.getresponse()
    return resp.status, resp.read().decode()


def test_http_route_refuses_bearer_and_unsigned_callers_without_leaking(stats):
    app = _app(stats)
    httpd = hs.make_server(app, "127.0.0.1", 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]
    try:
        for headers in ({}, {"Authorization": "Bearer t"},
                        {"X-Vinc-Assertion": _assertion(typ="purge")},
                        {"Authorization": "Bearer t", "X-Vinc-Assertion": "x"}):
            status, text = _post(port, headers)
            assert status == 401, (headers, status)
            assert "team:a" not in text and not any(w in text for w in SECRET_WORDS)
        assert app.bridge.calls == []
        status, text = _post(port, {"X-Vinc-Assertion": _assertion()})
        assert status == 200 and json.loads(text)["kind"] == "retired_tool_keys.count"
    finally:
        httpd.shutdown()


def test_the_web_proxy_cannot_reach_the_count():
    assert all("retired" not in (path or "") and path != "/owner-stats"
               for _m, path in hs._PROXY_OPS.values())
