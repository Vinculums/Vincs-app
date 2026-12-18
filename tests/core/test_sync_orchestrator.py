# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import sync  # noqa: E402


class _MetaStore:

    def __init__(self):
        self.kv: dict[str, str] = {}

    def run(self, cypher, params=None):
        p = params or {}
        if cypher.startswith("MERGE (m:_SyncMeta"):
            self.kv[p["k"]] = p["v"]
            return []
        if "MATCH (m:_SyncMeta)" in cypher:
            return [{"v": self.kv.get(p.get("k"), "")}]
        raise AssertionError(f"예상 밖 쿼리: {cypher[:40]}")


def test_cursor_roundtrip():
    s = _MetaStore()
    assert sync.get_cursor(s, "push") == 0
    sync.set_cursor(s, "push", 7)
    assert sync.get_cursor(s, "push") == 7
    assert sync.get_cursor(s, "pull") == 0


def test_run_pulls_before_pushes(monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "pull_apply",
                        lambda *a, **k: calls.append("pull") or {"phase": "pull"})
    monkeypatch.setattr(sync, "push_local",
                        lambda *a, **k: calls.append("push") or {"phase": "push"})
    out = sync.run(_MetaStore(), None, owner="user:local", remote=object())
    assert calls == ["pull", "push"]
    assert out["executed"] and out["pull"]["phase"] == "pull"


def test_push_advances_cursor_only_with_content(monkeypatch):
    s = _MetaStore()

    monkeypatch.setattr(sync, "export_delta",
                        lambda **k: {"executed": True, "nodes": [], "edges": [],
                                     "next_cursor": k["since"]})
    called = {"push": 0}
    remote = type("R", (), {"push": lambda self, c: called.__setitem__("push", called["push"] + 1)})()
    r = sync.push_local(s, None, owner="user:local", remote=remote)
    assert r["sent"] == 0 and called["push"] == 0 and sync.get_cursor(s, "push") == 0

    monkeypatch.setattr(sync, "export_delta",
                        lambda **k: {"executed": True, "next_cursor": 12,
                                     "nodes": [{"id": "concept:a", "_seq": 12}], "edges": []})
    monkeypatch.setattr(sync, "chunk_bundle", lambda b, **_: [b])
    remote2 = type("R", (), {"push": lambda self, c: {"applied": 1}})()
    r2 = sync.push_local(s, None, owner="user:local", remote=remote2)
    assert r2["sent"] == 1 and sync.get_cursor(s, "push") == 12


def test_pull_loop_paginates_and_terminates(monkeypatch):
    s = _MetaStore()
    pages = iter([
        {"nodes": [{"id": "c1"}], "next_cursor": 5},
        {"nodes": [{"id": "c2"}], "next_cursor": 9},
        {"nodes": [], "next_cursor": 9},
    ])
    remote = type("R", (), {"pull": lambda self, since: next(pages)})()
    monkeypatch.setattr(sync, "apply_delta",
                        lambda **k: {"applied": len(k["bundle"].get("nodes") or []),
                                     "skipped_stale": 0, "edges": 0, "warnings": []})
    r = sync.pull_apply(s, None, owner="user:local", remote=remote)
    assert r["applied"] == 2
    assert r["cursor"] == 9 and sync.get_cursor(s, "pull") == 9
    assert r["pages"] == 3


def test_pull_stops_when_cursor_does_not_advance(monkeypatch):
    s = _MetaStore()
    remote = type("R", (), {"pull": lambda self, since: {"nodes": [{"id": "x"}], "next_cursor": 0}})()
    monkeypatch.setattr(sync, "apply_delta",
                        lambda **k: {"applied": 1, "skipped_stale": 0, "edges": 0, "warnings": []})
    r = sync.pull_apply(s, None, owner="user:local", remote=remote)
    assert r["pages"] == 1


def test_birth_resync_rewinds_both_cursors_exactly_once():
    s = _MetaStore()
    sync.set_cursor(s, "push", 42)
    sync.set_cursor(s, "pull", 17)

    assert sync.ensure_birth_resync(s) is True
    assert sync.get_cursor(s, "push") == 0 and sync.get_cursor(s, "pull") == 0

    assert sync.ensure_birth_resync(s) is True
    s.kv[f"{sync._ONESHOT_KEY}"] = "done"
    sync.set_cursor(s, "push", 9)
    assert sync.ensure_birth_resync(s) is False
    assert sync.get_cursor(s, "push") == 9, "표식 이후에는 커서를 건드리면 안 된다"


def test_run_marks_the_oneshot_only_after_the_session_completes(monkeypatch):
    s = _MetaStore()
    monkeypatch.setattr(sync, "pull_apply", lambda *a, **k: {"phase": "pull"})

    def _boom(*a, **k):
        raise RuntimeError("네트워크 끊김")

    monkeypatch.setattr(sync, "push_local", _boom)
    try:
        sync.run(s, None, owner="user:local", remote=object())
    except RuntimeError:
        pass
    assert s.kv.get(sync._ONESHOT_KEY, "") != "done"
    assert sync.get_cursor(s, "pull") == 0

    monkeypatch.setattr(sync, "push_local", lambda *a, **k: {"phase": "push"})
    out = sync.run(s, None, owner="user:local", remote=object())
    assert out["birth_resync"] is True
    assert s.kv.get(sync._ONESHOT_KEY) == "done"
    out2 = sync.run(s, None, owner="user:local", remote=object())
    assert out2["birth_resync"] is False


class _KeyedRemote:

    def __init__(self, token: str):
        self.token = token


def test_cursors_survive_the_same_account():
    s = _MetaStore()
    sync.set_cursor(s, "pull", 42)
    assert sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_a")) is False
    assert sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_a")) is False
    assert sync.get_cursor(s, "pull") == 42


def test_cursors_reset_when_the_account_changes():
    s = _MetaStore()
    sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_a"))
    for k in sync._CURSOR_KEYS:
        sync.set_cursor(s, k, 99)
    assert sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_b")) is True
    for k in sync._CURSOR_KEYS:
        assert sync.get_cursor(s, k) == 0, k


def test_selected_domains_are_not_touched_by_an_account_switch():
    s = _MetaStore()
    sync.set_selected_domains(s, ["design"])
    sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_a"))
    sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_b"))
    assert sync.get_selected_domains(s) == ["design"]


def test_first_connection_does_not_count_as_a_switch():
    s = _MetaStore()
    sync.set_cursor(s, "pull", 5)
    assert sync.reset_cursors_on_account_change(s, _KeyedRemote("vinc_sk_a")) is False
    assert sync.get_cursor(s, "pull") == 5


def test_tokenless_remote_holds_judgement():
    s = _MetaStore()
    sync.set_cursor(s, "pull", 8)
    assert sync.reset_cursors_on_account_change(s, object()) is False
    assert sync.get_cursor(s, "pull") == 8
