# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json

import pytest

from store import StoreConfig, open_store
from store.backend import ReadOnlyError
from store import bulk_csv, pkns


def _open_temp_store(tmp_path, *, dim: int = 4):
    st = open_store(StoreConfig(data_dir=str(tmp_path / "bulk.db")))
    assert st is not None
    st.migrate(dim=dim)
    return st


def test_copy_nodes_multiline_quotes_null_vs_empty_and_dates(tmp_path):
    st = _open_temp_store(tmp_path)
    try:
        assert bulk_csv.supports_bulk_csv(st)
        o = "u1"
        c1_id = pkns.key(o, "concept:c1")
        c2_id = pkns.key(o, "concept:c2")
        tricky_title = 'Line1\n"Quoted" \\ \'single\', comma 한글'
        tricky_ol = "a\r\nb\nc\\end\\"
        tricky_props = json.dumps({"note": 'v\n"q"\\', "arr": [1, 2]}, ensure_ascii=False)
        rows = [
            {
                "concept_id": c1_id,
                "stem": None,
                "owner_id": o,
                "domain": "ops/test",
                "topic": None,
                "title": tricky_title,
                "one_liner": tricky_ol,
                "status": "active",
                "created": "2026-01-01T00:00:00Z",
                "tags": ["alpha", "beta"],
                "source_file": None,
                "props": tricky_props,
                "content_time": "2026-01-01",
                "valid_from_date": datetime.date(2026, 1, 1),
                "valid_until_date": "2026-12-31",
                "valid_from_prec": "day",
                "valid_until_prec": "day",
                "updated_at": "2026-01-01T00:00:00Z",
                "rev": 1,
                "sync_seq": 0,
            },
            {
                "concept_id": c2_id,
                "stem": None,
                "owner_id": o,
                "domain": None,
                "topic": None,
                "title": "",
                "one_liner": "",
                "status": None,
                "created": "2026-01-01T00:00:00Z",
                "tags": [],
                "source_file": None,
                "props": None,
                "content_time": None,
                "valid_from_date": None,
                "valid_until_date": None,
                "valid_from_prec": None,
                "valid_until_prec": None,
                "updated_at": "2026-01-01T00:00:00Z",
                "rev": 2,
                "sync_seq": 7,
            },
        ]
        rep = bulk_csv.copy_nodes(st, "Concept", rows)
        assert rep == {"rows": 2, "patched_fields": 0}
        got = st.run(
            "MATCH (c:Concept) RETURN c.concept_id AS id, c.stem AS stem, c.title AS t, "
            "c.one_liner AS o, c.tags AS tags, c.props AS props, c.valid_from_date AS vf, "
            "c.valid_until_date AS vu, c.rev AS rev, c.sync_seq AS seq ORDER BY c.concept_id"
        )
        by_id = {r["id"]: r for r in got}
        assert by_id["concept:c1"]["t"] == tricky_title
        assert by_id["concept:c1"]["o"] == tricky_ol
        assert by_id["concept:c1"]["stem"] is None
        assert by_id["concept:c1"]["tags"] == ["alpha", "beta"]
        assert by_id["concept:c1"]["props"] == tricky_props
        assert str(by_id["concept:c1"]["vf"]) == "2026-01-01"
        assert str(by_id["concept:c1"]["vu"]) == "2026-12-31"
        assert by_id["concept:c2"]["t"] == ""
        assert by_id["concept:c2"]["o"] == ""
        assert by_id["concept:c2"]["stem"] is None
        assert by_id["concept:c2"]["tags"] == []
        assert by_id["concept:c2"]["rev"] == 2
        assert by_id["concept:c2"]["seq"] == 7
        raw_ids = {r["id"] for r in st.run("MATCH (c:Concept) RETURN c.concept_id AS id", raw=True)}
        assert raw_ids == {c1_id, c2_id}
    finally:
        st.close()


