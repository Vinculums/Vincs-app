# -*- coding: utf-8 -*-
from __future__ import annotations

import json

import pytest

from api import docsync, sync
from tests.core.test_sync_chunk_parts import doc, edge, node, tomb, wire
from tests.core.test_sync_orchestrator import _MetaStore
from vinc_mcp import hub_http


def items(chunk: dict) -> int:
    return sum(len(chunk.get(k) or []) for k in ("nodes", "edges", "tombstones", "edge_tombstones"))


def ends_inside(chunks: list[dict]) -> bool:
    for ch in chunks:
        have = {n["id"] for n in ch["nodes"]}
        if not all(e["from"] in have and e["to"] in have for e in ch["edges"]):
            return False
    return True


def test_node_chunks_stop_at_the_item_cap(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 100)
    nodes = [node(i) for i in range(450)]
    assert sum(len(json.dumps(n)) for n in nodes) < sync.CHUNK_BYTES, "바이트로는 한 청크에 들어가는 번들이어야 한다"
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": []})
    assert [len(c["nodes"]) for c in chunks] == [100, 100, 100, 100, 50]
    assert [n for c in chunks for n in c["nodes"]] == nodes


def test_edges_that_complete_inside_a_node_chunk_count_toward_its_cap(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 100)
    nodes = [node(i) for i in range(300)]
    edges_ = [edge(i, i + 1) for i in range(299)]
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": edges_})
    assert all(items(c) <= 100 for c in chunks), [items(c) for c in chunks]
    assert ends_inside(chunks)
    assert sorted(e["from"] + e["to"] for c in chunks for e in c["edges"]) == sorted(e["from"] + e["to"] for e in edges_)
    seen: set[str] = set()
    kept_in_node_chunks = 0
    for c in chunks:
        ids = {n["id"] for n in c["nodes"]}
        if not ids & seen:
            kept_in_node_chunks += len(c["edges"])
        seen |= ids
    boundaries = len(chunks)
    assert kept_in_node_chunks >= 299 - boundaries, "청크 안에서 갖춰지는 엣지가 넘침 청크로 밀려났다"


def test_a_spill_chunk_counts_the_resent_endpoints(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 100)
    nodes = [node(i) for i in range(300)]
    edges_ = [edge(i, i + 150) for i in range(150)]
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": edges_})
    spill = [c for c in chunks if c["edges"]]
    assert len(spill) >= 5
    assert all(items(c) <= 100 for c in chunks), [items(c) for c in chunks]
    assert ends_inside(chunks)
    assert sorted(e["from"] for c in spill for e in c["edges"]) == sorted(e["from"] for e in edges_)


