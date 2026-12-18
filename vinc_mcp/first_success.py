# -*- coding: utf-8 -*-
from __future__ import annotations

import math
import sys
import threading
import time
from collections import OrderedDict
from typing import Callable

from .owner_tag import owner_tag

WINDOW_S = 600
READ_TOOLS = frozenset({"vinc_node", "vinc_brief", "vinc_decide", "vinc_search", "vinc_neighbors"})
WRITE_OPS = frozenset({"ingest-fragment", "ingest-pack"})
ID_KEYS = ("id", "cite_id", "node_id", "candidate")
MAX_SPACES = 4096
MAX_PER_SPACE = 256
MAX_WALK = 50_000


def _emit(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def written_decisions(result) -> list[str]:
    changes = result.get("changes") if isinstance(result, dict) else None
    if not isinstance(changes, list):
        return []
    out = []
    for c in changes:
        if (isinstance(c, dict) and str(c.get("kind") or "").lower() == "decision"
                and c.get("change") in ("created", "updated") and isinstance(c.get("id"), str) and c["id"]):
            out.append(c["id"])
    return out


def read_succeeded(result) -> bool:
    if not isinstance(result, dict) or result.get("isError"):
        return False
    if result.get("executed") is False or result.get("found") is False:
        return False
    return not result.get("error")


def ids_in(name: str, result, wanted) -> set[str]:
    hits: set[str] = set()
    if not wanted:
        return hits
    if name == "vinc_neighbors" and isinstance(result, dict) and result.get("node") in wanted:
        hits.add(result["node"])
    stack, seen = [result], 0
    while stack and seen < MAX_WALK:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            for key, val in cur.items():
                if key in ID_KEYS and isinstance(val, str) and val in wanted:
                    hits.add(val)
                elif isinstance(val, (dict, list)):
                    stack.append(val)
        elif isinstance(cur, list):
            stack.extend(v for v in cur if isinstance(v, (dict, list)))
    return hits


class Tracker:
    def __init__(self, store, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, emit: Callable[[str], None] = _emit):
        self.store = store
        self._clock, self._wall, self._emit = clock, wall, emit
        self._lock = threading.Lock()
        self._window: OrderedDict[str, OrderedDict[str, float]] = OrderedDict()
        self._done: set[str] = set()
        self.evicted = 0
        self._say("[first-success] window starts empty: a write before this start "
                  "and a read after it are not counted (accepted loss)")

    def _say(self, line: str) -> None:
        try:
            self._emit(line)
        except Exception:  # noqa: BLE001
            pass

    def note_write(self, owner: str | None, *, via: str | None, op: str | None, result) -> None:
        try:
            if via != "session" or op not in WRITE_OPS:
                return
            ids = written_decisions(result)
            tag = owner_tag(owner)
            if not ids or not tag or tag in self._done:
                return
            now = self._clock()
            lost = 0
            with self._lock:
                space = self._window.pop(tag, None) or OrderedDict()
                self._window[tag] = space
                for did in ids:
                    space.pop(did, None)
                    space[did] = now
                while len(space) > MAX_PER_SPACE:
                    space.popitem(last=False)
                    lost += 1
                while len(self._window) > MAX_SPACES:
                    _, gone = self._window.popitem(last=False)
                    lost += len(gone)
                self.evicted += lost
            if lost:
                self._say(f"[first-success] window full: dropped {lost} pending write(s)")
        except Exception as exc:  # noqa: BLE001
            self._say(f"[first-success] write not noted: {type(exc).__name__}")

    def note_read(self, owner: str | None, name: str, result) -> bool:
        try:
            return self._note_read(owner, name, result)
        except Exception as exc:  # noqa: BLE001
            self._say(f"[first-success] read not noted: {type(exc).__name__}")
            return False

    def _note_read(self, owner, name, result) -> bool:
        if name not in READ_TOOLS:
            return False
        tag = owner_tag(owner)
        if not tag or tag in self._done:
            return False
        now = self._clock()
        with self._lock:
            space = self._window.get(tag)
            if not space:
                return False
            for did in [d for d, t in space.items() if now - t > WINDOW_S]:
                del space[did]
            if not space:
                del self._window[tag]
                return False
            pending = dict(space)
        if not read_succeeded(result):
            return False
        hits = ids_in(name, result, pending)
        elapsed = [now - pending[d] for d in hits if 0 <= now - pending[d] <= WINDOW_S]
        if not elapsed:
            return False
        elapsed_s = int(math.floor(min(elapsed)))
        inserted = self.store.record_first_success(tag, elapsed_s, now=self._wall())
        with self._lock:
            self._done.add(tag)
            self._window.pop(tag, None)
        if inserted:
            self._say(f"[signal] first_success owner={tag} elapsed_s={elapsed_s}")
        return inserted
