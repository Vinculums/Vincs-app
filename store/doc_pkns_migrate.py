# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

from . import pkns
from .backend import operation
from .embedded_schema import meta_table_specs, node_table_specs, rel_tables_on


def _needs_key(owner: str, val: str) -> bool:
    if not owner or not val:
        return False
    return not val.startswith(owner + pkns.SEP)


def _foreign_sep(owner: str, val: str) -> bool:
    if pkns.SEP not in val:
        return False
    return not (owner and val.startswith(owner + pkns.SEP))


def _target_key(owner: str, val: str) -> str:
    return pkns.key(owner, pkns.strip(val))


def _table_cols(store, table: str, fallback: tuple[str, ...]) -> list[str]:
    cols_fn = operation(store, "table_columns")
    if cols_fn is not None:
        info = cols_fn(table)
        if info:
            return [name for name, _ in info if name]
    return list(fallback)


def _count(store, label: str) -> int:
    rows = store.run(f"MATCH (n:{label}) RETURN count(n) AS c", raw=True) or []
    return int(rows[0]["c"]) if rows else 0


def _mention_counts(store) -> dict[str, int]:
    out: dict[str, int] = {}
    for rel in rel_tables_on("Chunk"):
        for src, dst in rel["pairs"]:
            if src == "Chunk":
                rows = store.run(
                    f"MATCH (:Chunk)-[r:{rel['label']}]->(:{dst}) RETURN count(r) AS c",
                    raw=True) or []
                out[f"{rel['label']}:{src}->{dst}"] = int(rows[0]["c"]) if rows else 0
            elif dst == "Chunk":
                rows = store.run(
                    f"MATCH (:{src})-[r:{rel['label']}]->(:Chunk) RETURN count(r) AS c",
                    raw=True) or []
                out[f"{rel['label']}:{src}->{dst}"] = int(rows[0]["c"]) if rows else 0
    return out


def _pending_counts(store) -> dict[str, int]:
    sep = pkns.SEP
    specs = (
        ("_DocMeta", "d.owner_id <> '' AND NOT d.doc_id CONTAINS $sep"),
        ("_DocTombstone", "d.owner_id <> '' AND NOT d.doc_id CONTAINS $sep"),
        ("Chunk", "d.owner_id <> '' AND (NOT d.chunk_id CONTAINS $sep OR NOT d.doc_id CONTAINS $sep)"),
        ("ChunkVec", "d.owner_id <> '' AND (NOT d.vec_id CONTAINS $sep OR NOT d.chunk_id CONTAINS $sep OR NOT d.doc_id CONTAINS $sep)"),
    )
    out: dict[str, int] = {}
    for tbl, cond in specs:
        rows = store.run(f"MATCH (d:{tbl}) WHERE {cond} RETURN count(d) AS c",
                         {"sep": sep}, raw=True) or []
        out[tbl] = int(rows[0]["c"]) if rows else 0
    return out


def _plan_simple(store, table: str, pk: str) -> tuple[list[dict], dict[str, int], list[str]]:
    rows = store.run(f"MATCH (n:{table}) RETURN n.{pk} AS pk, n.owner_id AS o", raw=True) or []
    existing = {str(r["pk"] or "") for r in rows}
    todo: list[dict] = []
    seen_new: set[str] = set()
    stats = {"total": len(rows), "ownerless": 0, "foreign_sep": 0, "collisions": 0, "rewrite": 0}
    problems: list[str] = []
    for r in rows:
        cur = str(r.get("pk") or "")
        own = str(r.get("o") or "")
        if not own:
            stats["ownerless"] += 1
            continue
        if _foreign_sep(own, cur):
            stats["foreign_sep"] += 1
            continue
        if not _needs_key(own, cur):
            continue
        nxt = _target_key(own, cur)
        if nxt in existing or nxt in seen_new:
            stats["collisions"] += 1
            problems.append(f"{table}: target pk collision {nxt!r}")
            continue
        seen_new.add(nxt)
        todo.append({"old": cur, "new": nxt})
    stats["rewrite"] = len(todo)
    return todo, stats, problems


