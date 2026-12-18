# -*- coding: utf-8 -*-
from __future__ import annotations

import json

import pytest

from api import bulk_import, cli, fragment, query, type_activation, type_cache, type_contract as tc, type_reasoning
from engines import mentions_link
from store import StoreConfig, open_store, path_index, pkns


def _open_store(tmp_path, name: str):
    st = open_store(StoreConfig(data_dir=str(tmp_path / f"{name}.db")))
    assert st is not None
    st.migrate(dim=4)
    return st


def _seed_chunks(st, owner: str) -> None:
    d1 = pkns.key(owner, "doc:alpha")
    d2 = pkns.key(owner, "doc:beta")
    st.run(
        "CREATE (d:_DocMeta {doc_id: $d1, owner_id: $o, title: 'Alpha Doc'})",
        {"d1": d1, "o": owner},
    )
    st.run(
        "CREATE (c:Chunk {chunk_id: $c1, doc_id: $d1, owner_id: $o, chunk_index: 0, "
        "source_file: 'notes/alpha.md', text: 'Alice leads Quantum Policy and checks VIN-9001 on Alpha Engine.', "
        "lex: 'alice leads quantum policy and checks vin 9001 on alpha engine'})",
        {"c1": pkns.key(owner, "doc:alpha#0"), "d1": d1, "o": owner},
    )
    st.run(
        "CREATE (c:Chunk {chunk_id: $c2, doc_id: $d2, owner_id: $o, chunk_index: 0, "
        "source_file: 'notes/beta.md', text: 'Legacy Policy was replaced by Quantum Policy.', "
        "lex: 'legacy policy was replaced by quantum policy'})",
        {"c2": pkns.key(owner, "doc:beta#0"), "d2": d2, "o": owner},
    )


def _rich_fragment() -> dict:
    return {
        "nodes": [
            {
                "id": "concept:type.agent",
                "type": "concept",
                "title": "Agent",
                "domain": "org/ontology",
                "props": {"name": "agent", "definition": "An autonomous actor"},
            },
            {
                "id": "concept:type.engineer",
                "type": "concept",
                "title": "Engineer",
                "domain": "org/ontology",
                "props": {"name": "engineer", "definition": "Technical agent"},
            },
            {
                "id": "concept:alpha-engine",
                "type": "concept",
                "title": "Alpha Engine",
                "one_liner": "Core runtime\nwith \"quotes\" and VIN-9001",
                "domain": "eng/runtime/core",
                "tags": ["core", "tag,with,comma", "tag'quote"],
                "content_time": "2026-02-01",
                "valid_from": "2026-01-01",
                "props": {"note": "alpha details", "ref": "VIN-9001"},
            },
            {
                "id": "record:bench-1",
                "type": "record",
                "title": "Bench 1",
                "domain": "eng/runtime/core",
                "tags": ["bench"],
                "content_time": "2026-03-01",
                "valid_from": "2026-03-01",
                "valid_until": "2026-06-01",
                "props": {"metric": "p99", "value": 42, "subject_path": "vinc:store/bulk_csv.py"},
            },
            {
                "id": "episode:kickoff",
                "type": "episode",
                "title": "Kickoff",
                "date": "2026-03-05",
                "domain": "eng/runtime",
                "summary": "Launched Alpha Engine\nline2",
                "tags": ["launch", "team,a"],
            },
            {
                "id": "decision:legacy-policy",
                "type": "decision",
                "title": "Legacy Policy",
                "domain": "eng/policy",
                "props": {"valid_from": "2025-01-01", "valid_until": "2026-01-01", "rule": "old"},
            },
            {
                "id": "decision:quantum-policy",
                "type": "decision",
                "title": "Quantum Policy",
                "domain": "eng/policy",
                "props": {"valid_from": "2026-01-01", "rule": "new"},
            },
            {
                "id": "bridge:eng-to-policy",
                "type": "bridge",
                "title": "Eng to Policy Bridge",
            },
            {
                "id": "entity:alice",
                "type": "engineer",
                "types": ["engineer", "lead, role"],
                "title": "Alice",
                "domain": "org/people",
                "tags": ["owner", "a,b", "c'd"],
                "content_time": "2026-03-10",
                "valid_from": "2026-01-01",
                "props": {"team": "core"},
            },
        ],
        "edges": [
            {"type": "inherits_from", "from": "concept:type.engineer", "to": "concept:type.agent"},
            {"type": "supersedes", "from": "decision:quantum-policy", "to": "decision:legacy-policy",
             "evidence": "replaced in 2026"},
            {"type": "about", "from": "decision:quantum-policy", "to": "concept:alpha-engine",
             "evidence": "governs runtime"},
            {"type": "about", "from": "decision:quantum-policy", "to": "concept:type.agent",
             "evidence": "applies to all agents"},
            {"type": "about", "from": "episode:kickoff", "to": "concept:alpha-engine"},
            {"type": "connects_via", "from": "bridge:eng-to-policy", "to": "concept:alpha-engine", "role": "source"},
            {"type": "connects_via", "from": "bridge:eng-to-policy", "to": "decision:quantum-policy", "role": "target"},
            {"type": "relates_to", "from": "record:bench-1", "to": "concept:alpha-engine"},
            {"type": "owns", "from": "entity:alice", "to": "concept:alpha-engine", "evidence": "tech lead"},
        ],
    }


