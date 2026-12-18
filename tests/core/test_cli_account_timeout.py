from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest

from api import cli, remote_client

SPACE = "11111111-1111-1111-1111-111111111111"
OPERATION = "22222222-2222-4222-8222-222222222222"


class _Response:
    def __init__(self, data: dict):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return json.dumps(self.data).encode("utf-8")


@pytest.fixture(autouse=True)
def _account(monkeypatch):
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_TARGET", "account")
    monkeypatch.delenv("VINC_API_TIMEOUT", raising=False)
    monkeypatch.delenv("VINC_SPACE", raising=False)
    monkeypatch.delenv("VINC_FORMAT", raising=False)
    remote_client.configure_timeout(None)
    yield
    remote_client.configure_timeout(None)


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def _sent_operation(request) -> str:
    if request.data:
        return json.loads(request.data).get("operation_id")
    return (parse_qs(urlsplit(request.full_url).query).get("operation_id") or [None])[0]


def _fragment(tmp_path) -> str:
    path = tmp_path / "fragment.json"
    path.write_text(json.dumps({"nodes": [{"id": "concept:timeout-probe", "type": "Concept",
                                           "label": "Timeout probe"}], "edges": []}),
                    encoding="utf-8")
    return str(path)


def _recording(monkeypatch, outcome):
    seen = []

    def receive(request, *, timeout):
        seen.append((request, timeout))
        if isinstance(outcome, BaseException):
            raise outcome
        if callable(outcome):
            raise outcome(request)
        return _Response(outcome)
    monkeypatch.setattr(remote_client, "urlopen", receive)
    return seen


@pytest.mark.parametrize(("argv", "env", "expected"), [
    ([], None, 30.0),
    ([], "45", 45.0),
    (["--timeout", "120"], None, 120.0),
    (["--timeout", "2.5"], "45", 2.5),
])
def test_timeout_comes_from_flag_then_environment_then_default(monkeypatch, argv, env, expected):
    if env is not None:
        monkeypatch.setenv("VINC_API_TIMEOUT", env)
    seen = _recording(monkeypatch, {"kind": "whoami", "executed": True})
    code, _, _ = _run([*argv, "--format", "json", "whoami"])
    assert code == 0
    assert seen[0][1] == expected


def test_timeout_flag_after_the_verb(monkeypatch):
    seen = _recording(monkeypatch, {"kind": "whoami", "executed": True})
    assert _run(["whoami", "--timeout", "90", "--format", "json"])[0] == 0
    assert seen[0][1] == 90.0


@pytest.mark.parametrize("value", ["0", "-1", "soon", "nan"])
def test_invalid_timeout_flag_is_a_usage_error(monkeypatch, value):
    seen = _recording(monkeypatch, {"kind": "whoami"})
    code, _, _ = _run(["--timeout", value, "--format", "json", "whoami"])
    assert code == 2 and seen == []


def test_invalid_timeout_environment_is_a_usage_error(monkeypatch):
    monkeypatch.setenv("VINC_API_TIMEOUT", "later")
    seen = _recording(monkeypatch, {"kind": "whoami"})
    code, _, err = _run(["--format", "json", "whoami"])
    assert code == 2 and seen == []
    assert "VINC_API_TIMEOUT" in json.loads(err)["error"]["message"]


def test_timed_out_write_may_have_applied_and_names_its_operation(monkeypatch, tmp_path):
    seen = _recording(monkeypatch, TimeoutError("timed out"))
    code, out, err = _run(["--space", SPACE, "--timeout", "5", "--format", "json",
                           "ingest", "--file", _fragment(tmp_path)])
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED == 7
    operation = _sent_operation(seen[0][0])
    assert str(UUID(operation)) == operation
    error = json.loads(err)["error"]
    assert error["code"] == "outcome_unknown"
    assert error["details"]["operation_id"] == operation
    command = f"vinc operation status {operation} --target account --space {SPACE}"
    assert error["details"]["next"] == command
    assert command in error["message"] and "may have applied" in error["message"]
    assert error["details"]["timeout_s"] == 5.0
    assert out == ""


def test_timed_out_write_keeps_the_given_operation_id_in_human_output(monkeypatch, tmp_path):
    seen = _recording(monkeypatch, TimeoutError("timed out"))
    code, _, err = _run(["--format", "human", "ingest", "--file", _fragment(tmp_path),
                         "--operation-id", OPERATION])
    assert code == 7
    assert _sent_operation(seen[0][0]) == OPERATION
    assert f"vinc operation status {OPERATION} --target account" in err
    assert "--space" not in err


def test_connection_lost_after_a_delete_was_sent_may_have_applied(monkeypatch):
    seen = _recording(monkeypatch, ConnectionResetError("reset"))
    code, _, err = _run(["--format", "json", "delete", "concept:x", "--yes"])
    assert code == 7
    operation = _sent_operation(seen[0][0])
    confirm_line, _, body = err.partition("\n")
    assert confirm_line.startswith("delete node concept:x | target: account (")
    assert json.loads(body)["error"]["details"]["operation_id"] == operation


def test_gateway_timeout_on_a_write_may_have_applied(monkeypatch, tmp_path):
    def gateway(request):
        return HTTPError(request.full_url, 504, "Gateway Timeout", {}, io.BytesIO(b"<html></html>"))
    seen = _recording(monkeypatch, gateway)
    code, _, err = _run(["--format", "json", "ingest", "--file", _fragment(tmp_path)])
    assert code == 7
    assert json.loads(err)["error"]["details"]["operation_id"] == _sent_operation(seen[0][0])


@pytest.mark.parametrize("failure", [
    URLError(TimeoutError("timed out")),
    URLError("offline"),
])
def test_a_write_that_was_not_answered_by_the_server_keeps_exit_five(monkeypatch, tmp_path, failure):
    _recording(monkeypatch, failure)
    code, _, err = _run(["--format", "json", "ingest", "--file", _fragment(tmp_path)])
    assert code == 5
    assert json.loads(err)["error"]["code"] == "upstream_unavailable"


def test_a_timed_out_read_is_a_failure(monkeypatch):
    seen = _recording(monkeypatch, TimeoutError("timed out"))
    code, _, err = _run(["--format", "json", "whoami"])
    assert code == 5 and _sent_operation(seen[0][0]) is None
    assert json.loads(err)["error"]["code"] == "upstream_unavailable"


def test_a_timed_out_preview_is_a_failure_without_an_operation(monkeypatch):
    seen = _recording(monkeypatch, TimeoutError("timed out"))
    code, _, _ = _run(["--format", "json", "delete", "concept:x", "--dry-run"])
    assert code == 5 and _sent_operation(seen[0][0]) is None


def test_a_successful_write_returns_the_operation_it_sent(monkeypatch, tmp_path):
    seen = _recording(monkeypatch, {"kind": "ingest", "executed": True})
    code, _, _ = _run(["--format", "json", "ingest", "--file", _fragment(tmp_path)])
    operation = _sent_operation(seen[0][0])
    assert code == 0 and str(UUID(operation)) == operation


def test_help_lists_the_may_have_applied_exit_code():
    code, out, _ = _run(["--help"])
    assert code == 0
    assert "exit codes:" in out and "7  account target: a write got no answer in time" in out
    assert "--timeout SECONDS" in out
