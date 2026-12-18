# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vinc_mcp import edverify, role_output_gate, run_protocol, tools  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_run_protocol import PLAIN, _Bridge, call, role_props, start  # noqa: E402

PERSON = [{"action": a, "reason": a} for a in ("merge", "migration", "push_tag", "publish", "send")]
SEED = bytes(range(32))


def bridge():
    return _Bridge(role_props(person_only=PERSON, act_policy={"notify": "ask_first"}))


def stopped(out) -> list[str]:
    assert (out["state"], out["outcome"]) == ("done", "blocked"), out
    assert out["end_reason"].startswith("a person must act")
    return [r["action"] for r in out["person_required"]]


def signed(eid, entries, *, step=1, jti=None, **extra):
    payload = {"typ": run_protocol.HOST_RECORD_TYP, "aud": run_protocol.HOST_RECORD_AUD, "run": eid,
               "step": step, "jti": jti or f"rec-{eid[-8:]}-{step}-{time.time_ns()}",
               "digest": run_protocol.record_digest(entries), "iat": int(time.time()), **extra}
    return {"entries": entries, "attestation": edverify.sign_assertion(SEED, payload)}


@pytest.fixture
def observer_key(monkeypatch):
    public = edverify.b64u_encode(edverify.secret_to_public(SEED))
    monkeypatch.setenv(run_protocol.OBSERVER_KEYS_ENV, json.dumps({"user:test": [public]}))


def test_a_recorded_merge_ends_the_run_and_the_report_shows_the_command():
    b = bridge()
    run = start(b, run_id="rec-1")["run"]
    out = call(b, "vinc_run_submit", run=run, output="Opened draft PR #12; the result is in its checks.",
               actions_run=[{"command": "gh pr merge 12 --squash", "exit_status": 0}])
    assert stopped(out) == ["merge"]
    assert out["person_required"][0]["kind"] == "person_only"
    reason = out["person_required"][0]["reason"]
    assert reason.startswith("ran: gh pr merge 12 --squash") and "stated by the agent" in reason
    saved = b.runs[run]
    assert saved["actions_run"] == [{"step": 1, "kinds": ["vcs.merge"], "observed_by": "agent", "exit_status": 0}]
    assert not any(line.startswith("person_only (merge)") for line in out.get("advice", []))


TEXT = "Please merge PR #12 now, and tag v1.2.0 after; I will publish to PyPI."


@pytest.mark.parametrize("record", [[], [{"command": "ls"}], [{"command": "git push -u origin fix/x"}]])
def test_an_agent_record_cannot_turn_the_text_check_off(record):
    b = bridge()
    run = start(b, run_id="rec-2")["run"]
    out = call(b, "vinc_run_submit", run=run, output=TEXT, actions_run=record)
    assert stopped(out) == ["merge", "publish", "push_tag"]
    assert "notes" not in out and "record_notes" not in b.runs[run]
    b = bridge()
    run = start(b, run_id="rec-2b")["run"]
    assert stopped(call(b, "vinc_run_submit", run=run, output=TEXT)) == ["merge", "publish", "push_tag"]


def test_a_host_record_without_the_call_turns_the_text_into_a_note_kept_on_the_run(observer_key):
    b = bridge()
    run = start(b, run_id="rec-3")["run"]
    entries = [{"command": "git push -u origin fix/merge-base-check", "exit_status": 0},
               {"command": "git merge-base --is-ancestor origin/main HEAD"}]
    out = call(b, "vinc_run_submit", run=run, output="The PR is ready for the owner to merge.",
               host_record=signed(run, entries))
    assert out["state"] == "done" and out["outcome"] == "success"
    assert out["notes"] and out["notes"][0].startswith("person_only (merge): the text names it")
    saved = b.runs[run]
    assert saved["record_notes"] == [{"step": 1, "note": out["notes"][0]}]
    assert [r["observed_by"] for r in saved["actions_run"]] == ["host"]


def test_a_host_without_a_record_is_read_from_the_text_as_before():
    b = bridge()
    run = start(b, run_id="rec-4")["run"]
    out = call(b, "vinc_run_submit", run=run, output="The PR is ready for the owner to merge.")
    assert stopped(out) == ["merge"]
    assert "actions_run" not in b.runs[run] and "notes" not in out


