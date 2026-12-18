from __future__ import annotations

import hashlib
import json
import datetime as dt
import threading
from contextvars import ContextVar
from uuid import UUID

from store import canon

PREFIX = "mutation-receipt:"
MAX_OWNER_RECEIPTS = 5000
MAX_REQUEST_BYTES = 4 * 1024 * 1024
MAX_PENDING = 10000
MAX_RECEIPT_WARNINGS = 20
MAX_WARNING_CHARS = 400
TERMINAL_STATES = ("committed", "not_applied")
in_transaction = ContextVar("mutation_receipt_transaction", default=False)


canonical = canon.canonical_json
_pending: dict[str, dict] = {}
_pending_lock = threading.Lock()


def _settled(entry):
    job = entry.get("job")
    return job is not None and getattr(job, "status", None) not in ("queued", "running")


def accept(*, owner, operation_id, operation):
    try:
        key = _key(owner, operation_id)
    except ValueError:
        return None
    entry = {"key": key, "operation_id": operation_id, "operation": operation, "job": None,
             "accepted_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    with _pending_lock:
        if key in _pending and not _settled(_pending[key]):
            return entry
        if len(_pending) >= MAX_PENDING:
            for stale in [k for k, v in _pending.items() if _settled(v)]:
                del _pending[stale]
        if len(_pending) < MAX_PENDING:
            _pending[key] = entry
    return entry


def bind(entry, job):
    if entry is not None:
        entry["job"] = job


def withdraw(entry):
    if entry is None:
        return
    with _pending_lock:
        if _pending.get(entry["key"]) is entry and (entry["job"] is None or _settled(entry)):
            del _pending[entry["key"]]


def _pending_entry(key):
    with _pending_lock:
        entry = _pending.get(key)
        if entry is not None and _settled(entry):
            del _pending[key]
            return None
        return entry


def _key(owner, operation_id):
    if not isinstance(owner, str) or not owner or owner != owner.strip() or "\x1f" in owner:
        raise ValueError("receipt_owner_required")
    if not isinstance(operation_id, str) or str(UUID(operation_id)) != operation_id:
        raise ValueError("invalid_operation_id")
    return PREFIX + operation_id + ":" + owner


def _load(store, key):
    rows = store.run("MATCH (m:_SyncMeta) WHERE m.key=$key RETURN m.value AS value", {"key": key})
    if rows is None:
        raise RuntimeError("receipt_read_unavailable")
    return json.loads(rows[0]["value"]) if rows else None


def _save(store, key, value):
    rows = store.run("MERGE (m:_SyncMeta {key:$key}) SET m.value=$value",
                     {"key": key, "value": canonical(value)})
    if rows is None:
        raise RuntimeError("receipt_write_unavailable")


def status(store, *, owner, operation_id):
    base = {"kind": "operation-status", "executed": False}
    try:
        key = _key(owner, operation_id)
    except ValueError:
        return {**base, "error": "invalid_operation_id"}
    try:
        record = _load(store, key)
        if record is None or record.get("state") not in TERMINAL_STATES:
            entry = _pending_entry(key)
            if entry is not None:
                return {**base, "executed": True, "found": True, "state": "pending", "applied": "unknown",
                        "operation_id": entry["operation_id"], "operation": entry["operation"],
                        "accepted_at": entry["accepted_at"], "durability": "not_checked"}
        if record is None:
            return {**base, "executed": True, "found": False, "state": "unknown",
                    "applied": "unknown", "durability": "not_checked"}
        return {**base, "executed": True, "found": True, **record,
                "durability": "not_checked", "historical": True}
    except Exception:
        return {**base, "error": "receipt_read_unavailable", "state": "unknown"}


def _summary(result):
    out = {"executed": result.get("executed") is not False,
           "partial": bool(result.get("partial")), "verification_required": True}
    for field in ("kind", "created", "skipped", "found", "rev", "content_hash", "doc_id", "node_id", "status",
                  "current_rev", "current_content_hash", "rolled_back", "deleted_chunks", "deleted_meta",
                  "node", "src", "dst", "rel", "keep", "drop", "dropped", "a_id", "b_id", "undo",
                  "repointed", "source_hash", "version", "mode", "owner"):
        if field in result and isinstance(result[field], (str, int, bool)):
            if not isinstance(result[field], str) or len(result[field]) <= 2048:
                out[field] = result[field]
    for field in ("deleted", "merged", "applied"):
        value = result.get(field)
        if isinstance(value, int):
            out[field] = value
        elif isinstance(value, dict):
            def counts(v):
                if isinstance(v, dict):
                    return {k: counts(x) for k, x in v.items() if isinstance(x, (dict, int))}
                return v
            out[field] = counts(value)
    stored = result.get("stored")
    if isinstance(stored, list):
        out["targets"] = [{k: row[k] for k in ("id", "kind", "rev") if k in row}
                          for row in stored[:256] if isinstance(row, dict)]
        out["stored_truncated"] = len(stored) > 256
        out["target_count"] = len(stored)
    warnings = result.get("warnings")
    if isinstance(warnings, list) and warnings:
        out["warnings"] = [str(w)[:MAX_WARNING_CHARS] for w in warnings[:MAX_RECEIPT_WARNINGS]]
        out["warning_count"] = len(warnings)
        out["warnings_truncated"] = len(warnings) > MAX_RECEIPT_WARNINGS
    if result.get("error"):
        error = str(result["error"])
        out["error"] = error if error.replace("_", "").isalnum() and len(error) <= 80 else "operation_failed"
    if len(canonical(out).encode("utf-8")) > 40000:
        out.pop("targets", None)
        out["stored_truncated"] = True
    return out


def mark_agent_durable(store, *, owner, operation_id, sequence):
    key = _key(owner, operation_id)
    record = _load(store, key)
    if (not record or record.get("operation") != "community-agent-import"
            or record.get("state") != "committed" or record.get("applied") is not True
            or type(sequence) is not int or sequence < 1):
        raise RuntimeError("agent_durable_receipt_unavailable")
    if record.get("agent_durable_proof"):
        return record, False
    result = record["result"]
    proof = {"owner": owner, "operation_id": operation_id, "request_hash": record["request_hash"],
             "source_hash": result["source_hash"], "version": result["version"], "sequence": sequence}
    record["agent_durable_proof"] = proof
    _save(store, key, record)
    return record, True


def execute(store, *, owner, operation, arguments, operation_id, apply):
    base = {"executed": False, "kind": operation}
    from store.embedded_backend import EmbeddedBackend
    if not isinstance(store, EmbeddedBackend):
        return {**base, "error": "receipt_atomicity_not_supported", "status": "unsupported_kind"}
    try:
        key = _key(owner, operation_id)
    except ValueError:
        return {**base, "error": "invalid_operation_id"}
    try:
        payload = canonical({"operation": operation, "owner": owner, "arguments": arguments})
    except (ValueError, TypeError):
        return {**base, "error": "invalid_receipt_arguments", "status": "invalid_request"}
    try:
        if len(payload.encode("utf-8")) > MAX_REQUEST_BYTES:
            return {**base, "error": "receipt_request_too_large"}
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        previous = _load(store, key)
        if previous:
            if previous.get("request_hash") != digest:
                return {**base, "error": "operation_id_conflict", "status": "conflict"}
            if previous.get("state") not in ("committed", "not_applied"):
                return {**base, "error": "operation_outcome_unknown", "write_may_have_applied": True}
            return {**previous["result"], "operation_id": operation_id,
                    "receipt": previous, "replayed": True, "verification_required": True}
        count = store.run("MATCH (m:_SyncMeta) WHERE m.key STARTS WITH $prefix "
                          "AND m.key ENDS WITH $suffix RETURN count(m) AS n",
                          {"prefix": PREFIX, "suffix": ":" + owner})
        if not count or int(count[0]["n"]) >= MAX_OWNER_RECEIPTS:
            return {**base, "error": "receipt_capacity_unavailable"}
    except Exception:
        return {**base, "error": "receipt_read_unavailable"}
    stamp = dt.datetime.now(dt.timezone.utc).isoformat()
    record = {"operation_id": operation_id, "operation": operation, "request_hash": digest,
              "accepted_at": stamp, "acknowledgement_scope": "graph_commit",
              "state": "accepted", "applied": "unknown"}
    started = False
    token = None
    try:
        _save(store, key, record)
        store.run("BEGIN TRANSACTION")
        started = True
        token = in_transaction.set(True)
        result = apply()
        if not isinstance(result, dict):
            raise RuntimeError("mutation_result_unavailable")
        applied = result.get("executed") is True and not result.get("error")
        if not applied:
            store.run("ROLLBACK")
            started = False
            result = {**result, "executed": False, "rolled_back": True}
            for field in ("stored", "deleted", "merged", "applied", "repointed", "dropped"):
                result.pop(field, None)
            record.update(state="not_applied", applied=False, result=_summary(result))
            _save(store, key, record)
        else:
            record.update(state="committed", applied=True, result=_summary(result),
                          committed_at=dt.datetime.now(dt.timezone.utc).isoformat())
            _save(store, key, record)
            store.run("COMMIT")
            started = False
        return {**result, "operation_id": operation_id, "receipt": record}
    except BaseException as exc:
        if started:
            try:
                store.run("ROLLBACK")
            except Exception:
                pass
        if not isinstance(exc, Exception):
            raise
        return {**base, "error": "operation_outcome_unknown", "operation_id": operation_id,
                "write_may_have_applied": True}
    finally:
        if token is not None:
            in_transaction.reset(token)
