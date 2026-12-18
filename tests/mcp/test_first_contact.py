from __future__ import annotations

import json
import re

import pytest

from api import guide
from vinc_mcp import community_tools, entitlement, rpc, tools
from vinc_mcp.bridge import Bridge

TEAM = "0198c0de-1111-7222-8333-444455556666"
COMMUNITY = "community:0191f0aa-5555-7abc-8def-0123456789ab"
ROLE_AND_RUN_TOOLS = ("vinc_role", "vinc_role_export", "vinc_role_check", "vinc_runs",
                      "vinc_run_start", "vinc_run_submit", "vinc_eval_cards")


class FakeBridge(Bridge):
    def __init__(self, owner="user:u1", replies=None):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)
        self.calls = []
        self.replies = replies or {}

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        self.calls.append((method, path, dict(params or {})))
        reply = self.replies.get(path)
        if isinstance(reply, Exception):
            raise reply
        if reply is not None:
            return reply
        return {"executed": True, "doc_id": (params or {}).get("id"), "title": "T", "text": "body",
                "verified": True}


@pytest.fixture
def account(monkeypatch):
    state = {"spaces": [{"id": TEAM, "name": "Acme", "role": "editor"}],
             "communities": [{"id": COMMUNITY, "name": "Vinc Community", "role": "reader"}]}
    monkeypatch.setattr(entitlement, "list_spaces", lambda sub: state["spaces"])
    monkeypatch.setattr(entitlement, "list_communities", lambda sub: state["communities"])
    return state


def test_connect_text_says_what_vinc_is_for_in_three_sentences(account):
    txt = rpc._where_am_i("user:u1")
    head = txt.split(" You are connected")[0]
    assert len(re.findall(r"[.!?](?:\s|$)", head)) == 3
    for word in ("save", "ask", "house rules", "two-layer", "read-time inference", "conflicts", "vinc_role", "vinc_policy"):
        assert word in head.lower()


def test_connect_text_lists_the_communities_after_the_teams(account):
    txt = rpc._where_am_i("user:u1")
    assert "Communities you belong to: Vinc Community (" + COMMUNITY + ", reader)." in txt
    assert txt.index("Teams you can reach") < txt.index("Communities you belong to")


def test_connect_text_says_when_the_community_list_failed(account):
    account["communities"] = None
    txt = rpc._where_am_i("user:u1")
    assert "community list could not be fetched" in txt
    account["communities"] = []
    assert "ommunit" not in rpc._where_am_i("user:u1").split("can be read without joining.")[1]


def test_a_team_address_also_says_what_vinc_is_for(account):
    txt = rpc._where_am_i("team:" + TEAM)
    assert "house rules" in txt and TEAM in txt


SITUATION = {"kind": "situation", "executed": True,
             "counts": {"concepts": 2, "records": 0, "decisions": 1, "episodes": 0},
             "documents": 3, "top_domains": [{"domain": "hearth/planning", "nodes": 3}],
             "graph_md": "default", "first_actions": ["a", "b"]}


def test_whoami_returns_the_situation_of_the_current_space(account):
    br = FakeBridge(replies={"/situation": SITUATION})
    out = tools.call("vinc_whoami", {}, br)
    assert ("GET", "/situation", {"owner": "user:u1"}) in br.calls
    sit = out["situation"]
    assert sit["counts"]["decisions"] == 1 and sit["documents"] == 3
    assert sit["top_domains"][0]["domain"] == "hearth/planning"
    assert sit["graph_md"] == "default" and len(sit["first_actions"]) == 2
    assert out["label"] == "your personal graph"


def test_whoami_on_the_local_store_never_shows_tenant_local_in_its_text(account):
    br = FakeBridge(owner="tenant:local", replies={"/situation": SITUATION})
    out = tools.call("vinc_whoami", {}, br)
    assert out["label"] == "the local graph on this computer"
    assert "situation" in out
    text = json.dumps({k: v for k, v in out.items() if k != "owner"})
    assert "tenant:local" not in text


