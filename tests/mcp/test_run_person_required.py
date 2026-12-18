# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vinc_mcp import proxy_ops, run_protocol, tools  # noqa: E402


def test_the_person_answer_path_is_gone():
    assert not hasattr(run_protocol, "person_answer")
    assert not hasattr(run_protocol, "PERSON_ANSWERS")
    assert "run-answer" not in proxy_ops._PROXY_OPS and "runs-waiting" not in proxy_ops._PROXY_OPS
    with pytest.raises(ValueError):
        proxy_ops.proxy_op(object(), "run-answer", {}, "user:a", actor="user:a")


def test_the_submit_tool_says_how_a_person_only_action_is_reported():
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_run_submit")
    for key in ("summary", "reference"):
        text = spec[key] if isinstance(spec.get(key), str) else str(spec[key])
        assert "person_required" in text and "Vinc app" not in text, key
    assert spec["inputSchema"]["properties"]["answer"]["enum"] == ["approve", "decline"]


class _Bridge:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append(path)
        return self.answers.pop(0) if self.answers else {"executed": True, "runs": []}


def test_the_startup_close_retries_until_the_sidecar_answers_and_then_stops():
    pauses = []
    bridge = _Bridge([{"executed": False, "error": "unreachable"},
                      {"executed": True, "runs": []}])
    thread = run_protocol.start_closing_person_waits(bridge, wait=pauses.append)
    thread.join(5)
    assert not thread.is_alive()
    assert bridge.calls == ["/runs/person-waits", "/runs/person-waits"]
    assert pauses == [run_protocol.CLOSE_RETRY_S]


def test_a_legacy_person_wait_reads_closed_and_approves_nothing():
    props = {"run_id": "old", "role": "concept:agent-x", "state": "waiting", "outcome": "waiting",
             "approved": [], "asks": 1,
             "pending": {"actions": ["merge"], "asked_at": "2026-11-01T00:00:00Z"}}
    read = run_protocol.as_read(props)
    assert read["state"] == "done" and read["outcome"] == "blocked"
    assert read["person_required"] == [{"action": "merge", "reason": "", "kind": "person_only"}]
    assert read["ended_at"] == "2026-11-01T00:00:00Z" and read["approved"] == []
    assert read["closed_note"] == run_protocol.CLOSED_NOTE
    asked = {**props, "pending": {**props["pending"], "kind": "ask_first",
                                  "expires_at": "2099-01-01T00:00:00Z"}}
    assert run_protocol.as_read(asked)["state"] == "waiting"


def test_the_startup_close_keeps_going_while_a_pass_leaves_waits_behind():
    pauses = []
    page = {"executed": True, "truncated": True,
            "runs": [{"owner": "user:a", "id": "episode:run-x-1"}]}
    bridge = _Bridge([page, {"executed": True, "runs": []}])
    thread = run_protocol.start_closing_person_waits(bridge, wait=pauses.append)
    thread.join(5)
    assert not thread.is_alive() and pauses == [run_protocol.CLOSE_RETRY_S]
    assert bridge.calls == ["/runs/person-waits", "/runs", "/runs/person-waits"]


def test_the_startup_close_log_names_failed_run_ids(capsys):
    import json as _json
    pauses = []
    props = {"run_id": "bad-1", "role": "concept:agent-x", "state": "waiting", "outcome": "waiting",
             "approved": [], "asks": 1,
             "pending": {"actions": ["merge"], "asked_at": "2026-11-01T00:00:00Z"}}
    page = {"executed": True, "truncated": False,
            "runs": [{"owner": "user:a", "id": "episode:run-bad-1"}]}
    bridge = _Bridge([
        page,
        {"executed": True, "runs": [{"id": "episode:run-bad-1", "props": props}]},
        {"executed": False, "error": "disk_full"},
        {"executed": True, "runs": []},
    ])
    thread = run_protocol.start_closing_person_waits(bridge, wait=pauses.append)
    thread.join(5)
    assert not thread.is_alive()
    lines = [_json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert any(row.get("failed_ids") == ["episode:run-bad-1"]
               and row.get("person_waits_failed") == 1 for row in lines), lines
