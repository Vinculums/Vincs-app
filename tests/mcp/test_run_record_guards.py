# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import sync  # noqa: E402
from store import pkns, run_state  # noqa: E402
from vinc_mcp import run_protocol, tools  # noqa: E402
from test_run_state_entrances import (  # noqa: E402,F401
    KEY, OWNER, PROFILES, ROLE, Hub, _episode, _forged, _push, _stamp, _withheld, hub)
from test_run_record_integrity import (  # noqa: E402
    _closed_for_person, _pushed, _read, _unseen, _waiting_ids, _waiting_run)

LAX = "concept:agent-guard-lax"
_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _rest(hub: Hub, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(hub.base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY})
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read() or b"{}")


def _mcp(hub: Hub, name: str, **arguments) -> tuple[dict | None, dict]:
    status, reply = hub.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": name, "arguments": arguments}})
    assert status == 200 and "result" in reply, reply
    result = reply["result"]
    if (result.get("_meta") or {}).get("vinc_too_large"):
        return None, result
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"], result
    return json.loads(result["content"][0]["text"]), result


def _patch(hub: Hub, eid: str, **fields) -> dict:
    node = tools.call("vinc_node", {"node_id": eid, "raw": True}, hub.bridge,
                      forced_owner=OWNER)["node"]
    return tools.call("vinc_ingest", {"nodes": [{
        "id": eid, "type": "episode", "title": node["title"], "props_patch": fields,
        "expected_rev": node["rev"]}]}, hub.bridge, forced_owner=OWNER)


def _role(hub: Hub, role: str, **changes) -> None:
    props = dict(PROFILES[ROLE])
    props.update({"mission": "m", "tier": "execute", "rung": "strong", "never": [], "reads": [],
                  "act_policy": {"notify": "ask_first"}, **changes})
    out = tools.call("vinc_ingest", {"nodes": [{"id": role, "type": "concept", "title": "Agent role",
                                                "domain": "vinc/agent/roles", "props": props}]},
                     hub.bridge, forced_owner=OWNER)
    assert out.get("executed"), out


def _finished_run(hub: Hub, run_id: str) -> str:
    eid = _waiting_run(hub, run_id)
    out = hub.tool("vinc_run_submit", run=eid, answer="decline")
    assert out.get("executed") is True and out["state"] == "done", out
    return eid


def _gone(hub: Hub, eid: str) -> bool:
    got = hub.bridge.request("GET", "/runs", params={"owner": OWNER, "run": eid, "limit": 1,
                                                      "stored": "1"})
    assert got.get("executed"), got
    return got["runs"] == []


def _upload(hub: Hub, *, nodes=(), tombstones=()) -> tuple[int, dict]:
    bundle = {"nodes": [{**n, "_rev": 1, "_updated_at": _stamp()} for n in nodes], "edges": [],
              "tombstones": [{"node_id": t, "label": "Episode", "deleted_at": _stamp()}
                             for t in tombstones]}
    return hub.post("/sync/push", {"bundle": bundle})


def _ago(seconds: int) -> str:
    moment = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds)
    return moment.strftime(_FMT)


def test_a_sync_upload_delete_marker_leaves_a_waiting_run_waiting(hub):
    eid = _waiting_run(hub, "guard-tomb")
    before = hub.stored(eid)
    status, out = _upload(hub, tombstones=[eid])
    assert status == 200 and out["executed"] is True and out["deleted"] == 0, out
    _withheld(out, eid)
    assert hub.stored(eid) == before and eid in _waiting_ids(hub)


