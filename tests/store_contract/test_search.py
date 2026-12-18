from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store.backend import Eq, Filter, In, Range, ValidAt, search  # noqa: E402
from store.lexical import lex_text  # noqa: E402
from _pkseed import _seed  # noqa: E402

CHUNKS = (("u", "c1", "d1", "alpha beta"), ("u", "c2", "d2", "alpha gamma"),
          ("u", "c3", "d1", "alpha alpha alpha"), ("v", "c4", "d1", "alpha"))
NODES = (("u", "n1", "concept"), ("u", "n2", "episode"), ("v", "n3", "concept"))


def _vec(dim: int, a: float, b: float) -> list[float]:
    v = [0.0] * dim
    v[0], v[1] = a, b
    n = math.hypot(a, b)
    return [x / n for x in v]


def seed_search(store):
    dim = store.contract_cfg.embedding_dim
    vecs = {"c1": _vec(dim, 1, 0), "c2": _vec(dim, 0, 1), "c3": _vec(dim, 0.9, 0.1),
            "c4": _vec(dim, 1, 0), "n1": _vec(dim, 1, 0), "n2": _vec(dim, 0.2, 1),
            "n3": _vec(dim, 1, 0)}
    from store import pkns
    with store.session() as s:
        run = lambda q, **p: s.run(q, **p)
        for owner, cid, doc, text in CHUNKS:
            _seed(run, "CREATE (c:Chunk {chunk_id:$cid}) SET c.owner_id=$o, c.doc_id=$doc, "
                  "c.layer='body', c.text=$t, c.lex=$lex", owner=owner,
                  cid=pkns.key(owner, cid), o=owner, doc=pkns.key(owner, doc),
                  t=text, lex=lex_text(text))
            _seed(run, "CREATE (v:ChunkVec {vec_id:$vid}) SET v.chunk_id=$cid, v.owner_id=$o, "
                  "v.doc_id=$doc, v.seq=0, v.embedding=$e", owner=owner,
                  vid=pkns.key(owner, cid + "#0"),
                  cid=pkns.key(owner, cid), o=owner, doc=pkns.key(owner, doc), e=vecs[cid])
        for owner, nid, kind in NODES:
            _seed(run, "CREATE (v:NodeVec {vec_id:$vid}) SET v.node_id=$nid, v.kind=$k, "
                  "v.owner_id=$o, v.title=$nid, v.text=$nid, v.embedding=$e", owner=owner,
                  vid=nid + "#0", nid=nid, k=kind, o=owner, e=vecs[nid])
    store.ensure_search_indexes(dim=None)
    return vecs


@pytest.fixture(scope="module")
def seeded(store):
    return store, seed_search(store)


def _ids(rows):
    return [r["id"] for r in rows]


def test_search_is_declared(seeded, requires):
    requires("search")
    store, _ = seeded
    assert "search" in store.capabilities


def test_fulltext_ranks_inside_the_owner_cut(seeded):
    store, _ = seeded
    rows = store.search("chunk_fulltext", "alpha", 10, Filter.of(owner_id="u"))
    assert set(_ids(rows)) == {"c1", "c2", "c3"}
    assert _ids(rows)[0] == "c3"
    assert _ids(store.search("chunk_fulltext", "alpha", 10, Filter.of(owner_id="v"))) == ["c4"]


def test_fulltext_prefilter_by_document(seeded):
    store, _ = seeded
    rows = store.search("chunk_fulltext", "alpha", 10, Filter((Eq("owner_id", "u"), Eq("doc_id", "d1"))))
    assert _ids(rows) == ["c3", "c1"]


def test_vector_ranks_and_prefilter(seeded):
    store, vecs = seeded
    assert _ids(store.search("chunk_vector", vecs["c1"], 3, Filter.of(owner_id="u"))) == ["c1", "c3", "c2"]
    assert _ids(store.search("chunk_vector", vecs["c1"], 3, Filter.of(owner_id="v"))) == ["c4"]
    assert _ids(store.search("chunk_vector", vecs["c1"], 3,
                             Filter.of({"owner_id": "u", "doc_id": "d2"}))) == ["c2"]


def test_node_vector_owner_cut_and_kinds(seeded):
    store, vecs = seeded
    assert _ids(store.search("node_vector", vecs["n1"], 5, Filter.of(owner_id="u"))) == ["n1", "n2"]
    assert _ids(store.search("node_vector", vecs["n1"], 5,
                             Filter((Eq("owner_id", "u"), In("kind", ("episode",)))))) == ["n2"]


