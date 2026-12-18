# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest                                        # noqa: E402

from vinc_mcp import edverify                        # noqa: E402
from vinc_mcp import http_server as hs               # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp          # noqa: E402

SEED = bytes(range(32))
TEAM = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"
OTHER = "team:0191f0aa-1111-7abc-8def-0123456789ab"
_BH = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()
WRITES = {"types-ratify": "/types/ratify", "types-reject": "/types/reject", "types-merge": "/types/merge",
          "types-unmerge": "/types/unmerge",
          "types-rename": "/types/rename"}


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.last = None

    def request(self, method, path, params=None, body=None, timeout=60):
        self.last = (method, path, params, body)
        return {"executed": True}


def _app():
    return MCPHTTPApp(_StubBridge(), static_token="S",
                      account_public=edverify.secret_to_public(SEED))


def _sign(payload: dict) -> str:
    now = int(time.time())
    return edverify.sign_assertion(SEED, {"iss": "account", "aud": "mcp", "iat": now,
                                          "exp": now + 60, "bh": _BH,
                                          "jti": uuid.uuid4().hex, **payload})


def _team(op, role, owner=TEAM):
    return _sign({"typ": "proxy-team", "sub": "u-1", "op": op, "graph_owner": owner,
                  "role": role})


@pytest.mark.parametrize("role", ["viewer", "editor", "admin"])
def test_every_member_lists_the_space_types(role):
    app = _app()
    app.graph_owner_request(_team("types", role), {"status": "proposed",
                                                   "theme_id": "forged"})
    method, path, params, _ = app.bridge.last
    assert (method, path) == ("GET", "/types")
    assert "theme_id" not in params
    assert params["owner"] == TEAM
    assert params["status"] == "proposed"


@pytest.mark.parametrize("op,path", sorted(WRITES.items()))
def test_admin_changes_the_space_types_only(op, path):
    app = _app()
    app.graph_owner_request(_team(op, "admin"), {"name": "skip", "from_name": "skip",
                                                 "to_name": "x", "theme_id": "default"})
    method, got, _, body = app.bridge.last
    assert (method, got) == ("POST", path)
    assert "theme_id" not in body
    assert body["owner"] == TEAM


@pytest.mark.parametrize("role", ["viewer", "editor"])
@pytest.mark.parametrize("op", sorted(WRITES))
def test_editor_and_viewer_cannot_change_types(op, role):
    app = _app()
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team(op, role), {"name": "skip"})
    assert app.bridge.last is None


@pytest.mark.parametrize("op", ["types", *sorted(WRITES)])
def test_a_non_member_role_is_refused(op):
    app = _app()
    for role in ("", "member", "owner", "reader"):
        with pytest.raises(PermissionError):
            app.graph_owner_request(_team(op, role), {"name": "skip"})
    assert app.bridge.last is None


def test_a_personal_assertion_reaches_only_the_callers_own_space():
    app = _app()
    app.graph_owner_request(_sign({"typ": "proxy", "sub": "u-1", "op": "types-reject"}),
                            {"name": "skip", "theme_id": "forged"})
    _, _, _, body = app.bridge.last
    assert "theme_id" not in body
    assert body["owner"] == "user:u-1"


def test_a_community_cannot_review_types():
    app = _app()
    for op in ("types", *WRITES):
        with pytest.raises(PermissionError):
            app.graph_owner_request(_sign({
                "typ": "proxy-community", "sub": "u-1", "op": op, "role": "reader",
                "visibility": "public",
                "graph_owner": "community:0191f0aa-1111-7abc-8def-0123456789ab"}), {})


def test_type_writes_are_admin_tier():
    tiers = hs.team_role_tiers()
    assert set(WRITES) <= tiers["admin"]
    assert "types" in tiers["viewer"]