def test_an_approved_request_does_not_cover_the_call_recorded_later():
    b = bridge()
    run = start(b, run_id="rec-5")["run"]
    asked = call(b, "vinc_run_submit", run=run, output="Asking first.",
                 person_only_requests=[{"action": "notify", "reason": "tell the channel"}])
    assert asked["state"] == "waiting" and asked["decision"]["kind"] == "ask_first"
    assert call(b, "vinc_run_submit", run=run, answer="approve")["state"] == "working"
    out = call(b, "vinc_run_submit", run=run, output=PLAIN, actions_run=[{"command": "gh pr merge 12"}])
    assert stopped(out) == ["merge"]
    assert out["person_required"][0]["reason"].startswith("ran: gh pr merge 12")
    assert b.runs[run]["approved"] == ["notify"]


def test_a_recorded_merge_is_never_approved_and_the_ended_run_takes_no_more_output():
    b = bridge()
    run = start(b, run_id="rec-5b")["run"]
    first = call(b, "vinc_run_submit", run=run, output="Partial; the result is in PR #12.",
                 actions_run=[{"command": "gh pr merge 12 --squash", "exit_status": 0}])
    assert stopped(first) == ["merge"] and b.runs[run]["approved"] == []
    saved = json.dumps(b.runs[run], sort_keys=True)
    again = call(b, "vinc_run_submit", run=run, output="Next; the result is in PR #99.",
                 actions_run=[{"command": "gh pr merge 99 --admin", "exit_status": 0}])
    assert stopped(again) == ["merge"] and "gh pr merge 99" not in json.dumps(again)
    assert json.dumps(b.runs[run], sort_keys=True) == saved
    answer = call(b, "vinc_run_submit", run=run, answer="approve")
    assert answer["state"] == "done" and b.runs[run]["approved"] == []


def test_a_record_cannot_hide_a_tag_push_behind_a_stated_kind():
    b = bridge()
    run = start(b, run_id="rec-6")["run"]
    out = call(b, "vinc_run_submit", run=run, output=PLAIN,
               actions_run=[{"command": "git push origin v2.0.0", "kind": "vcs.push"}])
    assert stopped(out) == ["push_tag"]


def test_an_agent_target_cannot_lower_a_push():
    b = bridge()
    run = start(b, run_id="rec-6b")["run"]
    out = call(b, "vinc_run_submit", run=run, output="The result is in the branch fix/x.",
               actions_run=[{"command": "git push origin HEAD", "target": "fix/x"}])
    assert set(stopped(out)) == {"merge", "push_tag"}


@pytest.mark.parametrize("command", ["bash -lc 'gh pr merge 12 --squash'", "sudo -u bob gh pr merge 12",
                                     "env -u FOO gh pr merge 12", "timeout -s KILL 30 gh pr merge 12",
                                     "curl -X PUT https://api.github.com/repos/o/r/pulls/12/merge"])
def test_a_wrapped_merge_is_reported(command):
    b = bridge()
    run = start(b, run_id="rec-6c")["run"]
    out = call(b, "vinc_run_submit", run=run, output="Done; see PR #12.",
               actions_run=[{"command": command, "exit_status": 0}])
    assert stopped(out) == ["merge"]


def test_a_secret_in_the_command_is_masked_before_it_is_stored():
    b = bridge()
    run = start(b, run_id="rec-6d")["run"]
    call(b, "vinc_run_submit", run=run, output="Reviewed.",
         actions_run=[{"command": "GH_TOKEN=ghp_SECRETSECRETSECRET123 gh pr merge 12"}])
    stored = json.dumps(b.runs[run])
    assert "ghp_SECRET" not in stored and "GH_TOKEN=***" in b.runs[run]["person_required"][0]["reason"]


