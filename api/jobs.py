# -*- coding: utf-8 -*-
from __future__ import annotations

import queue
import sys
import threading
import time
from contextvars import copy_context
from dataclasses import dataclass, field
from typing import Callable

from store import graph_access
from store.write_waits import WRITE_WAITS, current_kind

QUEUED = "queued"
RUNNING = "running"
DONE = "done"
ERROR = "error"
CANCELLED = "cancelled"
EXPIRED = "expired"
READ_ONLY_KINDS = frozenset({"topic-conversion.preflight"})
DEFAULT_RETENTION_S = 600.0
DEFAULT_MAX_FINISHED = 500
DEFAULT_POLL_GRACE_S = 60.0
DEFAULT_MAX_EXPIRED = 4096
_WAKE = object()
_ANY_OWNER = object()


@dataclass
class Job:
    id: str
    kind: str
    status: str = QUEUED
    result: dict | None = None
    error: str | None = None
    error_exc: BaseException | None = field(default=None, repr=False)
    write_may_have_applied: bool = False
    owner: str | None = None
    progress: dict | None = None
    queued_at: float = field(default=0.0, repr=False)
    started_at: float = field(default=0.0, repr=False)
    finished_at: float = field(default=0.0, repr=False)
    finished_mono: float | None = field(default=None, repr=False)
    last_polled_at: float | None = field(default=None, repr=False)
    _done: threading.Event = field(default_factory=threading.Event, repr=False)

    def to_dict(self) -> dict:
        result = {"job_id": self.id, "kind": self.kind, "status": self.status,
                  "result": self.result, "error": self.error}
        if self.progress is not None:
            result["progress"] = dict(self.progress)
        if self.status == ERROR and self.write_may_have_applied:
            result.update(retryable=False, write_may_have_applied=True)
        elif self.status == CANCELLED:
            result.update(retryable=True, write_may_have_applied=False)
        return result


class JobError(RuntimeError):

    def __init__(self, message, *, job_id=None, write_may_have_applied=False,
                 cause: BaseException | None = None, timed_out: bool = False):
        super().__init__(message)
        self.job_id = job_id
        self.write_may_have_applied = write_may_have_applied
        self.cause = cause
        self.timed_out = timed_out


DEFAULT_SYNC_TIMEOUT = 600.0

_FROM_REQUEST = object()


