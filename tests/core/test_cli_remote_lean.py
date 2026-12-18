from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from api import remote_client
from vinc_mcp import hubhttp

ROOT = Path(__file__).resolve().parents[2]
HEAVY = ("api.query", "numpy", "store.embedded_backend", "vinc_rag.retrieval")

_PROBE = """
import json, sys
from api import cli, remote_client

class Stub:
    status = 200
    headers = {}
    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def read(self): return json.dumps({"kind": "search", "executed": True, "results": []}).encode()

seen = []
remote_client.urlopen = lambda request, **_: (seen.append(request.full_url), Stub())[1]
code = cli._main(["--target", "account", "search", "--query", "lean"])
heavy = [m for m in %r if m in sys.modules]
print(json.dumps({"code": code, "seen": seen, "heavy": heavy}), file=sys.stderr)
"""


def test_remote_command_skips_the_local_engine():
    env = {**os.environ, "VINC_API_KEY": "vinc_sk_test", "VINC_API_URL": "https://hub.test",
           "PYTHONPATH": str(ROOT)}
    env.pop("VINC_SPACE", None)
    done = subprocess.run([sys.executable, "-c", _PROBE % (HEAVY,)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)
    report = json.loads(done.stderr.strip().splitlines()[-1])
    assert report["code"] == 0
    assert report["seen"] == ["https://hub.test/v1/search"]
    assert report["heavy"] == []


def test_package_still_exports_the_query_entry_points():
    import api
    from api import query
    assert api.search is query.search
    assert api.QueryPlan is query.QueryPlan
    with pytest.raises(AttributeError):
        api.not_there


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _serve(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self.server.ports.add(self.client_address[1])
        code, payload = self.server.reply(self)
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = _serve


@pytest.fixture
def hub():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.ports = set()
    srv.reply = lambda h: (200, {"kind": "ok", "path": h.path})
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def test_one_process_reuses_one_connection(hub, monkeypatch):
    pool = hubhttp.KeepAlive()
    monkeypatch.setattr(remote_client, "urlopen", pool.open)
    base = f"http://127.0.0.1:{hub.server_address[1]}"
    for _ in range(3):
        assert remote_client.call("vinc_search", {"query": "x"}, key="vinc_sk_t", base_url=base)["kind"] == "ok"
    assert remote_client.call("vinc_whoami", {}, key="vinc_sk_t", base_url=base)["path"] == "/v1/me"
    pool.close()
    assert pool.opened == 1
    assert len(hub.ports) == 1


def test_kept_connection_keeps_error_answers(hub, monkeypatch):
    pool = hubhttp.KeepAlive()
    monkeypatch.setattr(remote_client, "urlopen", pool.open)
    hub.reply = lambda h: (404, {"error": {"code": "not_found", "message": "gone", "request_id": "r1"}})
    base = f"http://127.0.0.1:{hub.server_address[1]}"
    with pytest.raises(remote_client.RemoteFailure) as caught:
        remote_client.call("vinc_whoami", {}, key="vinc_sk_t", base_url=base)
    assert caught.value.result["error"]["code"] == "not_found"
    hub.reply = lambda h: (302, {})
    with pytest.raises(remote_client.RemoteFailure) as caught:
        remote_client.call("vinc_whoami", {}, key="vinc_sk_t", base_url=base)
    assert "redirect" in caught.value.result["error"]["message"]
    pool.close()


def test_stale_connection_is_replaced_after_idle(hub):
    pool = hubhttp.KeepAlive(idle_s=0.0)
    base = f"http://127.0.0.1:{hub.server_address[1]}"
    import urllib.request
    for _ in range(2):
        with pool.open(urllib.request.Request(base + "/v1/me"), timeout=5) as r:
            assert json.loads(r.read())["path"] == "/v1/me"
    pool.close()
    assert pool.opened == 2


class _Ok:
    status = 200
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b'{"kind": "ok"}'


def _flaky(monkeypatch, first: BaseException):
    calls = []

    def open_(request, *, timeout):
        calls.append(request.get_method())
        if len(calls) == 1:
            raise first
        return _Ok()
    monkeypatch.setattr(remote_client, "urlopen", open_)
    return calls


@pytest.mark.parametrize("first", [URLError(ConnectionRefusedError()), ConnectionResetError()])
def test_read_retries_once_after_a_connection_error(monkeypatch, first):
    calls = _flaky(monkeypatch, first)
    assert remote_client.call("vinc_search", {"query": "x"}, key="vinc_sk_t",
                              base_url="https://hub.test")["kind"] == "ok"
    assert calls == ["POST", "POST"]


@pytest.mark.parametrize("first", [TimeoutError(), URLError(TimeoutError()),
                                   HTTPError("https://hub.test/v1/me", 503, "busy", {}, None)])
def test_read_does_not_retry_timeouts_or_answers(monkeypatch, first):
    calls = _flaky(monkeypatch, first)
    with pytest.raises(remote_client.RemoteFailure):
        remote_client.call("vinc_whoami", {}, key="vinc_sk_t", base_url="https://hub.test")
    assert calls == ["GET"]


def test_write_does_not_retry(monkeypatch):
    calls = _flaky(monkeypatch, ConnectionResetError())
    with pytest.raises(remote_client.RemoteFailure):
        remote_client.call("vinc_doc_put", {}, key="vinc_sk_t", base_url="https://hub.test")
    assert calls == ["POST"]
