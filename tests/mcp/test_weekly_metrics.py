from __future__ import annotations

import base64
import datetime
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

from vinc_mcp import edverify as ev  # noqa: E402
from vinc_mcp import http_server as hs  # noqa: E402
from vinc_mcp import hub_state  # noqa: E402
from vinc_mcp import weekly_metrics  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp  # noqa: E402

ACCT_SEED = bytes((i * 19 + 3) & 0xFF for i in range(32))


class _Bridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        return {"executed": True}


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _assertion(raw: bytes = b"{}", *, seed=ACCT_SEED, **over) -> str:
    now = int(time.time())
    body = {
        "typ": "usage",
        "iss": "account",
        "aud": "mcp",
        "sub": "operator",
        "iat": now,
        "exp": now + 120,
        "bh": _bh(raw),
        "jti": uuid.uuid4().hex,
    }
    body.update(over)
    return ev.sign_assertion(seed, body)


def _ts(day: str, hour: int = 12) -> float:
    return datetime.datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp()


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _walk_strings(v)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)


def test_weekly_metrics_excludes_exempt_and_computes_median_total_and_mau(tmp_path):
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    try:
        app = MCPHTTPApp(
            _Bridge(),
            static_token="t",
            account_public=ev.secret_to_public(ACCT_SEED),
            store=store,
            quota_config={"free_limit": 300, "exempt_owners": ["team:vinculums-internal", "user:alice-internal"]},
        )

        app.record_activity("team:vinculums-internal", "user:alice-internal", "vinc_search",
                            {"executed": True, "rows": []}, now=_ts("2026-12-01"))
        app.record_activity("user:alice-internal", "user:alice-internal", "vinc_brief",
                            {"executed": True}, now=_ts("2026-12-02"))

        for _ in range(5):
            app.record_activity("team:acme-corp", "user:bob@acme.com", "vinc_search",
                                {"executed": True, "rows": []}, now=_ts("2026-12-01"))
        app.record_activity("team:acme-corp", "user:carol@acme.com", "vinc_doc_get",
                            {"executed": True, "verified": True}, now=_ts("2026-12-02"))
        app.record_activity("team:acme-corp", "user:carol@acme.com", "vinc_doc_get",
                            {"executed": True, "verified": False}, now=_ts("2026-12-02"))
        app.record_activity("team:acme-corp", "user:carol@acme.com", "vinc_search",
                            {"executed": True, "search_error": "fts_failed"}, now=_ts("2026-12-02"))

        app.record_activity("user:dave-solo", "user:dave-solo", "vinc_brief",
                            {"executed": True}, now=_ts("2026-12-03"))
        app.record_activity("user:dave-solo", "user:dave-solo", "vinc_decide_paths",
                            {"executed": True}, now=_ts("2026-12-04"))

        app.record_activity("user:erin-write-only", "user:erin-write-only", "vinc_ingest",
                            {"executed": True}, now=_ts("2026-12-05"))

        app.record_activity("user:frank-prior-month", "user:frank-prior-month", "vinc_search",
                            {"executed": True}, now=_ts("2026-11-15"))
        app.record_activity("user:grace-too-old", "user:grace-too-old", "vinc_search",
                            {"executed": True}, now=_ts("2026-11-01"))

        raw = json.dumps({"week": "2026-W49"}).encode("utf-8")
        out = app.weekly_metrics_request(_assertion(raw), raw_body=raw, now=_ts("2026-12-08"))

        assert out["kind"] == "weekly_metrics.aggregate"
        assert out["executed"] is True
        assert out["week"] == {"iso_week": "2026-W49", "start": "2026-11-30", "end": "2026-12-06"}
        assert out["mau_window"] == {"start": "2026-11-07", "end": "2026-12-06"}
        assert out["active_external_spaces"] == 3
        assert out["verified_queries"] == {
            "total": 8,
            "median_per_active_external_space": 2.0,
        }
        assert out["mau"] == 5

        dumped = json.dumps(out)
        for forbidden in (
            "acme", "bob", "carol", "dave", "erin", "frank", "grace", "alice",
            "vinculums", "user:", "team:", "@",
            hub_state.owner_tag("team:acme-corp"),
            hub_state.owner_tag("user:dave-solo"),
        ):
            assert forbidden not in dumped, f"leaked {forbidden!r} in {dumped}"
        for s in _walk_strings(out):
            assert "@" not in s
    finally:
        store.close()


