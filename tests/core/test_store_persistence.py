# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import persistence                                   # noqa: E402
from api.jobs import JobQueue                                   # noqa: E402
from api.server import VincApp                                  # noqa: E402


class _Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t
    def advance(self, dt): self.t += dt


class _FakeStore:
    def __init__(self, src): self.src = src; self.calls = 0
    def snapshot(self, dest_dir):
        self.calls += 1
        dest = os.path.join(dest_dir, os.path.basename(self.src))
        import shutil
        shutil.copy2(self.src, dest)
        wal = self.src + ".wal"
        if os.path.exists(wal):
            shutil.copy2(wal, dest + ".wal")
        return dest


class _BoomStore:
    def snapshot(self, dest_dir): raise OSError("SMB 가 또 성을 냈다")


class _FlakyStore(_FakeStore):
    def __init__(self, src):
        super().__init__(src)
        self.attempts = 0

    def snapshot(self, dest_dir):
        self.attempts += 1
        if self.attempts == 1:
            raise OSError("share unavailable")
        return super().snapshot(dest_dir)


class Disabled(unittest.TestCase):

    def setUp(self):
        self._old = os.environ.pop("VINC_STORE_SNAPSHOT", None)

    def tearDown(self):
        if self._old is not None:
            os.environ["VINC_STORE_SNAPSHOT"] = self._old

    def test_resolve_is_none(self):
        self.assertIsNone(persistence.resolve_snapshot_path())

    def test_restore_is_off(self):
        self.assertEqual(persistence.restore_if_missing("/nonexistent/x"), "off")

    def test_the_app_wires_no_tick(self):
        app = VincApp(store=None)
        self.addCleanup(app.jobs.shutdown, drain=False)
        self.assertIsNone(app.jobs._tick_s)

    def test_save_is_off(self):
        self.assertEqual(persistence.save_snapshot(_BoomStore()), "off",
                         "꺼져 있으면 스토어를 건드리지도 않아야 한다")