class JobQueue:

    def __init__(self, *, on_idle=None, on_before_done=None, on_before_run=None,
                 tick_s: float | None = None, waits=None, owner_of=None,
                 defer_ack=None, retention_s: float = DEFAULT_RETENTION_S,
                 max_finished: int = DEFAULT_MAX_FINISHED,
                 poll_grace_s: float | None = None,
                 max_expired: int = DEFAULT_MAX_EXPIRED,
                 clock: Callable[[], float] | None = None) -> None:
        self._on_idle = on_idle
        self._defer_ack = defer_ack
        self._parked: list[tuple[Job, dict]] = []
        self._owner_of = owner_of
        self._waits = waits if waits is not None else WRITE_WAITS
        self._on_before_done = on_before_done
        self._on_before_run = on_before_run
        self._tick_s = tick_s
        self._retention_s = max(0.0, float(retention_s))
        self._max_finished = max(0, int(max_finished))
        self._poll_grace_s = (
            min(DEFAULT_POLL_GRACE_S, self._retention_s)
            if poll_grace_s is None else max(0.0, float(poll_grace_s))
        )
        self._max_expired = max(0, int(max_expired))
        self._clock = clock or time.monotonic
        self._q: "queue.Queue" = queue.Queue()
        self._jobs: dict[str, Job] = {}
        self._expired: dict[str, str | None] = {}
        self._lock = threading.Lock()
        self._counter = 0
        self._stopping = threading.Event()
        self._worker: threading.Thread | None = None
        self._revivals = 0
        self._idle_failures = 0
        self._idle_consecutive_failures = 0
        self._idle_last_failure: str | None = None
        self._idle_last_failure_at: str | None = None
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._stopping.is_set():
                return
            if self._worker is not None and self._worker.is_alive():
                return
            if self._worker is not None:
                self._revivals += 1
            self._worker = threading.Thread(target=self._run, name="vinc-job-worker",
                                            daemon=True)
            self._worker.start()

    def worker_alive(self) -> bool:
        w = self._worker
        return bool(w and w.is_alive())

    def _next_id(self) -> str:
        with self._lock:
            self._counter += 1
            return f"job-{self._counter}"

    def _owner(self, owner) -> str | None:
        if owner is _FROM_REQUEST:
            owner = self._owner_of() if self._owner_of is not None else None
        return owner if isinstance(owner, str) and owner else None

    def submit(self, kind: str, fn: Callable, *, _sync: bool = False,
               owner=_FROM_REQUEST, with_job: bool = False) -> Job:
        job = Job(self._next_id(), kind, owner=self._owner(owner))
        now = self._clock()
        with self._lock:
            self._prune_locked(now)
            self._jobs[job.id] = job
        context = copy_context()
        def guarded():
            current_kind.set(kind)
            if self._on_before_run is not None:
                self._on_before_run(job)
            return fn(job) if with_job else fn()
        self._waits.enqueued(job.id, kind, sync=_sync)
        job.queued_at = time.perf_counter()
        self._q.put((job, lambda: context.run(guarded)))
        self._ensure_worker()
        return job

    def run_sync(self, kind: str, fn: Callable[[], dict],
                 *, timeout: float | None = DEFAULT_SYNC_TIMEOUT, owner=_FROM_REQUEST,
                 on_queued: Callable[[Job], None] | None = None) -> dict:
        job = self.submit(kind, fn, _sync=True, owner=owner)
        if on_queued is not None:
            on_queued(job)
        if not job._done.wait(timeout=timeout):
            self._waits.timed_out(kind)
            cancelled = False
            with self._lock:
                if job.status == QUEUED:
                    job.status = CANCELLED
                    job.error = f"job {job.id}({kind}) cancelled after {timeout}s timeout before start"
                    job.finished_at = time.perf_counter()
                    now = self._clock()
                    job.finished_mono = now
                    self._prune_locked(now)
                    job._done.set()
                    cancelled = True
                status_now = job.status
            if cancelled:
                self._waits.cancelled(job.id)
                raise JobError(
                    f"job {job.id}({kind}) did not start within {timeout}s and was cancelled.",
                    job_id=job.id, write_may_have_applied=False, timed_out=True)
            raise JobError(
                f"job {job.id}({kind}) did not finish within {timeout}s; "
                f"still running ({job.id}, status={status_now}).",
                job_id=job.id, write_may_have_applied=True, timed_out=True)
        graph_access.note_job((job.started_at - job.queued_at) * 1000.0,
                              (job.finished_at - job.started_at) * 1000.0)
        if job.status == ERROR:
            raise JobError(job.error or f"job {job.id} failed", job_id=job.id,
                           write_may_have_applied=job.write_may_have_applied,
                           cause=job.error_exc)
        return job.result if job.result is not None else {}

    def _expire_locked(self, job: Job) -> None:
        self._jobs.pop(job.id, None)
        if self._max_expired > 0:
            self._expired.pop(job.id, None)
            self._expired[job.id] = job.owner
            while len(self._expired) > self._max_expired:
                self._expired.pop(next(iter(self._expired)))

    def _prune_locked(self, now: float) -> None:
        finished: list[tuple[float, Job]] = []
        for job in list(self._jobs.values()):
            if job.status not in (DONE, ERROR, CANCELLED) or job.finished_mono is None:
                continue
            last_active = (
                max(job.finished_mono, job.last_polled_at)
                if job.last_polled_at is not None else job.finished_mono
            )
            if now - last_active >= self._retention_s:
                self._expire_locked(job)
                continue
            finished.append((last_active, job))
        excess = len(finished) - self._max_finished
        if excess <= 0:
            return
        evictable = [
            (last_active, job) for last_active, job in finished
            if not (job.last_polled_at is not None and (now - job.last_polled_at) < self._poll_grace_s)
        ]
        evictable.sort(key=lambda item: item[0])
        for _, job in evictable[:excess]:
            self._expire_locked(job)

    def _is_past_job_id(self, job_id: str) -> bool:
        if not job_id.startswith("job-"):
            return False
        tail = job_id[4:]
        if not tail.isdigit():
            return False
        return 1 <= int(tail) <= self._counter

    def get(self, job_id: str, *, owner=_ANY_OWNER) -> Job | str | None:
        now = self._clock()
        with self._lock:
            self._prune_locked(now)
            job = self._jobs.get(job_id)
            if job is not None:
                if owner is not _ANY_OWNER and job.owner != owner:
                    return None
                job.last_polled_at = now
                return job
            if job_id in self._expired:
                if owner is not _ANY_OWNER and self._expired[job_id] != owner:
                    return None
                return EXPIRED
            if owner is _ANY_OWNER and self._is_past_job_id(job_id):
                return EXPIRED
            return None

    def wake(self) -> None:
        self._q.put(_WAKE)

    def _settle(self, job: Job) -> None:
        self._waits.finished(job.id, ok=job.status == DONE)
        job.finished_at = time.perf_counter()
        now = self._clock()
        with self._lock:
            job.finished_mono = now
            self._prune_locked(now)
        job._done.set()
        self._q.task_done()

    def _release_parked(self) -> None:
        if not self._parked:
            return
        first, result = self._parked[0]
        if self._defer_ack(first, result):
            return
        parked, self._parked = self._parked, []
        for job, normalized in parked:
            try:
                self._on_before_done(job, normalized)
                job.result = normalized
                job.status = DONE
            except BaseException as exc:   # noqa: BLE001 — 잡 격리
                job.write_may_have_applied = True
                job.error = f"{type(exc).__name__}: {exc}"
                job.error_exc = exc
                job.status = ERROR
            finally:
                self._settle(job)

    def _run(self) -> None:
        while True:
            try:
                self._release_parked()
            except Exception as exc:                  # noqa: BLE001
                print(f"[jobs] parked ack release failed: {type(exc).__name__}: {exc}",
                      file=sys.stderr, flush=True)
            try:
                item = self._q.get(timeout=self._tick_s) if self._tick_s else self._q.get()
            except queue.Empty:
                if self._stopping.is_set():
                    continue
                self._idle_tick(wrote=False)
                continue
            if item is None:
                self._q.task_done()
                break
            if item is _WAKE:
                self._q.task_done()
                continue
            job, fn = item
            with self._lock:
                if job.status != QUEUED:
                    self._q.task_done()
                    continue
                job.status = RUNNING
                job.started_at = time.perf_counter()
            self._waits.started(job.id)
            parked = False
            try:
                result = fn()
                normalized = result if isinstance(result, dict) else {"result": result}
                if (self._on_before_done is not None and job.kind not in READ_ONLY_KINDS
                        and self._defer_ack is not None and self._defer_ack(job, normalized)):
                    self._parked.append((job, normalized))
                    parked = True
                elif self._on_before_done is not None and job.kind not in READ_ONLY_KINDS:
                    try:
                        self._on_before_done(job, normalized)
                    except BaseException:
                        job.write_may_have_applied = True
                        raise
                if not parked:
                    job.result = normalized
                    job.status = DONE
            except BaseException as exc:   # noqa: BLE001 — 잡 격리(어떤 잡도 워커를 못 죽인다)
                job.error = f"{type(exc).__name__}: {exc}"
                job.error_exc = exc
                job.status = ERROR
            finally:
                if not parked:
                    self._settle(job)
            self._idle_tick(wrote=job.kind not in READ_ONLY_KINDS)

    def _idle_tick(self, *, wrote: bool) -> None:
        try:
            with self._lock:
                self._prune_locked(self._clock())
            if self._on_idle is not None:
                with self._waits.blocking():
                    self._on_idle(wrote=wrote)
            self._waits.maybe_log()
            with self._lock:
                self._idle_consecutive_failures = 0
        except Exception as exc:                      # noqa: BLE001
            with self._lock:
                self._idle_failures += 1
                self._idle_consecutive_failures += 1
                self._idle_last_failure = f"{type(exc).__name__}: {str(exc)[:200]}"
                self._idle_last_failure_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            print(f"[jobs] on_idle 실패(계속 진행): {type(exc).__name__}: {exc}",
                  file=sys.stderr, flush=True)

    def idle_health(self, *, failing_after: int = 3) -> dict:
        with self._lock:
            out: dict = {
                "failure_count": self._idle_failures,
                "last_failure": self._idle_last_failure,
            }
            if self._idle_last_failure_at is not None:
                out["last_failure_at"] = self._idle_last_failure_at
            if self._idle_consecutive_failures:
                out["consecutive_failures"] = self._idle_consecutive_failures
            if failing_after and self._idle_consecutive_failures >= failing_after:
                out["failing"] = True
            return out

    def shutdown(self, *, drain: bool = True) -> None:
        if self._stopping.is_set():
            return
        self._stopping.set()
        if drain:
            self._q.join()
        self._q.put(None)
        w = self._worker
        if w is not None:
            w.join(timeout=5.0)
        try:
            self._waits.maybe_log(force=True)
        except Exception:                       # noqa: BLE001 — 종료를 막지 않는다
            pass