def test_weekly_metrics_defaults_to_last_closed_week_and_handles_empty_store(tmp_path):
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    try:
        app = MCPHTTPApp(
            _Bridge(),
            static_token="t",
            account_public=ev.secret_to_public(ACCT_SEED),
            store=store,
        )
        out = app.weekly_metrics_request(_assertion(b"{}"), raw_body=b"{}", now=_ts("2026-12-09"))
        assert out["week"] == {"iso_week": "2026-W49", "start": "2026-11-30", "end": "2026-12-06"}
        assert out["active_external_spaces"] == 0
        assert out["verified_queries"] == {"total": 0, "median_per_active_external_space": 0.0}
        assert out["mau"] == 0
    finally:
        store.close()


def test_weekly_metrics_validates_week_arguments_and_http_auth(tmp_path):
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    app = MCPHTTPApp(
        _Bridge(),
        static_token="t",
        account_public=ev.secret_to_public(ACCT_SEED),
        store=store,
    )
    httpd = hs.make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]

        def post(raw: bytes, assertion: str | None) -> tuple[int, dict]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                headers = {"Content-Type": "application/json"}
                if assertion is not None:
                    headers["X-Vinc-Assertion"] = assertion
                conn.request("POST", "/internal/weekly-metrics", body=raw, headers=headers)
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read() or b"{}")
            finally:
                conn.close()

        status, body = post(b"{}", None)
        assert status == 401 and body == {"error": "unauthorized"}

        bad_body = json.dumps({"week_start": "2026-12-01"}).encode("utf-8")
        status, body = post(bad_body, _assertion(bad_body))
        assert status == 400 and "Monday" in body["error"]

        both = json.dumps({"week": "2026-W49", "week_start": "2026-11-30"}).encode("utf-8")
        status, body = post(both, _assertion(both))
        assert status == 400 and "not both" in body["error"]

        good = json.dumps({"week_start": "2026-11-30"}).encode("utf-8")
        status, body = post(good, _assertion(good))
        assert status == 200 and body["kind"] == "weekly_metrics.aggregate"
        assert body["week"]["iso_week"] == "2026-W49"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        store.close()


def test_weekly_metrics_purge_owner_removes_activity_and_snapshot_persists(tmp_path):
    snap = tmp_path / "snap.db"
    db1 = tmp_path / "work1.db"
    store = hub_state.Store(str(db1), snapshot=str(snap))
    t0 = _ts("2026-12-02")
    store.record_activity(hub_state.owner_tag("user:keep"), hub_state.owner_tag("user:keep"),
                          verified_query=True, now=t0)
    store.record_activity(hub_state.owner_tag("user:gone"), hub_state.owner_tag("user:gone"),
                          verified_query=True, now=t0)
    purged = store.purge_owner("user:gone")
    assert purged["weekly_activity"] == 1
    store.close()

    db2 = tmp_path / "work2.db"
    restored = hub_state.Store(str(db2), snapshot=str(snap))
    try:
        out = weekly_metrics.aggregate(restored, week="2026-W49", now=_ts("2026-12-08"))
        assert out["active_external_spaces"] == 1
        assert out["verified_queries"]["total"] == 1
        assert out["mau"] == 1
    finally:
        restored.close()


