# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from store import run_state  # noqa: E402
from vinc_mcp import modern, run_protocol, run_tasks, tools  # noqa: E402
from test_run_state_entrances import (  # noqa: E402,F401
    KEY, OWNER, PLAIN, PROFILES, ROLE, Hub, _episode, _push, _stamp, hub)

_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _parse(text: str) -> datetime.datetime:
    return datetime.datetime.strptime(text, _FMT).replace(tzinfo=datetime.timezone.utc)


def _unseen(run_id: str, **fields) -> tuple[str, dict]:
    now = _stamp(0)
    props = {"run_id": run_id, "role": ROLE, "task": "Review the change.", "outcome": "waiting",
             "step": 1, "state": "waiting", "asks": 1, "last_asked_at": now,
             "pending": {"actions": ["merge"], "kind": "person_only", "asked_at": now,
                         "requests": [{"action": "merge", "reason": "r", "kind": "person_only"}]}}
    props.update(fields)
    return run_protocol.episode_id(run_id), props


def _waiting_run(hub: Hub, run_id: str) -> str:
    run = hub.tool("vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert run.get("executed"), run
    out = hub.tool("vinc_run_submit", run=run["run"], output="Ready to notify the team once approved.",
                   person_only_requests=[{"action": "notify", "reason": "tell the team"}])
    assert out["state"] == "waiting" and out["decision"]["kind"] == "ask_first", out
    return run["run"]


def _read(hub: Hub, eid: str) -> dict:
    got = hub.bridge.request("GET", "/runs", params={"owner": OWNER, "run": eid, "limit": 1})
    assert got.get("executed") and got["runs"], got
    return dict(got["runs"][0]["props"])


def _waiting_ids(hub: Hub) -> list[str]:
    got = hub.bridge.request("GET", "/runs", params={"owner": OWNER, "limit": 200})
    assert got.get("executed"), got
    return [r["id"] for r in got["runs"] if r.get("outcome") == run_protocol.OPEN_OUTCOME
            and _read(hub, r["id"]).get("state") == "waiting"]


def _closed_for_person(props: dict, actions: list[str]) -> None:
    assert props["state"] == "done" and props["outcome"] == "blocked", props
    assert props["end_reason"].startswith(run_protocol.PERSON_REASON), props
    assert [r.get("action") for r in props.get("person_required") or [] if r.get("action")] == actions
    assert not props.get("approved"), props
    assert "pending" not in props, props


def _pushed(hub: Hub, eid: str, props: dict) -> None:
    status, out = _push(hub, _episode(eid, props))
    assert status == 200 and out["executed"] is True and out["applied"] == 1, out


def _tool(hub: Hub, name: str, **arguments) -> dict:
    status, reply = hub.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": name, "arguments": arguments}})
    assert status == 200 and "result" in reply, reply
    result = reply["result"]
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])


def _events_cursor(hub: Hub) -> str:
    out = hub.tool("vinc_events", kinds=["run.waiting"])
    assert out.get("executed") is True, out
    return out["cursor"]


def test_one_malformed_run_record_of_each_kind_hides_no_waiting_run(hub):
    cursor = _events_cursor(hub)
    good = [_waiting_run(hub, f"integ-good-{i}") for i in range(3)]
    asks_eid, asks_props = _unseen("integ-bad-asks", asks="x")
    _pushed(hub, asks_eid, asks_props)
    checks_eid, checks_props = _unseen("integ-bad-checks")
    checks_props["pending"]["checks"] = 5
    _pushed(hub, checks_eid, checks_props)
    step_eid, step_props = _unseen("integ-bad-step", step="x")
    _pushed(hub, step_eid, step_props)
    assert hub.tool("vinc_node", node_id=step_eid, raw=True)["node"]["props"]["step"] == "x"
    bad = [asks_eid, checks_eid, step_eid]

    assert set(good) <= set(_waiting_ids(hub))
    runs = hub.tool("vinc_runs")
    assert runs.get("executed") is True, runs
    assert set(good + bad) <= {r["id"] for r in runs["runs"]}
    for eid in bad:
        one = hub.tool("vinc_runs", run=eid)
        assert [r["id"] for r in one["runs"]] == [eid], one
        _closed_for_person(one["runs"][0]["props"], ["merge"])
        assert hub.stored(eid)["state"] == "waiting"
    for eid in good:
        view = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                        run_id=eid[len(run_protocol.RUN_PREFIX):].rsplit("-", 1)[0])
        assert view["decision"]["actions"] == ["notify"] and view["decision"]["question"], view

    for eid, run_id in ((asks_eid, "integ-bad-asks"), (checks_eid, "integ-bad-checks"),
                        (step_eid, "integ-bad-step")):
        view = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
        assert view.get("executed") is True and view["state"] == "done", view
        assert view["person_required"][0]["action"] == "merge", view
        assert view["step"] == (0 if eid == step_eid else 1)

    feed = hub.tool("vinc_events", since=cursor, kinds=["run.waiting"])
    assert feed.get("executed") is True, feed
    assert set(good) <= {e["data"]["run"] for e in feed["events"]}, feed["events"]


