from __future__ import annotations

import pytest

from api.docstore import delete_doc, put_doc
from store import pkns
from store.backend import StoreConfig, open_store


def _snapshot_doc(store, doc_id: str, owner: str = "tenant:alice") -> dict:
    dkey = pkns.key(owner, doc_id)
    meta = store.run(
        "MATCH (d:_DocMeta) WHERE d.doc_id = $id "
        "RETURN d.doc_id AS doc_id, d.title AS title, d.content_hash AS content_hash, "
        "d.chunk_count AS chunk_count",
        {"id": dkey},
    )
    chunks = store.run(
        "MATCH (c:Chunk) WHERE c.doc_id = $id "
        "RETURN c.chunk_id AS cid, c.text AS text ORDER BY c.chunk_index",
        {"id": dkey},
    )
    vecs = store.run(
        "MATCH (v:ChunkVec) WHERE v.doc_id = $id RETURN v.vec_id AS vid ORDER BY v.vec_id",
        {"id": dkey},
    )
    tomb = store.run(
        "MATCH (t:_DocTombstone) WHERE t.doc_id = $id RETURN t.doc_id AS doc_id",
        {"id": dkey},
    )
    return {"meta": meta, "chunks": chunks, "vecs": vecs, "tomb": tomb}


def _seed_doc(store, owner: str, doc_id: str, text: str, title: str = "Doc V1") -> dict:
    res = put_doc(store, owner=owner, doc_id=doc_id, title=title, text=text, link=False)
    assert res["executed"] is True
    dkey = pkns.key(owner, doc_id)
    cids = [
        r["cid"]
        for r in store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $id RETURN c.chunk_id AS cid ORDER BY c.chunk_index",
            {"id": dkey},
        )
    ]
    for cid in cids:
        ckey = pkns.key(owner, cid)
        store.run(
            "MERGE (v:ChunkVec {vec_id: $vid}) SET v.chunk_id = $vid, v.doc_id = $did, "
            "v.owner_id = $o, v.embedding = $emb",
            {"vid": ckey, "did": dkey, "o": owner, "emb": [1.0] + [0.0] * 7},
        )
    return _snapshot_doc(store, doc_id, owner)


@pytest.mark.parametrize(
    "needle",
    [
        "DETACH DELETE v",
        "DETACH DELETE c",
        "DELETE i",
        "MATCH (d:_DocMeta) WHERE d.doc_id = $id",
        "MERGE (t:_DocTombstone",
    ],
)
def test_delete_doc_fault_injection_is_atomic(tmp_path, monkeypatch, needle):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "db"), buffer_pool_mb=64))
    store.migrate(dim=8)
    try:
        owner = "tenant:alice"
        doc_id = "doc-atomic-del"
        before = _seed_doc(store, owner, doc_id, "Alpha IDENT_9001 beta gamma")
        orig_run = store.run
        fired = {"hit": False}

        def faulty_run(query, params=None, **kw):
            if not fired["hit"] and needle in query:
                fired["hit"] = True
                raise RuntimeError(f"injected failure on {needle}")
            return orig_run(query, params, **kw)

        monkeypatch.setattr(store, "run", faulty_run)
        with pytest.raises(RuntimeError, match="injected failure"):
            delete_doc(store, doc_id, owner=owner)
        monkeypatch.setattr(store, "run", orig_run)

        assert fired["hit"] is True
        after = _snapshot_doc(store, doc_id)
        assert after == before
        assert after["tomb"] == []

        done = delete_doc(store, doc_id, owner=owner)
        assert done["executed"] is True
        final = _snapshot_doc(store, doc_id)
        assert final["meta"] == []
        assert final["chunks"] == []
        assert final["vecs"] == []
        assert len(final["tomb"]) == 1
    finally:
        store.close()


@pytest.mark.parametrize(
    "needle",
    [
        "SET d.chunk_count = -1",
        "DETACH DELETE v",
        "DETACH DELETE c",
        "MERGE (c:Chunk",
        "MERGE (d:_DocMeta",
        "MATCH (t:_DocTombstone)",
    ],
)
def test_put_doc_rewrite_fault_injection_never_leaves_partial_state(tmp_path, monkeypatch, needle):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "db"), buffer_pool_mb=64))
    store.migrate(dim=8)
    try:
        owner = "tenant:alice"
        doc_id = "doc-atomic-put"
        before = _seed_doc(store, owner, doc_id, "Version one body text", title="Title V1")
        orig_run = store.run
        fired = {"hit": False}

        def faulty_run(query, params=None, **kw):
            if not fired["hit"] and needle in query:
                fired["hit"] = True
                raise RuntimeError(f"injected failure on {needle}")
            return orig_run(query, params, **kw)

        monkeypatch.setattr(store, "run", faulty_run)
        with pytest.raises(RuntimeError, match="injected failure"):
            put_doc(store, owner=owner, doc_id=doc_id, title="Title V2",
                    text="Version two replacement body text", link=False)
        monkeypatch.setattr(store, "run", orig_run)

        assert fired["hit"] is True
        after = _snapshot_doc(store, doc_id)
        assert after == before
        assert after["meta"][0]["chunk_count"] != -1
    finally:
        store.close()


def test_put_doc_tombstone_clear_failure_fails_put_and_logs(tmp_path, monkeypatch, capsys):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "db"), buffer_pool_mb=64))
    store.migrate(dim=8)
    try:
        owner = "tenant:alice"
        doc_id = "doc-tomb-reput"
        _seed_doc(store, owner, doc_id, "Initial text")
        assert delete_doc(store, doc_id, owner=owner)["executed"] is True
        before = _snapshot_doc(store, doc_id)
        assert before["meta"] == []
        assert len(before["tomb"]) == 1

        orig_run = store.run

        def fail_clear(query, params=None, **kw):
            if "MATCH (t:_DocTombstone)" in query and "DELETE t" in query:
                raise RuntimeError("tombstone delete failed")
            return orig_run(query, params, **kw)

        monkeypatch.setattr(store, "run", fail_clear)
        with pytest.raises(RuntimeError, match="tombstone delete failed"):
            put_doc(store, owner=owner, doc_id=doc_id, title="Reput", text="Resurrected", link=False)
        monkeypatch.setattr(store, "run", orig_run)

        err = capsys.readouterr().err
        assert doc_id in err
        assert "tombstone delete failed" in err

        after = _snapshot_doc(store, doc_id)
        assert after["meta"] == []
        assert len(after["tomb"]) == 1
    finally:
        store.close()
