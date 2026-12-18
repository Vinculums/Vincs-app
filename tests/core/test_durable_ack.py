# -*- coding: utf-8 -*-
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api.jobs import ERROR, JobError, JobQueue          # noqa: E402
from api.server import VincApp                         # noqa: E402
from store import durable_generation as dg             # noqa: E402
from store import embedded_backend as eb               # noqa: E402
from store import persistence                          # noqa: E402
from store import step_timing                          # noqa: E402
from store.config import load_config                   # noqa: E402


class _FakeStore:

    def __init__(self, live: str):
        self.live = live
        self.snapshots = 0
        Path(live).write_bytes(b"BASE")

    def write(self, data: bytes) -> dict:
        with open(self.live + ".wal", "ab") as f:
            f.write(data)
        return {"ok": True}

    def snapshot(self, dest_dir: str) -> str:
        self.snapshots += 1
        wal = Path(self.live + ".wal")
        if wal.exists():
            Path(self.live).write_bytes(Path(self.live).read_bytes() + wal.read_bytes())
            wal.unlink()
        dest = os.path.join(dest_dir, os.path.basename(self.live))
        shutil.copy2(self.live, dest)
        return dest


class _Env(unittest.TestCase):
    durable = "on"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.live = str(self.tmp / "local" / "db")
        self.snap = str(self.tmp / "share" / "db")
        self.root = persistence.generations_root(self.snap)
        os.makedirs(os.path.dirname(self.live))
        os.makedirs(os.path.dirname(self.snap))
        env = mock.patch.dict(os.environ, {"VINC_STORE_SNAPSHOT": self.snap,
                                           "VINC_TOPIC_CONVERSION": "0",
                                           persistence.DURABLE_ENV: self.durable})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(persistence.REVISION_ENV, None)

    def _queue(self, store):
        ack = persistence.DurableAck(lambda: store, self.live)
        jq = JobQueue(on_before_done=ack)
        self.addCleanup(jq.shutdown, drain=False)
        return ack, jq


class Wiring(_Env):
    def test_conversion_flag_wires_only_conversion_mutation_ack(self):
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1"}):
            app = VincApp(load_config({"data_dir": self.live}), store=None)
            self.addCleanup(app.jobs.shutdown, drain=False)
            self.assertIsNone(app._durable)
            self.assertIsNotNone(app._conversion_durable)
            app._conversion_durable = mock.Mock()
            app.jobs.run_sync("ingest", lambda: {"ok": True})
            app._conversion_durable.assert_not_called()
            app.jobs.run_sync("topic-conversion.stage", lambda: {"status": "graph_committed"})
            app._conversion_durable.assert_called_once()

    def test_on_wires_the_hook_into_the_app_queue(self):
        app = VincApp(load_config({"data_dir": self.live}), store=None)
        self.addCleanup(app.jobs.shutdown, drain=False)
        self.assertIsNotNone(app._durable)
        self.assertEqual(app.jobs._on_before_done, app._ack_before_done)

    def test_receipt_ack_is_stamped_only_after_successful_publication(self):
        app = VincApp(load_config({"data_dir": self.live}), store=None)
        self.addCleanup(app.jobs.shutdown, drain=False)
        app._durable = mock.Mock(sequence=7)
        result = app.jobs.run_sync("doc.put", lambda: {"executed":True,"receipt":{"state":"committed"}})
        self.assertEqual("published_generation", result["durability"])
        self.assertEqual(7, result["durable_sequence"])
        app._durable.assert_called_once()
        app._durable.side_effect = persistence.DurableAckError("synthetic publication failure")
        result = {"executed":True,"receipt":{"state":"committed"}}
        from api.jobs import JobError
        with self.assertRaises(JobError) as caught:
            app.jobs.run_sync("doc.put", lambda: result)
        self.assertTrue(caught.exception.write_may_have_applied)
        self.assertNotIn("durability", result)

    def test_off_by_default_wires_nothing(self):
        for env in ({persistence.DURABLE_ENV: ""},
                    {persistence.DURABLE_ENV: "on", "VINC_STORE_SNAPSHOT": ""}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env):
                app = VincApp(load_config({"data_dir": self.live}), store=None)
                self.addCleanup(app.jobs.shutdown, drain=False)
                self.assertIsNone(app._durable)
                self.assertIsNone(app.jobs._on_before_done)


