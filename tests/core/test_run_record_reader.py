# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import run_state  # noqa: E402
from vinc_mcp import run_protocol  # noqa: E402

NOW = datetime.datetime(2026, 11, 13, 12, 0, 0, tzinfo=datetime.timezone.utc)
STAMP = "2026-11-13T12:00:00Z"
LIMIT = "2026-11-14T00:00:00Z"
WAITING = {"run_id": "r", "role": "concept:agent-maker", "outcome": "waiting", "state": "waiting",
           "step": 2, "asks": 1, "pending": {"actions": ["merge"], "checks": [], "question": "Q",
                                            "asked_at": STAMP, "kind": "person_only"}}

_ODD = [None, True, False, -3, 2.5, float("inf"), float("nan"), "x", "", "  ", "²", "9" * 5000,
        [], {}, [1, "a"], {"a": 1}]


@pytest.mark.parametrize("value", _ODD, ids=repr)
def test_count_reads_any_value_as_a_non_negative_int(value):
    n = run_state.count(value)
    assert isinstance(n, int) and not isinstance(n, bool) and n >= 0


@pytest.mark.parametrize("value,expected", [(3, 3), (3.0, 3), ("4", 4), (" 5 ", 5), ("x", 0),
                                            (-1, 0), (True, 0), (None, 0)])
def test_count_keeps_readable_numbers(value, expected):
    assert run_state.count(value) == expected


@pytest.mark.parametrize("field", ["step", "asks", "pending", "checks", "actions", "requests",
                                   "question", "cited_ids", "capability_flags",
                                   "capabilities_used", "used", "approved",
                                   "answered_actions"])
@pytest.mark.parametrize("value", _ODD, ids=repr)
def test_every_reader_takes_any_value_of_a_run_field(field, value):
    props = json.loads(json.dumps(WAITING))
    if field in ("checks", "actions", "requests", "question"):
        props["pending"][field] = value
    else:
        props[field] = value
    copy = repr(props)
    read = run_state.readable(props)
    assert repr(props) == copy
    assert isinstance(read["pending"], dict) and read["asks"] >= 1
    assert isinstance(read["step"], int)
    view = run_protocol.decision(read["pending"])
    assert view["question"] and isinstance(view["checks"], list)
    run_protocol.decision(props["pending"] if isinstance(props.get("pending"), dict) else {})


def test_readable_leaves_a_well_formed_run_as_it_is():
    assert run_state.readable(WAITING) == WAITING
    done = {**WAITING, "state": "done", "outcome": "success"}
    done.pop("pending")
    done.pop("asks")
    assert run_state.readable(done) == done


def test_a_waiting_run_reads_with_a_pending_and_a_question_number():
    read = run_state.readable({**WAITING, "asks": "x", "pending": 5})
    assert read["pending"] == {} and read["asks"] == 1
    assert run_state.readable({"state": "working", "pending": 5})["pending"] == 5


@pytest.mark.parametrize("sent", ["2999-01-01T00:00:00Z", "never", "", None, 7])
def test_an_untrusted_question_expires_within_the_protocol_limit(sent):
    pending = {**WAITING["pending"]}
    if sent is not None:
        pending["expires_at"] = sent
    kept = run_state.questions_only({**WAITING, "pending": pending}, now=NOW)
    assert kept["pending"]["expires_at"] == LIMIT
    assert kept["pending"]["asked_at"] == STAMP


def test_an_untrusted_question_keeps_an_earlier_expiry_and_cuts_a_future_ask():
    pending = {**WAITING["pending"], "expires_at": "2026-11-13T12:30:00Z",
               "asked_at": "2999-01-01T00:00:00Z"}
    kept = run_state.questions_only({**WAITING, "pending": pending}, now=NOW)
    assert kept["pending"]["expires_at"] == "2026-11-13T12:30:00Z"
    assert kept["pending"]["asked_at"] == STAMP


def test_the_limit_is_the_protocol_limit():
    assert run_protocol.EXPIRES_MAX_S == run_state.EXPIRES_MAX_S == 43200


def test_a_trusted_pull_takes_the_question_as_it_is():
    pending = {**WAITING["pending"], "expires_at": "2999-01-01T00:00:00Z",
               "asked_at": "2999-01-01T00:00:00Z"}
    props, differed = run_state.keep_own({**WAITING, "pending": pending}, None, trusted=True)
    assert props["pending"] == pending and differed is False


@pytest.mark.parametrize("pending", ["absent", None, 5, "merge", ["merge"]])
def test_an_untrusted_waiting_run_without_a_pending_dict_waits_for_a_person_on_nothing(pending):
    props = {**WAITING}
    if pending == "absent":
        props.pop("pending")
    else:
        props["pending"] = pending
    kept = run_state.questions_only(props, now=NOW)
    assert kept["state"] == "waiting" and kept["approved"] == []
    assert kept["pending"] == {"actions": [], "kind": "person_only", "requests": [],
                               "asked_at": STAMP, "expires_at": LIMIT}


