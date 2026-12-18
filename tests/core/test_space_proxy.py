# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import spaceproxy  # noqa: E402
from vinc_mcp import hubhttp  # noqa: E402

TEAM = "0198c0de-1111-7222-8333-444455556666"


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class PathBoundaryTests(unittest.TestCase):

    def test_상대경로만_통과한다(self):
        for good in ("/view", "/ingest/fragment", "/doc/put"):
            self.assertEqual(spaceproxy._safe_path(good), good)

    def test_절대주소와_상위이동은_거절한다(self):
        for bad in ("https://evil.example/x", "//evil.example/x", "/../../etc/passwd",
                    "view", "", "/a\\b"):
            self.assertIsNone(spaceproxy._safe_path(bad), bad)

    def test_쿼리와_프래그먼트를_거절한다(self):
        for bad in ("/view?team=other", "/view#frag", "/view?x=1", "/doc/put#"):
            self.assertIsNone(spaceproxy._safe_path(bad), bad)

    def test_퍼센트로_감춘_상위이동도_거절한다(self):
        for bad in ("/%2e%2e/%2e%2e/api/teams", "/a/%2E%2E/b", "/a%5Cb"):
            self.assertIsNone(spaceproxy._safe_path(bad), bad)

    def test_팀은_정확히_한_번_실린다(self):
        seen = {}
        old = hubhttp.urlopen

        def spy(req, *a, **k):
            seen["selector"] = req.selector
            return _Resp(b"{}")

        hubhttp.urlopen = spy
        try:
            spaceproxy.call(token="k", team="TEAM-1", method="GET", path="/view")
        finally:
            hubhttp.urlopen = old
        self.assertIn("team=TEAM-1", seen["selector"])
        self.assertEqual(seen["selector"].count("team="), 1, seen["selector"])

    def test_나쁜_경로는_아예_안_나간다(self):
        called = []
        old = hubhttp.urlopen
        hubhttp.urlopen = lambda *a, **k: called.append(a) or _Resp(b"{}")
        try:
            st, out = spaceproxy.call(token="vinc_sk_x", team=TEAM,
                                      method="GET", path="https://evil.example/x")
        finally:
            hubhttp.urlopen = old
        self.assertEqual(st, 400)
        self.assertEqual(called, [], "거절은 요청을 보내지 않는다")


class CredentialTests(unittest.TestCase):

    def test_키가_없으면_400_이고_안_나간다(self):
        called = []
        old = hubhttp.urlopen
        hubhttp.urlopen = lambda *a, **k: called.append(a) or _Resp(b"{}")
        try:
            for team in (TEAM, ""):
                self.assertEqual(spaceproxy.call(token="", team=team, method="GET",
                                                 path="/view")[0], 400)
        finally:
            hubhttp.urlopen = old
        self.assertEqual(called, [])