def _plan_chunks(store) -> tuple[list[dict], list[dict], dict[str, int], list[str]]:
    rows = store.run(
        "MATCH (c:Chunk) RETURN c.chunk_id AS cid, c.doc_id AS doc, c.owner_id AS o",
        raw=True) or []
    existing = {str(r["cid"] or "") for r in rows}
    rekey: list[dict] = []
    relink: list[dict] = []
    seen_new: set[str] = set()
    stats = {"total": len(rows), "ownerless": 0, "foreign_sep": 0, "collisions": 0,
             "rekey": 0, "doc_update": 0}
    problems: list[str] = []
    for r in rows:
        cid = str(r.get("cid") or "")
        doc = str(r.get("doc") or "")
        own = str(r.get("o") or "")
        if not own:
            stats["ownerless"] += 1
            continue
        if _foreign_sep(own, cid) or _foreign_sep(own, doc):
            stats["foreign_sep"] += 1
            continue
        ncid = _target_key(own, cid)
        ndoc = _target_key(own, doc) if doc else doc
        if ncid == cid and ndoc == doc:
            continue
        if ncid == cid:
            relink.append({"cid": cid, "new_doc": ndoc})
            continue
        if ncid in existing or ncid in seen_new:
            stats["collisions"] += 1
            problems.append(f"Chunk: target pk collision {ncid!r}")
            continue
        seen_new.add(ncid)
        rekey.append({"old": cid, "new": ncid, "new_doc": ndoc})
    stats["rekey"] = len(rekey)
    stats["doc_update"] = len(relink)
    return rekey, relink, stats, problems


def _plan_chunk_vecs(store) -> tuple[list[dict], list[dict], dict[str, int], list[str]]:
    rows = store.run(
        "MATCH (v:ChunkVec) RETURN v.vec_id AS vid, v.chunk_id AS cid, "
        "v.doc_id AS doc, v.owner_id AS o", raw=True) or []
    existing = {str(r["vid"] or "") for r in rows}
    rekey: list[dict] = []
    update: list[dict] = []
    seen_new: set[str] = set()
    stats = {"total": len(rows), "ownerless": 0, "foreign_sep": 0, "collisions": 0,
             "rekey": 0, "ref_update": 0}
    problems: list[str] = []
    for r in rows:
        vid = str(r.get("vid") or "")
        cid = str(r.get("cid") or "")
        doc = str(r.get("doc") or "")
        own = str(r.get("o") or "")
        if not own:
            stats["ownerless"] += 1
            continue
        if _foreign_sep(own, vid) or _foreign_sep(own, cid) or _foreign_sep(own, doc):
            stats["foreign_sep"] += 1
            continue
        nvid = _target_key(own, vid)
        ncid = _target_key(own, cid) if cid else cid
        ndoc = _target_key(own, doc) if doc else doc
        if nvid == vid and ncid == cid and ndoc == doc:
            continue
        if nvid == vid:
            update.append({"vid": vid, "new_cid": ncid, "new_doc": ndoc})
            continue
        if nvid in existing or nvid in seen_new:
            stats["collisions"] += 1
            problems.append(f"ChunkVec: target pk collision {nvid!r}")
            continue
        seen_new.add(nvid)
        rekey.append({"old": vid, "new": nvid, "new_cid": ncid, "new_doc": ndoc})
    stats["rekey"] = len(rekey)
    stats["ref_update"] = len(update)
    return rekey, update, stats, problems


def _backfill_chunk_owners(store) -> None:
    store.run(
        "MATCH (c:Chunk), (d:_DocMeta) WHERE coalesce(c.owner_id, '') = '' "
        "AND d.doc_id = c.doc_id AND coalesce(d.owner_id, '') <> '' "
        "SET c.owner_id = d.owner_id")
    store.run(
        "MATCH (v:ChunkVec), (d:_DocMeta) WHERE coalesce(v.owner_id, '') = '' "
        "AND d.doc_id = v.doc_id AND coalesce(d.owner_id, '') <> '' "
        "SET v.owner_id = d.owner_id")


def _rekey_simple(store, table: str, pk: str, rows: list[dict]) -> None:
    if not rows:
        return
    meta_specs = meta_table_specs()
    fallback = meta_specs[table]["cols"]
    cols = [c for c in _table_cols(store, table, fallback) if c != pk]
    props = ", ".join([f"{pk}: o.owner_id + $sep + o.{pk}"] + [f"{c}: o.{c}" for c in cols])
    pred = f"o.owner_id <> '' AND NOT o.{pk} CONTAINS $sep"
    store.run(f"MATCH (o:{table}) WHERE {pred} CREATE (n:{table} {{{props}}})", {"sep": pkns.SEP})
    store.run(f"MATCH (o:{table}) WHERE {pred} DELETE o", {"sep": pkns.SEP})


