import math
import os
import random
import tempfile

import pytest

from store import embedded_backend as eb, request_timing as timing, vec_matrix
from store.vec_matrix import VecMatrix, VecMatrixCache


DIM = 64
_REAL_NP = vec_matrix.np


@pytest.fixture(autouse=True, params=["numpy", "python"])
def impl(request, monkeypatch):
    if request.param == "numpy":
        if _REAL_NP is None:
            pytest.skip("numpy not installed")
    else:
        monkeypatch.setattr(vec_matrix, "np", None)
    return request.param


def test_factory_follows_numpy_availability(impl):
    kind = type(VecMatrix()).__name__
    assert kind == ("NpVecMatrix" if impl == "numpy" else "PyVecMatrix")


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (
        math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def _rows(seed=7, n=400):
    rng = random.Random(seed)
    q = [rng.gauss(0, 1) for _ in range(DIM)]
    rows = []
    for i in range(n):
        noise = rng.choice((0.3, 1.0, 3.0))
        rows.append({"id": f"v{i}", "kind": rng.choice(("concept", "record", "episode")),
                     "doc_id": f"d{i % 13}", "parent_id": f"c{i // 3}",
                     "e": [x + rng.gauss(0, noise) for x in q]})
    return q, rows


def _matrix(rows):
    m = VecMatrix()
    m.upsert([r["id"] for r in rows], [r["e"] for r in rows],
             {c: [r[c] for r in rows] for c in ("kind", "doc_id", "parent_id")})
    return m


def _ref(q, rows, k, pred=lambda r: True):
    scored = sorted(((_cos(q, r["e"]), r["id"]) for r in rows if pred(r)), reverse=True)
    return scored[:k]


@pytest.mark.parametrize("filt", [None, "kind", "doc"])
def test_recall_is_one_against_f32_cosine(filt):
    q, rows = _rows()
    m = _matrix(rows)
    kw, pred = {}, (lambda r: True)
    if filt == "kind":
        kw, pred = {"kinds": ["record"]}, (lambda r: r["kind"] == "record")
    if filt == "doc":
        kw, pred = {"doc_ids": ["d3", "d5"]}, (lambda r: r["doc_id"] in ("d3", "d5"))
    exact = {r["id"]: _cos(q, r["e"]) for r in rows}
    for k in (1, 10, 25):
        got = m.search(q, k, rescore=lambda ids: {i: exact[i] for i in ids}, **kw)
        ref = _ref(q, rows, k, pred)
        assert len(got) == len(ref)
        assert [i for i, _ in got] == [i for _, i in ref]


def test_int8_scores_alone_stay_within_margin_of_f32():
    q, rows = _rows(seed=11)
    got = _matrix(rows).search(q, 10)
    ref = _ref(q, rows, 10)
    true = {r["id"]: _cos(q, r["e"]) for r in rows}
    diffs = [(g, r, abs(true[g] - true[r])) for (g, _), (_, r) in zip(got, ref) if g != r]
    assert all(margin < 0.005 for _, _, margin in diffs), diffs
    assert all(abs(s - true[i]) < 0.01 for i, s in got)


def test_fold_parent_keeps_best_chunk_per_parent():
    q, rows = _rows(seed=3)
    got = _matrix(rows).search(q, 10, fold_parent=True)
    best = {}
    for r in rows:
        best[r["parent_id"]] = max(best.get(r["parent_id"], -2.0), _cos(q, r["e"]))
    ref = sorted(best.items(), key=lambda t: -t[1])[:10]
    assert len({p for p, _ in got}) == 10
    assert {p for p, _ in got} == {p for p, _ in ref}


def test_upsert_and_delete_change_results():
    q, rows = _rows(n=50)
    m = _matrix(rows)
    m.upsert(["new"], [q], {"kind": ["concept"]})
    assert m.search(q, 1)[0][0] == "new"
    m.delete(["new"])
    assert "new" not in {i for i, _ in m.search(q, 50)}


def test_eviction_keeps_memory_under_cap():
    q, rows = _rows(n=100)
    one = _matrix(rows).nbytes()

    def loader(table, owner, conn):
        yield [r["id"] for r in rows], [r["e"] for r in rows], {}
    cache = VecMatrixCache(loader, lambda t, o: 0, budget=int(one * 2.5))
    for owner in ("a", "b", "c", "d", "e"):
        cache.get("NodeVec", owner)
        assert cache.nbytes() <= cache.budget()
    assert cache.keys() == [("NodeVec", "d"), ("NodeVec", "e")]


def test_cache_rebuilds_when_generation_moves():
    gen = {"n": 0}
    data = {"rows": [("x", [1.0, 0.0])]}

    def loader(table, owner, conn):
        yield [i for i, _ in data["rows"]], [e for _, e in data["rows"]], {}
    cache = VecMatrixCache(loader, lambda t, o: gen["n"])
    assert cache.get("ChunkVec", "o").search([0.0, 1.0], 1)[0][0] == "x"
    data["rows"].append(("y", [0.0, 1.0]))
    assert cache.get("ChunkVec", "o").search([0.0, 1.0], 1)[0][0] == "x"
    gen["n"] += 1
    assert cache.get("ChunkVec", "o").search([0.0, 1.0], 1)[0][0] == "y"
    assert cache.builds == 2


_DRIVER, _ = eb.import_driver()


@pytest.fixture
def store(monkeypatch):
    if _DRIVER is None:
        pytest.skip("embedded driver not installed")
    from store.backend import open_store
    from store.config import load_config
    s = open_store(load_config({"data_dir": os.path.join(tempfile.mkdtemp(), "s"),
                                "buffer_pool_mb": 128}))
    assert s is not None, eb.EmbeddedBackend.last_open_error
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
    from store import pkns
    assert ds.put_doc(store, owner=owner, text=f"{doc} body", doc_id=doc, title=doc,
                      link=False).get("executed")
    cid = store.run("MATCH (c:Chunk) WHERE c.doc_id = $d RETURN c.chunk_id AS id",
                    {"d": pkns.key(owner, doc)})[0]["id"]
    assert ds.apply_embeddings(store, doc, {cid: [vec]}, owner=owner).get("executed")
    return cid


def test_matrix_engine_chunk_search_sees_a_new_write(store, monkeypatch):
    a = _put(store, "da", [1.0, 0.0, 0.0, 0.0])
    _put(store, "dz", [0.0, 0.0, 1.0, 0.0], owner="other")
    hits = store.vector_search([0.0, 1.0, 0.0, 0.0], 5, {"owner_id": "o"})
    assert [h["id"] for h in hits] == [a]
    b = _put(store, "db", [0.0, 1.0, 0.0, 0.0])
    hits = store.vector_search([0.0, 1.0, 0.0, 0.0], 5, {"owner_id": "o"})
    assert [h["id"] for h in hits] == [b, a]
    assert hits[0]["distance"] == pytest.approx(0.0, abs=0.01)
    assert hits[0]["text"]
    hits = store.vector_search([0.0, 1.0, 0.0, 0.0], 5, {"owner_id": "o", "doc_id": "da"})
    assert [h["id"] for h in hits] == [a]


def test_matrix_engine_node_search_follows_the_mirror(store, monkeypatch):
    from api import node_mirror
    rows = [{"id": "concept:a", "kind": "concept", "owner": "o", "title": "A", "text": "A",
             "emb": [1.0, 0.0, 0.0, 0.0]},
            {"id": "record:b", "kind": "record", "owner": "o", "title": "B", "text": "B",
             "emb": [0.0, 1.0, 0.0, 0.0]},
            {"id": "concept:c", "kind": "concept", "owner": "p", "title": "C", "text": "C",
             "emb": [0.0, 1.0, 0.0, 0.0]}]
    node_mirror.replace(store, rows, "fixture")
    reader = store.reader_view()
    try:
        hits = reader.node_vector_search([0.0, 1.0, 0.0, 0.0], 5, owner="o")
        assert [h["id"] for h in hits] == ["record:b", "concept:a"]
        assert hits[0]["title"] == "B" and hits[0]["kind"] == "record"
        hits = reader.node_vector_search([0.0, 1.0, 0.0, 0.0], 5, owner="o", kinds=["concept"])
        assert [h["id"] for h in hits] == ["concept:a"]
    finally:
        reader.close()
    node_mirror.replace(store, rows + [{"id": "concept:d", "kind": "concept", "owner": "o",
                                        "title": "D", "text": "D",
                                        "emb": [0.0, 0.9, 0.1, 0.0]}], "fixture")
    hits = store.node_vector_search([0.0, 0.0, 1.0, 0.0], 1, owner="o")
    assert [h["id"] for h in hits] == ["concept:d"]




def test_a_write_by_one_owner_does_not_rebuild_another_owners_matrix(store, monkeypatch):
    _put(store, "da", [1.0, 0.0, 0.0, 0.0], owner="o")
    _put(store, "dp", [0.0, 1.0, 0.0, 0.0], owner="p")
    store.vector_search([1.0, 0.0, 0.0, 0.0], 5, {"owner_id": "o"})
    store.vector_search([1.0, 0.0, 0.0, 0.0], 5, {"owner_id": "p"})
    built = store._vec_cache.builds
    p_matrix = store._vec_cache.get("ChunkVec", "p")
    b = _put(store, "db", [0.0, 0.0, 1.0, 0.0], owner="o")
    assert store._vec_cache.get("ChunkVec", "p") is p_matrix
    hits = store.vector_search([0.0, 0.0, 1.0, 0.0], 5, {"owner_id": "o"})
    assert hits[0]["id"] == b
    assert store._vec_cache.builds == built
    from api import docstore
    docstore.delete_doc(store, "db", owner="o")
    assert store._vec_cache.get("ChunkVec", "p") is p_matrix
    assert b not in [h["id"] for h in store.vector_search([0.0, 0.0, 1.0, 0.0], 5, {"owner_id": "o"})]


def test_a_mirror_write_rebuilds_only_its_owner(store, monkeypatch):
    from api import node_mirror
    row = lambda i, o, e: {"id": f"concept:{i}", "kind": "concept", "owner": o, "title": i,
                           "text": i, "emb": e}
    node_mirror.replace(store, [row("a", "o", [1.0, 0, 0, 0]), row("b", "p", [0, 1.0, 0, 0])], "m")
    store.node_vector_search([1.0, 0, 0, 0], 3, owner="o")
    store.node_vector_search([1.0, 0, 0, 0], 3, owner="p")
    p_matrix = store._vec_cache.get("NodeVec", "p")
    node_mirror.replace(store, [row("a", "o", [1.0, 0, 0, 0]), row("c", "o", [0, 0, 1.0, 0])], "m")
    assert store._vec_cache.get("NodeVec", "p") is p_matrix
    assert store.node_vector_search([0, 0, 1.0, 0], 1, owner="o")[0]["id"] == "concept:c"


def test_a_search_inside_an_open_write_batch_does_not_pin_stale_vectors(store, monkeypatch):
    from store import pkns
    a = _put(store, "da", [1.0, 0.0, 0.0, 0.0])
    _put(store, "db", [0.0, 0.6, 0.8, 0.0])
    q = [0.0, 0.0, 1.0, 0.0]
    reader = store.reader_view()
    try:
        with store.write_batch():
            store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $c SET v.embedding = $e",
                      {"c": pkns.key("o", a), "e": [0.0, 0.0, 1.0, 0.0]})
            reader.vector_search(q, 1, {"owner_id": "o"})
        assert [h["id"] for h in reader.vector_search(q, 1, {"owner_id": "o"})] == [a]
    finally:
        reader.close()


def test_a_build_that_overlaps_a_write_is_not_cached():
    gen = {"n": 0}

    def loader(table, owner, conn):
        gen["n"] += 1
        yield ["x"], [[1.0, 0.0]], {}
    cache = VecMatrixCache(loader, lambda t, o: gen["n"])
    cache.get("ChunkVec", "o")
    assert cache.keys() == []
