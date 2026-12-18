from __future__ import annotations

import os

import pytest

from api import events, fragment as frag
from store.backend import open_store
from store.config import load_config

OWNER = "team:0198c0de-1111-7222-8333-444455556666"
ROLE = "concept:agent-maker"


@pytest.fixture()
def store(tmp_path):
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(MEMORY_STORE_BACKEND="embedded", MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    st = open_store(cfg)
    st.provision(dim=cfg.embedding_dim)
    try:
        yield st
    finally:
        st.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def ingest(store, nodes, edges=()):
    res = frag.merge_fragment({"owner": OWNER, "nodes": list(nodes), "edges": list(edges)},
                              store=store)
    assert res.get("executed") is not False, res
    return res


def scan(store, since, **kw):
    out = events.scan(store, owner=OWNER, since=since, **kw)
    assert out["executed"] is True, out
    return out


def start(store):
    return events.parse_cursor(scan(store, None)["cursor"])


def run_node(run_id, props, title="Ship the package"):
    return {"id": f"episode:run-{run_id}", "type": "episode", "title": title,
            "date": "2026-11-20", "domain": "vinc/agent/harness",
            "props": {"run_id": run_id, "role": ROLE, **props}}


def test_a_run_that_ended_for_a_person_gives_one_person_required_event(store):
    since = start(store)
    ingest(store, [run_node("p1", {
        "state": "done", "outcome": "blocked", "end_reason": "person required: merge",
        "ended_at": "2026-11-20T03:00:00Z",
        "person_required": [{"action": "merge", "reason": "token ghp_abcdefghijklmnop",
                             "kind": "person_only"}]})])
    got = scan(store, since, kinds=("run.person_required",))
    assert [e["name"] for e in got["events"]] == ["run.person_required"]
    data = got["events"][0]["data"]
    assert data == {"run": "episode:run-p1", "role": ROLE, "title": "Ship the package",
                    "actions": ["merge"], "ended_at": "2026-11-20T03:00:00Z"}
    assert "ghp_" not in repr(got["events"][0])


def test_a_working_run_is_not_person_required(store):
    since = start(store)
    ingest(store, [run_node("p2", {"state": "working", "outcome": "waiting"})])
    assert scan(store, since, kinds=("run.person_required",))["events"] == []


def test_repeated_gate_blocks_of_one_run_are_one_blocked_event(store):
    since = start(store)
    ingest(store, [run_node("b1", {"state": "working", "outcome": "waiting",
                                   "blocked_at": "2026-11-20T03:00:00Z", "gate_results": {
                                       "verdict": "block", "failed_checks": ["action_never:merge"]}})])
    first = scan(store, since, kinds=("run.blocked",))
    assert [e["name"] for e in first["events"]] == ["run.blocked"]
    assert first["events"][0]["data"]["checks"] == ["action_never:merge"]
    assert first["events"][0]["data"]["ended"] is False
    after = events.parse_cursor(first["cursor"])
    ingest(store, [run_node("b1", {"state": "working", "outcome": "waiting",
                                   "blocked_at": "2026-11-20T03:00:00Z", "gate_results": {
                                       "verdict": "block",
                                       "failed_checks": ["capability_unapproved:github.pr.merge"]}})])
    again = scan(store, after, kinds=("run.blocked",))
    assert [e["eventId"] for e in again["events"]] == [first["events"][0]["eventId"]]


def test_a_budget_end_is_blocked_and_a_passing_run_is_not(store):
    since = start(store)
    ingest(store, [
        run_node("b2", {"state": "done", "outcome": "blocked", "end_reason": "budget_model_calls",
                        "ended_at": "2026-11-20T04:00:00Z", "blocked_at": "2026-11-20T04:00:00Z"}),
        run_node("legacy", {"state": "working", "outcome": "waiting", "gate_results": {
            "verdict": "block", "failed_checks": ["action_never:merge"]}}),
        run_node("ok", {"state": "done", "outcome": "success", "end_reason": "gates passed",
                        "gate_results": {"verdict": "pass", "failed_checks": []}}),
        run_node("ex", {"state": "done", "outcome": "blocked", "end_reason": "expired"})])
    got = scan(store, since, kinds=("run.blocked",))
    assert [(e["data"]["run"], e["data"]["checks"], e["data"]["ended"]) for e in got["events"]] == [
        ("episode:run-b2", ["budget_model_calls"], True)]


def test_a_new_decision_is_recorded_with_what_it_is_about(store):
    ingest(store, [{"id": "concept:team-notifications", "type": "concept",
                    "title": "Team notifications", "domain": "vinc/notify"}])
    since = start(store)
    ingest(store, [{"id": "decision:policy-notify-teams", "type": "decision",
                    "title": "Policy: notify the team", "domain": "vinc/notify",
                    "statement": "secret body text", "valid_from": "2026-11-20"}],
           [{"from": "decision:policy-notify-teams", "to": "concept:team-notifications",
             "type": "about", "evidence": "The policy is about team notifications."}])
    got = scan(store, since, kinds=("decision.recorded",))
    assert [e["name"] for e in got["events"]] == ["decision.recorded"]
    data = got["events"][0]["data"]
    assert data["decision"] == "decision:policy-notify-teams"
    assert data["title"] == "Policy: notify the team"
    assert data["about"] == ["concept:team-notifications"]
    assert data["is_policy"] is True
    assert "secret body text" not in repr(got["events"][0])
    after = events.parse_cursor(got["cursor"])
    ingest(store, [{"id": "decision:policy-notify-teams", "type": "decision",
                    "title": "Policy: notify the whole team", "domain": "vinc/notify"}])
    again = scan(store, after, kinds=("decision.recorded",))
    assert [e["eventId"] for e in again["events"]] == [got["events"][0]["eventId"]]


def test_a_role_filter_drops_decisions_and_other_roles(store):
    since = start(store)
    ingest(store, [{"id": "decision:plain", "type": "decision", "title": "Plain",
                    "domain": "vinc/notify"},
                   run_node("b3", {"state": "working", "outcome": "waiting",
                                   "blocked_at": "2026-11-20T03:00:00Z", "gate_results": {
                                       "verdict": "block", "failed_checks": ["citations_missing"]}})])
    kinds = ("run.blocked", "decision.recorded")
    assert sorted(e["name"] for e in scan(store, since, kinds=kinds)["events"]) == [
        "decision.recorded", "run.blocked"]
    assert [e["name"] for e in scan(store, since, kinds=kinds, role="agent-maker")["events"]] == [
        "run.blocked"]
    assert scan(store, since, kinds=kinds, role="agent-other")["events"] == []
