import logging
import os
import random
import tempfile
import threading

import pytest

from store import embedded_backend as eb, pkns, vec_matrix
from store.vec_matrix import VecMatrixCache

_REAL_NP = vec_matrix.np
_DRIVER, _ = eb.import_driver()


@pytest.fixture(autouse=True, params=["numpy", "python"])
def impl(request, monkeypatch):
    if request.param == "numpy":
        if _REAL_NP is None:
            pytest.skip("numpy not installed")
    else:
        monkeypatch.setattr(vec_matrix, "np", None)
    return request.param


def _open(path):
    from store.backend import open_store
    from store.config import load_config
    s = open_store(load_config({"data_dir": path, "buffer_pool_mb": 64}))
    assert s is not None, eb.EmbeddedBackend.last_open_error
    return s


@pytest.fixture
def store_path():
    if _DRIVER is None:
        pytest.skip("embedded driver not installed")
    return os.path.join(tempfile.mkdtemp(), "s")


@pytest.fixture
def store(store_path):
    s = _open(store_path)
    s.provision(dim=4)
    try:
        s._load_ext("vector")
    except RuntimeError as exc:
        s.close()
        pytest.skip(f"vector extension unavailable: {str(exc)[:80]}")
    yield s
    s.close()


def _put(store, doc, vec, owner="o"):
    from api import docstore as ds
    assert ds.put_doc(store, owner=owner, text=f"{doc} body", doc_id=doc, title=doc,
                      link=False).get("executed")
    cid = store.run("MATCH (c:Chunk) WHERE c.doc_id = $d RETURN c.chunk_id AS id",
                    {"d": pkns.key(owner, doc)})[0]["id"]
    assert ds.apply_embeddings(store, doc, {cid: [vec]}, owner=owner).get("executed")
    return cid


def _vec(rng):
    return [rng.gauss(0, 1) for _ in range(4)]


def _fresh(store, table, owner):
    return VecMatrixCache(store._vec_matrix_batches, eb.matrix_generation).get(table, owner)


def _same(store, table, owner, rng):
    live = store._vec_cache.get(table, owner)
    fresh = _fresh(store, table, owner)
    assert sorted(live._state[0]) == sorted(fresh._state[0])
    for _ in range(8):
        q = _vec(rng)
        got = live.search(q, 5, fold_parent=table == "ChunkVec")
        want = fresh.search(q, 5, fold_parent=table == "ChunkVec")
        assert [i for i, _ in got] == [i for i, _ in want]
        assert [s for _, s in got] == pytest.approx([s for _, s in want], abs=1e-6)


def test_default_budget_keeps_both_measured_matrices(monkeypatch):
    monkeypatch.delenv("VINC_VEC_MATRIX_MB", raising=False)
    monkeypatch.setattr(vec_matrix, "_available_bytes", lambda: 8 << 30)
    assert vec_matrix.budget_bytes() >= 2 << 30
    monkeypatch.setattr(vec_matrix, "_available_bytes", lambda: None)
    assert vec_matrix.budget_bytes() >= (240 + 160) << 20
    monkeypatch.setattr(vec_matrix, "_available_bytes", lambda: 1 << 30)
    assert vec_matrix.budget_bytes() >= (240 + 160) << 20
    monkeypatch.setenv("VINC_VEC_MATRIX_MB", "64")
    assert vec_matrix.budget_bytes() == 64 << 20


def _rows_loader(n):
    rng = random.Random(3)
    rows = [(f"v{i}", [rng.gauss(0, 1) for _ in range(16)]) for i in range(n)]

    def loader(table, owner, conn):
        yield [i for i, _ in rows], [e for _, e in rows], {}
    return loader


def test_an_oversized_matrix_warns_and_does_not_thrash(caplog):
    cache = VecMatrixCache(_rows_loader(200), lambda t, o: 0, budget=1)
    with caplog.at_level(logging.WARNING, logger="vinc.store.vec_matrix"):
        first = cache.get("NodeVec", "a")
        assert cache.get("NodeVec", "a") is first
    assert cache.builds == 1
    assert any("budget" in r.getMessage() for r in caplog.records)
    cache.get("ChunkVec", "a")
    cache.get("NodeVec", "a")
    built = cache.builds
    for _ in range(4):
        cache.get("NodeVec", "a")
        cache.get("ChunkVec", "a")
    assert cache.builds == built


def test_a_rebuild_is_swapped_in_whole_while_other_searches_run():
    gate = threading.Event()
    started = threading.Event()
    gen = {"n": 0}
    rng = random.Random(5)
    rows = [(f"v{i}", [rng.gauss(0, 1) for _ in range(8)]) for i in range(50)]

    def loader(table, owner, conn):
        yield [i for i, _ in rows[:25]], [e for _, e in rows[:25]], {}
        if owner == "slow":
            started.set()
            assert gate.wait(10)
        yield [i for i, _ in rows[25:]], [e for _, e in rows[25:]], {}
    cache = VecMatrixCache(loader, lambda t, o: gen["n"])
    fast = cache.get("NodeVec", "fast")
    worker = threading.Thread(target=cache.get, args=("NodeVec", "slow"))
    worker.start()
    assert started.wait(10)
    assert cache.get("NodeVec", "fast") is fast
    assert ("NodeVec", "slow") not in cache.keys()
    gate.set()
    worker.join(10)
    slow = cache.get("NodeVec", "slow")
    assert len(slow) == 50 and len(fast) == 50


