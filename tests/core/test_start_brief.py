from __future__ import annotations

import json

import pytest

from api import graphmd, guide, situation as situation_mod
from api.server import VincApp
from tests.core.test_first_contact_store import (OWNER, app_for, concept, decision, ingest, put,  # noqa: F401
                                                 situation, store)
from tests.core.test_starters_store import LEGACY, legacy_node, pack_nodes
from vinc_mcp import entitlement, tools
from vinc_mcp.bridge import Bridge
from vinc_mcp.tools import TOOLS

BRIEF_CAP = 700
TOOL_NAMES = {t["name"] for t in TOOLS}


def stage(st):
    got = situation(st).get("guide")
    return got["stage"] if got else None


def record(nid="record:a-note"):
    return {"id": nid, "type": "record", "title": "A note", "props": {"note": "x", "source": "owner"}}


def counts(st):
    tables = ("Concept", "Record", "Decision", "Episode", "Entity", "_DocMeta", "Chunk")
    out = {t: st.run(f"MATCH (n:{t}) RETURN count(n) AS n")[0]["n"] for t in tables}
    out["edges"] = st.run("MATCH ()-[r]->() RETURN count(r) AS n")[0]["n"]
    return out


class StoreBridge(Bridge):
    def __init__(self, st):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=OWNER)
        self.st = st

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        assert (method, path) == ("GET", "/situation"), (method, path)
        status, res = VincApp.read_situation(app_for(self.st), {"owner": OWNER})
        assert status == 200
        return res


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setattr(entitlement, "list_spaces", lambda sub: [])
    monkeypatch.setattr(entitlement, "list_communities", lambda sub: [])


def test_a_space_with_only_the_default_pack_gets_first_and_so_does_an_empty_one(store):
    assert stage(store) == "first"
    ingest(store, pack_nodes())
    res = situation(store)
    assert res["guide"] == guide.brief("first") and res["counts"]["concepts"] == len(pack_nodes())
    assert res["starters"]["ids"]


def test_the_three_stages_first_then_decide_then_no_key(store):
    ingest(store, pack_nodes())
    assert stage(store) == "first"
    ingest(store, [record()])
    res = situation(store)
    assert res["guide"] == guide.brief("decide")
    ingest(store, [decision("decision:use-a-raised-bed", "home/garden")])
    assert "guide" not in situation(store)


def test_starters_are_not_counted_whatever_generation_seeded_them(store):
    ingest(store, [legacy_node(*row) for row in LEGACY])
    assert stage(store) == "first"
    ingest(store, pack_nodes())
    assert stage(store) == "first"


def test_a_space_that_saved_only_a_document_or_a_concept_is_past_the_first_stage(store):
    ingest(store, pack_nodes())
    put(store, "notes.backup", "Backup notes")
    assert stage(store) == "decide"


def test_one_concept_of_the_persons_own_moves_the_stage(store):
    ingest(store, pack_nodes())
    ingest(store, [concept("concept:hearth", "hearth/product")])
    assert stage(store) == "decide"


def test_an_open_entity_counts_as_something_saved(store):
    ingest(store, pack_nodes())
    ingest(store, [{"id": "person:ada", "type": "person", "title": "Ada", "domain": "people"}])
    assert stage(store) == "decide"


def test_a_space_with_a_decision_gets_no_key_even_without_any_other_node(store):
    ingest(store, [decision("decision:use-a-raised-bed", "home/garden")])
    assert "guide" not in situation(store)


def test_the_stage_function_follows_the_three_counts():
    assert situation_mod.guide_stage(decisions=0, nodes=0, documents=0) == "first"
    assert situation_mod.guide_stage(decisions=0, nodes=1, documents=0) == "decide"
    assert situation_mod.guide_stage(decisions=0, nodes=0, documents=2) == "decide"
    assert situation_mod.guide_stage(decisions=1, nodes=0, documents=0) is None
    assert situation_mod.guide_stage(decisions=3, nodes=9, documents=2) is None


def test_the_key_is_at_most_700_bytes_in_each_stage_and_is_plain_data():
    for name in guide.STAGES:
        brief = guide.brief(name)
        assert len(json.dumps(brief, ensure_ascii=False).encode()) <= BRIEF_CAP, name
        assert brief == {"stage": name, "version": guide.GUIDE_VERSION, "text": guide.START[name]}
    assert guide.brief("done") is None and guide.brief(None) is None


def test_the_start_brief_names_real_tools_and_the_keys_of_the_first_decision():
    for name in guide.STAGES:
        text = guide.START[name]
        found = set(graphmd.TOOL_RE.findall(text))
        assert found and found <= TOOL_NAMES, (name, found)
        assert "empty" not in text.lower() and "probably" not in text.lower()
        assert "—" not in text
    assert {"vinc_conventions", "vinc_search", "vinc_ingest"} <= set(graphmd.TOOL_RE.findall(guide.START["first"]))
    assert ", ".join(guide.DECISION_KEYS) in guide.START["decide"]
    assert "about" in guide.START["decide"] and "relates_to" in guide.START["first"]


def test_conventions_and_whoami_give_the_same_guidance_in_the_first_stage(store, account):
    out = tools.call("vinc_whoami", {}, StoreBridge(store))
    assert out["situation"]["guide"] == guide.brief("first")
    code, conv = VincApp.read_conventions(app_for(store), {"owner": OWNER})
    assert code == 200 and guide.block("en") in conv["text"]
    for key in guide.DECISION_KEYS:
        assert key in guide.START["decide"] and key in guide.block("en")


def test_calling_whoami_again_and_again_writes_nothing_and_stores_no_marker(store, account):
    ingest(store, pack_nodes())
    before = counts(store)
    bridge = StoreBridge(store)
    first = tools.call("vinc_whoami", {}, bridge)
    for _ in range(5):
        again = tools.call("vinc_whoami", {}, bridge)
        assert again["situation"]["guide"] == first["situation"]["guide"] == guide.brief("first")
    assert counts(store) == before
    assert before["_DocMeta"] == 0
    ingest(store, [record()])
    mid = counts(store)
    for _ in range(3):
        assert tools.call("vinc_whoami", {}, bridge)["situation"]["guide"]["stage"] == "decide"
    assert counts(store) == mid
