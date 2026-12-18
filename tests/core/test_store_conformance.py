# -*- coding: utf-8 -*-
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from api import docstore, fragment, query as q
from store.backend import open_store
from store.config import StoreConfig

OWNER = "user:conformance"
OTHER = "user:conformance-other"


def _embedded():
    store = open_store(StoreConfig(data_dir=str(Path(tempfile.mkdtemp()) / "store"),
                                   buffer_pool_mb=128, max_db_size=1 << 30))
    if store is None:
        pytest.skip("임베디드 드라이버(ladybug) 미설치")
    store.provision(dim=4)
    return store


def _neo4j():
    import os
    uri = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
    if not uri:
        pytest.skip("VINC_CONFORMANCE_NEO4J_URI 없음 — Neo4j 적합성은 건너뛴다")
    from store.neo4j_backend import Neo4jBackend
    store = Neo4jBackend(uri, user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                         password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"])
    store.run("MATCH (n) WHERE NOT n:_VincWriterLease CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS")
    for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
        store.run(f"DROP INDEX {_index} IF EXISTS")
    store.provision(dim=4)
    return store


BACKENDS = {"embedded": _embedded, "neo4j": _neo4j}


@pytest.fixture(params=sorted(BACKENDS))
def store(request):
    s = BACKENDS[request.param]()
    try:
        yield s
    finally:
        s.close()


def _merge(store, nodes, edges=(), owner=OWNER):
    return fragment.merge_fragment({"owner": owner, "nodes": list(nodes), "edges": list(edges)},
                                   store=store)


CONCEPT = {"id": "concept:conformance", "type": "concept", "title": "Conformance",
           "domain": "vinc/engineering/store", "one_liner": "Same behaviour on every engine."}
RECORD = {"id": "record:conformance-evidence", "type": "record", "title": "Conformance evidence",
          "props": {"note": "measured"}, "valid_from": "2026-11-01"}
EDGE = {"from": "record:conformance-evidence", "to": "concept:conformance",
        "type": "relates_to", "evidence": "fixture"}


def test_새로_쓰면_만든_수를_세고_다시_쓰면_같은_상태다(store):
    first = _merge(store, [CONCEPT, RECORD], [EDGE])
    assert first["executed"] is True
    assert first["merged"]["nodes"] == {"created": 2, "matched": 0}
    assert first["merged"]["edges"]["created"] == 1
    assert not first.get("partial")
    again = _merge(store, [CONCEPT, RECORD], [EDGE])
    assert again["merged"]["nodes"] == {"created": 0, "matched": 2}
    assert q.neighbors("concept:conformance", owner=OWNER, store=store)["count"] == 1
    node = q.node("record:conformance-evidence", owner=OWNER, store=store)["node"]
    assert node["props"] == {"note": "measured"}


def test_접두사와_타입이_다르면_그_노드만_빠지고_경고한다(store):
    out = _merge(store, [{"id": "concept:wrong-kind", "type": "episode", "title": "Mismatch"},
                         CONCEPT])
    assert out["merged"]["nodes"]["created"] == 1
    assert any("prefix" in w for w in out["warnings"]), out["warnings"]
    assert q.node("concept:wrong-kind", owner=OWNER, store=store)["found"] is False


def test_기대한_rev_가_다르면_쓰기_전에_거절한다(store):
    _merge(store, [RECORD])
    rev = q.node("record:conformance-evidence", owner=OWNER, store=store)["node"]["rev"]
    stale = dict(RECORD, props=None)
    stale.pop("props")
    out = _merge(store, [dict(stale, props_patch={"extra": 1}, expected_rev=rev + 5)])
    assert out["executed"] is False or out.get("error"), out
    kept = q.node("record:conformance-evidence", owner=OWNER, store=store)["node"]
    assert kept["props"] == {"note": "measured"}
    ok = _merge(store, [dict(stale, props_patch={"extra": 1}, expected_rev=kept["rev"])])
    assert ok["executed"] is True
    merged = q.node("record:conformance-evidence", owner=OWNER, store=store)["node"]["props"]
    assert merged == {"note": "measured", "extra": 1}


def test_다른_소유자의_노드는_없는_노드와_같다(store):
    _merge(store, [CONCEPT])
    assert q.node("concept:conformance", owner=OWNER, store=store)["found"] is True
    assert q.node("concept:conformance", owner=OTHER, store=store)["found"] is False


def test_이웃은_관계_종류와_방향을_돌려준다(store):
    _merge(store, [CONCEPT, RECORD], [EDGE])
    out = q.neighbors("concept:conformance", owner=OWNER, store=store)
    assert out["executed"] is True
    rows = [(n["id"], n["rel"], n["dir"]) for n in out["neighbors"]]
    assert ("record:conformance-evidence", "ATTACHES_TO", "in") in rows, rows


TEXT = ("# Conformance doc\n\nThe adapter translates standard queries into the engine "
        "spelling.\n\n## Second part\n\nKeyword search must find the word quasar here.")


def test_문서는_저장한_그대로_읽히고_지우면_사라진다(store):
    put = docstore.put_doc(store, owner=OWNER, doc_id="conformance.doc", title="Conformance doc",
                           text=TEXT, topic="vinc/engineering/store")
    assert put["executed"] is True and put["chunks"] >= 1
    got = docstore.get_doc(store, "conformance.doc", owner=OWNER)
    assert got["executed"] is True and got["text"] == TEXT and got["verified"] is True
    assert docstore.get_doc(store, "conformance.doc", owner=OTHER).get("text") in (None, "")
    gone = docstore.delete_doc(store, "conformance.doc", owner=OWNER)
    assert gone["executed"] is True
    assert docstore.get_doc(store, "conformance.doc", owner=OWNER).get("text") in (None, "")
    again = docstore.delete_doc(store, "conformance.doc", owner=OWNER)
    assert again["executed"] is True


def test_같은_문서를_다시_넣으면_건너뛴다(store):
    docstore.put_doc(store, owner=OWNER, doc_id="conformance.doc", text=TEXT)
    again = docstore.put_doc(store, owner=OWNER, doc_id="conformance.doc", text=TEXT)
    assert again["executed"] is True and again["skipped"] is True


def test_키워드_검색은_그_낱말이_든_조각을_앞에_낸다(store):
    docstore.put_doc(store, owner=OWNER, doc_id="conformance.doc", title="Conformance doc",
                     text=TEXT)
    docstore.put_doc(store, owner=OWNER, doc_id="conformance.other", title="Other",
                     text="# Other\n\nNothing about the rare word in this one.")
    docstore.put_doc(store, owner=OTHER, doc_id="conformance.foreign", title="Foreign",
                     text="# Foreign\n\nquasar quasar quasar belongs to someone else.")
    out = q.search("quasar", owner=OWNER, store=store, top_k=5)
    assert out["executed"] is True
    docs = [r["doc_id"] for r in out["rows"]]
    assert docs and docs[0] == "conformance.doc", docs
    assert "conformance.foreign" not in docs
    for row in out["rows"]:
        assert row["id"].startswith(row["doc_id"] + "#")
        assert "quasar" in row["snippet"] or row["doc_id"] != "conformance.doc"
        assert row["arms"]


def test_유효기간이_끝난_기록은_기본_검색에서_빠지고_이력으로는_나온다(store):
    _merge(store, [dict(RECORD, id="record:conformance-old", title="Quasar measurement old",
                        valid_from="2026-01-01", valid_until="2026-02-01"),
                   dict(RECORD, id="record:conformance-new", title="Quasar measurement new",
                        valid_from="2026-02-01")])
    now = {h["id"] for h in q.search("Quasar measurement", owner=OWNER, store=store,
                                       top_k=10)["node_hits"]}
    assert "record:conformance-new" in now and "record:conformance-old" not in now, now
    past = {h["id"] for h in q.search("Quasar measurement", owner=OWNER, store=store,
                                        top_k=10, historical=True)["node_hits"]}
    assert "record:conformance-old" in past, past


def test_diagnose_projection_sees_edges_between_different_kinds(store):
    decision = {"id": "decision:conformance-choice", "type": "decision", "title": "Choice"}
    lone = {"id": "concept:conformance-lone", "type": "concept", "title": "Lone"}
    mine = [EDGE, {"from": "decision:conformance-choice", "to": "concept:conformance",
                   "type": "about", "evidence": "fixture"}]
    _merge(store, [CONCEPT, RECORD, decision, lone], mine)
    _merge(store, [{**CONCEPT, "id": "concept:conformance-theirs"}, RECORD],
           [{**EDGE, "to": "concept:conformance-theirs"}], owner=OTHER)
    nodes, edges = q._algo_graph(store, OWNER, q.ALGO_REL_TABLES)
    assert {"concept:conformance", "record:conformance-evidence",
            "decision:conformance-choice", "concept:conformance-lone"} <= set(nodes)
    assert set(edges) == {("record:conformance-evidence", "concept:conformance"),
                          ("decision:conformance-choice", "concept:conformance")}, edges
    res = q.component_diagnosis(owner=OWNER, store=store)
    assert res["executed"] is True
    assert res["orphans"] == ["concept:conformance-lone"], res
    assert res["components"][0]["members"] == ["concept:conformance", "decision:conformance-choice"], res
