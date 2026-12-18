from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from api import cli, cli_target, cli_tools, remote_client


class _TtyIO(io.StringIO):
    def isatty(self) -> bool:
        return True


def _run_tty(argv: list[str], reply: str) -> tuple[int, str, str]:
    stdin = _TtyIO(reply)
    stdout = _TtyIO()
    stderr = _TtyIO()
    with patch("sys.stdin", stdin), redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli.main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def _run_pipe(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with patch("sys.stdin", io.StringIO("")), redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli.main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ("VINC_API_KEY", "VINC_REMOTE_MCP_TOKEN", "VINC_API_URL",
                "VINC_TARGET", "VINC_SPACE", "VINC_FORMAT", "MEMORY_DATA_DIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(cli_target, "read_local_config", lambda: {})


@pytest.mark.parametrize(("argv", "expected_subject"), [
    (["delete", "concept:x"], "delete node concept:x"),
    (["edge", "delete", "--from", "concept:a", "--to", "concept:b", "--type", "relates_to"],
     "delete edge concept:a -[relates_to]-> concept:b"),
    (["merge", "nodes", "concept:keep", "concept:drop"],
     "merge node concept:drop into concept:keep"),
    (["doc", "rm", "--id", "doc:notes"], "delete document doc:notes"),
    (["run", "submit", "episode:run-1", "--abandon", "--owner-close", "--close-reason", "host gone"],
     "owner-close run episode:run-1"),
    (["call", "vinc_community_share_withdraw", "--args", '{"shareId":"sh-1"}'],
     "withdraw agent share sh-1"),
    (["call", "vinc_community_pack_withdraw", "--args", '{"packId":"pk-1"}'],
     "withdraw pack pk-1"),
    (["call", "vinc_community_import_agent_replacing_role", "--args",
      '{"shareId":"sh-2","expectedTarget":{"id":"concept:agent-maker"}}'],
     "replace role concept:agent-maker with share sh-2"),
])
def test_local_tty_prompt_and_yes_stderr_match(monkeypatch, tmp_path, argv, expected_subject):
    db_path = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db_path)
    called = []
    monkeypatch.setattr(cli_tools.toolcall, "call",
                        lambda name, data, **_kw: (called.append((name, data)), {"executed": True})[1])
    expected_line = f"{expected_subject} | target: local ({db_path}) | space: Personal (personal)"

    code, out, err = _run_tty(["--target", "local", "--format", "json", *argv], "yes\n")
    assert code == 0
    assert json.loads(out) == {"executed": True}
    assert err == f"{expected_line}? Type yes to continue: "
    assert len(called) == 1

    called.clear()
    code, out, err = _run_pipe(["--target", "local", "--format", "json", *argv, "--yes"])
    assert code == 0
    assert json.loads(out) == {"executed": True}
    assert err == f"{expected_line}\n"
    assert len(called) == 1


def test_local_tty_decline_blocks_execution(monkeypatch, tmp_path):
    db_path = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db_path)
    monkeypatch.setattr(cli_tools.toolcall, "call",
                        lambda *_a, **_kw: pytest.fail("must not execute after decline"))
    code, out, err = _run_tty(["--target", "local", "delete", "concept:x"], "no\n")
    assert code == 2
    assert out == ""
    assert f"delete node concept:x | target: local ({db_path}) | space: Personal (personal)? Type yes to continue: " in err
    assert "confirmation required; pass --yes" in err


def test_account_personal_prompt_and_yes_stderr(monkeypatch):
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    seen = []

    def fake_call(name, data, *, space):
        seen.append((name, data, space))
        return {"executed": True, "deleted": "concept:x"}

    expected_line = "delete node concept:x | target: account (mcp.vincs.io) | space: Personal (personal)"
    with patch("api.cli_account.call", side_effect=fake_call):
        code, out, err = _run_tty(
            ["--target", "account", "--format", "json", "delete", "concept:x"], "yes\n")
        assert code == 0
        assert json.loads(out)["deleted"] == "concept:x"
        assert err == f"{expected_line}? Type yes to continue: "
        assert seen == [("vinc_delete", {"node_id": "concept:x"}, "personal")]

        seen.clear()
        code, out, err = _run_pipe(
            ["--target", "account", "--format", "json", "delete", "concept:x", "--yes"])
        assert code == 0
        assert json.loads(out)["deleted"] == "concept:x"
        assert err == f"{expected_line}\n"
        assert seen == [("vinc_delete", {"node_id": "concept:x"}, "personal")]