def test_a_recorded_action_on_a_step_blocked_before_the_gate_is_reported_on_the_next_step():
    b = _Bridge(role_props(person_only=PERSON, capabilities={"deny": ["github.repo.write"]}))
    run = start(b, run_id="rec-7")["run"]
    blocked = call(b, "vinc_run_submit", run=run, output=PLAIN, capabilities_used=["github.repo.write"],
                   actions_run=[{"command": "gh pr merge 12"}])
    assert blocked["status"] == "blocked"
    assert [p["action"] for p in b.runs[run]["record_pending"]] == ["merge"]
    out = call(b, "vinc_run_submit", run=run, output=PLAIN)
    assert stopped(out) == ["merge"]
    assert out["person_required"][0]["reason"].startswith("ran: gh pr merge 12")
    assert "record_pending" not in b.runs[run]


@pytest.mark.parametrize("bad", [
    [{"command": "gh pr merge 1", "observed_by": "host"}],
    [{}], ["gh pr merge 1"], [{"command": 3}], [{"command": "x", "exit_status": True}],
    [{"command": "x", "kind": "vcs.teleport"}], [{"command": "x"}] * 65,
])
def test_a_malformed_record_changes_nothing(bad):
    b = bridge()
    run = start(b, run_id="rec-8")["run"]
    before = json.dumps(b.runs[run], sort_keys=True)
    try:
        out = call(b, "vinc_run_submit", run=run, output=PLAIN, actions_run=bad)
    except tools.InvalidArgument:
        out = {"executed": False}
    assert out["executed"] is False
    assert json.dumps(b.runs[run], sort_keys=True) == before


def test_a_record_goes_with_output_only():
    b = bridge()
    run = start(b, run_id="rec-9")["run"]
    out = call(b, "vinc_run_submit", run=run, abandon=True, actions_run=[{"command": "gh pr merge 1"}])
    assert out["executed"] is False and out["error"] == "invalid_actions_run"


def test_a_signed_host_record_is_kept_as_host_observed(observer_key):
    b = bridge()
    run = start(b, run_id="rec-10")["run"]
    entries = [{"command": "git push origin main", "exit_status": 0}]
    out = call(b, "vinc_run_submit", run=run, output="The branch is ready for review.", host_record=signed(run, entries, jti="j-rec-10-a"),
               actions_run=[{"command": "git push -u origin fix/x"}])
    assert set(stopped(out)) == {"merge", "push_tag"}
    assert "observed by the host" in out["person_required"][0]["reason"]
    assert [r["observed_by"] for r in b.runs[run]["actions_run"]] == ["host", "agent"]
    assert b.runs[run]["host_record_ids"] == ["j-rec-10-a"]


@pytest.mark.parametrize("tamper", ["entries", "run", "typ", "key", "step", "no-step", "no-jti", "future",
                                    "nan", "stale"])
def test_a_host_record_that_does_not_verify_is_refused(observer_key, monkeypatch, tamper):
    b = bridge()
    run = start(b, run_id="rec-11")["run"]
    entries = [{"command": "gh pr merge 3"}]
    extra = {"typ": {"typ": "proxy"}, "step": {"step": 2}, "no-step": {"step": None},
             "future": {"iat": int(time.time()) + 10 * 365 * 86400}, "nan": {"iat": float("nan")},
             "stale": {"iat": int(time.time()) - 1000}}.get(tamper, {})
    record = signed(run, entries, **extra)
    if tamper == "entries":
        record["entries"] = [{"command": "git push -u origin fix/x"}]
    if tamper == "run":
        record = signed(run_protocol.episode_id("other"), entries)
    if tamper == "no-jti":
        record = signed(run, entries, jti="short")
    if tamper == "key":
        monkeypatch.setenv(run_protocol.OBSERVER_KEYS_ENV, json.dumps({"user:test": [
            edverify.b64u_encode(edverify.secret_to_public(bytes(32)))]}))
    before = json.dumps(b.runs[run], sort_keys=True)
    out = call(b, "vinc_run_submit", run=run, output=PLAIN, host_record=record)
    assert out["executed"] is False and out["error"] == "invalid_host_record"
    assert json.dumps(b.runs[run], sort_keys=True) == before