class WireTests(unittest.TestCase):

    def _capture(self, **kw):
        seen = {}

        def _open(req, timeout=None):
            seen["url"] = req.full_url
            seen["method"] = req.get_method()
            seen["headers"] = {k.lower(): v for k, v in req.header_items()}
            seen["data"] = req.data
            return _Resp(json.dumps({"executed": True}).encode())

        old = hubhttp.urlopen
        hubhttp.urlopen = _open
        try:
            st, out = spaceproxy.call(**kw)
        finally:
            hubhttp.urlopen = old
        return st, out, seen

    def test_계정의_그래프_평면으로_간다(self):
        _st, _out, seen = self._capture(token="vinc_sk_x", team=TEAM, method="GET",
                                        path="/view", params={"depth": 2})
        self.assertTrue(seen["url"].startswith("https://vincs.io/api/graph/view?"),
                        seen["url"])
        self.assertIn("team=" + TEAM, seen["url"])
        self.assertIn("depth=2", seen["url"])
        self.assertEqual(seen["headers"]["authorization"], "Bearer vinc_sk_x")

    def test_팀이_없으면_개인_그래프로_가고_team_을_안_싣는다(self):
        st, _out, seen = self._capture(token="vinc_sk_x", team="", method="GET",
                                       path="/view", params={"owner": "tenant:local"})
        self.assertEqual(st, 200)
        self.assertTrue(seen["url"].startswith("https://vincs.io/api/graph/view"),
                        seen["url"])
        self.assertNotIn("team", seen["url"])
        self.assertEqual(seen["headers"]["authorization"], "Bearer vinc_sk_x")

    def test_params_로_실은_team_은_버리고_한_값만_남는다(self):
        _st, _out, seen = self._capture(token="k", team="", method="GET", path="/view",
                                        params={"team": "other"})
        self.assertNotIn("team", seen["url"])
        _st, _out, seen = self._capture(token="k", team=TEAM, method="GET", path="/view",
                                        params={"team": "other"})
        self.assertEqual(seen["url"].count("team="), 1, seen["url"])
        self.assertIn("team=" + TEAM, seen["url"])

    def test_타임아웃은_계정의_무거운_연산_한도보다_짧지_않다(self):
        seen = {}

        def _open(req, timeout=None):
            seen["timeout"] = timeout
            return _Resp(b"{}")

        old = hubhttp.urlopen
        hubhttp.urlopen = _open
        try:
            spaceproxy.call(token="k", team="", method="POST", path="/doc/put", body={})
        finally:
            hubhttp.urlopen = old
        self.assertGreaterEqual(seen["timeout"], 45.0)

    def test_빈_파라미터는_안_싣는다(self):
        _st, _out, seen = self._capture(token="k", team=TEAM, method="GET",
                                        path="/view", params={"a": "", "b": None, "c": 1})
        self.assertNotIn("a=", seen["url"])
        self.assertNotIn("b=", seen["url"])
        self.assertIn("c=1", seen["url"])

    def test_쓰기는_바디를_json_으로_싣는다(self):
        _st, _out, seen = self._capture(token="k", team=TEAM, method="POST",
                                        path="/ingest/fragment", body={"nodes": []})
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(json.loads(seen["data"].decode()), {"nodes": []})
        self.assertEqual(seen["headers"]["content-type"], "application/json")

    def test_base_를_바꿀_수_있다(self):
        _st, _out, seen = self._capture(token="k", team=TEAM, method="GET",
                                        path="/view", base="http://127.0.0.1:8080")
        self.assertTrue(seen["url"].startswith("http://127.0.0.1:8080/api/graph/view"),
                        seen["url"])


class RefusalPassthroughTests(unittest.TestCase):

    def _http_error(self, code, body):
        def _open(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, code, "err", {},
                                         io.BytesIO(body))
        old = hubhttp.urlopen
        hubhttp.urlopen = _open
        try:
            return spaceproxy.call(token="k", team=TEAM, method="GET", path="/view")
        finally:
            hubhttp.urlopen = old

    def test_계정의_거절은_그대로_온다(self):
        st, out = self._http_error(401, b'{"error":"not_authenticated"}')
        self.assertEqual(st, 401)
        self.assertEqual(out, {"error": "not_authenticated"})

    def test_앞문_401_은_계정의_거절과_구분된다(self):
        st, out = self._http_error(401, b"")
        self.assertEqual(st, 401)
        self.assertEqual(out["error"], "upstream_401")

    def test_네트워크_실패는_502_다(self):
        def _open(req, timeout=None):
            raise OSError("dns")
        old = hubhttp.urlopen
        hubhttp.urlopen = _open
        try:
            st, out = spaceproxy.call(token="k", team=TEAM, method="GET", path="/view")
        finally:
            hubhttp.urlopen = old
        self.assertEqual(st, 502)
        self.assertEqual(out["error"], "account_unreachable")


@pytest.mark.parametrize("status", [500, 502, 504])
def test_search_failure_logs_safe_fields_and_preserves_response(status, caplog):
    payload = {"error": "synthetic-private-response"}
    error = urllib.error.HTTPError("https://example.invalid/private", status,
                                   "private-reason", {}, io.BytesIO(json.dumps(payload).encode()))
    with patch.object(hubhttp, "urlopen", side_effect=error) as request, \
            patch.object(spaceproxy.time, "monotonic", side_effect=[10.0, 10.125]):
        result = spaceproxy.call(token="synthetic-private-key", team="private-team",
                                 method="GET", path="/search",
                                 params={"query": "synthetic-private-query", "top_k": 8})
    assert result == (status, payload)
    request.assert_called_once()
    assert f"status={status} path=/api/graph/search duration_ms=125.0 failure=upstream" in caplog.text
    for private in ("private-response", "private-reason", "private-key", "private-team", "private-query"):
        assert private not in caplog.text


