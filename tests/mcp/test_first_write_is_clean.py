from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from api import guide, query, routes
from api.neighbors import node_edges
from api.server import VincApp
from store.config import load_config
from vinc_mcp import tools
from vinc_mcp.bridge import Bridge

OWNER = "user:first-write"
ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "starter-packs" / "agents" / "default-agents.json"
CURATOR = "concept:agent-curator"
DAY = guide.EXAMPLE_DATE

WARNING_FREE = {"executed": True, "warnings": []}


class SpaceBridge(Bridge):
    def __init__(self, app):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=OWNER)
        self.app = app

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        code, res = routes.dispatch(self.app, method, path, dict(params or {}) if method == "GET" else (body or {}))
        assert code == 200, (path, res)
        return res


@pytest.fixture(params=["0", "1"], ids=["plain-pk", "namespaced-pk"])
def space(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", request.param)
    app = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    assert CURATOR in {n["id"] for n in pack["fragment"]["nodes"]}
    code, res = routes.dispatch(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": pack})
    assert code == 200 and res["executed"] and not res.get("partial"), res
    bridge = SpaceBridge(app)
    yield app, bridge
    app.close()


def write(bridge, payload):
    return tools.call("vinc_ingest", copy.deepcopy(payload), bridge, forced_owner=OWNER, hub=True)


def read(app, node_id):
    got = query.node(node_id, owner=OWNER, store=app.store)
    return got.get("node") if got.get("found") else None


def shape_lines(reply):
    return [w for w in reply.get("warnings") or []]


def assert_clean(reply):
    assert reply.get("executed") is True, reply
    assert shape_lines(reply) == [], reply
    assert not reply.get("partial"), reply
    assert not reply.get("unconnected"), reply
    assert not reply.get("error"), reply


def assert_stored(app, payload):
    for node in payload["nodes"]:
        stored = read(app, node["id"])
        assert stored, node["id"]
        assert stored["kind"] == node["type"], (node["id"], stored["kind"])


def test_the_pack_the_space_is_seeded_with_is_the_v2_pack_and_the_space_holds_no_user_node(space):
    app, _ = space
    roles = [n["id"] for n in json.loads(PACK.read_text(encoding="utf-8"))["fragment"]["nodes"]
             if n["id"].startswith("concept:agent-")]
    assert roles == ["concept:agent-maker", "concept:agent-checker", CURATOR]
    for node_id in roles:
        assert read(app, node_id)["props"]["starter"] is True
    assert read(app, guide.FIRST_RECORD["nodes"][0]["id"]) is None


def test_the_guide_record_is_stored_with_no_warning_and_no_partial(space):
    app, bridge = space
    reply = write(bridge, guide.FIRST_RECORD)
    assert_clean(reply)
    assert_stored(app, guide.FIRST_RECORD)


def test_the_guide_decision_is_stored_with_no_warning_and_no_partial(space):
    app, bridge = space
    reply = write(bridge, guide.FIRST_DECISION)
    assert_clean(reply)
    assert_stored(app, guide.FIRST_DECISION)


def test_the_guide_record_then_the_guide_decision_are_both_clean(space):
    app, bridge = space
    record = write(bridge, guide.FIRST_RECORD)
    assert_clean(record)
    decision = write(bridge, guide.FIRST_DECISION)
    assert_clean(decision)
    assert_stored(app, guide.FIRST_RECORD)
    assert_stored(app, guide.FIRST_DECISION)
    stored = read(app, guide.FIRST_DECISION["nodes"][1]["id"])
    assert stored["temporal"]["valid_from"] == DAY
    for key in guide.DECISION_KEYS:
        assert stored["props"][key] == guide.FIRST_DECISION["nodes"][1]["props"][key], key


def test_the_guide_decision_then_the_guide_record_are_both_clean(space):
    _, bridge = space
    assert_clean(write(bridge, guide.FIRST_DECISION))
    assert_clean(write(bridge, guide.FIRST_RECORD))


def test_the_guide_payloads_carry_no_alias_and_the_decision_carries_every_key_the_guide_names(space):
    props = guide.FIRST_DECISION["nodes"][1]["props"]
    assert set(props) == set(guide.DECISION_KEYS)
    assert all(props[key] for key in guide.DECISION_KEYS)
    edge = guide.FIRST_DECISION["edges"][0]
    assert edge["type"] == "about" and edge["from"] == guide.FIRST_DECISION["nodes"][1]["id"]
    assert edge["to"] == guide.FIRST_DECISION["nodes"][0]["id"]
    assert guide.FIRST_RECORD["edges"][0]["type"] == "relates_to"


def test_a_clean_write_is_still_clean_when_it_is_sent_again(space):
    _, bridge = space
    assert_clean(write(bridge, guide.FIRST_RECORD))
    assert_clean(write(bridge, guide.FIRST_RECORD))


NATURAL_RECORD = {
    "nodes": [{"id": "record:balcony-tomato-note-2026-11-27", "type": "record",
               "title": "Balcony tomatoes need sun",
               "props": {"note": "Tomatoes on my balcony need at least six hours of direct sun."}}],
}

NATURAL_DECISION = {
    "nodes": [{"id": "decision:use-raised-bed-2026-11-27", "type": "decision",
               "title": "Use a raised bed for the balcony tomatoes",
               "props": {"rationale": "Drainage is better and the balcony floor stays dry.",
                         "decided_by": "owner", "source": "owner, 2026-11-27"}}],
}

BASELINE_DECISION = {
    "nodes": [{"id": "concept:balcony-tomato-growing", "type": "concept", "title": "Growing tomatoes on a balcony",
               "domain": "gardening", "one_liner": "Growing tomatoes in pots or beds on a balcony."},
              {"id": "decision:balcony-tomatoes-raised-bed", "type": "decision",
               "title": "Grow balcony tomatoes in a raised bed", "domain": "gardening",
               "props": {"decision": "Grow balcony tomatoes in a raised bed.",
                         "reason": "Better drainage, and the balcony floor stays dry.",
                         "decided_by": "owner", "source": "Owner's statement, 2026-11-27",
                         "valid_from": DAY}}],
    "edges": [{"from": "decision:balcony-tomatoes-raised-bed", "to": "concept:balcony-tomato-growing",
               "type": "about", "evidence": "The decision is about growing the tomatoes."}],
}


def lines(reply, marker):
    return [w for w in reply.get("warnings") or [] if marker in w]


def test_the_natural_first_record_of_the_design_still_gets_the_id_warning(space):
    _, bridge = space
    reply = write(bridge, NATURAL_RECORD)
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "[S8]")) == 1, reply


