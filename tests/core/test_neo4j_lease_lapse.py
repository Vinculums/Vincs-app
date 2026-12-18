# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import sys
import threading
import time
import types
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_WAIT = 5.0
_TTL = 0.3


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

    def consume(self):
        return None


class _Driver:
    def __init__(self):
        self.lock = threading.Lock()
        self.lease = "ok"
        self.fence_ok = True
        self.dup_count = 0
        self.constraint_created = False
        self.session_modes: list[str] = []
        self.queries: list[str] = []
        self.commits = 0
        self.rollbacks = 0
        self.hold = threading.Event()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.acquires = 0

    def verify_connectivity(self):
        pass

    def get_server_info(self):
        return types.SimpleNamespace(agent="Neo4j/2026.01.4")

    def session(self, **kw):
        mode = kw.get("default_access_mode")
        if mode is not None:
            with self.lock:
                self.session_modes.append(mode)
        return _Session(self, mode=mode)

    def _query(self, query):
        with self.lock:
            self.queries.append(query)
        if self.hold.is_set() and "RETURN ok" not in query and "AS fenced" not in query:
            self.hold.clear()
            self.entered.set()
            self.release.wait(_WAIT)
        if "CREATE CONSTRAINT" in query:
            if self.dup_count > 0:
                raise RuntimeError("IndexEntryConflict: duplicate key 'writer'")
            self.constraint_created = True
            return _Result([])
        if "AS removed" in query:
            removed = self.dup_count
            self.dup_count = 0
            return _Result([_Record({"removed": removed})])
        if "SHOW CONSTRAINTS" in query:
            return _Result([_Record({"name": "vinc_writer_lease_key"})] if self.constraint_created else [])
        if "AS fenced" in query:
            ok = self.fence_ok and self.lease != "taken"
            return _Result([_Record({"fenced": 1 if ok else 0})])
        if "RETURN ok" in query:
            with self.lock:
                self.acquires += 1
            if self.lease == "error":
                raise ConnectionError("network blip")
            ok = self.lease == "ok"
            return _Result([_Record({"ok": ok, "holder": "me" if ok else "other", "expires": 0})])
        return _Result([_Record({"x": 1})])

    def releases(self) -> int:
        with self.lock:
            return sum(1 for q in self.queries if "SET l.expires = 0" in q)

    def writes(self) -> list[str]:
        with self.lock:
            return [q for q in self.queries if q.startswith("CREATE (:Probe")]

    def close(self):
        pass


class _Tx:
    def __init__(self, drv):
        self._drv = drv

    def run(self, query, params=None):
        return self._drv._query(query)

    def commit(self):
        self._drv.commits += 1

    def rollback(self):
        self._drv.rollbacks += 1

    def close(self):
        pass


class _Session:
    def __init__(self, drv, *, mode=None):
        self._drv = drv
        self.mode = mode

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def close(self):
        pass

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


class _Base(unittest.TestCase):
    def setUp(self):
        self.drv = _Driver()
        patcher = mock.patch.dict(sys.modules, _fake_neo4j(self.drv))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.drv.release.set)

    def _open(self, **kw):
        from store.neo4j_backend import Neo4jBackend
        kw.setdefault("heartbeat", False)
        kw.setdefault("lease_ttl_s", _TTL)
        store = Neo4jBackend("bolt://fake:7687", user="neo4j", password="x", **kw)
        self.addCleanup(store.close)
        return store

    def _lapse(self, store):
        self.drv.lease = "error"
        with self.assertRaises(ConnectionError):
            store.try_acquire()
        time.sleep(_TTL + 0.1)