def test_whoami_names_a_team_space_by_its_team_name(account):
    br = FakeBridge(owner="team:" + TEAM, replies={"/situation": SITUATION})
    from vinc_mcp import toolcall
    ctx = toolcall.CallContext(forced_owner="team:" + TEAM, caller={"principal": "user:u1"})
    out = tools.call("vinc_whoami", {"_principal": "user:someone-else"}, br, ctx=ctx)
    assert out["label"] == "the team graph Acme"
    assert TEAM not in out["label"]


def test_whoami_says_when_the_situation_could_not_be_read(account):
    br = FakeBridge(replies={"/situation": RuntimeError("down")})
    out = tools.call("vinc_whoami", {}, br)
    assert out["situation_source"] == "unavailable" and "situation" not in out
    assert out["spaces_source"] == "account"


@pytest.mark.parametrize("payload", [{"query": "quantum gravity"}, {"q": "x", "limit": 5}])
def test_community_agent_read_refuses_a_search_key_and_points_to_search(payload):
    with pytest.raises(tools.InvalidArgument) as exc:
        tools.validate_args("vinc_community_agent_detail", {**payload, "shareId": "0191f0aa-5555-7abc-8def-0123456789ab",
                                                           "space": COMMUNITY})
    assert "vinc_search" in exc.value.text and "does not search" in exc.value.text


@pytest.mark.parametrize("action,payload", [
    ("agent_export", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "version": 1, "format": "claude", "query": "x"}),
    ("agent_take_result", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "version": 1, "mutationId": "m", "q": "x"}),
    ("agent_detail", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "search": "x"}),
])
def test_other_read_actions_refuse_unknown_payload_keys(action, payload):
    with pytest.raises(tools.InvalidArgument):
        tools.validate_args(community_tools.tool_for(action), {**payload, "space": COMMUNITY})
    for known_action, known in DOCUMENTED_PAYLOADS:
        tools.validate_args(community_tools.tool_for(known_action), {**known, "space": COMMUNITY})


DOCUMENTED_PAYLOADS = (
    ("agent_detail", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "other": "ignored"}),
    ("agent_export", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "version": 1,
                      "format": "claude", "withdrawn": True}),
    ("agent_take_preview", {"shareId": "0191f0aa-5555-7abc-8def-0123456789ab", "version": 2,
                            "hash": "h", "destination": {"kind": "personal"}, "replaceTarget": "t"}),
)


@pytest.mark.parametrize("tool,args", [
    ("vinc_doc_get", {"doc_id": "governance.workspace-environment#00012"}),
    ("fetch", {"id": "governance.workspace-environment#00012"}),
    ("fetch", {"id": "doc:governance.workspace-environment#00012"}),
])
def test_a_chunk_id_reads_its_document(tool, args):
    br = FakeBridge()
    out = tools.call(tool, args, br, hub=True, forced_owner="user:u1")
    assert [c[2]["id"] for c in br.calls if c[1] == "/doc"] == ["governance.workspace-environment"]
    assert out.get("text") == "body"
    plain = FakeBridge()
    tools.call("vinc_doc_get", {"doc_id": "notes#draft"}, plain)
    assert [c[2]["id"] for c in plain.calls] == ["notes#draft"]


def _summary(name):
    return tools._SUMMARY[name]


def test_ingest_says_a_decision_needs_its_about_edge_in_the_same_call():
    s = _summary("vinc_ingest")
    assert "about edge" in s and "same call" in s
    assert "suggested_edges" in s and "as is" in s and len(s) <= tools.SUMMARY_MAX


def test_brief_points_process_questions_to_procedures_and_policies():
    s = _summary("vinc_brief")
    assert "vinc_procedure" in s and "vinc_policy" in s


@pytest.mark.parametrize("name", ROLE_AND_RUN_TOOLS)
def test_role_and_run_tools_are_marked_advanced(name):
    assert _summary(name).startswith("Advanced: for teams running agent roles.")
    for name in ("vinc_search", "vinc_ingest", "vinc_brief", "vinc_whoami", "vinc_procedure"):
        assert "Advanced" not in _summary(name)


BASELINE_CONNECT_BYTES = 1183
CONNECT_CAP_BYTES = 1400