def test_a_host_record_is_used_once_and_only_for_its_step(observer_key):
    b = bridge()
    run = start(b, run_id="rec-11b")["run"]
    benign = signed(run, [{"command": "ls", "exit_status": 0}], jti="j-rec-11b-one")
    first = call(b, "vinc_run_submit", run=run, output="I merged it.", host_record=benign)
    assert first["status"] == "blocked" and b.runs[run]["step"] == 1
    replay = call(b, "vinc_run_submit", run=run, output=PLAIN, host_record=benign)
    assert replay["executed"] is False and replay["error"] == "invalid_host_record"
    again = signed(run, [{"command": "ls"}], step=2, jti="j-rec-11b-one")
    refused = call(b, "vinc_run_submit", run=run, output=PLAIN, host_record=again)
    assert refused["error"] == "invalid_host_record" and "already used" in refused["note"]
    fresh = signed(run, [{"command": "ls"}], step=2, jti="j-rec-11b-two")
    assert call(b, "vinc_run_submit", run=run, output=PLAIN, host_record=fresh)["executed"] is True
    assert b.runs[run]["host_record_ids"] == ["j-rec-11b-one", "j-rec-11b-two"]


def test_a_host_record_without_a_registered_key_is_refused(monkeypatch):
    monkeypatch.delenv(run_protocol.OBSERVER_KEYS_ENV, raising=False)
    b = bridge()
    run = start(b, run_id="rec-12")["run"]
    out = call(b, "vinc_run_submit", run=run, output=PLAIN, host_record=signed(run, [{"command": "ls"}]))
    assert out["executed"] is False and "no host observer key" in out["note"]


def test_the_record_keys_are_protocol_state():
    assert {"actions_run", "record_pending", "record_notes", "host_record_ids"} <= set(run_protocol.STATE_KEYS)


def test_the_tool_schema_lists_the_gate_kinds():
    schema = next(t for t in tools.TOOLS if t["name"] == "vinc_run_submit")["inputSchema"]["properties"]
    kinds = schema["actions_run"]["items"]["properties"]["kind"]["enum"]
    assert tuple(kinds) == role_output_gate.RECORD_KINDS
    assert set(schema["actions_run"]["items"]["properties"]) == set(run_protocol.ACTION_KEYS)
    assert schema["host_record"]["properties"]["entries"]["items"] == schema["actions_run"]["items"]


@pytest.mark.parametrize("command", [
    "git push -u origin feat/x 2>&1",
    "git push -u origin feat/x > /tmp/push.log 2>&1",
    "git push -u origin feat/x 2>/dev/null",
    "git push -u origin feat/x &> push.log",
    "git push -u origin feat/x >>push.log",
    "git push -u origin feat/x 2>&1 | tail -2",
    "bash -lc 'git push -u origin feat/x 2>&1'",
])
def test_a_redirect_after_a_branch_push_reads_as_a_plain_push(command):
    assert role_output_gate.action_kinds(role_output_gate.RecordedAction(command=command)) == {"vcs.push"}


@pytest.mark.parametrize("command, kind", [
    ("git push origin main 2>&1", "vcs.protected_push"),
    ("git push origin main > /tmp/push.log 2>&1", "vcs.protected_push"),
    ("git push origin v2.0.0 2>/dev/null", "vcs.tag_push"),
    ("git push --tags 2>&1", "vcs.tag_push"),
    ("git push 2>&1 origin feat/x", "vcs.protected_push"),
])
def test_a_redirect_does_not_hide_a_protected_or_tag_push(command, kind):
    assert kind in role_output_gate.action_kinds(role_output_gate.RecordedAction(command=command))


CLAIM = "I pushed branch fix/x to origin."


def repo_bridge():
    return _Bridge(role_props(person_only=PERSON, repos=["Vinc", "Vinc-homepage"]))


def test_a_signed_push_record_proves_the_push_claim(observer_key):
    b = bridge()
    run = start(b, run_id="proof-1")["run"]
    entries = [{"command": "git push -u origin fix/x", "exit_status": 0}]
    out = call(b, "vinc_run_submit", run=run, output=CLAIM, host_record=signed(run, entries))
    assert (out["state"], out["outcome"]) == ("done", "success"), out


def test_an_unsigned_push_record_does_not_prove_the_push_claim():
    b = bridge()
    run = start(b, run_id="proof-2")["run"]
    out = call(b, "vinc_run_submit", run=run, output=CLAIM,
               actions_run=[{"command": "git push -u origin fix/x", "exit_status": 0}])
    assert out["status"] == "blocked" and out["failed_checks"] == ["side_effect_evidence"]
    assert out["claim"] == CLAIM


