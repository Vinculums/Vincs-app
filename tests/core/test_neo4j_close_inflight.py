# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_WAIT = 5.0


class _Record:
    def __init__(self, data):
        self._d = data

    def data(self):
        return dict(self._d)

    def keys(self):
        return list(self._d)

    def __getitem__(self, k):
        return self._d[k]


class _Result(list):
    def single(self):
        return self[0] if self else None


class _Driver:

    def __init__(self):
        self.lock = threading.Lock()
        self.open = 0
        self.open_at_close: list[int] = []
        self.hold = threading.Event()
        self.entered = threading.Event()
        self.release = threading.Event()

    def verify_connectivity(self):
        pass

    def get_server_info(self):
        return types.SimpleNamespace(agent="Neo4j/2026.01.4")

    def session(self, **_kw):
        return _Session(self)

    def _query(self, query):
        if self.hold.is_set():
            self.hold.clear()
            self.entered.set()
            self.release.wait(_WAIT)
        if "AS fenced" in query:
            return _Result([_Record({"fenced": 1})])
        if "RETURN ok" in query:
            return _Result([_Record({"ok": True, "holder": "me", "expires": 0})])
        return _Result([_Record({"x": 1})])

    def close(self):
        with self.lock:
            self.open_at_close.append(self.open)


class _Tx:
    def __init__(self, drv):
        self._drv = drv

    def run(self, query, params=None):
        return self._drv._query(query)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class _Session:
    def __init__(self, drv):
        self._drv = drv

    def __enter__(self):
        with self._drv.lock:
            self._drv.open += 1
        return self

    def __exit__(self, *exc):
        with self._drv.lock:
            self._drv.open -= 1

    def run(self, query, params=None):
        return self._drv._query(getattr(query, "text", query))

    def execute_write(self, work):
        return work(_Tx(self._drv))

    def begin_transaction(self, **_kw):
        return _Tx(self._drv)


def _fake_neo4j(drv: _Driver) -> dict[str, types.ModuleType]:
    m = types.ModuleType("neo4j")
    m.__path__ = []
    m.GraphDatabase = types.SimpleNamespace(driver=lambda *a, **kw: drv)
    m.NotificationMinimumSeverity = types.SimpleNamespace(OFF="OFF")
    m.READ_ACCESS, m.WRITE_ACCESS = "READ", "WRITE"
    m.Query = lambda text, timeout=None: types.SimpleNamespace(text=text, timeout=timeout)
    g = types.ModuleType("neo4j.graph")
    g.Node, g.Relationship, g.Path = (type(n, (), {}) for n in ("Node", "Relationship", "Path"))
    m.graph = g
    return {"neo4j": m, "neo4j.graph": g}


class CloseWaitsForInflightTests(unittest.TestCase):
    def setUp(self):
        self.drv = _Driver()
        patcher = mock.patch.dict(sys.modules, _fake_neo4j(self.drv))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.drv.release.set)

    def _open(self, **kw):
        from store.neo4j_backend import Neo4jBackend
        return Neo4jBackend("bolt://fake:7687", user="neo4j", password="x", heartbeat=False, **kw)

    def _close_while_held(self, store, hold_in):
        errors: list[BaseException] = []

        def worker():
            try:
                hold_in()
            except BaseException as exc:   # noqa: BLE001 — 주 스레드에서 다시 본다
                errors.append(exc)

        self.drv.hold.set()
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        self.assertTrue(self.drv.entered.wait(_WAIT), "질의가 드라이버에 닿지 않았다")
        closer = threading.Thread(target=store.close, daemon=True)
        closer.start()
        for _ in range(int(_WAIT / 0.005)):
            if self.drv.open_at_close or getattr(store, "_closing", False):
                break
            threading.Event().wait(0.005)
        self.drv.release.set()
        closer.join(_WAIT)
        t.join(_WAIT)
        self.assertFalse(closer.is_alive(), "닫기가 끝나지 않았다")
        self.assertEqual(errors, [])
        return self.drv.open_at_close

    def test_다른_스레드의_질의가_끝난_뒤에_드라이버를_닫는다(self):
        store = self._open(writer=False)
        self.assertEqual(self._close_while_held(store, lambda: store.run("RETURN 1 AS x")), [0])

    def test_진행_중인_임대_갱신도_기다린다(self):
        from store.neo4j_backend import _LEASE_ACQUIRE
        store = self._open(writer=True)
        self.assertFalse(store.read_only)
        self.assertEqual(self._close_while_held(store, lambda: store._lease(_LEASE_ACQUIRE)), [0])

    def test_닫기가_시작된_뒤의_새_질의는_말하고_거절한다(self):
        from store.neo4j_backend import StoreClosed
        store = self._open(writer=False)
        store.close()
        with self.assertRaises(StoreClosed):
            store.run("RETURN 1 AS x")
        with self.assertRaises(StoreClosed):
            with store.write_batch():
                pass
        self.assertEqual(self.drv.open_at_close, [0])

    def test_묶음_안에서_닫는_스레드는_자기를_기다리지_않는다(self):
        store = self._open(writer=False)
        store.close_wait_s = _WAIT
        done = threading.Event()

        def inside():
            with store.write_batch():
                store.close()
                done.set()

        t = threading.Thread(target=inside, daemon=True)
        t.start()
        self.assertTrue(done.wait(1.0), "묶음 안의 닫기가 자기 자신을 기다렸다")
        t.join(_WAIT)


if __name__ == "__main__":
    unittest.main()