def _connect_variants(account):
    out = {}
    for label, spaces, communities in (("none", [], []), ("listed", account["spaces"], account["communities"]),
                                       ("failed", None, None)):
        account["spaces"], account["communities"] = spaces, communities
        out[label] = rpc._where_am_i("user:u1")
    out["team"] = rpc._where_am_i("team:" + TEAM)
    return out


def test_the_connect_text_for_a_user_with_no_team_stays_under_900_bytes_and_grows_by_one_sentence(account):
    none = _connect_variants(account)["none"]
    assert BASELINE_CONNECT_BYTES < len(none.encode()) <= CONNECT_CAP_BYTES
    assert len(none.encode()) - len(rpc.FIRST_VISIT.encode()) == BASELINE_CONNECT_BYTES
    assert len(re.findall(r"[.!?](?:\s|$)", rpc.FIRST_VISIT)) == 1


def test_the_new_sentence_names_the_tool_that_carries_the_usage_guide_without_an_order(account):
    for label, txt in _connect_variants(account).items():
        assert "vinc_conventions carries the usage guide" in txt, label
        assert "call vinc_" not in txt.lower() and "keep it tidy" not in txt.lower(), label
        assert txt.index(rpc.FIRST_VISIT) < txt.index(rpc.WHOAMI_FIRST), label
        assert txt.endswith(rpc.WHOAMI_FIRST), label
        head = txt.split(" You are connected")[0]
        assert len(re.findall(r"[.!?](?:\s|$)", head)) == 3, label


def test_no_connect_text_lets_the_assistant_say_it_is_probably_empty_without_a_call(account):
    for label, txt in _connect_variants(account).items():
        assert "empty" not in txt.lower() and "probably" not in txt.lower(), label
    assert "empty" not in rpc.FIRST_VISIT.lower() and "probably" not in rpc.FIRST_VISIT.lower()


def test_the_local_server_sends_no_instructions_and_whoami_still_carries_the_start_brief(account):
    assert rpc._where_am_i(None) is None
    local = rpc.Dispatcher(FakeBridge(owner="tenant:local", replies={"/situation": {
        "kind": "situation", "executed": True, "counts": {"concepts": 0}, "documents": 0,
        "guide": guide.brief("first")}}), hub=False)
    reply = local.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
    assert "instructions" not in reply["result"]
    out = tools.call("vinc_whoami", {}, local.bridge)
    assert out["situation"]["guide"] == guide.brief("first")
    assert "vinc_conventions" in out["situation"]["guide"]["text"]


def test_whoami_passes_the_guide_key_of_the_situation_through(account):
    sit = {**SITUATION, "guide": guide.brief("decide")}
    out = tools.call("vinc_whoami", {}, FakeBridge(replies={"/situation": sit}))
    assert out["situation"]["guide"] == guide.brief("decide")
    plain = tools.call("vinc_whoami", {}, FakeBridge(replies={"/situation": SITUATION}))
    assert "guide" not in plain["situation"]


def test_whoami_passes_the_offer_key_of_the_situation_through_only_when_there_is_one(account):
    offer = {"count": 3, "text": "The current Default Agents pack and GRAPH.md have 3 changes to offer this space."}
    out = tools.call("vinc_whoami", {}, FakeBridge(replies={"/situation": {**SITUATION, "offer": offer}}))
    assert out["situation"]["offer"] == offer
    plain = tools.call("vinc_whoami", {}, FakeBridge(replies={"/situation": SITUATION}))
    assert "offer" not in plain["situation"]


def test_whoami_lists_the_type_review_only_when_asked():
    review = {"executed": True, "count": 1, "rows": [{"name": "vendor", "kind": "node", "entities": 2}]}
    br = FakeBridge(replies={"/situation": SITUATION, "/types/review": review})
    out = tools.call("vinc_whoami", {"types_review": True}, br)
    assert out["types_review"] == {"count": 1, "rows": review["rows"]}
    assert ("GET", "/types/review", {"owner": "user:u1"}) in br.calls
    plain = tools.call("vinc_whoami", {}, FakeBridge(replies={"/situation": SITUATION}))
    assert "types_review" not in plain
