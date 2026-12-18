# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from contextlib import contextmanager

from store import topic_transfer
from store.canon import canonical_json_ascii_v1 as canonical
from store.topic_transfer import (Plan, TransferRefused, fingerprint, read_snapshot, transformed_snapshot,
                                  write_difference)

MESSAGES = {"nodes": "injected_after_nodes", "edges": "injected_after_edges",
            "delete": "injected_after_delete", "journal": "injected_before_commit"}


@contextmanager
def injected_failure(point):
    if point is None:
        yield
        return
    message = MESSAGES[point]

    def hook(at):
        if at == point:
            raise RuntimeError(message)

    previous, topic_transfer._FAULT_HOOK = topic_transfer._FAULT_HOOK, hook
    try:
        yield
    finally:
        topic_transfer._FAULT_HOOK = previous


def apply_rehearsal(store, plan: Plan, *, run_id: str, stamp: str, fail_at=None) -> str:
    _require_synthetic(store)
    if not run_id or len(run_id) > 120:
        raise TransferRefused("invalid_run_id")
    if store.search_indexes():
        raise TransferRefused("indexed_store_not_supported_in_rehearsal")
    key = "topic-transfer:run:" + run_id
    args = canonical([plan.source, plan.target, plan.topic, plan.before_hash])
    store.run("BEGIN TRANSACTION", raw=True)
    try:
        previous = store.run("MATCH (m:_SyncMeta) WHERE m.key=$key RETURN m.value AS value", {"key": key}, raw=True)
        if previous:
            journal = json.loads(previous[0]["value"])
            if journal["args"] != args:
                raise TransferRefused("run_id_reused")
            if journal.get("status") == "cancelled":
                raise TransferRefused("run_cancelled")
            current = read_snapshot(store)
            current["meta"]["_SyncMeta"] = [r for r in current["meta"]["_SyncMeta"] if r["key"] != key]
            if fingerprint(current) != journal["after_hash"]:
                raise TransferRefused("committed_payload_changed")
            store.run("COMMIT", raw=True)
            return "already_committed"
        before = read_snapshot(store)
        after = transformed_snapshot(before, plan, stamp=stamp)
        with injected_failure(fail_at):
            write_difference(store, before, after)
        journal = canonical({"args": args, "after_hash": fingerprint(after), "status": "committed"})
        store.run("CREATE (m:_SyncMeta {key:$key, value:$value})", {"key": key, "value": journal}, raw=True)
        if fail_at == "journal":
            raise RuntimeError(MESSAGES["journal"])
        store.run("COMMIT", raw=True)
        return "committed"
    except BaseException:
        store.run("ROLLBACK", raw=True)
        raise


def _require_synthetic(store):
    marker = store.run("MATCH (m:_SyncMeta) WHERE m.key='topic-transfer:synthetic' RETURN m.value AS value",
                       raw=True)
    if marker != [{"value": "tests-only"}]:
        raise TransferRefused("synthetic_store_required")
