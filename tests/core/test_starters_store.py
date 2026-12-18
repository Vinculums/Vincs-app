from __future__ import annotations

import copy
import json
from pathlib import Path

from api import starters
from tests.core.test_default_pack_v2 import v1_pack
from tests.core.test_first_contact_store import concept, ingest, situation, store  # noqa: F401
import pytest
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


PACK = Path(__file__).resolve().parents[2] / "starter-packs" / "agents" / "default-agents.json"

LEGACY = [
    ("concept:agent-steward", "Graph steward", "knowledge",
     "Keep the graph honest: conventions, duplicates and topics. Propose merges and retopics with evidence, "
     "and never apply them."),
    ("concept:agent-researcher", "Research analyst", "knowledge",
     "Measured research that ends in a document, its concepts and an episode. Assemble the material a "
     "decision needs, and never take the decision."),
    ("concept:agent-reviewer", "Claim reviewer", "verify",
     "Check every claim against the graph and label it cited, assumed or unsourced. Never edit."),
    ("concept:agent-curator", "Document curator", "execute",
     "Take documents in: store the source with vinc_doc_put, preview extraction, link mentions, and "
     "propose one topic per document."),
]


def pack_nodes():
    return copy.deepcopy(json.loads(PACK.read_text(encoding="utf-8"))["fragment"]["nodes"])


def pack_v1_nodes():
    return copy.deepcopy(v1_pack()["fragment"]["nodes"])


def legacy_node(nid, title, tier, mission):
    return {"id": nid, "type": "concept", "title": title, "domain": "agent", "tags": ["agent", tier, "role"],
            "one_liner": mission,
            "props": {"mission": mission, "tier": tier, "rung": "strong", "gates": [], "never": ["x"],
                      "person_only": ["deleting anything"], "reads": [], "repos": [], "paths": []}}


def test_a_new_account_with_the_default_pack_is_told_its_starters(store):
    ingest(store, pack_nodes())
    got = situation(store)["starters"]
    assert got["roles"] == ["Maker", "Checker", "Curator"]
    assert len(got["procedures"]) == 5
    assert sorted(got["ids"]) == sorted(n["id"] for n in pack_nodes())
    assert got["text"].startswith("3 starter roles (Maker, Checker, Curator) and 5 starter procedures")
    assert "safe to remove or adapt" in got["text"]


def test_an_account_seeded_with_the_earlier_pack_is_still_told_its_starters(store):
    ingest(store, pack_v1_nodes())
    got = situation(store)["starters"]
    assert got["roles"] == ["Maker", "Checker"]
    assert len(got["procedures"]) == 4
    assert sorted(got["ids"]) == sorted(n["id"] for n in pack_v1_nodes())
    assert got["text"].startswith("2 starter roles (Maker, Checker) and 4 starter procedures")


def test_the_old_document_curator_and_the_new_curator_are_both_starters(store):
    old = legacy_node(*LEGACY[3])
    assert [n for n in pack_nodes() if n["id"] == old["id"]], "the new pack keeps the id of the old curator"
    new = next(n for n in pack_nodes() if n["id"] == old["id"])
    assert (old["title"], old["props"]["mission"]) != (new["title"], new["props"]["mission"])
    for node in (old, new):
        ingest(store, [node])
        got = situation(store)["starters"]
        assert got["ids"] == [node["id"]] and got["roles"] == [node["title"]], node["title"]
        assert starters.is_starter(node["id"], node["title"], node["props"])


def test_the_old_curator_beside_the_earlier_pack_is_a_third_starter_role(store):
    ingest(store, pack_v1_nodes() + [legacy_node(*LEGACY[3])])
    got = situation(store)["starters"]
    assert got["roles"] == ["Maker", "Checker", "Document curator"]
    assert len(got["procedures"]) == 4


def test_a_curator_that_mixes_the_old_and_the_new_text_is_not_a_starter():
    old = legacy_node(*LEGACY[3])
    new = next(n for n in pack_nodes() if n["id"] == old["id"])
    assert not starters.is_starter(old["id"], new["title"], old["props"])
    assert not starters.is_starter(old["id"], old["title"], new["props"])
    assert not starters.is_starter(old["id"], "Curator (ours)", new["props"])
    assert not starters.is_starter(old["id"], new["title"], {**new["props"], "mission": "Keep our graph tidy."})


def test_a_procedure_moved_to_the_curator_is_a_starter_under_either_title():
    ours = {n["id"]: n for n in pack_nodes()}
    theirs = {n["id"]: n for n in pack_v1_nodes()}
    moved = [nid for nid in theirs if theirs[nid]["title"] != ours[nid]["title"]]
    assert sorted(moved) == ["concept:procedure-curate-documents", "concept:procedure-keep-the-graph-honest"]
    for nid in moved:
        for node in (ours[nid], theirs[nid]):
            assert starters.is_starter(nid, node["title"], node["props"]), (nid, node["title"])
        assert not starters.is_starter(nid, ours[nid]["title"] + " (ours)", ours[nid]["props"])
        assert not starters.is_starter(nid, theirs[nid]["title"], {**theirs[nid]["props"], "description": "x"})


