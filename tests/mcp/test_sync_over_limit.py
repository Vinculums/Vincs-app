# -*- coding: utf-8 -*-
from __future__ import annotations

import http.client
import json
import socket
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import graph_edit  # noqa: E402
from api import fragment as frag  # noqa: E402
from api import sync  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from vinc_mcp import edverify, http_server, syncclient  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402

pytestmark = pytest.mark.skipif(import_driver()[0] is None, reason="임베디드 드라이버(ladybug) 미설치")

OWNER = "user:u-1"
KEY = "vinc_sk_full_fixture"
SIDECAR_TOKEN = "fixture-sidecar"
STAMP = "2026-11-14T00:00:00.000Z"
DOMAIN = "overlimit"
TOO_LARGE = "request body is too large"


class World:

    def __init__(self, root: Path):
        from api.auth import SessionAuth
        from api.server import VincApp, make_server as sidecar_server
        from store.backend import open_store
        from store.config import load_config

        self.hub_cfg = load_config({"data_dir": str(root / "hub")})
        self.hub = open_store(self.hub_cfg)
        self.hub.provision(dim=self.hub_cfg.embedding_dim)
        self.sidecar_app = VincApp(self.hub_cfg, store=self.hub, auth=SessionAuth(SIDECAR_TOKEN))
        self.sidecar = sidecar_server(self.sidecar_app, "127.0.0.1", 0)
        self.bridge = Bridge(base=f"http://127.0.0.1:{self.sidecar.server_address[1]}",
                             token=SIDECAR_TOKEN, owner=OWNER)
        self.reached: list[tuple[str, str]] = []
        real_request = self.bridge.request

        def spy(method, path, params=None, body=None, timeout=60):
            self.reached.append((method, path))
            return real_request(method, path, params=params, body=body, timeout=timeout)

        self.bridge.request = spy  # type: ignore[method-assign]
        self.app = MCPHTTPApp(
            self.bridge,
            verify_key=lambda key, space=None: (
                {"owner": OWNER, "scope": "full", "plan": "pro"} if key == KEY else None),
            account_public=edverify.secret_to_public(bytes(range(32))))
        self.public = make_server(self.app, "127.0.0.1", 0)
        self.port = self.public.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.threads = [threading.Thread(target=s.serve_forever, daemon=True)
                        for s in (self.sidecar, self.public)]
        for thread in self.threads:
            thread.start()

        self.dev_cfg = load_config({"data_dir": str(root / "device")})
        self.dev = open_store(self.dev_cfg)
        self.dev.provision(dim=self.dev_cfg.embedding_dim)
        sync.set_selected_domains(self.dev, [DOMAIN])
        self.remote = sync.RemoteHTTP(KEY, self.base)

    def close(self):
        for server in (self.public, self.sidecar):
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join(timeout=5)
        self.sidecar_app.close()
        self.dev.close()

    def has(self, store, nid: str) -> bool:
        rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o RETURN c.title AS t",
                         {"id": pkns.key(OWNER, nid), "o": OWNER})
        return bool(rows)

    def exchange(self, path: str, raw: bytes, *, key: str | None = KEY,
                 claimed: int | None = None) -> tuple[int, dict, str | None]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.putrequest("POST", path)
            conn.putheader("Content-Type", "application/json")
            if key:
                conn.putheader("Authorization", "Bearer " + key)
            conn.putheader("Content-Length", str(len(raw) if claimed is None else claimed))
            conn.endheaders(raw)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"{}"), resp.getheader("Connection")
        finally:
            conn.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    monkeypatch.setenv("VINC_TOPIC_CONVERSION", "0")
    monkeypatch.setenv("VINC_STORE_SNAPSHOT", "")
    w = World(tmp_path)
    try:
        yield w
    finally:
        w.close()


def _node(nid: str, pad: int = 0) -> dict:
    return {"id": nid, "type": "concept", "title": nid, "domain": DOMAIN,
            "props": {"note": "x" * pad} if pad else {}, "_rev": 1, "_updated_at": STAMP}


def _push_body(nid: str, size: int) -> bytes:
    fixed = len(json.dumps({"bundle": {"nodes": [_node(nid, 1)], "edges": []}}).encode()) - 1
    raw = json.dumps({"bundle": {"nodes": [_node(nid, size - fixed)], "edges": []}}).encode()
    assert len(raw) == size, (len(raw), size)
    return raw


