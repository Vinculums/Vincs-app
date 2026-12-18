from __future__ import annotations

import json
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from contextvars import ContextVar
from dataclasses import replace
from uuid import UUID

from store.backend import flag
from store.canon import canonical_json_ascii_v1 as canonical
from store import pkns, topic_conversion_guard
from store.embedded_backend import DDL_GUARD
from store.scoped_topic_inventory import read_scoped_inventory
from store.topic_batch_manifest import PROTOCOL as PROTOCOL_V3
from store.topic_manifest import TopicManifest, ManifestLimit
from store.topic_transfer import (TransferRefused, plan_transfer, REFERENCE,
                                 retained_history_counts, preserved_reference_counts)

request_owner = ContextVar("conversion_request_owner", default=None)
request_payload = ContextVar("conversion_request_payload", default=None)
PREFIX = "topic-conversion:"
PREFLIGHT_TARGET = "team:00000000-0000-0000-0000-000000000000"
PROTOCOL_V1 = 1
PROTOCOL_V2 = 2
RETIRED_PROTOCOLS = (PROTOCOL_V1, PROTOCOL_V2)


def journal_protocol(journal: dict) -> int:
    return journal.get("inventory_version", PROTOCOL_V1)


def plan_conversion(inventory, source, target, topic, conventions_policy="retain"):
    plan = plan_transfer(inventory.snapshot, source=source, target=target, topic=topic,
                         conventions_policy=conventions_policy)
    if inventory.blockers:
        plan = replace(plan, blockers=tuple(sorted(set(plan.blockers) | set(inventory.blockers))))
    return plan


_plan = plan_conversion


def check_supported(journal):
    if cancelled_before_stage(journal):
        return
    version = journal_protocol(journal)
    if type(version) is int and version in RETIRED_PROTOCOLS:
        raise TransferRefused(
            f"conversion_journal_v{version}_retired: topic conversion journal protocol {version} is retired "
            f"and this hub runs protocol {PROTOCOL_V3} only; finish or cancel the run with a hub build "
            f"from before protocol {version} was retired, then confirm with scripts/topic_journal_inventory.py "
            "that no v1 or v2 journal is still open")
    if version != PROTOCOL_V3:
        raise TransferRefused("unsupported_conversion_inventory_version")


UNSTAGED_BARRIER_KEYS = {"source", "target", "topic", "indexes", "expected", "status"}


def cancelled_before_stage(journal):
    if journal.get("status") != "cancelled" or "manifest_hash" in journal:
        return False
    if "inventory_version" not in journal:
        return (set(journal) == UNSTAGED_BARRIER_KEYS and journal["expected"] is None
                and journal["indexes"] == [])
    return journal_protocol(journal) == PROTOCOL_V3


def _scope_response_safe(snapshot, source):
    return not any(row.get("owner_id") not in (None, source)
                   for group in ("nodes", "meta") for rows in snapshot[group].values() for row in rows)


def _document_scope_summary(snapshot, plan, source):
    metas={pkns.strip(row['doc_id']):row for row in snapshot['meta']['_DocMeta']
           if pkns.strip(row['doc_id']) in plan.documents and row.get('owner_id') in (source, None, '')}
    return {'identities':len(plan.documents),'owned_metadata':sum(row.get('owner_id')==source for row in metas.values()),
            'missing_metadata':sum(doc not in metas for doc in plan.documents),
            'unassigned_metadata':sum(row.get('owner_id') in (None,'') for row in metas.values())}


def _missing_document_evidence(snapshot, plan, source):
    identities=set(plan.documents)
    metas={pkns.strip(row['doc_id']) for row in snapshot['meta']['_DocMeta'] if row.get('owner_id') in (source, None, '')}
    missing=identities-metas
    chunks={pkns.strip(row['doc_id']) for row in snapshot['nodes']['Chunk'] if row.get('owner_id') in (source, None, '')}
    vectors={pkns.strip(row['doc_id']) for row in snapshot['nodes']['ChunkVec'] if row.get('owner_id') in (source, None, '')}
    tombstones={pkns.strip(row['doc_id']) for row in snapshot['meta']['_DocTombstone'] if row.get('owner_id')==source}
    unassigned={pkns.strip(row['doc_id']) for row in snapshot['meta']['_DocTombstone'] if row.get('owner_id') in (None,'')}
    owned={pkns.strip(row['doc_id']) for row in snapshot['meta']['_DocMeta'] if row.get('owner_id')==source}
    return {'missing_with_chunks':len(missing & chunks),'missing_with_vectors':len(missing & vectors),
            'missing_with_owned_tombstone':len(missing & tombstones),
            'missing_with_unassigned_tombstone':len(missing & unassigned),
            'missing_without_payload_with_owned_tombstone':len((missing-chunks-vectors) & tombstones),
            'missing_without_payload_or_owned_tombstone':len(missing-chunks-vectors-tombstones),
            'live_metadata_with_owned_tombstone':len(owned & tombstones)}


