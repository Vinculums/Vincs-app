# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.jobs import JobQueue, JobError, DONE, ERROR, EXPIRED, RUNNING  # noqa: E402


class JobQueueTests(unittest.TestCase):
    def setUp(self):
        self.jq = JobQueue()

    def tearDown(self):
        self.jq.shutdown(drain=False)

    def test_run_sync_returns_result(self):
        res = self.jq.run_sync("t", lambda: {"ok": 1})
        self.assertEqual(res, {"ok": 1})

    def test_run_sync_wraps_non_dict(self):
        res = self.jq.run_sync("t", lambda: 42)
        self.assertEqual(res, {"result": 42})

    def test_submit_is_async_then_completes(self):
        job = self.jq.submit("t", lambda: {"done": True})
        job._done.wait(timeout=2.0)
        got = self.jq.get(job.id)
        self.assertEqual(got.status, DONE)
        self.assertEqual(got.result, {"done": True})
        self.assertEqual(got.to_dict()["job_id"], job.id)

    def test_error_isolated_and_raised_in_sync(self):
        def boom():
            raise ValueError("nope")
        with self.assertRaises(JobError):
            self.jq.run_sync("t", boom)
        self.assertEqual(self.jq.run_sync("t", lambda: {"alive": 1}), {"alive": 1})

    def test_error_status_recorded(self):
        job = self.jq.submit("t", lambda: (_ for _ in ()).throw(RuntimeError("x")))
        job._done.wait(timeout=2.0)
        got = self.jq.get(job.id)
        self.assertEqual(got.status, ERROR)
        self.assertIn("RuntimeError", got.error)

    def test_single_worker_serializes_writes(self):
        overlap = {"max": 0, "cur": 0}
        lock = threading.Lock()
        gate = threading.Event()

        def work():
            with lock:
                overlap["cur"] += 1
                overlap["max"] = max(overlap["max"], overlap["cur"])
            gate.wait(0.05)
            with lock:
                overlap["cur"] -= 1
            return {"ok": 1}

        jobs = [self.jq.submit("t", work) for _ in range(5)]
        for j in jobs:
            j._done.wait(timeout=3.0)
        self.assertEqual(overlap["max"], 1, "잡이 동시 실행됨 — 단일 워커 직렬화 위반(R4)")

    def test_get_unknown_job_is_none(self):
        self.assertIsNone(self.jq.get("job-999"))

    def test_system_exit_does_not_kill_worker(self):
        def suicidal():
            raise SystemExit(1)
        with self.assertRaises(JobError):
            self.jq.run_sync("t", suicidal)
        self.assertTrue(self.jq.worker_alive(), "SystemExit 이 워커를 죽였다")
        self.assertEqual(self.jq.run_sync("t", lambda: {"alive": 1}), {"alive": 1})

    def test_keyboard_interrupt_does_not_kill_worker(self):
        def interrupted():
            raise KeyboardInterrupt()
        with self.assertRaises(JobError):
            self.jq.run_sync("t", interrupted)
        self.assertTrue(self.jq.worker_alive())
        self.assertEqual(self.jq.run_sync("t", lambda: {"alive": 1}), {"alive": 1})

    def test_worker_revives_if_it_ever_dies(self):
        self.jq._q.put(None)
        for _ in range(50):
            if not self.jq.worker_alive():
                break
            threading.Event().wait(0.02)
        self.assertFalse(self.jq.worker_alive(), "워커가 멈추지 않아 이 테스트가 무의미하다")

        overlap = {"max": 0, "cur": 0}
        lock = threading.Lock()

        def work():
            with lock:
                overlap["cur"] += 1
                overlap["max"] = max(overlap["max"], overlap["cur"])
            threading.Event().wait(0.03)
            with lock:
                overlap["cur"] -= 1
            return {"ok": 1}

        jobs = [self.jq.submit("t", work) for _ in range(4)]
        for j in jobs:
            self.assertTrue(j._done.wait(timeout=5.0), "되살아난 워커가 잡을 안 돌린다")
        self.assertTrue(self.jq.worker_alive())
        self.assertEqual(overlap["max"], 1, "되살리기가 워커를 둘로 만들었다(R4 위반)")

    def test_run_sync_times_out_honestly(self):
        gate = threading.Event()
        try:
            with self.assertRaises(JobError) as ctx:
                self.jq.run_sync("t", lambda: gate.wait(30) or {"ok": 1}, timeout=0.2)
            self.assertIn("0.2", str(ctx.exception))
        finally:
            gate.set()

    def test_default_timeout_is_finite(self):
        from api.jobs import DEFAULT_SYNC_TIMEOUT
        self.assertIsNotNone(DEFAULT_SYNC_TIMEOUT)
        self.assertGreater(DEFAULT_SYNC_TIMEOUT, 0)

    def test_shutdown_drains_pending(self):
        jq = JobQueue()
        seen = []
        for i in range(3):
            jq.submit("t", lambda i=i: seen.append(i) or {"i": i})
        jq.shutdown(drain=True)
        self.assertEqual(sorted(seen), [0, 1, 2])