def test_search_transport_failure_logs_no_exception_details(caplog):
    with patch.object(hubhttp, "urlopen",
                      side_effect=TimeoutError("synthetic-private-key-query-body")) as request:
        status, payload = spaceproxy.call(token="synthetic-key", team="", method="GET", path="/search")
    assert (status, payload) == (502, {"error": "account_unreachable", "detail": "TimeoutError",
                                       "sent": True})
    request.assert_called_once()
    assert "status=502 path=/api/graph/search" in caplog.text
    assert "failure=transport" in caplog.text
    assert "synthetic" not in caplog.text


def test_successful_search_and_write_do_not_log_or_retry(caplog):
    with patch.object(hubhttp, "urlopen", return_value=_Resp(b'{}')) as request:
        assert spaceproxy.call(token="k", team="", method="GET", path="/search") == (200, {})
        request.assert_called_once()
    with patch.object(hubhttp, "urlopen",
                      side_effect=urllib.error.URLError(OSError("private"))) as request:
        assert spaceproxy.call(token="k", team="", method="POST", path="/doc/put", body={})[0] == 502
        request.assert_called_once()
    assert not caplog.records


OP_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture
def hub(monkeypatch):
    import socket
    import threading
    import time as _time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    received: list[str] = []
    routes = {
        "slow": None,
        "html200": (200, b"<html>ok</html>", {}),
        "html404": (404, b"<html><body>Not Found</body></html>", {}),
        "empty413": (413, b"", {}),
        "text429": (429, b"slow down", {"Retry-After": "7"}),
        "ra_date": (429, b"", {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
        "ra_frac": (429, b"", {"Retry-After": "7.5"}),
        "ra_sup": (429, b"", {"Retry-After": "\u00b2"}),
        "ra_long": (429, b"", {"Retry-After": "9" * 5000}),
        "html418": (418, b"teapot", {}),
        "html502": (502, b"<html>bad gateway</html>", {}),
        "html503": (503, b"", {}),
        "empty401": (401, b"", {}),
        "json404": (404, b'{"error":"not_found","detail":"no node"}', {}),
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            name = self.path.split("?")[0].rsplit("/", 1)[-1]
            received.append(name)
            if name == "slow":
                _time.sleep(1.0)
                status, body, extra = 200, b"{}", {}
            else:
                status, body, extra = routes[name]
            try:
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                for k, v in extra.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

        do_GET = do_POST = _serve

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    dead = f"http://127.0.0.1:{closed.getsockname()[1]}"
    closed.close()
    monkeypatch.setattr(spaceproxy, "_TIMEOUT", 0.3)
    try:
        yield {"base": f"http://127.0.0.1:{srv.server_address[1]}", "dead": dead,
               "received": received}
    finally:
        srv.shutdown()
        srv.server_close()


def _post(base, path, body=None):
    return spaceproxy.call(token="k", team="", method="POST", path=path,
                           body={"operation_id": OP_ID} if body is None else body, base=base)


def test_post_that_never_connected_is_502_account_unreachable(hub):
    status, out = _post(hub["dead"], "/delete")
    assert status == 502
    assert out["error"] == "account_unreachable"
    assert out.get("sent") is False


def test_post_that_was_sent_and_timed_out_is_504_write_pending_with_operation_id(hub):
    status, out = _post(hub["base"], "/slow")
    assert hub["received"] == ["slow"], "the hub did receive the write"
    assert status == 504
    assert out["error"] == "graph_write_pending"
    assert out["applied"] == "unknown"
    assert out["operation_id"] == OP_ID
    assert out["operation_status"] == f"/api/graph/operation-status?operation_id={OP_ID}"


def test_post_without_operation_id_that_timed_out_echoes_none(hub):
    status, out = _post(hub["base"], "/slow", body={"nodes": []})
    assert status == 504
    assert out["error"] == "graph_write_pending"
    assert "operation_id" not in out and "operation_status" not in out


def test_post_answered_with_non_json_2xx_is_write_pending(hub):
    status, out = _post(hub["base"], "/html200")
    assert status == 504
    assert out["error"] == "graph_write_pending"
    assert out["operation_id"] == OP_ID


def test_get_that_timed_out_stays_account_unreachable(hub):
    status, out = spaceproxy.call(token="k", team="", method="GET", path="/slow", base=hub["base"])
    assert status == 502
    assert out["error"] == "account_unreachable"


@pytest.mark.parametrize("route,status,code", [
    ("html404", 404, "not_found"),
    ("empty413", 413, "too_large"),
    ("text429", 429, "rate_limited"),
    ("html418", 418, "upstream_418"),
    ("empty401", 401, "upstream_401"),
])
def test_non_json_4xx_keeps_its_meaning(hub, route, status, code):
    for method in ("GET", "POST"):
        got, out = spaceproxy.call(token="k", team="", method=method, path="/" + route,
                                   body={"operation_id": OP_ID}, base=hub["base"])
        assert got == status
        assert out["error"] == code, out
        assert out["error"] != "account_unreachable"
    if code == "rate_limited":
        assert out["retry_after"] == 7


@pytest.mark.parametrize("route,value", [
    ("ra_date", "Wed, 21 Oct 2026 07:28:00 GMT"),
    ("ra_frac", "7.5"),
    ("ra_sup", "\u00b2"),
])
def test_retry_after_that_is_not_ascii_seconds_passes_as_text(hub, route, value):
    got, out = spaceproxy.call(token="k", team="", method="GET", path="/" + route, base=hub["base"])
    assert (got, out["error"], out["retry_after"]) == (429, "rate_limited", value)


def test_retry_after_over_4300_digits_passes_as_text(hub):
    got, out = spaceproxy.call(token="k", team="", method="GET", path="/ra_long", base=hub["base"])
    assert (got, out["error"], out["retry_after"]) == (429, "rate_limited", "9" * 5000)


@pytest.mark.parametrize("route,status", [("html502", 502), ("html503", 503)])
def test_non_json_gateway_failures_are_account_unreachable(hub, route, status):
    got, out = spaceproxy.call(token="k", team="", method="GET", path="/" + route, base=hub["base"])
    assert (got, out["error"]) == (status, "account_unreachable")


def test_json_4xx_passes_through_unchanged(hub):
    got, out = spaceproxy.call(token="k", team="", method="GET", path="/json404", base=hub["base"])
    assert (got, out) == (404, {"error": "not_found", "detail": "no node"})


class RouteTests(unittest.TestCase):

    def test_스토어가_없어도_도는_목록에_있다(self):
        from api.server import _Handler
        self.assertIn("/space/proxy", _Handler._POST_WITHOUT_STORE)

    def test_핸들러가_통과로를_부른다(self):
        from api import server as sv
        app = sv.VincApp.__new__(sv.VincApp)
        seen = {}

        def _call(**kw):
            seen.update(kw)
            return 200, {"executed": True}

        old = sv.spaceproxy.call
        sv.spaceproxy.call = _call
        try:
            st, out = app.write_space_proxy(
                {"token": "k", "team": TEAM, "method": "POST", "path": "/ingest/fragment",
                 "body": {"nodes": []}})
        finally:
            sv.spaceproxy.call = old
        self.assertEqual((st, out), (200, {"executed": True}))
        self.assertEqual(seen["team"], TEAM)
        self.assertEqual(seen["path"], "/ingest/fragment")
        self.assertEqual(seen["body"], {"nodes": []})


def _raw_socket_reply(payload: bytes):
    import socket
    import threading
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(4)
    stop = threading.Event()

    def serve():
        srv.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(2.0)
                conn.recv(65536)
                if payload:
                    conn.sendall(payload)
            finally:
                conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    return f"http://127.0.0.1:{port}", stop, srv, t


@pytest.mark.parametrize("raw_reply", [
    b"HTTP/1.1 504 Gateway Timeout\r\nContent-Type: text/html\r\nContent-Length: 19\r\nConnection: close\r\n\r\n<html>504 CF</html>",
    b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
    b"HTTP/1.1 524 Origin Time-out\r\nContent-Type: text/html\r\nContent-Length: 16\r\nConnection: close\r\n\r\n<html>524</html>",
    b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
    b"HTTP/1.1 200",
    b"HTTP/1.1 200 OK\r\nContent-Type: application/json",
])
def test_sent_post_with_non_json_gateway_empty_2xx_or_cut_status_returns_write_pending(raw_reply):
    base, stop, srv, t = _raw_socket_reply(raw_reply)
    try:
        st, out = spaceproxy.call(
            token="k", team="", method="POST", path="/ingest/fragment",
            body={"operation_id": "op-1709", "nodes": []}, base=base,
        )
        assert st == 504, (st, out)
        assert out["error"] == "graph_write_pending"
        assert out["applied"] == "unknown"
        assert out["sent"] is True
        assert out["operation_id"] == "op-1709"
        assert "operation_id=op-1709" in out["operation_status"]
    finally:
        stop.set()
        srv.close()
        t.join(2)


if __name__ == "__main__":
    unittest.main()
