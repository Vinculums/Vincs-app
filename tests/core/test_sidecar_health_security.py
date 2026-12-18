from __future__ import annotations

import http.client
import json
import threading

from api.auth import SessionAuth
from api.server import VincApp, make_server
from store.backend import StoreConfig, open_store


def _start_test_server(tmp_path, token: str = "test-secret-token"):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "db"), buffer_pool_mb=64))
    store.migrate(dim=8)
    app = VincApp(store=store, auth=SessionAuth(token))
    httpd = make_server(app, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, app, store, port


def _raw_request(port: int, method: str, path: str, headers: dict[str, str]):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.putrequest(method, path, skip_host="Host" in headers)
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        return resp.status, dict(resp.getheaders()), raw
    finally:
        conn.close()


def test_unauthenticated_health_is_minimal_and_skips_embed_health(tmp_path, monkeypatch):
    tok = "sidecar-tok-123"
    httpd, app, store, port = _start_test_server(tmp_path, token=tok)
    called = {"n": 0}

    def fake_embed_health():
        called["n"] += 1
        return {"pending": 0}

    monkeypatch.setattr(app, "embed_health", fake_embed_health)
    try:
        status, headers, raw = _raw_request(port, "GET", "/health", {})
        assert status == 200
        body = json.loads(raw)
        assert set(body.keys()) == {"status", "version"}
        assert body["status"] == "ok"
        assert isinstance(body["version"], str) and body["version"]
        assert called["n"] == 0
        assert "Access-Control-Allow-Origin" not in headers

        status2, _h2, raw2 = _raw_request(
            port, "GET", "/health", {"Authorization": f"Bearer {tok}"}
        )
        assert status2 == 200
        body2 = json.loads(raw2)
        assert body2["status"] == "ok"
        assert "embed" in body2
        assert "schema" in body2
        assert "retrieval_switches" in body2
        assert called["n"] == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
        store.close()


def test_cors_blocks_foreign_origin_and_allows_app_origins(tmp_path):
    tok = "sidecar-tok-456"
    httpd, _app, store, port = _start_test_server(tmp_path, token=tok)
    try:
        status, headers, _ = _raw_request(
            port, "GET", "/health", {"Origin": "https://evil.example"}
        )
        assert status == 200
        assert headers.get("Access-Control-Allow-Origin") is None

        status_opt, headers_opt, _ = _raw_request(
            port,
            "OPTIONS",
            "/health",
            {
                "Origin": "https://evil.example",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        assert status_opt == 204
        assert headers_opt.get("Access-Control-Allow-Origin") is None
        assert headers_opt.get("Access-Control-Allow-Private-Network") is None

        status_ok, headers_ok, _ = _raw_request(
            port, "GET", "/health", {"Origin": "tauri://localhost"}
        )
        assert status_ok == 200
        assert headers_ok.get("Access-Control-Allow-Origin") == "tauri://localhost"
        assert headers_ok.get("Vary") == "Origin"

        status_tp, headers_tp, _ = _raw_request(
            port, "GET", "/health", {"Origin": "http://tauri.localhost:33159"}
        )
        assert status_tp == 200
        assert headers_tp.get("Access-Control-Allow-Origin") == "http://tauri.localhost:33159"

        status_bad_tp, headers_bad_tp, _ = _raw_request(
            port, "GET", "/health", {"Origin": "http://tauri.localhost.evil.example:33159"}
        )
        assert status_bad_tp == 200
        assert headers_bad_tp.get("Access-Control-Allow-Origin") is None

        status_pna, headers_pna, _ = _raw_request(
            port,
            "OPTIONS",
            "/connect/callback",
            {
                "Origin": "https://vincs.app",
                "Access-Control-Request-Private-Network": "true",
            },
        )
        assert status_pna == 204
        assert headers_pna.get("Access-Control-Allow-Origin") == "https://vincs.app"
        assert headers_pna.get("Access-Control-Allow-Private-Network") == "true"
    finally:
        httpd.shutdown()
        httpd.server_close()
        store.close()


def test_foreign_host_header_is_refused(tmp_path):
    tok = "sidecar-tok-789"
    httpd, _app, store, port = _start_test_server(tmp_path, token=tok)
    try:
        for bad_host in ("evil.example", f"evil.example:{port}", "127.0.0.1:9999"):
            st, _h, raw = _raw_request(port, "GET", "/health", {"Host": bad_host})
            assert st == 403
            assert "forbidden host" in raw

            st_opt, _ho, _ = _raw_request(port, "OPTIONS", "/health", {"Host": bad_host})
            assert st_opt == 403

        for good_host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            st, _h, _ = _raw_request(port, "GET", "/health", {"Host": good_host})
            assert st == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
        store.close()