def test_the_natural_first_decision_of_the_design_still_gets_s8_s2_no_about_and_a_filled_valid_from(space):
    _, bridge = space
    reply = write(bridge, NATURAL_DECISION)
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "[S8]")) == 1, reply
    assert len(lines(reply, "[S2]")) == 1 and "props.rationale" in lines(reply, "[S2]")[0], reply
    assert len(lines(reply, "no 'about' edge")) == 1, reply
    assert len(lines(reply, "filled with today's date")) == 1, reply
    assert len(reply["warnings"]) == 4, reply


def test_the_decision_an_agent_wrote_before_the_guide_still_gets_s2_and_s4(space):
    _, bridge = space
    reply = write(bridge, BASELINE_DECISION)
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "[S2]")) == 1 and "props.reason" in lines(reply, "[S2]")[0], reply
    assert len(lines(reply, "[S4]")) == 1 and "props.decision" in lines(reply, "[S4]")[0], reply
    assert not lines(reply, "island"), reply


def test_the_decision_an_agent_wrote_before_the_guide_after_a_note_still_gets_the_island_warning(space):
    _, bridge = space
    assert_clean(write(bridge, guide.FIRST_RECORD))
    reply = write(bridge, BASELINE_DECISION)
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "[S2]")) == 1 and len(lines(reply, "[S4]")) == 1, reply
    assert len(lines(reply, "form an island")) == 1, reply
    assert reply["unconnected"][0]["batch"] == sorted(n["id"] for n in BASELINE_DECISION["nodes"]), reply


