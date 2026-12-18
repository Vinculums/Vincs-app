from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_durable_chunks import _Env, _FakeStore         # noqa: E402

from api import jobs as jobs_mod                          # noqa: E402
from store import chunk_store as cs                       # noqa: E402
from store import durable_generation as dg               # noqa: E402
from store import persistence                            # noqa: E402


class _Gate:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.real = cs._write_chunk
        self.stop = threading.Event()

    def __call__(self, *a, **kw):
        self.entered.set()
        if not self.release.wait(10):
            raise OSError("gate never released")
        if self.stop.is_set():
            raise cs.ChunkError("upload stopped")
        return self.real(*a, **kw)


class BackgroundChunkPublish(_Env):
    chunks = "1"

    def setUp(self):
        super().setUp()
        self.store = _FakeStore(self.live)
        self.ack = persistence.DurableAck(lambda: self.store, self.live)
        for data in (b"+before", b"+before2"):
            self.store.write(data)
            self.ack(mock.Mock(kind="write"), None)
        self.acked = self.live_bytes()
        self.gate = _Gate()
        patcher = mock.patch.object(cs, "_write_chunk", self.gate)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.gate.release.set)

    def _begin(self, **kw):
        state = self.ack.begin_chunks(**kw)
        self.assertEqual("started", state)
        self.assertTrue(self.gate.entered.wait(5))
        self.assertTrue(self.ack.pending())

    def _lines(self):
        return [json.loads(line.split(" ", 1)[1]) for line in self.err.getvalue().splitlines()
                if line.startswith(persistence.DurableAck.LOG_PREFIX)]

    def test_the_upload_runs_after_begin_returns_and_the_chunk_line_reports_the_hold(self):
        self._begin()
        self.store.write(b"+during")
        self.assertEqual(self.acked, self.restored())
        self.gate.release.set()
        self.assertTrue(self.ack.wait_background(10))
        self.assertEqual("ok", self.ack.background_state)
        line = self._lines()[-1]
        self.assertEqual("chunk", line["kind"])
        self.assertIn("queue_held_ms", line)
        self.assertLessEqual(line["queue_held_ms"], line["total_ms"])

    def test_a_write_during_the_upload_is_published_by_its_ack_not_skipped(self):
        self._begin()
        self.store.write(b"+during")
        self.gate.release.set()
        self.ack.wait_background(10)
        self.ack(mock.Mock(kind="write"), None)
        self.assertEqual("wal", self.ack.last)
        self.assertEqual(self.live_bytes(), self.restored())

    def test_an_ack_during_the_upload_waits_so_two_publishes_never_overlap(self):
        self._begin()
        self.store.write(b"+during")
        done = threading.Event()

        def acker():
            self.ack(mock.Mock(kind="write"), None)
            done.set()
        thread = threading.Thread(target=acker)
        thread.start()
        self.assertFalse(done.wait(0.5))
        self.assertTrue(self.ack.pending())
        self.gate.release.set()
        thread.join(10)
        self.assertTrue(done.is_set())
        self.assertEqual(self.live_bytes(), self.restored())

    def test_a_second_begin_while_one_runs_is_refused(self):
        self._begin()
        self.assertTrue(self.ack.begin_chunks().startswith("busy"))
        self.gate.release.set()
        self.ack.wait_background(10)

    def test_a_stopped_upload_leaves_acked_writes_restorable_and_the_next_ack_publishes(self):
        self._begin(stop=self.gate.stop.is_set)
        self.store.write(b"+during")
        self.gate.stop.set()
        self.gate.release.set()
        self.ack.wait_background(10)
        self.assertTrue(self.ack.background_state.startswith("error"))
        self.assertEqual(self.acked, self.restored())
        self.gate.stop.clear()
        self.ack(mock.Mock(kind="write"), None)
        self.assertEqual("full", self.ack.last)
        self.assertEqual(self.live_bytes(), self.restored())


class CrashDuringBackgroundPublish(_Env):
    chunks = "1"

    def _run(self, target, attr):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        for data in (b"+acked", b"+acked2"):
            store.write(data)
            ack(mock.Mock(kind="write"), None)
        acked = self.live_bytes()
        crashed = threading.Event()
        real = getattr(target, attr)

        def boom(*a, **kw):
            real(*a, **kw)
            crashed.set()
            raise OSError("crash")
        with mock.patch.object(target, attr, boom):
            self.assertEqual("started", ack.begin_chunks())
            store.write(b"+during")
            ack.wait_background(10)
        self.assertTrue(crashed.is_set())
        self.assertEqual(acked, self.restored())
        ack(mock.Mock(kind="write"), None)
        self.assertEqual(self.live_bytes(), self.restored())

    def test_mid_upload(self):
        self._run(cs, "_write_chunk")

    def test_after_chunks_before_manifest(self):
        self._run(cs, "write_manifest")

    def test_after_manifest_before_commit(self):
        self._run(dg, "_write_marker")


