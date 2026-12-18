from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import socket
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from store import failure_codes                # noqa: E402
from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp import http_server as hs         # noqa: E402
from vinc_mcp.bridge import Bridge             # noqa: E402

ACCT_SEED = bytes((i * 13 + 7) & 0xFF for i in range(32))
TEAM = "team:0198c0de-1111-7222-8333-444455556666"
ROUTES = {
    "/internal/purge-owner": {"typ": "purge", "sub": "u-1"},
    "/internal/purge-team": {"typ": "purge-team", "sub": "u-1", "graph_owner": TEAM},
}
SIDECAR_ANSWERS = {
    "executed": (200, {"kind": "purge", "executed": True, "owner": "o",
                       "deleted": {"Concept": 2}, "total": 2}),
    "no_store": (200, {"kind": "purge", "executed": False, "owner": "o",
                       "error": "no reachable store", "note": "no reachable store"}),
    "store_error": (200, {"kind": "purge", "executed": False, "owner": "o",
                          "error": "RuntimeError: boom", "note": "RuntimeError: boom"}),
    "executed_missing": (200, {}),
    "sidecar_500": (500, {"error": "RuntimeError: boom"}),
}


class _Sidecar(BaseHTTPRequestHandler):
    mode = "executed"

    def log_message(self, *_a):
        return None

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.mode == "slow":
            time.sleep(1.5)
            status, body = SIDECAR_ANSWERS["executed"]
        else:
            status, body = SIDECAR_ANSWERS[self.mode]
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class _ShortBridge(Bridge):
    def request(self, method, path, params=None, body=None, timeout=60, **kw):
        return super().request(method, path, params=params, body=body, timeout=0.3,
                               retry_delay=0.01, **kw)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _assertion(claims: dict) -> str:
    now = int(time.time())
    return ev.sign_assertion(ACCT_SEED, {"iss": "account", "aud": "mcp", "iat": now,
                                         "exp": now + 120, "bh": _bh(b"{}"),
                                         "jti": uuid.uuid4().hex, **claims})


def _serve(httpd):
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


@pytest.fixture
def hub():
    sidecar = ThreadingHTTPServer(("127.0.0.1", 0), _Sidecar)
    sidecar.daemon_threads = True
    _serve(sidecar)
    bridges = {
        "up": _ShortBridge(base=f"http://127.0.0.1:{sidecar.server_address[1]}", token="t"),
        "down": _ShortBridge(base=f"http://127.0.0.1:{_free_port()}", token="t"),
    }
    app = hs.MCPHTTPApp(bridges["up"], static_token="t",
                        account_public=ev.secret_to_public(ACCT_SEED))
    server = _serve(hs.make_server(app, "127.0.0.1", 0))

    def post(route: str, mode: str) -> tuple[int, dict]:
        app.bridge = bridges["down" if mode == "down" else "up"]
        _Sidecar.mode = mode
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        try:
            conn.request("POST", route, body=b"{}", headers={
                "Content-Type": "application/json",
                "X-Vinc-Assertion": _assertion(ROUTES[route])})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"{}")
        finally:
            conn.close()

    try:
        yield post
    finally:
        server.shutdown()
        sidecar.shutdown()
        _Sidecar.mode = "executed"


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_executed_purge_answers_200(hub, route):
    status, body = hub(route, "executed")
    assert status == 200
    assert body["executed"] is True
    assert body["total"] == 2


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_bridge_timeout_answers_503_still_running(hub, route):
    status, body = hub(route, "slow")
    assert status == 503
    assert body.get("executed") is not True
    assert body[failure_codes.KEY] == failure_codes.SIDECAR_WRITE_UNCONFIRMED
    assert isinstance(body["error"], str) and body["error"]


@pytest.mark.parametrize("mode", ["no_store", "store_error", "executed_missing",
                                  "sidecar_500", "down"])
@pytest.mark.parametrize("route", sorted(ROUTES))
def test_purge_that_did_not_run_answers_502(hub, route, mode):
    status, body = hub(route, mode)
    assert status == 502
    assert body.get("executed") is not True
    assert body.get(failure_codes.KEY) != failure_codes.SIDECAR_WRITE_UNCONFIRMED
    assert isinstance(body["error"], str) and body["error"]


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_unreachable_purge_names_its_cause_and_logs(hub, route, caplog):
    caplog.set_level(logging.WARNING, logger="vinc.mcp.failure")
    status, body = hub(route, "down")
    assert status == 502
    assert body["cause"] == "unreachable"
    assert body["deleted"] is False
    lines = [r.getMessage() for r in caplog.records if r.name == "vinc.mcp.failure"]
    assert len(lines) == 1
    assert f"request_id={body['request_id']}" in lines[0]
    assert "tool=purge-" in lines[0] and "owner=" in lines[0] and "owner=-" not in lines[0]


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_refused_purge_names_its_cause_and_logs(hub, route, caplog):
    caplog.set_level(logging.WARNING, logger="vinc.mcp.failure")
    status, body = hub(route, "store_error")
    assert status == 502
    assert body["cause"] == "refused" and body["deleted"] is False
    assert len([r for r in caplog.records if r.name == "vinc.mcp.failure"]) == 1


def test_purge_failing_after_the_graph_was_deleted_says_so(caplog):
    class _Store:
        def purge_owner(self, _owner):
            raise RuntimeError("oauth store gone")

    class _Bridge:
        def request(self, *_a, **_k):
            return {"executed": True}

    app = hs.MCPHTTPApp(_Bridge(), static_token="t")
    app.store = _Store()
    with pytest.raises(hs.PurgeFailed) as info:
        app._purge_graph("user:u-1", "purge-owner")
    status, body = hs._purge_failure(info.value, "rid")
    assert status == 502
    assert body["cause"] == "failed_partway" and body["deleted"] is True


def test_purge_decode_error_is_failed_partway_with_unknown_deletion():
    err = hs.PurgeFailed("user:u-1", json.JSONDecodeError("x", "d", 0), deleted=None)
    status, body = hs._purge_failure(err, "rid")
    assert body["cause"] == "failed_partway" and body["deleted"] is None


def test_purge_failure_debug_log_never_holds_the_exception_message(caplog):
    secret = "sk-live-PURGESECRET-77"

    class _Bridge:
        def request(self, *_a, **_k):
            raise ValueError(f"bad {secret}")

    caplog.set_level(logging.DEBUG, logger="vinc.mcp.failure")
    app = hs.MCPHTTPApp(_Bridge(), static_token="t")
    with pytest.raises(hs.PurgeFailed) as info:
        app._purge_graph("user:u-1", "purge-owner")
    hs.toolcall.log_failure("purge", "purge-owner", info.value.owner, info.value.cause)
    records = [r for r in caplog.records if r.name == "vinc.mcp.failure"]
    assert any(r.levelno == logging.DEBUG for r in records)
    for rec in records:
        assert secret not in rec.getMessage()
        assert secret not in repr(rec.args)
        assert secret not in (rec.exc_text or "")
        assert rec.exc_info is None
