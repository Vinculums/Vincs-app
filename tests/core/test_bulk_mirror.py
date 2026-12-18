# -*- coding: utf-8 -*-
from __future__ import annotations

import threading

import pytest

from api import bulk_import, bulk_mirror, encoder_client, fragment, node_mirror, query, type_activation
from engines import mentions_link
from store import StoreConfig, bulk_csv, open_store, pkns


def _open_store(tmp_path, name: str, *, dim: int = 4):
    st = open_store(StoreConfig(data_dir=str(tmp_path / f"{name}.db")))
    assert st is not None
    st.migrate(dim=dim)
    return st


def _fake_dense(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        low = t.lower()
        v = [
            1.0 if "alpha" in low else 0.1,
            1.0 if "quantum" in low else 0.1,
            1.0 if "alice" in low else 0.1,
            min(1.0, len(t) / 200.0),
        ]
        norm = sum(x * x for x in v) ** 0.5
        out.append([x / norm for x in v])
    return out


def _fake_colbert(texts: list[str]) -> list[str]:
    return [f"CB:{len(t)}:{t[:8]}" for t in texts]


def _sample_fragment() -> dict:
    return {
        "nodes": [
            {"id": "concept:alpha", "type": "concept", "title": "Alpha Engine",
             "one_liner": "Fast bulk engine\nwith multiline", "domain": "eng/core"},
            {"id": "decision:quantum", "type": "decision", "title": "Quantum Policy",
             "domain": "eng/policy", "props": {"valid_from": "2026-01-01", "rule": "use csv"}},
            {"id": "record:metric-1", "type": "record", "title": "Bench Metric",
             "domain": "eng/core", "props": {"note": "alpha p99 10ms"}},
            {"id": "episode:ep-1", "type": "episode", "title": "Release Day",
             "date": "2026-04-01", "summary": "Shipped alpha engine", "domain": "eng/core"},
            {"id": "entity:alice", "type": "engineer", "title": "Alice",
             "domain": "org/people", "tags": ["lead,core"], "props": {"role": "architect"}},
        ],
        "edges": [
            {"type": "about", "from": "decision:quantum", "to": "concept:alpha"},
            {"type": "owns", "from": "entity:alice", "to": "concept:alpha"},
        ],
    }


def test_bulk_fill_mirror_single_pass_parity_with_node_mirror(tmp_path, monkeypatch):
    monkeypatch.setattr(type_activation, "now", lambda: "2026-04-01T00:00:00.000Z")
    owner = "u1"
    st_ref = _open_store(tmp_path, "ref")
    st_bulk = _open_store(tmp_path, "bulk")
    try:
        frag = _sample_fragment()
        fragment.merge_fragment({**frag, "owner": owner}, store=st_ref, arrival="test")
        mentions_link.relink_all(st_ref, owner=owner)

        ref_rows, _ = node_mirror.collect(st_ref, owner, with_tokens=True)
        for r, v in zip(ref_rows, _fake_dense([x["text"] for x in ref_rows])):
            r["emb"] = v
        node_mirror.replace(st_ref, ref_rows, "test-model", "rt-v1")
        ref_cb = [
            {"vid": node_mirror.vec_id(owner, r["id"]), "codes": c, "hash": node_mirror.colbert_hash(r["ctext"])}
            for r, c in zip(ref_rows, _fake_colbert([x["ctext"] for x in ref_rows]))
        ]
        node_mirror.set_colbert(st_ref, ref_cb, "books-v1")

        bulk_import.bulk_import_fragment(frag, store=st_bulk, owner=owner, relink=True, origin="test")
        copy_calls: list[tuple[str, int]] = []
        orig_copy = bulk_csv.copy_nodes

        def _spy_copy(st, tbl, rows, **kw):
            copy_calls.append((tbl, len(rows)))
            return orig_copy(st, tbl, rows, **kw)

        orig_run = st_bulk.run
        colbert_updates = 0

        def _spy_run(q, params=None, **kw):
            nonlocal colbert_updates
            if isinstance(q, str) and "SET n.colbert" in q:
                colbert_updates += 1
            return orig_run(q, params, **kw)

        monkeypatch.setattr(bulk_csv, "copy_nodes", _spy_copy)
        monkeypatch.setattr(st_bulk, "run", _spy_run)

        rep = bulk_mirror.bulk_fill_mirror(
            st_bulk,
            owner=owner,
            model="test-model",
            encoder_runtime="rt-v1",
            encode_dense=_fake_dense,
            encode_colbert=_fake_colbert,
            colbert_books="books-v1",
            include_colbert=True,
            batch_size=2,
            threads=2,
        )
        assert rep["executed"] is True
        assert rep["bulk_csv"] is True
        assert rep["rows"] == len(ref_rows)
        assert rep["colbert_rows"] == len(ref_rows)
        assert rep["index_ok"] is True
        assert copy_calls == [("NodeVec", len(ref_rows))]
        assert colbert_updates == 0

        q_nv = (
            "MATCH (n:NodeVec) RETURN n.vec_id AS v, n.node_id AS nid, n.kind AS k, "
            "n.owner_id AS o, n.title AS t, n.text AS tx, n.model AS m, "
            "n.encoder_runtime AS rt, n.colbert AS cb, n.colbert_books AS b, "
            "n.colbert_hash AS h ORDER BY n.vec_id"
        )
        assert st_bulk.run(q_nv, raw=True) == st_ref.run(q_nv, raw=True)

        qvec = _fake_dense(["Alpha Engine"])[0]
        hits_ref = st_ref.search("node_vector", qvec, top_k=5)
        hits_bulk = st_bulk.search("node_vector", qvec, top_k=5)
        assert [h["id"] for h in hits_bulk] == [h["id"] for h in hits_ref]
        assert "concept:alpha" in [h["id"] for h in hits_bulk[:3]]

        s_ref = query.search("Alpha", store=st_ref, owner=owner, top_k=5)
        s_bulk = query.search("Alpha", store=st_bulk, owner=owner, top_k=5)
        assert [r["id"] for r in s_bulk.get("results", [])] == [r["id"] for r in s_ref.get("results", [])]
    finally:
        st_ref.close()
        st_bulk.close()


def test_length_sorted_batching_groups_similar_lengths_and_preserves_order():
    texts = ["x" * 1000, "ab", "y" * 800, "a", "z" * 900, "abc"]
    seen_batches: list[list[int]] = []

    def _enc(batch: list[str]) -> list[str]:
        seen_batches.append([len(t) for t in batch])
        return [f"enc:{t}" for t in batch]

    out = bulk_mirror._run_length_sorted(texts, _enc, batch_size=2, threads=2)
    assert out == [f"enc:{t}" for t in texts]
    assert sorted(seen_batches) == [[1, 2], [3, 800], [900, 1000]]


def test_http_batch_encoder_path_and_runtime_drift_guard(tmp_path, monkeypatch):
    owner = "u1"
    st = _open_store(tmp_path, "http")
    try:
        bulk_import.bulk_import_fragment(_sample_fragment(), store=st, owner=owner)
        calls: list[bool] = []

        def _fake_call(url, texts, kind, timeout, *, colbert=False):
            calls.append(colbert)
            out = {
                "encoder_runtime": "rt-http-1",
                "model": "http-model",
                "vectors": _fake_dense(texts),
            }
            if colbert:
                out["colbert"] = _fake_colbert(texts)
                out["colbert_books"] = "http-books"
            return out

        monkeypatch.setattr(encoder_client, "_encode_call", _fake_call)
        rep = bulk_mirror.bulk_fill_mirror(
            st,
            owner=owner,
            encode_url="http://127.0.0.1:9999",
            include_colbert=True,
            batch_size=3,
        )
        assert rep["backend"] == "http"
        assert rep["model"] == "http-model"
        assert rep["books"] == "http-books"
        assert rep["rows"] == rep["colbert_rows"] == 9
        assert any(calls) and any(not c for c in calls)

        step = {"n": 0}

        def _drift_call(url, texts, kind, timeout, *, colbert=False):
            step["n"] += 1
            return {
                "encoder_runtime": f"rt-{step['n']}",
                "model": "http-model",
                "vectors": _fake_dense(texts),
            }

        monkeypatch.setattr(encoder_client, "_encode_call", _drift_call)
        with pytest.raises(RuntimeError, match="runtime changed"):
            bulk_mirror.bulk_fill_mirror(
                st,
                owner=owner,
                encode_url="http://127.0.0.1:9999",
                include_colbert=False,
                batch_size=2,
            )
    finally:
        st.close()


def test_thread_local_onnx_encoder_uses_per_thread_instances_without_fork():
    created_tids: list[int] = []
    lock = threading.Lock()

    class _FakeEnc:
        def __init__(self):
            self.tid = threading.get_ident()
            with lock:
                created_tids.append(self.tid)

        def encode(self, texts, kind="passage"):
            assert threading.get_ident() == self.tid
            return _fake_dense(texts)

        def hidden(self, texts, kind="passage"):
            assert threading.get_ident() == self.tid
            return [t for t in texts]

    class _FakeCB:
        id = "tls-books"

        def project(self, h):
            return h

        def encode_codes(self, p):
            return p

    enc = bulk_mirror.ThreadLocalOnnxEncoder(
        "fake-model",
        batch=2,
        encoder_factory=_FakeEnc,
        colbert_factory=_FakeCB,
    )
    texts = [f"alpha node {i}" for i in range(12)]
    vecs = bulk_mirror._run_length_sorted(texts, enc.encode_dense, batch_size=2, threads=3)
    assert len(vecs) == 12
    assert 1 <= len(created_tids) <= 3
    assert len(set(created_tids)) == len(created_tids)
