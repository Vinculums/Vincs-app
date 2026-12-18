from __future__ import annotations

import json
from pathlib import Path

from api import edge_routing, fragment, graph_edit, graphmd, mutation_preview, node_schema, query
from store import embedded_schema as es
from store import pkns, querybase as qb
from store.backend import open_store
from store.config import app_store_config
from store.embedded_backend import import_driver
from vinc_mcp import rest_api, rest_routes, tools

OWNER = "user:v26-test"


def _open(path: Path):
    s = open_store(app_store_config(str(path)))
    s.migrate(dim=768)
    return s


def test_schema_v26_ddl_and_version_gated_migrations():
    assert es.SCHEMA_VERSION >= 26
    ddl = "\n".join(es.render_embedded_ddl(dim=768))
    entity_ddl = next(line for line in ddl.splitlines() if line.startswith("CREATE NODE TABLE Entity"))
    assert "domain STRING" in entity_ddl
    assert "props STRING" in entity_ddl

    in_domain_ddl = next(line for line in ddl.splitlines() if line.startswith("CREATE REL TABLE IN_DOMAIN"))
    assert "FROM Entity TO Domain" in in_domain_ddl

    typed_ddl = next(line for line in ddl.splitlines() if line.startswith("CREATE REL TABLE TYPED"))
    for pair in ("FROM Entity TO Entity", "FROM Entity TO Concept", "FROM Concept TO Entity",
                 "FROM Entity TO Decision", "FROM Decision TO Entity"):
        assert pair in typed_ddl, typed_ddl
    for col in ("type STRING", "evidence STRING", "confidence DOUBLE", "props STRING", "origin STRING"):
        assert col in typed_ddl, typed_ddl
    assert "TYPED" in es.EDGE_EVIDENCE_RELS
    assert "TYPED" in es.EDGE_ORIGIN_RELS

    v26 = es.migration_statements(25)
    assert "ALTER TABLE Entity ADD domain STRING DEFAULT ''" in v26
    assert "ALTER TABLE Entity ADD props STRING DEFAULT ''" in v26
    assert "ALTER TABLE IN_DOMAIN ADD FROM Entity TO Domain" in v26
    for pair in ("FROM Entity TO Concept", "FROM Concept TO Entity",
                 "FROM Entity TO Decision", "FROM Decision TO Entity"):
        assert f"ALTER TABLE TYPED ADD {pair}" in v26
    for col, typ, default in (("evidence", "STRING", "''"),
                              ("origin", "STRING", "''"), ("props", "STRING", "''")):
        assert f"ALTER TABLE TYPED ADD {col} {typ} DEFAULT {default}" in v26
    assert "ALTER TABLE TYPED ADD confidence DOUBLE" in v26
    assert "ALTER TABLE TYPED ADD confidence DOUBLE DEFAULT 0.0" not in v26
    later = set(es.migration_statements(es.ENTITY_TYPES_VERSION - 1))
    assert not [s for s in es.migration_statements(26) if ("Entity" in s or "TYPED" in s) and s not in later]


def test_edge_routing_and_kept_fields_open_entity_cross_kind():
    assert {"title", "tags", "domain", "props"} <= node_schema.KEPT_FIELDS["Entity"]
    for src, dst in (("Person", "Paper"), ("Person", "concept"), ("concept", "Person"),
                     ("Person", "decision"), ("decision", "Person")):
        routed = edge_routing.edge_route(src, dst, "authored")
        assert isinstance(routed, edge_routing.EdgeRoute) and routed.route == edge_routing.TYPED
    for src, dst in (("Person", "record"), ("record", "Person"), ("Person", "episode"), ("episode", "Person")):
        routed = edge_routing.edge_route(src, dst, "authored")
        assert isinstance(routed, edge_routing.EdgeRefusal)


