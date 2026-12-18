# -*- coding: utf-8 -*-
from __future__ import annotations

import secrets
import threading
from typing import Callable

ANY = "*"


class ChangeMarker:

    def __init__(self) -> None:
        self._epoch = secrets.token_hex(4)
        self._n: dict[str, int] = {}
        self._pending: list = []
        self._lock = threading.Lock()

    def bump(self, owner: str | None) -> None:
        key = owner or ANY
        with self._lock:
            self._n[key] = self._n.get(key, 0) + 1

    def bump_when_done(self, owner: str | None, job,
                       changed: Callable[[dict], bool] | None = None) -> None:
        if job is None:
            return
        with self._lock:
            self._pending.append((owner or ANY, job, changed))

    def _settle(self) -> None:
        if not self._pending:
            return
        keep = []
        for owner, job, changed in self._pending:
            done = getattr(job, "_done", None)
            if done is None or not done.is_set():
                keep.append((owner, job, changed))
                continue
            count = True
            if changed is not None and getattr(job, "status", "") != "error":
                try:
                    count = bool(changed(getattr(job, "result", None) or {}))
                except Exception:   # noqa: BLE001
                    count = True
            if count:
                self._n[owner] = self._n.get(owner, 0) + 1
        self._pending = keep

    def read(self, owner: str | None) -> str:
        with self._lock:
            self._settle()
            n = self._n.get(owner or ANY, 0)
            if owner and owner != ANY:
                n += self._n.get(ANY, 0)
            return f"{self._epoch}.{n}"

    def inventory_revision(self, owner: str) -> tuple[str, bool]:
        with self._lock:
            self._settle()
            n = self._n.get(owner, 0) + self._n.get(ANY, 0)
            pending = any(scope in (owner, None, ANY) for scope, _, _ in self._pending)
            return f"{self._epoch}.{n}", pending


QUIET_WRITES = frozenset({
    "/topic-conversion",
    "/touch", "/doc/reembed", "/embed/apply", "/node-mirror/rebuild", "/backup",
    "/sync/domains", "/connect/start", "/space/proxy", "/conventions/build",
    "/config", "/sync/push-all", "/shutdown",
    "/import/folder/preview",
})


def counts(path: str) -> bool:
    return path not in QUIET_WRITES


def sync_brought_something(result: dict) -> bool:
    pull = result.get("pull") or {}
    docs = result.get("docs_pull") or {}
    moved = sum(int(pull.get(k) or 0) for k in ("applied", "deleted"))
    moved += sum(int(docs.get(k) or 0) for k in ("applied", "updated", "deleted"))
    return moved > 0 or bool(result.get("birth_resync")) \
        or bool(result.get("account_switched"))
