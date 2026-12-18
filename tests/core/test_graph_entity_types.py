from __future__ import annotations

import copy
from pathlib import Path

import pytest

from api import fragment, graph_read, query as q, type_reads
from store.backend import open_store
from store.config import app_store_config

OWNER = "user:graph-types"


@pytest.fixture
def st(tmp_path: Path):
    s = open_store(app_store_config(str(tmp_path / "db")))
    s.migrate(dim=768)
    fragment.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "person:ana", "type": "Person", "title": "Ana", "domain": "lab",
         "types": ["Person", "Researcher"]},
        {"id": "person:bo", "type": "Person", "title": "Bo", "domain": "lab"},
        {"id": "paper:one", "type": "Paper", "title": "One", "domain": "lab"},
        {"id": "place:lone", "type": "Place", "title": "Lone", "domain": "lab"},
        {"id": "concept:topic", "type": "concept", "title": "Topic", "domain": "lab"}],
        "edges": [{"from": "person:ana", "to": "paper:one", "type": "wrote"},
                  {"from": "person:bo", "to": "paper:one", "type": "wrote"},
                  {"from": "paper:one", "to": "concept:topic", "type": "about_topic"}]},
        store=s)
    s.run("MATCH (e:Entity) WHERE e.entity_id ENDS WITH 'person:bo' SET e.types = NULL")
    s.run("MATCH (e:Entity) WHERE e.entity_id ENDS WITH 'paper:one' SET e.types = NULL, e.type = NULL")
    yield s
    s.close()


def _by_id(res):
    return {n["id"]: n for n in res["nodes"]}


def _without_types(res):
    out = copy.deepcopy(res)
    for n in out["nodes"]:
        n.pop("types", None)
    return out


def test_entity_seed_graph_carries_types(st):
    nodes = _by_id(q.graph(owner=OWNER, seed="person:ana", depth=2, store=st))
    assert nodes["person:ana"]["types"] == ["Person", "Researcher"]
    assert nodes["person:bo"]["types"] == ["Person"]
    assert nodes["paper:one"]["types"] == []
    for n in nodes.values():
        if n["kind"] == "entity":
            assert isinstance(n["types"], list)
        else:
            assert "types" not in n


def test_types_match_type_reads_membership(st):
    nodes = _by_id(q.graph(owner=OWNER, seed="person:ana", depth=2, store=st))
    ents = [i for i, n in nodes.items() if n["kind"] == "entity"]
    member = type_reads._entity_types(st, OWNER, ents)
    assert {i: set(nodes[i]["types"]) for i in ents} == {i: member.get(i, set()) for i in ents}


def test_unseeded_graph_entity_nodes_carry_types(st):
    res = q.graph(owner=OWNER, domain="lab", store=st)
    nodes = _by_id(res)
    ents = {i: n for i, n in nodes.items() if n["kind"] == "entity"}
    assert ents, res
    assert all(isinstance(n["types"], list) for n in ents.values())
    if "paper:one" in ents:
        assert ents["paper:one"]["types"] == []
    assert "types" not in nodes.get("concept:topic", {})


def test_isolated_entity_seed_carries_types(st):
    res = q.graph(owner=OWNER, seed="place:lone", depth=1, store=st)
    assert res["found"] is True
    assert _by_id(res)["place:lone"]["types"] == ["Place"]


@pytest.mark.parametrize("kw", [{"seed": "person:ana", "depth": 2}, {"seed": "concept:topic", "depth": 2},
                                {"domain": "lab"}, {"seed": "place:lone", "depth": 1}])
def test_existing_fields_unchanged(st, monkeypatch, kw):
    after = q.graph(owner=OWNER, store=st, **kw)
    monkeypatch.setattr(graph_read, "_attach_entity_types", lambda *a, **k: None)
    before = q.graph(owner=OWNER, store=st, **kw)
    assert _without_types(after) == before