class _FakeTable:
    def __init__(self, rng, n=120):
        self.rows = {f"v{i}": {"e": [rng.gauss(0, 1) for _ in range(8)], "parent_id": f"c{i // 2}",
                               "doc_key": f"d{i % 7}"} for i in range(n)}
        self.gen = 0
        self.log = []

    def loader(self, table, owner, conn):
        ids = list(self.rows)
        yield ids, [self.rows[i]["e"] for i in ids], {
            "parent_id": [self.rows[i]["parent_id"] for i in ids],
            "doc_key": [self.rows[i]["doc_key"] for i in ids]}

    def changes(self, table, owner, since, now):
        merged = {"ids": set(), "parents": set(), "docs": set()}
        for g, spec in self.log:
            if since < g <= now:
                for k in merged:
                    merged[k].update(spec.get(k, ()))
        return merged

    def fetch(self, table, owner, spec, conn):
        ids = [i for i, r in self.rows.items() if i in spec["ids"]
               or r["parent_id"] in spec["parents"] or r["doc_key"] in spec["docs"]]
        return ids, [self.rows[i]["e"] for i in ids], {
            "parent_id": [self.rows[i]["parent_id"] for i in ids],
            "doc_key": [self.rows[i]["doc_key"] for i in ids]}

    def write(self, **spec):
        self.gen += 1
        self.log.append((self.gen, spec))


def test_incremental_matrix_matches_a_fresh_build_in_memory():
    rng = random.Random(11)
    t = _FakeTable(rng)
    cache = VecMatrixCache(t.loader, lambda tb, o: t.gen, changes=t.changes, fetch=t.fetch)
    m = cache.get("ChunkVec", "o")
    t.rows["v3"]["e"] = [rng.gauss(0, 1) for _ in range(8)]
    t.rows["new"] = {"e": [rng.gauss(0, 1) for _ in range(8)], "parent_id": "cx", "doc_key": "dx"}
    t.write(ids={"v3", "new"})
    for vid in [i for i, r in t.rows.items() if r["doc_key"] == "d2"]:
        del t.rows[vid]
    t.write(docs={"d2"})
    for vid in [i for i, r in t.rows.items() if r["parent_id"] == "c10"]:
        del t.rows[vid]
    t.write(parents={"c10"})
    assert cache.get("ChunkVec", "o") is m
    assert cache.builds == 1 and cache.deltas == 1
    fresh = VecMatrixCache(t.loader, lambda tb, o: t.gen).get("ChunkVec", "o")
    assert sorted(m._state[0]) == sorted(fresh._state[0])
    for _ in range(10):
        q = [rng.gauss(0, 1) for _ in range(8)]
        for fold in (False, True):
            got, want = m.search(q, 7, fold_parent=fold), fresh.search(q, 7, fold_parent=fold)
            assert [i for i, _ in got] == [i for i, _ in want]
            assert [x for _, x in got] == pytest.approx([x for _, x in want], abs=1e-6)


def test_a_store_matrix_follows_mixed_writes_commit_and_rollback(store):
    from api import docstore
    rng = random.Random(23)
    docs = {f"d{i}": _put(store, f"d{i}", _vec(rng)) for i in range(6)}
    _put(store, "pd", _vec(rng), owner="p")
    store.vector_search(_vec(rng), 3, {"owner_id": "o"})
    store.vector_search(_vec(rng), 3)
    owned = store._vec_cache.get("ChunkVec", "o")
    built = store._vec_cache.builds
    _put(store, "d9", _vec(rng))
    _put(store, "d1", _vec(rng))
    docstore.delete_doc(store, "d2", owner="o")
    d3 = pkns.key("o", docs["d3"])
    d4 = pkns.key("o", docs["d4"])
    with store.write_batch():
        store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $id AND v.owner_id = $own DETACH DELETE v",
                  {"id": d3, "own": "o"})
    with pytest.raises(RuntimeError):
        with store.write_batch():
            store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $id AND v.owner_id = $own "
                      "DETACH DELETE v", {"id": d4, "own": "o"})
            raise RuntimeError("roll back")
    assert store._vec_cache.get("ChunkVec", "o") is owned
    _same(store, "ChunkVec", "o", rng)
    _same(store, "ChunkVec", None, rng)
    assert store._vec_cache.builds == built
    assert store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $c RETURN count(v) AS n",
                     {"c": d3})[0]["n"] == 0
    assert store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $c RETURN count(v) AS n",
                     {"c": d4})[0]["n"] == 1
    assert owned.matching({"parents": {d4}})