def test_an_untrusted_working_run_without_a_pending_stays_without_one():
    kept = run_state.questions_only({**WAITING, "state": "working", "pending": 5}, now=NOW)
    assert "pending" not in kept


def test_a_pending_without_a_question_gets_one_from_its_actions_and_checks():
    assert run_protocol.decision({"actions": ["merge"], "checks": ["x"]})["question"] == \
        "A person decides before the role goes on: merge."
    assert run_protocol.decision({"actions": [], "checks": ["person_only"]})["question"] == \
        "A gate asks a person to decide: person_only."
    policy = {"person_only": [{"action": "merge", "reason": "merge"}]}
    assert run_protocol.decision({"actions": ["merge"]}, policy)["question"] == \
        "A person decides before the role goes on: merge (merge)."


def test_a_pending_with_neither_actions_nor_checks_says_so():
    question = run_protocol.decision({})["question"]
    assert question == run_protocol.NO_QUESTION


def test_a_stored_question_is_kept():
    assert run_protocol.decision({"actions": ["merge"], "question": "Q"})["question"] == "Q"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf"), "3", True, None,
                                   [1], {"a": 1}], ids=repr)
def test_usage_keeps_only_finite_numbers(value):
    props = {**WAITING, "used": {"tool_calls": value, "tokens_in": 7, "cost_usd": 0.5,
                                 "tokens_out": 10 ** 40}}
    read = run_state.readable(props)
    assert read["used"] == {"tokens_in": 7, "cost_usd": 0.5, "tokens_out": 10 ** 40}
    assert run_state.number(value) is None


def test_capability_flags_keep_entries_whose_id_and_flag_are_text():
    flags = [{"id": "github.pr.merge", "flag": "denied", "step": 1}, {"id": ["x"], "flag": "denied"},
             {"id": "a", "flag": {"b": 2}}, {"id": {"a": 1}}, "x", 5]
    read = run_state.readable({**WAITING, "capability_flags": flags})
    assert read["capability_flags"] == [{"id": "github.pr.merge", "flag": "denied", "step": 1}]
    assert len({(f["id"], f["flag"]) for f in read["capability_flags"]}) == 1


def test_the_prop_names_cover_every_key_the_reader_rewrites():
    odd = {k: "x" for k in run_state.PROPS}
    odd["state"] = "waiting"
    read = run_state.readable(odd)
    rewritten = {k for k in read if read[k] != odd.get(k)}
    assert rewritten <= set(run_state.PROPS), rewritten


def test_model_family_and_trace_ref_are_validated_in_readable(tmp_path):
    assert {"model_family", "trace_ref"} <= set(run_state.PROPS)
    valid_trace = {"sha256": "a" * 64, "bytes": 42, "name": "run-1.jsonl",
                   "uri": "https://example.test/run-1.jsonl"}
    read = run_state.readable({**WAITING, "model_family": "  claude\n", "trace_ref": valid_trace})
    assert read["model_family"] == "claude"
    assert read["trace_ref"] == valid_trace

    for bad_mf in (123, True, ["claude"], "   ", ""):
        assert "model_family" not in run_state.readable({**WAITING, "model_family": bad_mf})

    for bad_trace in (
        "trace:device",
        123,
        [],
        {"sha256": "A" * 64, "bytes": 1, "name": "a.jsonl"},
        {"sha256": "abc", "bytes": 1, "name": "a.jsonl"},
        {"sha256": "a" * 64, "bytes": True, "name": "a.jsonl"},
        {"sha256": "a" * 64, "bytes": -1, "name": "a.jsonl"},
        {"sha256": "a" * 64, "bytes": 1, "name": "dir/a.jsonl"},
        {"sha256": "a" * 64, "bytes": 1, "name": "dir\\a.jsonl"},
        {"sha256": "a" * 64, "bytes": 1, "name": ".."},
        {"sha256": "a" * 64, "bytes": 1, "name": "."},
        {"sha256": "a" * 64, "bytes": 1, "name": ""},
        {"sha256": "a" * 64, "bytes": 1, "name": "a.jsonl", "extra": 1},
        {"sha256": "a" * 64, "bytes": 1, "name": "a.jsonl", "uri": ""},
        {"sha256": "a" * 64, "bytes": 1, "name": "a.jsonl", "uri": 99},
    ):
        assert "trace_ref" not in run_state.readable({**WAITING, "trace_ref": bad_trace}), bad_trace

    trace_file = tmp_path / "nested" / "trace.jsonl"
    trace_file.parent.mkdir()
    trace_file.write_bytes(b'{"step":1}\n')
    ref = run_state.file_trace_ref(str(trace_file))
    assert ref == {"sha256": run_state.file_trace_ref(trace_file)["sha256"],
                   "bytes": 11, "name": "trace.jsonl"}
    assert "nested" not in json.dumps(ref)
    with pytest.raises(OSError):
        run_state.file_trace_ref(str(tmp_path / "missing.jsonl"))
