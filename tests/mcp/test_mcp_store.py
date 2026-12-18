# -*- coding: utf-8 -*-
import os
import shutil
import time

import pytest

from vinc_mcp.hub_state import Store


@pytest.fixture
def store(tmp_path):
    s = Store(os.path.join(tmp_path, "oauth.db"))
    yield s
    s.close()


def test_clients_roundtrip(store):
    assert store.get_client("nope") is None
    store.add_client("c1", ["https://a/cb", "https://b/cb"], "Claude")
    got = store.get_client("c1")
    assert got["name"] == "Claude"
    assert got["redirect_uris"] == ["https://a/cb", "https://b/cb"]


def test_codes_single_consume_carries_owner_plan(store):
    store.add_code("code1", "c1", "https://a/cb", "chal", "user:u1", "pro", exp=9e9)
    rec = store.pop_code("code1")
    assert rec["client_id"] == "c1" and rec["owner"] == "user:u1" and rec["plan"] == "pro"
    assert store.pop_code("code1") is None


def test_tokens_expiry(store):
    store.add_token("t1", "c1", "user:u1", "free", exp=1000)
    assert store.get_token("t1", now=500)["owner"] == "user:u1"
    assert store.get_token("t1", now=2000) is None
    assert store.get_token("t1", now=500) is None


def test_refresh_rotates_once_and_answers_again_only_inside_the_window(store):
    store.add_refresh("r1", "c1", "user:u1", "pro")
    assert store.get_refresh("r1")["owner"] == "user:u1"
    first = store.rotate_refresh("r1", access="a2", refresh="r2", exp=5000, now=1000)
    assert first["replayed"] is False and first["owner"] == "user:u1" and first["plan"] == "pro"
    again = store.rotate_refresh("r1", access="a3", refresh="r3", exp=5000, now=1030)
    assert again["replayed"] is True
    assert (again["access_token"], again["refresh_token"]) == ("a2", "r2")
    assert store.get_refresh("r3") is None
    assert store.rotate_refresh("r1", access="a4", refresh="r4", exp=9e9, now=1061) is None
    assert store.rotate_refresh("nope", access="a5", refresh="r5", exp=9e9, now=1000) is None


def test_connect_request_consume(store):
    store.add_connect_request("req1", "c1", "https://a/cb", "chal", "st", exp=9e9)
    rec = store.consume_connect_request("req1")
    assert rec and rec["client_id"] == "c1" and rec["redirect_uri"] == "https://a/cb"
    assert store.consume_connect_request("req1") is None


def test_connect_request_expiry(store):
    store.add_connect_request("req2", "c1", "https://a/cb", "chal", None, exp=1000)
    assert store.consume_connect_request("req2", now=2000) is None


def test_owner_plan(store):
    assert store.get_owner_plan_age("user:u1") == (None, None)
    store.set_owner_plan("user:u1", "pro")
    assert store.get_owner_plan_age("user:u1")[0] == "pro"


def test_quota_allows_then_locks(store):
    o, kw = "user:u1", dict(limit=3, window_s=86400, lock_s=43200)
    for i in (1, 2, 3):
        r = store.quota_check(o, now=100, **kw)
        assert r["allowed"] and r["count"] == i
    r = store.quota_check(o, now=100, **kw)
    assert not r["allowed"] and r["reason"] == "exceeded"
    assert r["retry_after_s"] == 43200
    r = store.quota_check(o, now=100 + 600, **kw)
    assert not r["allowed"] and r["reason"] == "locked"
    assert r["retry_after_s"] == 43200 - 600


def test_quota_resets_after_lock_expires(store):
    o, kw = "user:u1", dict(limit=2, window_s=86400, lock_s=43200)
    for _ in range(2):
        assert store.quota_check(o, now=0, **kw)["allowed"]
    assert not store.quota_check(o, now=0, **kw)["allowed"]
    r = store.quota_check(o, now=43200, **kw)
    assert r["allowed"] and r["count"] == 1


def test_quota_resets_after_window(store):
    o, kw = "user:u1", dict(limit=2, window_s=1000, lock_s=500)
    assert store.quota_check(o, now=0, **kw)["allowed"]
    r = store.quota_check(o, now=1001, **kw)
    assert r["allowed"] and r["count"] == 1


