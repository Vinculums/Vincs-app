# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from api import fragment as frag          # noqa: E402


def _open_store(data_dir: str):
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config({"data_dir": data_dir})
    st = open_store(cfg)
    st.provision(dim=cfg.embedding_dim)
    return st


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    st = _open_store(str(tmp_path / "db"))
    try:
        yield st
    finally:
        st.close()


_PEOPLE = [{"id": "person:ana", "type": "Person", "title": "Ana"},
           {"id": "person:ben", "type": "Person", "title": "Ben"},
           {"id": "org:kaist", "type": "Organization", "title": "KAIST"}]


def _typed_count(store) -> int:
    rows = store.run("MATCH (:Entity)-[r:TYPED]->(:Entity) RETURN count(r) AS c")
    return int(rows[0]["c"]) if rows else 0


def test_second_same_type_edge_with_other_evidence_is_merged_not_created(store):
    res = frag.merge_fragment({"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "since 2015"},
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "since 2025"},
        {"from": "person:ana", "to": "org:kaist", "type": "MEMBER_OF"},
    ]}, store=store)
    edges = res["merged"]["edges"]
    assert edges["created"] == 2 == _typed_count(store)
    assert edges.get("merged") == 1
    merged = [w for w in res["warnings"] if "merged into the existing" in w]
    assert len(merged) == 1, res["warnings"]
    assert "AFFILIATED_WITH" in merged[0] and "person:ana→org:kaist" in merged[0]


def test_resent_typed_edge_counts_as_unchanged(store):
    first = {"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "person:ben", "type": "COLLABORATES_WITH"}]}
    frag.merge_fragment(first, store=store)
    res = frag.merge_fragment({"edges": first["edges"]}, store=store)
    edges = res["merged"]["edges"]
    assert edges["created"] == 0
    assert edges.get("unchanged") == 1
    assert "merged" not in edges
    assert _typed_count(store) == 1


def test_resent_typed_edge_with_evidence_says_it_merged(store):
    frag.merge_fragment({"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH"}]}, store=store)
    res = frag.merge_fragment({"edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "since 2025"}]},
        store=store)
    edges = res["merged"]["edges"]
    assert edges["created"] == 0
    assert edges.get("merged") == 1
    assert any("merged into the existing" in w for w in res["warnings"]), res["warnings"]
    assert _typed_count(store) == 1


def test_exact_duplicate_in_one_call_is_unchanged(store):
    e = {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "x"}
    res = frag.merge_fragment({"nodes": _PEOPLE, "edges": [e, dict(e)]}, store=store)
    edges = res["merged"]["edges"]
    assert edges["created"] == 1 == _typed_count(store)
    assert edges.get("unchanged") == 1
    assert "merged" not in edges


def test_created_count_matches_stored_typed_edges(store):
    res = frag.merge_fragment({"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "since 2015"},
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH", "evidence": "since 2025"},
        {"from": "person:ana", "to": "org:kaist", "type": "MEMBER_OF"},
        {"from": "person:ana", "to": "person:ben", "type": "COLLABORATES_WITH"},
        {"from": "person:ana", "to": "person:ben", "type": "COLLABORATES_WITH", "evidence": "2019"},
    ]}, store=store)
    assert res["merged"]["edges"]["created"] == _typed_count(store) == 3


def test_ignored_edge_keys_are_named_once_per_key_per_call(store):
    res = frag.merge_fragment({"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH",
         "since": 2015, "props": {"since": 2015}},
        {"from": "person:ana", "to": "org:kaist", "type": "MEMBER_OF", "since": 2016},
        {"from": "person:ana", "to": "person:ben", "type": "COLLABORATES_WITH", "weight": 0.4},
    ]}, store=store)
    ignored = [w for w in res["warnings"] if w.startswith("edge key ")]
    for key in ("since", "weight"):
        hits = [w for w in ignored if f"'{key}'" in w]
        assert len(hits) == 1, (key, res["warnings"])
    assert len(ignored) == 2, res["warnings"]


def test_ignored_keys_on_a_concept_edge_are_named(store):
    res = frag.merge_fragment({"nodes": [
        {"id": "concept:a", "type": "concept", "title": "A", "domain": "vinc/x"},
        {"id": "concept:b", "type": "concept", "title": "B", "domain": "vinc/x"}],
        "edges": [{"from": "concept:a", "to": "concept:b", "type": "relates_to",
                   "evidence": "e", "weight": 0.7, "origin": "mine"}]}, store=store)
    ignored = [w for w in res["warnings"] if w.startswith("edge key ")]
    assert any("'weight'" in w for w in ignored), res["warnings"]
    assert any("'origin'" in w for w in ignored), res["warnings"]
    assert not any("'evidence'" in w for w in ignored), res["warnings"]


def test_known_edge_keys_raise_no_ignored_key_warning(store):
    res = frag.merge_fragment({"nodes": _PEOPLE, "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH",
         "created": "2020-01-01"}]}, store=store)
    assert not [w for w in res["warnings"] if w.startswith("edge key ")], res["warnings"]


def test_edge_type_between_nodes_of_an_earlier_call_is_proposed(store):
    first = frag.merge_fragment({"nodes": _PEOPLE}, store=store)
    assert {"kind": "node", "name": "Person"} in first["proposed_types"]
    res = frag.merge_fragment({"edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH"},
        {"from": "person:ana", "to": "person:ben", "type": "COLLABORATES_WITH"}]},
        store=store)
    assert res["merged"]["edges"]["created"] == 2
    assert {"kind": "edge", "name": "AFFILIATED_WITH"} in res.get("proposed_types", []), res
    assert {"kind": "edge", "name": "COLLABORATES_WITH"} in res.get("proposed_types", []), res
    from api import type_activation, type_contract
    active = type_activation.read(store, frag.DEFAULT_OWNER)
    assert {type_contract.relation_id("AFFILIATED_WITH"),
            type_contract.relation_id("COLLABORATES_WITH")} <= set(active)


def test_edge_with_one_endpoint_from_an_earlier_call_is_proposed(store):
    frag.merge_fragment({"nodes": _PEOPLE[:1]}, store=store)
    res = frag.merge_fragment({"nodes": _PEOPLE[2:], "edges": [
        {"from": "person:ana", "to": "org:kaist", "type": "AFFILIATED_WITH"}]},
        store=store)
    assert {"kind": "edge", "name": "AFFILIATED_WITH"} in res.get("proposed_types", []), res


def test_skipped_edge_type_is_not_proposed(store):
    frag.merge_fragment({"nodes": _PEOPLE}, store=store)
    res = frag.merge_fragment({"edges": [
        {"from": "person:ana", "to": "person:nobody", "type": "KNOWS"}]},
        store=store)
    assert res["merged"]["edges"]["created"] == 0
    assert "proposed_types" not in res
