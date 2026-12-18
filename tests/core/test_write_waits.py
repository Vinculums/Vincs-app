# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import write_waits as W  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.lines: list[str] = []
        self.w = W.WriteWaits(self.clock, log=self.lines.append)

    def test_대기는_앞에서_돈_일로_나뉜다(self):
        w, c = self.w, self.clock
        embed, save = object(), object()
        w.enqueued(embed, "embed.apply", sync=False)
        w.started(embed)
        c.t = 0.2
        w.enqueued(save, "doc.put", sync=True)
        c.t = 1.0
        w.finished(embed, ok=True)
        with w.blocking():
            c.t = 1.3
        w.started(save)
        c.t = 1.35
        w.finished(save, ok=False)
        snap = w.snapshot()
        pairs = {(b["waiting"], b["behind"]): b["total_ms"] for b in snap["blockers"]}
        self.assertAlmostEqual(pairs[("doc.put", "embed.apply")], 800.0, places=3)
        self.assertAlmostEqual(pairs[("doc.put", W.IDLE_TICK)], 300.0, places=3)
        put = snap["kinds"]["doc.put"]
        self.assertEqual((put["sync"], put["polled"], put["errors"]), (1, 0, 1))
        self.assertAlmostEqual(put["wait"]["max_ms"], 1100.0, places=3)
        self.assertEqual(put["wait"]["p95_le_ms"], 2000.0)
        self.assertEqual(snap["kinds"]["embed.apply"]["polled"], 1)
        self.assertEqual(snap["queue"], {"waiting_now": 0, "running": None})

    def test_기다리는_잡이_없으면_틱은_세지_않는다(self):
        with self.w.blocking():
            self.clock.t = 5.0
        self.assertNotIn(W.IDLE_TICK, self.w.snapshot()["kinds"])

    def test_시간_초과와_store_busy_와_DDL_보유를_센다(self):
        self.w.timed_out("doc.put")
        self.w.store_busy("read")
        self.w.store_busy("read")
        token = W.current_kind.set("embed.apply")
        try:
            self.w.ddl_held(548.0)
        finally:
            W.current_kind.reset(token)
        self.w.ddl_held(12.0)
        snap = self.w.snapshot()
        self.assertEqual(snap["kinds"]["doc.put"]["timeouts"], 1)
        self.assertEqual(snap["store_busy"], {"read": 2})
        self.assertEqual(snap["ddl_exclusive_hold"]["embed.apply"]["max_ms"], 548.0)
        self.assertIn(W.OUTSIDE_QUEUE, snap["ddl_exclusive_hold"])

    def test_종류가_넘치면_other_로_접힌다(self):
        for i in range(W.MAX_KINDS + 10):
            t = object()
            self.w.enqueued(t, f"k{i}", sync=False)
            self.w.started(t)
            self.w.finished(t, ok=True)
        kinds = self.w.snapshot()["kinds"]
        self.assertLessEqual(len(kinds), W.MAX_KINDS + 1)
        self.assertIn(W.OTHER, kinds)

    def test_로그는_한_시간에_한_줄이다(self):
        self.assertFalse(self.w.maybe_log())
        self.clock.t = W.LOG_EVERY_S + 1
        self.assertTrue(self.w.maybe_log())
        self.assertFalse(self.w.maybe_log())
        self.assertTrue(self.w.maybe_log(force=True))
        self.assertEqual(len(self.lines), 2)
        prefix, body = self.lines[0].split(" ", 1)
        self.assertEqual(prefix, W.LOG_PREFIX)
        self.assertIn("kinds", json.loads(body))

    def test_로그는_켜기_전에는_내지_않는다(self):
        quiet = W.WriteWaits(self.clock)
        self.clock.t = W.LOG_EVERY_S * 3
        self.assertFalse(quiet.maybe_log(force=True))
        quiet.enable_log(self.lines.append)
        self.assertTrue(quiet.maybe_log(force=True))


class QueueTests(unittest.TestCase):
    def test_긴_잡_뒤에_넣은_저장이_그_쌍으로_잡힌다(self):
        from api.jobs import JobQueue
        waits = W.WriteWaits(log=lambda line: None)
        q = JobQueue(waits=waits)
        try:
            gate = threading.Event()
            started = threading.Event()

            def long_job():
                started.set()
                gate.wait(5)
                return {}

            q.submit("embed.apply", long_job)
            self.assertTrue(started.wait(5))
            timer = threading.Timer(0.15, gate.set)
            timer.start()
            q.run_sync("doc.put", lambda: {"ok": True}, timeout=5)
            timer.join()
        finally:
            q.shutdown()
        snap = waits.snapshot()
        pair = next(b for b in snap["blockers"]
                    if (b["waiting"], b["behind"]) == ("doc.put", "embed.apply"))
        self.assertGreaterEqual(pair["total_ms"], 100.0)
        self.assertEqual(snap["kinds"]["doc.put"]["sync"], 1)
        self.assertEqual(snap["kinds"]["embed.apply"]["polled"], 1)

    def test_잡_안의_DDL_배타는_그_잡의_종류로_센다(self):
        from api.jobs import JobQueue
        waits = W.WriteWaits(log=lambda line: None)
        q = JobQueue(waits=waits)
        try:
            q.run_sync("search.index", lambda: (waits.ddl_held(5.0), {})[1], timeout=5)
        finally:
            q.shutdown()
        self.assertIn("search.index", waits.snapshot()["ddl_exclusive_hold"])


if __name__ == "__main__":
    unittest.main()
