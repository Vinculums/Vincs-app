from __future__ import annotations

import pytest

from api import query as q
from api.server import VincApp
from test_first_contact_store import OWNER, app_for, ingest, situation, store  # noqa: F401


def seed(st):
    ingest(st, [{"id": "concept:hearth", "type": "concept", "title": "Hearth", "domain": "hearth/product"},
                {"id": "person:ana", "type": "person", "title": "Ana", "domain": "hearth/people"},
                {"id": "person:bo", "type": "person", "title": "Bo", "domain": "hearth/people"},
                {"id": "org:acme", "type": "org", "title": "Acme", "domain": "hearth/people"}],
           [{"from": "person:ana", "to": "concept:hearth", "type": "works_on"},
            {"from": "org:acme", "to": "person:ana", "type": "employs"}])


def diagnose(st, **params):
    status, res = VincApp.read_diagnose(app_for(st), {"owner": OWNER, **params})
    assert status == 200, res
    return res


def test_components_report_an_unlinked_entity_as_an_orphan(store):
    seed(store)
    res = diagnose(store)
    if not res["executed"]:
        pytest.skip(f"algo extension unavailable: {res.get('note')}")
    assert "person:bo" in res["orphans"], res
    assert "person:ana" not in res["orphans"] and "org:acme" not in res["orphans"], res
    linked = next(c for c in res["components"] if "person:ana" in c["members"])
    assert {"concept:hearth", "org:acme"} <= set(linked["members"]), res


def test_space_counts_include_entities_in_total_and_per_type(store):
    seed(store)
    res = situation(store)
    assert res["counts"]["entities"] == 3
    assert res["entity_types"] == {"person": 2, "org": 1}


def test_entities_read_lists_every_entity_with_type_and_edge_count(store):
    seed(store)
    res = diagnose(store, kind="entities")
    assert res["executed"] is True and res["total_count"] == 3 and res["has_more"] is False
    assert res["by_type"] == {"person": 2, "org": 1}
    assert [(e["id"], e["type"], e["edges"]) for e in res["entities"]] == [
        ("org:acme", "org", 1), ("person:ana", "person", 2), ("person:bo", "person", 0)]


def test_entities_read_pages_with_a_cursor(store):
    seed(store)
    first = diagnose(store, kind="entities", member_limit=2)
    assert first["count"] == 2 and first["has_more"] is True and first["total_count"] == 3
    second = diagnose(store, kind="entities", member_limit=2, cursor=first["next_cursor"])
    assert second["has_more"] is False and second["next_cursor"] is None
    ids = [e["id"] for e in first["entities"] + second["entities"]]
    assert ids == ["org:acme", "person:ana", "person:bo"]
    bad = q.entity_list(owner=OWNER, store=store, cursor="nope")
    assert bad["executed"] is False and "invalid_cursor" in bad["note"]


def test_entities_read_stays_inside_its_space(store):
    seed(store)
    res = q.entity_list(owner="user:someone-else", store=store)
    assert res["executed"] is True and res["total_count"] == 0 and res["entities"] == []


def edges_of(res):
    return {e["id"]: e["edges"] for e in res["entities"]}


def test_a_self_loop_typed_edge_counts_twice_once_per_end(store):
    seed(store)
    ingest(store, [], [{"from": "person:bo", "to": "person:bo", "type": "mentors"}])
    res = diagnose(store, kind="entities")
    assert edges_of(res)["person:bo"] == 2, res


def test_edges_both_ways_between_two_entities_count_each_edge_once_per_end(store):
    seed(store)
    ingest(store, [], [{"from": "person:bo", "to": "person:ana", "type": "knows"},
                       {"from": "person:ana", "to": "person:bo", "type": "knows"}])
    assert edges_of(diagnose(store, kind="entities")) == {
        "org:acme": 1, "person:ana": 4, "person:bo": 2}


def test_edge_counts_do_not_depend_on_the_page_an_entity_lands_on(store):
    seed(store)
    whole = edges_of(diagnose(store, kind="entities"))
    paged, cursor = {}, None
    while True:
        res = diagnose(store, kind="entities", member_limit=1, **({"cursor": cursor} if cursor else {}))
        paged.update(edges_of(res))
        assert res["count"] == 1
        cursor = res["next_cursor"]
        if not res["has_more"]:
            break
    assert paged == whole


def test_edge_counts_without_an_owner_match_the_owned_read(store):
    seed(store)
    res = q.entity_list(owner=None, store=store)
    assert res["executed"] is True
    assert edges_of(res) == {"org:acme": 1, "person:ana": 2, "person:bo": 0}, res


def test_a_cursor_from_another_space_or_with_a_bad_offset_is_refused(store):
    from vinc_rag.retrieval import cursor_decode, cursor_encode
    seed(store)
    first = q.entity_list(owner=OWNER, store=store, limit=1)
    other = q.entity_list(owner="user:someone-else", store=store, cursor=first["next_cursor"])
    assert other["executed"] is False and "invalid_cursor" in other["note"]
    data = cursor_decode(first["next_cursor"])
    for off in (-1, "1", 1.0, True):
        res = q.entity_list(owner=OWNER, store=store, cursor=cursor_encode({**data, "off": off}))
        assert res["executed"] is False and "invalid_cursor" in res["note"], off
    past = q.entity_list(owner=OWNER, store=store, cursor=cursor_encode({**data, "off": 99}))
    assert past["executed"] is True and past["entities"] == [] and past["has_more"] is False


def test_the_cursor_is_an_offset_not_a_snapshot(store):
    seed(store)
    first = diagnose(store, kind="entities", member_limit=2)
    assert [e["id"] for e in first["entities"]] == ["org:acme", "person:ana"]
    ingest(store, [{"id": "org:aaa", "type": "org", "title": "Aaa", "domain": "hearth/people"}])
    second = diagnose(store, kind="entities", member_limit=2, cursor=first["next_cursor"])
    assert [e["id"] for e in second["entities"]] == ["person:ana", "person:bo"]
    assert second["total_count"] == 4


def test_member_limit_is_clamped_to_its_bounds(store):
    seed(store)
    assert diagnose(store, kind="entities", member_limit=1)["count"] == 1
    for limit in (0, 1001):
        res = q.entity_list(owner=OWNER, store=store, limit=limit)
        assert res["count"] == 3 and res["has_more"] is False, limit
