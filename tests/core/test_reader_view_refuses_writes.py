from __future__ import annotations

import time

import pytest

from api.graph_loading import ReadControl
from store.backend import ReadOnlyError
from store.embedded_backend import import_driver

_DRIVER, _NAME = import_driver()
pytestmark = pytest.mark.skipif(_DRIVER is None, reason="embedded driver not installed")

WRITES = [
    "CREATE (:Chunk {chunk_id:'x', owner_id:'u', text:'x'})",
    "MERGE (c:Chunk {chunk_id:'c1'}) RETURN c.chunk_id",
    "MATCH (c:Chunk {chunk_id:'c1'}) SET c.text = 'changed'",
    "MATCH (c:Chunk {chunk_id:'c1'}) DELETE c",
    "MATCH (c:Chunk {chunk_id:'c1'}) DETACH DELETE c",
    "CALL CREATE_FTS_INDEX('Chunk','reader_fts',['text'])",
    "CALL DROP_FTS_INDEX('Chunk','reader_fts')",
    "BEGIN TRANSACTION",
]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    s = open_store(cfg)
    s.provision(dim=cfg.embedding_dim)
    s.run("CREATE (:Chunk {chunk_id:'c1', owner_id:'u', text:'alpha'})")
    yield s
    s.close()


@pytest.fixture
def reader(store):
    sent = []

    def writer(label, fn, timeout):
        sent.append(label)
        return {"job": label}

    rv = store.reader_view(writer=writer)
    rv.sent = sent
    yield rv
    rv.close()


@pytest.mark.parametrize("query", WRITES)
def test_reader_view_refuses_write_statements(store, reader, query):
    with pytest.raises(ReadOnlyError, match="reader view"):
        reader.run(query)
    rows = store.run("MATCH (c:Chunk) RETURN c.chunk_id AS id, c.text AS t ORDER BY id")
    assert rows == [{"id": "c1", "t": "alpha"}]


def test_reader_view_still_reads_and_sends_index_jobs_to_the_write_point(store, reader):
    rows = reader.run("MATCH (c:Chunk) WHERE c.owner_id = $o RETURN c.chunk_id AS id", {"o": "u"})
    assert rows == [{"id": "c1"}]
    assert reader.run("CALL SHOW_TABLES() RETURN name AS n")
    assert reader.ensure_search_indexes(dim=8) == {"job": "search.index"}
    assert reader.sent == ["search.index"]
    with reader.graph_snapshot_scope(ReadControl(time.monotonic() + 30)):
        assert reader.run("MATCH (c:Chunk) RETURN count(c) AS n") == [{"n": 1}]
    assert reader.run("MATCH (c:Chunk) RETURN c.text AS t") == [{"t": "alpha"}]
