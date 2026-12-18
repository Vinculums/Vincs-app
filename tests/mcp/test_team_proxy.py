# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import uuid
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest                                        # noqa: E402

from vinc_mcp import edverify                        # noqa: E402
from vinc_mcp import http_server as hs               # noqa: E402
from vinc_mcp.bridge import Bridge                   # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp          # noqa: E402

ACCOUNT_SEED = bytes(range(32))
TEAM = "team:0191f0aa-1111-7abc-8def-0123456789ab"


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.last = None

    def request(self, method, path, params=None, body=None, timeout=60):
        self.last = (method, path, params, body)
        return {"executed": True}


def _app():
    return MCPHTTPApp(_StubBridge(), static_token="S",
                      account_public=edverify.secret_to_public(ACCOUNT_SEED))


_BH_EMPTY = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()


def _sign(payload: dict) -> str:
    import time
    now = int(time.time())
    return edverify.sign_assertion(ACCOUNT_SEED,
                                   {"iss": "account", "aud": "mcp",
                                    "iat": now, "exp": now + 60,
                                    "bh": _BH_EMPTY, "jti": uuid.uuid4().hex,
                                    **payload})


def _team_assertion(op="search", role="editor", owner=TEAM, sub="u-1", typ="proxy-team"):
    return _sign({"typ": typ, "sub": sub, "op": op, "graph_owner": owner, "role": role})


def test_team_scope_routes_to_the_team_graph():
    app = _app()
    app.graph_owner_request(_team_assertion(op="search", role="viewer"), {"q": "x"})
    method, path, params, body = app.bridge.last
    assert method == "GET" and path == "/search"
    assert params["owner"] == TEAM


def test_brief_reads_the_signed_graph_with_the_client_owner_stripped():
    app = _app()
    app.graph_owner_request(_sign({"typ": "proxy", "sub": "u-1", "op": "brief"}),
                            {"query": "what is vinc", "owner": "user:other", "theme_id": "x"})
    assert app.bridge.last == ("GET", "/brief", {"query": "what is vinc", "owner": "user:u-1"}, None)
    app.graph_owner_request(_team_assertion(op="brief", role="viewer"), {"query": "q", "owner": "user:other"})
    assert app.bridge.last == ("GET", "/brief", {"query": "q", "owner": TEAM}, None)


def test_personal_proxy_is_unchanged_bytes():
    app = _app()
    app.graph_owner_request(_sign({"typ": "proxy", "sub": "u-1", "op": "search"}), {})
    assert app.bridge.last[2]["owner"] == "user:u-1"


def test_team_fields_on_a_plain_proxy_are_ignored():
    app = _app()
    app.graph_owner_request(
        _sign({"typ": "proxy", "sub": "u-1", "op": "search",
               "graph_owner": TEAM, "role": "admin"}), {})
    assert app.bridge.last[2]["owner"] == "user:u-1"


def test_unknown_assertion_type_is_rejected():
    app = _app()
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team_assertion(typ="proxy-team-v2"), {})


@pytest.mark.parametrize("bad", [
    "user:0191f0aa-1111-7abc-8def-0123456789ab",
    "team:../../etc",
    "team:not-a-uuid",
    "team:",
    "",
])
def test_malformed_graph_owner_is_rejected(bad):
    app = _app()
    with pytest.raises(ValueError):
        app.graph_owner_request(_team_assertion(owner=bad), {})


def test_viewer_may_read_but_not_write():
    app = _app()
    app.graph_owner_request(_team_assertion(op="search", role="viewer"), {})
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team_assertion(op="ingest-fragment", role="viewer"), {})


def test_editor_may_write_but_not_destroy():
    app = _app()
    app.graph_owner_request(_team_assertion(op="ingest-fragment", role="editor"), {})
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team_assertion(op="delete", role="editor"), {})