class AckBoundary(_Env):
    def test_first_write_is_a_full_generation_then_wal_only(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        self.assertEqual((ack.last, ack.sequence), ("full", 1))
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual((ack.last, ack.sequence), ("wal", 2))
        self.assertEqual(store.snapshots, 1, "WAL 만 올린 쓰기가 전체 snapshot 을 떴다")
        target = self.tmp / "replacement" / "db"
        self.assertEqual(dg.restore(self.root, target), "restored:2")
        self.assertEqual(target.read_bytes() + Path(f"{target}.wal").read_bytes(),
                         b"BASE+one+two")

    def test_a_job_that_wrote_nothing_publishes_nothing(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        jq.run_sync("read", lambda: {"rows": []})
        self.assertEqual(ack.last, "unchanged")
        self.assertEqual((dg.latest_sequence(self.root), store.snapshots, ack.publishes),
                         (1, 1, 1))

    def test_a_failed_publish_is_an_error_not_a_done(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        with mock.patch.object(dg, "publish", side_effect=OSError("share went away")):
            with self.assertRaisesRegex(JobError, "commit uncertain"):
                jq.run_sync("write", lambda: store.write(b"+one"))
        self.assertEqual(jq.get("job-1").status, ERROR)
        self.assertEqual(ack.failures, 1)
        self.assertEqual(dg.latest_sequence(self.root), 0)
        jq.run_sync("write", lambda: store.write(b"+two"))
        target = self.tmp / "replacement" / "db"
        dg.restore(self.root, target)
        self.assertEqual(target.read_bytes(), b"BASE+one+two")

    def test_a_leftover_stage_does_not_block_the_next_write(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        os.makedirs(os.path.join(self.root, "stage-2"))
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual(ack.sequence, 3)

    def test_generations_are_capped(self):
        store = _FakeStore(self.live)
        _ack, jq = self._queue(store)
        for i in range(6):
            jq.run_sync("write", lambda i=i: store.write(b"+%d" % i))
        names = sorted(os.listdir(self.root))
        self.assertEqual(names, ["commit-1.json", "commit-5.json", "commit-6.json",
                                 "generation-1", "generation-5", "generation-6"])
        target = self.tmp / "replacement" / "db"
        self.assertEqual(dg.restore(self.root, target), "restored:6")


class TrustedBase(_Env):
    def _count_reads(self):
        reads = []
        real = dg._digest

        def counting(path):
            reads.append(Path(path))
            return real(path)
        patch = mock.patch.object(dg, "_digest", counting)
        patch.start()
        self.addCleanup(patch.stop)
        return reads

    def test_a_wal_publish_after_a_verified_base_reads_neither_base(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        reads = self._count_reads()
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual((ack.last, ack.sequence), ("wal", 2))
        self.assertEqual([p.name for p in reads if p.name == "db"], [])
        target = self.tmp / "replacement" / "db"
        self.assertEqual(dg.restore(self.root, target), "restored:2")
        self.assertEqual(target.read_bytes() + Path(f"{target}.wal").read_bytes(), b"BASE+one+two")

    def test_a_base_changed_behind_the_trust_is_refused_and_published_full(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        Path(self.live).write_bytes(b"BASE+one+X")
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual(ack.last, "full")
        target = self.tmp / "replacement" / "db"
        dg.restore(self.root, target)
        self.assertEqual(target.read_bytes(), b"BASE+one+X+two")

    def test_a_refused_wal_hashes_the_live_base_before_reading_the_share(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        ack._trust = None
        Path(self.live).write_bytes(b"CHANGED")
        with mock.patch.object(dg, "_validated", side_effect=AssertionError("share read")):
            with self.assertRaises(dg.GenerationError):
                dg.publish_wal(self.root, self.live, sequence=dg.next_sequence(self.root))

    def test_a_failed_publish_drops_the_trust_and_stays_commit_uncertain(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        self.assertIsNotNone(ack._trust)
        with mock.patch.object(dg, "_copy_synced", side_effect=OSError("share gone")):
            with self.assertRaises(JobError) as caught:
                jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertIn("commit uncertain", str(caught.exception))
        self.assertIsNone(ack._trust)

    def test_a_snapshot_rebase_lets_the_next_write_publish_wal_only(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        jq.run_sync("write", lambda: store.write(b"+two"))
        store.snapshot(str(self.tmp))
        self.assertEqual(ack.rebase(), "rebase")
        self.assertEqual(ack.sequence, 3)
        reads = self._count_reads()
        jq.run_sync("write", lambda: store.write(b"+three"))
        self.assertEqual((ack.last, ack.sequence, store.snapshots), ("wal", 4, 2))
        self.assertEqual([p.name for p in reads if p.name == "db"], [])
        target = self.tmp / "replacement" / "db"
        self.assertEqual(dg.restore(self.root, target), "restored:4")
        self.assertEqual(target.read_bytes() + Path(f"{target}.wal").read_bytes(),
                         b"BASE+one+two+three")

    def test_a_stopped_rebase_publishes_nothing_and_restore_takes_the_final_snapshot(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual(persistence.save_snapshot(store, self.snap), "ok")
        seen = Path(self.snap + persistence.SEEN_SUFFIX).read_bytes()
        before = sorted(p.name for p in Path(self.root).iterdir())
        self.assertEqual(ack.rebase(stop=lambda: True), "stopped")
        self.assertIsNone(ack._trust)
        self.assertEqual(sorted(p.name for p in Path(self.root).iterdir()), before)
        self.assertEqual(Path(self.snap + persistence.SEEN_SUFFIX).read_bytes(), seen)
        target = str(self.tmp / "replacement" / "db")
        os.makedirs(os.path.dirname(target))
        self.assertEqual(persistence.restore_newest(target, self.snap), "restored")
        self.assertEqual(Path(target).read_bytes(), b"BASE+one+two")

    def test_a_rebase_without_a_chain_publishes_nothing(self):
        store = _FakeStore(self.live)
        ack, _ = self._queue(store)
        self.assertEqual(ack.rebase(), "skipped")
        self.assertEqual(dg.latest_sequence(self.root), 0)

    def test_a_failed_rebase_is_reported_and_the_next_write_publishes_full(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        jq.run_sync("write", lambda: store.write(b"+one"))
        jq.run_sync("write", lambda: store.write(b"+two"))
        store.snapshot(str(self.tmp))
        with mock.patch.object(dg, "_copy_synced", side_effect=OSError("share gone")):
            self.assertTrue(ack.rebase().startswith("error: OSError"))
        jq.run_sync("write", lambda: store.write(b"+two"))
        self.assertEqual(ack.last, "full")

    def test_the_periodic_snapshot_rebases_the_chain_unless_turned_off(self):
        for flag, calls in (("", 1), ("0", 0)):
            with self.subTest(flag=flag), mock.patch.dict(
                    os.environ, {"VINC_SNAPSHOT_REBASES_CHAIN": flag}):
                app = VincApp(load_config({"data_dir": self.live}), store=None)
                self.addCleanup(app.jobs.shutdown, drain=False)
                app._durable = mock.Mock()
                with mock.patch("api.server.save_snapshot", return_value="ok"):
                    app._maybe_snapshot(force=True)
                self.assertEqual(app._durable.rebase.call_count, calls)


class PublishLine(_Env):
    STEPS = ("checkpoint_ms", "local_copy_ms", "share_copy_ms", "hash_ms", "validate_ms",
             "prune_ms", "other_ms")

    def _lines(self, buf):
        prefix = persistence.DurableAck.LOG_PREFIX + " "
        return [json.loads(line[len(prefix):]) for line in buf.getvalue().splitlines()
                if line.startswith(prefix)]

    def _run(self, jq, store, data=b"+x", kind="write"):
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            jq.run_sync(kind, lambda: store.write(data))
        return self._lines(buf)

    def test_every_publish_leaves_exactly_one_line_with_its_kind_generation_and_bytes(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        full = self._run(jq, store, b"+one")
        wal = self._run(jq, store, b"+two")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            jq.run_sync("read", lambda: {"rows": []})
        unchanged = self._lines(buf)
        self.assertEqual([len(full), len(wal), len(unchanged)], [1, 1, 1])
        full, wal, unchanged = full[0], wal[0], unchanged[0]
        self.assertEqual((full["kind"], full["seq"], full["job"]), ("full", 1, "write"))
        self.assertEqual((full["base_bytes"], full["wal_bytes"]), (len(b"BASE+one"), 0))
        self.assertEqual((wal["kind"], wal["seq"]), ("wal", 2))
        self.assertEqual((wal["base_bytes"], wal["wal_bytes"]), (len(b"BASE+one"), len(b"+two")))
        self.assertNotIn("wal_refused", wal)
        self.assertEqual((unchanged["kind"], unchanged["seq"], unchanged["job"]), ("unchanged", 2, "read"))
        for line in (full, wal):
            for key in self.STEPS + ("total_ms",):
                self.assertIsInstance(line[key], float, key)
                self.assertGreaterEqual(line[key], 0.0, key)
        self.assertEqual([k for k in unchanged if k.endswith("_ms")], ["total_ms"])
        self.assertEqual(ack.last, "unchanged")

    def test_each_step_reports_the_time_spent_in_that_step(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        self._run(jq, store, b"+one")
        ack._trust = None
        copy, digest = dg._copy_synced, dg._digest

        def slow_copy(src, dst):
            time.sleep(0.06)
            return copy(src, dst)

        def slow_digest(path):
            time.sleep(0.04)
            return digest(path)

        with mock.patch.object(dg, "_copy_synced", slow_copy), \
                mock.patch.object(dg, "_digest", slow_digest):
            (line,) = self._run(jq, store, b"+two")
        self.assertEqual(line["kind"], "wal")
        self.assertGreaterEqual(line["share_copy_ms"], 55.0)
        self.assertGreaterEqual(line["hash_ms"], 70.0)
        self.assertGreaterEqual(line["validate_ms"], 35.0)
        self.assertGreaterEqual(line["total_ms"], line["share_copy_ms"] + line["hash_ms"]
                                + line["validate_ms"] - 1.0)

    def test_a_full_after_a_refused_wal_says_why_and_what_the_attempt_cost(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        self._run(jq, store, b"+one")
        self._run(jq, store, b"+two")
        Path(self.live).write_bytes(b"CHECKPOINTED-BASE")
        Path(self.live + ".wal").unlink()
        (line,) = self._run(jq, store, b"+three")
        self.assertEqual((line["kind"], line["seq"]), ("full", 3))
        self.assertIn("local base changed", line["wal_refused"])
        self.assertGreaterEqual(line["wal_refused_ms"], 0.0)
        self.assertEqual(ack.sequence, 3)

    def test_a_failed_publish_is_one_error_line_and_still_commit_uncertain(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        buf = io.StringIO()
        with mock.patch.object(dg, "publish", side_effect=OSError("share went away")), \
                contextlib.redirect_stderr(buf):
            with self.assertRaisesRegex(JobError, "commit uncertain"):
                jq.run_sync("write", lambda: store.write(b"+one"))
        (line,) = self._lines(buf)
        self.assertEqual((line["kind"], line["error"], line["job"]), ("error", "OSError", "write"))
        self.assertNotIn("base_bytes", line)
        self.assertEqual((ack.failures, ack.last.startswith("error: OSError")), (1, True))
        self.assertTrue(jq.get("job-1").write_may_have_applied)

    def test_a_logging_failure_cannot_change_the_ack(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        buf = io.StringIO()
        with mock.patch.object(persistence.DurableAck, "STEPS", None), contextlib.redirect_stderr(buf):
            self.assertEqual(jq.run_sync("write", lambda: store.write(b"+one")), {"ok": True})
        self.assertEqual(self._lines(buf), [])
        self.assertEqual((ack.last, ack.sequence, ack.failures), ("full", 1, 0))
        target = self.tmp / "replacement" / "db"
        self.assertEqual(dg.restore(self.root, target), "restored:1")

    def test_health_detail_reports_the_live_and_published_base_size(self):
        store = _FakeStore(self.live)
        ack, jq = self._queue(store)
        before = ack.detail()
        self.assertEqual((before["base_bytes"], before["published_base_bytes"]), (len(b"BASE"), None))
        self._run(jq, store, b"+one")
        after = ack.detail()
        self.assertEqual(after["base_bytes"], len(b"BASE+one"))
        self.assertEqual(after["published_base_bytes"], len(b"BASE+one"))
        self.assertEqual(after["wal_bytes"], None)
        self._run(jq, store, b"+two")
        self.assertEqual(ack.detail()["wal_bytes"], len(b"+two"))

    def test_the_sidecar_health_body_carries_the_base_size(self):
        from api import server
        store = _FakeStore(self.live)
        app = VincApp(load_config({"data_dir": self.live}), store=store)
        self.addCleanup(app.jobs.shutdown, drain=False)
        with contextlib.redirect_stderr(io.StringIO()):
            app.jobs.run_sync("write", lambda: store.write(b"+one"))
        body = server.health(app, "live=1")
        self.assertEqual(body["durable_ack"]["base_bytes"], len(b"BASE+one"))
        self.assertEqual(body["durable_ack"]["published_base_bytes"], len(b"BASE+one"))

    def test_the_sidecar_health_body_flags_a_failing_snapshot_without_changing_status(self):
        from api import server
        store = _FakeStore(self.live)
        app = VincApp(load_config({"data_dir": self.live}), store=store)
        self.addCleanup(app.jobs.shutdown, drain=False)
        self.assertNotIn("snapshot_failing", server.health(app, "live=1"))
        for _ in range(app._snapshots.failing_after):
            app._snapshots.done("error: RuntimeError: store has an unfinished checkpoint")
        body = server.health(app, "live=1")
        self.assertTrue(body["snapshot_failing"])
        self.assertTrue(body["snapshot"]["failing"])
        self.assertEqual(body["status"], "ok", "the entrypoint watchdog restarts a sidecar whose status is not ok")

    def test_capture_is_per_publish_and_a_no_collector_run_changes_nothing(self):
        with step_timing.step("share_copy"):
            pass
        with step_timing.capture() as steps:
            with step_timing.step("hash"):
                pass
            with self.assertRaises(KeyError):
                with step_timing.step("hash"):
                    raise KeyError("kept")
        self.assertEqual(list(steps), ["hash"])
        with step_timing.capture() as again:
            pass
        self.assertEqual(again, {})


@unittest.skipIf(eb.import_driver()[0] is None, "Ladybug driver unavailable")
class PublishLineRealEngine(_Env):
    def test_a_full_publish_times_the_real_checkpoint_and_the_local_copy(self):
        from store.backend import open_store
        store = open_store(load_config({"data_dir": self.live}))
        self.assertIsNotNone(store)
        self.addCleanup(store.close)
        store.provision(dim=4)
        ack, jq = self._queue(store)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            jq.run_sync("write", lambda: store.run(
                "MERGE (c:Concept {concept_id: 'timed-0'}) SET c.title = 't', c.owner_id = 'user:a'"))
        prefix = persistence.DurableAck.LOG_PREFIX + " "
        (line,) = [json.loads(x[len(prefix):]) for x in buf.getvalue().splitlines()
                   if x.startswith(prefix)]
        self.assertEqual((line["kind"], line["seq"]), ("full", 1))
        self.assertGreater(line["checkpoint_ms"], 0.0)
        self.assertGreater(line["local_copy_ms"], 0.0)
        self.assertGreater(line["base_bytes"], 0)
        self.assertEqual(ack.detail()["published_base_bytes"], line["base_bytes"])


class Fence(_Env):
    def _write(self, marker: str | None = None, *, as_dir=False):
        os.environ[persistence.REVISION_ENV] = "vinc-hub--0000010"
        path = self.snap + persistence.WRITER_SUFFIX
        persistence._rm(path)
        if as_dir:
            os.makedirs(path)
        elif marker is not None:
            Path(path).write_text(marker + "\n", encoding="utf-8")
        store = _FakeStore(self.live)
        _ack, jq = self._queue(store)
        return lambda: jq.run_sync("write", lambda: store.write(b"+one"))

    def tearDown(self):
        os.environ.pop(persistence.REVISION_ENV, None)

    def test_a_newer_revision_fences_the_ack(self):
        with self.assertRaisesRegex(JobError, "fenced: vinc-hub--0000011"):
            self._write("vinc-hub--0000011")()

    def test_an_unreadable_marker_fails_closed(self):
        with self.assertRaisesRegex(JobError, "marker unreadable"):
            self._write(as_dir=True)()
        with self.assertRaisesRegex(JobError, "marker unparsable"):
            self._write("hand-edited")()

    def test_own_or_older_marker_and_no_marker_pass(self):
        for marker in ("vinc-hub--0000010", "vinc-hub--0000009", None):
            with self.subTest(marker=marker):
                self.assertEqual(self._write(marker)(), {"ok": True})


class BootRestore(_Env):
    def _generation(self, seq: int, body: bytes):
        src = self.tmp / f"src-{seq}"
        src.write_bytes(body)
        dg.publish(self.root, src, sequence=seq)

    def _snapshot(self, body: bytes):
        Path(self.snap).write_bytes(body)
        persistence._mark_seen(self.snap)

    def test_generation_newer_than_the_snapshot_wins(self):
        self._snapshot(b"SNAPSHOT")
        self._generation(1, b"GEN-1")
        state = persistence.restore_newest(self.live)
        self.assertEqual(state, "restored-generation:1")
        self.assertIsNone(persistence.restore_state_is_fatal(state))
        self.assertEqual(Path(self.live).read_bytes(), b"GEN-1")

    def test_snapshot_taken_after_the_latest_generation_wins(self):
        self._generation(1, b"GEN-1")
        self._snapshot(b"SNAPSHOT")
        self.assertEqual(persistence.restore_newest(self.live), "restored")
        self.assertEqual(Path(self.live).read_bytes(), b"SNAPSHOT")

    def test_a_broken_latest_generation_cannot_roll_back_an_ack(self):
        self._generation(1, b"GEN-1")
        self._generation(2, b"GEN-2")
        Path(self.root, "generation-2", "db").write_bytes(b"CORRUPT")
        state = persistence.restore_newest(self.live)
        self.assertTrue(state.startswith("error: GenerationError:"), state)
        self.assertIsNotNone(persistence.restore_state_is_fatal(state))
        self.assertFalse(Path(self.live).exists())

    def test_an_older_snapshot_cannot_hide_a_broken_acknowledged_generation(self):
        self._generation(1, b"GEN-1")
        self._snapshot(b"SNAPSHOT")
        self._generation(2, b"GEN-2")
        Path(self.root, "generation-2", "db").write_bytes(b"CORRUPT")
        state = persistence.restore_newest(self.live)
        self.assertTrue(state.startswith("error: GenerationError:"), state)
        self.assertIsNotNone(persistence.restore_state_is_fatal(state))
        self.assertFalse(Path(self.live).exists())

    def test_a_newer_snapshot_can_cover_a_broken_old_generation(self):
        self._generation(1, b"GEN-1")
        self._snapshot(b"SNAPSHOT")
        Path(self.root, "generation-1", "db").write_bytes(b"CORRUPT")
        self.assertEqual(persistence.restore_newest(self.live), "restored")
        self.assertEqual(Path(self.live).read_bytes(), b"SNAPSHOT")

    def test_broken_generations_with_no_snapshot_stop_the_boot(self):
        self._generation(1, b"GEN-1")
        Path(self.root, "generation-1", "db").write_bytes(b"CORRUPT")
        with mock.patch.dict(os.environ, {persistence.BOOTSTRAP_ENV: "1"}):
            state = persistence.restore_newest(self.live)
            self.assertTrue(state.startswith("error"), state)
            self.assertIsNotNone(persistence.restore_state_is_fatal(state))
        self.assertFalse(os.path.exists(self.live))

    def test_an_existing_work_copy_is_never_touched(self):
        self._generation(1, b"GEN-1")
        Path(self.live).write_bytes(b"LIVE")
        self.assertEqual(persistence.restore_newest(self.live), "present")
        self.assertEqual(Path(self.live).read_bytes(), b"LIVE")

    def test_off_restores_the_snapshot_as_before(self):
        self._snapshot(b"SNAPSHOT")
        self._generation(1, b"GEN-1")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: ""}):
            self.assertEqual(persistence.restore_newest(self.live), "restored")
        self.assertEqual(Path(self.live).read_bytes(), b"SNAPSHOT")

    def test_scoped_publisher_recovers_its_ack_without_global_ack(self):
        self._snapshot(b"SNAPSHOT")
        self._generation(1, b"SCOPED-ACK")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1"}):
            self.assertFalse(persistence.durable_ack_enabled())
            self.assertEqual(persistence.restore_newest(self.live), "restored-generation:1")
            self.assertFalse(persistence.durable_ack_enabled())
        self.assertEqual(Path(self.live).read_bytes(), b"SCOPED-ACK")

    def test_scoped_corrupt_latest_cannot_fall_back_to_older_snapshot(self):
        self._generation(1, b"SCOPED-1")
        self._snapshot(b"SNAPSHOT")
        self._generation(2, b"SCOPED-2")
        Path(self.root, "generation-2", "db").write_bytes(b"CORRUPT")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1"}):
            state = persistence.restore_newest(self.live)
        self.assertTrue(state.startswith("error: GenerationError:"), state)
        self.assertIsNotNone(persistence.restore_state_is_fatal(state))
        self.assertFalse(Path(self.live).exists())

    def test_scoped_newer_periodic_snapshot_keeps_later_ordinary_writes(self):
        self._generation(1, b"SCOPED-ACK")
        self._snapshot(b"LATER-ORDINARY-WRITE")
        self.assertEqual(persistence._snapshot_seen(self.snap), 1)
        Path(self.root, "generation-1", "db").write_bytes(b"CORRUPT")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1"}):
            self.assertEqual(persistence.restore_newest(self.live), "restored")
        self.assertEqual(Path(self.live).read_bytes(), b"LATER-ORDINARY-WRITE")

    def test_scoped_restore_still_preserves_existing_work_copy(self):
        self._generation(1, b"SCOPED-ACK")
        Path(self.live).write_bytes(b"LOCAL-NEWER")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1"}):
            self.assertEqual(persistence.restore_newest(self.live), "present")
        self.assertEqual(Path(self.live).read_bytes(), b"LOCAL-NEWER")

    def test_scoped_flag_without_snapshot_has_no_recovery_side_effect(self):
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": "1", "VINC_STORE_SNAPSHOT": ""}):
            self.assertEqual(persistence.restore_newest(self.live), "off")
        self.assertFalse(Path(self.live).exists())

    def test_only_exact_scoped_enable_value_matches_the_existing_publisher(self):
        self._snapshot(b"SNAPSHOT")
        self._generation(1, b"SCOPED-ACK")
        for value in ("", "0", "on", "true", "1 "):
            with self.subTest(value=value), mock.patch.dict(os.environ, {
                    persistence.DURABLE_ENV: "", "VINC_TOPIC_CONVERSION": value}):
                destination = str(self.tmp / ("off-" + repr(value)))
                self.assertEqual(persistence.restore_newest(destination), "restored")
                self.assertEqual(Path(destination).read_bytes(), b"SNAPSHOT")

    def test_snapshot_records_the_generation_it_covers_only_when_one_exists(self):
        store = _FakeStore(self.live)
        self.assertEqual(persistence.save_snapshot(store), "ok")
        self.assertFalse(os.path.exists(self.snap + persistence.SEEN_SUFFIX),
                         "세대 모드를 켠 적 없는 설치에 새 파일이 생겼다")
        self._generation(3, b"GEN-3")
        self.assertEqual(persistence.save_snapshot(store), "ok")
        self.assertEqual(persistence._snapshot_seen(self.snap), 3)


_CHILD = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from api.server import VincApp
from store import persistence
from store.backend import open_store
from store.config import load_config

cfg = load_config({"data_dir": sys.argv[2]})
store = open_store(cfg)
store.provision(dim=4)
# 급사 전 마지막 영속 스냅샷. 아래 쓰기는 여기에 없다.
print(json.dumps({"baseline": persistence.save_snapshot(store)}), flush=True)
app = VincApp(cfg, store=store)
seen = []
for i in range(2):
    app.jobs.run_sync("write", lambda i=i: (store.run(
        f"MERGE (c:Concept {{concept_id: 'acked-{i}'}}) "
        "SET c.title = 'acknowledged', c.owner_id = 'user:a'"), {"ok": True})[1])
    seen.append(app._durable.detail() if app._durable else None)
app.jobs.run_sync("noop", lambda: {"ok": True})
seen.append(app._durable.detail() if app._durable else None)
print(json.dumps({"ack": seen}), flush=True)
sys.stdin.read()
'''


@unittest.skipIf(eb.import_driver()[0] is None, "Ladybug driver unavailable")
class KillAfterAck(unittest.TestCase):

    def _kill_after_ack(self, durable: bool):
        from store.backend import open_store
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        live, snap = tmp / "local" / "db", tmp / "share" / "db"
        snap.parent.mkdir(parents=True)
        env = {k: v for k, v in os.environ.items()
               if k not in (persistence.REVISION_ENV, persistence.DURABLE_ENV)}
        env.update(VINC_STORE_SNAPSHOT=str(snap), VINC_STORE_SNAPSHOT_EVERY="3600",
                   PYTHONIOENCODING="utf-8")
        if durable:
            env[persistence.DURABLE_ENV] = "on"
        with open(tmp / "child.log", "w", encoding="utf-8") as log:
            proc = subprocess.Popen([sys.executable, "-c", _CHILD, str(ROOT), str(live)],
                                    env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=log, text=True, encoding="utf-8")
            watchdog = threading.Timer(300, proc.kill)
            watchdog.start()
            try:
                acked = None
                for line in proc.stdout:
                    if line.startswith("{") and "ack" in (msg := json.loads(line)):
                        acked = msg["ack"]
                        break
                proc.kill()
                proc.wait()
            finally:
                watchdog.cancel()
        self.assertIsNotNone(acked, (tmp / "child.log").read_text(encoding="utf-8"))
        shutil.rmtree(live.parent)
        with mock.patch.dict(os.environ, {"VINC_STORE_SNAPSHOT": str(snap),
                                          persistence.DURABLE_ENV: "on" if durable else ""}):
            state = persistence.restore_newest(str(live))
        self.assertIsNone(persistence.restore_state_is_fatal(state), state)
        store = open_store(load_config({"data_dir": str(live)}))
        self.assertIsNotNone(store)
        try:
            rows = store.run("MATCH (c:Concept) WHERE c.concept_id STARTS WITH 'acked-' "
                             "RETURN c.concept_id AS id ORDER BY id")
        finally:
            store.close()
        return state, [r["id"] for r in rows], acked, snap

    def test_an_acknowledged_write_survives_a_kill_and_disk_loss(self):
        state, ids, acked, _snap = self._kill_after_ack(durable=True)
        self.assertTrue(state.startswith("restored-generation:"), state)
        self.assertEqual(ids, ["acked-0", "acked-1"])
        self.assertEqual(acked[0]["last"], "full")
        self.assertIn(acked[1]["last"], ("full", "wal"))
        self.assertEqual(acked[2]["last"], "unchanged")

    def test_off_loses_the_write_exactly_as_before(self):
        state, ids, acked, snap = self._kill_after_ack(durable=False)
        self.assertEqual(state, "restored")
        self.assertEqual(ids, [], "꺼진 모드의 손실 창은 예전 그대로다(마지막 스냅샷 뒤)")
        self.assertEqual(acked, [None, None, None])
        self.assertFalse(os.path.exists(persistence.generations_root(str(snap))))


if __name__ == "__main__":
    unittest.main()