def test_a_rolled_back_write_leaves_the_matrix_unchanged(store):
    rng = random.Random(29)
    cid = _put(store, "da", _vec(rng))
    _put(store, "db", _vec(rng))
    m = store._vec_cache.get("ChunkVec", "o")
    before = sorted(m._state[0])
    built = store._vec_cache.builds
    with pytest.raises(RuntimeError):
        with store.write_batch():
            store.run("MERGE (v:ChunkVec {vec_id: $vid}) SET v.chunk_id = $cid, v.doc_id = $doc, "
                      "v.owner_id = $own, v.seq = $seq, v.embedding = $emb, "
                      "v.encoder_runtime = $runtime",
                      {"vid": cid + "#009", "cid": cid, "doc": pkns.key("o", "da"), "own": "o",
                       "seq": 9, "emb": _vec(rng), "runtime": ""})
            raise RuntimeError("roll back")
    assert store._vec_cache.get("ChunkVec", "o") is m
    assert sorted(m._state[0]) == before
    assert store._vec_cache.builds == built
    _same(store, "ChunkVec", "o", rng)


def test_the_node_mirror_applies_named_rows(store):
    from api import node_mirror
    rng = random.Random(31)
    row = lambda i: {"id": f"concept:{i}", "kind": "concept", "owner": "o", "title": i,
                     "text": i, "emb": _vec(rng)}
    node_mirror.replace(store, [row(str(i)) for i in range(8)], "m")
    store.node_vector_search(_vec(rng), 3, owner="o")
    m = store._vec_cache.get("NodeVec", "o")
    built = store._vec_cache.builds
    stale = [node_mirror.vec_id("o", "concept:2"), node_mirror.vec_id("o", "concept:5")]
    node_mirror.replace(store, [row("2"), row("x")], "m", stale=stale)
    assert store._vec_cache.get("NodeVec", "o") is m
    assert store._vec_cache.builds == built
    _same(store, "NodeVec", "o", rng)
    node_mirror.replace(store, [row("y")], "m")
    assert store._vec_cache.get("NodeVec", "o") is not m
    assert store._vec_cache.builds > built
    _same(store, "NodeVec", "o", rng)


def test_a_write_that_names_no_rows_rebuilds(store):
    rng = random.Random(37)
    cid = _put(store, "da", _vec(rng))
    store._vec_cache.get("ChunkVec", "o")
    built = store._vec_cache.builds
    store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $c SET v.embedding = $e",
              {"c": cid, "e": _vec(rng)})
    store._vec_cache.get("ChunkVec", "o")
    assert store._vec_cache.builds == built + 1
    _same(store, "ChunkVec", "o", rng)


def test_the_initial_load_streams_once_without_skip(store, monkeypatch):
    rng = random.Random(41)
    for i in range(3):
        _put(store, f"d{i}", _vec(rng))
    seen = []
    real = eb._Conn.execute

    def spy(self, query, parameters=None):
        if isinstance(query, str) and "ChunkVec" in query and "RETURN v.vec_id" in query:
            seen.append(query)
        return real(self, query, parameters)
    monkeypatch.setattr(eb._Conn, "execute", spy)
    store._vec_cache.invalidate("ChunkVec")
    if store._vec_cache.disk is not None:
        monkeypatch.setattr(store._vec_cache, "disk", None)
    m = store._vec_cache.get("ChunkVec", "o")
    assert len(m) == 3
    assert len(seen) == 1
    assert "SKIP" not in seen[0] and "ORDER BY" not in seen[0]
    assert m._state[0] == sorted(m._state[0])


def test_a_restart_with_the_same_generation_reads_the_disk_cache(store_path, impl):
    if impl != "numpy":
        pytest.skip("the disk cache holds numpy arrays")
    s = _open(store_path)
    try:
        s.provision(dim=4)
        try:
            s._load_ext("vector")
        except RuntimeError as exc:
            pytest.skip(f"vector extension unavailable: {str(exc)[:80]}")
        rng = random.Random(43)
        for i in range(4):
            _put(s, f"d{i}", _vec(rng))
        s.vector_search(_vec(rng), 3, {"owner_id": "o"})
        assert s._vec_cache.builds == 1
        before = sorted(s._vec_cache.get("ChunkVec", "o")._state[0])
    finally:
        s.close()
    s = _open(store_path)
    try:
        s._load_ext("vector")
        m = s._vec_cache.get("ChunkVec", "o")
        assert (s._vec_cache.builds, s._vec_cache.disk_hits) == (0, 1)
        assert sorted(m._state[0]) == before
        _same(s, "ChunkVec", "o", rng)
        s.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $c SET v.embedding = $e",
              {"c": s.run("MATCH (c:Chunk) RETURN c.chunk_id AS id LIMIT 1")[0]["id"],
               "e": _vec(rng)})
        assert not [n for n in os.listdir(store_path + ".vecmatrix") if n.startswith("ChunkVec.")]
    finally:
        s.close()
