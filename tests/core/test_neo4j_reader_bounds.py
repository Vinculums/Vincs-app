from __future__ import annotations

import inspect
import os
import re
import sys
import time
import types

import pytest

from api.graph_loading import ReadControl
from store import neo4j_backend as N
from store.backend import ReadOnlyError
from store.embedded_backend import import_driver

URI = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
needs_neo4j = pytest.mark.skipif(not URI, reason="VINC_CONFORMANCE_NEO4J_URI is not set")
_WRITE_WORD = re.compile(r"\b(CREATE|MERGE|SET|DELETE|createLabel)\b")

WRITES = [
    "CREATE (:Chunk {chunk_id:'x', owner_id:'u', text:'x'})",
    "MERGE (c:Chunk {chunk_id:'c1'}) RETURN c.chunk_id",
    "MATCH (c:Chunk {chunk_id:'c1'}) SET c.text = 'changed'",
    "MATCH (c:Chunk {chunk_id:'c1'}) DELETE c",
]
WRITING_CALL = {
    "embedded": "CALL CREATE_FTS_INDEX('Chunk','reader_fts',['text'])",
    "neo4j": "CALL db.createLabel('ReaderProbe')",
}
READ = "MATCH (c:Chunk {chunk_id:'c1'}) RETURN c.chunk_id AS id"


class _CodeError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Rec(dict):
    def data(self):
        return dict(self)


class _Res(list):
    def single(self):
        return self[0] if self else None


class _Engine:
    def __init__(self):
        self.driver_kw = {}
        self.runs = []
        self.begins = []
        self.fail = None

    def answer(self, text, mode, timeout=None):
        self.runs.append((text, mode, timeout))
        if "AS fenced" in text:
            return _Res([_Rec(fenced=1)])
        if "RETURN ok" in text:
            return _Res([_Rec(ok=True, holder="me", expires=0)])
        if self.fail is not None:
            raise self.fail
        if mode == "READ" and _WRITE_WORD.search(text):
            raise _CodeError("Neo.ClientError.Statement.AccessMode")
        return _Res([_Rec(id="c1")])

    def verify_connectivity(self):
        pass

    def get_server_info(self):
        return types.SimpleNamespace(agent="Neo4j/2026.01.4")

    def session(self, **kw):
        return _Session(self, kw.get("default_access_mode", "WRITE"))

    def close(self):
        pass


class _Tx:
    def __init__(self, engine, mode, timeout):
        self._e, self._mode, self._timeout = engine, mode, timeout

    def run(self, query, params=None):
        return self._e.answer(query, self._mode, self._timeout)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class _Session:
    def __init__(self, engine, mode):
        self._e, self._mode = engine, mode

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def close(self):
        pass

    def run(self, query, params=None, **_kw):
        return self._e.answer(getattr(query, "text", query), self._mode, getattr(query, "timeout", None))

    def execute_write(self, work):
        return work(_Tx(self._e, "WRITE", None))

    def begin_transaction(self, timeout=None, **_kw):
        self._e.begins.append(timeout)
        return _Tx(self._e, self._mode, timeout)


@pytest.fixture
def engine(monkeypatch):
    e = _Engine()

    def driver(*_a, **kw):
        e.driver_kw = kw
        return e

    m = types.ModuleType("neo4j")
    m.__path__ = []
    m.GraphDatabase = types.SimpleNamespace(driver=driver)
    m.NotificationMinimumSeverity = types.SimpleNamespace(OFF="OFF")
    m.READ_ACCESS, m.WRITE_ACCESS = "READ", "WRITE"
    m.Query = lambda text, timeout=None: types.SimpleNamespace(text=text, timeout=timeout)
    g = types.ModuleType("neo4j.graph")
    g.Node, g.Relationship, g.Path = (type(n, (), {}) for n in ("Node", "Relationship", "Path"))
    m.graph = g
    monkeypatch.setitem(sys.modules, "neo4j", m)
    monkeypatch.setitem(sys.modules, "neo4j.graph", g)
    return e


def _fake_store(**kw):
    return N.Neo4jBackend("bolt://fake:7687", user="neo4j", password="x", heartbeat=False, **kw)