def test_entity_props_topic_and_cross_kind_typed_round_trip_and_reads(tmp_path):
    store = _open(tmp_path / "db")
    try:
        res = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:ana", "type": "Person", "title": "Ana Souza",
                 "domain": "people/research", "tags": ["ml"],
                 "props": {"orcid": "0000-0001", "h_index": 44}},
                {"id": "person:ben", "type": "Person", "title": "Ben Okafor",
                 "domain": "people/research", "props": {"h_index": 14}},
                {"id": "concept:gnn", "type": "concept", "title": "Graph Neural Networks",
                 "domain": "ml/graphs"},
                {"id": "decision:use-gnn", "type": "decision", "title": "Use GNN",
                 "domain": "ml/graphs", "props": {"valid_from": "2026-11-01"}},
            ],
            "edges": [
                {"from": "person:ana", "to": "person:ben", "type": "collaborates_with",
                 "evidence": "joint paper", "confidence": 0.9, "props": {"since": 2022}},
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "lead author", "confidence": 0.85, "props": {"role": "first", "year": 2025}},
                {"from": "decision:use-gnn", "to": "person:ana", "type": "decided_by",
                 "evidence": "design review", "props": {"chair": True}},
            ],
        }, store=store, read_back=True)
        assert res["executed"] is True
        assert not any("not persisted" in w for w in res.get("warnings") or []), res["warnings"]
        stored = {n["id"]: n for n in res.get("stored") or []}
        assert stored["person:ana"]["domain"] == "people/research"
        assert stored["person:ana"]["props"] == {"orcid": "0000-0001", "h_index": 44}

        node_res = query.node("person:ana", owner=OWNER, store=store)
        assert node_res["found"] is True
        assert node_res["node"]["domain"] == "people/research"
        assert node_res["node"]["props"] == {"orcid": "0000-0001", "h_index": 44}

        ctx_e = query.node_context(node="person:ana", owner=OWNER, with_evidence=True, store=store)
        assert ctx_e["domain"] == "people/research"
        assert ctx_e["props"] == {"orcid": "0000-0001", "h_index": 44}
        ctx_items = {(i["id"], i["subtype"], i["dir"]): i for i in ctx_e["links"]["items"]}
        assert ("concept:gnn", "researches", "out") in ctx_items
        assert ctx_items[("concept:gnn", "researches", "out")]["evidence_text"] == "lead author"
        assert ctx_items[("concept:gnn", "researches", "out")]["confidence"] == 0.85
        assert ctx_items[("concept:gnn", "researches", "out")]["props"] == {"role": "first", "year": 2025}
        assert ("decision:use-gnn", "decided_by", "in") in ctx_items

        ctx_c = query.node_context(node="concept:gnn", owner=OWNER, with_evidence=True, store=store)
        assert any(i["id"] == "person:ana" and i["type"] == "TYPED" and i.get("subtype") == "researches"
                   for i in ctx_c["links"]["items"]), ctx_c["links"]["items"]

        nb_e = query.neighbors("person:ana", owner=OWNER, store=store)
        nb_e_ids = {(r["id"], r.get("subtype"), r["dir"]) for r in nb_e["neighbors"]}
        assert ("concept:gnn", "researches", "out") in nb_e_ids
        assert ("decision:use-gnn", "decided_by", "in") in nb_e_ids
        assert ("person:ben", "collaborates_with", "out") in nb_e_ids

        nb_c = query.neighbors("concept:gnn", owner=OWNER, store=store)
        assert any(r["id"] == "person:ana" and r["rel"] == "TYPED" and r.get("subtype") == "researches"
                   for r in nb_c["neighbors"]), nb_c["neighbors"]

        nb_dom = query.neighbors("domain:people/research", owner=OWNER, store=store)
        assert any(r["id"] == "person:ana" and r["rel"] == "IN_DOMAIN" for r in nb_dom["neighbors"])

        edges_res = query.node_edges("person:ana", owner=OWNER, store=store)
        typed_edges = {(e["from"], e["to"], e.get("subtype")): e
                       for e in edges_res["edges"] if e["type"] == "TYPED"}
        assert typed_edges[("person:ana", "concept:gnn", "researches")]["props"] == {
            "role": "first", "year": 2025}
        assert typed_edges[("person:ana", "concept:gnn", "researches")]["evidence"] == "lead author"

        g_e = query.graph(seed="person:ana", depth=1, owner=OWNER, store=store)
        g_e_nodes = {n["id"]: n for n in g_e["nodes"]}
        assert g_e_nodes["person:ana"]["domain"] == "people/research"
        assert g_e_nodes["person:ana"]["props"] == {"orcid": "0000-0001", "h_index": 44}
        assert "concept:gnn" in g_e_nodes
        assert "decision:use-gnn" in g_e_nodes

        g_c = query.graph(seed="concept:gnn", depth=1, owner=OWNER, store=store)
        g_c_nodes = {n["id"]: n for n in g_c["nodes"]}
        assert "person:ana" in g_c_nodes
        assert any(e["source"] == "person:ana" and e["target"] == "concept:gnn" and e["type"] == "researches"
                   for e in g_c["edges"]), g_c["edges"]
    finally:
        store.close()