def test_the_decision_of_the_guide_joined_to_a_new_concept_after_a_note_is_an_island(space):
    _, bridge = space
    assert_clean(write(bridge, guide.FIRST_RECORD))
    payload = copy.deepcopy(guide.FIRST_DECISION)
    concept = payload["nodes"][0]
    concept.update({"id": "concept:office-plants", "title": "Office plants",
                    "one_liner": "The plants that stand in the office."})
    payload["edges"][0]["to"] = concept["id"]
    reply = write(bridge, payload)
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "form an island")) == 1, reply
    assert len(reply["warnings"]) == 1, reply


NOTE_ID = "record:printer-jams-on-thick-paper"
CONCEPT_ID = "concept:office-printing"
DECISION_ID = "decision:buy-a-second-printer"

TWO_TOPIC_NOTE = {
    "nodes": [{"id": NOTE_ID, "type": "record", "title": "The office printer jams on thick paper",
               "props": {"note": "The office printer jams on thick paper.", "source": guide.EXAMPLE_SOURCE}}],
}


def two_topic_decision(*extra_edges):
    return {
        "nodes": [{"id": CONCEPT_ID, "type": "concept", "title": "Office printing",
                   "one_liner": "How the office prints its documents."},
                  {"id": DECISION_ID, "type": "decision", "title": "Buy a second printer",
                   "props": {"statement": "Buy a second printer.", "why": "One printer is too slow for the office.",
                             "decided_by": "owner", "source": guide.EXAMPLE_SOURCE, "valid_from": DAY}}],
        "edges": [{"from": DECISION_ID, "to": CONCEPT_ID, "type": "about",
                   "evidence": "The decision is about how the office prints."},
                  *extra_edges],
    }


def tie(source, target, relation="relates_to"):
    return {"from": source, "to": target, "type": relation, "evidence": "The note is about printing."}


def out_edges(app, node_id):
    got = node_edges(node_id, owner=OWNER, dir="out", store=app.store)
    return sorted(e["to"] for e in got["edges"])


@pytest.mark.parametrize("target", [CONCEPT_ID, DECISION_ID], ids=["concept", "decision"])
def test_a_note_record_then_a_decision_about_a_new_concept_tied_to_that_record_is_clean(space, target):
    app, bridge = space
    note = write(bridge, TWO_TOPIC_NOTE)
    assert_clean(note)
    payload = two_topic_decision(tie(NOTE_ID, target))
    reply = write(bridge, payload)
    assert_clean(reply)
    assert reply["warnings"] == []
    assert_stored(app, TWO_TOPIC_NOTE)
    assert_stored(app, payload)
    assert out_edges(app, NOTE_ID) == [target]


def test_a_decision_about_a_new_concept_that_ties_to_nothing_after_a_note_is_an_island(space):
    app, bridge = space
    assert_clean(write(bridge, TWO_TOPIC_NOTE))
    reply = write(bridge, two_topic_decision())
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "form an island")) == 1, reply
    assert len(reply["warnings"]) == 1, reply
    assert reply["unconnected"][0]["batch"] == sorted([CONCEPT_ID, DECISION_ID]), reply
    assert_stored(app, two_topic_decision())


def test_the_tie_that_runs_from_the_new_concept_to_the_note_is_refused_and_leaves_the_island(space):
    _, bridge = space
    assert_clean(write(bridge, TWO_TOPIC_NOTE))
    reply = write(bridge, two_topic_decision(tie(CONCEPT_ID, NOTE_ID)))
    assert reply.get("executed") is True, reply
    assert len(lines(reply, "edge_disallowed_pair")) == 1, reply
    assert len(lines(reply, "form an island")) == 1, reply
    assert len(reply["warnings"]) == 2, reply


def test_the_two_topic_decision_is_still_clean_when_it_is_sent_again(space):
    app, bridge = space
    assert_clean(write(bridge, TWO_TOPIC_NOTE))
    payload = two_topic_decision(tie(NOTE_ID, CONCEPT_ID))
    assert_clean(write(bridge, payload))
    assert_clean(write(bridge, payload))
    assert out_edges(app, NOTE_ID) == [CONCEPT_ID]


