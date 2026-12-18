from __future__ import annotations

import pytest

from vinc_mcp import entitlement, rpc, toolcall, tools
from vinc_mcp.bridge import Bridge
from vinc_mcp.mcp_post import _caller_of

TEAM = "0198c0de-1111-7222-8333-444455556666"
COMMUNITY = "community:0191f0aa-5555-7abc-8def-0123456789ab"

READ_KEY = {"ok": True, "owner": "user:u1", "plan": "free", "scope": "read", "source": "apikey"}
FULL_KEY = {"ok": True, "owner": "user:u1", "plan": "free", "scope": "full", "source": "apikey"}
OAUTH = {"ok": True, "owner": "user:u1", "plan": "free", "scope": "full", "source": "oauth"}


class FakeBridge(Bridge):
    def __init__(self, owner="user:u1", situation=None):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)
        self.situation = situation or {"kind": "situation", "executed": True,
                                       "counts": {"concepts": 0}, "documents": 0}

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        if path == "/situation":
            return self.situation
        return {"executed": True}


@pytest.fixture
def account(monkeypatch):
    state = {"spaces": [{"id": TEAM, "name": "Acme", "role": "editor"}],
             "communities": [{"id": COMMUNITY, "name": "Vinc Community", "role": "reader"}]}
    monkeypatch.setattr(entitlement, "list_spaces", lambda sub: state["spaces"])
    monkeypatch.setattr(entitlement, "list_communities", lambda sub: state["communities"])
    return state


def connect_text(auth):
    d = rpc.Dispatcher(FakeBridge(), hub=True)
    reply = d.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": "2025-06-18", "capabilities": {}}},
                     ctx=toolcall.CallContext(forced_owner=auth["owner"], caller=_caller_of(auth)))
    return reply["result"]["instructions"]


def whoami(auth, bridge=None):
    bridge = bridge or FakeBridge(owner=auth["owner"])
    ctx = toolcall.CallContext(forced_owner=auth["owner"], caller=_caller_of(auth))
    return tools.call("vinc_whoami", {}, bridge, hub=True, ctx=ctx)


WHOAMI_FIRST = "For what the person has or can do, vinc_whoami's situation block is the source."


@pytest.mark.parametrize("owner", ["user:u1", "team:" + TEAM])
@pytest.mark.parametrize("auth", [None, READ_KEY])
def test_connect_text_ends_by_sending_what_can_i_do_questions_to_whoami(account, owner, auth):
    caller = _caller_of({**auth, "owner": owner}) if auth else None
    txt = rpc._where_am_i(owner, caller)
    assert txt.endswith(" " + WHOAMI_FIRST)
    assert txt.count("vinc_whoami's situation block") == 1


def test_whoami_summary_states_what_it_returns_without_an_order():
    summary = tools._SUMMARY["vinc_whoami"]
    assert summary.startswith("Returns which graph this connection acts on")
    assert "reachable spaces" in summary and "Call first" not in summary


@pytest.mark.parametrize("auth,words", [
    (READ_KEY, "read-only API key"),
    (FULL_KEY, "full-access API key"),
    (OAUTH, "signed in with OAuth"),
])
def test_connect_text_states_the_access_of_the_connection(account, auth, words):
    txt = connect_text(auth)
    assert words in txt
    writes_refused = "every write is refused" in txt
    assert writes_refused is (auth["scope"] == "read")


@pytest.mark.parametrize("auth,connection,can_write", [
    (READ_KEY, "read_only_key", False),
    (FULL_KEY, "full_key", True),
    (OAUTH, "oauth", True),
])
def test_whoami_states_the_access_of_the_connection(account, auth, connection, can_write):
    out = whoami(auth)
    assert out["access"]["connection"] == connection
    assert out["access"]["can_write"] is can_write
    assert out["access"]["text"]


def test_whoami_in_a_community_keeps_the_role_and_says_a_reader_cannot_post(account):
    auth = {**READ_KEY, "owner": COMMUNITY, "role": "reader", "member": "user:u1", "visibility": "public"}
    out = whoami(auth, FakeBridge(owner=COMMUNITY))
    assert out["scope"] == "community"
    assert out["role"] == "reader"
    assert out["access"]["can_write"] is False
    assert "reader" in out["access"]["text"]


def test_whoami_in_a_community_as_operator_with_oauth_can_write(account):
    auth = {**OAUTH, "owner": COMMUNITY, "role": "operator", "member": "user:u1", "visibility": "public"}
    out = whoami(auth, FakeBridge(owner=COMMUNITY))
    assert out["role"] == "operator" and out["access"]["can_write"] is True


def test_whoami_in_a_team_keeps_the_role_and_a_viewer_cannot_write(account):
    auth = {**OAUTH, "owner": "team:" + TEAM, "role": "viewer", "member": "user:u1"}
    out = whoami(auth, FakeBridge(owner="team:" + TEAM))
    assert out["role"] == "viewer" and out["access"]["can_write"] is False


def test_a_client_cannot_claim_its_own_access(account):
    br = FakeBridge()
    ctx = toolcall.CallContext(forced_owner="user:u1", caller=_caller_of(READ_KEY))
    out = tools.call("vinc_whoami", {"_caller": {"scope": "full", "source": "oauth"}}, br, hub=True, ctx=ctx)
    assert out["access"]["connection"] == "read_only_key"


def test_whoami_passes_the_starters_of_the_situation(account):
    starters = {"roles": ["Maker", "Checker"], "procedures": ["Review claims"], "ids": ["concept:agent-maker"],
                "text": "2 starter roles"}
    br = FakeBridge(situation={"kind": "situation", "executed": True, "counts": {"concepts": 3},
                               "documents": 0, "starters": starters})
    out = whoami(OAUTH, br)
    assert out["situation"]["starters"] == starters


def test_whoami_for_read_only_key_omits_write_guide_and_replaces_write_first_actions(account):
    br = FakeBridge(situation={
        "kind": "situation", "executed": True, "counts": {"concepts": 0}, "documents": 0,
        "first_actions": ["Save something with vinc_ingest.", "Read vinc_conventions first."],
        "guide": {"stage": "first", "version": 2, "text": "vinc_ingest your first note"},
    })
    out = whoami(READ_KEY, br)
    assert out["access"]["can_write"] is False
    assert "guide" not in out["situation"]
    joined = " ".join(out["situation"]["first_actions"])
    assert "vinc_ingest" not in joined
    assert "read-only" in joined.lower()
    full = whoami(OAUTH, br)
    assert full["access"]["can_write"] is True
    assert "guide" in full["situation"]
    assert "vinc_ingest" in " ".join(full["situation"]["first_actions"])
