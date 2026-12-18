# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns, querybase, validity
from typing import Any

from . import docstore as ds
from . import graphmd
from . import revstamp


def export_docs(store, *, owner: str, since: int = 0, everything: bool = False) -> dict:
    seq = "" if everything else " AND d.sync_seq > $s"
    rows = store.run(
        f"MATCH (d:_DocMeta) WHERE d.owner_id = $o{seq} "
        "RETURN d.doc_id AS doc_id, d.title AS title, d.origin AS origin, "
        "d.content_hash AS content_hash, d.updated_at AS updated_at, "
        "d.created_at AS created_at, d.content_time AS content_time, "
        + validity.expr("d", "from") + " AS valid_from, " + validity.expr("d", "until") + " AS valid_until, "
        "d.superseded_by AS superseded_by, "
        "d.sync_seq AS sync_seq ORDER BY d.sync_seq",
        {"o": owner, "s": int(since)})
    docs = []
    cursor = int(since)
    day = querybase._today()
    for r in rows or []:
        if graphmd.is_conventions_doc_id(r["doc_id"]):
            cursor = max(cursor, int(r.get("sync_seq") or 0))
            continue
        got = ds.get_doc(store, r["doc_id"], owner=owner, now=day)
        if not got.get("executed"):
            continue
        docs.append({
            "doc_id": r["doc_id"], "title": r.get("title") or "",
            "origin": r.get("origin") or "", "content_hash": r.get("content_hash"),
            "updated_at": r.get("updated_at") or "", "text": got.get("text") or "",
            "created_at": r.get("created_at") or "",
            "content_time": r.get("content_time") or "",
            "valid_from": r.get("valid_from") or "",
            "valid_until": r.get("valid_until") or "",
            "superseded_by": r.get("superseded_by") or "",
        })
        cursor = max(cursor, int(r.get("sync_seq") or 0))
    if everything:
        return {"kind": "docsync.export", "owner": owner, "since": int(since),
                "cursor": cursor, "docs": docs, "tombstones": [], "everything": True}
    trows = store.run(
        "MATCH (t:_DocTombstone) WHERE t.owner_id = $o AND t.sync_seq > $s "
        "RETURN t.doc_id AS doc_id, t.deleted_at AS deleted_at, t.sync_seq AS sync_seq "
        "ORDER BY t.sync_seq", {"o": owner, "s": int(since)})
    tombstones = []
    for r in trows or []:
        tombstones.append({"doc_id": r["doc_id"], "deleted_at": r.get("deleted_at") or ""})
        cursor = max(cursor, int(r.get("sync_seq") or 0))
    return {"kind": "docsync.export", "owner": owner, "since": int(since),
            "cursor": cursor, "docs": docs, "tombstones": tombstones}


def _local(store, doc_id: str, *, owner: str | None = None) -> dict | None:
    dkey = pkns.key(owner, doc_id)
    if owner is not None and pkns.enabled():
        where, params = "d.doc_id = $id AND d.owner_id = $o", {"id": dkey, "o": owner}
    else:
        where, params = "d.doc_id = $id", {"id": dkey}
    rows = store.run(
        f"MATCH (d:_DocMeta) WHERE {where} RETURN d.updated_at AS updated_at, "
        "d.content_hash AS content_hash, d.owner_id AS owner_id", params)
    return rows[0] if rows else None