def test_parallel_typed_edges_merge_props_and_report_and_delete_edge_works(tmp_path):
    store = _open(tmp_path / "db")
    try:
        r1 = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:ana", "type": "Person", "title": "Ana"},
                {"id": "concept:gnn", "type": "concept", "title": "GNN"},
            ],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "2024 paper", "props": {"since": 2024, "role": "author"}},
            ],
        }, store=store)
        assert r1["merged"]["edges"]["created"] == 1

        r2 = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "2025 follow-up", "props": {"until": 2025, "role": "lead"}},
            ],
        }, store=store)
        assert r2["merged"]["edges"].get("merged") == 1
        assert any("merged" in w and "props" in w for w in r2.get("warnings") or []), r2["warnings"]

        edges = [e for e in query.node_edges("person:ana", owner=OWNER, store=store)["edges"]
                 if e["type"] == "TYPED"]
        assert len(edges) == 1
        assert edges[0]["props"] == {"since": 2024, "until": 2025, "role": "lead"}

        prev = mutation_preview.preview(
            store, owner=OWNER, operation="delete_edge",
            arguments={"from": "person:ana", "to": "concept:gnn", "type": "researches"})
        assert prev["executed"] is True and len(prev["preview"]["deleted_edges"]) == 1

        del_res = graph_edit.delete_edge("person:ana", "researches", "concept:gnn",
                                         owner=OWNER, store=store)
        assert del_res["executed"] is True and del_res["found"] is True
        assert del_res["deleted"] == {"edges": 1}
        after = [e for e in query.node_edges("person:ana", owner=OWNER, store=store)["edges"]
                 if e["type"] == "TYPED"]
        assert after == []
    finally:
        store.close()


def test_old_v25_store_opens_and_migrates_to_v26(tmp_path):
    path = tmp_path / "old_v25"
    _create_genuine_v25_db(path)

    reopened = _open(path)
    try:
        ver = reopened.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
        assert ver[0]["v"] == str(es.SCHEMA_VERSION)
        res = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:ana", "type": "Person", "title": "Ana",
                 "domain": "people/ml", "props": {"h_index": 44}},
            ],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "migrated", "props": {"year": 2026}},
            ],
        }, store=reopened)
        assert res["executed"] is True
        n = query.node("person:ana", owner=OWNER, store=reopened)["node"]
        assert n["domain"] == "people/ml" and n["props"] == {"h_index": 44}
        assert n["tags"] == ["old"]
        edges = {e.get("subtype"): e
                 for e in query.node_edges("person:ana", owner=OWNER, store=reopened)["edges"]
                 if e["type"] == "TYPED"}
        assert "knows" in edges and edges["knows"]["confidence"] is None
        assert "researches" in edges and edges["researches"]["props"] == {"year": 2026}
        assert edges["researches"]["confidence"] is None
    finally:
        reopened.close()


def test_graphmd_describes_open_entities_accurately():
    en_nodes = "\n".join(graphmd.schema_section("nodes", "en"))
    ko_nodes = "\n".join(graphmd.schema_section("nodes", "ko"))
    assert "domain and props are dropped" not in en_nodes
    assert "domain·props 는 경고와 함께 버린다" not in ko_nodes
    assert "Concept" in en_nodes and "Decision" in en_nodes
    assert "write them as a Record" not in graphmd._TPL_EN
    assert "Record 로 넣으십시오" not in graphmd._TPL_KO


