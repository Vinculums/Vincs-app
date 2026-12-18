import secrets
import threading
import time

import pytest

from vinc_mcp import entitlement as E


@pytest.fixture
def account(monkeypatch):
    for cache in (E._cache, E._spaces_cache, E._communities_cache):
        cache.clear()
    E._inflight.clear()
    E._last_sweep.clear()
    monkeypatch.setattr(E.account_link, "hub_seed", lambda: b"\x01" * 32)
    clock = [1_000_000.0]
    monkeypatch.setattr(E.time, "time", lambda: clock[0])
    yield clock
    for cache in (E._cache, E._spaces_cache, E._communities_cache):
        cache.clear()
    E._inflight.clear()


def _rejected():
    return E.hubhttp.HubHTTPError("https://account/internal/mcp/verify-key", 404)


def _valid(sub="u1"):
    return {"sub": sub, "plan": "free", "scope": "full"}


def test_random_keys_stay_under_cap(account, monkeypatch):
    monkeypatch.setattr(E, "_CACHE_MAX", 64)
    calls = []

    def post(seed, path, typ, payload):
        calls.append(payload["key"])
        raise _rejected()

    monkeypatch.setattr(E, "_post", post)
    for _ in range(1000):
        account[0] += 0.01
        assert E.verify_key(("vinc_sk_", "vinc_ro_")[_ % 2] + secrets.token_hex(16)) is None
        assert len(E._cache) <= 64
    assert len(calls) == 1000
    assert not E._inflight


def test_spaces_and_communities_stay_under_cap(account, monkeypatch):
    monkeypatch.setattr(E, "_CACHE_MAX", 32)
    monkeypatch.setattr(E, "_post", lambda *a: {"spaces": [], "communities": []})
    for i in range(300):
        assert E.list_spaces(f"s{i}") == []
        assert E.list_communities(f"s{i}") == []
    assert len(E._spaces_cache) <= 32
    assert len(E._communities_cache) <= 32


def test_expired_entries_are_dropped_when_cap_is_reached(account, monkeypatch):
    monkeypatch.setattr(E, "_CACHE_MAX", 8)
    monkeypatch.setattr(E, "_post", lambda *a: _valid())
    for i in range(7):
        E.verify_key("vinc_sk_stale%03d" % i)
    account[0] += E._POS_TTL + 1
    E.verify_key("vinc_sk_live0001")
    assert len(E._cache) == 8
    E.verify_key("vinc_sk_live0002")
    assert sorted(E._cache) == sorted(
        k for k in E._cache if E._cache[k][0] > account[0])
    assert len(E._cache) == 2


def test_lru_keeps_recently_used_entry(account, monkeypatch):
    monkeypatch.setattr(E, "_CACHE_MAX", 4)
    calls = []

    def post(seed, path, typ, payload):
        calls.append(payload["key"])
        return _valid()

    monkeypatch.setattr(E, "_post", post)
    hot = "vinc_sk_hot"
    E.verify_key(hot)
    for i in range(10):
        E.verify_key(f"vinc_sk_cold{i}")
        E.verify_key(hot)
    assert calls.count(hot) == 1


@pytest.mark.parametrize("outcome", ["valid", "rejected"])
def test_concurrent_misses_share_one_account_call(account, monkeypatch, outcome):
    key = "vinc_sk_" + "a" * 32
    calls = []
    entered = threading.Event()
    release = threading.Event()

    def post(seed, path, typ, payload):
        calls.append(payload)
        entered.set()
        assert release.wait(5)
        if outcome == "valid":
            return _valid()
        raise _rejected()

    monkeypatch.setattr(E, "_post", lambda *a: _valid())
    assert E.verify_key(key)
    account[0] += E._POS_TTL + 1
    monkeypatch.setattr(E, "_post", post)

    k = 16
    results, errors = [], []
    barrier = threading.Barrier(k)

    def worker():
        barrier.wait()
        try:
            results.append(E.verify_key(key))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(k)]
    for t in threads:
        t.start()
    assert entered.wait(5)
    time.sleep(0.2)
    release.set()
    for t in threads:
        t.join(10)
    assert len(calls) == 1
    if outcome == "valid":
        assert not errors
        assert len(results) == k and all(r and r["owner"] == "user:u1" for r in results)
    else:
        assert not errors
        assert results == [None] * k
        account[0] += E._NEG_TTL - 1
        assert E.verify_key(key) is None and len(calls) == 1
        account[0] += 2
        monkeypatch.setattr(E, "_post", lambda *a: _valid())
        assert E.verify_key(key)["owner"] == "user:u1"
    assert not E._inflight


def test_concurrent_outage_reaches_every_waiter_and_is_not_cached(account, monkeypatch):
    key = "vinc_sk_" + "b" * 32
    calls = []
    entered = threading.Event()
    release = threading.Event()

    def post(seed, path, typ, payload):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        raise TimeoutError("account slow")

    monkeypatch.setattr(E, "_post", post)
    k = 8
    errors = []

    def worker():
        try:
            E.verify_key(key)
        except E.VerificationUnavailable as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(k)]
    threads[0].start()
    assert entered.wait(5)
    for t in threads[1:]:
        t.start()
    release.set()
    for t in threads:
        t.join(10)
    assert len(errors) == k
    assert not E._cache and not E._inflight
    monkeypatch.setattr(E, "_post", lambda *a: _valid())
    assert E.verify_key(key)["owner"] == "user:u1"


def test_revoked_key_is_refused_within_ttl(account, monkeypatch):
    key = "vinc_sk_" + "d" * 32
    state = {"revoked": False}

    def post(seed, path, typ, payload):
        if state["revoked"]:
            raise _rejected()
        return _valid()

    monkeypatch.setattr(E, "_post", post)
    assert E.verify_key(key)
    state["revoked"] = True
    account[0] += E._POS_TTL - 1
    assert E.verify_key(key)
    account[0] += 2
    assert E.verify_key(key) is None
