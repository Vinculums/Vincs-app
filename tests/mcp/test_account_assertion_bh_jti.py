# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp import entitlement as E          # noqa: E402
from vinc_mcp import hubhttp                   # noqa: E402

SEED = bytes(range(80, 112))
PUBLIC = ev.secret_to_public(SEED)
ACCOUNT = "http://account.test"
TEAM = "0198c0de-1111-7222-8333-444455556666"

RUN_WAITING_JTI = re.compile(r"^[a-f0-9]{32}$")
COMMUNITY_JTI = re.compile(r"^[a-f0-9]{32}$|^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$",
                           re.IGNORECASE)

CALLS = {
    "verify_key": (lambda: E.verify_key("vinc_sk_bh"),
                   {"sub": "u1", "plan": "free", "scope": "full"},
                   "/internal/mcp/verify-key", "verify-key", {"key": "vinc_sk_bh"}),
    "verify_key(team)": (lambda: E.verify_key("vinc_sk_bh", TEAM),
                         {"sub": "u1", "plan": "free", "scope": "full",
                          "graph_owner": "team:" + TEAM, "role": "editor"},
                         "/internal/mcp/verify-key", "verify-key", {"key": "vinc_sk_bh", "team": TEAM}),
    "verify_member": (lambda: E.verify_member("u1", TEAM),
                      {"graph_owner": "team:" + TEAM, "role": "editor"},
                      "/internal/mcp/team-membership", "team-membership", {"sub": "u1", "team": TEAM}),
    "list_spaces": (lambda: E.list_spaces("u1"), {"spaces": [], "communities": []},
                    "/internal/mcp/spaces", "spaces", {"sub": "u1"}),
    "list_communities": (lambda: E.list_communities("u1"), {"spaces": [], "communities": []},
                         "/internal/mcp/spaces", "spaces", {"sub": "u1"}),
    "lookup_plan": (lambda: E.lookup_plan("u1"), {"sub": "u1", "plan": "free"},
                    "/internal/mcp/plan", "plan", {"sub": "u1"}),
}


class _Resp(io.BytesIO):
    status = 200
    headers: dict = {}

    def __init__(self, body):
        super().__init__(json.dumps(body).encode("utf-8"))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _clear():
    for cache in (E._cache, E._spaces_cache, E._communities_cache):
        cache.clear()


def _wire_hash(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")


def _post_json_bytes(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setattr(E.account_link, "hub_seed", lambda: SEED)
    monkeypatch.setenv("VINC_ACCOUNT_INTERNAL_URL", ACCOUNT)
    state = SimpleNamespace(sent=[], answer={})

    def urlopen(req, *, timeout):
        state.sent.append(req)
        return _Resp(state.answer)

    monkeypatch.setattr(hubhttp, "urlopen", urlopen)
    _clear()
    yield state
    _clear()


def _run(account, name):
    call, account.answer, route, typ, payload = CALLS[name]
    before = len(account.sent)
    call()
    (req,) = account.sent[before:]
    claims = ev.verify_assertion(PUBLIC, req.get_header("X-vinc-assertion"), max_age=120)
    assert claims is not None, "허브 공개키로 검증되지 않는다"
    return req, claims, route, typ, payload


@pytest.mark.parametrize("name", sorted(CALLS))
def test_bh_is_the_hash_of_the_bytes_on_the_wire(account, name):
    req, claims, route, typ, payload = _run(account, name)
    assert req.full_url == ACCOUNT + route
    assert req.get_method() == "POST"
    assert isinstance(req.data, bytes)
    assert claims["bh"] == _wire_hash(req.data), (name, claims["bh"])
    assert req.data == _post_json_bytes(payload)
    assert dict(req.header_items()).keys() == {"Content-type", "Accept", "X-vinc-assertion"}
    assert req.get_header("Content-type") == req.get_header("Accept") == "application/json"
    assert set(claims) == {"iss", "aud", "typ", "iat", "exp", "bh", "jti"}
    assert (claims["iss"], claims["aud"], claims["typ"]) == ("mcp", "account", typ)
    assert claims["exp"] - claims["iat"] == 120


def test_bh_covers_the_utf8_bytes_of_a_non_ascii_body(account):
    account.answer = {"sub": "u1", "plan": "free", "scope": "full"}
    E.verify_key("vinc_sk_한글é")
    (req,) = account.sent
    assert "한글é".encode("utf-8") in req.data and b"\\u" not in req.data
    claims = ev.verify_assertion(PUBLIC, req.get_header("X-vinc-assertion"), max_age=120)
    assert claims["bh"] == _wire_hash(req.data)


def test_jti_is_fresh_per_call_and_in_the_account_format(account):
    seen = []
    for _round in range(2):
        for name in sorted(CALLS):
            _clear()
            _req, claims, *_ = _run(account, name)
            seen.append(claims["jti"])
    assert len(seen) == 2 * len(CALLS)
    assert len(set(seen)) == len(seen), "두 호출이 같은 jti 를 실었다"
    for jti in seen:
        assert RUN_WAITING_JTI.match(jti) and COMMUNITY_JTI.match(jti), jti
        assert jti[12] == "4" and jti[16] in "89ab", jti


def test_the_same_call_twice_signs_two_jti_over_the_same_body(account):
    _req1, first, *_ = _run(account, "lookup_plan")
    _req2, second, *_ = _run(account, "lookup_plan")
    assert first["bh"] == second["bh"]
    assert first["jti"] != second["jti"]
