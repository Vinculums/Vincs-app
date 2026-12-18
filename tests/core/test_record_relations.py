from __future__ import annotations

import os

import pytest

from api import fragment, mutation_preview, query, revstamp, sync
from store.backend import open_store
from store.config import load_config

OWNER = "user:record-relations"
PART = "record:part-bme280"
PIN_SDA = "record:pin-sda"
PIN_SCL = "record:pin-scl"
SHEET = "record:bme280-datasheet"
SENSOR = "concept:sensor-bus"
WIRES = "pin row wires the BME280 SDA line"
FROM_SHEET = "pin numbers copied from the datasheet table 3"


@pytest.fixture(params=["0", "1"])
def st(request, tmp_path):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    try:
        yield store
    finally:
        store.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _nodes():
    return [
        {"id": PART, "type": "record", "title": "BME280 breakout", "domain": "hw/parts",
         "props": {"i2c_address": "0x76"}},
        {"id": PIN_SDA, "type": "record", "title": "SDA to GPIO21", "domain": "hw/pins"},
        {"id": PIN_SCL, "type": "record", "title": "SCL to GPIO22", "domain": "hw/pins"},
        {"id": SHEET, "type": "record", "title": "BME280 datasheet", "domain": "hw/parts"},
        {"id": SENSOR, "type": "concept", "title": "Sensor bus", "domain": "hw"},
    ]


def _edges():
    return [
        {"from": PIN_SDA, "to": PART, "type": "relates_to", "evidence": WIRES},
        {"from": PIN_SCL, "to": PART, "type": "relates_to", "evidence": "pin row wires SCL"},
        {"from": PIN_SDA, "to": SHEET, "type": "derives_from", "evidence": FROM_SHEET},
        {"from": PART, "to": SENSOR, "type": "relates_to", "evidence": "the part sits on the bus"},
    ]


def _seed(store):
    out = fragment.merge_fragment({"owner": OWNER, "nodes": _nodes(), "edges": _edges()},
                                  store=store)
    assert out["warnings"] == [] and not out.get("partial"), out
    return out


def _count(store, cypher):
    return int(store.run(cypher)[0]["c"])


def _triples(edges):
    return {(e["from"], e["type"], e["to"]) for e in edges}


def test_both_relations_are_stored_between_records_with_evidence(st):
    _seed(st)
    got = query.node_edges(PIN_SDA, owner=OWNER, store=st)["edges"]
    by_type = {e["type"]: e for e in got if e["from"] == PIN_SDA}
    assert by_type["RELATED_TO"]["to"] == PART and by_type["RELATED_TO"]["evidence"] == WIRES
    assert by_type["DERIVES_FROM"]["to"] == SHEET
    assert by_type["DERIVES_FROM"]["evidence"] == FROM_SHEET
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c") == 2
    assert _count(st, "MATCH (:Record)-[r:DERIVES_FROM]->(:Record) RETURN count(r) AS c") == 1
    assert _count(st, "MATCH (:Record)-[r:ATTACHES_TO]->(:Concept) RETURN count(r) AS c") == 1


def test_a_reverse_relates_to_is_the_same_relation(st):
    _seed(st)
    again = fragment.merge_fragment({"owner": OWNER, "nodes": [], "edges": [
        {"from": PART, "to": PIN_SDA, "type": "relates_to", "evidence": WIRES}]}, store=st)
    assert again["merged"]["edges"].get("skipped_duplicate") == 1, again
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c") == 2


@pytest.mark.parametrize("edge", [
    {"from": PIN_SDA, "to": PART, "type": "relates_to"},
    {"from": PIN_SDA, "to": PART, "type": "derives_from", "evidence": "   "},
    {"from": PIN_SDA, "to": PIN_SDA, "type": "relates_to", "evidence": "self"},
    {"from": PIN_SDA, "to": PIN_SDA, "type": "derives_from", "evidence": "self"},
])
def test_missing_evidence_and_a_self_loop_are_refused(st, edge):
    out = fragment.merge_fragment({"owner": OWNER, "nodes": _nodes(), "edges": [edge]}, store=st)
    assert any(w.startswith("edge_disallowed_pair: " + edge["type"] + " between records expects")
               for w in out["warnings"]), out
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO|DERIVES_FROM]->(:Record) "
                      "RETURN count(r) AS c") == 0


