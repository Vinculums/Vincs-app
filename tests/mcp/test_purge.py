# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import sys
import time
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q                     # noqa: E402
from vinc_mcp import edverify as ev            # noqa: E402
from vinc_mcp.bridge import Bridge             # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp    # noqa: E402

ACCT_SEED = bytes((i * 9 + 4) & 0xFF for i in range(32))


def test_owner_scoped_labels_are_exactly_owner_id_bearing():
    from store.embedded_schema import owner_scoped_labels, _NODE_TABLES

    osl = owner_scoped_labels()
    for lbl in ("Concept", "Episode", "Record", "Entity", "LearnerPattern", "Bridge",
                "Chunk"):
        assert lbl in osl, f"{lbl} 은 owner_id 를 가지는데 purge 대상에서 빠짐"
    for lbl in ("Domain", "SkillExecution"):
        assert lbl not in osl
    for lbl in osl:
        assert any(c == "owner_id" for c, _ in _NODE_TABLES[lbl]["cols"]), lbl


def test_purge_labels_cover_owner_scoped_plus_tombstone():
    from store.embedded_schema import owner_scoped_labels

    targets = q._purge_labels()
    assert set(owner_scoped_labels()).issubset(set(targets))
    assert "_Tombstone" in targets
    assert "_EdgeTombstone" in targets


class _CapStore:

    def __init__(self, counts: dict[str, int]):
        self.counts = counts
        self.calls: list[tuple[str, dict | None]] = []

    def run(self, cypher: str, params: dict | None = None):
        self.calls.append((cypher, params))
        if "count(n)" in cypher:
            label = cypher.split("(n:", 1)[1].split(")", 1)[0]
            return [{"c": self.counts.get(label, 0)}]
        return []


def test_purge_owner_scopes_owner_and_deletes_only_present():
    store = _CapStore({"Concept": 2})
    out = q.purge_owner("user:alice", store=store)

    assert out["executed"]
    for lbl in q._purge_labels():
        assert any(f"MATCH (n:{lbl})" in cy and "n.owner_id = $o" in cy and "count(n)" in cy
                   for cy, _ in store.calls), lbl
    deletes = [cy for cy, _ in store.calls if "DETACH DELETE" in cy]
    assert any("(n:Concept)" in cy for cy in deletes)
    assert not any("(n:Episode)" in cy for cy in deletes)
    assert all("user:alice" not in cy for cy, _ in store.calls)
    assert all(p == {"o": "user:alice"} for cy, p in store.calls if "n.owner_id" in cy)
    assert out["deleted"]["Concept"] == 2 and out["deleted"].get("Episode") == 0
    assert out["total"] == 2


def test_purge_owner_refuses_empty_owner():
    for bad in ("", None):
        store = _CapStore({})
        out = q.purge_owner(bad, store=store)          # type: ignore[arg-type]
        assert not out["executed"] and "without an owner" in out["error"]
        assert store.calls == [], "빈 owner 로는 스토어에 닿으면 안 된다"


class _PurgeCapBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:local")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, body))
        return {"executed": True, "deleted": {"Concept": 3}, "total": 3}


_BH_EMPTY = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()


def _purge_assertion(sub="u-1", seed=ACCT_SEED, **over):
    now = int(time.time())
    body = {"typ": "purge", "iss": "account", "aud": "mcp",
            "sub": sub, "iat": now, "exp": now + 120,
            "bh": _BH_EMPTY, "jti": uuid.uuid4().hex}
    body.update(over)
    return ev.sign_assertion(seed, body)


@pytest.fixture
def app():
    return MCPHTTPApp(_PurgeCapBridge(), static_token="t",
                      account_public=ev.secret_to_public(ACCT_SEED))


def test_purge_request_proxies_signed_owner(app):
    out = app.purge_owner_request(_purge_assertion(sub="u-1"))
    assert out["executed"]
    method, path, body = app.bridge.calls[0]
    assert (method, path) == ("POST", "/sync/purge-owner")
    assert body == {"owner": "user:u-1"}


def test_purge_request_rejects_forged_expired_and_typ_reuse(app):
    with pytest.raises(PermissionError):
        app.purge_owner_request(_purge_assertion(seed=bytes(32)))
    with pytest.raises(PermissionError):
        app.purge_owner_request(_purge_assertion(iat=1, exp=2))
    with pytest.raises(PermissionError):
        app.purge_owner_request(_purge_assertion(typ="aa"))
    with pytest.raises(PermissionError):
        app.purge_owner_request(_purge_assertion(iss="mcp"))
    with pytest.raises(ValueError):
        app.purge_owner_request(_purge_assertion(sub=""))
    assert app.bridge.calls == [], "거부된 요청은 사이드카로 나가면 안 된다"


def test_purge_disabled_without_account_public():
    app = MCPHTTPApp(_PurgeCapBridge(), static_token="t")
    assert not app.purge_enabled()
    with pytest.raises(PermissionError):
        app.purge_owner_request(_purge_assertion())