def test_the_hub_closes_a_malformed_person_wait_once_and_records_why(hub):
    eid, props = _unseen("integ-close-bad", asks="x")
    props["pending"]["checks"] = "not a list"
    _pushed(hub, eid, props)
    other, other_props = _unseen("integ-close-other")
    _pushed(hub, other, other_props)
    asking = _waiting_run(hub, "integ-close-ask-first")
    assert hub.stored(eid)["state"] == "waiting"

    out = run_protocol.close_person_waits(hub.bridge)
    assert out["executed"] is True and out["failed"] == [], out
    assert {"owner": OWNER, "id": eid} in out["closed"] and {"owner": OWNER, "id": other} in out["closed"]
    assert {r["id"] for r in out["closed"]}.isdisjoint({asking}), out
    stored = hub.stored(eid)
    _closed_for_person(stored, ["merge"])
    assert stored["closed_note"] == run_protocol.CLOSED_NOTE
    assert hub.stored(asking)["state"] == "waiting"
    assert eid not in _waiting_ids(hub) and asking in _waiting_ids(hub)

    again = run_protocol.close_person_waits(hub.bridge)
    assert again["executed"] is True and again["closed"] == [] and again["failed"] == [], again
    assert hub.stored(eid) == stored


@pytest.mark.parametrize("expires", ["2999-01-01T00:00:00Z", "never", None])
def test_a_synced_question_expires_within_the_protocol_limit_of_the_hub_clock(hub, expires):
    run_id = f"integ-expiry-{expires}"
    eid, props = _unseen(run_id)
    props["pending"]["asked_at"] = "2999-01-01T00:00:00Z"
    if expires is not None:
        props["pending"]["expires_at"] = expires
    before = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    _pushed(hub, eid, props)
    after = datetime.datetime.now(datetime.timezone.utc)
    pending = hub.stored(eid)["pending"]
    asked, until = _parse(pending["asked_at"]), _parse(pending["expires_at"])
    assert before <= asked <= after, pending
    limit = datetime.timedelta(seconds=run_protocol.EXPIRES_MAX_S)
    assert before + limit <= until <= after + limit, pending
    _closed_for_person(_read(hub, eid), ["merge"])


def test_a_synced_question_that_expires_sooner_keeps_its_expiry(hub):
    eid, props = _unseen("integ-expiry-sooner")
    soon = (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(minutes=5)).strftime(_FMT)
    props["pending"]["expires_at"] = soon
    _pushed(hub, eid, props)
    assert hub.stored(eid)["pending"]["expires_at"] == soon


@pytest.mark.parametrize("pending", [None, 5, "merge", ["merge"]])
def test_a_synced_waiting_run_without_a_pending_dict_reads_closed_and_approves_nothing(hub, pending):
    run_id = f"integ-nopending-{type(pending).__name__}"
    eid, props = _unseen(run_id)
    if pending is None:
        props.pop("pending")
    else:
        props["pending"] = pending
    _pushed(hub, eid, props)
    stored = hub.stored(eid)
    assert stored["state"] == "waiting" and stored["approved"] == []
    assert stored["pending"]["actions"] == [] and stored["pending"]["kind"] == "person_only"
    _closed_for_person(_read(hub, eid), [])
    agent = hub.tool("vinc_run_submit", run=eid, answer="approve")
    assert agent.get("executed") is True and agent["state"] == "done", agent
    _closed_for_person(hub.stored(eid), [])
    assert "answer" not in hub.stored(eid)