def _wire(chunk: dict) -> int:
    return len(json.dumps({"bundle": {**chunk, **syncclient.HANDLES}},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_push_over_the_limit_is_413_and_nothing_reaches_the_store(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 4096)
    status, out, connection = world.exchange("/sync/push", _push_body("concept:over", 4097))
    assert status == 413 and out == {"error": TOO_LARGE}, out
    assert connection == "close"
    assert not world.has(world.hub, "concept:over")
    assert world.reached == [], "거절한 요청이 사이드카에 닿았다"


def test_push_that_only_claims_an_over_the_limit_length_is_413_without_a_body(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 4096)
    status, out, _ = world.exchange("/sync/push", b"{}", claimed=4097)
    assert status == 413 and out == {"error": TOO_LARGE}, out
    assert world.reached == []


def test_push_exactly_at_the_limit_is_stored(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 4096)
    status, out, _ = world.exchange("/sync/push", _push_body("concept:at", 4096))
    assert status == 200 and out["executed"] is True and out["applied"] == 1, out
    assert world.has(world.hub, "concept:at")


def test_push_under_the_limit_is_stored(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 4096)
    status, out, _ = world.exchange("/sync/push", _push_body("concept:under", 1024))
    assert status == 200 and out["executed"] is True and out["applied"] == 1, out
    assert world.has(world.hub, "concept:under")


@pytest.mark.parametrize("path", ["/sync/push", "/sync/pull", "/sync/docs-push", "/sync/docs-pull"])
def test_every_sync_route_refuses_an_over_the_limit_body(world, monkeypatch, path):
    monkeypatch.setattr(http_server, "MAX_BODY", 256)
    raw = json.dumps({"since": 0, "bundle": {}, "payload": {}, "pad": "x" * 300}).encode()
    status, out, connection = world.exchange(path, raw)
    assert status == 413 and out == {"error": TOO_LARGE}, out
    assert connection == "close"
    assert world.reached == []


def test_the_limit_check_comes_after_authentication(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 256)
    raw = json.dumps({"pad": "x" * 300}).encode()
    status, _, _ = world.exchange("/sync/push", raw, key=None)
    assert status == 401
    status, _, _ = world.exchange("/sync/push", raw, key="vinc_sk_wrong")
    assert status == 401
    assert world.reached == []


@pytest.mark.parametrize("path", ["/sync/push", "/mcp"])
def test_the_connection_is_closed_so_the_unread_body_is_never_a_second_request(world, monkeypatch, path):
    monkeypatch.setattr(http_server._Handler, "protocol_version", "HTTP/1.1")
    monkeypatch.setattr(http_server, "MAX_BODY", 256)
    smuggled = b"GET /health HTTP/1.1\r\nHost: x\r\n\r\n"
    body = smuggled + b" " * 300
    head = (f"POST {path} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {KEY}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode()
    sock = socket.create_connection(("127.0.0.1", world.port), timeout=5)
    sock.sendall(head + body)
    received = b""
    try:
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            received += chunk
    except ConnectionResetError:
        pass
    except socket.timeout:
        pytest.fail("연결이 닫히지 않았다: 읽지 않은 본문을 다음 요청으로 기다린다")
    finally:
        sock.close()
    assert received.count(b"HTTP/1") == 1, received
    if path == "/sync/push":
        assert b" 413 " in received.split(b"\r\n", 1)[0], received
        assert b"Connection: close" in received


def test_the_client_names_the_refusal_and_does_not_retry(world, monkeypatch):
    monkeypatch.setattr(http_server, "MAX_BODY", 256)
    chunk = {"nodes": [_node("concept:big", 1000)], "edges": []}
    with pytest.raises(syncclient.SyncError) as err:
        syncclient.push([chunk], token=KEY, base=world.base)
    assert "(413)" in str(err.value) and TOO_LARGE in str(err.value), str(err.value)
    assert not world.has(world.hub, "concept:big")


def test_a_refused_delete_only_bundle_moves_neither_the_cursor_nor_the_batch(world, monkeypatch):
    ids = [f"concept:gone{i}" for i in range(3)]
    for nid in ids:
        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": nid, "type": "concept", "title": nid, "domain": DOMAIN}], "edges": []}, store=world.dev)
        assert res["executed"], res
    first = sync.push_local(world.dev, world.dev_cfg, owner=OWNER, remote=world.remote)
    assert first["sent"] == 3 and all(world.has(world.hub, nid) for nid in ids), first
    for nid in ids:
        assert graph_edit.delete_node(nid, owner=OWNER, cfg=world.dev_cfg, store=world.dev)["found"]

    cursor = sync.get_cursor(world.dev, "push")
    bundle = sync.export_delta(owner=OWNER, since=cursor, cfg=world.dev_cfg, store=world.dev)
    chunks = sync.chunk_bundle(bundle)
    assert len(chunks) == 1 and chunks[0]["nodes"] == [] and len(chunks[0]["tombstones"]) == 3
    size = _wire(chunks[0])

    monkeypatch.setattr(http_server, "MAX_BODY", size - 1)
    with pytest.raises(syncclient.SyncError) as err:
        sync.push_local(world.dev, world.dev_cfg, owner=OWNER, remote=world.remote)
    assert "(413)" in str(err.value), str(err.value)
    assert sync.get_cursor(world.dev, "push") == cursor
    again = sync.export_delta(owner=OWNER, since=cursor, cfg=world.dev_cfg, store=world.dev)
    assert len(again["tombstones"]) == 3, "거절된 삭제 표식이 다음 동기화에서 사라졌다"
    assert all(world.has(world.hub, nid) for nid in ids), "허브는 아직 노드를 갖고 있다"

    monkeypatch.setattr(http_server, "MAX_BODY", size)
    done = sync.push_local(world.dev, world.dev_cfg, owner=OWNER, remote=world.remote)
    assert done["deletes"] == 3 and done["cursor"] == bundle["next_cursor"], done
    assert sync.get_cursor(world.dev, "push") == bundle["next_cursor"]
    assert not any(world.has(world.hub, nid) for nid in ids)


def test_a_refused_document_chunk_keeps_the_docs_cursor(world, monkeypatch):
    from api import docstore as ds
    ds.put_doc(world.dev, owner=OWNER, doc_id="doc:overlimit", title="Over limit", text="한 줄. " * 40)
    cursor = sync.get_cursor(world.dev, "docs-push")
    monkeypatch.setattr(http_server, "MAX_BODY", 256)
    with pytest.raises(syncclient.SyncError) as err:
        sync.push_docs(world.dev, world.dev_cfg, owner=OWNER, remote=world.remote)
    assert "(413)" in str(err.value), str(err.value)
    assert sync.get_cursor(world.dev, "docs-push") == cursor

    monkeypatch.setattr(http_server, "MAX_BODY", 4 * 1024 * 1024)
    done = sync.push_docs(world.dev, world.dev_cfg, owner=OWNER, remote=world.remote)
    assert done["sent"] == 1 and done["remote"]["applied"] + done["remote"]["updated"] >= 1, done
    assert sync.get_cursor(world.dev, "docs-push") > cursor