def _rekey_chunks(store, rekey: list[dict], relink: list[dict]) -> None:
    if not rekey and not relink:
        return
    fallback = node_table_specs()["Chunk"]["cols"]
    cols = [c for c in _table_cols(store, "Chunk", fallback) if c not in ("chunk_id", "doc_id")]
    doc_expr = ("CASE WHEN coalesce(o.doc_id, '') <> '' AND NOT o.doc_id CONTAINS $sep "
                "THEN o.owner_id + $sep + o.doc_id ELSE o.doc_id END")
    props = ", ".join(
        ["chunk_id: o.owner_id + $sep + o.chunk_id", f"doc_id: {doc_expr}"]
        + [f"{c}: o.{c}" for c in cols])
    pred = "o.owner_id <> '' AND NOT o.chunk_id CONTAINS $sep"
    if rekey:
        store.run(f"MATCH (o:Chunk) WHERE {pred} CREATE (n:Chunk {{{props}}})", {"sep": pkns.SEP})
        for rel in rel_tables_on("Chunk"):
            body = ", ".join(f"{p}: e.{p}" for p in rel["props"])
            body = f" {{{body}}}" if body else ""
            for src, dst in rel["pairs"]:
                if src == "Chunk":
                    store.run(
                        f"MATCH (o:Chunk)-[e:{rel['label']}]->(t:{dst}) WHERE {pred} "
                        f"WITH o, e, t, o.owner_id + $sep + o.chunk_id AS ncid "
                        f"MATCH (n:Chunk) WHERE n.chunk_id = ncid "
                        f"CREATE (n)-[:{rel['label']}{body}]->(t)", {"sep": pkns.SEP})
                elif dst == "Chunk":
                    store.run(
                        f"MATCH (t:{src})-[e:{rel['label']}]->(o:Chunk) WHERE {pred} "
                        f"WITH o, e, t, o.owner_id + $sep + o.chunk_id AS ncid "
                        f"MATCH (n:Chunk) WHERE n.chunk_id = ncid "
                        f"CREATE (t)-[:{rel['label']}{body}]->(n)", {"sep": pkns.SEP})
        store.run(f"MATCH (o:Chunk) WHERE {pred} DETACH DELETE o", {"sep": pkns.SEP})
    if relink:
        store.run(
            "MATCH (c:Chunk) WHERE c.owner_id <> '' AND c.chunk_id CONTAINS $sep "
            "AND coalesce(c.doc_id, '') <> '' AND NOT c.doc_id CONTAINS $sep "
            "SET c.doc_id = c.owner_id + $sep + c.doc_id", {"sep": pkns.SEP})


def _rekey_chunk_vecs(store, rekey: list[dict], update: list[dict]) -> None:
    if not rekey and not update:
        return
    fallback = node_table_specs()["ChunkVec"]["cols"]
    cols = [c for c in _table_cols(store, "ChunkVec", fallback)
            if c not in ("vec_id", "chunk_id", "doc_id")]
    cid_expr = ("CASE WHEN coalesce(o.chunk_id, '') <> '' AND NOT o.chunk_id CONTAINS $sep "
                "THEN o.owner_id + $sep + o.chunk_id ELSE o.chunk_id END")
    doc_expr = ("CASE WHEN coalesce(o.doc_id, '') <> '' AND NOT o.doc_id CONTAINS $sep "
                "THEN o.owner_id + $sep + o.doc_id ELSE o.doc_id END")
    props = ", ".join(
        ["vec_id: o.owner_id + $sep + o.vec_id", f"chunk_id: {cid_expr}", f"doc_id: {doc_expr}"]
        + [f"{c}: o.{c}" for c in cols])
    pred = "o.owner_id <> '' AND NOT o.vec_id CONTAINS $sep"
    if rekey:
        store.run(f"MATCH (o:ChunkVec) WHERE {pred} CREATE (n:ChunkVec {{{props}}})", {"sep": pkns.SEP})
        store.run(f"MATCH (o:ChunkVec) WHERE {pred} DETACH DELETE o", {"sep": pkns.SEP})
    if update:
        store.run(
            "MATCH (v:ChunkVec) WHERE v.owner_id <> '' AND v.vec_id CONTAINS $sep "
            "AND coalesce(v.chunk_id, '') <> '' AND NOT v.chunk_id CONTAINS $sep "
            "SET v.chunk_id = v.owner_id + $sep + v.chunk_id", {"sep": pkns.SEP})
        store.run(
            "MATCH (v:ChunkVec) WHERE v.owner_id <> '' AND v.vec_id CONTAINS $sep "
            "AND coalesce(v.doc_id, '') <> '' AND NOT v.doc_id CONTAINS $sep "
            "SET v.doc_id = v.owner_id + $sep + v.doc_id", {"sep": pkns.SEP})


