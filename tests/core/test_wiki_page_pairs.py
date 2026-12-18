from __future__ import annotations

import itertools

import pytest

from api import fragment, query
from store import embedded_schema as eschema
from store.backend import open_store
from store.config import StoreConfig

A = "community:0191f0aa-1111-7abc-8def-0123456789ab"
TALK = "episode:talk-0191f0aa-3333-7abc-8def-0123456789ab"
AGENT = "concept:agentv-0191f0aa-2222-7abc-8def-0123456789ab-1"
PAGES = ["concept:ether", "episode:michelson-morley", "record:null-result", "decision:adopt-relativity"]
WIKI = ("relates_to", "prerequisite_of", "derives_from", "inherits_from")


def _props(kind):
    return {"kind": "wiki", "topic": "physics", "sources": [], "links": [],
            "identity": {"kind": kind, "qid": "Q1", "when": {"start": "1887-07"}}}


def _nodes():
    return [
        {"id": "concept:ether", "type": "concept", "title": "Ether", "domain": "physics",
         "one_liner": "A medium once assumed for light.", "content_time": "1800",
         "props": _props("concept")},
        {"id": "episode:michelson-morley", "type": "episode", "title": "Michelson-Morley",
         "domain": "physics", "summary": "Interferometer run.", "date": "1887-07",
         "props": _props("event")},
        {"id": "record:null-result", "type": "record", "title": "Null result",
         "domain": "physics", "content_time": "1887", "props": _props("result")},
        {"id": "decision:adopt-relativity", "type": "decision", "title": "Adopt relativity",
         "domain": "physics", "props": _props("decision")},
        {"id": AGENT, "type": "concept", "title": "Agent v1", "domain": "physics/agents",
         "one_liner": "Shared agent.", "props": {"kind": "agent"}},
        {"id": TALK, "type": "episode", "title": "Talk", "domain": "physics/talk",
         "summary": "A thread.", "props": {"kind": "talk"}},
    ]


def _edges():
    out = [{"from": a, "to": b, "type": t, "evidence": "linked on the page"}
           for t in WIKI for a, b in itertools.permutations(PAGES, 2)]
    for page in PAGES:
        out.append({"from": TALK, "to": page, "type": "about", "evidence": "thread url"})
        out.append({"from": AGENT, "to": page, "type": "relates_to"})
    return out


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    s = open_store(StoreConfig(data_dir=str(tmp_path / "db")))
    assert s is not None, "real embedded driver required"
    s.provision(dim=8)
    yield s
    s.close()


def _ingest(store, owner, nodes, edges):
    return fragment.merge_fragment({"owner": owner, "nodes": nodes, "edges": edges},
                                   store=store, read_back=True, authored=True)


def test_community_typed_pages_take_every_wiki_pair_without_warnings(store):
    out = _ingest(store, A, _nodes(), _edges())
    assert out["warnings"] == [] and "partial" not in out, out["warnings"]
    edges = out["merged"]["edges"]
    assert edges["created"] + edges.get("skipped_duplicate", 0) == len(_edges())
    assert edges.get("skipped_duplicate") == 6
    rows = store.run("MATCH (a:Record)-[r:DERIVES_FROM]->(b:Episode) RETURN count(r) AS c")
    assert int(rows[0]["c"]) == 1
    assert int(store.run("MATCH (:Record)-[r:ATTACHES_TO]->() RETURN count(r) AS c")[0]["c"]) == 0
    again = _ingest(store, A, _nodes(), _edges())
    assert again["warnings"] == [], again["warnings"]


def test_personal_graph_keeps_its_pair_vocabulary(store):
    out = _ingest(store, "user:p", _nodes(), _edges())
    joined = "\n".join(out["warnings"])
    assert "edge_disallowed_pair" in joined and "concept→episode" in joined
    assert "has no 'about' edge" in joined
    rows = store.run("MATCH (a:Concept)-[r:RELATED_TO]->(b:Episode) RETURN count(r) AS c")
    assert int(rows[0]["c"]) == 0


