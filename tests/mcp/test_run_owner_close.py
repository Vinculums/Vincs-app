# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from store import run_state  # noqa: E402
from vinc_mcp import run_protocol, tools  # noqa: E402
from test_run_state_entrances import OWNER, ROLE, _waiting_run, hub  # noqa: E402,F401
from test_run_record_guards import _rest, _role  # noqa: E402

REASON = "host session ended on 2026-11-14 without a final step"
CLOSE = {"abandon": True, "owner_close": True, "close_reason": REASON}


def _working(hub, run_id: str) -> str:
    run = hub.tool("vinc_run_start", role=ROLE, task="Review the change.", run_id=run_id)
    assert run["state"] == "working", run
    return run["run"]


def _closed(hub, eid: str, before: dict) -> dict:
    after = hub.stored(eid)
    assert after["state"] == "done" and after["outcome"] == "abandoned", after
    assert after["end_reason"] == run_protocol.CLOSED_BY_OWNER, after
    assert after["closed_by"] == OWNER and after["close_reason"] == REASON, after
    assert after["closed_at"], after
    assert after.get("approved") == before.get("approved"), after
    for key in ("answer", "answered_by", "answered_at", "answer_via", "answered_actions"):
        assert key not in after, (key, after)
    assert after["role"] == before["role"] and after["role_hash"] == before["role_hash"], after
    return after


def _points_to_owner_close(note: str) -> None:
    assert "owner_close" in note and "close_reason" in note and "--owner-close" in note, note


def test_a_working_run_whose_role_node_was_deleted_is_closed_by_the_owner(hub):
    eid = _working(hub, "owner-close-gone")
    gone = hub.tool("vinc_delete", node_id=ROLE)
    assert gone.get("executed") is True, gone
    before = hub.stored(eid)

    out = hub.tool("vinc_run_submit", run=eid, abandon=True)
    assert out["executed"] is False and out["error"] == "invalid_run_state", out
    _points_to_owner_close(out["note"])
    refused = hub.tool("vinc_delete", node_id=eid)
    assert refused["executed"] is False and refused["error"] == run_state.CODE, refused
    _points_to_owner_close(refused["note"])
    assert hub.stored(eid) == before

    out = hub.tool("vinc_run_submit", run=eid, **CLOSE)
    assert out["executed"] is True and out["state"] == "done", out
    assert out["outcome"] == "abandoned" and out["closed_by"] == OWNER, out
    _closed(hub, eid, before)
    role = tools.call("vinc_node", {"node_id": ROLE}, hub.bridge, forced_owner=OWNER)
    assert role.get("found") is False, role
    deleted = hub.tool("vinc_delete", node_id=eid)
    assert deleted.get("executed") is True, deleted


def test_a_working_run_whose_role_changed_is_closed_by_the_owner_over_rest(hub):
    eid = _working(hub, "owner-close-changed")
    _role(hub, ROLE, person_only=[], never_checks=[])
    before = hub.stored(eid)

    out = hub.tool("vinc_run_submit", run=eid, abandon=True)
    assert out["executed"] is False and out["error"] == "role_changed", out
    _points_to_owner_close(out["note"])
    assert hub.stored(eid) == before

    status, body = _rest(hub, "POST", f"/v1/runs/{eid}/steps", CLOSE)
    assert status == 200, (status, body)
    _closed(hub, eid, before)


def test_a_waiting_run_is_not_closed_by_the_owner(hub):
    eid = _waiting_run(hub, "owner-close-waiting")
    before = hub.stored(eid)
    out = hub.tool("vinc_run_submit", run=eid, **CLOSE)
    assert out["executed"] is False and out["error"] == "invalid_run_state", out
    assert hub.stored(eid) == before and eid in hub.waiting_ids()


def test_an_owner_close_needs_abandon_and_a_reason(hub):
    eid = _working(hub, "owner-close-args")
    before = hub.stored(eid)
    for args in ({"abandon": True, "owner_close": True},
                 {"abandon": True, "owner_close": True, "close_reason": "  "},
                 {"abandon": True, "close_reason": REASON},
                 {"output": "done", "owner_close": True, "close_reason": REASON}):
        out = hub.tool("vinc_run_submit", run=eid, **args)
        assert out["executed"] is False and out["error"] == "invalid_owner_close", (args, out)
    assert hub.stored(eid) == before


def test_the_closer_comes_from_the_credential_not_the_arguments(hub):
    eid = _working(hub, "owner-close-forged")
    out = tools.call("vinc_run_submit", {"run": eid, **CLOSE,
                                         "_caller": {"principal": "user:someone-else"}},
                     hub.bridge, forced_owner=OWNER)
    assert out["executed"] is True, out
    assert hub.stored(eid)["closed_by"] == OWNER


def test_a_team_space_needs_an_admin_to_close_as_owner():
    team = "team:t-1"
    for caller in (None, {"principal": "user:m-1", "role": "editor"}, {"principal": "user:m-1"}):
        who, refused = run_protocol._closer({"_caller": caller}, team)
        assert who == "" and refused, caller
    who, refused = run_protocol._closer({"_caller": {"principal": "user:m-1", "role": "admin"}},
                                        team)
    assert who == "user:m-1" and not refused


def test_the_close_record_cannot_be_written_by_a_tool(hub):
    eid = _working(hub, "owner-close-forge-record")
    hub.tool("vinc_run_submit", run=eid, **CLOSE)
    rev = hub.tool("vinc_node", node_id=eid, raw=True)["node"]["rev"]
    out = hub.tool("vinc_ingest", nodes=[{"id": eid, "type": "episode", "expected_rev": rev,
                                          "props_patch": {"closed_by": "user:someone-else"}}])
    assert out["executed"] is False and out["error"] == run_state.CODE, out
    assert hub.stored(eid)["closed_by"] == OWNER


def test_the_cli_sends_an_owner_close():
    from api import cli_parser, cli_tools
    parsed = cli_parser.build_parser().parse_args(
        ["run", "submit", "episode:run-x", "--abandon", "--owner-close", "--close-reason", REASON])
    assert cli_tools.tool_request(parsed) == ("vinc_run_submit", {"run": "episode:run-x", **CLOSE},
                                              "owner-close run episode:run-x")
