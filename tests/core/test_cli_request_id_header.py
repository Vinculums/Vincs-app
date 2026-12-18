from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPMessage
from urllib.error import HTTPError

import pytest

from api import cli, remote_client

OPERATION = "44444444-4444-4444-8444-444444444444"
HTML = b"<html><body>Bad Gateway</body></html>"
HUB = "req_from_vinc_header"
OLD = "req_from_x_header"
BODY = "req_from_body"


def _headers(**values) -> HTTPMessage:
    message = HTTPMessage()
    for name, value in values.items():
        message[name.replace("_", "-")] = value
    return message


class _Response:
    status = 200

    def __init__(self, raw: bytes, headers: HTTPMessage):
        self.raw = raw
        self.headers = headers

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
    for name in ("VINC_API_TIMEOUT", "VINC_SPACE", "VINC_FORMAT", "VINC_DEBUG"):
        monkeypatch.delenv(name, raising=False)
    remote_client.configure_timeout(None)
    yield
    remote_client.configure_timeout(None)


def _answer(monkeypatch, status: int, raw: bytes, headers: HTTPMessage):
    def receive(request, *, timeout):
        if status < 300:
            return _Response(raw, headers)
        raise HTTPError(request.full_url, status, "status", headers, io.BytesIO(raw))
    monkeypatch.setattr(remote_client, "urlopen", receive)


def _run(argv, fmt="json"):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--format", fmt, *argv])
    return code, out.getvalue(), err.getvalue()


def _envelope(request_id: str | None) -> bytes:
    error = {"code": "upstream_unavailable", "message": "server said no", "details": {}}
    if request_id is not None:
        error["request_id"] = request_id
    return json.dumps({"error": error}).encode("utf-8")


def _fragment(tmp_path) -> str:
    path = tmp_path / "fragment.json"
    path.write_text(json.dumps({"nodes": [{"id": "concept:request-id-probe", "type": "Concept",
                                           "label": "Request id probe"}], "edges": []}),
                    encoding="utf-8")
    return str(path)


READ = ["whoami"]


def _write(tmp_path):
    return ["ingest", "--file", _fragment(tmp_path), "--operation-id", OPERATION]


def _error(err: str) -> dict:
    return json.loads(err)["error"]


@pytest.mark.parametrize("raw", [b"", HTML])
def test_a_502_with_no_body_carries_the_hub_header_id(monkeypatch, raw):
    _answer(monkeypatch, 502, raw, _headers(Vinc_Request_Id=HUB))
    code, out, err = _run(READ)
    assert code == 5 and out == ""
    assert _error(err)["request_id"] == HUB


@pytest.mark.parametrize("raw", [b"", HTML])
def test_a_write_answered_502_with_no_body_carries_the_hub_header_id(monkeypatch, tmp_path, raw):
    _answer(monkeypatch, 502, raw, _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(_write(tmp_path))
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED
    error = _error(err)
    assert error["code"] == "outcome_unknown"
    assert error["request_id"] == HUB


def test_an_older_hub_header_is_the_fallback(monkeypatch):
    _answer(monkeypatch, 502, b"", _headers(X_Request_Id=OLD))
    code, _, err = _run(READ)
    assert code == 5
    assert _error(err)["request_id"] == OLD


def test_the_hub_header_wins_over_the_older_header(monkeypatch):
    _answer(monkeypatch, 502, b"", _headers(Vinc_Request_Id=HUB, X_Request_Id=OLD))
    _, _, err = _run(READ)
    assert _error(err)["request_id"] == HUB


@pytest.mark.parametrize("status", [404, 503])
def test_a_body_id_wins_over_the_header_id(monkeypatch, status):
    _answer(monkeypatch, status, _envelope(BODY), _headers(Vinc_Request_Id=HUB))
    _, _, err = _run(READ)
    assert _error(err)["request_id"] == BODY


def test_a_body_id_wins_over_the_header_id_on_a_write(monkeypatch, tmp_path):
    _answer(monkeypatch, 503, _envelope(BODY), _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(_write(tmp_path))
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED
    assert _error(err)["request_id"] == BODY


@pytest.mark.parametrize("body_id", [None, ""])
def test_an_envelope_without_an_id_takes_the_header_id(monkeypatch, body_id):
    _answer(monkeypatch, 404, _envelope(body_id), _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(READ)
    assert code == 1
    error = _error(err)
    assert error["message"] == "server said no"
    assert error["request_id"] == HUB


@pytest.mark.parametrize("status", [301, 307])
def test_a_redirect_carries_the_header_id(monkeypatch, status):
    _answer(monkeypatch, status, b"", _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(READ)
    assert code == 5
    assert _error(err)["request_id"] == HUB


@pytest.mark.parametrize("status", [504, 524])
def test_a_gateway_timeout_on_a_write_carries_the_header_id(monkeypatch, tmp_path, status):
    _answer(monkeypatch, status, b"", _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(_write(tmp_path))
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED
    assert _error(err)["request_id"] == HUB


def test_an_unreadable_success_body_carries_the_header_id(monkeypatch, tmp_path):
    _answer(monkeypatch, 200, b"not json", _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(READ)
    assert code == 5
    assert _error(err)["request_id"] == HUB
    code, _, err = _run(_write(tmp_path))
    assert code == remote_client.EXIT_MAY_HAVE_APPLIED
    assert _error(err)["request_id"] == HUB


def test_the_human_error_line_names_the_request_id(monkeypatch):
    _answer(monkeypatch, 502, b"", _headers(Vinc_Request_Id=HUB))
    code, out, err = _run(READ, fmt="human")
    assert code == 5 and out == ""
    assert err.startswith("vinc: ")
    assert len(err.splitlines()) == 1
    assert HUB in err


def test_the_human_error_line_has_no_id_when_none_was_sent(monkeypatch):
    _answer(monkeypatch, 502, b"", _headers())
    code, _, err = _run(READ, fmt="human")
    assert code == 5
    assert err == "vinc: HTTP 502\n"


def test_the_debug_trace_names_the_hub_header_id(monkeypatch):
    _answer(monkeypatch, 200, json.dumps({"kind": "whoami", "executed": True}).encode(),
            _headers(Vinc_Request_Id=HUB))
    code, _, err = _run(["--debug", *READ])
    assert code == 0
    assert f"-> 200 {HUB}" in err
