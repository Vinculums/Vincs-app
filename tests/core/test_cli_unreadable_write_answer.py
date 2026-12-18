from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from urllib.error import HTTPError

import pytest

from api import cli, remote_client

OPERATION = "33333333-3333-4333-8333-333333333333"
HTML = b"<html><body>Bad Gateway</body></html>"


class _Response:
    status = 200

    def __init__(self, raw: bytes):
        self.raw = raw
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        return self.raw


@pytest.fixture(autouse=True)
def _account(monkeypatch):
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_TARGET", "account")
    for name in ("VINC_API_TIMEOUT", "VINC_SPACE", "VINC_FORMAT"):
        monkeypatch.delenv(name, raising=False)
    remote_client.configure_timeout(None)
    yield
    remote_client.configure_timeout(None)


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


def _envelope(code: str, details: dict | None = None) -> bytes:
    return json.dumps({"error": {"code": code, "message": "server said no", "request_id": "req_abc",
                                 "details": details or {}}}).encode("utf-8")


def _answer(monkeypatch, status: int, raw: bytes):
    seen = []

    def receive(request, *, timeout):
        seen.append(request)
        if status < 300:
            return _Response(raw)
        raise HTTPError(request.full_url, status, "status", {}, io.BytesIO(raw))
    monkeypatch.setattr(remote_client, "urlopen", receive)
    return seen


def _fragment(tmp_path) -> str:
    path = tmp_path / "fragment.json"
    path.write_text(json.dumps({"nodes": [{"id": "concept:unreadable-probe", "type": "Concept",
                                           "label": "Unreadable probe"}], "edges": []}),
                    encoding="utf-8")
    return str(path)


def _write(tmp_path):
    return ["--format", "json", "ingest", "--file", _fragment(tmp_path), "--operation-id", OPERATION]


READ = ["--format", "json", "whoami"]


def _may_have_applied(err: str) -> dict:
    error = json.loads(err)["error"]
    assert error["code"] == "outcome_unknown"
    assert error["details"]["operation_id"] == OPERATION
    assert error["details"]["next"] == f"vinc operation status {OPERATION} --target account"
    assert "may have applied" in error["message"]
    return error


@pytest.mark.parametrize("raw", [b"not json", b"\xff\xfe", b""])
def test_a_write_with_an_unreadable_success_body_may_have_applied(monkeypatch, tmp_path, raw):
    _answer(monkeypatch, 200, raw)
    code, out, err = _run(_write(tmp_path))
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED == 7
    assert _may_have_applied(err)["details"]["http_status"] == 200
    assert out == ""


@pytest.mark.parametrize("status", [500, 502, 503, 520])
@pytest.mark.parametrize("raw", [HTML, b"{}", _envelope("upstream_unavailable"),
                                 _envelope("internal", {"tool_ran": True, "writes": True}),
                                 _envelope("upstream_unavailable", {"retryable": True})])
def test_a_write_with_a_server_error_may_have_applied(monkeypatch, tmp_path, status, raw):
    _answer(monkeypatch, status, raw)
    code, _, err = _run(_write(tmp_path))
    assert code == 7
    error = _may_have_applied(err)
    assert error["details"]["http_status"] == status
    assert f"HTTP {status}" in error["message"]


def test_a_server_error_keeps_the_hub_request_id(monkeypatch, tmp_path):
    _answer(monkeypatch, 503, _envelope("upstream_unavailable"))
    code, _, err = _run(_write(tmp_path))
    assert code == 7
    assert json.loads(err)["error"]["request_id"] == "req_abc"


@pytest.mark.parametrize("status", [500, 502, 503])
def test_a_write_the_server_says_did_not_apply_keeps_exit_five(monkeypatch, tmp_path, status):
    _answer(monkeypatch, status, _envelope("upstream_unavailable", {"write_may_have_applied": False}))
    code, _, err = _run(_write(tmp_path))
    assert code == 5
    error = json.loads(err)["error"]
    assert error["code"] == "upstream_unavailable"
    assert error["details"]["write_may_have_applied"] is False


@pytest.mark.parametrize(("status", "expected"), [
    (400, 1), (401, 4), (403, 1), (404, 1), (409, 1), (413, 1), (429, 6)])
def test_a_write_refused_with_a_client_error_keeps_its_code(monkeypatch, tmp_path, status, expected):
    _answer(monkeypatch, status, _envelope("invalid_argument"))
    assert _run(_write(tmp_path))[0] == expected


def test_a_write_redirect_keeps_exit_five(monkeypatch, tmp_path):
    _answer(monkeypatch, 302, b"")
    assert _run(_write(tmp_path))[0] == 5


def test_a_preview_without_an_operation_keeps_exit_five(monkeypatch):
    _answer(monkeypatch, 503, HTML)
    code, _, err = _run(["--format", "json", "delete", "concept:x", "--dry-run"])
    assert code == 5
    assert json.loads(err)["error"]["code"] == "upstream_unavailable"


@pytest.mark.parametrize("raw", [b"not json", b"\xff\xfe", b""])
def test_a_read_with_an_unreadable_success_body_keeps_exit_five(monkeypatch, raw):
    _answer(monkeypatch, 200, raw)
    code, _, err = _run(READ)
    assert code == 5
    assert json.loads(err)["error"]["code"] == "upstream_unavailable"


@pytest.mark.parametrize("status", [500, 502, 503, 504, 520, 524])
@pytest.mark.parametrize("raw", [HTML, _envelope("upstream_unavailable")])
def test_a_read_with_a_server_error_keeps_exit_five(monkeypatch, status, raw):
    _answer(monkeypatch, status, raw)
    code, _, err = _run(READ)
    assert code == 5
    assert json.loads(err)["error"]["code"] != "outcome_unknown"


@pytest.mark.parametrize(("status", "expected"), [
    (302, 5), (400, 1), (401, 4), (403, 1), (404, 1), (429, 6)])
def test_a_read_with_a_redirect_or_client_error_keeps_its_code(monkeypatch, status, expected):
    _answer(monkeypatch, status, _envelope("invalid_argument"))
    assert _run(READ)[0] == expected


def test_help_says_a_server_error_on_a_write_may_have_applied():
    code, out, _ = _run(["--help"])
    assert code == 0
    text = " ".join(out.split())
    assert "; the write did not apply" not in text
    assert "a write got no answer in time, an unreadable answer or a server error (HTTP 5xx), " \
        "and may have applied" in text
    assert "the API says the write was not applied" in text