class BeforeDoneTests(unittest.TestCase):
    def test_completion_waits_for_required_hook(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def before_done(job, result):
            self.assertEqual(job.status, RUNNING)
            self.assertEqual(result, {"written": True})
            entered.set()
            if not release.wait(2.0):
                raise TimeoutError("test hook was not released")

        jq = JobQueue(on_before_done=before_done)
        self.addCleanup(jq.shutdown, drain=False)
        job = jq.submit("write", lambda: {"written": True})
        self.assertTrue(entered.wait(2.0))
        self.assertEqual(job.status, RUNNING)
        self.assertIsNone(job.result)
        self.assertFalse(job._done.is_set())
        release.set()
        self.assertTrue(job._done.wait(2.0))
        self.assertEqual(job.status, DONE)
        self.assertEqual(job.result, {"written": True})

    def test_hook_failure_cannot_be_observed_as_success(self):
        mutations = []

        def before_done(_job, _result):
            if len(mutations) == 1:
                raise RuntimeError("persistent promotion failed; commit uncertain")

        jq = JobQueue(on_before_done=before_done)
        self.addCleanup(jq.shutdown, drain=False)
        with self.assertRaisesRegex(JobError, "commit uncertain"):
            jq.run_sync("write", lambda: mutations.append("local") or {"written": True})
        failed = jq.get("job-1")
        self.assertEqual(mutations, ["local"], "failure does not roll back the live store")
        self.assertEqual(failed.status, ERROR)
        self.assertIsNone(failed.result)
        self.assertIn("commit uncertain", failed.error)
        self.assertEqual(jq.run_sync("write", lambda: mutations.append("next") or
                                     {"written": True}), {"written": True})


class OwnerTests(unittest.TestCase):

    def setUp(self):
        self.current = None
        self.jq = JobQueue(owner_of=lambda: self.current)

    def tearDown(self):
        self.jq.shutdown(drain=False)

    def test_a_job_takes_the_owner_of_the_request_that_made_it(self):
        self.current = "user:alice"
        job = self.jq.submit("t", lambda: {"ok": 1})
        self.jq.run_sync("t", lambda: {"ok": 2})
        self.current = "user:bob"
        self.assertEqual(self.jq.get(job.id).owner, "user:alice")
        self.assertEqual(self.jq.get("job-2").owner, "user:alice")

    def test_an_explicit_owner_wins_and_none_means_no_owner(self):
        self.current = "user:alice"
        self.assertIsNone(self.jq.submit("t", lambda: {}, owner=None).owner)
        self.assertEqual(self.jq.submit("t", lambda: {}, owner="team:x").owner, "team:x")

    def test_an_empty_or_non_string_owner_is_no_owner(self):
        for value in ("", 7, {"id": "user:alice"}):
            self.current = value
            self.assertIsNone(self.jq.submit("t", lambda: {}).owner, value)

    def test_the_owner_is_not_in_the_wire_shape(self):
        self.current = "user:alice"
        job = self.jq.submit("t", lambda: {})
        job._done.wait(2.0)
        self.assertNotIn("owner", job.to_dict())

    def test_without_a_hook_jobs_have_no_owner(self):
        jq = JobQueue()
        try:
            self.assertIsNone(jq.submit("t", lambda: {}).owner)
        finally:
            jq.shutdown(drain=False)


class _Idle:

    def __init__(self):
        self.calls: list[bool] = []
        self.rang = threading.Event()

    def __call__(self, *, wrote: bool):
        self.calls.append(wrote)
        self.rang.set()


class IdleTickTests(unittest.TestCase):

    def _queue(self, idle, **kw) -> JobQueue:
        jq = JobQueue(on_idle=idle, **kw)
        self.addCleanup(jq.shutdown, drain=False)
        return jq

    def test_tick_fires_with_no_job_at_all(self):
        idle = _Idle()
        self._queue(idle, tick_s=0.01)
        self.assertTrue(idle.rang.wait(5.0), "잡이 없으면 워커가 영영 안 깬다")
        self.assertEqual(idle.calls[0], False, "쓰기가 없었는데 있었다고 말했다")

    def test_a_finished_job_reports_a_write(self):
        idle = _Idle()
        jq = self._queue(idle)
        jq.run_sync("t", lambda: {"ok": 1})
        self.assertTrue(idle.rang.wait(5.0))
        self.assertEqual(idle.calls, [True])

    def test_a_tick_stops_once_shutdown_has_started(self):
        second = threading.Event()
        calls = []

        def on_idle(*, wrote):
            calls.append(wrote)
            if len(calls) == 1:
                jq._stopping.set()
            else:
                second.set()

        jq = JobQueue(on_idle=on_idle, tick_s=0.01)
        self.addCleanup(jq._q.put, None)
        self.assertFalse(second.wait(0.3),
                         "종료가 시작된 뒤에도 유휴 틱이 계속 떴다 — close() 가 "
                         "메인 스레드에서 밟는 close→reopen 과 겹친다")

    def test_ticking_does_not_disturb_job_order_or_draining(self):
        seen = []
        jq = JobQueue(on_idle=_Idle(), tick_s=0.01)
        for i in range(3):
            jq.submit("t", lambda i=i: seen.append(i) or {"i": i})
        jq.shutdown(drain=True)
        self.assertEqual(seen, [0, 1, 2])


class RetentionTests(unittest.TestCase):

    def test_finished_jobs_stay_bounded_and_expired_is_distinct_from_unknown(self):
        now = [100.0]
        jq = JobQueue(max_finished=5, retention_s=300.0, clock=lambda: now[0])
        self.addCleanup(jq.shutdown, drain=False)
        jobs = []
        for i in range(40):
            now[0] += 1.0
            job = jq.submit("t", lambda i=i: {"i": i})
            self.assertTrue(job._done.wait(timeout=2.0))
            jobs.append(job)
        self.assertLessEqual(len(jq._jobs), 5)
        self.assertEqual(jq.get(jobs[0].id), EXPIRED)
        self.assertEqual(jq.get(jobs[10].id), EXPIRED)
        self.assertIsNone(jq.get("job-99999"))
        self.assertIsNone(jq.get("not-a-job"))
        newest = jq.get(jobs[-1].id)
        self.assertIsNotNone(newest)
        self.assertNotEqual(newest, EXPIRED)
        self.assertEqual(newest.status, DONE)

    def test_finished_jobs_expire_after_retention_window(self):
        now = [10.0]
        jq = JobQueue(max_finished=50, retention_s=30.0, clock=lambda: now[0])
        self.addCleanup(jq.shutdown, drain=False)
        job = jq.submit("t", lambda: {"ok": True})
        self.assertTrue(job._done.wait(timeout=2.0))
        now[0] += 29.0
        still = jq.get(job.id)
        self.assertEqual(still.status, DONE)
        now[0] += 31.0
        self.assertEqual(jq.get(job.id), EXPIRED)
        self.assertNotIn(job.id, jq._jobs)
        self.assertIsNone(jq.get("job-99999"))

    def test_recently_polled_and_running_jobs_are_kept(self):
        now = [100.0]
        jq = JobQueue(max_finished=5, retention_s=30.0, poll_grace_s=15.0, clock=lambda: now[0])
        self.addCleanup(jq.shutdown, drain=False)
        polled = jq.submit("t", lambda: {"keep": True})
        self.assertTrue(polled._done.wait(timeout=2.0))
        self.assertEqual(jq.get(polled.id).status, DONE)
        for i in range(20):
            now[0] += 0.1
            j = jq.submit("t", lambda i=i: {"i": i})
            self.assertTrue(j._done.wait(timeout=2.0))
        self.assertLessEqual(len(jq._jobs), 5)
        self.assertEqual(jq.get(polled.id).status, DONE)
        self.assertEqual(jq.get("job-2"), EXPIRED)
        now[0] += 20.0
        self.assertEqual(jq.get(polled.id).status, DONE)
        now[0] += 25.0
        self.assertEqual(jq.get(polled.id).status, DONE)
        now[0] += 35.0
        self.assertEqual(jq.get(polled.id), EXPIRED)

        started = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def long_work():
            started.set()
            release.wait(timeout=5.0)
            return {"long": True}

        running = jq.submit("t", long_work)
        self.assertTrue(started.wait(timeout=2.0))
        now[0] += 500.0
        got = jq.get(running.id)
        self.assertEqual(got.status, RUNNING)
        release.set()
        self.assertTrue(running._done.wait(timeout=2.0))
        self.assertEqual(jq.get(running.id).status, DONE)

    def test_expired_job_http_response_and_owner_isolation(self):
        import tempfile
        from api.server import VincApp
        from store.config import load_config
        now = [10.0]
        jq = JobQueue(max_finished=2, retention_s=5.0, clock=lambda: now[0])
        self.addCleanup(jq.shutdown, drain=False)
        with tempfile.TemporaryDirectory() as tmp:
            app = VincApp(cfg=load_config({"data_dir": tmp}), store=None, jobs=jq, quiet_boot=True)
            job = jq.submit("t", lambda: {"secret": 1}, owner="user:alice")
            self.assertTrue(job._done.wait(timeout=2.0))
            now[0] += 10.0
            code_alice, body_alice = app.get_job(job.id, {"owner": "user:alice"})
            self.assertEqual(code_alice, 410)
            self.assertEqual(body_alice["status"], EXPIRED)
            self.assertEqual(body_alice["job_id"], job.id)
            code_bob, body_bob = app.get_job(job.id, {"owner": "user:bob"})
            self.assertEqual(code_bob, 404)
            self.assertEqual(body_bob, {"error": f"no such job: {job.id}"})
            code_unknown, body_unknown = app.get_job("job-99999", {"owner": "user:alice"})
            self.assertEqual(code_unknown, 404)
            self.assertEqual(body_unknown, {"error": "no such job: job-99999"})
            code_no_owner, body_no_owner = app.get_job(job.id)
            self.assertEqual(code_no_owner, 410)
            self.assertEqual(body_no_owner["status"], EXPIRED)


if __name__ == "__main__":
    unittest.main()