def test_copy_nodes_generalized_string_list_patch_and_chunking(tmp_path):
    st = _open_temp_store(tmp_path)
    try:
        o = "u1"
        rows = []
        for i in range(5):
            rows.append({
                "entity_id": pkns.key(o, f"entity:e{i}"),
                "type": "person",
                "title": f"Entity {i}",
                "owner_id": o,
                "theme_id": "",
                "tags": [f"a,b,{i}", f"c'd_{i}", f'e"f_{i}', f"[g]_{i}", f"h\\i_{i}", ""],
                "domain": None,
                "props": None,
                "types": ["person", f"lead, role {i}"],
                "created": "2026-01-01T00:00:00Z",
                "content_time": None,
                "valid_from_date": None,
                "valid_until_date": None,
                "valid_from_prec": None,
                "valid_until_prec": None,
                "updated_at": "2026-01-01T00:00:00Z",
                "rev": 1,
                "sync_seq": 0,
            })
        rep = bulk_csv.copy_nodes(st, "Entity", rows, chunk_size=2)
        assert rep == {"rows": 5, "patched_fields": 10}
        got = st.run(
            "MATCH (e:Entity) RETURN e.entity_id AS id, e.tags AS tags, e.types AS types "
            "ORDER BY e.entity_id"
        )
        assert len(got) == 5
        for i, r in enumerate(got):
            assert r["tags"] == [f"a,b,{i}", f"c'd_{i}", f'e"f_{i}', f"[g]_{i}", f"h\\i_{i}", ""]
            assert r["types"] == ["person", f"lead, role {i}"]

        ep_rows = [{
            "episode_id": pkns.key(o, "episode:ep1"),
            "title": "Ep 1",
            "date": "2026-05-01",
            "owner_id": o,
            "tenant_id": None,
            "domain": "ops",
            "workspace": None,
            "mode": None,
            "summary": "line1\nline2",
            "completed_items": ["done, item 1", "item 'two'"],
            "patterns": ['pat "a"', "pat\nb"],
            "source_file": None,
            "pinned": True,
            "tags": ["safe-tag"],
            "access_count": 3,
            "last_access": None,
            "props": None,
            "updated_at": "2026-05-01T00:00:00Z",
            "rev": 1,
            "sync_seq": 0,
        }]
        ep_rep = bulk_csv.copy_nodes(st, "Episode", ep_rows, chunk_size=2)
        assert ep_rep == {"rows": 1, "patched_fields": 2}
        ep = st.run(
            "MATCH (e:Episode) RETURN e.completed_items AS ci, e.patterns AS p, "
            "e.tags AS tags, e.pinned AS pinned, e.access_count AS ac"
        )[0]
        assert ep["ci"] == ["done, item 1", "item 'two'"]
        assert ep["p"] == ['pat "a"', "pat\nb"]
        assert ep["tags"] == ["safe-tag"]
        assert ep["pinned"] is True
        assert ep["ac"] == 3
    finally:
        st.close()


def test_copy_nodes_nodevec_dense_and_colbert_single_pass_and_matrix_invalidation(tmp_path):
    st = _open_temp_store(tmp_path, dim=4)
    try:
        o = "u1"
        assert st.search("node_vector", [1.0, 0.0, 0.0, 0.0], top_k=5) == []
        nv_rows = [
            {
                "vec_id": f"{o}::concept:c1",
                "node_id": pkns.key(o, "concept:c1"),
                "kind": "concept",
                "owner_id": o,
                "title": 'Title\n"1"',
                "text": "dense + colbert text",
                "model": "test-m",
                "embedding": [1.0, 0.0, 0.0, 0.0],
                "encoder_runtime": "rt-test",
                "colbert": "AQIDBA==",
                "colbert_books": "books-1",
                "colbert_hash": "hash-1",
            },
            {
                "vec_id": f"{o}::concept:c2",
                "node_id": pkns.key(o, "concept:c2"),
                "kind": "concept",
                "owner_id": o,
                "title": "Title 2",
                "text": "second node",
                "model": "test-m",
                "embedding": [0.0, 1.0, 0.0, 0.0],
                "encoder_runtime": "rt-test",
                "colbert": "BQYHCA==",
                "colbert_books": "books-1",
                "colbert_hash": "hash-2",
            },
        ]
        rep = bulk_csv.copy_nodes(st, "NodeVec", nv_rows)
        assert rep == {"rows": 2, "patched_fields": 0}
        got = st.run(
            "MATCH (n:NodeVec) RETURN n.vec_id AS v, n.embedding AS e, n.colbert AS cb, "
            "n.colbert_books AS b, n.colbert_hash AS h ORDER BY n.vec_id"
        )
        assert len(got) == 2
        assert got[0]["e"] == [1.0, 0.0, 0.0, 0.0]
        assert got[0]["cb"] == "AQIDBA=="
        assert got[0]["b"] == "books-1"
        assert got[0]["h"] == "hash-1"

        hits = st.search("node_vector", [1.0, 0.0, 0.0, 0.0], top_k=2)
        assert hits and hits[0]["id"] == "concept:c1"
    finally:
        st.close()


