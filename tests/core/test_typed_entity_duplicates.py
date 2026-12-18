from __future__ import annotations

from api import fragment, sync, write_hints
from store.backend import open_store
from store.config import load_config
from tests.core.test_first_contact_store import OWNER, ingest, store  # noqa: F401


def node(nid, title, kind="concept", domain="garden"):
    return {"id": nid, "type": kind, "title": title, "domain": domain}


def plant(slug, title):
    return node(f"entity:plant-{slug}", title, kind="plant")


def cross_lines(res):
    return [w for w in res["warnings"] if "in the other layer" in w]


def duplicate_lines(res):
    return [w for w in res["warnings"] if "looks like the existing" in w]


def test_a_new_typed_entity_close_to_an_existing_concept_is_named(store):
    ingest(store, [node("concept:mint", "Mint")])
    res = ingest(store, [plant("mint", "Mint")])
    assert res["cross_layer_duplicates"] == [{"id": "entity:plant-mint",
                                              "existing_id": "concept:mint", "title": "Mint"}]
    assert len(cross_lines(res)) == 1 and "partial" not in res


def test_a_new_concept_close_to_an_existing_typed_entity_is_named(store):
    ingest(store, [plant("mint", "Mint")])
    res = ingest(store, [node("concept:mint", "Mint")])
    assert res["cross_layer_duplicates"] == [{"id": "concept:mint",
                                              "existing_id": "entity:plant-mint", "title": "Mint"}]


def test_an_unrelated_typed_entity_is_not_named(store):
    ingest(store, [node("concept:menu", "Dinner menu")])
    res = ingest(store, [plant("mint", "Mint")])
    assert "cross_layer_duplicates" not in res and cross_lines(res) == []


def test_two_typed_entities_of_one_type_in_one_write_are_named_once(store):
    res = ingest(store, [plant("basil-1", "Basil"), plant("basil-2", "Basil")])
    assert res["possible_duplicates"] == [{"id": "entity:plant-basil-2",
                                           "existing_id": "entity:plant-basil-1", "title": "Basil"}]
    assert len(duplicate_lines(res)) == 1 and "partial" not in res
    assert res["merged"]["nodes"] == {"created": 2, "matched": 0}


def test_a_typed_entity_close_to_a_stored_one_of_the_same_type_is_named(store):
    ingest(store, [plant("basil", "Basil")])
    res = ingest(store, [plant("basil-2", "basil.")])
    assert res["possible_duplicates"] == [{"id": "entity:plant-basil-2",
                                           "existing_id": "entity:plant-basil", "title": "Basil"}]


def test_typed_entities_of_different_types_are_not_same_layer_duplicates(store):
    ingest(store, [plant("basil", "Basil")])
    res = ingest(store, [node("entity:dish-basil", "Basil", kind="dish")])
    assert "possible_duplicates" not in res and duplicate_lines(res) == []


def test_concepts_born_in_one_write_are_still_not_duplicates_of_each_other(store):
    res = ingest(store, [node("concept:a", "Hearth"), node("concept:b", "Hearth")])
    assert "possible_duplicates" not in res


def test_a_rejected_typed_pair_is_not_named(store):
    ingest(store, [plant("basil", "Basil")])
    real = write_hints._rejected_pairs
    try:
        write_hints._rejected_pairs = lambda st, owner: {
            frozenset(("entity:plant-basil-2", "entity:plant-basil"))}
        res = ingest(store, [plant("basil-2", "Basil")])
    finally:
        write_hints._rejected_pairs = real
    assert "possible_duplicates" not in res


def test_a_typed_write_reads_the_store_three_times_like_a_concept_write(store, monkeypatch):
    ingest(store, [node("concept:mint", "Mint")]
           + [plant(f"herb-{i}", f"Herb {i}") for i in range(50)])
    calls = []
    real = store.run

    def counting(q, params=None, *a, **k):
        calls.append(q)
        return real(q, params, *a, **k)

    monkeypatch.setattr(store, "run", counting)
    nodes = [plant("mint", "Mint"), plant("herb-x", "Herb 1")]
    hints, _ = write_hints.write_hints(store, nodes, [], {n["id"]: "plant" for n in nodes},
                                       [n["id"] for n in nodes], None, owner=OWNER)
    assert hints["cross_layer_duplicates"] and hints["possible_duplicates"]
    assert len(calls) == 3


def test_a_sync_import_gets_no_hint_and_a_later_write_sees_the_synced_typed_entity(store,
                                                                                    tmp_path):
    ingest(store, [plant("mint", "Mint")])
    bundle = sync.export_delta(owner=OWNER, since=0, everything=True, entity=True, store=store)
    assert "entity:plant-mint" in {n["id"] for n in bundle["nodes"]}
    hub = open_store(load_config({"data_dir": str(tmp_path / "hub"), "embedding_dim": 4}))
    hub.provision(dim=4)
    try:
        hub_res = fragment.merge_fragment({"owner": OWNER, "nodes": [node("concept:mint", "Mint")]},
                                          store=hub, authored=True)
        assert hub_res["merged"]["nodes"]["created"] == 1
        res = sync.apply_delta(owner=OWNER, bundle=bundle, store=hub)
        assert res["executed"], res
        assert not [w for w in res["warnings"] if "in the other layer" in w]
        later = fragment.merge_fragment({"owner": OWNER, "nodes": [plant("mint-2", "Mint")]},
                                        store=hub, authored=True)
        assert later["cross_layer_duplicates"] == [{"id": "entity:plant-mint-2",
                                                    "existing_id": "concept:mint", "title": "Mint"}]
        assert later["possible_duplicates"] == [{"id": "entity:plant-mint-2",
                                                 "existing_id": "entity:plant-mint",
                                                 "title": "Mint"}]
    finally:
        hub.close()


def test_row_ingest_with_map_type_is_checked_both_ways(store):
    from tests.core.test_first_contact_store import app_for
    ingest(store, [node("concept:mint", "Mint")])
    status, res = app_for(store).write_ingest_rows({
        "owner": OWNER, "format": "csv",
        "text": "code,name\np1,Basil\np2,Basil\np3,Mint\n",
        "map": {"id": "entity:plant-{code}", "title": "{name}", "topic": "garden/plants",
                "type": "plant"}})
    assert status == 200 and res["executed"], res
    assert res["possible_duplicates"] == [{"id": "entity:plant-p2",
                                           "existing_id": "entity:plant-p1", "title": "Basil"}]
    assert res["cross_layer_duplicates"] == [{"id": "entity:plant-p3",
                                              "existing_id": "concept:mint", "title": "Mint"}]
