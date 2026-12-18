# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from typing import Callable

UNCACHEABLE = frozenset({"seed", "max_nodes", "as_of", "known_at", "historical",
                         "review_mirror", "debug"})
CONTROL = frozenset({"stage", "snapshot", "detail"})


def cache_key(params: dict) -> str | None:
    owner = params.get("owner")
    if not owner or not isinstance(owner, str):
        return None
    for name in UNCACHEABLE:
        if params.get(name) not in (None, "", 0, "0", False):
            return None
    shaped = {k: v for k, v in params.items() if k not in CONTROL}
    try:
        return json.dumps(shaped, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None


class GraphResultCache:
    def __init__(self, *, ttl: float = 60.0, max_entries: int = 6,
                 max_bytes: int = 48 * 1024 * 1024,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl, self.max_entries, self.max_bytes = ttl, max_entries, max_bytes
        self._clock = clock
        self._lock = threading.Lock()
        self._items: "OrderedDict[tuple[str, str], tuple[str, str, float]]" = OrderedDict()
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get(self, owner: str, key: str, marker: str) -> str | None:
        now = self._clock()
        with self._lock:
            item = self._items.get((owner, key))
            if item is None:
                self.misses += 1
                return None
            held_marker, text, expires = item
            if held_marker != marker or expires <= now:
                self._drop((owner, key))
                self.misses += 1
                return None
            self._items.move_to_end((owner, key))
            self.hits += 1
            return text

    def put(self, owner: str, key: str, marker: str, text: str) -> bool:
        size = len(text)
        if size > self.max_bytes:
            return False
        with self._lock:
            self._drop((owner, key))
            self._items[(owner, key)] = (marker, text, self._clock() + self.ttl)
            self._bytes += size
            while self._items and (len(self._items) > self.max_entries
                                   or self._bytes > self.max_bytes):
                oldest = next(iter(self._items))
                self._drop(oldest)
            return True

    def _drop(self, slot) -> None:
        item = self._items.pop(slot, None)
        if item is not None:
            self._bytes -= len(item[1])

    def clear_owner(self, owner: str) -> None:
        with self._lock:
            for slot in [s for s in self._items if s[0] == owner]:
                self._drop(slot)

    @property
    def size_bytes(self) -> int:
        return self._bytes

    def __len__(self) -> int:
        return len(self._items)
