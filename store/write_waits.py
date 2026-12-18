# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import json
import sys
import threading
import time
from contextlib import contextmanager

BUCKETS_MS = (10, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000, 60000)
MAX_KINDS = 64
MAX_PAIRS = 256
OTHER = "other"
IDLE_TICK = "idle-tick"
OUTSIDE_QUEUE = "outside-queue"
LOG_EVERY_S = 3600.0
LOG_PREFIX = "[write-waits]"

current_kind: contextvars.ContextVar[str] = contextvars.ContextVar("vinc_write_kind",
                                                                  default=OUTSIDE_QUEUE)


class _Hist:
    __slots__ = ("counts", "n", "total", "max")

    def __init__(self):
        self.counts = [0] * (len(BUCKETS_MS) + 1)
        self.n = 0
        self.total = 0.0
        self.max = 0.0

    def add(self, ms: float) -> None:
        ms = max(0.0, ms)
        i = next((i for i, b in enumerate(BUCKETS_MS) if ms <= b), len(BUCKETS_MS))
        self.counts[i] += 1
        self.n += 1
        self.total += ms
        self.max = max(self.max, ms)

    def quantile(self, q: float) -> float:
        if not self.n:
            return 0.0
        rank = q * self.n
        seen = 0
        for i, c in enumerate(self.counts):
            seen += c
            if seen >= rank and c:
                return float(BUCKETS_MS[i]) if i < len(BUCKETS_MS) else round(self.max, 1)
        return round(self.max, 1)

    def to_dict(self) -> dict:
        return {"n": self.n, "total_ms": round(self.total, 1),
                "p50_le_ms": self.quantile(0.5), "p95_le_ms": self.quantile(0.95),
                "max_ms": round(self.max, 1)}


class _Kind:
    __slots__ = ("sync", "polled", "errors", "timeouts", "wait", "run")

    def __init__(self):
        self.sync = self.polled = self.errors = self.timeouts = 0
        self.wait, self.run = _Hist(), _Hist()


class WriteWaits:
    def __init__(self, clock=time.monotonic, *, log=None):
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._started = clock()
        self._last_log = self._started
        self._kinds: dict[str, _Kind] = {}
        self._pairs: dict[tuple[str, str], list] = {}
        self._waiting: dict[object, tuple[str, float]] = {}
        self._running: tuple[object, str, float] | None = None
        self._ddl: dict[str, _Hist] = {}
        self._busy: dict[str, int] = {}

    def _kind(self, kind: str) -> str:
        return kind if kind in self._kinds or len(self._kinds) < MAX_KINDS else OTHER

    def _stats(self, kind: str) -> _Kind:
        return self._kinds.setdefault(self._kind(kind), _Kind())

    def _charge(self, behind: str, start: float, end: float) -> None:
        for kind, enq in self._waiting.values():
            ms = (end - max(start, enq)) * 1000.0
            if ms <= 0:
                continue
            key = (kind, behind)
            if key not in self._pairs and len(self._pairs) >= MAX_PAIRS:
                key = (OTHER, OTHER)
            pair = self._pairs.setdefault(key, [0.0, 0])
            pair[0] += ms
            pair[1] += 1

    def enqueued(self, token, kind: str, *, sync: bool) -> None:
        with self._lock:
            kind = self._kind(kind)
            s = self._stats(kind)
            if sync:
                s.sync += 1
            else:
                s.polled += 1
            self._waiting[token] = (kind, self._clock())

    def started(self, token) -> None:
        with self._lock:
            kind, enq = self._waiting.pop(token, (OTHER, None))
            now = self._clock()
            if enq is not None:
                self._stats(kind).wait.add((now - enq) * 1000.0)
            self._running = (token, kind, now)

    def cancelled(self, token) -> None:
        with self._lock:
            self._waiting.pop(token, None)

    def finished(self, token, *, ok: bool) -> None:
        with self._lock:
            run = self._running
            if run is None or run[0] != token:
                return
            self._running = None
            _, kind, start = run
            now = self._clock()
            s = self._stats(kind)
            s.run.add((now - start) * 1000.0)
            if not ok:
                s.errors += 1
            self._charge(kind, start, now)

    @contextmanager
    def blocking(self, name: str = IDLE_TICK):
        start = self._clock()
        try:
            yield
        finally:
            with self._lock:
                now = self._clock()
                if self._waiting:
                    self._stats(name).run.add((now - start) * 1000.0)
                    self._charge(name, start, now)

    def timed_out(self, kind: str) -> None:
        with self._lock:
            self._stats(kind).timeouts += 1

    def ddl_held(self, ms: float) -> None:
        label = current_kind.get()
        with self._lock:
            if label not in self._ddl and len(self._ddl) >= MAX_KINDS:
                label = OTHER
            self._ddl.setdefault(label, _Hist()).add(ms)

    def store_busy(self, where: str) -> None:
        with self._lock:
            if where in self._busy or len(self._busy) < MAX_KINDS:
                self._busy[where] = self._busy.get(where, 0) + 1
            else:
                self._busy[OTHER] = self._busy.get(OTHER, 0) + 1

    def snapshot(self, *, top: int = 20) -> dict:
        with self._lock:
            now = self._clock()
            pairs = sorted(self._pairs.items(), key=lambda kv: -kv[1][0])[:top]
            return {
                "uptime_s": round(now - self._started, 1),
                "buckets_ms": list(BUCKETS_MS),
                "kinds": {k: {"sync": s.sync, "polled": s.polled, "errors": s.errors,
                              "timeouts": s.timeouts, "wait": s.wait.to_dict(),
                              "run": s.run.to_dict()}
                          for k, s in sorted(self._kinds.items())},
                "blockers": [{"waiting": w, "behind": b, "total_ms": round(v[0], 1), "n": v[1]}
                             for (w, b), v in pairs],
                "ddl_exclusive_hold": {k: h.to_dict() for k, h in sorted(self._ddl.items())},
                "store_busy": dict(sorted(self._busy.items())),
                "queue": {"waiting_now": len(self._waiting),
                          "running": self._running[1] if self._running else None},
            }

    def enable_log(self, log=None) -> None:
        self._log = log or (lambda line: print(line, file=sys.stderr, flush=True))

    def maybe_log(self, *, force: bool = False) -> bool:
        if self._log is None:
            return False
        now = self._clock()
        with self._lock:
            if not force and now - self._last_log < LOG_EVERY_S:
                return False
            self._last_log = now
        self._log(LOG_PREFIX + " " + json.dumps(self.snapshot(), ensure_ascii=False,
                                                separators=(",", ":")))
        return True


WRITE_WAITS = WriteWaits()
