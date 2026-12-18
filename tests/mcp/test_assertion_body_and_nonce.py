# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp.http_server import MCPHTTPApp   # noqa: E402


def _bh(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


class _App(MCPHTTPApp):
    def __init__(self):
        self._seen_jti = {}


def test_matching_body_passes():
    raw = b'{"query":"mine"}'
    assert MCPHTTPApp._body_matches({"bh": _bh(raw)}, raw)


def test_a_swapped_body_is_refused():
    signed = b'{"query":"mine"}'
    replayed = b'{"query":"everything"}'
    assert MCPHTTPApp._body_matches({"bh": _bh(signed)}, replayed) is False


def test_absent_digest_is_now_refused():
    assert MCPHTTPApp._body_matches({}, b'{"anything":1}') is False


def test_empty_body_is_hashed_not_skipped():
    assert MCPHTTPApp._body_matches({"bh": _bh(b"")}, b"")
    assert MCPHTTPApp._body_matches({"bh": _bh(b"")}, b"{}") is False


def test_an_assertion_is_usable_once():
    app = _App()
    p = {"jti": "abc-123"}
    assert app._claim_jti(p) is True
    assert app._claim_jti(p) is False, "같은 어서션이 두 번 통과했다"


def test_different_assertions_do_not_collide():
    app = _App()
    assert app._claim_jti({"jti": "one"})
    assert app._claim_jti({"jti": "two"})


def test_absent_nonce_is_now_refused():
    app = _App()
    assert app._claim_jti({}) is False
    assert app._claim_jti({}) is False


def test_expired_entries_are_pruned():
    app = _App()
    app._seen_jti = {"old": 0.0}
    assert app._claim_jti({"jti": "new"})
    assert "old" not in app._seen_jti, "만료 항목이 남았다"