def test_a_first_note_write_names_its_id_in_a_short_tie_hint(space):
    _, bridge = space
    reply = write(bridge, TWO_TOPIC_NOTE)
    assert_clean(reply)
    hint = reply["tie_hint"]
    assert hint["ids"] == [NOTE_ID]
    assert NOTE_ID in hint["line"] and "without listing it in nodes again" in hint["line"] and "from the record to the concept" in hint["line"]
    assert len(json.dumps(hint).encode("utf-8")) <= 600


def test_a_decision_that_uses_the_hinted_id_is_clean(space):
    app, bridge = space
    hint = write(bridge, TWO_TOPIC_NOTE)["tie_hint"]
    reply = write(bridge, two_topic_decision(tie(hint["ids"][0], CONCEPT_ID)))
    assert_clean(reply)
    assert out_edges(app, NOTE_ID) == [CONCEPT_ID]


def test_the_island_warning_names_the_note_written_just_before_and_its_edge_closes_the_island(space):
    app, bridge = space
    assert_clean(write(bridge, TWO_TOPIC_NOTE))
    reply = write(bridge, two_topic_decision())
    island = lines(reply, "form an island")
    assert len(island) == 1 and f"likely {NOTE_ID}" in island[0], reply
    target = reply["unconnected"][0]["suggest_ties"][0]
    assert target["id"] == NOTE_ID and target["reason"] == "written_before"
    assert target["edge"] == {"from": NOTE_ID, "to": CONCEPT_ID, "type": "relates_to"}
    fix = write(bridge, {"nodes": [], "edges": [{**target["edge"], "evidence": "The note is about printing."}]})
    assert fix.get("executed") is True and not fix.get("partial"), fix
    assert out_edges(app, NOTE_ID) == [CONCEPT_ID]


def test_a_busy_space_gets_no_tie_hint(space):
    _, bridge = space
    filler = {"nodes": [{"id": f"record:filler-{i}", "type": "record", "title": f"Filler note {i}",
                         "props": {"note": f"Filler {i}.", "source": guide.EXAMPLE_SOURCE}}
                        for i in range(13)]}
    write(bridge, filler)
    reply = write(bridge, TWO_TOPIC_NOTE)
    assert reply.get("executed") is True
    assert "tie_hint" not in reply


def test_a_write_in_a_space_above_the_threshold_runs_no_recency_sort(space):
    app, bridge = space
    filler = {"nodes": [{"id": f"concept:filler-{i}", "type": "concept", "title": f"Filler {i}",
                         "one_liner": f"Filler concept {i}."} for i in range(14)]}
    write(bridge, filler)
    seen = []
    real = app.store.run

    def counting(query, *args, **kwargs):
        seen.append(query)
        return real(query, *args, **kwargs)

    app.store.run = counting
    try:
        reply = write(bridge, two_topic_decision())
    finally:
        app.store.run = real
    assert reply.get("executed") is True, reply
    assert "tie_hint" not in reply
    assert not [q for q in seen if "updated_at" in q and "ORDER BY" in q]
    counts = [q for q in seen if "RETURN n.concept_id AS id LIMIT $l" in q]
    assert 1 <= len(counts) <= 2


@pytest.mark.parametrize("kind", ["record", "concept"])
def test_every_suggested_tie_edge_is_a_pair_the_server_accepts(kind):
    from api import edge_routing, write_rules
    edge, _ = write_rules.tie_example(f"{kind}:x", kind)
    ends = {f"{kind}:x": kind, "<new concept id>": "concept", "<new decision id>": "decision"}
    route = edge_routing.edge_route(ends[edge["from"]], ends[edge["to"]], edge["type"])
    assert not isinstance(route, edge_routing.EdgeRefusal), (edge, route)


def test_the_concept_hint_is_an_about_edge_from_the_next_decision_and_it_is_clean(space):
    app, bridge = space
    concept = {"nodes": [{"id": CONCEPT_ID, "type": "concept", "title": "Office printing",
                          "one_liner": "How the office prints its documents."}]}
    hint = write(bridge, concept)["tie_hint"]
    assert '"type": "about"' in hint["line"] and CONCEPT_ID in hint["line"]
    decision = two_topic_decision()
    decision["nodes"] = decision["nodes"][1:]
    assert_clean(write(bridge, decision))