def import_docs(store, *, owner: str, payload: dict, trusted_sender: bool = False) -> dict:
    from store.ownership_moves import blocked_sync_references
    moved = blocked_sync_references(store, owner=owner, payload=payload)
    if moved:
        return {"kind": "docsync.import", "owner": owner, "executed": False,
                "applied": 0, "updated": 0, "skipped": 0, "deleted": 0,
                "error": "ownership_moved", "moved_ids": moved}
    if trusted_sender:
        revstamp.note_trusted_clock(store, payload.get("clock"))
    applied = updated = skipped = deleted = 0
    refused: list[str] = []
    for d in payload.get("docs", []) or []:
        doc_id = d.get("doc_id")
        if not doc_id:
            continue
        if graphmd.is_conventions_doc_id(doc_id):
            skipped += 1
            continue
        remote_ua = d.get("updated_at") or ""
        if not trusted_sender and revstamp.beyond_ceiling(remote_ua):
            refused.append(doc_id)
            continue
        dkey = pkns.key(owner, doc_id)
        twhere = "t.doc_id = $id" + (" AND t.owner_id = $o" if pkns.enabled() else "")
        tparams = {"id": dkey, "o": owner} if pkns.enabled() else {"id": dkey}
        tombs = store.run(f"MATCH (t:_DocTombstone) WHERE {twhere} "
                          "RETURN t.owner_id AS owner_id, t.deleted_at AS deleted_at", tparams)
        if tombs and (tombs[0].get("owner_id") != owner or
                      not _newer(remote_ua, tombs[0].get("deleted_at") or "")):
            skipped += 1
            continue
        cur = _local(store, doc_id, owner=owner)
        fields = {"title": d.get("title"), "origin": d.get("origin") or "",
                  "updated_at": remote_ua or None,
                  "created_at": d.get("created_at") or None,
                  "content_time": d.get("content_time"),
                  "valid_from": d.get("valid_from"), "valid_until": d.get("valid_until"),
                  "superseded_by": d.get("superseded_by")}
        if cur is not None:
            if (cur.get("owner_id") or "") != owner:
                skipped += 1
                continue
            if cur.get("content_hash") == d.get("content_hash"):
                intact = ds.chunks_intact(store, doc_id, owner=owner)
                meta_only = intact and _newer(remote_ua, cur.get("updated_at") or "") and any(
                    d.get(k) is not None
                    for k in ("valid_from", "valid_until", "superseded_by", "content_time"))
                if intact and not meta_only:
                    skipped += 1
                    continue
                if not intact:
                    fields = {"updated_at": cur.get("updated_at") or None}
            elif not _newer(remote_ua, cur.get("updated_at") or ""):
                skipped += 1
                continue
        res = ds.put_doc(store, owner=owner, text=d.get("text") or "", doc_id=doc_id,
                         link=True, **fields)
        if res.get("executed") and not res.get("skipped"):
            if cur is None:
                applied += 1
            else:
                updated += 1
        try:
            revstamp.observe_hlc(store, remote_ua, trusted=trusted_sender)
        except Exception:
            pass
    for t in payload.get("tombstones", []) or []:
        doc_id = t.get("doc_id")
        if not doc_id or graphmd.is_conventions_doc_id(doc_id):
            continue
        if not trusted_sender and revstamp.beyond_ceiling(t.get("deleted_at") or ""):
            refused.append(doc_id)
            continue
        cur = _local(store, doc_id, owner=owner)
        if cur is not None and _newer(cur.get("updated_at") or "", t.get("deleted_at") or ""):
            continue
        r = ds.delete_doc(store, doc_id, owner=owner, tombstone=False)
        if r.get("executed") and (r.get("deleted_meta") or r.get("deleted_chunks")):
            deleted += 1
            _keep_tombstone(store, doc_id, owner, t.get("deleted_at") or "")
        revstamp.observe_hlc(store, t.get("deleted_at") or "", trusted=trusted_sender)
    out = {"kind": "docsync.import", "owner": owner, "applied": applied,
           "updated": updated, "skipped": skipped, "deleted": deleted}
    if refused:
        out[revstamp.CLOCK_SKEW] = refused
        out["warnings"] = [revstamp.clock_skew_warning(len(refused))]
    return out


def _keep_tombstone(store, doc_id: str, owner: str, deleted_at: str) -> None:
    dkey = pkns.key(owner, doc_id)
    held = store.run("MATCH (t:_DocTombstone) WHERE t.doc_id = $id RETURN t.owner_id AS o", {"id": dkey})
    if held and (held[0].get("o") or "") not in ("", owner):
        return
    store.run("MERGE (t:_DocTombstone {doc_id: $id}) SET t.owner_id = $o, t.deleted_at = $da, "
              "t.sync_seq = $seq",
              {"id": dkey, "o": owner, "da": deleted_at, "seq": ds._next_doc_seq(store, owner)})


def skewed_upload_docs(payload: dict) -> list[str]:
    out: list[str] = []
    for d in payload.get("docs", []) or []:
        doc_id = d.get("doc_id")
        if doc_id and not graphmd.is_conventions_doc_id(doc_id) and \
                revstamp.beyond_ceiling(d.get("updated_at") or ""):
            out.append(doc_id)
    for t in payload.get("tombstones", []) or []:
        doc_id = t.get("doc_id")
        if doc_id and not graphmd.is_conventions_doc_id(doc_id) and \
                revstamp.beyond_ceiling(t.get("deleted_at") or ""):
            out.append(doc_id)
    return out


def import_upload(store, *, owner: str, payload: dict) -> dict:
    if not revstamp.declares_clock_skew(payload):
        skewed = skewed_upload_docs(payload)
        if skewed:
            warning = revstamp.clock_skew_warning(len(skewed))
            return {"kind": "docsync.import", "owner": owner, "executed": False, "applied": 0,
                    "updated": 0, "skipped": 0, "deleted": 0, "error": warning,
                    revstamp.CLOCK_SKEW: skewed, "warnings": [warning]}
    return import_docs(store, owner=owner, payload=payload)


def _newer(a: str, b: str) -> bool:
    return (a or "") > (b or "")