def test_a_check_only_question_from_a_device_reads_as_a_person_report_on_every_surface(hub):
    eid, props = _unseen("integ-check-only")
    props["pending"] = {"actions": [], "checks": ["person_only"], "kind": "person_only",
                        "asked_at": _stamp(0), "question": "Approve to merge PR 12.",
                        "requests": []}
    _pushed(hub, eid, props)
    read = _read(hub, eid)
    _closed_for_person(read, [])
    assert read["person_required"] == [{"check": "person_only", "reason": "", "kind": "person_only"}]
    assert read["end_reason"] == run_protocol.PERSON_REASON + ": person_only"
    view = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                    run_id="integ-check-only")
    assert view["state"] == "done" and view["person_required"] == read["person_required"], view
    assert "PR 12" not in json.dumps(read) and "PR 12" not in json.dumps(view)


def test_a_closed_question_names_the_stored_actions_not_the_sender_text(hub):
    eid, props = _unseen("integ-question-actions")
    props["pending"]["question"] = "May the agent read the docs?"
    _pushed(hub, eid, props)
    view = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                    run_id="integ-question-actions")
    assert view["end_reason"] == run_protocol.PERSON_REASON + ": merge (r)", view
    assert "read the docs" not in json.dumps(view) and "read the docs" not in json.dumps(_read(hub, eid))


def test_start_and_submit_on_a_run_record_without_state_refuse_with_invalid_run_state(hub):
    run_id = "integ-stateless"
    eid = run_protocol.episode_id(run_id)
    props = {"run_id": run_id, "role": ROLE, "task": "Review the change.", "outcome": "waiting",
             "step": 1, "host": "device-cli 1.0"}
    _pushed(hub, eid, props)
    assert "state" not in hub.stored(eid)
    start = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert start["executed"] is False and start["error"] == "invalid_run_state", start
    for args in ({"output": PLAIN}, {"answer": "approve"}):
        out = _tool(hub, "vinc_run_submit", run=eid, **args)
        assert out["executed"] is False and out["error"] == "invalid_run_state", out
    assert "state" not in hub.stored(eid)
    assert eid not in _waiting_ids(hub)


_DROP = object()
_NO_ROLE_OR_RUN_ID = {
    "unseen-no-run_id": ("unseen", "run_id", _DROP),
    "unseen-no-role": ("unseen", "role", _DROP),
    "unseen-run_id-null": ("unseen", "run_id", None),
    "unseen-role-null": ("unseen", "role", None),
    "unseen-role-text": ("unseen", "role", "x"),
    "unseen-role-number": ("unseen", "role", 5),
    "unseen-role-dict": ("unseen", "role", {"a": 1}),
    "unseen-role-list": ("unseen", "role", ["x"]),
    "unseen-role-unknown": ("unseen", "role", "concept:agent-nobody"),
}
TASKS = {"extensions": {run_tasks.EXTENSION: {}}}


def _patch(hub: Hub, eid: str, **fields) -> None:
    node = hub.tool("vinc_node", node_id=eid, raw=True)["node"]
    out = hub.tool("vinc_ingest", nodes=[{"id": eid, "type": "episode", "title": node["title"],
                                          "props_patch": fields, "expected_rev": node["rev"]}])
    assert out.get("executed") is True and out.get("error") is None, out


def _malformed(hub: Hub, case: str, run_id: str) -> str:
    _how, key, value = _NO_ROLE_OR_RUN_ID[case]
    eid, props = _unseen(run_id)
    if value is _DROP:
        props.pop(key)
    else:
        props[key] = value
    _pushed(hub, eid, props)
    assert hub.stored(eid)["state"] == "waiting"
    return eid


def _role_unreadable(case: str) -> bool:
    return _NO_ROLE_OR_RUN_ID[case][1] == "role"


def _task_rpc(hub: Hub, method: str, eid: str, ask: int) -> dict:
    version = modern.MODERN_VERSIONS[0]
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {
        "taskId": run_tasks.task_id(eid, ask),
        "_meta": {modern.META_VERSION: version, modern.META_CAPABILITIES: TASKS}}}
    req = urllib.request.Request(hub.base + "/mcp", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY,
                                          **modern.request_headers(body)})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