def _table_counts(st) -> dict[str, int]:
    out: dict[str, int] = {}
    for tbl in ("Concept", "Record", "Episode", "Decision", "Bridge", "Entity", "Domain", "_IdentifierIndex"):
        rows = st.run(f"MATCH (n:{tbl}) RETURN count(n) AS c") or [{"c": 0}]
        out[tbl] = int(rows[0]["c"])
    for rel in ("PARENT_OF", "IN_DOMAIN", "TYPED", "ABOUT", "ATTACHES_TO",
                "RELATED_TO", "INHERITS_FROM", "SUPERSEDES", "CONNECTS", "MENTIONS"):
        rows = st.run(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c") or [{"c": 0}]
        out[f"rel:{rel}"] = int(rows[0]["c"])
    return out


def test_bulk_import_full_parity_with_merge_fragment(tmp_path):
    owner = "u1"
    st_ref = _open_store(tmp_path, "ref")
    st_bulk = _open_store(tmp_path, "bulk")
    try:
        _seed_chunks(st_ref, owner)
        _seed_chunks(st_bulk, owner)
        frag = _rich_fragment()

        fragment.merge_fragment({**frag, "owner": owner}, store=st_ref, arrival="test")
        mentions_link.relink_all(st_ref, owner=owner)

        rep = bulk_import.bulk_import_fragment(
            frag, store=st_bulk, owner=owner, relink=True, compile_tbox=True, origin="test",
        )
        assert rep["bulk"] is True
        assert rep["bulk_created"] >= len(frag["nodes"])
        assert rep["tbox_types"] >= 2

        assert _table_counts(st_bulk) == _table_counts(st_ref)

        for q_str in (
            "MATCH (c:Concept) RETURN c.concept_id AS id, c.title AS t, c.one_liner AS o, "
            "c.domain AS d, c.tags AS tags, c.content_time AS ct, c.valid_from_date AS vf "
            "ORDER BY c.concept_id",
            "MATCH (e:Entity) RETURN e.entity_id AS id, e.type AS ty, e.types AS tys, "
            "e.title AS t, e.tags AS tags, e.valid_from_date AS vf ORDER BY e.entity_id",
            "MATCH (d:Decision) RETURN d.decision_id AS id, d.title AS t, "
            "d.valid_from_date AS vf, d.valid_until_date AS vu ORDER BY d.decision_id",
            "MATCH (ch:Chunk)-[m:MENTIONS]->(x) RETURN ch.chunk_id AS c, m.method AS meth ORDER BY c, meth",
            "MATCH (i:_IdentifierIndex) RETURN i.term AS t, i.kind AS k, i.target_id AS tid, i.field AS f "
            "ORDER BY t, k, tid, f",
        ):
            assert st_bulk.run(q_str) == st_ref.run(q_str), q_str

        res_ref_cur = query.search("Policy", store=st_ref, owner=owner, mode="current", top_k=10)
        res_bulk_cur = query.search("Policy", store=st_bulk, owner=owner, mode="current", top_k=10)
        assert [r["id"] for r in res_bulk_cur.get("results", [])] == [r["id"] for r in res_ref_cur.get("results", [])]

        res_ref_asof = query.search("Policy", store=st_ref, owner=owner, mode="as_of", as_of="2025-06-01", top_k=10)
        res_bulk_asof = query.search("Policy", store=st_bulk, owner=owner, mode="as_of", as_of="2025-06-01", top_k=10)
        assert [r["id"] for r in res_bulk_asof.get("results", [])] == [r["id"] for r in res_ref_asof.get("results", [])]

        tax_ref = type_cache.taxonomy(st_ref, owner)
        tax_bulk = type_cache.taxonomy(st_bulk, owner)
        assert tax_bulk.types == tax_ref.types
        assert tax_bulk.supertypes == tax_ref.supertypes
        assert "concept:type.agent" in tax_bulk.supertypes["concept:type.engineer"]

        inf_ref = type_reasoning.run(st_ref, owner, as_of="2027-01-01")
        inf_bulk = type_reasoning.run(st_bulk, owner, as_of="2027-01-01")
        assert inf_bulk["state"] == "done" and inf_bulk["export"]["sha256"] == inf_ref["export"]["sha256"]

        brief_ref = query.brief("entity:alice", store=st_ref, owner=owner, as_of="2027-01-01")
        brief_bulk = query.brief("entity:alice", store=st_bulk, owner=owner, as_of="2027-01-01")
        assert [d["id"] for d in (brief_bulk.get("decisions_in_force") or {}).get("decisions", [])] == [
            d["id"] for d in (brief_ref.get("decisions_in_force") or {}).get("decisions", [])
        ]
        assert any(
            d["id"] == "decision:quantum-policy"
            for d in (brief_bulk.get("decisions_in_force") or {}).get("decisions", [])
        )
    finally:
        st_ref.close()
        st_bulk.close()


def test_bulk_import_hybrid_upsert_in_memory_dedup_and_strict_empty(tmp_path):
    owner = "u1"
    st = _open_store(tmp_path, "hybrid")
    try:
        fragment.merge_fragment(
            {
                "owner": owner,
                "nodes": [
                    {"id": "concept:existing", "type": "concept", "title": "Old Title", "one_liner": "v1"},
                ],
                "edges": [],
            },
            store=st,
        )

        with pytest.raises(ValueError, match="strict_empty"):
            bulk_import.bulk_import_fragment(
                {"nodes": [{"id": "concept:new", "type": "concept", "title": "New"}], "edges": []},
                store=st,
                owner=owner,
                strict_empty=True,
            )

        rep = bulk_import.bulk_import_fragment(
            {
                "nodes": [
                    {"id": "concept:existing", "type": "concept", "title": "Updated Title", "one_liner": "v2"},
                    {"id": "concept:dup", "type": "concept", "title": "Dup 1", "props": {"a": 1}},
                    {"id": "concept:dup", "type": "concept", "title": "Dup 2", "props": {"b": 2}},
                    {"id": "concept:fresh", "type": "concept", "title": "Fresh"},
                ],
                "edges": [
                    {"type": "relates_to", "from": "concept:dup", "to": "concept:fresh"},
                    {"type": "relates_to", "from": "concept:fresh", "to": "concept:existing"},
                ],
            },
            store=st,
            owner=owner,
        )
        assert rep["bulk_created"] == 2
        assert rep["matched"] == 1
        assert rep["bulk_edges_created"] == 1
        assert rep["edges_created"] == 2

        rows = {
            r["id"]: r
            for r in st.run("MATCH (c:Concept) RETURN c.concept_id AS id, c.title AS t, c.one_liner AS o, c.props AS p")
        }
        assert rows["concept:existing"]["t"] == "Updated Title"
        assert rows["concept:existing"]["o"] == "v2"
        assert rows["concept:dup"]["t"] == "Dup 2"
        assert json.loads(rows["concept:dup"]["p"]) == {"a": 1, "b": 2}
        assert rows["concept:fresh"]["t"] == "Fresh"

        rels = st.run("MATCH (a:Concept)-[:RELATED_TO]->(b:Concept) RETURN a.concept_id AS a, b.concept_id AS b")
        assert {(r["a"], r["b"]) for r in rels} == {
            ("concept:dup", "concept:fresh"),
            ("concept:fresh", "concept:existing"),
        }
    finally:
        st.close()


def test_bulk_relink_includes_entities_and_preserves_body_mentions(tmp_path):
    owner = "u1"
    st = _open_store(tmp_path, "relink")
    try:
        _seed_chunks(st, owner)
        bulk_import.bulk_import_fragment(_rich_fragment(), store=st, owner=owner, relink=False)
        st.run(
            "MATCH (ch:Chunk {chunk_id: $c}), (co:Concept {concept_id: $k}) "
            "CREATE (ch)-[:MENTIONS {method: 'body'}]->(co)",
            {"c": pkns.key(owner, "doc:alpha#0"), "k": pkns.key(owner, "concept:alpha-engine")},
        )
        rep = bulk_import.bulk_relink(st, owner=owner, include_entities=True)
        assert rep["links"] >= 2
        assert rep["entity_links"] >= 1

        body = st.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(co:Concept) WHERE co.concept_id = $k "
            "RETURN ch.chunk_id AS c, m.method AS m",
            {"k": pkns.key(owner, "concept:alpha-engine")},
        )
        assert body == [{"c": "doc:alpha#0", "m": "body"}]

        ent_links = st.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(e:Entity) RETURN ch.chunk_id AS c, e.entity_id AS e, m.method AS m"
        )
        assert ent_links == [{"c": "doc:alpha#0", "e": "entity:alice", "m": "title"}]
    finally:
        st.close()