def test_search_matches_the_legacy_arms(seeded):
    store, vecs = seeded
    f = {"owner_id": "u"}
    assert search(store, "chunk_fulltext", "alpha", 10, f) == store.fulltext_search("alpha", 10, f)
    assert search(store, "chunk_vector", vecs["c3"], 10, f) == store.vector_search(vecs["c3"], 10, f)
    assert (search(store, "node_vector", vecs["n2"], 10, Filter.of(owner_id="u"))
            == store.node_vector_search(vecs["n2"], 10, owner="u"))


@pytest.mark.parametrize("term", [Range("owner_id", "a", "z"), ValidAt("2026-01-01", "2026-12-31"),
                                  Eq("title", "x")])
def test_unsupported_prefilter_terms_are_refused(seeded, term):
    store, vecs = seeded
    with pytest.raises(ValueError):
        store.search("chunk_fulltext", "alpha", 5, Filter((Eq("owner_id", "u"), term)))


def test_unknown_index_is_refused(seeded):
    store, _ = seeded
    with pytest.raises(ValueError):
        store.search("nope", "alpha", 5)


@pytest.mark.parametrize("index,terms", [
    ("node_vector", (In("owner_id", ("u",)),)),
    ("node_vector", (Eq("owner_id", "u"), Eq("owner_id", "v"))),
    ("node_vector", (Eq("owner_id", "u"), Eq("kind", "concept"), In("kind", ("episode",)))),
    ("node_vector", (Eq("owner_id", "u"), In("kind", ("a",)), In("kind", ("b",)))),
    ("chunk_vector", (Eq("owner_id", "u"), In("doc_id", ("d1",)))),
    ("chunk_vector", (Eq("owner_id", "u"), Eq("doc_id", "d1"), Eq("doc_id", "d2"))),
    ("chunk_fulltext", (In("owner_id", ("u",)),)),
])
def test_terms_an_index_cannot_apply_exactly_raise(seeded, index, terms):
    store, vecs = seeded
    q = "alpha" if index == "chunk_fulltext" else vecs["c1"]
    with pytest.raises(ValueError):
        store.search(index, q, 5, Filter(terms))


def test_node_semantic_state_matches_with_stale_mirror_row(store):
    from api import query
    from store import pkns
    from store.node_mirror_state import mirror_text

    dim = store.contract_cfg.embedding_dim
    owner = "u-mirror-parity"
    vec_fresh = _vec(dim, 1.0, 0.0)
    vec_stale = _vec(dim, 0.99, 0.1)
    with store.session() as s:
        run = lambda q, **p: s.run(q, **p)
        _seed(run, "CREATE (c:Concept {concept_id:$id}) SET c.owner_id=$o, "
              "c.title='Fresh concept', c.one_liner='current body'",
              owner=owner, id=pkns.key(owner, "concept:fresh"), o=owner)
        _seed(run, "CREATE (c:Concept {concept_id:$id}) SET c.owner_id=$o, "
              "c.title='Stale concept', c.one_liner='new body after edit'",
              owner=owner, id=pkns.key(owner, "concept:stale"), o=owner)
        _seed(run, "CREATE (v:NodeVec {vec_id:$vid}) SET v.node_id=$nid, v.kind='concept', "
              "v.owner_id=$o, v.title='Fresh concept', v.text=$t, v.embedding=$e",
              owner=owner, vid=pkns.key(owner, "concept:fresh#0"),
              nid="concept:fresh", o=owner,
              t=mirror_text("Fresh concept", "current body", "concept"), e=vec_fresh)
        _seed(run, "CREATE (v:NodeVec {vec_id:$vid}) SET v.node_id=$nid, v.kind='concept', "
              "v.owner_id=$o, v.title='Stale concept', v.text=$t, v.embedding=$e",
              owner=owner, vid=pkns.key(owner, "concept:stale#0"),
              nid="concept:stale", o=owner,
              t=mirror_text("Stale concept", "old body before edit", "concept"), e=vec_stale)
    store.ensure_search_indexes(dim=None)

    assert store.node_vector_count(owner=owner) == 2
    assert store.node_vector_count(owner="u-mirror-empty") == 0

    res = query.search("unmatched_lexical_token", query_embedding=vec_fresh,
                       owner=owner, store=store, top_k=5)
    sem = res["node_semantic"]
    assert sem["state"] == "partial", sem
    assert sem["freshness"] == "checked_candidates", sem
    assert sem["stale_candidates"] == 1, sem
    assert sem["missing_candidates"] == 0, sem
    assert [h["id"] for h in res["node_hits"]] == ["concept:fresh"], res["node_hits"]

    empty = query.search("unmatched_lexical_token", query_embedding=vec_fresh,
                         owner="u-mirror-empty", store=store, top_k=5)
    assert empty["node_semantic"]["state"] == "empty_mirror", empty["node_semantic"]
    assert empty["node_semantic"]["stored_vectors"] == 0, empty["node_semantic"]