def migrate_doc_pkns(store, *, apply: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"kind": "doc.pkns.migrate", "migrated": False}
    if not pkns.enabled():
        out["reason"] = "pk_namespacing_disabled"
        return out
    pending = _pending_counts(store)
    out["pending_before"] = pending
    if not any(pending.values()):
        out["reason"] = "already_migrated"
        if apply:
            store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = '1'", {"k": "doc_pkns_migrated"})
        return out

    t0 = time.perf_counter()
    if apply:
        _backfill_chunk_owners(store)
    dm_todo, dm_stats, p1 = _plan_simple(store, "_DocMeta", "doc_id")
    dt_todo, dt_stats, p2 = _plan_simple(store, "_DocTombstone", "doc_id")
    ch_rekey, ch_relink, ch_stats, p3 = _plan_chunks(store)
    cv_rekey, cv_update, cv_stats, p4 = _plan_chunk_vecs(store)
    problems = p1 + p2 + p3 + p4
    before = {
        "_DocMeta": _count(store, "_DocMeta"),
        "_DocTombstone": _count(store, "_DocTombstone"),
        "Chunk": _count(store, "Chunk"),
        "ChunkVec": _count(store, "ChunkVec"),
        "MENTIONS": _mention_counts(store),
    }
    out["before"] = before
    out["plan"] = {
        "_DocMeta": dm_stats,
        "_DocTombstone": dt_stats,
        "Chunk": ch_stats,
        "ChunkVec": cv_stats,
    }
    if problems:
        out["problems"] = problems
        out["reason"] = "collision_refused"
        return out
    if not apply:
        out["reason"] = "dry_run"
        return out

    had_fts = False
    if hasattr(store, "search_indexes"):
        try:
            had_fts = any(t == "Chunk" for t, _ in (store.search_indexes() or []))
        except Exception:
            had_fts = False
    if had_fts and hasattr(store, "drop_fts_index"):
        store.drop_fts_index("doc_pkns_migrate")

    _rekey_simple(store, "_DocMeta", "doc_id", dm_todo)
    _rekey_simple(store, "_DocTombstone", "doc_id", dt_todo)
    _rekey_chunks(store, ch_rekey, ch_relink)
    _rekey_chunk_vecs(store, cv_rekey, cv_update)

    rebuild_fts = operation(store, "rebuild_fts_index")
    if had_fts and rebuild_fts is not None:
        rebuild_fts()

    after = {
        "_DocMeta": _count(store, "_DocMeta"),
        "_DocTombstone": _count(store, "_DocTombstone"),
        "Chunk": _count(store, "Chunk"),
        "ChunkVec": _count(store, "ChunkVec"),
        "MENTIONS": _mention_counts(store),
    }
    pending_after = _pending_counts(store)
    out["after"] = after
    out["pending_after"] = pending_after
    verify_problems: list[str] = []
    for k in ("_DocMeta", "_DocTombstone", "Chunk", "ChunkVec"):
        if after[k] != before[k]:
            verify_problems.append(f"{k}: count changed {before[k]} -> {after[k]}")
    if after["MENTIONS"] != before["MENTIONS"]:
        verify_problems.append(f"MENTIONS: count changed {before['MENTIONS']} -> {after['MENTIONS']}")
    for k, n in pending_after.items():
        if n > 0:
            verify_problems.append(f"{k}: {n} owned rows still not namespaced")
    if verify_problems:
        out["problems"] = verify_problems
        raise RuntimeError("doc_pkns_migrate verification failed: " + "; ".join(verify_problems))

    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = '1'", {"k": "doc_pkns_migrated"})
    cp = getattr(store, "_checkpoint_alone", None)
    if callable(cp):
        try:
            cp()
        except Exception:
            pass
    out["migrated"] = True
    out["elapsed_s"] = round(time.perf_counter() - t0, 3)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    os.environ["MEMORY_STORE_BACKEND"] = "embedded"
    os.environ["MEMORY_DATA_DIR"] = args.data_dir
    os.environ["VINC_PK_NAMESPACED"] = "on"
    from .backend import open_store
    from .config import load_config
    store = open_store(load_config())
    if store is None:
        print(json.dumps({"error": "store_open_failed"}), file=sys.stderr)
        return 1
    try:
        res = migrate_doc_pkns(store, apply=args.apply)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0 if not res.get("problems") else 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