class _Recorder:
    def __init__(self):
        self.blocked = True
        self.acked: list[str] = []

    def defer(self, job, result):
        return self.blocked

    def ack(self, job, result):
        self.acked.append(job.kind)


class ParkedAcks(unittest.TestCase):
    def setUp(self):
        self.rec = _Recorder()
        self.q = jobs_mod.JobQueue(on_before_done=self.rec.ack, defer_ack=self.rec.defer)
        self.addCleanup(self.q.shutdown, drain=False)

    def _wait(self, cond):
        deadline = time.monotonic() + 5
        while not cond() and time.monotonic() < deadline:
            time.sleep(0.01)
        return cond()

    def test_writes_keep_running_while_their_acks_wait_and_acks_keep_order(self):
        ran = []
        first = self.q.submit("w1", lambda: ran.append(1) or {"n": 1}, owner=None)
        second = self.q.submit("w2", lambda: ran.append(2) or {"n": 2}, owner=None)
        self.assertTrue(self._wait(lambda: ran == [1, 2]))
        self.assertEqual(jobs_mod.RUNNING, first.status)
        self.assertEqual(jobs_mod.RUNNING, second.status)
        self.assertIsNone(first.result)
        self.assertFalse(first._done.is_set())
        self.rec.blocked = False
        self.q.wake()
        self.assertTrue(first._done.wait(5) and second._done.wait(5))
        self.assertEqual(["w1", "w2"], self.rec.acked)
        self.assertEqual(jobs_mod.DONE, first.status)
        self.assertEqual({"n": 2}, second.result)

    def test_a_failed_parked_ack_is_an_uncertain_commit(self):
        def fail(job, result):
            raise RuntimeError("commit uncertain")
        self.q._on_before_done = fail
        job = self.q.submit("w", lambda: {"ok": True}, owner=None)
        self.assertTrue(self._wait(lambda: len(self.q._parked) == 1))
        self.rec.blocked = False
        self.q.wake()
        self.assertTrue(job._done.wait(5))
        self.assertEqual(jobs_mod.ERROR, job.status)
        self.assertTrue(job.write_may_have_applied)

    def test_read_only_kinds_are_never_parked(self):
        job = self.q.submit(next(iter(jobs_mod.READ_ONLY_KINDS)), lambda: {"ok": True},
                            owner=None)
        self.assertTrue(job._done.wait(5))
        self.assertEqual(jobs_mod.DONE, job.status)

    def test_drain_waits_for_parked_acks(self):
        job = self.q.submit("w", lambda: {"ok": True}, owner=None)
        self.assertTrue(self._wait(lambda: len(self.q._parked) == 1))
        threading.Timer(0.3, lambda: (setattr(self.rec, "blocked", False), self.q.wake())).start()
        self.q.shutdown(drain=True)
        self.assertEqual(jobs_mod.DONE, job.status)


class ServerSnapshotStartsInBackground(_Env):
    chunks = "1"

    def setUp(self):
        super().setUp()
        from api.server import VincApp
        from store.config import load_config
        self.store = _FakeStore(self.live)
        self.store.close = lambda: None
        self.app = VincApp(load_config({"data_dir": self.live}), store=None)
        self.app.store = self.store
        self.app._durable = persistence.DurableAck(lambda: self.app.store, self.live)
        self.app._conversion_durable = self.app._durable
        self.gate = _Gate()
        patcher = mock.patch.object(cs, "_write_chunk", self.gate)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.gate.release.set)

    def test_the_periodic_snapshot_returns_once_staged_and_the_final_one_waits(self):
        self.assertEqual("started", self.app._maybe_snapshot(force=True))
        self.assertEqual("publishing", self.app._snapshots.last_state)
        self.assertTrue(self.gate.entered.wait(5))
        self.assertIsNone(self.app._maybe_snapshot(force=True))
        job = mock.Mock(kind="write")
        self.assertTrue(self.app._ack_waits_on_publish(job, {}))
        threading.Timer(0.3, self.gate.release.set).start()
        with mock.patch("api.server.save_snapshot", return_value="ok"):
            self.assertEqual("ok", self.app._maybe_snapshot(force=True, final=True))
        self.assertEqual("ok", self.app._durable.background_state)
        self.assertFalse(self.app._ack_waits_on_publish(job, {}))

    def test_an_ack_at_shutdown_after_a_stopped_publish_is_uncertain(self):
        self.assertEqual("started", self.app._maybe_snapshot(force=True))
        self.store.write(b"+during")
        self.app._closing.set()
        self.gate.release.set()
        self.app._durable.wait_background(10)
        with self.assertRaises(persistence.DurableAckError):
            self.app._ack_before_done(mock.Mock(kind="write"), {})


if __name__ == "__main__":
    unittest.main()