def test_quota_aligned_day_resets_at_utc_midnight_without_a_lock(store):
    day = 86400 * 20_000
    o, kw = "user:u1", dict(limit=2, window_s=86400, lock_s=0, aligned=True)
    for _ in range(2):
        assert store.quota_check(o, now=day + 23 * 3600, **kw)["allowed"]
    r = store.quota_check(o, now=day + 23 * 3600, **kw)
    assert not r["allowed"] and r["reason"] == "exceeded"
    assert r["retry_after_s"] == 3600 and r["locked_until"] is None
    assert r["resets_at"] == day + 86400
    assert store.usage_rows()[0]["locked_until"] == 0
    r = store.quota_check(o, now=day + 86400 + 1, **kw)
    assert r["allowed"] and r["count"] == 1


def test_purge_expired(store):
    store.add_code("c", "c1", "u", "ch", None, None, exp=100)
    store.add_token("t", "c1", None, None, exp=100, now=50)
    store.add_connect_request("r", "c1", "u", "ch", None, exp=100)
    n = store.purge_expired(now=200)
    assert n >= 3
    assert store.pop_code("c") is None and store.get_token("t", now=50) is None


def test_persistence_across_reopen(tmp_path):
    path = os.path.join(tmp_path, "oauth.db")
    s1 = Store(path)
    s1.add_token("t1", "c1", "user:u1", "pro", exp=9e9)
    s1.close()
    s2 = Store(path)
    assert s2.get_token("t1")["owner"] == "user:u1"
    s2.close()


def test_client_registration_survives_restart(tmp_path):
    path = os.path.join(tmp_path, "oauth.db")
    s1 = Store(path)
    s1.add_client("cid-1", ["https://claude.ai/api/mcp/auth_callback"], "Claude")
    s1.close()
    s2 = Store(path)
    got = s2.get_client("cid-1")
    assert got is not None, "재기동 후 client 가 사라졌다 — unknown client_id 재발"
    assert got["redirect_uris"] == ["https://claude.ai/api/mcp/auth_callback"]
    s2.close()