def test_the_item_cap_leaves_the_byte_cap_in_force(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 1000)
    nodes = [node(i, pad=3000) for i in range(60)]
    whole = sum(len(json.dumps(n)) for n in nodes)
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": []}, limit=whole // 4)
    assert len(chunks) >= 4
    assert all(sum(len(json.dumps(n)) for n in c["nodes"]) <= whole // 4 for c in chunks)


def own_tomb(i: int) -> dict:
    return {"node_id": f"concept:n{i:04d}", "label": "Concept", "deleted_at": "2026-11-14T00:00:00.000Z",
            "rev": 2, "_seq": i}


def holder(chunks: list[dict], key: str, ident, field: str) -> list[int]:
    return [i for i, c in enumerate(chunks) if any(x[field] == ident for x in c.get(key) or [])]


def test_a_node_and_its_tombstone_share_a_chunk_at_any_layout(monkeypatch):
    nodes = [node(i, pad=300) for i in range(12)]
    recreated = [3, 4, 9]
    loose = [tomb(i) for i in range(40, 44)]
    bundle = {"nodes": nodes, "edges": [edge(i, i + 1) for i in range(11)],
              "tombstones": [own_tomb(i) for i in recreated] + loose}
    for limit, cap in ((10**9, 1000), (1500, 1000), (700, 1000), (10**9, 3), (900, 2), (250, 1)):
        monkeypatch.setattr(sync, "CHUNK_ITEMS", cap)
        chunks = sync.chunk_bundle(bundle, limit=limit)
        for i in recreated:
            nid = f"concept:n{i:04d}"
            home = holder(chunks, "nodes", nid, "id")
            assert holder(chunks, "tombstones", nid, "node_id") and \
                set(holder(chunks, "tombstones", nid, "node_id")) <= set(home), (limit, cap, i)
            assert len(holder(chunks, "tombstones", nid, "node_id")) == 1, "표식은 한 번만 간다"
        assert sorted(t["node_id"] for c in chunks for t in c.get("tombstones") or []) == \
            sorted(t["node_id"] for t in bundle["tombstones"])
        first_node = next(i for i, c in enumerate(chunks) if c["nodes"])
        for t in loose:
            assert holder(chunks, "tombstones", t["node_id"], "node_id")[0] <= first_node, (limit, cap)


def test_the_item_cap_does_not_split_a_node_from_its_tombstone(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK_ITEMS", 3)
    nodes = [node(i) for i in range(6)]
    chunks = sync.chunk_bundle({"nodes": nodes, "edges": [], "tombstones": [own_tomb(2), own_tomb(3)]})
    assert [[n["id"][-1] for n in c["nodes"]] for c in chunks] == [["0", "1"], ["2"], ["3", "4"], ["5"]]
    assert [[t["node_id"][-1] for t in c.get("tombstones") or []] for c in chunks] == [[], ["2"], ["3"], []]
    assert all(items(c) <= 3 for c in chunks)


def test_a_tombstone_with_no_node_in_the_bundle_stays_a_marker(monkeypatch):
    chunks = sync.chunk_bundle({"nodes": [node(0)], "edges": [], "tombstones": [tomb(7)]})
    assert len(chunks) == 1 and chunks[0]["nodes"] == [node(0)] and chunks[0]["tombstones"] == [tomb(7)]


def test_a_chunk_the_hub_cannot_take_is_named_and_left_out(monkeypatch):
    monkeypatch.setattr(hub_http, "MAX_BODY", 4000)
    bundle = {"nodes": [node(1, pad=1800), node(2, pad=1800)], "edges": [edge(1, 2)]}
    chunks = sync.chunk_bundle(bundle, limit=2500)
    assert len(chunks) == 3 and wire(chunks[2]) > 4000 >= max(wire(c) for c in chunks[:2])

    held: list[dict] = []
    sendable = sync.chunk_bundle(bundle, limit=2500, held=held)
    assert sendable == chunks[:2]
    assert len(held) == 1
    h = held[0]
    assert h["bytes"] == wire(chunks[2]) and h["limit"] == 4000
    assert h["edges"] == ["concept:n0001 -relates_to-> concept:n0002"]
    assert h["nodes"] == ["concept:n0001", "concept:n0002"]
    assert "concept:n0001 -relates_to-> concept:n0002" in h["error"] and f"{h['bytes']:,}" in h["error"]
    assert "4,000" in h["error"] and "stays queued" in h["error"]


def test_a_chunk_that_fits_the_hub_is_never_held(monkeypatch):
    monkeypatch.setattr(hub_http, "MAX_BODY", 4000)
    held: list[dict] = []
    chunks = sync.chunk_bundle({"nodes": [node(1, pad=2500)], "edges": []}, limit=1000, held=held)
    assert held == [] and len(chunks) == 1


def test_each_document_is_encoded_once_per_push(monkeypatch):
    monkeypatch.setattr(hub_http, "MAX_BODY", 6000)
    docs = [doc(f"doc:d{i}", "본문 " * 200) for i in range(5)] + [doc("doc:big", "가" * 4000)]
    payload = {"docs": docs, "tombstones": [], "cursor": 9}
    once = sum(len(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) for d in docs)
    monkeypatch.setattr(docsync, "export_docs", lambda store, owner, since: payload)
    monkeypatch.setattr(sync, "_send_docs_again", lambda *a, **k: None)
    sent = []
    remote = type("R", (), {"docs_push": lambda self, ch: sent.append(ch) or {}})()

    encoded = []
    real = json.dumps

    def counting(obj, *a, **k):
        out = real(obj, *a, **k)
        encoded.append(len(out.encode("utf-8")))
        return out
    monkeypatch.setattr(json, "dumps", counting)
    out = sync.push_docs(_MetaStore(), None, owner="user:local", remote=remote)
    monkeypatch.setattr(json, "dumps", real)

    assert [t["doc_id"] for t in out["too_large"]] == ["doc:big"]
    assert sorted(d["doc_id"] for ch in sent for d in ch["docs"]) == [f"doc:d{i}" for i in range(5)]
    assert sum(encoded) <= once * 1.1, f"문서가 한 번보다 많이 인코딩됐다: {sum(encoded)} / {once}"