def journals(store):
    rows = store.run("MATCH (m:_SyncMeta) WHERE m.key STARTS WITH $prefix RETURN m.value AS value",
                     {"prefix": PREFIX})
    return [json.loads(r["value"]) for r in rows]


def fenced(store, owner):
    return any(not _terminal_visible(store, r) and (owner is None or owner in (r["source"], r["target"]))
               for r in journals(store))


def _terminal_visible(store, journal):
    if journal["status"] not in ("active", "cancelled"):
        return False
    if journal_protocol(journal) in RETIRED_PROTOCOLS or cancelled_before_stage(journal):
        return True
    return canonical(journal) in topic_conversion_guard.terminals(store)


def check_read(store, owner):
    if fenced(store, owner):
        raise TransferRefused("space_conversion_pending")


def check_index_write(store):
    if any(journal_protocol(r) == PROTOCOL_V3 and r.get('indexes')
           and r.get('phase') not in ('graph_committed','active','cancelled') for r in journals(store)):
        raise TransferRefused('conversion_index_maintenance')


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def check_write(store, owner, payload=None):
    check_read(store, owner)
    if not owner or not payload:
        return
    from store.ownership_moves import blocked_sync_references
    ids = list(_strings(payload))
    ids.extend(ref for value in tuple(ids) for ref in REFERENCE.findall(value))
    moved = blocked_sync_references(store, owner=owner,
                                   payload={"nodes": [{"id": s} for s in ids]})
    if moved:
        raise TransferRefused("reference_moved_to_team")
    for run in journals(store):
        if run["status"] != "cancelled" and run["source"] == owner and any(s == run["topic"] or s.startswith(run["topic"] + "/")
                                           for s in ids):
            raise TransferRefused("topic_moved_to_team")


def _conventions_effect(snapshot, plan):
    from store.querybase import is_conventions_doc_id
    count = sum(is_conventions_doc_id(doc) for doc in plan.documents)
    return {"policy": plan.conventions_policy, "documents": count,
            "personal_defaults_after_move": bool(count and plan.conventions_policy == "move_original")}


def preflight(store, source, topic, *, conventions_policy="retain"):
    result = inventory_diagnostics(store, source, topic, conventions_policy=conventions_policy)
    if result["counts_known"]:
        try:
            present_indexes(store)
        except TransferRefused as exc:
            result.pop("fingerprint", None)
            result.update(ready=False, diagnostic_only=True,
                          blockers=sorted(set(result["blockers"]) | {str(exc).split(":", 1)[0]}))
    return result