def test_graph_reads_typed_relations_only_in_the_community(store):
    _ingest(store, A, _nodes(), _edges())
    g = query.graph(owner=A, seed="episode:michelson-morley", depth=1, store=store)
    got = {(e["source"], e["type"], e["target"]) for e in g["edges"]}
    assert ("record:null-result", "DERIVES_FROM", "episode:michelson-morley") in got
    assert ("episode:michelson-morley", "INHERITS_FROM", "concept:ether") in got
    assert (TALK, "ABOUT", "episode:michelson-morley") in got
    assert (AGENT, "RELATED_TO", "episode:michelson-morley") in got
    kinds = {n["id"]: n["kind"] for n in g["nodes"]}
    assert kinds["record:null-result"] == "record" and kinds["decision:adopt-relativity"] == "decision"
    personal = query.decision_relation_rows_plan(owner="user:p", ids=["x"]).cypher
    community = query.decision_relation_rows_plan(owner=A, ids=["x"]).cypher
    related = [arm.split(" WHERE ")[0] for arm in personal.split(" UNION ALL ") if "RELATED_TO" in arm]
    assert related == ["MATCH (a:Record)-[r:RELATED_TO|DERIVES_FROM|SUPERSEDES]->(b:Record)"], related
    assert "(b:Episode)" not in personal
    assert "RELATED_TO" in community and "(b:Episode)" in community


def test_kind_change_deletes_the_old_node_and_relations_follow(store):
    _ingest(store, A, _nodes(), _edges())
    gone = query.delete_edge("record:null-result", "derives_from", "episode:michelson-morley",
                             owner=A, store=store)
    assert gone["found"] and gone["deleted"] == {"edges": 1}, gone
    rel = query.delete_edge("concept:ether", "relates_to", "record:null-result", owner=A, store=store)
    assert rel["found"], rel
    old = query.delete_node("concept:ether", owner=A, store=store)
    assert old["deleted"]["node"] == 1, old
    node = dict(_nodes()[0], id="episode:ether", type="episode", summary="Now an event.",
                date="1887")
    node.pop("one_liner"), node.pop("content_time")
    out = _ingest(store, A, [node, _nodes()[2]],
                  [{"from": "episode:ether", "to": "record:null-result", "type": "relates_to"}])
    assert out["warnings"] == [], out["warnings"]


def test_communities_projection_stays_on_concepts(store):
    _ingest(store, A, _nodes(), _edges())
    nodes, edges = query._algo_graph(store, A, ("RELATED_TO",), query._LOUVAIN_LABELS)
    assert set(nodes) == {"concept:ether", AGENT}
    assert all(a.startswith("concept:") and b.startswith("concept:") for a, b in edges)


def test_v22_store_opens_the_page_pairs_on_upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on")
    old = []
    for lbl, src, dst, props in eschema._REL_TABLES:
        if lbl in eschema._V22_PAIRS:
            src = ("Episode", "Decision") if lbl == "ABOUT" else (
                "Concept" if lbl == "RELATED_TO" else eschema._SEMANTIC_LABELS)
            dst = "Concept" if lbl == "RELATED_TO" else eschema._SEMANTIC_LABELS
        old.append((lbl, src, dst, props))
    cfg = StoreConfig(data_dir=str(tmp_path / "db"))
    with monkeypatch.context() as m:
        m.setattr(eschema, "_REL_TABLES", old)
        m.setattr(eschema._gen, "migrations",
                  tuple(mig for mig in eschema._gen.migrations if mig[0] != 23))
        s = open_store(cfg)
        s.provision(dim=8)
        s.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = '22'")
        s.run("CREATE (:Record {record_id: 'record:x', owner_id: 'u'})")
        s.run("CREATE (:Episode {episode_id: 'episode:y', owner_id: 'u'})")
        with pytest.raises(Exception):
            s.run("MATCH (a:Record), (b:Episode) MERGE (a)-[:DERIVES_FROM]->(b)")
        s.close()
    s = open_store(cfg)
    try:
        s.provision(dim=8)
        s.run("MATCH (a:Record), (b:Episode) MERGE (a)-[:DERIVES_FROM]->(b)")
        s.run("MATCH (a:Record), (b:Episode) MERGE (b)-[:ABOUT]->(a)")
        assert int(s.run("MATCH (:Record)-[r:DERIVES_FROM]->(:Episode) RETURN count(r) AS c")[0]["c"]) == 1
        v = s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
        assert v[0]["v"] == str(eschema.SCHEMA_VERSION)
    finally:
        s.close()