def test_journal_mode_defaults_off_wal(tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_MCP_SQLITE_JOURNAL", raising=False)
    s = Store(os.path.join(tmp_path, "oauth.db"))
    assert s.journal_mode != "wal"
    s.close()


def test_snapshot_restores_registration_after_wipe(tmp_path):
    work = os.path.join(tmp_path, "work", "oauth.db")
    snap = os.path.join(tmp_path, "persist", "oauth.db")
    s1 = Store(work, snapshot=snap)
    s1.add_client("cid-1", ["https://claude.ai/api/mcp/auth_callback"], "Claude")
    s1.add_token("t1", "cid-1", "user:u1", "pro", exp=9e9)
    assert s1.snapshot_state == "ok", s1.snapshot_error
    s1.close()

    shutil.rmtree(os.path.dirname(work))
    assert not os.path.exists(work)

    s2 = Store(work, snapshot=snap)
    assert s2.restore_state == "restored"
    got = s2.get_client("cid-1")
    assert got is not None, "스냅샷 복원 실패 — unknown client_id 재발"
    assert got["redirect_uris"] == ["https://claude.ai/api/mcp/auth_callback"]
    assert s2.get_token("t1")["owner"] == "user:u1"
    s2.close()


def test_snapshot_does_not_clobber_existing_working_copy(tmp_path):
    work = os.path.join(tmp_path, "oauth.db")
    snap = os.path.join(tmp_path, "snap.db")
    s1 = Store(work, snapshot=snap)
    s1.add_client("old", ["https://a/cb"], "")
    s1.close()
    s2 = Store(work, snapshot=snap)
    assert s2.restore_state == "working-copy-kept"
    s2.add_client("new", ["https://b/cb"], "")
    assert s2.get_client("old") and s2.get_client("new")
    s2.close()


def test_snapshot_failure_is_soft(tmp_path):
    work = os.path.join(tmp_path, "oauth.db")
    blocker = os.path.join(tmp_path, "blocked")
    with open(blocker, "w", encoding="utf-8") as f:
        f.write("not a directory")
    s = Store(work, snapshot=os.path.join(blocker, "oauth.db"))
    s.add_client("c", ["https://a/cb"], "")
    assert s.get_client("c") is not None
    assert s.snapshot_state == "save-failed"
    assert s.snapshot_error
    assert s.health()["snapshot_state"] == "save-failed"
    s.close()


def test_snapshot_off_when_unset(tmp_path):
    s = Store(os.path.join(tmp_path, "oauth.db"), snapshot=None)
    s.add_client("c", ["https://a/cb"], "")
    assert s.snapshot_state == "off"
    assert s.health()["snapshot"] == ""
    s.close()


def test_quota_writes_are_not_snapshotted(tmp_path):
    work = os.path.join(tmp_path, "oauth.db")
    snap = os.path.join(tmp_path, "snap.db")
    s = Store(work, snapshot=snap)
    before = os.path.getmtime(snap)
    time.sleep(0.01)
    for _ in range(3):
        s.quota_check("user:u", limit=100, window_s=60, lock_s=60)
    assert os.path.getmtime(snap) == before, "쿼터 쓰기가 스냅샷을 유발했다"
    s.close()


def test_journal_mode_env_override_and_bad_value(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_MCP_SQLITE_JOURNAL", "wal")
    s1 = Store(os.path.join(tmp_path, "a.db"))
    assert s1.journal_mode == "wal"
    s1.close()

    monkeypatch.setenv("VINC_MCP_SQLITE_JOURNAL", "not-a-mode")
    s2 = Store(os.path.join(tmp_path, "b.db"))
    assert s2.journal_mode == "delete"
    s2.close()


def test_add_client_purges_expired_rows(store):
    store.add_code("old", "c1", "https://a/cb", "chal", None, None, exp=100)
    store.add_token("stale", "c1", "user:u1", "free", exp=100, now=50)
    store.add_client("c2", ["https://b/cb"], "later", now=9000)
    assert store.pop_code("old") is None, "만료 코드가 남았다"
    assert store.get_token("stale", now=9000) is None, "만료 토큰이 남았다"


def test_add_client_keeps_live_rows(store):
    store.add_code("live", "c1", "https://a/cb", "chal", "user:u1", "pro", exp=9e9)
    store.add_token("good", "c1", "user:u1", "free", exp=9e9)
    store.add_client("c2", ["https://b/cb"], "later")
    assert store.get_token("good")["owner"] == "user:u1"
    assert store.pop_code("live")["plan"] == "pro"


def test_clients_table_is_capped(store, monkeypatch):
    from vinc_mcp import hub_state as store_mod
    monkeypatch.setattr(store_mod, "MAX_CLIENTS", 3)
    for i in range(10):
        store.add_client(f"c{i}", ["https://a/cb"], f"n{i}", now=1000 + i)
    n = store._db.execute("SELECT count(*) FROM clients").fetchone()[0]
    assert n == 3, f"상한이 안 걸렸다: {n}"
    assert store.get_client("c9") is not None
    assert store.get_client("c0") is None


def test_cap_never_evicts_a_live_connector(store, monkeypatch):
    from vinc_mcp import hub_state as store_mod
    monkeypatch.setattr(store_mod, "MAX_CLIENTS", 2)
    store.add_client("old-but-live", ["https://a/cb"], "keep", now=1)
    store.add_token("tok", "old-but-live", "user:u1", "free", exp=9e9)
    for i in range(6):
        store.add_client(f"junk{i}", ["https://a/cb"], "junk", now=100 + i)
    assert store.get_client("old-but-live") is not None, "살아 있는 커넥터가 잘렸다"


def test_add_token_purges_before_insert(store):
    store.add_token("t1", "c1", "user:u1", "free", exp=1000, now=9000)
    row = store._db.execute("SELECT owner FROM tokens WHERE token='t1'").fetchone()
    assert row is not None and row["owner"] == "user:u1"


def test_purge_expired_still_works_standalone(store):
    store.add_code("c", "c1", "https://a/cb", "chal", None, None, exp=100)
    assert store.purge_expired(now=200) >= 1
