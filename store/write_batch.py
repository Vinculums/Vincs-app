# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import threading

from .backend import flag, operation
from .envflag import truthy


class BatchBroken(RuntimeError):
    pass


class Batch:
    def __init__(self):
        self.broken: Exception | None = None
        self.meta: dict[str, str] = {}
        self.dirty: set[str] = set()
        self.domains: set[str] = set()
        self.domain_links: set[tuple[str, str]] = set()
        self.links_pending: list[tuple[str, str, str, str]] = []
        self.memo: dict = {}
        self.statements = 0

    def check(self) -> None:
        if self.broken is not None:
            raise BatchBroken(f"batch already failed: {type(self.broken).__name__}: {self.broken}")

    def fail(self, exc: Exception) -> None:
        if self.broken is None:
            self.broken = exc


class BatchSlot:
    def __init__(self):
        self._local = threading.local()

    def get(self) -> Batch | None:
        return getattr(self._local, "batch", None)

    def set(self, batch: Batch | None) -> None:
        self._local.batch = batch


def current(store) -> Batch | None:
    getter = operation(store, "current_batch")
    if getter is None:
        return None
    try:
        return getter()
    except Exception:   # noqa: BLE001 — 묶음은 최적화다. 못 읽으면 없는 것으로 본다
        return None


def flush_domain_links(batch: Batch, run) -> None:
    last: dict[tuple[str, str], tuple[str, str]] = {}
    for label, pk, key, norm in batch.links_pending:
        last[(label, key)] = (pk, norm)
    batch.links_pending.clear()
    by_label: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for (label, key), (pk, norm) in last.items():
        by_label.setdefault((label, pk), []).append((key, norm))
    for (label, pk), rows in sorted(by_label.items()):
        run(f"UNWIND $ids AS k MATCH (n:{label} {{{pk}: k}})-[r:IN_DOMAIN]->(:Domain) DELETE r",
            {"ids": [k for k, _ in rows]})
        linked = [{"k": k, "d": d} for k, d in rows if d]
        if linked:
            run(f"UNWIND $rows AS row MATCH (n:{label} {{{pk}: row.k}}) "
                "MATCH (d:Domain {name: row.d}) MERGE (n)-[:IN_DOMAIN]->(d)", {"rows": linked})


def flush(store, batch: Batch, run) -> None:
    flush_domain_links(batch, run)
    flush_meta(store, batch, run)


def flush_meta(store, batch: Batch, run) -> None:
    for key in sorted(batch.dirty):
        run("MERGE (m:_SyncMeta {key: $k}) SET m.value = $v", {"k": key, "v": batch.meta[key]})
    batch.dirty.clear()


def run_batched(store, fn, *, what: str, atomic: bool = False):
    opener = operation(store, "write_batch")
    manual = operation(store, "in_manual_transaction")
    if opener is None or current(store) is not None or (manual is not None and manual()) \
            or flag(store, "read_only") is True \
            or not truthy(os.environ.get("VINC_FRAGMENT_BATCH"), default=True):
        return fn(), None
    seen: list[Batch] = []
    try:
        with opener() as batch:
            seen.append(batch)
            first = fn()
    except Exception as exc:
        if not seen:
            if atomic:
                raise
            print(f"[write_batch] {what}: could not open a batch, writing one statement at a time: "
                  f"{type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr, flush=True)
            return fn(), None
        if atomic:
            raise seen[0].broken if seen[0].broken is not None else exc
        if seen[0].broken is None:
            raise
        batch, first = seen[0], None
    if batch.broken is None:
        return first, None
    if atomic:
        raise batch.broken
    print(f"[write_batch] {what}: batched write fell back to one statement at a time: "
          f"{type(batch.broken).__name__}: {str(batch.broken)[:200]}", file=sys.stderr, flush=True)
    return fn(), first