def test_d1_entity_domain_in_vinc_domains(tmp_path):
    store = _open(tmp_path / "db")
    try:
        fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:ana", "type": "Person", "title": "Ana", "domain": "people/research"},
                {"id": "person:ben", "type": "Person", "title": "Ben", "domain": "ml/graphs"},
                {"id": "concept:gnn", "type": "concept", "title": "GNN", "domain": "ml/graphs"},
            ],
            "edges": [],
        }, store=store)
        rows = {r["domain"]: r for r in query.domains(owner=OWNER, store=store)["rows"]}
        assert "people/research" in rows, rows
        assert rows["people/research"]["entities"] == 1
        assert rows["people/research"]["total"] == 1
        assert rows["ml/graphs"]["concepts"] == 1
        assert rows["ml/graphs"]["entities"] == 1
        assert rows["ml/graphs"]["total"] == 2
        names = qb.domain_names(owner=OWNER, store=store)
        assert {"people/research", "ml/graphs"} <= names
        assert "Entity" in qb.domain_counts_plan().cypher
        assert "Entity" in qb.domain_names_plan().cypher
    finally:
        store.close()


def test_d2_delete_edge_rest_subtype_and_reference():
    found = rest_routes.find_route("DELETE", "/v1/edges")
    assert found is not None
    route, fields = found
    assert "subtype" in route.query
    args = rest_api._arguments(
        route,
        fields,
        {"from_id": "person:ana", "to_id": "concept:gnn", "type": "TYPED", "subtype": "researches"},
        {},
    )
    assert args["type"] == "TYPED" and args["subtype"] == "researches"

    root = Path(__file__).resolve().parents[2]
    openapi = json.loads((root / "vinc_mcp/openapi_v1.json").read_text(encoding="utf-8"))
    params = [p["name"] for p in openapi["paths"]["/v1/edges"]["delete"]["parameters"]]
    assert "subtype" in params

    del_tool = next(t for t in tools.TOOLS if t["name"] == "vinc_delete_edge")
    assert "any authored TYPED relation name" not in del_tool["reference"]
    assert "subtype" in del_tool["reference"] and "TYPED" in del_tool["reference"]

    ref_doc = json.loads((root / "vinc_mcp/tool_reference.json").read_text(encoding="utf-8"))
    ref_tool = next(t for t in ref_doc["tools"] if t["name"] == "vinc_delete_edge")
    assert ref_tool["reference"] == del_tool["reference"]
    assert "any authored TYPED relation name" not in ref_tool["reference"]


def test_d3_entity_seed_depth_one_does_not_leak_two_hop(tmp_path):
    store = _open(tmp_path / "db")
    try:
        fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:e1", "type": "Person", "title": "E1"},
                {"id": "person:e2", "type": "Person", "title": "E2"},
                {"id": "person:e3", "type": "Person", "title": "E3"},
                {"id": "concept:gnn", "type": "concept", "title": "GNN"},
                {"id": "decision:d1", "type": "decision", "title": "D1"},
            ],
            "edges": [
                {"from": "person:e1", "to": "person:e2", "type": "links"},
                {"from": "person:e2", "to": "person:e3", "type": "links"},
                {"from": "person:e2", "to": "concept:gnn", "type": "researches"},
                {"from": "person:e1", "to": "decision:d1", "type": "decides"},
            ],
        }, store=store)
        g1 = query.graph(owner=OWNER, seed="person:e1", depth=1, store=store)
        nids1 = {n["id"] for n in g1["nodes"]}
        assert nids1 == {"person:e1", "person:e2", "decision:d1"}, nids1
        for edge in g1["edges"]:
            assert edge["source"] in nids1 and edge["target"] in nids1

        g2 = query.graph(owner=OWNER, seed="person:e1", depth=2, store=store)
        nids2 = {n["id"] for n in g2["nodes"]}
        assert {"person:e1", "person:e2", "person:e3", "concept:gnn", "decision:d1"} == nids2
    finally:
        store.close()