@pytest.mark.parametrize("etype", ["prerequisite_of", "inherits_from"])
def test_the_ontology_relations_stay_off_records(st, etype):
    out = fragment.merge_fragment({"owner": OWNER, "nodes": _nodes(), "edges": [
        {"from": PIN_SDA, "to": PART, "type": etype, "evidence": "x"}]}, store=st)
    assert any("edge_disallowed_pair" in w and "record→record" in w for w in out["warnings"]), out


def test_neighbors_show_the_relation_from_both_ends(st):
    _seed(st)
    seen = {(n["rel"], n["id"], n["dir"])
            for n in query.neighbors(PART, owner=OWNER, store=st)["neighbors"]}
    assert {("RELATED_TO", PIN_SDA, "in"), ("RELATED_TO", PIN_SCL, "in")} <= seen, seen
    seen = {(n["rel"], n["id"], n["dir"])
            for n in query.neighbors(PIN_SDA, owner=OWNER, store=st)["neighbors"]}
    assert {("RELATED_TO", PART, "out"), ("DERIVES_FROM", SHEET, "out")} <= seen, seen
    seen = {(n["rel"], n["id"], n["dir"])
            for n in query.neighbors(SHEET, owner=OWNER, store=st)["neighbors"]}
    assert ("DERIVES_FROM", PIN_SDA, "in") in seen, seen


def test_node_read_lists_record_relations_with_their_type(st):
    _seed(st)
    ctx = query.node_context(owner=OWNER, node=PIN_SDA, store=st, with_evidence=True)
    items = {(i["type"], i["id"], i["dir"]): i for i in ctx["links"]["items"]}
    assert items[("RELATED_TO", PART, "out")]["evidence_text"] == WIRES, items
    assert ("DERIVES_FROM", SHEET, "out") in items, items
    part = query.node_context(owner=OWNER, node=PART, store=st)["links"]
    kinds = {(i["type"], i["id"], i["dir"]) for i in part["items"]}
    assert {("RELATED_TO", PIN_SDA, "in"), ("RELATED_TO", PIN_SCL, "in"),
            ("ATTACHES_TO", SENSOR, "out")} <= kinds, kinds
    assert part["total"] == len(part["items"]) == 3


def test_delete_edge_removes_the_record_relation_and_keeps_attachments(st):
    _seed(st)
    gone = query.delete_edge(PART, "relates_to", PIN_SDA, owner=OWNER, store=st)
    assert gone["found"] and gone["rel"] == "RELATED_TO" and gone["deleted"] == {"edges": 1}, gone
    gone = query.delete_edge(PIN_SDA, "derives_from", SHEET, owner=OWNER, store=st)
    assert gone["found"] and gone["rel"] == "DERIVES_FROM", gone
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c") == 1
    att = query.delete_edge(PART, "relates_to", SENSOR, owner=OWNER, store=st)
    assert att["found"] and att["rel"] == "ATTACHES_TO", att
    markers = {(t["src"], t["rel"], t["dst"]) for t in sync.export_delta(
        owner=OWNER, since=0, everything=True, store=st)["edge_tombstones"]}
    assert markers == {(PART, "RELATED_TO", PIN_SDA), (PIN_SDA, "DERIVES_FROM", SHEET),
                       (PART, "ATTACHES_TO:relates_to", SENSOR)}, markers


def test_delete_edge_preview_names_the_record_relation(st):
    _seed(st)
    for etype, rel, ends in (("derives_from", "DERIVES_FROM", (PIN_SDA, SHEET)),
                             ("relates_to", "RELATED_TO", (PART, PIN_SDA))):
        checked = mutation_preview.preview(st, owner=OWNER, operation="delete_edge", arguments={
            "from": ends[0], "to": ends[1], "type": etype})
        assert checked["executed"], checked
        deleted = checked["preview"]["deleted_edges"]
        assert [e["type"] for e in deleted] == [rel], checked
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO|DERIVES_FROM]->(:Record) "
                      "RETURN count(r) AS c") == 3


