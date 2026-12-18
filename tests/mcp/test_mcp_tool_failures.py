from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from vinc_mcp import tools, toolcall  # noqa: E402
from vinc_mcp.http_server import _owner_tag  # noqa: E402
from vinc_mcp.rpc import Dispatcher  # noqa: E402

SECRET = "sk-live-SECRETVALUE-4242"
OWNER = "user:owner-1"


def _call(monkeypatch, exc):
    def boom(*_a, **_k):
        raise exc
    monkeypatch.setattr(tools, "call", boom)
    return Dispatcher(None, hub=True).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "vinc_search", "arguments": {"query": SECRET}}},
        forced_owner=OWNER)


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "vinc.mcp.failure"
            and r.levelno == logging.WARNING]


def test_handler_key_error_is_a_tool_error_not_invalid_params(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="vinc.mcp.failure")
    r = _call(monkeypatch, KeyError("rows"))
    assert "error" not in r
    assert r["result"]["isError"] is True
    lines = _lines(caplog)
    assert len(lines) == 1
    line = lines[0]
    assert "tool=vinc_search" in line and "error=KeyError" in line
    assert f"owner={_owner_tag(OWNER)}" in line and "request_id=" in line
    assert all(SECRET not in m.getMessage() and SECRET not in (m.exc_text or "")
               for m in caplog.records)
    assert any(r.levelno == logging.DEBUG and "Traceback" not in r.getMessage()
               and "error=KeyError" in r.getMessage() for r in caplog.records)


def _no_secret(caplog):
    assert caplog.records
    for rec in caplog.records:
        assert SECRET not in rec.getMessage()
        assert SECRET not in repr(rec.args)
        assert SECRET not in (rec.exc_text or "")
        assert rec.exc_info is None


@pytest.mark.parametrize("exc", [ValueError(f"bad {SECRET}"), KeyError(SECRET)])
def test_debug_log_never_holds_the_exception_message(monkeypatch, caplog, exc):
    caplog.set_level(logging.DEBUG, logger="vinc.mcp.failure")
    try:
        raise RuntimeError(f"outer {SECRET}") from exc
    except RuntimeError:
        pass
    r = _call(monkeypatch, exc)
    assert "error" not in r and r["result"]["isError"] is True
    assert any(rec.levelno == logging.DEBUG for rec in caplog.records)
    _no_secret(caplog)


def test_sidecar_decode_error_is_labelled_like_rest(monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="vinc.mcp.failure")
    r = _call(monkeypatch, json.JSONDecodeError("x", "doc", 0))
    assert "error" not in r
    text = r["result"]["content"][0]["text"]
    assert text == f"upstream_unavailable: {toolcall.UNREADABLE_ANSWER}"
    assert "error=JSONDecodeError" in _lines(caplog)[0]


def test_argument_errors_still_answer_32602():
    r = Dispatcher(None, hub=True).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "vinc_nope", "arguments": {}}})
    assert r["error"]["code"] == -32602


@pytest.mark.parametrize("exc", [KeyError("rows"), ValueError("v")])
def test_execute_outcome_kind_is_error(monkeypatch, exc):
    monkeypatch.setattr(tools, "call", lambda *a, **k: (_ for _ in ()).throw(exc))
    out = toolcall.execute("vinc_search", {"query": "x"}, None)
    assert out.kind == "error" and out.error is exc
