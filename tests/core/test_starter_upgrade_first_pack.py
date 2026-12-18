from __future__ import annotations

import pytest

from api import starters
from tests.core.stored_tool_keys import stored_before_retirement
from tests.core.test_first_contact_store import ingest as _ingest, situation, store  # noqa: F401
from tests.core.test_starter_upgrade_store import account, shipped_node, stored, upgrade
from tests.core.test_starters_store import LEGACY


def ingest(st, nodes):
    with stored_before_retirement():
        return _ingest(st, nodes)


FIRST_TITLES = {
    "concept:agent-steward": "Agent role: steward",
    "concept:agent-researcher": "Agent role: researcher",
    "concept:agent-reviewer": "Agent role: reviewer",
    "concept:agent-curator": "Agent role: curator",
}


def first_pack_roles():
    out = []
    for nid, _title, tier, mission in LEGACY:
        node = shipped_node(nid, FIRST_TITLES[nid], tier, mission)
        node["domain"] = "vinc/agent"
        out.append(node)
    return out


def test_the_first_pack_is_listed_for_upgrade_not_skipped_as_edited(store):
    ingest(store, first_pack_roles())
    report = upgrade(store, apply=False)
    assert report["counts"] == {"accounts": 1, "upgrade": 4, "skipped": 0, "current": 0}
    assert sorted(account(report)["upgrade"]) == sorted(FIRST_TITLES)


def test_the_first_pack_is_upgraded_and_takes_the_current_title(store):
    ingest(store, first_pack_roles())
    upgrade(store, apply=True)
    got = stored(store)
    for nid, title, _tier, mission in LEGACY:
        row = got[nid]
        assert row["title"] == title
        assert row["domain"] == "vinc/agent"
        assert row["props"]["mission"] == mission
        assert row["props"]["starter"] is True
        assert starters.is_starter(nid, row["title"], row["props"])
    assert situation(store)["starters"]["text"].startswith("4 starter roles (")


def test_a_second_run_over_the_first_pack_changes_nothing(store):
    ingest(store, first_pack_roles())
    upgrade(store, apply=True)
    once = stored(store)
    again = upgrade(store, apply=True)
    assert again["counts"] == {"accounts": 1, "upgrade": 0, "skipped": 0, "current": 4}
    assert stored(store) == once


@pytest.mark.parametrize("field", ["mission", "never"])
def test_a_first_pack_role_edited_after_it_was_seeded_is_still_skipped(store, field):
    roles = first_pack_roles()
    if field == "mission":
        roles[0]["props"]["mission"] = "My own steward."
    else:
        roles[0]["props"]["never"] = roles[0]["props"]["never"] + ["skip lunch"]
    ingest(store, roles)
    before = stored(store)[roles[0]["id"]]
    report = upgrade(store, apply=True)
    assert [s["id"] for s in account(report)["skipped"]] == [roles[0]["id"]]
    assert stored(store)[roles[0]["id"]] == before


def test_a_first_pack_title_on_a_later_title_is_not_rewritten(store):
    upgrade_title = {nid: title for nid, title, *_ in LEGACY}
    ingest(store, [shipped_node(*row) for row in LEGACY])
    upgrade(store, apply=True)
    for nid, row in stored(store).items():
        assert row["title"] == upgrade_title[nid]
