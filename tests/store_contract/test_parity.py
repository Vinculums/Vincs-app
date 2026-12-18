from __future__ import annotations

import shutil
import tempfile

import pytest

from store import temporal_predicate
from store.backend import Eq, Filter, In, Seed

from conftest import OPENERS
from test_search import seed_search

DATED = (("t1", "2025-01-01", "D", "2025-06-30", "D"), ("t2", "2026-01-01", "D", None, None),
         ("t3", None, None, "2024-12-31", "D"), ("t4", "2026-03-01", "M", "2026-09-01", "M"))
SCOPES = (("2025-03-01", "2025-04-01"), ("2026-02-01", "2026-12-31"), ("2020-01-01", "2020-12-31"))


def _seed_dated(store) -> None:
    for cid, lo, lo_p, hi, hi_p in DATED:
        store.run("CREATE (n:Concept {concept_id: $id, owner_id: 'u', title: $id, domain: 'dated'})",
                  {"id": cid})
        for bound, day, prec in (("from", lo, lo_p), ("until", hi, hi_p)):
            if day:
                store.run(f"MATCH (n:Concept {{concept_id: $id}}) SET n.valid_{bound}_date = "
                          f"date($d), n.valid_{bound}_prec = $p", {"id": cid, "d": day, "p": prec})


@pytest.fixture(scope="module")
def pair():
    pytest.importorskip("relate", reason="the relate package is not installed")
    opened, tmps = {}, []
    for engine in ("embedded", "relate"):
        tmp = tempfile.mkdtemp(prefix=f"store-parity-{engine}-")
        tmps.append(tmp)
        st, cfg, saved = OPENERS[engine](tmp)
        st.contract_cfg = cfg
        opened[engine] = (st, seed_search(st), saved)
        _seed_dated(st)
    yield {k: v[0] for k, v in opened.items()}, opened["embedded"][1]
    for st, _, _ in opened.values():
        st.close()
    for tmp in tmps:
        shutil.rmtree(tmp, ignore_errors=True)


def _both(pair, call):
    stores, vecs = pair
    return call(stores["embedded"], vecs), call(stores["relate"], vecs)


def _ids(rows):
    return [r["id"] for r in rows]


@pytest.mark.parametrize("depth,semantics,with_depth", [(1, "shortest", False), (2, "shortest", True),
                                                        (4, "shortest", True), (4, "trail", False)])
def test_reach_answers_the_same(pair, depth, semantics, with_depth):
    emb, rel = _both(pair, lambda s, v: s.reach(Seed("Concept", "s"), depth, target_labels=("Concept",),
                                                semantics=semantics, with_depth=with_depth,
                                                owner="u", include_seed=semantics == "trail"))
    key = lambda r: tuple(sorted(r.items()))
    assert sorted(map(key, emb)) == sorted(map(key, rel))


def test_neighbors_answer_the_same(pair):
    emb, rel = _both(pair, lambda s, v: s.neighbors(Seed("Concept", "h"), target_labels=("Concept",),
                                                    owner="u"))
    assert sorted(_ids(emb)) == sorted(_ids(rel))


@pytest.mark.parametrize("b,depth", [("c", 6), ("x3", 6), ("x1", 1)])
def test_path_answers_the_same(pair, b, depth):
    emb, rel = _both(pair, lambda s, v: s.path(Seed("Concept", "s"), Seed("Concept", b),
                                               rels=("RELATED_TO",), max_depth=depth, owner="u"))
    seqs = lambda rows: sorted((r["len"], tuple(n["concept_id"] for n in r["ns"])) for r in rows)
    assert seqs(emb) == seqs(rel)


SEARCHES = [
    ("chunk_fulltext", "alpha", Filter.of(owner_id="u")),
    ("chunk_fulltext", "alpha gamma", Filter.of(owner_id="u")),
    ("chunk_fulltext", "alpha", Filter((Eq("owner_id", "u"), Eq("doc_id", "d1")))),
    ("chunk_vector", "c1", Filter.of(owner_id="u")),
    ("chunk_vector", "c2", Filter.of(owner_id="u")),
    ("chunk_vector", "c1", Filter.of({"owner_id": "u", "doc_id": "d1"})),
    ("node_vector", "n1", Filter.of(owner_id="u")),
    ("node_vector", "n2", Filter((Eq("owner_id", "u"), In("kind", ("concept", "episode"))))),
]


@pytest.mark.parametrize("index,query,prefilter", SEARCHES)
def test_search_ranks_the_same(pair, index, query, prefilter):
    def run(s, v):
        q = query if index == "chunk_fulltext" else v[query]
        return s.search(index, q, 10, prefilter)
    emb, rel = _both(pair, run)
    assert _ids(emb) == _ids(rel)
    score = "score" if index == "chunk_fulltext" else "distance"
    if index != "chunk_fulltext":
        assert [round(r[score], 5) for r in emb] == [round(r[score], 5) for r in rel]


@pytest.mark.parametrize("scope", SCOPES)
def test_validity_reads_answer_the_same(pair, scope):
    where = temporal_predicate.where("n", "Concept", scope)
    q = (f"MATCH (n:Concept) WHERE n.domain = 'dated'{where} "
         "RETURN n.concept_id AS id ORDER BY id")
    emb, rel = _both(pair, lambda s, v: s.run(q, temporal_predicate.params(scope)))
    assert _ids(emb) == _ids(rel)