def test_sync_carries_the_relation_and_its_deletion(st, tmp_path):
    _seed(st)
    bundle = sync.export_delta(owner=OWNER, everything=True, store=st)
    exported = {(e["from"], e["type"], e["to"]): e for e in bundle["edges"]}
    assert exported[(PIN_SDA, "relates_to", PART)]["evidence"] == WIRES, bundle["edges"]
    assert exported[(PIN_SDA, "derives_from", SHEET)]["evidence"] == FROM_SHEET
    cfg = load_config({"data_dir": str(tmp_path / "replica")})
    replica = open_store(cfg)
    replica.provision(dim=cfg.embedding_dim)
    try:
        applied = sync.apply_delta(owner=OWNER, bundle=bundle, store=replica)
        assert applied["executed"] and not applied.get("warnings"), applied
        assert _triples(query.node_edges(PIN_SDA, owner=OWNER, store=replica)["edges"]) >= {
            (PIN_SDA, "RELATED_TO", PART), (PIN_SDA, "DERIVES_FROM", SHEET)}
        query.delete_edge(PIN_SDA, "relates_to", PART, owner=OWNER, store=st)
        delta = sync.export_delta(owner=OWNER, since=bundle["next_cursor"], everything=True,
                                  store=st)
        assert {(t["src"], t["rel"], t["dst"]) for t in delta["edge_tombstones"]} == {
            (PIN_SDA, "RELATED_TO", PART)}, delta["edge_tombstones"]
        sync.apply_delta(owner=OWNER, bundle=delta, store=replica)
        assert _count(replica, "MATCH (:Record)-[r:RELATED_TO]->(:Record) "
                               "RETURN count(r) AS c") == 1
        stale = {**bundle, "nodes": [], "edges": [
            e for e in bundle["edges"] if (e["from"], e["to"]) == (PIN_SDA, PART)]}
        sync.apply_delta(owner=OWNER, bundle=stale, store=replica)
        assert _count(replica, "MATCH (:Record)-[r:RELATED_TO]->(:Record) "
                               "RETURN count(r) AS c") == 1
    finally:
        replica.close()


def test_a_record_tombstone_applies_and_a_recreation_clears_it(st):
    _seed(st)
    marker = {"src": PIN_SDA, "dst": SHEET, "rel": "DERIVES_FROM",
              "deleted_at": revstamp.hlc_now(st)}
    sync.apply_delta(owner=OWNER, bundle={"nodes": [], "edges": [], "edge_tombstones": [marker]},
                     store=st)
    assert _count(st, "MATCH (:Record)-[r:DERIVES_FROM]->(:Record) RETURN count(r) AS c") == 0
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c") == 2
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [], "edges": [
        {"from": PIN_SDA, "to": SHEET, "type": "derives_from", "evidence": FROM_SHEET}]}, store=st)
    assert not out.get("partial") and out["warnings"] == [], out
    assert sync.export_delta(owner=OWNER, since=0, everything=True,
                             store=st)["edge_tombstones"] == []


def test_path_walks_records_but_not_through_attachments(st):
    _seed(st)
    fragment.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "concept:other-bus", "type": "concept", "title": "Other bus", "domain": "hw"}],
        "edges": [{"from": PART, "to": "concept:other-bus", "type": "relates_to",
                   "evidence": "also listed there"}]}, store=st)
    hop = query.shortest_path(SHEET, PART, owner=OWNER, store=st)
    assert hop["found"] and hop["paths"][0]["ids"] == [SHEET, PIN_SDA, PART], hop
    weighted = query.shortest_path(SHEET, PIN_SCL, owner=OWNER, weight="confidence", store=st)
    assert weighted["found"] and weighted["paths"][0]["ids"] == [SHEET, PIN_SDA, PART, PIN_SCL], weighted
    leak = query.shortest_path(SENSOR, "concept:other-bus", owner=OWNER, store=st)
    assert not leak["found"] and "no path" in leak["error"], leak
    for weight in ("hops", "confidence"):
        mixed = query.shortest_path(PART, SENSOR, owner=OWNER, weight=weight, store=st)
        assert not mixed["found"], mixed
        assert "a record paths only to another record" in mixed["error"], mixed
    same = query.shortest_path(PART, PART, owner=OWNER, store=st)
    assert same["found"] and same["length"] == 0, same