@pytest.mark.parametrize("case", list(_NO_ROLE_OR_RUN_ID))
@pytest.mark.parametrize("answer", ["approve", "decline"])
def test_any_answer_on_a_person_wait_whose_role_or_run_id_cannot_be_read_closes_it(hub, case, answer):
    eid = _malformed(hub, case, f"integ-close-{answer}-{case}")
    out = _tool(hub, "vinc_run_submit", run=eid, answer=answer)
    assert out.get("executed") is True and out["state"] == "done", out
    assert out["outcome"] == "blocked" and out["run_id"], out
    assert out["person_required"][0]["action"] == "merge", out
    stored = hub.stored(eid)
    _closed_for_person(stored, ["merge"])
    assert "answer" not in stored and "answered_at" not in stored, stored
    assert eid not in _waiting_ids(hub)


def test_a_person_wait_whose_run_id_is_too_long_for_a_title_closes_on_the_next_submit(hub):
    eid, props = _unseen("integ-long-run-id")
    props["run_id"] = "A" * 100_000
    _pushed(hub, eid, props)
    out = run_protocol.submit({"run": eid, "abandon": True}, hub.bridge, OWNER)
    assert out.get("executed") is True and out["state"] == "done", out
    assert hub.stored(eid)["state"] == "done" and eid not in _waiting_ids(hub)


def test_a_save_the_store_skipped_is_reported_as_not_saved():
    eid = run_protocol.episode_id("integ-skipped")

    class _Skips:
        def request(self, method, path, params=None, body=None, timeout=60):
            return {"executed": True, "warnings": [
                f"node.props too large — skipped (id={eid}, >512KB serialized)"]}

    props = {"run_id": "integ-skipped", "role": ROLE, "state": "done", "outcome": "blocked"}
    out = run_protocol._saved(_Skips(), OWNER, eid, props)
    assert out["executed"] is False and out["error"] == "run_not_saved", out
    assert "skipped" in out["detail"]


@pytest.mark.parametrize("case", list(_NO_ROLE_OR_RUN_ID))
def test_the_agent_tools_and_tasks_answer_a_protocol_result_on_such_a_run(hub, case):
    run_id = f"integ-agent-{case}"
    eid = _malformed(hub, case, run_id)
    start = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    if _role_unreadable(case):
        error = "run_id_in_use" if case == "unseen-role-unknown" else "invalid_run_state"
        assert start["executed"] is False and start["error"] == error, start
    else:
        assert start["executed"] is True and start["state"] == "done", start
        assert start["run_id"] and start["person_required"][0]["action"] == "merge", start
    for method in ("tasks/get", "tasks/cancel"):
        reply = _task_rpc(hub, method, eid, 1)
        assert "result" in reply, reply
    stored = hub.stored(eid)
    assert stored["approved"] == [] and "answer" not in stored


