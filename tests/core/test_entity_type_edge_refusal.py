# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api.server import VincApp  # noqa: E402
from store import pkns  # noqa: E402
from tests.core.test_space_shape_write import app_for, env, store  # noqa: E402, F401

OWNER = "user:vin-1711"


def _write(store, nodes, edges=()):
    status, res = VincApp.write_ingest(app_for(store), {
        "owner": OWNER,
        "nodes": list(nodes),
        "edges": list(edges),
    })
    assert status == 200, res
    return res


def _seed_vocab(store):
    res = _write(store, [
        {"id": "concept:type.model", "type": "concept", "title": "Model", "domain": "types"},
        {"id": "concept:relation.uses", "type": "concept", "title": "Uses", "domain": "types"},
        {"id": "concept:rag", "type": "concept", "title": "RAG", "domain": "tech"},
        {"id": "decision:pick-bge", "type": "decision", "title": "Pick BGE", "domain": "tech",
         "props": {"why": "recall"}},
        {"id": "model:bge-m3", "type": "model", "title": "BGE-M3", "domain": "tech",
         "types": ["model"]},
    ])
    assert res["executed"] is True


def _typed_edges(store):
    rows = store.run(
        "MATCH (a)-[r:TYPED]->(b) WHERE a.owner_id = $o RETURN r.type AS t",
        {"o": OWNER},
    ) or []
    return [r["t"] for r in rows]


def _relation_records(store, rel_slug):
    rows = store.run(
        "MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id CONTAINS $p RETURN r.record_id AS id",
        {"o": OWNER, "p": f"type-created-relation-{rel_slug}"},
    ) or []
    return [pkns.strip(r["id"]) for r in rows]


def _relation_concepts(store, rel_slug):
    rows = store.run(
        "MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id = $id RETURN c.concept_id AS id",
        {"o": OWNER, "id": pkns.key(OWNER, f"concept:relation.{rel_slug}")},
    ) or []
    return [pkns.strip(r["id"]) for r in rows]


@pytest.mark.parametrize("edge", [
    {"from": "model:bge-m3", "to": "concept:type.model", "type": "instance_of"},
    {"from": "model:bge-m3", "to": "concept:type.model", "type": "is_a"},
    {"from": "concept:type.model", "to": "model:bge-m3", "type": "has_instance"},
    {"from": "model:bge-m3", "to": "concept:type.model", "type": "relates_to"},
    {"from": "model:bge-m3", "to": "concept:type.model", "type": "inherits_from"},
])
def test_entity_edge_to_type_concept_is_refused_in_both_directions(store, edge):
    _seed_vocab(store)
    res = _write(store, [
        {"id": "model:e5-large", "type": "model", "title": "E5 Large", "domain": "tech",
         "types": ["model"]},
    ], [edge])
    assert res["executed"] is True
    assert _typed_edges(store) == []
    warnings = res.get("warnings") or []
    assert any("entity_type_edge_refused" in w and "types" in w for w in warnings), warnings
    repairs = res.get("repairs") or []
    assert any(
        r.get("finding") == "entity_type_edge_refused"
        and r.get("action") == "add_type"
        and r.get("ids") == ["model:bge-m3"]
        and r.get("nearest") == ["model"]
        for r in repairs
    ), repairs
    rows = store.run(
        "MATCH (e:Entity) WHERE e.owner_id = $o AND e.entity_id = $id RETURN e.entity_id AS id",
        {"o": OWNER, "id": pkns.key(OWNER, "model:e5-large")},
    ) or []
    assert len(rows) == 1
    rel_slug = edge["type"].replace("_", "-")
    assert _relation_records(store, rel_slug) == []
    assert _relation_concepts(store, rel_slug) == []
    assert _relation_records(store, edge["type"]) == []
    assert _relation_concepts(store, edge["type"]) == []


def test_entity_edges_to_other_concepts_decisions_and_relations_still_store(store):
    _seed_vocab(store)
    res = _write(store, [], [
        {"from": "model:bge-m3", "to": "concept:rag", "type": "used_in"},
        {"from": "decision:pick-bge", "to": "model:bge-m3", "type": "about"},
        {"from": "model:bge-m3", "to": "concept:relation.uses", "type": "exemplifies"},
    ])
    assert res["executed"] is True
    assert not any("entity_type_edge_refused" in w for w in (res.get("warnings") or []))
    assert set(_typed_edges(store)) == {"used_in", "about", "exemplifies"}
