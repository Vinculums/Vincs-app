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

from api.server import VincApp                         # noqa: E402
from store.config import load_config                   # noqa: E402


class _App(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = VincApp(load_config({"data_dir": self.tmp}), store=None)
        self.addCleanup(self.app.jobs.shutdown, drain=False)
        self.app.store = mock.Mock()


class CloseSkipsRebase(_App):
    def test_close_releases_without_running_the_durable_rebase(self):
        self.app._durable = mock.Mock()
        self.app._durable.rebase.side_effect = lambda: time.sleep(30)
        with mock.patch("api.server.save_snapshot", return_value="ok"), \
                mock.patch("store.handoff.mark_released", return_value="released") as rel, \
                mock.patch.dict(os.environ, {"VINC_SNAPSHOT_REBASES_CHAIN": ""}):
            t0 = time.monotonic()
            self.app.close()
            took = time.monotonic() - t0
        self.assertEqual(self.app._durable.rebase.call_count, 0)
        rel.assert_called_once()
        self.assertLess(took, 5)


class SnapshotsAreSerialised(_App):
    def test_close_during_a_periodic_snapshot_waits_and_releases(self):
        running = threading.Event()
        busy = threading.Lock()

        def fake_save(store):
            if not busy.acquire(blocking=False):
                return "error: FileNotFoundError: stage cleared by another snapshot"
            try:
                running.set()
                time.sleep(3)
                return "ok"
            finally:
                busy.release()

        with mock.patch("api.server.save_snapshot", side_effect=fake_save), \
                mock.patch("store.handoff.mark_released", return_value="released") as rel, \
                mock.patch.dict(os.environ, {"VINC_SNAPSHOT_REBASES_CHAIN": "0"}):
            periodic = threading.Thread(target=self.app._maybe_snapshot,
                                        kwargs={"force": True})
            periodic.start()
            self.assertTrue(running.wait(5))
            self.app.close()
            periodic.join(10)
        rel.assert_called_once()


class CloseStopsARunningRebase(_App):
    def test_close_during_a_long_periodic_rebase_releases_within_the_wait(self):
        started = threading.Event()

        def slow_rebase(stop=None):
            started.set()
            end = time.monotonic() + 25
            while time.monotonic() < end:
                if stop is not None and stop():
                    return "stopped"
                time.sleep(0.05)
            return "rebase"

        self.app._durable = mock.Mock()
        self.app._durable.rebase.side_effect = slow_rebase
        with mock.patch("api.server.save_snapshot", return_value="ok"), \
                mock.patch("store.handoff.mark_released", return_value="released") as rel, \
                mock.patch.dict(os.environ, {"VINC_SNAPSHOT_REBASES_CHAIN": "1"}):
            periodic = threading.Thread(target=self.app._maybe_snapshot,
                                        kwargs={"force": True}, daemon=True)
            periodic.start()
            self.assertTrue(started.wait(5))
            t0 = time.monotonic()
            self.app.close()
            took = time.monotonic() - t0
            periodic.join(30)
        rel.assert_called_once()
        self.assertLess(took, 10)
        self.assertEqual(self.app._durable.rebase.call_count, 1)


class CloseRetriesTheFinalSnapshot(_App):
    ERR = "error: RuntimeError: store has an unfinished checkpoint; not copying a partial generation"

    def _close(self, states):
        env = {"VINC_SNAPSHOT_REBASES_CHAIN": "0", "VINC_FINAL_SNAPSHOT_BACKOFF_S": "0.01"}
        with mock.patch("api.server.save_snapshot", side_effect=states) as save, \
                mock.patch("store.handoff.mark_released", return_value="released") as rel, \
                mock.patch("store.handoff.mark_release_failed", return_value="release failed") as failed, \
                mock.patch.dict(os.environ, env):
            self.app.close()
        return save, rel, failed

    def test_a_failed_checkpoint_is_retried_and_then_releases(self):
        save, rel, failed = self._close([self.ERR, "ok"])
        self.assertEqual(save.call_count, 2)
        rel.assert_called_once()
        failed.assert_not_called()

    def test_every_attempt_failing_leaves_the_failure_marker_and_never_releases(self):
        save, rel, failed = self._close([self.ERR] * 3)
        self.assertEqual(save.call_count, 3)
        rel.assert_not_called()
        failed.assert_called_once()
        self.assertEqual(failed.call_args.args[0], self.ERR)
        self.assertEqual(failed.call_args.kwargs["attempts"], 3)
        self.assertIn("last_ok_age_s", failed.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()


class CloseSurvivesARefusedRotation(_App):
    def test_a_rotation_refused_once_still_snapshots_and_releases(self):
        from store import persistence
        from tests.core.test_store_persistence import _FakeStore
        live = os.path.join(self.tmp, "live", "db")
        snap = os.path.join(self.tmp, "persist", "db")
        os.makedirs(os.path.dirname(live))
        os.makedirs(os.path.dirname(snap))
        Path(snap).write_bytes(b"GEN1")
        Path(live).write_bytes(b"GEN2")
        real = os.replace
        refused = []

        def replace(src, dst):
            if src == snap and not refused:
                refused.append(dst)
                raise PermissionError(13, "Permission denied", src, None, dst)
            return real(src, dst)
        with mock.patch("api.server.save_snapshot",
                        lambda store: persistence.save_snapshot(_FakeStore(live), snap)), \
                mock.patch.object(persistence.os, "replace", replace), \
                mock.patch.object(persistence.time, "sleep", lambda s: None), \
                mock.patch("store.handoff.mark_released", return_value="released") as rel, \
                mock.patch.dict(os.environ, {"VINC_SNAPSHOT_REBASES_CHAIN": ""}):
            self.app.close()
        self.assertEqual(refused, [snap + persistence.PREV_SUFFIX])
        rel.assert_called_once()
        self.assertEqual(Path(snap).read_bytes(), b"GEN2")
        self.assertEqual(Path(snap + persistence.PREV_SUFFIX).read_bytes(), b"GEN1")