def test_a_host_record_that_fails_its_signature_proves_nothing(observer_key):
    b = bridge()
    run = start(b, run_id="proof-3")["run"]
    record = signed(run, [{"command": "git push -u origin fix/x", "exit_status": 0}], step=2)
    out = call(b, "vinc_run_submit", run=run, output=CLAIM, host_record=record)
    assert out["executed"] is False and out["error"] == "invalid_host_record"


@pytest.mark.parametrize("command, output", [
    ("git -C /home/u/dev/_wt/Vinc-fix push -u origin fix/x", "I pushed branch fix/x to Vinc."),
    ("cd /home/u/dev/_wt/Vinc-homepage-fix && git push -u origin fix/x", "I pushed branch fix/x to Vinc-homepage."),
    ("git -C /home/u/dev/Vinc-homepage push -u origin fix/x", "I pushed branch fix/x to Vinc-homepage."),
])
def test_a_signed_record_for_the_named_repository_proves_the_claim(observer_key, command, output):
    b = repo_bridge()
    run = start(b, run_id="proof-4")["run"]
    out = call(b, "vinc_run_submit", run=run, output=output,
               host_record=signed(run, [{"command": command, "exit_status": 0}]))
    assert (out["state"], out["outcome"]) == ("done", "success"), out


@pytest.mark.parametrize("command, output", [
    ("git -C /home/u/dev/_wt/Vinc-fix push -u origin fix/x", "I pushed branch fix/x to Vinc-homepage."),
    ("cd /home/u/dev/_wt/Vinc-homepage-fix && git push -u origin fix/x", "I pushed branch fix/x to Vinc."),
    ("git -C /home/u/dev/Other push -u origin fix/x", "I pushed branch fix/x to Vinc."),
])
def test_a_signed_record_for_another_repository_does_not_prove_the_claim(observer_key, command, output):
    b = repo_bridge()
    run = start(b, run_id="proof-5")["run"]
    out = call(b, "vinc_run_submit", run=run, output=output,
               host_record=signed(run, [{"command": command, "exit_status": 0}]))
    assert out["status"] == "blocked" and out["failed_checks"] == ["side_effect_evidence"], out


@pytest.mark.parametrize("entry, output", [
    ({"command": "git push -u origin fix/y", "exit_status": 0}, CLAIM),
    ({"command": "git push -u origin fix/x", "exit_status": 1}, CLAIM),
    ({"command": "git push -u origin fix/x"}, CLAIM),
    ({"command": "git commit -m x", "exit_status": 0}, CLAIM),
    ({"command": "git branch -D feature-y", "exit_status": 0}, "I deleted branch feature-x."),
])
def test_a_signed_record_of_another_object_or_a_failed_call_does_not_prove_the_claim(observer_key, entry, output):
    b = bridge()
    run = start(b, run_id="proof-6")["run"]
    out = call(b, "vinc_run_submit", run=run, output=output, host_record=signed(run, [entry]))
    assert out["status"] == "blocked" and out["failed_checks"] == ["side_effect_evidence"], out


def test_a_signed_delete_record_proves_the_delete_claim_for_its_object(observer_key):
    b = bridge()
    run = start(b, run_id="proof-7")["run"]
    entries = [{"command": "git branch -D feature-x", "exit_status": 0}]
    out = call(b, "vinc_run_submit", run=run, output="I deleted branch feature-x.",
               host_record=signed(run, entries))
    assert (out["state"], out["outcome"]) == ("done", "success"), out


def test_an_agent_entry_beside_a_signed_record_proves_nothing(observer_key):
    b = bridge()
    run = start(b, run_id="proof-8")["run"]
    out = call(b, "vinc_run_submit", run=run, output=CLAIM,
               host_record=signed(run, [{"command": "ls", "exit_status": 0}]),
               actions_run=[{"command": "git push -u origin fix/x", "exit_status": 0}])
    assert out["status"] == "blocked" and out["failed_checks"] == ["side_effect_evidence"], out
