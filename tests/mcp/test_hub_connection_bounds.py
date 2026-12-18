# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import entitlement                                 # noqa: E402
from vinc_mcp import http_server as hs                           # noqa: E402
from vinc_mcp.bridge import Bridge                               # noqa: E402


def test_handler_has_a_read_timeout():
    assert hs._Handler.timeout and hs._Handler.timeout > 0


class _Sock:
    def __init__(self):
        self.sent = b""
        self.closed = False

    def sendall(self, b):
        self.sent += b

    def close(self):
        self.closed = True


def _server(cap):
    srv = object.__new__(hs.BoundedHTTPServer)
    srv._slots = threading.BoundedSemaphore(cap)
    srv.handled = []
    srv.shutdown_request = lambda r: r.close()
    return srv


def _accept(srv, sock):
    spawned = []
    orig = hs.ThreadingHTTPServer.process_request
    hs.ThreadingHTTPServer.process_request = lambda self, r, a: spawned.append(a)
    try:
        hs.BoundedHTTPServer.process_request(srv, sock, ("127.0.0.1", 1))
    finally:
        hs.ThreadingHTTPServer.process_request = orig
    return bool(spawned)


def test_past_the_ceiling_it_answers_503_and_closes():
    srv = _server(2)
    assert _accept(srv, _Sock()) and _accept(srv, _Sock())

    third = _Sock()
    assert _accept(srv, third) is False, "천장을 넘겨 수락했다"
    assert b"503" in third.sent, third.sent
    assert b"Connection: close" in third.sent
    assert third.closed, "거절한 연결을 닫지 않았다"


def test_a_finished_request_gives_its_slot_back():
    srv = _server(1)
    assert _accept(srv, _Sock())
    assert _accept(srv, _Sock()) is False

    srv._slots.release()
    assert _accept(srv, _Sock()), "슬롯이 반납되지 않았다"


def test_the_thread_wrapper_releases_even_when_handling_raises():
    srv = _server(1)
    srv._slots.acquire()

    orig = hs.ThreadingHTTPServer.process_request_thread

    def boom(self, r, a):
        raise RuntimeError("handler blew up")

    hs.ThreadingHTTPServer.process_request_thread = boom
    try:
        try:
            hs.BoundedHTTPServer.process_request_thread(srv, _Sock(), ("127.0.0.1", 1))
        except RuntimeError:
            pass
    finally:
        hs.ThreadingHTTPServer.process_request_thread = orig

    assert srv._slots.acquire(blocking=False), "실패한 요청이 슬롯을 물고 죽었다"


def test_owner_slots_cap_isolates_and_releases():
    slots = hs._OwnerSlots(2)
    assert slots.acquire("user:a") is True
    assert slots.acquire("user:a") is True
    assert slots.acquire("user:a") is False
    assert slots.acquire("user:b") is True
    slots.release("user:a")
    assert slots.acquire("user:a") is True
    slots.release("user:a")
    slots.release("user:a")
    slots.release("user:b")


class _GateBridge(Bridge):
    def __init__(self, target_count: int):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.entered = threading.Event()
        self.release = threading.Event()
        self.target = target_count
        self.lock = threading.Lock()
        self.inflight = 0
        self.raise_on_call = False

    def request(self, method, path, params=None, body=None, timeout=60, **kw):
        if "fast" not in json.dumps({"p": params, "b": body}, default=str):
            with self.lock:
                self.inflight += 1
                if self.inflight >= self.target:
                    self.entered.set()
            self.release.wait(timeout=5.0)
        if self.raise_on_call:
            raise RuntimeError("boom")
        return {"nodes": [], "count": 0}

    def health_detail(self, live=False):
        return {"status": "ok"}


def _mcp_post(port: int, token: str, query: str = "x", timeout: float = 5.0):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/mcp",
        data=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "vinc_search", "arguments": {"query": query}},
        }).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8") or "{}")


