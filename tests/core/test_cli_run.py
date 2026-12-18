from __future__ import annotations

import pytest

from api import cli_tools
from types import SimpleNamespace


def args(runcmd, **kw):
    base = {"cmd": "run", "runcmd": runcmd, "owner": None}
    return SimpleNamespace(**{**base, **kw})


def test_ls_maps_cited_role_and_limit():
    name, data, guard = cli_tools.tool_request(
        args("ls", cited="record:x", role="agent-x", limit=5))
    assert (name, guard) == ("vinc_runs", None)
    assert data == {"cited": "record:x", "role": "agent-x", "limit": 5}
    assert cli_tools.tool_request(args("ls", cited=None, role=None, limit=None))[1] == {}


def test_show_asks_for_one_run():
    assert cli_tools.tool_request(args("show", run="r-1"))[:2] == ("vinc_runs", {"run": "r-1"})


def test_start_keeps_only_the_flags_that_were_given():
    name, data, _ = cli_tools.tool_request(
        args("start", role="agent-dev-core", task="Review it.", subject=None, run_id="r-1",
             host=None))
    assert name == "vinc_run_start"
    assert data == {"role": "agent-dev-core", "task": "Review it.", "run_id": "r-1"}
    _, named, _ = cli_tools.tool_request(
        args("start", role="agent-dev-core", task="Review it.", subject=None, run_id=None,
             host="grok-bot 1"))
    assert named["host"] == "grok-bot 1"


def test_submit_reads_the_output_file_and_parses_the_json_flags(tmp_path):
    out = tmp_path / "out.md"
    out.write_text("The change reads correctly.", encoding="utf-8")
    name, data, _ = cli_tools.tool_request(args(
        "submit", run="r-1", output=str(out), answer=None, abandon=False, cited=["record:x"],
        person_only_requests='[{"action":"merge","reason":"green"}]', usage='{"tool_calls":2}'))
    assert name == "vinc_run_submit"
    assert data == {"run": "r-1", "output": "The change reads correctly.", "cited_ids": ["record:x"],
                    "person_only_requests": [{"action": "merge", "reason": "green"}],
                    "usage": {"tool_calls": 2}}
    name, data, _ = cli_tools.tool_request(args(
        "submit", run="r-1", output=None, answer="approve", abandon=False, cited=None,
        person_only_requests=None, usage=None))
    assert data == {"run": "r-1", "answer": "approve"}
    name, data, _ = cli_tools.tool_request(args(
        "submit", run="r-1", output=None, answer=None, abandon=True, cited=None,
        person_only_requests=None, usage=None))
    assert data == {"run": "r-1", "abandon": True}


def test_a_bad_json_flag_is_a_usage_error():
    with pytest.raises(ValueError, match="--usage"):
        cli_tools.tool_request(args(
            "submit", run="r-1", output=None, answer="approve", abandon=False, cited=None,
            person_only_requests=None, usage="{nope"))


def test_start_and_submit_map_host_model_family_and_trace_flags(tmp_path):
    import hashlib
    import io
    import json
    from contextlib import redirect_stderr, redirect_stdout
    from api import cli, cli_gate, cli_parser

    parser = cli_parser.build_parser()
    parsed_start = parser.parse_args([
        "run", "start", "agent-dev-core", "--task", "Check.", "--model-family", "claude"])
    name, start_data, _ = cli_tools.tool_request(parsed_start)
    assert name == "vinc_run_start"
    assert start_data == {"role": "agent-dev-core", "task": "Check.", "model_family": "claude"}

    trace_file = tmp_path / "secret-dir" / "run.jsonl"
    trace_file.parent.mkdir()
    raw = b'{"event":"done"}\n'
    trace_file.write_bytes(raw)
    parsed_sub = parser.parse_args([
        "run", "submit", "r-1", "--abandon", "--host", "cli 1.0",
        "--model-family", "gpt", "--trace", str(trace_file)])
    name, sub_data, _ = cli_tools.tool_request(parsed_sub)
    assert name == "vinc_run_submit"
    assert sub_data["host"] == "cli 1.0"
    assert sub_data["model_family"] == "gpt"
    assert sub_data["trace_ref"] == {
        "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "name": "run.jsonl"}
    assert sub_data["trace_ref"] == cli_gate._trace_ref(str(trace_file))
    assert "secret-dir" not in json.dumps(sub_data)

    ref_json = json.dumps({"sha256": "e" * 64, "bytes": 10, "name": "out.jsonl",
                           "uri": "https://example.test/out.jsonl"})
    parsed_ref = parser.parse_args(["run", "submit", "r-1", "--abandon", "--trace-ref", ref_json])
    _, ref_data, _ = cli_tools.tool_request(parsed_ref)
    assert ref_data["trace_ref"] == json.loads(ref_json)

    with pytest.raises(cli_parser._UsageError, match="not allowed with argument --trace"):
        parser.parse_args(["run", "submit", "r-1", "--abandon",
                           "--trace", str(trace_file), "--trace-ref", ref_json])

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["run", "submit", "r-1", "--abandon", "--trace", str(tmp_path / "missing.jsonl")])
    assert code == 2 and out.getvalue() == "" and "--trace" in err.getvalue()

    for bad_ref in ("{bad", "[]", json.dumps({"sha256": "bad", "bytes": 1, "name": "a.jsonl"}),
                    json.dumps({"sha256": "e" * 64, "bytes": 1, "name": "dir/a.jsonl"})):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["run", "submit", "r-1", "--abandon", "--trace-ref", bad_ref])
        assert code == 2 and out.getvalue() == "" and "--trace-ref" in err.getvalue()