def test_decide_on_a_part_record_shows_its_pin_rows(st):
    _seed(st)
    for topic in (PART, "BME280 breakout"):
        res = query.decide(topic, owner=OWNER, store=st)
        assert res["executed"] and res["found"], res
        kinds = {n["id"]: n["kind"] for n in res["nodes"]}
        assert kinds.get(PIN_SDA) == kinds.get(PIN_SCL) == kinds.get(PART) == "record", res["nodes"]
        edges = {(e["source"], e["type"], e["target"]) for e in res["edges"]}
        assert {(PIN_SDA, "RELATED_TO", PART), (PIN_SCL, "RELATED_TO", PART),
                (PIN_SDA, "DERIVES_FROM", SHEET), (PART, "ATTACHES_TO", SENSOR)} <= edges, edges
    shallow = query.decide(SHEET, depth=1, owner=OWNER, store=st)
    assert {n["id"] for n in shallow["nodes"]} == {SHEET, PIN_SDA}, shallow["nodes"]


def test_graph_seeded_on_a_record_walks_record_relations(st):
    _seed(st)
    g = query.graph(owner=OWNER, seed=SHEET, depth=2, store=st)
    assert g["found"], g
    ids = {n["id"] for n in g["nodes"]}
    assert {SHEET, PIN_SDA, PART} <= ids, ids
    edges = {(e["source"], e["type"], e["target"]) for e in g["edges"]}
    assert {(PIN_SDA, "DERIVES_FROM", SHEET), (PIN_SDA, "RELATED_TO", PART)} <= edges, edges
    full = query.graph(owner=OWNER, store=st)
    assert (PIN_SCL, "RELATED_TO", PART) in {
        (e["source"], e["type"], e["target"]) for e in full["edges"]}


def test_a_community_path_never_passes_through_or_ends_on_a_lone_record(st):
    owner = "community:0191f0aa-1111-7abc-8def-0123456789ab"
    out = fragment.merge_fragment({"owner": owner, "nodes": [
        {"id": "concept:x", "type": "concept", "title": "X"},
        {"id": "concept:y", "type": "concept", "title": "Y"},
        {"id": "record:r", "type": "record", "title": "R"},
        {"id": "record:s", "type": "record", "title": "S"}], "edges": [
        {"from": "concept:x", "to": "record:r", "type": "relates_to", "evidence": "e"},
        {"from": "record:r", "to": "concept:y", "type": "relates_to", "evidence": "e"},
        {"from": "record:r", "to": "record:s", "type": "derives_from", "evidence": "e"}]},
        store=st, authored=True)
    assert out["warnings"] == [], out
    for weight in ("hops", "confidence"):
        through = query.shortest_path("concept:x", "concept:y", owner=owner, weight=weight, store=st)
        assert not through["found"], (weight, through)
        lone = query.shortest_path("record:r", "concept:y", owner=owner, weight=weight, store=st)
        assert not lone["found"], (weight, lone)
        assert "a record paths only to another record" in lone["error"], (weight, lone)
        pair = query.shortest_path("record:s", "record:r", owner=owner, weight=weight, store=st)
        assert pair["found"] and pair["paths"][0]["ids"] == ["record:s", "record:r"], (weight, pair)


def test_a_community_graph_still_takes_record_pairs_without_evidence(st):
    owner = "community:0191f0aa-1111-7abc-8def-0123456789ab"
    out = fragment.merge_fragment({"owner": owner, "nodes": _nodes()[:2], "edges": [
        {"from": PIN_SDA, "to": PART, "type": "relates_to"}]}, store=st, authored=True)
    assert out["warnings"] == [], out
    assert _count(st, "MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c") == 1
