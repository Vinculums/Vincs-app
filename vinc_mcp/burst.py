from __future__ import annotations

import threading
import time
from collections import deque


class BurstLimiter:
    def __init__(self, limit: int, window_s: float = 60.0, max_owners: int = 10_000):
        if limit <= 0:
            raise ValueError("limit must be positive")
        self.limit, self.window_s, self._max_owners = limit, window_s, max_owners
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def take(self, owner: str, now: float | None = None) -> float:
        t = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.get(owner)
            if hits is None:
                if len(self._hits) >= self._max_owners:
                    self._forget_idle(t)
                hits = self._hits[owner] = deque()
            while hits and t - hits[0] >= self.window_s:
                hits.popleft()
            if len(hits) >= self.limit:
                return self.window_s - (t - hits[0])
            hits.append(t)
            return 0.0

    def _forget_idle(self, t: float) -> None:
        for owner in [o for o, h in self._hits.items() if not h or t - h[-1] >= self.window_s]:
            del self._hits[owner]