def test_weekly_metrics_disabled_when_account_public_missing(tmp_path):
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    app = MCPHTTPApp(_Bridge(), static_token="t", store=store)
    httpd = hs.make_server(app, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
        try:
            conn.request("POST", "/internal/weekly-metrics", body=b"{}",
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            assert resp.status == 503
        finally:
            conn.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        store.close()


def test_is_verified_query_rules():
    assert weekly_metrics.is_verified_query("vinc_search", {"executed": True})
    assert not weekly_metrics.is_verified_query("vinc_search", {"executed": False})
    assert not weekly_metrics.is_verified_query("vinc_search", {"executed": True, "isError": True})
    assert not weekly_metrics.is_verified_query("vinc_search", {"executed": True, "search_error": "boom"})
    assert not weekly_metrics.is_verified_query("vinc_search", {"executed": True, "partial": True})
    assert not weekly_metrics.is_verified_query("vinc_brief", {"executed": True, "unreadable": ["n1"]})
    assert not weekly_metrics.is_verified_query("vinc_brief", {"executed": True, "node_error": "failed"})
    assert not weekly_metrics.is_verified_query("vinc_brief", {"executed": True, "temporal_error": "failed"})
    assert not weekly_metrics.is_verified_query("search", {"results": [], "diagnostics": {"search_error": "fts"}})
    assert weekly_metrics.is_verified_query("vinc_doc_get", {"executed": True, "verified": True})
    assert not weekly_metrics.is_verified_query("vinc_doc_get", {"executed": True, "verified": False})
    assert not weekly_metrics.is_verified_query("vinc_doc_get", {"executed": True})
    assert weekly_metrics.is_verified_query("doc", {"executed": True, "verified": True})
    assert not weekly_metrics.is_verified_query("doc", {"executed": True, "verified": False})
    assert weekly_metrics.is_verified_query("fetch", {"metadata": {"verified": True}})
    assert not weekly_metrics.is_verified_query("fetch", {"metadata": {"verified": False}})
    assert not weekly_metrics.is_verified_query("vinc_ingest", {"executed": True})
    assert weekly_metrics.is_verified_query("brief", {"executed": True})


def test_projector_exempt_actors_case_folding_and_proxy_doc_op(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "1")
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    try:
        class _DocBridge(_Bridge):
            def request(self, method, path, params=None, body=None, timeout=60, **_kw):
                if path == "/doc":
                    return {"kind": "doc.get", "executed": True, "verified": True}
                return {"executed": True}

        team_lower = "team:11111111-1111-1111-1111-1111111111aa"
        team_upper = "team:11111111-1111-1111-1111-1111111111AA"
        ext_team_lo = "team:22222222-2222-2222-2222-2222222222bb"
        ext_team_hi = "team:22222222-2222-2222-2222-2222222222BB"
        comm = "community:33333333-3333-3333-3333-3333333333cc"

        app = MCPHTTPApp(
            _DocBridge(),
            static_token="t",
            account_public=ev.secret_to_public(ACCT_SEED),
            store=store,
            quota_config={"free_limit": 300, "exempt_owners": [team_lower, "user:alice-internal"]},
        )

        proj_raw = json.dumps({"id": "community.33333333-3333-3333-3333-3333333333cc.agent.x",
                               "text": "hi"}).encode("utf-8")
        proj_a = _assertion(proj_raw, typ="proxy-community", sub="account:community-projector",
                            op="doc-put", graph_owner=comm, role="projector", visibility="public")
        app.graph_owner_request(proj_a, json.loads(proj_raw), raw_body=proj_raw)

        app.record_activity(comm, "user:alice-internal", "vinc_search", {"executed": True})

        exempt_raw = b"{}"
        exempt_a = _assertion(exempt_raw, typ="proxy-team", sub="u-ext", op="search",
                              graph_owner=team_upper, role="viewer")
        app.graph_owner_request(exempt_a, {}, raw_body=exempt_raw)

        doc_raw = json.dumps({"id": "d1"}).encode("utf-8")
        a1 = _assertion(doc_raw, typ="proxy-team", sub="u-real", op="doc",
                        graph_owner=ext_team_lo, role="viewer")
        app.graph_owner_request(a1, {"id": "d1"}, raw_body=doc_raw)
        a2 = _assertion(b"{}", typ="proxy-team", sub="u-real", op="search",
                        graph_owner=ext_team_hi, role="viewer")
        app.graph_owner_request(a2, {}, raw_body=b"{}")

        today = datetime.date.fromisoformat(weekly_metrics.utc_day())
        monday = today - datetime.timedelta(days=today.weekday())
        raw = json.dumps({"week_start": monday.isoformat()}).encode("utf-8")
        out = app.weekly_metrics_request(_assertion(raw), raw_body=raw)
        assert out["active_external_spaces"] == 1
        assert out["verified_queries"] == {"total": 2, "median_per_active_external_space": 2.0}
        assert out["mau"] == 1
    finally:
        store.close()


def test_call_context_and_graph_owner_wire_into_weekly_metrics(tmp_path):
    store = hub_state.Store(str(tmp_path / "oauth.db"))
    try:
        app = MCPHTTPApp(
            _Bridge(),
            static_token="t",
            account_public=ev.secret_to_public(ACCT_SEED),
            store=store,
            quota_config={"free_limit": 300, "exempt_owners": ["user:exempt-owner"]},
        )
        ctx = app.call_context({"owner": "team:ext-one", "member": "user:m1", "plan": "free"})
        assert ctx.after_read is not None
        ctx.after_read("vinc_search", {"executed": True, "rows": []})
        ctx.after_read("vinc_ingest", {"executed": True})

        raw_proxy = b"{}"
        proxy_assertion = _assertion(raw_proxy, typ="proxy", sub="u-web", op="domains")
        app.graph_owner_request(proxy_assertion, {}, raw_body=raw_proxy)

        today = datetime.date.fromisoformat(weekly_metrics.utc_day())
        monday = today - datetime.timedelta(days=today.weekday())
        raw = json.dumps({"week_start": monday.isoformat()}).encode("utf-8")
        out = app.weekly_metrics_request(_assertion(raw), raw_body=raw)
        assert out["active_external_spaces"] == 2
        assert out["verified_queries"] == {"total": 1, "median_per_active_external_space": 0.5}
        assert out["mau"] == 2
        dumped = json.dumps(out)
        for forbidden in ("ext-one", "m1", "u-web", "exempt-owner", "team:", "user:"):
            assert forbidden not in dumped
    finally:
        store.close()