def test_type_activation_caches_difflib_once_per_unique_name(tmp_path, monkeypatch):
    owner = "u1"
    st = _open_store(tmp_path, "difflib")
    try:
        calls: list[str] = []
        orig = tc.nearest

        def _spy(name, known, *a, **kw):
            calls.append(name)
            return orig(name, known, *a, **kw)

        monkeypatch.setattr(tc, "nearest", _spy)
        nodes = [{"id": f"entity:p{i}", "type": "person", "title": f"P {i}"} for i in range(50)]
        nodes += [{"id": f"entity:c{i}", "type": "company", "title": f"C {i}"} for i in range(50)]
        type_activation.activate(st, nodes, [], owner=owner, path="bulk")
        assert len(calls) <= 2
    finally:
        st.close()


def test_cli_import_bulk_offline(tmp_path, capsys):
    db_path = tmp_path / "cli_bulk.db"
    pack_path = tmp_path / "pack.json"
    pack_path.write_text(json.dumps({
        "nodes": [
            {"id": "concept:cli-1", "type": "concept", "title": "CLI Bulk Node", "domain": "cli/test"},
            {"id": "entity:cli-e1", "type": "service", "title": "Billing API", "tags": ["a,b"]},
        ],
        "edges": [
            {"type": "uses", "from": "entity:cli-e1", "to": "concept:cli-1"},
        ],
    }), encoding="utf-8")

    rc = cli.main(["import", "--pack", str(pack_path), "--owner", "u1", "--bulk", "--data", str(db_path)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["bulk"] is True
    assert out["bulk_created"] >= 2

    st = open_store(StoreConfig(data_dir=str(db_path)))
    try:
        ents = st.run("MATCH (e:Entity) RETURN e.entity_id AS id, e.tags AS tags")
        assert ents == [{"id": "entity:cli-e1", "tags": ["a,b"]}]
    finally:
        st.close()


def test_bulk_import_checker_regressions_strict_empty_path_index_edges_and_domains(tmp_path):
    st = _open_store(tmp_path, "regressions")
    try:
        path_index.mark_ready(st)
        fragment.merge_fragment(
            {"owner": "u2", "nodes": [{"id": "concept:other", "type": "concept", "title": "Other"}], "edges": []},
            store=st,
        )
        rep = bulk_import.bulk_import_fragment(
            {
                "nodes": [
                    {"id": "custom/dom", "type": "domain"},
                    {"id": "record:cr", "type": "record", "title": "Code Ref Rec",
                     "props": {"code_ref": "vinc:api/b.py#fn"}},
                    {"id": "record:cr2", "type": "record", "title": "Rec 2"},
                    {"id": "decision:dcr", "type": "decision", "title": "Code Ref Dec",
                     "props": {"code_ref": "vinc:api/c.py#cls"}},
                    {"id": "decision:dcr2", "type": "decision", "title": "Dec 2"},
                    {"id": "concept:c1", "type": "concept", "title": "C1"},
                    {"id": "concept:c2", "type": "concept", "title": "C2"},
                    {"id": "bridge:b1", "type": "bridge", "title": "B1"},
                    {"id": "entity:e1", "type": "person", "title": "Bob"},
                ],
                "edges": [
                    {"type": "", "from": "entity:e1", "to": "concept:c1"},
                    {"type": "supersedes", "from": "decision:dcr", "to": "decision:dcr2"},
                    {"type": "supersedes", "from": "decision:dcr", "to": "decision:dcr", "evidence": "self"},
                    {"type": "supersedes", "from": "concept:c1", "to": "concept:c2", "evidence": "not doc mirror"},
                    {"type": "returns_to", "from": "concept:c1", "to": "concept:c2", "evidence": "not roles"},
                    {"type": "relates_to", "from": "record:cr", "to": "record:cr2"},
                    {"type": "relates_to", "from": "concept:c1", "to": "concept:c2",
                     "evidence": f"bad{pkns.SEP}sep"},
                    {"type": "relates_to", "from": "concept:c1", "to": "concept:c2",
                     "confidence": "high", "created": "2025-05-05T00:00:00Z", "origin": "ext"},
                    {"type": "connects_via", "from": "bridge:b1", "to": "concept:c1", "role": "source"},
                    {"type": "connects_via", "from": "bridge:b1", "to": "concept:c1", "role": "target"},
                ],
            },
            store=st,
            owner="u1",
            strict_empty=True,
        )
        assert rep["bulk"] is True
        doms = {r["n"] for r in st.run("MATCH (d:Domain) RETURN d.name AS n")}
        assert "custom/dom" in doms

        paths = {r["p"] for r in st.run("MATCH (p:Path) RETURN p.path AS p")}
        assert {"vinc:api/b.py", "vinc:api/c.py"} <= paths

        assert st.run("MATCH ()-[r:TYPED]->() RETURN count(r) AS c")[0]["c"] == 0
        assert st.run("MATCH ()-[r:SUPERSEDES]->() RETURN count(r) AS c")[0]["c"] == 0
        assert st.run("MATCH ()-[r:RETURNS_TO]->() RETURN count(r) AS c")[0]["c"] == 0
        assert st.run("MATCH (:Record)-[r:RELATED_TO]->(:Record) RETURN count(r) AS c")[0]["c"] == 0

        rel = st.run(
            "MATCH (:Concept)-[r:RELATED_TO]->(:Concept) "
            "RETURN r.confidence AS cf, r.created AS cr, r.origin AS o"
        )
        assert rel == [{"cf": None, "cr": "2025-05-05T00:00:00Z", "o": None}]
        assert any("confidence not a number" in w for w in rep["warnings"])

        conn_roles = sorted(
            r["role"] for r in st.run("MATCH (:Bridge)-[r:CONNECTS]->(:Concept) RETURN r.role AS role")
        )
        assert conn_roles == ["source", "target"]
    finally:
        st.close()


def test_compute_links_indexed_matches_mentions_link():
    chunks = [
        {"chunk_id": "d1#0", "source_file": "a/spec.md", "text": "C++ runtime and Alpha Engine on alpha_stem."},
        {"chunk_id": "d2#0", "source_file": "b/other.md", "text": "Only beta appears here with C++."},
    ]
    targets = [
        {"concept_id": "concept:cpp", "title": "C++", "stem": "", "source_file": ""},
        {"concept_id": "concept:alpha", "title": "Alpha Engine", "stem": "", "source_file": ""},
        {"concept_id": "concept:by-src", "title": "Unmatched Long Title XYZ", "stem": "", "source_file": "x/spec.md"},
        {"concept_id": "concept:by-stem", "title": "Unmatched Two", "stem": "alpha_stem", "source_file": ""},
    ]
    assert bulk_import.compute_links_indexed(chunks, targets) == mentions_link.compute_links(chunks, targets, cache=None)