def test_copy_rels_typed_and_mentions_with_ensure_rel_pair(tmp_path):
    st = _open_temp_store(tmp_path)
    try:
        o = "u1"
        c_id = pkns.key(o, "concept:c1")
        e_id = pkns.key(o, "entity:e1")
        ch_id = pkns.key(o, "doc1:0")
        bulk_csv.copy_nodes(st, "Concept", [{
            "concept_id": c_id, "owner_id": o, "title": "C1", "one_liner": "",
            "created": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
            "rev": 1, "sync_seq": 0,
        }])
        bulk_csv.copy_nodes(st, "Entity", [{
            "entity_id": e_id, "type": "person", "title": "Alice", "owner_id": o,
            "theme_id": "", "tags": [], "types": ["person"],
            "created": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
            "rev": 1, "sync_seq": 0,
        }])
        bulk_csv.copy_nodes(st, "Chunk", [{
            "chunk_id": ch_id, "doc_id": pkns.key(o, "doc1"), "owner_id": o,
            "seq": 0, "text": "Alice met C1", "lex": "alice met c1",
            "heading": "", "page": 0, "char_start": 0, "char_end": 12,
        }])

        r1 = bulk_csv.copy_rels(st, "TYPED", "Concept", "Entity", [{
            "from": c_id, "to": e_id, "type": "about", "evidence": 'ev\n"quoted"',
            "confidence": 0.875, "props": "{}", "created": "2026-01-01T00:00:00Z",
            "origin": "bulk",
        }])
        assert r1["rows"] == 1
        got_t = st.run(
            "MATCH (c:Concept)-[r:TYPED]->(e:Entity) "
            "RETURN c.concept_id AS a, e.entity_id AS b, r.type AS t, r.evidence AS ev, r.confidence AS cf"
        )
        assert got_t == [{"a": "concept:c1", "b": "entity:e1", "t": "about", "ev": 'ev\n"quoted"', "cf": 0.875}]

        r2 = bulk_csv.copy_rels(st, "MENTIONS", "Chunk", "Entity", [{
            "from": ch_id, "to": e_id, "method": "title",
        }], ensure_pair=True)
        assert r2["rows"] == 1
        got_m = st.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(e:Entity) "
            "RETURN ch.chunk_id AS a, e.entity_id AS b, m.method AS m"
        )
        assert got_m == [{"a": "doc1:0", "b": "entity:e1", "m": "title"}]
        raw_m = st.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(e:Entity) "
            "RETURN ch.chunk_id AS a, e.entity_id AS b",
            raw=True,
        )
        assert raw_m == [{"a": ch_id, "b": e_id}]
    finally:
        st.close()


def test_copy_nodes_migrated_column_order_with_dynamic_string_list_col(tmp_path):
    st = _open_temp_store(tmp_path)
    try:
        st.run("ALTER TABLE Entity ADD aliases STRING[] DEFAULT []", raw=True)
        o = "u1"
        e_id = pkns.key(o, "entity:alias-1")
        rep = bulk_csv.copy_nodes(st, "Entity", [{
            "entity_id": e_id,
            "type": "person",
            "title": "Robert",
            "owner_id": o,
            "theme_id": "",
            "tags": ["safe"],
            "types": ["person"],
            "aliases": ["Bob, Jr.", "Bobby 'B'"],
            "created": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
            "rev": 1,
            "sync_seq": 0,
        }])
        assert rep == {"rows": 1, "patched_fields": 1}
        got = st.run("MATCH (e:Entity) RETURN e.aliases AS al, e.tags AS tags")
        assert got == [{"al": ["Bob, Jr.", "Bobby 'B'"], "tags": ["safe"]}]
    finally:
        st.close()


def test_copy_refuses_read_only_invalid_ident_and_unsupported_store(tmp_path):
    st = _open_temp_store(tmp_path)
    st.close()
    ro = open_store(StoreConfig(data_dir=str(tmp_path / "bulk.db")), read_only=True)
    try:
        with pytest.raises(ReadOnlyError):
            bulk_csv.copy_nodes(ro, "Concept", [{"concept_id": "concept:x"}])
    finally:
        ro.close()

    st2 = _open_temp_store(tmp_path / "s2")
    try:
        with pytest.raises(ValueError):
            bulk_csv.copy_nodes(st2, "Concept; DROP", [{"concept_id": "x"}])
        with pytest.raises(ValueError):
            bulk_csv.copy_nodes(st2, "Domain\n", [{"name": "x"}])
        with pytest.raises(ValueError):
            st2.ensure_rel_pair("MENTIONS\n", "Chunk", "Entity")
        with pytest.raises(ValueError):
            st2.copy_from_csv(123, "/tmp/x.csv")
        with pytest.raises(RuntimeError):
            st2.ensure_rel_pair("NO_SUCH_REL", "Chunk", "Entity")
        with pytest.raises(RuntimeError):
            st2.ensure_rel_pair("MENTIONS", "Chunk", "NoSuchNode")
        quote_dir = tmp_path / "dir'with'quote"
        quote_dir.mkdir()
        rep_q = bulk_csv.copy_nodes(st2, "Domain", [{"name": "d/quoted"}], tmp_dir=quote_dir)
        assert rep_q == {"rows": 1, "patched_fields": 0}
        bs_dir = tmp_path / "dir\\with\\bs"
        bs_dir.mkdir()
        rep_b = bulk_csv.copy_nodes(st2, "Domain", [{"name": "d/bs"}], tmp_dir=bs_dir)
        assert rep_b == {"rows": 1, "patched_fields": 0}
        got_d = {r["n"] for r in st2.run("MATCH (d:Domain) RETURN d.name AS n")}
        assert {"d/quoted", "d/bs"} <= got_d
    finally:
        st2.close()

    class _Dummy:
        capabilities = frozenset()

    assert not bulk_csv.supports_bulk_csv(_Dummy())
    with pytest.raises(RuntimeError):
        bulk_csv.copy_nodes(_Dummy(), "Concept", [{"concept_id": "x"}])