def _live_store(**kw):
    return N.Neo4jBackend(URI, user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                          password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"], heartbeat=False, **kw)


def _embedded_store(tmp_path, monkeypatch):
    if import_driver()[0] is None:
        pytest.skip("embedded driver not installed")
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    s = open_store(cfg)
    s.provision(dim=cfg.embedding_dim)
    return s


@pytest.fixture(params=["embedded", "neo4j"])
def reader(request, tmp_path, monkeypatch):
    if request.param == "embedded":
        store = _embedded_store(tmp_path, monkeypatch)
    elif URI:
        store = _live_store()
    else:
        request.getfixturevalue("engine")
        store = _fake_store()
    store.run("MERGE (c:Chunk {chunk_id:'c1'}) SET c.owner_id = 'u', c.text = 'alpha'")
    rv = store.reader_view()
    rv.engine_name = request.param
    yield rv
    rv.close()
    if request.param == "neo4j" and URI:
        store.run("MATCH (c:Chunk {chunk_id:'c1'}) DETACH DELETE c")
    store.close()


def test_reader_view_refuses_writes_and_still_reads(reader):
    for query in WRITES + [WRITING_CALL[reader.engine_name]]:
        with pytest.raises(ReadOnlyError, match="write refused on a reader view"):
            reader.run(query)
    assert reader.run(READ) == [{"id": "c1"}]
    with reader.request_read_scope():
        assert reader.run(READ) == [{"id": "c1"}]
    with reader.graph_snapshot_scope(ReadControl(time.monotonic() + 30)):
        assert reader.run(READ) == [{"id": "c1"}]


def test_neo4j_reader_view_has_only_read_entry_points(engine):
    rv = _fake_store().reader_view()
    for name in ("write_batch", "tx", "provision", "current_batch", "schedule_search_indexes",
                 "drop_vector_index", "drop_search_indexes", "try_acquire", "_heartbeat",
                 "writer_state", "_driver", "session"):
        assert not hasattr(rv, name), name
    for name in ("run", "fulltext_search", "vector_search", "exact_search", "reach", "path",
                 "neighbors", "search", "explain", "profile", "request_read_scope",
                 "graph_snapshot_scope", "close"):
        assert callable(getattr(rv, name)), name


def test_neo4j_reader_session_is_read_access_and_the_engine_refuses_a_slipped_call(engine, monkeypatch):
    store = _fake_store()
    rv = store.reader_view()
    engine.runs.clear()
    assert rv.run(READ) == [{"id": "c1"}]
    assert [(t, m) for t, m, _ in engine.runs] == [(READ, "READ")]
    monkeypatch.setattr(N, "_is_neo4j_write", lambda q: False)
    with pytest.raises(ReadOnlyError, match="write refused on a reader view"):
        rv.run(WRITING_CALL["neo4j"])
    assert engine.runs[-1][:2] == (WRITING_CALL["neo4j"], "READ")
    assert not any("RETURN ok" in t for t, _, _ in engine.runs)


def test_neo4j_driver_and_every_query_carry_timeouts(engine):
    default = inspect.signature(N.inspect_database).parameters["timeout_s"].default
    assert default == N.DEFAULT_TIMEOUT_S == 8.0
    store = _fake_store()
    assert engine.driver_kw["connection_timeout"] == default
    assert engine.driver_kw["connection_acquisition_timeout"] == default
    engine.runs.clear()
    store.run(READ)
    assert engine.runs[-1] == (READ, "WRITE", default)
    engine.begins.clear()
    store.run("CREATE (:Probe {k: 1})")
    with store.write_batch():
        store.run("CREATE (:Probe {k: 2})")
    with store.tx() as tx:
        tx.run("CREATE (:Probe {k: 3})")
    assert engine.begins == [default, default, default]
    rv = store.reader_view()
    rv.run(READ)
    assert engine.runs[-1] == (READ, "READ", default)
    with rv.graph_snapshot_scope(ReadControl(time.monotonic() + 3)):
        rv.run(READ)
        assert 0 < engine.runs[-1][2] <= 3
        store.run("CREATE (:Probe {k: 4})")
        assert 0 < engine.begins[-1] <= 3
    rv.run(READ)
    assert engine.runs[-1][2] == default
    with pytest.raises(TimeoutError):
        with rv.graph_snapshot_scope(ReadControl(time.monotonic() - 1)):
            rv.run(READ)
    _fake_store(timeout_s=2.5)
    assert engine.driver_kw["connection_timeout"] == 2.5
    assert engine.driver_kw["connection_acquisition_timeout"] == 2.5


def test_neo4j_timed_out_query_is_a_timeout_error_with_the_statement_label(engine):
    store = _fake_store()
    rv = store.reader_view()
    engine.fail = _CodeError("Neo.ClientError.Transaction.TransactionTimedOutClientConfiguration")
    with pytest.raises(TimeoutError, match=r"^MATCH timeout after 8s$"):
        rv.run(READ)
    with pytest.raises(TimeoutError, match=r"^CREATE timeout after 8s$"):
        store.run("CREATE (:Probe {k: 1})")
    with pytest.raises(TimeoutError, match=r"^MATCH timeout after 8s$"):
        with store.tx() as tx:
            tx.run(READ)
    with pytest.raises(TimeoutError, match=r"^CREATE timeout after 8s$"):
        with store.write_batch():
            store.run("CREATE (:Probe {k: 2})")


@needs_neo4j
def test_live_neo4j_reader_times_out_with_the_statement_label():
    store = _live_store(writer=False, timeout_s=0.5)
    try:
        rv = store.reader_view()
        with pytest.raises(ReadOnlyError, match="write refused on a reader view"):
            rv.run("CREATE (:ReaderProbe)")
        with pytest.raises(TimeoutError, match=r"^UNWIND timeout after 0.5s$"):
            rv.run("UNWIND range(1, 2000000000) AS x WITH x WHERE x % 7 = 3 RETURN count(x) AS n")
    finally:
        store.close()