def test_import_preview_needs_an_editor_and_forwards_the_team_owner():
    app = _app()
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team_assertion(op="import-preview", role="viewer"), {"pack": {}})
    app.graph_owner_request(_team_assertion(op="import-preview", role="editor"),
                            {"pack": {"fragment": {}}, "owner": "user:other"})
    method, path, _params, body = app.bridge.last
    assert (method, path) == ("POST", "/import/preview")
    assert body["owner"] == TEAM and body["pack"] == {"fragment": {}}
    assert "import-preview" in hs._CAPPED_PROXY_OPS


def test_admin_may_destroy():
    app = _app()
    app.graph_owner_request(_team_assertion(op="delete", role="admin"), {})
    assert app.bridge.last[3]["owner"] == TEAM


@pytest.mark.parametrize("role", ["owner", "ADMIN", "", "superuser", None])
def test_unknown_roles_are_refused(role):
    app = _app()
    with pytest.raises(PermissionError):
        app.graph_owner_request(_team_assertion(op="search", role=role), {})


def test_role_tiers_cover_every_proxy_op():
    tiers = hs.team_role_tiers()
    covered = (tiers["viewer"] | tiers["editor"] | tiers["admin"] | hs._TEAM_REFUSED_OPS) \
        - hs._ACCOUNT_ONLY_OPS
    assert covered == set(hs._PROXY_OPS), (
        "역할 미지정 op: " + ", ".join(sorted(set(hs._PROXY_OPS) - covered))
    )


def test_account_only_admin_ops_are_not_proxy_ops():
    assert hs._ACCOUNT_ONLY_OPS <= hs._ADMIN_OPS
    assert not hs._ACCOUNT_ONLY_OPS & set(hs._PROXY_OPS)


def test_write_ops_are_never_viewer_tier():
    tiers = hs.team_role_tiers()
    writes = {op for op, (method, _p) in hs._PROXY_OPS.items() if method == "POST"} - hs._PURE_POST_OPS
    leaked = writes & tiers["viewer"]
    assert not leaked, f"열람자 등급에 쓰기 op 가 있다: {sorted(leaked)}"


_PROXY_OPS_SNAPSHOT = Path(__file__).with_name("hub-proxy-ops.json")


def test_proxy_op_names_match_the_committed_snapshot():
    import json
    import os

    ops = sorted(hs._PROXY_OPS)
    snap = json.loads(_PROXY_OPS_SNAPSHOT.read_text(encoding="utf-8"))
    if os.environ.get("VINC_UPDATE_HUB_PROXY_OPS") == "1":
        snap["ops"] = ops
        _PROXY_OPS_SNAPSHOT.write_text(
            json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    added = sorted(set(ops) - set(snap["ops"]))
    removed = sorted(set(snap["ops"]) - set(ops))
    assert not added and not removed, (
        f"_PROXY_OPS 가 스냅샷과 다르다. 허브에만: {added} · 스냅샷에만: {removed}. "
        "VINC_UPDATE_HUB_PROXY_OPS=1 로 다시 쓰고 계정 사본도 같은 커밋 묶음으로 갱신할 것")
    assert snap["ops"] == sorted(snap["ops"]), "스냅샷 ops 는 정렬돼 있어야 한다"


def test_team_purge_uses_the_signed_graph_owner():
    app = _app()
    app.purge_team_request(_sign({"typ": "purge-team", "graph_owner": TEAM}))
    assert app.bridge.last[3] == {"owner": TEAM}


def test_personal_purge_cannot_reach_a_team_graph():
    app = _app()
    app.purge_owner_request(_sign({"typ": "purge", "sub": TEAM}))
    assert app.bridge.last[3]["owner"] == f"user:{TEAM}"
    assert not hs._TEAM_OWNER_RE.fullmatch(app.bridge.last[3]["owner"])


def test_team_purge_rejects_the_personal_type():
    app = _app()
    with pytest.raises(PermissionError):
        app.purge_team_request(_sign({"typ": "purge", "sub": "u-1"}))


def test_team_purge_rejects_a_bad_owner():
    app = _app()
    with pytest.raises(ValueError):
        app.purge_team_request(_sign({"typ": "purge-team", "graph_owner": "user:u-1"}))