def _http_get(port: int, path: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8") or "{}")


def test_health_and_readyz_stay_200_under_full_tool_slot_saturation():
    bridge = _GateBridge(target_count=4)
    app = hs.MCPHTTPApp(bridge, static_token="tok")
    srv = hs.make_server(app, "127.0.0.1", 0, max_connections=4, health_slots=2)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    workers = [threading.Thread(target=_mcp_post, args=(port, "tok", "x", 10.0)) for _ in range(4)]
    try:
        for w in workers:
            w.start()
        assert bridge.entered.wait(timeout=5.0), "did not saturate 4 tool slots"
        code_h, _, body_h = _http_get(port, "/health")
        code_r, _, body_r = _http_get(port, "/readyz")
        assert code_h == 200 and body_h["status"] == "ok"
        assert code_r == 200 and body_r["status"] == "ok"

        busy_code, busy_headers, busy_body = _mcp_post(port, "tok")
        assert busy_code == 503
        assert busy_body.get("error") == "server_busy"
        assert busy_headers.get("Retry-After") == "5"
    finally:
        bridge.release.set()
        for w in workers:
            w.join(timeout=5)
        srv.shutdown()
        srv.server_close()


def test_per_owner_slot_cap_isolates_owners_and_releases_cleanly():
    prefix = entitlement.KEY_PREFIXES[0]
    tok_a = f"{prefix}alice"
    tok_b = f"{prefix}bob"
    keys = {
        tok_a: {"owner": "user:alice", "plan": "free", "scope": "full"},
        tok_b: {"owner": "user:bob", "plan": "free", "scope": "full"},
    }
    bridge = _GateBridge(target_count=2)
    app = hs.MCPHTTPApp(bridge, verify_key=lambda t, *_a: keys.get(t))
    srv = hs.make_server(app, "127.0.0.1", 0, max_connections=8, health_slots=2, max_owner_slots=2)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    workers = [threading.Thread(target=_mcp_post, args=(port, tok_a, "x", 10.0)) for _ in range(2)]
    try:
        for w in workers:
            w.start()
        assert bridge.entered.wait(timeout=5.0), "alice did not fill 2 owner slots"

        code_mcp, hdr_mcp, body_mcp = _mcp_post(port, tok_a)
        assert code_mcp == 429
        assert body_mcp.get("error") == "too_many_concurrent_requests"
        assert hdr_mcp.get("Retry-After") == "2"

        code_rest, hdr_rest, body_rest = _http_get(port, "/v1/nodes/concept:x", token=tok_a)
        assert code_rest == 429
        assert body_rest.get("error", {}).get("code") == "too_many_concurrent_requests"
        assert hdr_rest.get("Retry-After") == "2"

        code_b, _, _ = _mcp_post(port, tok_b, "fast")
        assert code_b == 200
    finally:
        bridge.release.set()
        for w in workers:
            w.join(timeout=5)

    try:
        bridge.raise_on_call = True
        err_code, _, _ = _mcp_post(port, tok_a)
        assert err_code == 200
        bridge.raise_on_call = False
        for _ in range(3):
            ok_code, _, _ = _mcp_post(port, tok_a)
            assert ok_code == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_held_server_preserves_health_under_saturation():
    gate = threading.Event()
    bridge = _GateBridge(target_count=1)
    srv = hs.make_held_server(
        bridge,
        lambda: (gate.wait(timeout=5.0), {"static_token": "tok"})[1],
        host="127.0.0.1",
        port=0,
        hold_s=5.0,
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    srv._slots = threading.BoundedSemaphore(2)
    workers = [threading.Thread(target=_mcp_post, args=(port, "tok", "x", 10.0)) for _ in range(2)]
    try:
        for w in workers:
            w.start()
        time.sleep(0.15)
        code, _, body = _http_get(port, "/health")
        assert code == 200 and body["status"] == "starting" and body["hold"] is True
    finally:
        gate.set()
        bridge.release.set()
        for w in workers:
            w.join(timeout=5)
        srv.shutdown()
        srv.server_close()


def test_reserved_probe_slot_enforces_short_read_timeout_and_releases_slot():
    orig_timeout = hs.PROBE_READ_TIMEOUT
    hs.PROBE_READ_TIMEOUT = 0.2
    bridge = _GateBridge(target_count=2)
    app = hs.MCPHTTPApp(bridge, static_token="tok")
    srv = hs.make_server(app, "127.0.0.1", 0, max_connections=2, health_slots=1)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    workers = [threading.Thread(target=_mcp_post, args=(port, "tok", "x", 10.0)) for _ in range(2)]
    idle_sock = None
    try:
        for w in workers:
            w.start()
        assert bridge.entered.wait(timeout=5.0), "did not saturate 2 tool slots"

        t0 = time.monotonic()
        idle_sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
        eof = idle_sock.recv(1024)
        elapsed = time.monotonic() - t0
        assert eof == b""
        assert elapsed < 1.5, f"expected short PROBE_READ_TIMEOUT (~0.2s), took {elapsed:.2f}s"

        code, _, body = _http_get(port, "/health")
        assert code == 200 and body["status"] == "ok"
    finally:
        hs.PROBE_READ_TIMEOUT = orig_timeout
        if idle_sock is not None:
            idle_sock.close()
        bridge.release.set()
        for w in workers:
            w.join(timeout=5)
        srv.shutdown()
        srv.server_close()


def _stalled_v1_post(port: int, token: str) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
    sock.sendall(
        (
            "POST /v1/search HTTP/1.1\r\n"
            "Host: x\r\n"
            f"Authorization: Bearer {token}\r\n"
            "Content-Type: application/json\r\n"
            "Content-Length: 200\r\n"
            "\r\n"
        ).encode()
    )
    return sock


def test_stalled_v1_body_is_capped_before_the_body_is_read():
    prefix = entitlement.KEY_PREFIXES[0]
    tok_a = f"{prefix}alice"
    tok_b = f"{prefix}bob"
    keys = {
        tok_a: {"owner": "user:alice", "plan": "free", "scope": "full"},
        tok_b: {"owner": "user:bob", "plan": "free", "scope": "full"},
    }
    bridge = _GateBridge(target_count=99)
    app = hs.MCPHTTPApp(bridge, verify_key=lambda t, *_a: keys.get(t))
    srv = hs.make_server(app, "127.0.0.1", 0, max_connections=4, health_slots=2, max_owner_slots=2)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    socks = []
    try:
        socks = [_stalled_v1_post(port, tok_a) for _ in range(4)]
        refused = []
        deadline = time.monotonic() + 2.0
        pending = list(socks)
        while pending and time.monotonic() < deadline:
            still = []
            for sock in pending:
                sock.settimeout(0.2)
                try:
                    data = sock.recv(800)
                except socket.timeout:
                    still.append(sock)
                    continue
                if data:
                    refused.append(data)
                else:
                    still.append(sock)
            pending = still
            if len(refused) >= 2:
                break
            time.sleep(0.05)
        assert len(refused) == 2, refused
        for raw in refused:
            assert b"429" in raw
            assert b"too_many_concurrent_requests" in raw
            assert b"Retry-After: 2" in raw
        assert srv._owner_slots._counts.get("user:alice") == 2
        code_b, _, body_b = _mcp_post(port, tok_b, "fast")
        assert code_b == 200, body_b
        assert body_b.get("error") != "server_busy"
    finally:
        for sock in socks:
            sock.close()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and srv._owner_slots._counts:
            time.sleep(0.05)
        try:
            assert srv._owner_slots._counts == {}
            code_a, _, _ = _mcp_post(port, tok_a, "fast")
            assert code_a == 200
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=5)