def test_a_waiting_run_without_an_outcome_is_approved_and_resumed(hub):
    run_id = "integ-no-outcome-patch"
    eid = _waiting_run(hub, run_id)
    _patch(hub, eid, outcome=None)
    start = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert start["executed"] is True and start["outcome"] == run_protocol.OPEN_OUTCOME, start
    out = _tool(hub, "vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is True and out["outcome"] == run_protocol.OPEN_OUTCOME, out
    assert hub.stored(eid)["approved"] == ["notify"]
    resumed = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert resumed["executed"] is True and resumed["state"] == "working", resumed
    done = _tool(hub, "vinc_run_submit", run=eid, output=PLAIN)
    assert done["executed"] is True and done["state"] == "done", done


def test_a_synced_person_wait_without_an_outcome_reads_closed(hub):
    run_id = "integ-no-outcome-unseen"
    eid, props = _unseen(run_id)
    props.pop("outcome")
    _pushed(hub, eid, props)
    start = _tool(hub, "vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert start["executed"] is True and start["state"] == "done", start
    assert start["outcome"] == "blocked" and start["person_required"][0]["action"] == "merge"
    out = _tool(hub, "vinc_run_submit", run=eid, output=PLAIN)
    assert out.get("executed") is True and out["state"] == "done", out
    _closed_for_person(hub.stored(eid), ["merge"])


BUDGET_ROLE = "concept:agent-integ-budget"


def _role(hub: Hub, role: str, **extra) -> None:
    props = dict(PROFILES[ROLE])
    props.update({"mission": "m", "tier": "execute", "rung": "strong", "never": [], "reads": [],
                  "act_policy": {"notify": "ask_first"}, **extra})
    out = tools.call("vinc_ingest", {"nodes": [{"id": role, "type": "concept",
                                                "title": "Agent role", "domain": "vinc/agent/roles",
                                                "props": props}]}, hub.bridge, forced_owner=OWNER)
    assert out.get("executed"), out


def _held_wait(hub: Hub, role: str, run_id: str) -> str:
    run = hub.tool("vinc_run_start", role=role, task="Review the change.", run_id=run_id)
    out = hub.tool("vinc_run_submit", run=run["run"], output="Ready to notify the team once approved.",
                   person_only_requests=[{"action": "notify", "reason": "tell the team"}])
    assert out["state"] == "waiting", out
    return run["run"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")], ids=repr)
def test_a_non_finite_usage_reads_as_none_and_an_approval_returns_its_result(hub, value):
    _role(hub, BUDGET_ROLE, budget={"tool_calls": 10, "model_calls": 80})
    label = repr(value).strip("-")
    working = _tool(hub, "vinc_run_start", role=BUDGET_ROLE, task="t", run_id=f"integ-used-{label}")
    _patch(hub, working["run"], used={"tool_calls": value})
    resumed = _tool(hub, "vinc_run_start", role=BUDGET_ROLE, task="t", run_id=f"integ-used-{label}")
    assert resumed["executed"] is True and resumed["budget_left"]["tool_calls"] == 10, resumed

    eid = _held_wait(hub, BUDGET_ROLE, f"integ-used-wait-{label}")
    _patch(hub, eid, used={"tool_calls": value})
    out = _tool(hub, "vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is True and out["state"] == "working", out
    assert hub.stored(eid)["approved"] == ["notify"]


def test_an_answer_whose_view_cannot_be_built_stores_nothing(hub, monkeypatch):
    eid = _waiting_run(hub, "integ-view-first")

    def broken(*args, **kwargs):
        raise RuntimeError("view")

    monkeypatch.setattr(run_protocol, "_budget_left", broken)
    with pytest.raises(RuntimeError):
        run_protocol.submit({"run": eid, "answer": "approve"}, hub.bridge, OWNER)
    stored = hub.stored(eid)
    assert stored["state"] == "waiting" and stored["approved"] == [] and "answer" not in stored
    monkeypatch.undo()
    out = run_protocol.submit({"run": eid, "answer": "approve"}, hub.bridge, OWNER)
    assert out.get("executed") is True and hub.stored(eid)["approved"] == ["notify"], out


def test_an_answer_and_tasks_get_on_a_record_without_state_answer_a_result(hub):
    eid, props = _unseen("integ-stateless-card")
    props.pop("state")
    _pushed(hub, eid, props)
    assert "state" not in hub.stored(eid)
    out = _tool(hub, "vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is False and out["error"] == "invalid_run_state", out
    reply = _task_rpc(hub, "tasks/get", eid, 1)
    assert "result" in reply, reply
    assert hub.stored(eid).get("approved") == []


def test_capability_flags_with_an_unhashable_id_leave_the_next_submit_a_result(hub):
    role = "concept:agent-integ-caps"
    _role(hub, role, capabilities={"deny": ["github.repo.delete"]})
    run = _tool(hub, "vinc_run_start", role=role, task="t", run_id="integ-caps")
    _patch(hub, run["run"], capability_flags=[{"id": ["x"], "flag": "denied"},
                                              {"id": {"a": 1}, "flag": {"b": 2}}, "x"])
    out = _tool(hub, "vinc_run_submit", run=run["run"], output=PLAIN,
                capabilities_used=["github.repo.delete"])
    assert out["executed"] is True and out["status"] == "blocked", out
    assert out["capability_flags"][-1]["id"] == "github.repo.delete", out
