# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import embedded_backend as eb  # noqa: E402
from store.embedded_backend import (EXCLUSIVE_WAIT_S, _DdlGuard,  # noqa: E402
                                    import_driver)

_DRIVER, _NAME = import_driver()


def _hold_shared(g, entered, release):
    with g.shared():
        entered.set()
        release.wait(30)


class QueuedExclusiveDoesNotStallReads(unittest.TestCase):

    def test_new_read_is_not_held_for_the_whole_long_read(self):
        g = _DdlGuard()
        entered, release, ddl_in = threading.Event(), threading.Event(), threading.Event()
        long_read = threading.Thread(target=_hold_shared, args=(g, entered, release))
        long_read.start()
        entered.wait(5)

        def ddl():
            with g.exclusive(timeout=10):
                ddl_in.set()

        d = threading.Thread(target=ddl)
        d.start()
        while not g._waiting:
            time.sleep(0.01)
        waits = []
        t0 = time.monotonic()
        try:
            with g.shared(timeout=4):
                waits.append(time.monotonic() - t0)
        except eb.DdlGuardTimeout:
            waits.append(time.monotonic() - t0)
        self.assertFalse(ddl_in.is_set(), "DDL ran while the long read still held the guard")
        release.set()
        long_read.join(5)
        d.join(10)
        self.assertTrue(ddl_in.is_set(), "queued DDL never got the store")
        self.assertLess(waits[0], 2.0, f"new read stalled {waits[0]:.2f}s behind a queued DDL")
        self.assertEqual((g._readers, g._owner, g._waiting), (0, None, 0))

    def _continuous_reads(self, g, stop, workers=4, hold=0.05):
        def loop(offset):
            time.sleep(offset)
            while not stop.is_set():
                with g.shared(timeout=EXCLUSIVE_WAIT_S):
                    time.sleep(hold)
        ts = [threading.Thread(target=loop, args=(i * hold / workers,)) for i in range(workers)]
        for t in ts:
            t.start()
        return ts

    def test_exclusive_is_not_starved_by_continuous_reads(self):
        g = _DdlGuard()
        stop = threading.Event()
        ts = self._continuous_reads(g, stop)
        time.sleep(0.3)
        t0 = time.monotonic()
        try:
            with g.exclusive(timeout=EXCLUSIVE_WAIT_S):
                waited = time.monotonic() - t0
                self.assertEqual(g._readers, 0)
        finally:
            stop.set()
            for t in ts:
                t.join(10)
        self.assertLess(waited, 2.0)

    def test_exclusive_gets_through_after_a_long_read_under_continuous_reads(self):
        g = _DdlGuard()
        stop, entered, release = threading.Event(), threading.Event(), threading.Event()
        long_read = threading.Thread(target=_hold_shared, args=(g, entered, release))
        long_read.start()
        entered.wait(5)
        ts = self._continuous_reads(g, stop)
        threading.Timer(3.0, release.set).start()
        t0 = time.monotonic()
        try:
            with g.exclusive(timeout=EXCLUSIVE_WAIT_S):
                waited = time.monotonic() - t0
        finally:
            stop.set()
            release.set()
            for t in ts + [long_read]:
                t.join(10)
        self.assertGreaterEqual(waited, 2.9)
        self.assertLess(waited, 3.0 + 2.5, f"DDL waited {waited:.2f}s after the long read ended")

    def test_exclusive_is_not_starved_by_overlapping_long_reads(self):
        g = _DdlGuard()
        stop = threading.Event()

        ts = []

        def arrivals():
            while not stop.is_set():
                t = threading.Thread(target=lambda: self._one_read(g, 1.5))
                t.start()
                ts.append(t)
                time.sleep(0.5)

        feeder = threading.Thread(target=arrivals)
        feeder.start()
        time.sleep(2.0)
        t0 = time.monotonic()
        try:
            with g.exclusive(timeout=8):
                waited = time.monotonic() - t0
                self.assertEqual(g._readers, 0)
        except eb.DdlGuardTimeout:
            waited = time.monotonic() - t0
            self.fail(f"DDL starved for {waited:.2f}s behind overlapping reads")
        finally:
            stop.set()
            feeder.join(10)
            for t in ts:
                t.join(10)
        self.assertLess(waited, 4.0)
        self.assertEqual((g._readers, g._batch, g._waiting), (0, 0, 0))

    @staticmethod
    def _one_read(g, hold):
        try:
            with g.shared(timeout=EXCLUSIVE_WAIT_S):
                time.sleep(hold)
        except eb.DdlGuardTimeout:
            pass

    def test_timed_out_exclusive_leaves_no_barrier(self):
        g = _DdlGuard()
        entered, release = threading.Event(), threading.Event()
        t = threading.Thread(target=_hold_shared, args=(g, entered, release))
        t.start()
        entered.wait(5)
        with self.assertRaises(eb.DdlGuardTimeout):
            with g.exclusive(timeout=1.5):
                pass
        self.assertEqual(g._waiting, 0)
        release.set()
        t.join(5)
        with g.exclusive(timeout=1):
            pass


@unittest.skipIf(_DRIVER is None, "embedded driver (ladybug) not installed")
class RequestReadsDuringQueuedDdlE2E(unittest.TestCase):

    def _run(self, mode):
        from api.server import VincApp
        from store import request_timing
        from store.backend import open_store
        from store.config import load_config
        tmp = tempfile.mkdtemp()
        env = {"MEMORY_STORE_BACKEND": "embedded",
               "MEMORY_DATA_DIR": os.path.join(tmp, "store"),
               "VINC_PK_NAMESPACED": mode}
        with mock.patch.dict(os.environ, env), mock.patch.object(eb, "REQUEST_WAIT_S", 2.0):
            store = open_store(load_config())
            store.provision(dim=4)
            app = VincApp(store=store, quiet_boot=True)
            out, ddl = [], {}

            def read(fn):
                with request_timing.capture() as c:
                    status, _ = app._read(fn)
                out.append((status, c.values.get("ddl_shared_wait", 0.0)))

            def long_fn(r):
                r.run("RETURN 1")
                time.sleep(3.5)

            def ddl_job():
                t0 = time.monotonic()
                with eb.DDL_GUARD.exclusive():
                    ddl["wait"] = time.monotonic() - t0

            try:
                lt = threading.Thread(target=read, args=(long_fn,))
                lt.start()
                time.sleep(0.3)
                dt = threading.Thread(target=ddl_job)
                dt.start()
                time.sleep(0.2)
                ts = []
                for _ in range(10):
                    t = threading.Thread(target=read,
                                         args=(lambda r: r.run("MATCH (c:Chunk) RETURN count(c) AS n"),))
                    t.start()
                    ts.append(t)
                    time.sleep(0.25)
                for t in ts + [lt, dt]:
                    t.join(30)
            finally:
                store.close()
        return out, ddl

    def test_reads_do_not_stall_or_503_behind_a_queued_ddl(self):
        for mode in ("off", "on"):
            with self.subTest(VINC_PK_NAMESPACED=mode):
                out, ddl = self._run(mode)
                short = out[1:] if len(out) == 11 else out
                busy = sum(1 for s, _ in out if s == 503)
                worst = max(w for _, w in short)
                self.assertEqual(busy, 0, f"{busy} reads got 503 store_busy")
                self.assertLess(worst, 1500.0, f"a read waited {worst:.0f}ms for the guard")
                self.assertIn("wait", ddl)
                self.assertLess(ddl["wait"], EXCLUSIVE_WAIT_S)


if __name__ == "__main__":
    unittest.main()