def _create_genuine_v25_db(db_path: Path) -> None:
    lb, _ = import_driver()
    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    v25_overrides = {
        "CREATE NODE TABLE Concept": (
            "CREATE NODE TABLE Concept("
            "concept_id STRING, stem STRING, owner_id STRING, domain STRING, topic STRING, "
            "title STRING, one_liner STRING, status STRING, created STRING, tags STRING[], "
            "source_file STRING, props STRING, content_time STRING, updated_at STRING, "
            "rev INT64, sync_seq INT64, PRIMARY KEY(concept_id))"
        ),
        "CREATE NODE TABLE Entity": (
            "CREATE NODE TABLE Entity ("
            "entity_id STRING, type STRING, title STRING, owner_id STRING, theme_id STRING, "
            "tags STRING[], updated_at STRING, rev INT64, sync_seq INT64, PRIMARY KEY (entity_id))"
        ),
        "CREATE REL TABLE IN_DOMAIN": (
            "CREATE REL TABLE IN_DOMAIN ("
            "FROM Concept TO Domain, FROM Record TO Domain, FROM Episode TO Domain, FROM Decision TO Domain)"
        ),
        "CREATE REL TABLE TYPED": (
            "CREATE REL TABLE TYPED (FROM Entity TO Entity, type STRING, created STRING)"
        ),
    }
    for stmt in es.render_embedded_ddl(dim=768):
        replaced = next((v for k, v in v25_overrides.items() if stmt.startswith(k)), stmt)
        conn.execute(replaced)
    conn.execute("CREATE (:_SchemaMeta {key: 'schema_version', value: '25'})")
    k_ana = pkns.key(OWNER, "person:ana")
    k_old = pkns.key(OWNER, "person:old")
    k_gnn = pkns.key(OWNER, "concept:gnn")
    conn.execute(
        "CREATE (:Entity {entity_id: $id, type: 'Person', title: 'Ana', "
        "owner_id: $o, theme_id: '', tags: ['old'], updated_at: '2026-01-01', rev: 1, sync_seq: 1})",
        {"id": k_ana, "o": OWNER},
    )
    conn.execute(
        "CREATE (:Entity {entity_id: $id, type: 'Person', title: 'Old', "
        "owner_id: $o, theme_id: '', tags: [], updated_at: '2026-01-01', rev: 1, sync_seq: 2})",
        {"id": k_old, "o": OWNER},
    )
    conn.execute(
        "CREATE (:Concept {concept_id: $id, stem: 'gnn', owner_id: $o, "
        "domain: 'ml', topic: '', title: 'GNN', one_liner: '', status: 'active', "
        "created: '2026-01-01', tags: [], source_file: '', props: '{}', content_time: '', "
        "updated_at: '2026-01-01', rev: 1, sync_seq: 3})",
        {"id": k_gnn, "o": OWNER},
    )
    conn.execute(
        "MATCH (a:Entity {entity_id: $a}), (b:Entity {entity_id: $b}) "
        "CREATE (a)-[:TYPED {type: 'knows', created: '2026-01-01'}]->(b)",
        {"a": k_ana, "b": k_old},
    )
    conn.close()
    db.close()


def test_d4_migrated_v25_typed_edge_omitted_confidence_is_none(tmp_path):
    db_path = tmp_path / "v25_genuine"
    _create_genuine_v25_db(db_path)

    store = _open(db_path)
    try:
        ver = store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
        assert ver[0]["v"] == str(es.SCHEMA_VERSION)
        fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "paper", "props": {"year": 2026}},
            ],
        }, store=store)
        edges = {e.get("subtype"): e
                 for e in query.node_edges("person:ana", owner=OWNER, store=store)["edges"]
                 if e["type"] == "TYPED"}
        assert "knows" in edges and edges["knows"]["confidence"] is None, edges["knows"]
        assert "researches" in edges and edges["researches"]["confidence"] is None, edges["researches"]
        assert edges["researches"]["props"] == {"year": 2026}
    finally:
        store.close()


def test_d5_typed_edge_origin_only_update_persists(tmp_path):
    store = _open(tmp_path / "db")
    try:
        fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "person:ana", "type": "Person", "title": "Ana"},
                {"id": "concept:gnn", "type": "concept", "title": "GNN"},
            ],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "paper", "origin": "auto:import"},
            ],
        }, store=store, keep_origin=True)
        r2 = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "paper", "origin": "manual"},
            ],
        }, store=store, keep_origin=True)
        assert r2["merged"]["edges"].get("merged") == 1, r2["merged"]["edges"]
        assert r2["merged"]["edges"].get("unchanged", 0) == 0, r2["merged"]["edges"]
        edges = [e for e in query.node_edges("person:ana", owner=OWNER, store=store)["edges"]
                 if e["type"] == "TYPED"]
        assert len(edges) == 1 and edges[0].get("origin") == "manual", edges[0]

        r3 = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [],
            "edges": [
                {"from": "person:ana", "to": "concept:gnn", "type": "researches",
                 "evidence": "paper", "origin": "manual"},
            ],
        }, store=store, keep_origin=True)
        assert r3["merged"]["edges"].get("unchanged") == 1, r3["merged"]["edges"]
    finally:
        store.close()