def inventory_diagnostics(store, source, topic, *, conventions_policy="retain"):
    check_read(store, source)
    from store.topic_batch_manifest import authorized_hash
    temporary_root = Path(tempfile.gettempdir())
    if str(temporary_root).startswith(("\\\\", "//")):
        return {"ready": False, "scope": "topic", "topic": topic,
                "counts_known": False, "counts": None, "documents": None,
                "blockers": ["conversion_local_scratch_required"]}
    deadline = time.monotonic() + 180
    try:
        with _inventory_read_transaction(store), tempfile.TemporaryDirectory(prefix="vinc-inventory-", dir=temporary_root) as directory:
            with TopicManifest(Path(directory) / "inventory.sqlite", deadline=deadline) as manifest:
                inventory = read_scoped_inventory(store, source=source, target=PREFLIGHT_TARGET,
                                                   topic=topic, manifest=manifest)
                plan = _plan(inventory, source, PREFLIGHT_TARGET, topic, conventions_policy)
                if not _scope_response_safe(inventory.snapshot, source):
                    return {"ready": False, "scope": "topic", "topic": topic,
                            "counts_known": False, "counts": None, "documents": None,
                            "blockers": sorted({"conversion_scope_inconsistent"} | {b.split(":", 1)[0] for b in plan.blockers})}
                counts = {}
                for label, _ in plan.selected:
                    counts[label] = counts.get(label, 0) + 1
                blockers = {b.split(":", 1)[0] for b in plan.blockers}
                fingerprint = authorized_hash(plan.before_hash, conventions_policy)
                result = {"ready": not blockers, "scope": "topic", "topic": topic,
                        "counts_known": True, "counts": counts, "documents": len(plan.documents),
                        "retained_personal_history": retained_history_counts(inventory.snapshot, plan),
                        "preserved_references": preserved_reference_counts(plan),
                        "conventions": _conventions_effect(inventory.snapshot, plan),
                        "document_ownership": _document_scope_summary(inventory.snapshot,plan,source),
                        "document_missing_evidence": _missing_document_evidence(inventory.snapshot,plan,source),
                        "inventory_rows": inventory.retained_rows, "inventory_bytes": inventory.retained_bytes,
                        "inspected_rows": inventory.inspected_rows, "inventory_hash": fingerprint,
                        "inventory_version": PROTOCOL_V3, "diagnostic_only": bool(blockers),
                        "blockers": sorted(blockers)}
                if not blockers:
                    result["fingerprint"] = fingerprint
                return result
    except (TransferRefused, OSError, sqlite3.Error) as exc:
        code = str(exc).split(":", 1)[0] if isinstance(exc, TransferRefused) else "conversion_scratch_unavailable"
        result = {"ready": False, "scope": "topic", "topic": topic, "counts_known": False,
                  "counts": None, "documents": None, "blockers": [code]}
        if isinstance(exc, ManifestLimit):
            result["limit"] = {"reason": exc.reason, **exc.details}
        return result


@contextmanager
def inventory_read_transaction(store):
    store.run("BEGIN TRANSACTION READ ONLY", raw=True)
    try:
        yield
    finally:
        try:
            store.run("ROLLBACK", raw=True)
        except RuntimeError as exc:
            if "No active transaction" not in str(exc):
                raise


_inventory_read_transaction = inventory_read_transaction


def get_journal(store, run):
    UUID(run)
    rows = store.run("MATCH (m:_SyncMeta) WHERE m.key=$key RETURN m.value AS value",
                     {"key": PREFIX + run}, raw=True)
    return json.loads(rows[0]["value"]) if rows else None


_get = get_journal


def save_journal(store, run, journal):
    store.run("MERGE (m:_SyncMeta {key:$key}) SET m.value=$value",
              {"key": PREFIX + run, "value": json.dumps(journal, sort_keys=True)}, raw=True)
    topic_conversion_guard.activate(store)


_save = save_journal


def check_identity(journal, source, target, topic):
    if (journal["source"], journal["target"], journal["topic"]) != (source, target, topic):
        raise TransferRefused("run_id_reused")


_identity = check_identity


def restore_indexes(store, inventory):
    for table in inventory:
        store._ensure_index(table)


_indexes = restore_indexes


def present_indexes(store):
    if any(flag(store, attr) for attr in
           ("fts_index_remnant",)):
        raise TransferRefused("search_index_repair_required")
    known = {("Chunk", store._FTS_INDEX), ("ChunkVec", store._VEC_INDEX),
             ("NodeVec", store._NODE_VEC_INDEX)}
    inventory = []
    for pair in store.search_indexes():
        if pair not in known:
            raise TransferRefused("unsupported_search_index")
        if pair[0] not in inventory:
            inventory.append(pair[0])
    return inventory


_index_inventory = present_indexes


def cancel(store, *, source, target, topic, run):
    with DDL_GUARD.exclusive():
        journal = _get(store, run)
        if journal:
            _identity(journal, source, target, topic)
            check_supported(journal)
            if not cancelled_before_stage(journal):
                raise TransferRefused("unsupported_conversion_inventory_version")
            return {"status": "cancelled", "run": run}
        if not source.startswith("user:") or not target.startswith("team:") or not topic:
            raise TransferRefused("invalid_conversion_scope")
        UUID(target[5:])
        _save(store, run, {"source": source, "target": target, "topic": topic, "indexes": [],
                           "expected": None, "status": "cancelled", "inventory_version": PROTOCOL_V3})
        return {"status": "cancelled", "run": run}


def status(store, *, source, target, topic, run):
    journal = _get(store, run)
    if journal:
        _identity(journal, source, target, topic)
        check_supported(journal)
    return {"run": run, "status": journal["status"] if journal else "prepared"}