class LeaseLapseTests(_Base):
    def test_갱신_없이_만료를_넘기면_모든_쓰기_길이_거절한다(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open()
        store.run("CREATE (:Probe {v: 0})")
        commits_before = self.drv.commits
        self._lapse(store)
        self.assertFalse(store.writer_state()["writer"])
        with self.assertRaises(StoreReadOnly):
            store.run("CREATE (:Probe {v: 1})")
        self.assertEqual(store.run("RETURN 1 AS x"), [{"x": 1}])
        with self.assertRaises(StoreReadOnly):
            with store.write_batch():
                store.run("CREATE (:Probe {v: 2})")
        with self.assertRaises(StoreReadOnly):
            with store.tx() as t:
                t.run("CREATE (:Probe {v: 3})")
        self.assertEqual(self.drv.writes(), ["CREATE (:Probe {v: 0})"])
        self.assertEqual(self.drv.commits, commits_before)

    def test_갱신이_성공하면_다시_쓴다(self):
        store = self._open()
        self._lapse(store)
        self.drv.lease = "ok"
        self.assertTrue(store.try_acquire())
        self.assertTrue(store.writer_state()["writer"])
        store.run("CREATE (:Probe {v: 1})")
        with store.tx() as t:
            t.run("CREATE (:Probe {v: 2})")
        self.assertEqual(len(self.drv.writes()), 2)

    def test_만료_전에는_갱신이_한_번_실패해도_쓴다(self):
        store = self._open(lease_ttl_s=30.0)
        self.drv.lease = "error"
        with self.assertRaises(ConnectionError):
            store.try_acquire()
        store.run("CREATE (:Probe {v: 1})")
        self.assertEqual(len(self.drv.writes()), 1)

    def test_묶음_안에서_만료되면_커밋하지_않는다(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open()
        with self.assertRaises(StoreReadOnly):
            with store.write_batch():
                store.run("CREATE (:Probe {v: 1})")
                self._lapse(store)
        self.assertEqual(self.drv.commits, 0)
        self.assertEqual(self.drv.rollbacks, 1)


class TxWriterStateTests(_Base):
    def test_트랜잭션_도중_만료되면_실행과_커밋을_거절한다(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open()
        with self.assertRaises(StoreReadOnly):
            with store.tx() as t:
                t.run("CREATE (:Probe {v: 1})")
                self._lapse(store)
                t.run("CREATE (:Probe {v: 2})")
        t2 = store.tx()
        self.drv.lease = "ok"
        store.try_acquire()
        t2.__enter__()
        t2.run("CREATE (:Probe {v: 3})")
        self._lapse(store)
        with self.assertRaises(StoreReadOnly):
            t2.commit()
        self.assertEqual(self.drv.commits, 0)
        self.assertEqual(self.drv.rollbacks, 2)

    def test_임대를_잃으면_열린_트랜잭션도_쓰지_못한다(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open(lease_ttl_s=30.0)
        with store.tx() as t:
            self.drv.lease = "taken"
            self.assertFalse(store.try_acquire())
            with self.assertRaises(StoreReadOnly):
                t.run("CREATE (:Probe {v: 1})")
            self.assertEqual(t.run("RETURN 1 AS x"), [{"x": 1}])
        self.assertEqual(self.drv.writes(), [])

    def test_읽기만_한_트랜잭션은_만료_뒤에도_커밋한다(self):
        store = self._open()
        with store.tx() as t:
            t.run("RETURN 1 AS x")
            self._lapse(store)
        self.assertEqual(self.drv.commits, 1)


class CloseLeaseTests(_Base):
    def test_다른_스레드의_질의가_남으면_임대를_풀지_않고_만료에_맡긴다(self):
        store = self._open(lease_ttl_s=30.0)
        store.close_wait_s = 0.2
        self.drv.hold.set()
        t = threading.Thread(target=lambda: store.run("RETURN 1 AS x"), daemon=True)
        t.start()
        self.assertTrue(self.drv.entered.wait(_WAIT))
        err = io.StringIO()
        with redirect_stderr(err):
            store.close()
        self.drv.release.set()
        t.join(_WAIT)
        self.assertEqual(self.drv.releases(), 0)
        self.assertIn("expire", err.getvalue())

    def test_남은_질의가_없으면_임대를_바로_푼다(self):
        store = self._open(lease_ttl_s=30.0)
        store.close()
        self.assertEqual(self.drv.releases(), 1)


class LeaseUniqueBeforeAcquireTests(_Base):
    def test_쓰는_쪽은_임대를_잡기_전에_유일_제약부터_만든다(self):
        self._open(lease_ttl_s=30.0)
        first = [i for i, q in enumerate(self.drv.queries) if "RETURN ok" in q][0]
        made = [i for i, q in enumerate(self.drv.queries)
                if q.startswith("CREATE CONSTRAINT vinc_writer_lease_key IF NOT EXISTS")]
        self.assertTrue(made and made[0] < first, self.drv.queries)

    def test_읽기_전용으로_열면_제약을_만들지_않는다(self):
        self._open(writer=False)
        self.assertEqual(self.drv.queries, [])


class HeartbeatRetakeTests(_Base):
    def test_임대를_잃은_뒤에도_박동이_다시_잡는다(self):
        store = self._open(heartbeat=True, lease_ttl_s=0.6)
        self.drv.lease = "taken"
        deadline = time.monotonic() + _WAIT
        while store.writer_state()["writer"] and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(store.writer_state()["writer"])
        self.drv.lease = "ok"
        while not store.writer_state()["writer"] and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(store.writer_state()["writer"])
        store.run("CREATE (:Probe {v: 1})")


class ServerFenceAndCleanupTests(_Base):
    def test_server_fence_aborts_run_batch_and_tx_when_lease_expired_on_server(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open(lease_ttl_s=30.0)
        self.drv.fence_ok = False
        commits_before = self.drv.commits
        rollbacks_before = self.drv.rollbacks
        with self.assertRaises(StoreReadOnly):
            store.run("CREATE (:Probe {v: 1})")
        self.assertEqual(self.drv.commits, commits_before)
        self.assertGreater(self.drv.rollbacks, rollbacks_before)
        self.assertFalse(store.writer_state()["writer"])

        self.drv.fence_ok = True
        self.assertTrue(store.try_acquire())
        self.drv.fence_ok = False
        commits_before = self.drv.commits
        with self.assertRaises(StoreReadOnly):
            with store.write_batch():
                store.run("CREATE (:Probe {v: 2})")
        self.assertEqual(self.drv.commits, commits_before)

        self.drv.fence_ok = True
        self.assertTrue(store.try_acquire())
        commits_before = self.drv.commits
        with self.assertRaises(StoreReadOnly):
            with store.tx() as tx:
                tx.run("CREATE (:Probe {v: 3})")
                self.drv.fence_ok = False
        self.assertEqual(self.drv.commits, commits_before)

    def test_duplicate_lease_nodes_are_cleaned_up_before_retrying_constraint(self):
        self.drv.dup_count = 2
        buf = io.StringIO()
        with redirect_stderr(buf):
            store = self._open(lease_ttl_s=30.0)
        self.assertTrue(self.drv.constraint_created)
        self.assertEqual(self.drv.dup_count, 0)
        self.assertIn("removed 2 duplicate writer lease", buf.getvalue())
        self.assertTrue(store.writer_state()["writer"])

    def test_tx_opened_during_lease_lapse_never_writes_even_after_reacquire(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open(lease_ttl_s=0.3)
        self._lapse(store)
        with store.tx() as tx:
            self.assertEqual(self.drv.session_modes[-1], "READ")
            self.drv.lease = "ok"
            self.assertTrue(store.try_acquire())
            self.assertTrue(tx.read_only)
            with self.assertRaises(StoreReadOnly):
                tx.run("CREATE (:Probe {v: 9})")
        with store.tx() as tx2:
            self.assertEqual(self.drv.session_modes[-1], "WRITE")
            self.assertFalse(tx2.read_only)
            tx2.run("CREATE (:Probe {v: 10})")

    def test_close_while_busy_bounds_shutdown_skips_release_and_records_aborted(self):
        store = self._open(lease_ttl_s=30.0)
        store.close_wait_s = 0.05
        self.drv.hold.set()
        err: list[BaseException] = []

        def _worker():
            try:
                store.run("RETURN 1 AS x")
            except BaseException as exc:  # noqa: BLE001
                err.append(exc)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        self.assertTrue(self.drv.entered.wait(_WAIT))
        buf = io.StringIO()
        with redirect_stderr(buf):
            store.close()
        self.drv.release.set()
        t.join(_WAIT)
        self.assertEqual(err, [])
        self.assertEqual(store.close_aborted_queries, 1)
        self.assertEqual(self.drv.releases(), 0)
        self.assertIn("closing driver to bound shutdown", buf.getvalue())

    def test_fence_query_locks_before_where_and_dedup_returns_single_row(self):
        from store.neo4j_backend import _lease_dedup, _lease_fence
        self.assertLess(_lease_fence.index("SET l._touch"), _lease_fence.index("WHERE l.holder = $h"))
        self.assertIn("RETURN count(dup) AS removed", _lease_dedup)
        self.assertNotIn("size(nodes) - 1", _lease_dedup)

    def test_fence_refuses_when_read_only_flips_mid_transaction(self):
        from store.neo4j_backend import StoreReadOnly
        store = self._open(lease_ttl_s=30.0)
        orig_run = self.drv.session

        def _flip_session(*args, **kwargs):
            sess = orig_run(*args, **kwargs)
            orig_begin = sess.begin_transaction

            def _begin(**kw):
                tx = orig_begin(**kw)
                orig_tx_run = tx.run

                def _tx_run(q, p=None):
                    out = orig_tx_run(q, p)
                    if "ProbeFlip" in q:
                        store.read_only = True
                    return out

                tx.run = _tx_run
                return tx

            sess.begin_transaction = _begin
            return sess

        self.drv.session = _flip_session
        commits_before = self.drv.commits
        with self.assertRaises(StoreReadOnly):
            store.run("CREATE (:ProbeFlip {v: 1})")
        self.assertEqual(self.drv.commits, commits_before)

    def test_neo4j_read_procedures_show_and_ddl_do_not_fence(self):
        store = self._open(lease_ttl_s=30.0)
        read_queries = [
            "SHOW INDEXES YIELD name, type RETURN name, type",
            "CALL db.index.fulltext.queryNodes('idx', 'q') YIELD node, score RETURN node, score",
            "CALL db.index.vector.queryNodes('idx', 5, [0.1]) YIELD node, score RETURN node, score",
            "CALL db.labels() YIELD label RETURN label",
            "CALL db.schema.nodeTypeProperties() YIELD nodeType, propertyName RETURN nodeType, propertyName",
            "CALL db.awaitIndexes(60)",
        ]
        fences_before = sum(1 for q in self.drv.queries if "AS fenced" in q)
        for q in read_queries:
            store.run(q)
        fences_after_reads = sum(1 for q in self.drv.queries if "AS fenced" in q)
        self.assertEqual(fences_after_reads, fences_before)

        ddl_queries = [
            "CREATE INDEX tmp_idx IF NOT EXISTS FOR (n:Probe) ON (n.x)",
            "/* comment */ DROP CONSTRAINT tmp_c IF EXISTS",
            "ALTER DATABASE neo4j SET ACCESS READ WRITE",
            "CALL { MATCH (n:Probe) DELETE n } IN TRANSACTIONS OF 100 ROWS",
            "MATCH (n) WHERE NOT n:_VincWriterLease CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS",
        ]
        for q in ddl_queries:
            store.run(q)
            with store.write_batch():
                store.run(q)
            with store.tx() as tx:
                tx.run(q)
        fences_after_ddl = sum(1 for q in self.drv.queries if "AS fenced" in q)
        self.assertEqual(fences_after_ddl, fences_before)

        commits_before_implicit = self.drv.commits
        store.run("MATCH (n) WHERE NOT n:_VincWriterLease CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS")
        self.assertEqual(self.drv.commits, commits_before_implicit)
        self.assertEqual(sum(1 for q in self.drv.queries if "AS fenced" in q), fences_before)

        for q in (
            "CREATE (:Probe {note: 'CALL (n) { DELETE n } IN TRANSACTIONS OF 100 ROWS'})",
            "CREATE (:Probe {v: 1}) // CALL { DELETE n } IN TRANSACTIONS",
        ):
            fences_now = sum(1 for item in self.drv.queries if "AS fenced" in item)
            commits_now = self.drv.commits
            store.run(q)
            self.assertEqual(sum(1 for item in self.drv.queries if "AS fenced" in item), fences_now + 1)
            self.assertEqual(self.drv.commits, commits_now + 1)


if __name__ == "__main__":
    unittest.main()