def test_only_starters_means_the_first_actions_are_those_of_an_empty_graph(store):
    ingest(store, pack_nodes())
    first = situation(store)["first_actions"]
    assert "vinc_ingest" in first[0]


def test_an_account_seeded_before_the_starter_mark_still_sees_its_starters(store):
    nodes = pack_nodes()
    for n in nodes:
        n["props"].pop("starter", None)
    ingest(store, nodes)
    assert situation(store)["starters"]["roles"] == ["Maker", "Checker", "Curator"]


def test_an_account_seeded_with_the_earlier_pack_before_the_starter_mark_still_sees_its_starters(store):
    nodes = pack_v1_nodes()
    for n in nodes:
        n["props"].pop("starter", None)
    ingest(store, nodes)
    assert situation(store)["starters"]["roles"] == ["Maker", "Checker"]


def test_the_four_legacy_starter_roles_are_named(store):
    ingest(store, [legacy_node(*row) for row in LEGACY])
    got = situation(store)["starters"]
    assert sorted(got["roles"]) == sorted(row[1] for row in LEGACY)
    assert got["procedures"] == []
    assert got["text"].startswith("4 starter roles (")
    assert "safe to remove or adapt" in got["text"]


def test_a_role_the_person_wrote_or_changed_is_not_a_starter(store):
    own = legacy_node("concept:agent-maker", "Maker", "execute", "Ship the package end to end.")
    changed = legacy_node(*LEGACY[0][:3], "Keep our graph tidy, our way.")
    ingest(store, [own, changed, concept("concept:hearth", "hearth/product")])
    res = situation(store)
    assert "starters" not in res
    assert "vinc_ingest" not in res["first_actions"][0]


def test_the_agent_topic_is_left_out_of_top_domains_but_reported_as_a_role_topic(store):
    ingest(store, pack_nodes())
    res = situation(store)
    assert res["top_domains"] == []
    assert res["role_topics"] == [{"domain": "agent", "nodes": 8}]
    assert "starters" in res


def test_a_fresh_graph_with_legacy_starters_reports_their_topic(store):
    ingest(store, [legacy_node(*row) for row in LEGACY])
    res = situation(store)
    assert res["role_topics"] == [{"domain": "agent", "nodes": 4}]
    assert res["starters"]["text"].startswith("4 starter roles")


def test_an_empty_graph_has_no_role_topics(store):
    assert situation(store)["role_topics"] == []


def _maker_edited(field, value):
    nodes = pack_nodes()
    for n in nodes:
        if n["id"] == "concept:agent-maker":
            if field == "title":
                n["title"] = value
            else:
                n["props"][field] = value
    return nodes


def test_an_edited_mission_keeps_the_mark_but_is_not_a_starter(store):
    ingest(store, _maker_edited("mission", "Ship our package end to end, our way."))
    got = situation(store)["starters"]
    assert "Maker" not in got["roles"] and "concept:agent-maker" not in got["ids"]
    assert got["roles"] == ["Checker", "Curator"]


def test_an_edited_title_keeps_the_mark_but_is_not_a_starter(store):
    ingest(store, _maker_edited("title", "Our maker"))
    assert situation(store)["starters"]["roles"] == ["Checker", "Curator"]


def test_a_legacy_role_with_an_edited_title_is_not_a_starter(store):
    nid, _title, tier, mission = LEGACY[0]
    ingest(store, [legacy_node(nid, "Our steward", tier, mission)])
    assert "starters" not in situation(store)


def test_a_graph_of_only_starters_does_not_steer_the_first_actions_to_roles(store):
    ingest(store, pack_nodes())
    first = situation(store)["first_actions"]
    assert len(first) == 2
    assert "vinc_ingest" in first[0]
    joined = " ".join(first)
    assert "vinc_role" not in joined
    assert "role" not in joined.lower()
    assert "vinc_conventions" in first[1] or "vinc_brief" in first[1] or "vinc_search" in first[1]


def test_legacy_starters_do_not_steer_the_first_actions_to_roles(store):
    ingest(store, [legacy_node(*row) for row in LEGACY])
    assert "role" not in " ".join(situation(store)["first_actions"]).lower()


def test_the_starters_text_says_to_mention_them_only_when_asked(store):
    ingest(store, pack_nodes())
    got = situation(store)["starters"]
    assert "only when the person asks about agents or roles" in got["text"]
    assert got["ids"] and got["roles"] == ["Maker", "Checker", "Curator"]