def test_account_team_space_shows_host_space_name_and_id(monkeypatch):
    team_id = "11111111-1111-1111-1111-111111111111"
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_API_URL", "https://custom.vincs.test")
    seen = []

    def fake_call(name, data, *, space):
        seen.append((name, data, space))
        if name == "vinc_whoami":
            return {"spaces": [{"id": "personal", "name": "Personal"},
                               {"id": team_id, "name": "Vinc Core"}]}
        return {"executed": True}

    expected_line = (f"merge node concept:old into concept:new "
                     f"| target: account (custom.vincs.test) | space: Vinc Core ({team_id})")
    with patch("api.cli_account.call", side_effect=fake_call):
        code, out, err = _run_tty(
            ["--target", "account", "--space", team_id, "--format", "json",
             "merge", "nodes", "concept:new", "concept:old"], "yes\n")
        assert code == 0
        assert json.loads(out) == {"executed": True}
        assert err == f"{expected_line}? Type yes to continue: "
        assert [c[0] for c in seen] == ["vinc_whoami", "vinc_merge_nodes"]
        assert seen[-1][2] == team_id

        seen.clear()
        code, out, err = _run_pipe(
            ["--target", "account", "--space", team_id, "--format", "json",
             "merge", "nodes", "concept:new", "concept:old", "--yes"])
        assert code == 0
        assert json.loads(out) == {"executed": True}
        assert err == f"{expected_line}\n"
        assert [c[0] for c in seen] == ["vinc_whoami", "vinc_merge_nodes"]


def test_account_team_space_falls_back_to_id_when_whoami_fails(monkeypatch):
    team_id = "22222222-2222-2222-2222-222222222222"
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")

    def fake_call(name, data, *, space):
        if name == "vinc_whoami":
            raise remote_client.RemoteFailure({"error": {"code": "upstream_unavailable"}}, 5)
        return {"executed": True}

    with patch("api.cli_account.call", side_effect=fake_call):
        code, out, err = _run_pipe(
            ["--target", "account", "--space", team_id, "--format", "json",
             "doc", "rm", "--id", "doc:1", "--yes"])
    assert code == 0
    assert json.loads(out) == {"executed": True}
    assert err == f"delete document doc:1 | target: account (mcp.vincs.io) | space: {team_id}\n"


def test_account_pipe_without_yes_makes_no_http_call(monkeypatch):
    team_id = "33333333-3333-3333-3333-333333333333"
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setattr(remote_client, "urlopen",
                        lambda *_a, **_kw: pytest.fail("unexpected HTTP request"))
    code, out, err = _run_pipe(
        ["--target", "account", "--space", team_id, "delete", "concept:x"])
    assert code == 2
    assert out == ""
    assert "confirmation required; pass --yes" in err


def test_tokens_import_retire_missing_requires_confirmation_except_dry_run(monkeypatch, tmp_path):
    resolver = tmp_path / "resolver.json"
    resolver.write_text("{}", encoding="utf-8")
    db_path = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db_path)
    called = []
    monkeypatch.setattr(cli_tools.toolcall, "call",
                        lambda name, data, **_kw: (called.append((name, data)), {"executed": True})[1])

    code, out, err = _run_pipe(
        ["--target", "local", "--format", "json", "topic", "import",
         "--dtcg", str(resolver), "--topic", "vinc/design", "--update", "--retire-missing"])
    assert code == 2
    assert out == ""
    assert "confirmation required; pass --yes" in err
    assert called == []

    code, out, err = _run_pipe(
        ["--target", "local", "--format", "json", "topic", "import",
         "--dtcg", str(resolver), "--topic", "vinc/design", "--update", "--retire-missing", "--dry-run"])
    assert code == 0
    assert err == ""
    assert len(called) == 1

    called.clear()
    code, out, err = _run_pipe(
        ["--target", "local", "--format", "json", "topic", "import",
         "--dtcg", str(resolver), "--topic", "vinc/design", "--update", "--retire-missing", "--yes"])
    assert code == 0
    assert err == (f"retire missing tokens in vinc/design | target: local ({db_path}) "
                   "| space: Personal (personal)\n")
    assert len(called) == 1


def test_non_destructive_editor_tools_do_not_require_confirmation():
    cases = [
        SimpleNamespace(cmd="merge", mergecmd="reject", owner=None, a="concept:a", b="concept:b",
                        undo=False, note="distinct"),
        SimpleNamespace(cmd="merge", mergecmd="reject", owner=None, a="concept:a", b="concept:b",
                        undo=True, note=""),
        SimpleNamespace(cmd="doc", doccmd="extract", owner=None, id="doc:1", apply=True),
        SimpleNamespace(cmd="run", runcmd="submit", owner=None, run="r-1", output=None,
                        answer=None, abandon=True, owner_close=False, close_reason=None,
                        cited=None, person_only_requests=None, usage=None, verdict=None,
                        verdict_note=None, host=None, model_family=None, trace=None, trace_ref=None),
        SimpleNamespace(cmd="call", tool="vinc_tokens_import", args='{"topic":"t","update":true}',
                        args_file=None),
        SimpleNamespace(cmd="call", tool="vinc_doc_extract", args='{"doc_id":"d","apply":true}',
                        args_file=None),
        SimpleNamespace(cmd="call", tool="vinc_merge_reject", args='{"a":"x","b":"y","undo":true}',
                        args_file=None),
        SimpleNamespace(cmd="call", tool="vinc_community_import_agent", args="{}", args_file=None),
    ]
    for args in cases:
        _, _, destructive = cli_tools.tool_request(args)
        assert destructive is None