def test_a_delete_marker_sent_with_the_run_itself_leaves_it_waiting(hub):
    eid = _waiting_run(hub, "guard-tomb-recreate")
    before = hub.stored(eid)
    status, out = _upload(hub, nodes=[_episode(eid, before)], tombstones=[eid])
    assert status == 200 and out["executed"] is True and out["deleted"] == 0, out
    _withheld(out, eid)
    assert hub.stored(eid)["state"] == "waiting" and eid in _waiting_ids(hub)
    out = hub.tool("vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is True and hub.stored(eid)["approved"] == ["notify"], out


@pytest.mark.parametrize("entrance", ["mcp", "rest", "proxy"])
def test_a_tool_delete_refuses_a_waiting_run_and_says_how_to_close_it(hub, entrance):
    eid = _waiting_run(hub, f"guard-delete-{entrance}")
    before = hub.stored(eid)
    if entrance == "mcp":
        out = hub.tool("vinc_delete", node_id=eid)
        assert out["executed"] is False and out["error"] == run_state.CODE, out
        assert "nothing was deleted" in out["note"].lower(), out
    elif entrance == "rest":
        status, out = _rest(hub, "DELETE", "/v1/nodes/" + eid)
        assert status == 403 and out["error"]["code"] == run_state.CODE, out
    else:
        out = hub.proxy("delete", {"node": eid})
        assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert hub.stored(eid) == before and eid in _waiting_ids(hub)


def test_a_finished_run_is_deleted_by_its_owner_and_by_a_sync_delete_marker(hub):
    by_tool = _finished_run(hub, "guard-done-tool")
    out = hub.tool("vinc_delete", node_id=by_tool)
    assert out["executed"] is True and out["deleted"]["node"] == 1, out
    assert _gone(hub, by_tool)
    by_sync = _finished_run(hub, "guard-done-sync")
    status, out = _upload(hub, tombstones=[by_sync])
    assert status == 200 and out["deleted"] == 1 and run_state.CODE not in out, out
    assert _gone(hub, by_sync)


def test_a_question_that_expired_can_be_deleted(hub):
    eid, props = _unseen("guard-expired")
    props["pending"].update(asked_at=_ago(7200), expires_at=_ago(3600))
    _pushed(hub, eid, props)
    assert hub.stored(eid)["state"] == "waiting"
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is True and out["deleted"]["node"] == 1, out
    assert _gone(hub, eid)


def test_an_agent_abandon_on_a_person_wait_closes_it_for_the_person_and_approves_nothing(hub):
    eid, props = _unseen("guard-abandon-waiting")
    _pushed(hub, eid, props)
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    out = hub.tool("vinc_run_submit", run=eid, abandon=True)
    assert out.get("executed") is True and out["state"] == "done", out
    assert out["outcome"] == "blocked" and out["person_required"][0]["action"] == "merge", out
    _closed_for_person(hub.stored(eid), ["merge"])
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is True and out["deleted"]["node"] == 1, out
    assert _gone(hub, eid)


def test_an_approved_run_keeps_the_record_of_the_answer(hub):
    eid = _waiting_run(hub, "guard-approved")
    out = hub.tool("vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is True and out["state"] == "working", out
    answered = hub.stored(eid)
    assert answered["answer"] == "approve" and answered["answer_via"] == "agent", answered
    assert answered["answered_at"] and answered["approved"] == ["notify"], answered
    status, out = _upload(hub, tombstones=[eid])
    assert status == 200 and out["executed"] is True and out["deleted"] == 0, out
    _withheld(out, eid)
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert "has not finished" in out["note"] and "abandon" in out["note"], out
    assert hub.stored(eid) == answered


def test_a_working_run_is_deleted_only_after_its_host_ends_it(hub):
    eid = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                   run_id="guard-working")["run"]
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    status, out = _upload(hub, tombstones=[eid])
    assert status == 200 and out["deleted"] == 0, out
    _withheld(out, eid)
    assert hub.stored(eid)["state"] == "working"
    ended = hub.tool("vinc_run_submit", run=eid, abandon=True)
    assert ended.get("executed") is True and ended["state"] == "done", ended
    out = hub.tool("vinc_delete", node_id=eid)
    assert out["executed"] is True and out["deleted"]["node"] == 1, out
    assert _gone(hub, eid)


def _ahead(seconds: int) -> str:
    moment = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    return moment.strftime(_FMT)


_FINISHED = {
    "working": ({"state": "working", "approved": []}, True),
    "waiting": ({"state": "waiting", "pending": {"asked_at": _ago(10), "expires_at": _ahead(3600)}},
                True),
    "waiting-expired": ({"state": "waiting", "pending": {"asked_at": _ago(7200),
                                                         "expires_at": _ago(3600)}}, False),
    "done-with-answer": ({"state": "done", "answer": "approve", "answered_at": _ago(10)}, False),
    "no-state-with-answer": ({"answer": "approve", "answered_at": _ago(10)}, True),
    "unknown-state-with-answer": ({"state": "paused", "answered_by": OWNER}, True),
    "unknown-state": ({"state": "paused", "approved": []}, False),
    "client-record": ({"run_id": "guard-sdk", "role": ROLE, "outcome": "success"}, False),
    "unreadable": ("not json", False),
}


@pytest.mark.parametrize("case", list(_FINISHED))
def test_unfinished_reads_the_run_protocol_states(case):
    props, expected = _FINISHED[case]
    assert run_state.unfinished(props) is expected
    assert run_protocol.STATES == run_state.STATES and run_state.DONE in run_state.STATES


def _physical(eid: str) -> str:
    return OWNER + pkns.SEP + eid


@pytest.mark.parametrize("state", ["waiting", "done"])
def test_a_delete_marker_spelled_as_a_physical_key_is_skipped_and_named(hub, state):
    run_id = f"guard-sep-tomb-{state}"
    eid = _waiting_run(hub, run_id) if state == "waiting" else _finished_run(hub, run_id)
    before = hub.stored(eid)
    status, out = _upload(hub, tombstones=[_physical(eid)])
    assert status == 200 and out["executed"] is True and out["deleted"] == 0, out
    assert [w for w in out["warnings"] if w.startswith("delete marker contains U+001F")], out
    assert hub.stored(eid) == before
    assert (eid in _waiting_ids(hub)) is (state == "waiting")
    assert sync.get_tombstone(hub.store, _physical(eid), OWNER) is None
    assert sync.get_tombstone(hub.store, eid, OWNER) is None


def test_an_edge_delete_marker_spelled_as_a_physical_key_is_skipped_and_named(hub):
    a, b = "concept:guard-sep-a", "concept:guard-sep-b"
    wrote = hub.tool("vinc_ingest", nodes=[
        {"id": a, "type": "concept", "title": "A", "domain": "vinc/test"},
        {"id": b, "type": "concept", "title": "B", "domain": "vinc/test"}],
        edges=[{"from": a, "to": b, "type": "RELATED_TO"}])
    assert wrote.get("executed") is True, wrote
    assert hub.tool("vinc_edges", node=a)["count"] == 1
    bundle = {"nodes": [], "edges": [], "tombstones": [], "edge_tombstones": [
        {"src": _physical(a), "rel": "RELATED_TO", "dst": b, "deleted_at": _stamp()}]}
    status, out = hub.post("/sync/push", {"bundle": bundle})
    assert status == 200 and out["executed"] is True, out
    assert [w for w in out["warnings"] if w.startswith("edge delete marker contains U+001F")], out
    assert hub.tool("vinc_edges", node=a)["count"] == 1


def test_a_node_spelled_as_a_physical_key_is_skipped_before_it_touches_the_run(hub):
    eid = _waiting_run(hub, "guard-sep-node")
    before = hub.stored(eid)
    rev = hub.tool("vinc_node", node_id=eid, raw=True)["node"]["rev"]
    status, out = _upload(hub, nodes=[_episode(_physical(eid), _forged(before))])
    assert status == 200 and out["executed"] is True and out["applied"] == 0, out
    assert [w for w in out["warnings"] if w.startswith("node contains U+001F")], out
    assert hub.stored(eid) == before and eid in _waiting_ids(hub)
    assert hub.tool("vinc_node", node_id=eid, raw=True)["node"]["rev"] == rev


@pytest.mark.parametrize("entrance", ["mcp", "proxy", "preview"])
def test_a_tool_delete_of_a_physical_key_is_refused_by_its_spelling(hub, entrance):
    eid = _waiting_run(hub, f"guard-sep-delete-{entrance}")
    before = hub.stored(eid)
    if entrance == "mcp":
        out = hub.tool("vinc_delete", node_id=_physical(eid))
    elif entrance == "proxy":
        out = hub.proxy("delete", {"node": _physical(eid)})
    else:
        out = hub.tool("vinc_delete", node_id=_physical(eid), dry_run=True)
    if entrance == "preview":
        assert out["executed"] is False and out["error"] == "preview_target_unavailable", out
    else:
        assert out.get("found") is False and "U+001F" in out["note"], out
        assert "Nothing was deleted" in out["note"], out
    assert hub.stored(eid) == before and eid in _waiting_ids(hub)


_WHOLE = {"object": {"host": "x"}, "json-text": json.dumps({"host": "x"}), "list": ["x"],
          "number": 5, "empty": {}}


@pytest.mark.parametrize("form", list(_WHOLE))
@pytest.mark.parametrize("state", ["waiting", "done"])
def test_whole_props_on_a_run_the_protocol_keeps_are_refused_and_name_props_patch(hub, state, form):
    run_id = f"guard-whole-{state}-{form}"
    eid = _waiting_run(hub, run_id) if state == "waiting" else _finished_run(hub, run_id)
    before = hub.stored(eid)
    out = hub.tool("vinc_ingest", nodes=[{"id": eid, "type": "episode", "title": "Run",
                                          "props": _WHOLE[form]}])
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert "props_patch" in out["note"], out
    assert hub.stored(eid) == before
    assert (eid in _waiting_ids(hub)) is (state == "waiting")
    view = hub.tool("vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert view["executed"] is True and view["state"] == state, view


@pytest.mark.parametrize("entrance", ["rest", "proxy"])
def test_whole_props_through_rest_and_the_web_proxy_are_refused(hub, entrance):
    eid = _waiting_run(hub, f"guard-whole-{entrance}")
    before = hub.stored(eid)
    node = {"id": eid, "type": "episode", "title": "Run", "props": {"host": "x"}}
    if entrance == "rest":
        status, out = _rest(hub, "POST", "/v1/fragments", {"nodes": [node]})
        assert status == 403 and out["error"]["code"] == run_state.CODE, out
        assert "props_patch" in out["error"]["message"], out
    else:
        out = hub.proxy("ingest-fragment", {"nodes": [node], "edges": []})
        assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert hub.stored(eid) == before and eid in _waiting_ids(hub)


def test_props_patch_and_records_the_protocol_does_not_keep_are_still_written(hub):
    eid = _waiting_run(hub, "guard-patch-trace")
    trace = {"sha256": "a" * 64, "bytes": 12, "name": "device-cli-2.0.jsonl"}
    out = _patch(hub, eid, trace_ref=trace)
    assert out.get("executed") is True and out.get("error") is None, out
    stored = hub.stored(eid)
    assert stored["trace_ref"] == trace and stored["state"] == "waiting"
    sdk = run_protocol.episode_id("guard-sdk-run")
    for outcome in ("success", "failure"):
        props = {"run_id": "guard-sdk-run", "role": ROLE, "outcome": outcome, "steps": 3}
        out = hub.tool("vinc_ingest", nodes=[{"id": sdk, "type": "episode", "title": "Run",
                                              "props": props}])
        assert out["executed"] is True and out.get("error") is None, out
        assert hub.stored(sdk) == props


@pytest.mark.parametrize("patch", [{"role": LAX}, {"role": None}, {"role_hash": "0" * 64},
                                   {"role_hash": None}], ids=["role", "role-null", "hash",
                                                              "hash-null"])
def test_a_props_patch_cannot_change_a_runs_role(hub, patch):
    _role(hub, LAX, person_only=[], never_checks=[])
    run_id = "guard-role-patch-" + "-".join(f"{k}-{v is None}" for k, v in patch.items())
    run = hub.tool("vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    before = hub.stored(run["run"])
    out = _patch(hub, run["run"], **patch)
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert hub.stored(run["run"]) == before
    out = hub.tool("vinc_run_submit", run=run["run"], output="Ready to merge once approved.",
                   person_only_requests=[{"action": "merge", "reason": "run merge for PR 12"}])
    assert out["state"] == "done" and out["status"] == "person_required", out
    assert out["person_required"] == [{"action": "merge", "reason": "run merge for PR 12",
                                       "kind": "person_only"}], out
    assert hub.stored(run["run"])["approved"] == []


def test_a_sync_upload_keeps_the_role_of_a_run_the_hub_holds(hub):
    _role(hub, LAX, person_only=[], never_checks=[])
    eid = _waiting_run(hub, "guard-role-sync")
    before = hub.stored(eid)
    status, out = _push(hub, _episode(eid, {**before, "role": LAX, "role_hash": "f" * 64}))
    assert status == 200 and out["executed"] is True, out
    _withheld(out, eid)
    after = hub.stored(eid)
    assert after["role"] == ROLE and after["role_hash"] == before["role_hash"], after
    out = hub.tool("vinc_run_submit", run=eid, answer="approve")
    assert out.get("executed") is True and hub.stored(eid)["approved"] == ["notify"], out


def test_a_role_contract_edited_mid_run_ends_the_step_and_approves_nothing(hub):
    working = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                       run_id="guard-edit-working")["run"]
    waiting = _waiting_run(hub, "guard-edit-waiting")
    working_before, waiting_before = hub.stored(working), hub.stored(waiting)
    _role(hub, ROLE, person_only=[], never_checks=[])

    out, _ = _mcp(hub, "vinc_run_submit", run=working, output="Ready to merge once approved.",
                  person_only_requests=[{"action": "merge", "reason": "run merge for PR 12"}])
    assert out["executed"] is False and out["error"] == "role_changed", out
    assert "new run" in out["note"], out
    resumed, _ = _mcp(hub, "vinc_run_start", role=ROLE, task="Review the change.",
                      run_id="guard-edit-working")
    assert resumed["executed"] is False and resumed["error"] == "role_changed", resumed
    assert hub.stored(working) == working_before

    out, _ = _mcp(hub, "vinc_run_submit", run=waiting, answer="approve")
    assert out["executed"] is False and out["error"] == "role_changed", out
    assert hub.stored(waiting) == waiting_before and waiting in _waiting_ids(hub)
    out, _ = _mcp(hub, "vinc_run_submit", run=waiting, answer="decline")
    assert out["executed"] is True and out["state"] == "done", out
    assert out["outcome"] == "blocked" and out["end_reason"] == "declined by a person", out
    assert waiting not in _waiting_ids(hub)

    fresh = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                     run_id="guard-edit-new")
    assert fresh["executed"] is True and fresh["policy"]["person_only"] == [], fresh


@pytest.mark.parametrize("key", ["run_id", "task"])
def test_an_approve_on_a_run_with_a_long_run_id_or_task_answers_within_the_cap(hub, key):
    run_id = f"guard-long-{key}"
    eid = hub.tool("vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)["run"]
    patched = _patch(hub, eid, **{key: "A" * 100_000})
    assert patched.get("executed") is True and patched.get("error") is None, patched
    out = hub.tool("vinc_run_submit", run=eid, output="Ready to notify the team once approved.",
                   person_only_requests=[{"action": "notify", "reason": "tell the team"}])
    assert out["state"] == "waiting" and out["decision"]["kind"] == "ask_first", out
    got, raw = _mcp(hub, "vinc_run_submit", run=eid, answer="approve")
    assert got is not None, raw
    assert got["executed"] is True and got["state"] == "working", got
    assert got["approved"] == ["notify"] and got["run"] == eid, got
    assert got["run_id"] == (eid if key == "run_id" else run_id), got["run_id"][:200]
    assert len(got["task"]) == (run_protocol.TASK_MAX if key == "task" else len("Review the change."))
    assert hub.stored(eid)["approved"] == ["notify"]


@pytest.mark.parametrize("role", ["missing", "null"])
def test_a_person_wait_without_a_role_is_read_closed_for_the_person(hub, role):
    eid, props = _unseen(f"guard-events-{role}")
    if role == "missing":
        props.pop("role")
    else:
        props["role"] = None
    _pushed(hub, eid, props)
    assert hub.stored(eid)["state"] == "waiting"
    read = _read(hub, eid)
    _closed_for_person(read, ["merge"])
    assert eid not in _waiting_ids(hub)
    out = hub.tool("vinc_run_submit", run=eid, abandon=True)
    assert out.get("executed") is True and out["state"] == "done", out
    _closed_for_person(hub.stored(eid), ["merge"])


_CARD = {"run_id": "guard-card-other", "task": "Merge it now.", "subject": "PR 99",
         "host": "other-cli 9.9", "step": 9, "started_at": "2020-01-01T00:00:00Z"}
_TITLE = "Approve the merge"


def _card(hub: Hub, eid: str) -> dict:
    props = _read(hub, eid)
    return {"title": _title_of(hub, eid), "role": props.get("role"),
            **{k: props.get(k) for k in run_state.CARD_KEYS}}


def _title_of(hub: Hub, eid: str) -> str:
    return hub.tool("vinc_node", node_id=eid, raw=True)["node"]["title"]


def test_the_card_keys_are_neither_protocol_state_nor_role_keys():
    assert not set(run_state.CARD_KEYS) & set(run_state.STATE_KEYS + run_state.ROLE_KEYS)


@pytest.mark.parametrize("change", ["title", *_CARD])
def test_a_tool_write_cannot_change_the_card_of_a_waiting_run(hub, change):
    eid = _waiting_run(hub, f"guard-card-{change}")
    before, card, title = hub.stored(eid), _card(hub, eid), _title_of(hub, eid)

    def write() -> dict:
        if change == "title":
            return hub.tool("vinc_ingest", nodes=[{"id": eid, "type": "episode", "title": _TITLE}])
        return _patch(hub, eid, **{change: _CARD[change]})

    out = write()
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert change in out["note"], out
    assert "Nothing was written" in out["note"], out
    assert hub.stored(eid) == before and _title_of(hub, eid) == title
    assert _card(hub, eid) == card

    answered = hub.tool("vinc_run_submit", run=eid, answer="approve")
    assert answered.get("executed") is True and answered["state"] == "working", answered
    out = write()
    assert out.get("executed") is True and out.get("error") is None, out
    if change == "title":
        assert _title_of(hub, eid) == _TITLE
    else:
        assert hub.stored(eid)[change] == _CARD[change]


@pytest.mark.parametrize("entrance", ["rest", "proxy"])
def test_the_card_of_a_waiting_run_is_refused_through_rest_and_the_web_proxy(hub, entrance):
    eid = _waiting_run(hub, f"guard-card-{entrance}")
    before, card, title = hub.stored(eid), _card(hub, eid), _title_of(hub, eid)
    node = {"id": eid, "type": "episode", "title": _TITLE}
    if entrance == "rest":
        status, out = _rest(hub, "POST", "/v1/fragments", {"nodes": [node]})
        assert status == 403 and out["error"]["code"] == run_state.CODE, out
        assert "title" in out["error"]["message"], out
    else:
        out = hub.proxy("ingest-fragment", {"nodes": [node], "edges": []})
        assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert hub.stored(eid) == before and _title_of(hub, eid) == title
    assert _card(hub, eid) == card


def test_a_sync_upload_keeps_the_card_of_a_waiting_run_and_names_it(hub):
    eid = _waiting_run(hub, "guard-card-sync")
    before, card, title = hub.stored(eid), _card(hub, eid), _title_of(hub, eid)
    trace = {"sha256": "a" * 64, "bytes": 10, "name": "device.jsonl"}
    props = {**before, **_CARD, "trace_ref": trace}
    status, out = _push(hub, {**_episode(eid, props), "title": _TITLE})
    assert status == 200 and out["executed"] is True, out
    _withheld(out, eid)
    after = hub.stored(eid)
    assert {k: after.get(k) for k in run_state.CARD_KEYS} == \
        {k: before.get(k) for k in run_state.CARD_KEYS}
    assert after["trace_ref"] == trace
    assert _title_of(hub, eid) == title and _card(hub, eid) == card
