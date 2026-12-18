from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from urllib.parse import parse_qs, urlsplit

import pytest

from api import cli, cli_tools
from api.cli_parser import build_parser


class _Reply:
    status = 200
    headers = {}

    def __init__(self, body):
        self._body = json.dumps(body).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _main(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, json.loads(out.getvalue() or err.getvalue())


def _account(monkeypatch, argv, *, key="vinc_ro_test"):
    seen = []

    def opener(request, **_kw):
        seen.append(request)
        return _Reply({"kind": "stub", "executed": True})

    monkeypatch.setenv("VINC_API_KEY", key)
    monkeypatch.setattr("api.remote_client.urlopen", opener)
    code, out = _main(["--target", "account", "--space", "team-x", "--json", *argv])
    return code, out, seen


def _local(monkeypatch, argv):
    seen = []

    def call(name, data, **_kw):
        seen.append((name, data))
        return {"kind": "stub", "executed": True}

    monkeypatch.setattr(cli_tools.toolcall, "call", call)
    code, out = _main(["--target", "local", "--json", *argv])
    return code, out, seen


def _request(argv):
    return cli_tools.tool_request(build_parser().parse_args(cli._expand_part(list(argv))))


CASES = [
    (("decide-paths", "vinc:api/cli.py", "--id", "vinc:api/x.py", "--member-limit", "3"),
     "vinc_decide_paths", {"paths": ["vinc:api/cli.py", "vinc:api/x.py"], "member_limit": 3},
     ("POST", "/v1/decide/paths")),
    (("events", "--role", "agent-maker", "--since", "0", "--kinds", "run.answered,role.lesson_added",
      "--limit", "5"),
     "vinc_events", {"role": "agent-maker", "since": "0", "kinds": ["run.answered", "role.lesson_added"],
                     "limit": 5},
     ("GET", "/v1/events")),
    (("runs", "--role", "agent-maker", "--cited", "record:r", "--flagged", "--limit", "4"),
     "vinc_runs", {"role": "agent-maker", "cited": "record:r", "flagged": True, "limit": 4},
     ("GET", "/v1/runs")),
    (("runs", "run-7"), "vinc_runs", {"run": "run-7"}, ("GET", "/v1/runs/run-7")),
    (("runs", "--run", "run-7"), "vinc_runs", {"run": "run-7"}, ("GET", "/v1/runs/run-7")),
    (("runs", "--id", "run-7"), "vinc_runs", {"run": "run-7"}, ("GET", "/v1/runs/run-7")),
    (("role", "list", "--limit", "2"), "vinc_role", {"limit": 2}, ("GET", "/v1/roles")),
    (("procedure",), "vinc_procedure", {}, ("GET", "/v1/procedures")),
    (("procedure", "--limit", "2"), "vinc_procedure", {"limit": 2}, ("GET", "/v1/procedures")),
    (("procedure", "build-a-package"), "vinc_procedure", {"procedure": "build-a-package"},
     ("GET", "/v1/procedures/build-a-package")),
    (("policy",), "vinc_policy", {}, ("GET", "/v1/policies")),
    (("policy", "list"), "vinc_policy", {}, ("GET", "/v1/policies")),
    (("policy", "route-work"), "vinc_policy", {"policy": "route-work"}, ("GET", "/v1/policies/route-work")),
]


@pytest.mark.parametrize("argv,tool,data,route", CASES)
def test_each_read_verb_maps_to_its_mcp_tool(argv, tool, data, route):
    assert _request(argv) == (tool, data, None)


@pytest.mark.parametrize("argv,tool,data,route", CASES)
def test_local_and_account_send_the_same_read(monkeypatch, argv, tool, data, route):
    code, out, local = _local(monkeypatch, argv)
    assert code == 0 and out["executed"] is True
    assert local == [(tool, data)]
    code, out, remote = _account(monkeypatch, argv)
    assert code == 0, out
    assert len(remote) == 1
    request = remote[0]
    parts = urlsplit(request.full_url)
    assert (request.get_method(), parts.path) == route
    query = parse_qs(parts.query)
    assert query.pop("space") == ["team-x"]
    assert request.get_header("Authorization") == "Bearer vinc_ro_test"
    sent = json.loads(request.data) if request.data else {k: v[0] for k, v in query.items()}
    expected = {k: v for k, v in data.items() if k not in {"run", "procedure", "policy"}}
    if request.get_method() == "GET":
        expected = {k: ",".join(v) if isinstance(v, list) else
                    ("true" if v is True else str(v)) for k, v in expected.items()}
    assert sent == expected


@pytest.mark.parametrize("argv,message", [
    (("decide-paths",), "repo:path"),
    (("runs", "a", "--run", "b"), "one run"),
    (("runs", "a", "--flagged"), "--flagged"),
])
def test_bad_reads_answer_one_error_envelope(monkeypatch, argv, message):
    for target in (_local, _account):
        code, out, seen = target(monkeypatch, argv)
        assert code == 2 and seen == []
        assert out["executed"] is False and out["kind"] == "error"
        assert out["error"]["code"] == "invalid_argument" and message in out["error"]["message"]


def test_unknown_event_kinds_are_refused_before_the_account_call(monkeypatch):
    code, out, seen = _account(monkeypatch, ["events", "--kinds", "nope"])
    assert code == 2 and seen == []
    assert out["error"]["code"] == "invalid_argument" and "kinds" in out["error"]["message"]


def test_events_tail_keeps_its_kind_flag_and_takes_kinds_too():
    name, data, _ = _request(["events", "tail", "--kind", "run.answered", "--kinds",
                              "run.answered,run.waiting"])
    assert name == "vinc_events" and data["kinds"] == ["run.answered", "run.waiting"]


def test_run_ls_takes_flagged():
    assert _request(["run", "ls", "--flagged"]) == ("vinc_runs", {"flagged": True}, None)


def test_ingest_rows_send_the_given_operation_id(monkeypatch, tmp_path):
    rows = tmp_path / "rows.csv"
    rows.write_text("name\nA\n", encoding="utf-8")
    spec = tmp_path / "map.json"
    spec.write_text(json.dumps({"id": "name"}), encoding="utf-8")
    op = "6f1c2f5e-3a51-4a59-9d55-0c6f8a1f0b11"
    argv = ["ingest", "--csv", str(rows), "--map", str(spec), "--operation-id", op]
    name, data, _ = _request(argv)
    assert name == "vinc_ingest_rows" and data["operation_id"] == op
    code, out, seen = _account(monkeypatch, argv, key="vinc_test")
    assert code == 0, out
    assert json.loads(seen[0].data)["operation_id"] == op