class _Enabled(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.live = os.path.join(self.tmp, "live", "db")
        self.snap = os.path.join(self.tmp, "persist", "db")
        os.makedirs(os.path.dirname(self.live), exist_ok=True)
        os.makedirs(os.path.dirname(self.snap), exist_ok=True)
        self._old = os.environ.get("VINC_STORE_SNAPSHOT")
        os.environ["VINC_STORE_SNAPSHOT"] = self.snap

    def tearDown(self):
        if self._old is None:
            os.environ.pop("VINC_STORE_SNAPSHOT", None)
        else:
            os.environ["VINC_STORE_SNAPSHOT"] = self._old


class Restore(_Enabled):
    def test_restores_db_and_wal(self):
        Path(self.snap).write_bytes(b"DBDBDB")
        Path(self.snap + ".wal").write_bytes(b"WAL")
        self.assertEqual(persistence.restore_if_missing(self.live), "restored")
        self.assertEqual(Path(self.live).read_bytes(), b"DBDBDB")
        self.assertEqual(Path(self.live + ".wal").read_bytes(), b"WAL")

    def test_never_overwrites_an_existing_work_copy(self):
        Path(self.snap).write_bytes(b"OLD-SNAPSHOT")
        Path(self.live).write_bytes(b"NEW-LIVE")
        self.assertEqual(persistence.restore_if_missing(self.live), "present")
        self.assertEqual(Path(self.live).read_bytes(), b"NEW-LIVE",
                         "낡은 스냅샷이 살아 있는 작업본을 밀어버리면 안 된다")

    def test_empty_when_no_snapshot_yet(self):
        self.assertEqual(persistence.restore_if_missing(self.live), "empty")

    def test_missing_wal_is_not_required(self):
        Path(self.snap).write_bytes(b"DB")
        self.assertEqual(persistence.restore_if_missing(self.live), "restored")
        self.assertFalse(os.path.exists(self.live + ".wal"))


class Save(_Enabled):
    def test_copies_to_the_persistent_path(self):
        Path(self.live).write_bytes(b"PAYLOAD")
        self.assertEqual(persistence.save_snapshot(_FakeStore(self.live)), "ok")
        self.assertEqual(Path(self.snap).read_bytes(), b"PAYLOAD")

    def test_failure_is_reported_not_raised(self):
        state = persistence.save_snapshot(_BoomStore())
        self.assertTrue(state.startswith("error"), state)

    def test_backend_without_snapshot_is_off(self):
        self.assertEqual(persistence.save_snapshot(object()), "off")


class Policy(_Enabled):
    def test_time_based_and_dirty_gated(self):
        clock = _Clock()
        p = persistence.SnapshotPolicy(every=300, clock=clock)
        clock.advance(1000)
        self.assertFalse(p.due(), "쓰기가 없었으면 시간이 지나도 안 뜬다")
        p.mark_dirty()
        self.assertTrue(p.due())
        p.done("ok")
        self.assertFalse(p.due(), "직후에는 안 뜬다")
        p.mark_dirty()
        self.assertFalse(p.due(), "주기 전에는 쓰기가 있어도 안 뜬다")
        clock.advance(300)
        self.assertTrue(p.due())

    def test_zero_disables(self):
        p = persistence.SnapshotPolicy(every=0)
        p.mark_dirty()
        self.assertFalse(p.due())

    def test_failed_snapshot_retries_without_another_write(self):
        clock = _Clock()
        p = persistence.SnapshotPolicy(every=300, clock=clock)
        p.mark_dirty()
        clock.advance(300)
        self.assertTrue(p.due())
        p.done("error: OSError: share unavailable")
        self.assertTrue(p.detail()["pending_write"])
        self.assertFalse(p.due(), "a failed copy must not retry in a tight loop")
        clock.advance(300)
        self.assertTrue(p.due(), "an idle tick must retry the unpersisted write")
        p.done("ok")
        self.assertFalse(p.detail()["pending_write"])
        self.assertFalse(p.due())

    def test_consecutive_failures_turn_into_a_failing_state(self):
        p = persistence.SnapshotPolicy(every=300, clock=_Clock())
        self.assertEqual(p.failing_after, persistence.DEFAULT_SNAPSHOT_FAILING_AFTER)
        for n in range(1, p.failing_after):
            p.done("error: RuntimeError: store has an unfinished checkpoint")
            self.assertEqual(p.detail()["consecutive_failures"], n)
            self.assertNotIn("failing", p.detail())
        p.finished("error: OSError: share unavailable")
        self.assertTrue(p.detail()["failing"])
        p.done("ok")
        self.assertNotIn("failing", p.detail())
        self.assertNotIn("consecutive_failures", p.detail())

    def test_failing_threshold_comes_from_env(self):
        with mock.patch.dict(os.environ, {persistence.SNAPSHOT_FAILING_AFTER_ENV: "1"}):
            p = persistence.SnapshotPolicy(every=300)
        p.done("error: x")
        self.assertTrue(p.failing)
        with mock.patch.dict(os.environ, {persistence.SNAPSHOT_FAILING_AFTER_ENV: "bad"}):
            self.assertEqual(persistence.SnapshotPolicy(every=300).failing_after,
                             persistence.DEFAULT_SNAPSHOT_FAILING_AFTER)

    def test_fenced_state_is_failing_at_once(self):
        p = persistence.SnapshotPolicy(every=300, clock=_Clock())
        p.done("ok")
        self.assertFalse(p.failing)
        p.done("fenced: writer mismatch")
        self.assertTrue(p.failing)
        self.assertTrue(p.detail()["failing"])
        p.done("ok")
        self.assertFalse(p.failing)

    def test_stale_last_ok_with_pending_write_is_failing(self):
        clock = _Clock()
        p = persistence.SnapshotPolicy(every=60, clock=clock)
        p.done("ok")
        clock.advance(600)
        self.assertFalse(p.failing)
        p.mark_dirty()
        self.assertTrue(p.failing)
        self.assertTrue(p.detail()["failing"])
        p.done("ok")
        self.assertFalse(p.failing)
        p.mark_dirty()
        clock.advance(300)
        self.assertFalse(p.failing)
        clock.advance(1)
        self.assertTrue(p.failing)

    def test_interval_comes_from_env_and_bad_values_fall_back(self):
        cases = [("60", 60.0), ("", 300.0), ("abc", 300.0), ("0", 0.0), ("  90 ", 90.0)]
        for raw, want in cases:
            with self.subTest(raw=raw):
                os.environ["VINC_STORE_SNAPSHOT_EVERY"] = raw
                self.assertEqual(persistence.resolve_snapshot_every(), want)
        os.environ.pop("VINC_STORE_SNAPSHOT_EVERY", None)
        self.assertEqual(persistence.resolve_snapshot_every(), 300.0, "미설정이면 기본값")


class GenerationSwap(_Enabled):

    def _save(self, payload: bytes) -> str:
        Path(self.live).write_bytes(payload)
        return persistence.save_snapshot(_FakeStore(self.live))

    def test_previous_generation_is_kept_after_a_swap(self):
        self.assertEqual(self._save(b"GEN1"), "ok")
        self.assertFalse(os.path.exists(self.snap + persistence.PREV_SUFFIX),
                         "첫 세대에는 물릴 이전 세대가 없다")
        self.assertEqual(self._save(b"GEN2"), "ok")
        self.assertEqual(Path(self.snap).read_bytes(), b"GEN2")
        self.assertEqual(Path(self.snap + persistence.PREV_SUFFIX).read_bytes(), b"GEN1",
                         "직전 세대가 남아 있어야 교체 중 급사를 견딘다")

    def test_only_one_previous_generation_is_kept(self):
        for p in (b"GEN1", b"GEN2", b"GEN3"):
            self.assertEqual(self._save(p), "ok")
        self.assertEqual(Path(self.snap).read_bytes(), b"GEN3")
        self.assertEqual(Path(self.snap + persistence.PREV_SUFFIX).read_bytes(), b"GEN2",
                         "한 세대만 든다 — 공유가 무한히 자라면 안 된다")

    def test_crash_between_retire_and_move_still_restores(self):
        self.assertEqual(self._save(b"GOOD"), "ok")
        persistence._retire_generation(self.snap)
        self.assertFalse(os.path.exists(self.snap), "자리는 비어 있다(그게 이 상태다)")

        state = persistence.restore_if_missing(self.live + "2")
        self.assertEqual(state, "restored-previous", state)
        self.assertEqual(Path(self.live + "2").read_bytes(), b"GOOD",
                         "직전 세대에서 되살아나야 한다")
        self.assertIsNone(persistence.restore_state_is_fatal(state),
                          "이 상태는 기동을 막으면 안 된다 — 데이터는 온전하다")

    def test_a_failed_snapshot_does_not_disturb_the_live_generation(self):
        self.assertEqual(self._save(b"GOOD"), "ok")
        state = persistence.save_snapshot(_BoomStore())
        self.assertTrue(state.startswith("error"), state)
        self.assertEqual(Path(self.snap).read_bytes(), b"GOOD",
                         "실패한 스냅샷이 멀쩡한 영속본을 밀어내면 안 된다")

    def test_prev_carries_no_orphan_wal(self):
        Path(self.live).write_bytes(b"GEN1")
        Path(self.live + ".wal").write_bytes(b"WAL1")
        self.assertEqual(persistence.save_snapshot(_FakeStore(self.live)), "ok")
        self.assertTrue(os.path.exists(self.snap + ".wal"))

        Path(self.live).write_bytes(b"GEN2")
        os.remove(self.live + ".wal")
        self.assertEqual(persistence.save_snapshot(_FakeStore(self.live)), "ok")
        self.assertFalse(os.path.exists(self.snap + ".wal"), "낡은 WAL 이 자리에 남았다")
        self.assertFalse(os.path.exists(self.snap + persistence.PREV_SUFFIX + ".wal"),
                         ".prev 는 WAL 을 물지 않는다")
        self.assertEqual(Path(self.snap + persistence.PREV_SUFFIX).read_bytes(), b"GEN1")

    def test_restore_prefers_the_current_generation(self):
        self.assertEqual(self._save(b"GEN1"), "ok")
        self.assertEqual(self._save(b"GEN2"), "ok")
        self.assertEqual(persistence.restore_if_missing(self.live + "3"), "restored")
        self.assertEqual(Path(self.live + "3").read_bytes(), b"GEN2",
                         "자리에 온전한 세대가 있으면 그것을 쓴다")


class IdleTick(_Enabled):

    def _app(self, clock) -> VincApp:
        Path(self.live).write_bytes(b"BURST")
        app = VincApp(store=_FakeStore(self.live))
        app.jobs.shutdown(drain=False)
        app._snapshots = persistence.SnapshotPolicy(every=300, clock=clock)
        return app

    def test_a_pending_write_is_snapshotted_with_no_job_in_the_queue(self):
        clock = _Clock()
        app = self._app(clock)
        app._snapshots.mark_dirty()
        clock.advance(300)
        rang = threading.Event()

        def on_idle(*, wrote):
            state = app._maybe_snapshot(wrote=wrote)
            if state == "ok":
                rang.set()
            return state

        jq = JobQueue(on_idle=on_idle, tick_s=0.01)
        self.addCleanup(jq.shutdown, drain=False)
        self.assertTrue(rang.wait(5.0),
                        "잡을 하나도 안 넣었더니 스냅샷이 영영 안 떴다 — 다음 쓰기가 "
                        "올 때까지 마지막 쓰기가 작업 사본에만 있다")
        self.assertEqual(Path(self.snap).read_bytes(), b"BURST")

    def test_reading_alone_pushes_nothing(self):
        clock = _Clock()
        app = self._app(clock)
        clock.advance(3000)
        self.assertIsNone(app._maybe_snapshot(wrote=False))
        self.assertFalse(app._snapshots.detail()["pending_write"],
                         "읽기만 오간 구간이 쓰기 표시를 세웠다")

    def test_failed_copy_retries_on_idle_without_new_jobs(self):
        clock = _Clock()
        app = self._app(clock)
        app.store = _FlakyStore(self.live)
        app._snapshots.mark_dirty()
        clock.advance(300)
        self.assertTrue(app._maybe_snapshot(wrote=False).startswith("error"))
        self.assertTrue(app._snapshots.detail()["pending_write"])
        self.assertFalse(os.path.exists(self.snap))
        clock.advance(300)
        self.assertEqual(app._maybe_snapshot(wrote=False), "ok")
        self.assertEqual(Path(self.snap).read_bytes(), b"BURST")
        self.assertEqual(app.store.attempts, 2)

    def test_the_app_wires_a_tick_into_its_queue(self):
        app = VincApp(store=None)
        self.addCleanup(app.jobs.shutdown, drain=False)
        self.assertEqual(app.jobs._tick_s, app._snapshots.every / 10.0)



class WriterFence(_Enabled):
    OLD, NEW = "vinc-hub--0000230", "vinc-hub--0000231"

    def setUp(self):
        super().setUp()
        self._rev = os.environ.get(persistence.REVISION_ENV)
        self.addCleanup(self._restore_rev)

    def _restore_rev(self):
        if self._rev is None:
            os.environ.pop(persistence.REVISION_ENV, None)
        else:
            os.environ[persistence.REVISION_ENV] = self._rev

    def _as(self, revision):
        os.environ[persistence.REVISION_ENV] = revision

    def _save(self, payload: bytes, store=None) -> str:
        Path(self.live).write_bytes(payload)
        return persistence.save_snapshot(store or _FakeStore(self.live))

    def _marker(self) -> str:
        return Path(self.snap + persistence.WRITER_SUFFIX).read_text(encoding="utf-8").strip()

    def test_off_without_a_revision(self):
        os.environ.pop(persistence.REVISION_ENV, None)
        self.assertEqual(persistence.claim_writer(), "off")
        self.assertEqual(self._save(b"DESKTOP"), "ok")
        self.assertFalse(os.path.exists(self.snap + persistence.WRITER_SUFFIX))

    def test_the_stopped_revision_cannot_overwrite_after_the_new_one_claims(self):
        self._as(self.OLD)
        self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(self._save(b"FINAL-OF-OLD"), "ok")
        self._as(self.NEW)
        self.assertEqual(persistence.claim_writer(), "claimed")
        self._as(self.OLD)
        self.assertEqual(persistence.claim_writer(), f"fenced: {self.NEW}")
        self.assertEqual(self._save(b"ZOMBIE"), f"fenced: {self.NEW}")
        self.assertEqual(Path(self.snap).read_bytes(), b"FINAL-OF-OLD")
        self.assertFalse(os.path.exists(self.snap + persistence.PREV_SUFFIX),
                         "막힌 쪽이 세대를 물려서도 안 된다")
        self.assertEqual(self._marker(), self.NEW, "번호가 작은 쪽이 표식을 되돌리면 안 된다")

    def test_the_new_revision_still_writes(self):
        self._as(self.OLD)
        persistence.claim_writer()
        self.assertEqual(self._save(b"GEN1"), "ok")
        self._as(self.NEW)
        persistence.claim_writer()
        self.assertEqual(self._save(b"GEN2"), "ok")
        self.assertEqual(Path(self.snap).read_bytes(), b"GEN2")

    def test_a_claim_during_the_copy_stops_the_swap(self):
        self._as(self.OLD)
        persistence.claim_writer()
        self.assertEqual(self._save(b"GEN1"), "ok")
        test = self

        class _ClaimMidCopy(_FakeStore):
            def snapshot(self, dest_dir):
                out = super().snapshot(dest_dir)
                test._as(test.NEW)
                persistence.claim_writer()
                test._as(test.OLD)
                return out

        self.assertEqual(self._save(b"ZOMBIE", _ClaimMidCopy(self.live)), f"fenced: {self.NEW}")
        self.assertEqual(Path(self.snap).read_bytes(), b"GEN1")
        self.assertFalse(any(n.startswith(persistence.STAGE_PREFIX)
                             for n in os.listdir(os.path.dirname(self.snap))),
                         "막혀도 스테이징 찌꺼기는 치운다")

    def test_the_same_revision_does_not_rewrite_the_marker(self):
        self._as(self.NEW)
        self.assertEqual(persistence.claim_writer(), "claimed")
        before = os.stat(self.snap + persistence.WRITER_SUFFIX).st_mtime_ns
        os.utime(self.snap + persistence.WRITER_SUFFIX, ns=(before - 10**9, before - 10**9))
        self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(os.stat(self.snap + persistence.WRITER_SUFFIX).st_mtime_ns,
                         before - 10**9)

    def _refusing_replace(self, refusals):
        real = os.replace
        calls = {"n": 0}

        def replace(src, dst):
            calls["n"] += 1
            if calls["n"] <= refusals:
                raise PermissionError(13, "Permission denied", src, None, dst)
            return real(src, dst)
        return replace, calls

    def _leftover_temps(self):
        return [n for n in os.listdir(os.path.dirname(self.snap)) if n.endswith(".tmp")]

    def test_a_refused_rename_is_retried_and_the_claim_holds(self):
        replace, calls = self._refusing_replace(2)
        self._as(self.NEW)
        with mock.patch.object(persistence.os, "replace", replace), \
                mock.patch.object(persistence.time, "sleep", lambda s: None):
            self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(calls["n"], 3)
        self.assertEqual(self._marker(), self.NEW)
        self.assertEqual(self._leftover_temps(), [])

    def test_a_rename_refused_every_time_writes_the_marker_in_place(self):
        replace, calls = self._refusing_replace(99)
        self._as(self.OLD)
        persistence.claim_writer()
        self._as(self.NEW)
        with mock.patch.object(persistence.os, "replace", replace), \
                mock.patch.object(persistence.time, "sleep", lambda s: None):
            self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(calls["n"], 5)
        self.assertEqual(self._marker(), self.NEW)
        self.assertEqual(self._leftover_temps(), [])
        self._as(self.OLD)
        self.assertEqual(self._save(b"ZOMBIE"), f"fenced: {self.NEW}")

    def test_a_newer_writer_seen_before_the_in_place_write_is_not_overwritten(self):
        self._as(self.NEW)
        newer = "vinc-hub--0000999"
        marker = self.snap + persistence.WRITER_SUFFIX

        def replace(src, dst):
            Path(marker).write_text(newer + "\n", encoding="utf-8")
            raise PermissionError(13, "Permission denied", src, None, dst)
        with mock.patch.object(persistence.os, "replace", replace), \
                mock.patch.object(persistence.time, "sleep", lambda s: None):
            self.assertEqual(persistence.claim_writer(), f"fenced: {newer}")
        self.assertEqual(self._marker(), newer)
        self.assertEqual(self._leftover_temps(), [])

    def test_a_claim_refused_entirely_reports_an_error_and_leaves_no_temp(self):
        replace, _ = self._refusing_replace(99)
        self._as(self.NEW)
        real_open = open
        marker = self.snap + persistence.WRITER_SUFFIX

        def refusing_open(path, mode="r", *a, **kw):
            if path == marker and "w" in mode:
                raise PermissionError(13, "Permission denied", path)
            return real_open(path, mode, *a, **kw)
        with mock.patch.object(persistence.os, "replace", replace), \
                mock.patch.object(persistence.time, "sleep", lambda s: None), \
                mock.patch("builtins.open", refusing_open):
            result = persistence.claim_writer()
        self.assertTrue(result.startswith("error: PermissionError"), result)
        self.assertEqual(self._leftover_temps(), [])
        self.assertFalse(os.path.exists(marker))

    def test_an_unreadable_marker_does_not_fence(self):
        Path(self.snap + persistence.WRITER_SUFFIX).write_text("hand-edited", encoding="utf-8")
        self._as(self.OLD)
        self.assertIsNone(persistence.newer_writer())
        self.assertEqual(self._save(b"GEN1"), "ok")


class ReplicaFence(_Enabled):
    REV = "vinc-hub--0000452"
    A, B = REV + "@vinc-hub--0000452-aaa", REV + "@vinc-hub--0000452-bbb"

    def setUp(self):
        super().setUp()
        saved = {k: os.environ.get(k) for k in (persistence.REVISION_ENV, persistence.REPLICA_ENV)}

        def restore():
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.addCleanup(restore)

    def _save(self, payload: bytes) -> str:
        Path(self.live).write_bytes(payload)
        return persistence.save_snapshot(_FakeStore(self.live))

    def _marker(self) -> str:
        return Path(self.snap + persistence.WRITER_SUFFIX).read_text(encoding="utf-8").strip()

    def _as_replica(self, identity):
        rev, _, rep = identity.partition("@")
        os.environ[persistence.REVISION_ENV] = rev
        if rep:
            os.environ[persistence.REPLICA_ENV] = rep
        else:
            os.environ.pop(persistence.REPLICA_ENV, None)

    def test_identity_carries_the_replica(self):
        self._as_replica(self.A)
        self.assertEqual(persistence.writer_identity(), self.A)
        self._as_replica(self.REV)
        self.assertEqual(persistence.writer_identity(), self.REV)

    def test_the_new_replica_takes_over_and_the_old_one_is_fenced(self):
        self._as_replica(self.A)
        self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(self._save(b"FINAL-OF-A"), "ok")
        self._as_replica(self.B)
        self.assertEqual(persistence.claim_writer(), "claimed", "넘김 뒤의 새 레플리카는 자격을 가져간다")
        self.assertEqual(self._marker(), self.B)
        self.assertEqual(self._save(b"B1"), "ok")
        self._as_replica(self.A)
        self.assertEqual(self._save(b"LATE-A"), f"fenced: {self.B}")
        self.assertEqual(Path(self.snap).read_bytes(), b"B1")

    def test_a_marker_without_a_replica_is_not_told_apart(self):
        Path(self.snap + persistence.WRITER_SUFFIX).write_text(self.REV + "\n", encoding="utf-8")
        self._as_replica(self.B)
        self.assertIsNone(persistence.newer_writer(), "옛 표식과 같은 리비전은 가르지 않는다")
        self.assertEqual(persistence.claim_writer(), "claimed")
        self.assertEqual(self._marker(), self.B)

    def test_a_newer_revision_still_fences_every_replica_of_the_old_one(self):
        self._as_replica(self.A)
        persistence.claim_writer()
        self._as_replica("vinc-hub--0000453@vinc-hub--0000453-ccc")
        self.assertEqual(persistence.claim_writer(), "claimed")
        self._as_replica(self.B)
        self.assertEqual(persistence.claim_writer(), "fenced: vinc-hub--0000453@vinc-hub--0000453-ccc")

    def test_displaces(self):
        self.assertTrue(persistence.displaces(self.B, self.A))
        self.assertFalse(persistence.displaces(self.A, self.A))
        self.assertFalse(persistence.displaces(self.REV, self.A))
        self.assertTrue(persistence.displaces("vinc-hub--0000453", self.A))
        self.assertFalse(persistence.displaces("vinc-hub--0000451@x", self.A))
