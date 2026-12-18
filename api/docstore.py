# -*- coding: utf-8 -*-
from __future__ import annotations

import calendar
from contextlib import nullcontext
import hashlib
import re
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable

from engines import domain_hierarchy
from store import validity as _vy
from store import failure_codes as fc, identifiers as ididx, pkns, querybase
from store.backend import flag, operation
from store.embedded_backend import DDL_GUARD
from store.lexical import lex_text
from store.querybase import DOC_MIRROR_PREFIX, doc_id_of, mirror_id, now_iso, validity_state
from store.topic_conversion_guard import guard_active
from store.chunking import (DEFAULT_MAX_CHARS, _HEADING_RE, _section_title,  # noqa: F401
                            chunk_doc, estimate_tokens, normalize_boundaries,
                            plan_boundaries)
from vinc_rag.retrieval import cursor_decode, cursor_encode, query_fingerprint

from . import graphmd
from . import node_schema
from .authoring import document_retrieval
from .docextract import (  # noqa: F401
    _ATX_RE, _CLAUSE_OPENERS, _FENCE_RE, _FM_DOMAIN_RE, _HEAD_NUM_RE, _LIST_RE,
    _MAX_HEADING_LEN, _MD_EMPH_RE, _MD_LINK_RE, _MD_PREFIX_RE,
    _ONE_LINER_MAX, _SENT_END_RE, _SLUG_RE, _STRUCT_SLUGS, _UNDERLINE_RE, _clean_heading,
    _concept_shaped, _doc_topic, _extract_body_doc, _front_domain, _headings, _one_liner,
    _slug, _strip_md, _title_shaped, extract_concepts, extract_doc)
from .docreader import (  # noqa: F401
    _HL_TOKEN_RE, _concept_terms, _editor_offsets, _heading_level,
    doc_context, doc_highlights, doc_sections, highlight_ranges)
from .docevidence import _EVIDENCE_MAX, _sentences, backfill_evidence  # noqa: F401
from .docembed import (  # noqa: F401
    _EMBED_APPLIED_KEY, _EMBED_MIGRATING_KEY, _EMBED_MODEL_KEY, _EMBED_STALL_DEFAULT_S,
    _MIGRATION_GATE_MIN, _MIGRATION_GATE_RATIO, _apply_embeddings, _fair_pending_docs, _vec_width,
    apply_embeddings, embed_model_state, pending_embed_chunks, reembed_doc, stale_docs,
    stored_embed_model, switch_embed_model)

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def age_s(iso_ts: str) -> float | None:
    if not iso_ts:
        return None
    try:
        return max(0.0, time.time() - calendar.timegm(time.strptime(iso_ts, "%Y-%m-%dT%H:%M:%SZ")))
    except Exception:
        return None


_age_s = age_s


def make_doc_id(owner: str, content_hash: str, title: str = "", origin: str = "") -> str:
    basis = f"{owner}|{title}|{origin}|{content_hash}"
    return "d" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def resolve_conventions_doc_id(store, owner: str | None) -> str:
    if owner:
        legacy = _meta(store, graphmd.LEGACY_CONVENTIONS_DOC_ID, owner=owner)
        if legacy is not None and legacy.get("owner_id") == owner:
            return graphmd.LEGACY_CONVENTIONS_DOC_ID
        owned = store.run("MATCH (d:_DocMeta) WHERE d.owner_id=$owner AND d.doc_id STARTS WITH $prefix "
                          "RETURN d.doc_id AS doc_id",
                          {"owner": owner, "prefix": pkns.key(owner, "graph.md~")})
        reserved = [r["doc_id"] for r in owned if graphmd.is_conventions_doc_id(r["doc_id"])]
        if len(reserved) > 1:
            raise ValueError("ambiguous_owner_conventions")
        if reserved:
            return reserved[0]
    return graphmd.conventions_doc_id(owner)


def chunk_id_of(doc_id: str, index: int) -> str:
    return f"{doc_id}#{index:05d}"


def doc_meta(store, doc_id: str, *, owner: str | None = None, strict=False) -> dict | None:
    if pkns.enabled() and not owner:
        return None
    dkey = pkns.key(owner, doc_id)
    where = "d.doc_id = $id" + (" AND d.owner_id = $owner" if owner is not None else "")
    params: dict[str, Any] = {"id": dkey}
    if owner is not None:
        params["owner"] = owner
    rows = store.run(
        f"MATCH (d:_DocMeta) WHERE {where} RETURN d.doc_id AS doc_id, "
        "d.owner_id AS owner_id, d.title AS title, d.origin AS origin, "
        "d.content_hash AS content_hash, d.chunk_count AS chunk_count, "
        "d.updated_at AS updated_at, d.needs_embed AS needs_embed, "
        "d.created_at AS created_at, d.content_time AS content_time, "
        + _vy.expr("d", "from") + " AS valid_from, " + _vy.expr("d", "until") + " AS valid_until, "
        "d.superseded_by AS superseded_by", params)
    from .operation_receipts import in_transaction
    if (strict or in_transaction.get()) and rows is None:
        raise RuntimeError("document_metadata_unavailable")
    return rows[0] if rows else None


_meta = doc_meta


def _live_chunks(store, doc_id: str, *, owner: str | None = None, strict=False) -> dict[str, int]:
    if pkns.enabled() and not owner:
        return {}
    dkey = pkns.key(owner, doc_id)
    where = "c.doc_id = $d" + (" AND c.owner_id = $owner" if owner is not None else "")
    params: dict[str, Any] = {"d": dkey}
    if owner is not None:
        params["owner"] = owner
    rows = store.run(f"MATCH (c:Chunk) WHERE {where} "
                     "RETURN c.owner_id AS o, count(c) AS n", params)
    from .operation_receipts import in_transaction
    if (strict or in_transaction.get()) and rows is None:
        raise RuntimeError("document_chunks_unavailable")
    rows = rows or []
    return {str(r.get("o") or ""): int(r.get("n") or 0) for r in rows}


def chunks_intact(store, doc_id: str, *, owner: str | None = None) -> bool:
    meta = _meta(store, doc_id, owner=owner)
    if meta is None:
        return False
    eff_owner = meta.get("owner_id") or owner
    return sum(_live_chunks(store, doc_id, owner=eff_owner or None).values()) == int(meta.get("chunk_count") or 0)


_norm_content_time = node_schema.normalize_time


_FM_DOC_ID_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.S)
_FM_ID_LINE_RE = re.compile(r"^doc_id\s*:\s*(\S+)\s*$", re.M)


def _declared_doc_id(text: str) -> str:
    m = _FM_DOC_ID_RE.match(text or "")
    if not m:
        return ""
    line = _FM_ID_LINE_RE.search(m.group(1))
    return (line.group(1).strip() if line else "").strip("\"'")


def _doc_id_warnings(text: str, doc_id: str) -> list[str]:
    declared = _declared_doc_id(text)
    if declared and doc_id and declared != doc_id:
        return [f"the body declares doc_id '{declared}' but this write targets "
                f"'{doc_id}' — the body's declaration is not the store id, and "
                f"using it as one creates a second document"]
    return []


_FM_RELATION_KEYS = ("inherits_from", "derives_from", "related", "supersedes")


def _no_mirror_warnings(store, text: str, doc_id: str, *, owner: str) -> list[str]:
    m = _FM_DOC_ID_RE.match(text or "")
    if not m:
        return []
    block = m.group(1)
    dm = _FM_DOMAIN_RE.search(block)
    declared = dm.group(1).strip() if dm else ""
    rels = [k for k in _FM_RELATION_KEYS if re.search(rf"^{k}\s*:", block, re.M)]
    if not declared and not rels:
        return []
    logical = mirror_id(doc_id)
    mid = pkns.key(owner, logical)
    if store.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.concept_id AS id",
                 {"id": mid}):
        return []
    parts = [f"{logical} does not exist, so this document has no topic and "
             f"no relations: pass topic to create it"]
    if declared:
        parts.append(f"the front matter's domain: {declared} is text and was not applied")
    if rels:
        parts.append(f"the front matter's {', '.join(rels)} lines are text, not edges; "
                     f"send them with vinc_ingest from {logical}")
    return ["; ".join(parts)]


def _stamp_updated_at(store) -> str:
    try:
        from . import revstamp
        return revstamp.hlc_now(store)
    except Exception:
        return now_iso()


def _next_doc_seq(store, owner: str) -> int:
    try:
        from . import revstamp
        return revstamp.next_seq(store, f"doc:{owner}")
    except Exception:
        return 0


def _node_stamp(store, owner: str, rev: int = 0) -> dict:
    try:
        from . import revstamp
        return revstamp.make_stamp(store, {"owner": owner, "rev": rev})
    except Exception:
        return {"updated_at": now_iso(), "rev": int(rev or 0) + 1, "sync_seq": 0}


def doc_id_for_origin(owner: str, origin: str) -> str:
    return "d" + hashlib.sha256(f"{owner}|origin|{origin}".encode("utf-8")).hexdigest()[:16]


def _clear_doc_tombstone(store, doc_id: str, *, owner: str | None = None) -> None:
    try:
        dkey = pkns.key(owner, doc_id)
        if owner:
            store.run("MATCH (t:_DocTombstone) WHERE t.doc_id = $id AND t.owner_id = $o DELETE t",
                      {"id": dkey, "o": owner})
        else:
            store.run("MATCH (t:_DocTombstone) WHERE t.doc_id = $id DELETE t", {"id": dkey})
    except Exception as exc:
        print(f"[docstore] failed to clear tombstone ({doc_id}): {type(exc).__name__}: {exc}",
              file=sys.stderr, flush=True)
        raise


def remnant_refusal(store, *, chunks: bool = True) -> str | None:
    if chunks and flag(store, "fts_index_remnant"):
        return "fts_index_remnant"
    return None


_remnant_refusal = remnant_refusal


def _with_fts_repair(store, fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception as exc:
        checker = operation(store, "is_fts_inconsistent")
        rebuild = operation(store, "rebuild_fts_index")
        if rebuild is None or checker is None or not checker(exc):
            raise
        print(f"[WARN] FTS 색인 불일치 — 재빌드 후 1회 재시도: "
              f"{str(exc).splitlines()[0][:200]}", file=sys.stderr)
        _t0 = time.monotonic()
        rebuild()
        print(f"[WARN] FTS 재빌드 완료 — {time.monotonic() - _t0:.1f}s", file=sys.stderr)
        return fn()


_VALIDITY_FORMAT = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


def put_doc(store, **kwargs) -> dict:
    from store import write_batch
    from store.embedded_backend import vector_write_owners
    with vector_write_owners([kwargs.get("owner")]) if kwargs.get("owner") is not None else nullcontext():
        result, _first = _with_fts_repair(
            store,
            lambda: write_batch.run_batched(
                store, lambda: _put_doc_once(store, **kwargs),
                what="doc.put", atomic=True,
            ),
        )
    return result


def _put_doc_once(store, *, owner: str, text: str, doc_id: str | None = None,
                  title: str | None = None, origin: str | None = None, layer: str = "ssot",
                  max_chars: int = DEFAULT_MAX_CHARS,
                  boundaries: list[int] | None = None,
                  link: bool = True, updated_at: str | None = None,
                  created_at: str | None = None, content_time: str | None = None,
                  topic: str | None = None, valid_from: str | None = None,
                  valid_until: str | None = None, superseded_by: str | None = None,
                  expected_content_hash: str | None = None, create_only: bool = False,
                  mirror: bool = False, rules: bool = False) -> dict:
    base: dict[str, Any] = {"kind": "doc.put", "executed": False, "owner": owner}
    plan = _put_prepare(store, base, owner=owner, text=text, doc_id=doc_id, title=title,
                        origin=origin, content_time=content_time, topic=topic,
                        valid_from=valid_from, valid_until=valid_until,
                        superseded_by=superseded_by,
                        expected_content_hash=expected_content_hash, create_only=create_only)
    if isinstance(plan, dict):
        return plan
    if plan.unchanged:
        return _put_unchanged_body(store, base, plan, text=text, origin=origin, link=link,
                                   updated_at=updated_at, topic=topic, mirror=mirror, rules=rules)
    prev, n_live = plan.prev, plan.n_live

    wipe = prev is not None or n_live > 0
    refusal = _remnant_refusal(store)
    if refusal:
        base["error"] = refusal
        return base

    chunks, stamp, seq, removed, needs_embed = _put_rewrite_chunks(
        store, plan, text=text, layer=layer, max_chars=max_chars, boundaries=boundaries,
        updated_at=updated_at, created_at=created_at, wipe=wipe)
    return _put_mirror_and_links(store, base, plan, text=text, title=title, topic=topic,
                                 link=link, chunks=chunks, stamp=stamp, seq=seq,
                                 removed=removed, needs_embed=needs_embed, mirror=mirror,
                                 rules=rules)


@dataclass
class _PutPlan:
    owner: str
    doc_id: str
    content_hash: str
    prev: dict | None
    n_live: int
    kept_title: str
    kept_origin: str
    validity: dict
    validity_changed: bool
    ctime: str
    ctime_changed: bool
    ctime_warnings: list
    unchanged: bool


def _put_prepare(store, base: dict, *, owner, text, doc_id, title, origin, content_time, topic,
                 valid_from, valid_until, superseded_by, expected_content_hash,
                 create_only) -> "_PutPlan | dict":
    if not owner or not isinstance(owner, str):
        base["error"] = "owner is required — 정본(SSoT)은 무소유로 두지 않는다(SEC-1)"
        base[fc.KEY] = fc.OWNER_REQUIRED
        return base
    if not isinstance(text, str):
        base["error"] = "text must be a string"
        return base
    if pkns.has_sep((owner, doc_id, title or "", origin or "")):
        base["error"] = "owner/doc_id/title/origin must not contain U+001F (reserved for PK namespacing)"
        return base

    conditional = expected_content_hash is not None or create_only is not False
    content_hash = _sha(text)
    seat_owner_arg = owner if pkns.enabled() else None
    if doc_id == graphmd.LEGACY_CONVENTIONS_DOC_ID:
        try:
            seat = (_meta(store, doc_id, owner=seat_owner_arg, strict=True)
                    if conditional else _meta(store, doc_id, owner=seat_owner_arg))
        except Exception:
            return {**base, "error": "write_precondition_unavailable", "status": "query_failed"}
        if seat is not None and seat.get("owner_id") != owner:
            if conditional:
                return {**base, "error": "document_unavailable", "status": "unavailable"}
            doc_id = graphmd.conventions_doc_id(owner)
    doc_id = doc_id or make_doc_id(owner, content_hash, title or "", origin or "")
    if guard_active(store):
        from .topic_conversion import check_write
        check_write(store, owner, {"id": doc_id, "topic": topic})
    base["doc_id"] = doc_id

    try:
        prev = (_meta(store, doc_id, owner=seat_owner_arg, strict=True)
                if conditional else _meta(store, doc_id, owner=seat_owner_arg))
        live = (_live_chunks(store, doc_id, owner=seat_owner_arg, strict=True)
                if conditional else _live_chunks(store, doc_id, owner=seat_owner_arg))
    except Exception:
        return {**base, "error": "write_precondition_unavailable", "status": "query_failed"}
    n_live = sum(live.values())
    kept_title = title if title is not None else str((prev or {}).get("title") or "")
    kept_origin = origin if origin is not None else str((prev or {}).get("origin") or "")
    validity = {}
    for key, val in (("valid_from", valid_from), ("valid_until", valid_until)):
        if val is None:
            validity[key] = str((prev or {}).get(key) or "")
        elif val == "" or _VALIDITY_FORMAT.match(val.strip()):
            validity[key] = val.strip()
        else:
            base["error"] = f"invalid {key} {val!r}: use YYYY, YYYY-MM or YYYY-MM-DD"
            base[fc.KEY] = fc.INVALID_VALIDITY_DATE
            return base
    validity["superseded_by"] = (superseded_by.strip() if superseded_by is not None
                                 else str((prev or {}).get("superseded_by") or ""))
    if validity["superseded_by"] == doc_id:
        base["error"] = "superseded_by must name a different document"
        return base
    validity_changed = prev is not None and any(
        validity[k] != str(prev.get(k) or "") for k in validity)
    stored_ctime = str((prev or {}).get("content_time") or "")
    ctime_warnings: list[str] = []
    if content_time is None:
        ctime = stored_ctime
    else:
        ctime = _norm_content_time(content_time)
        if not ctime and str(content_time).strip():
            ctime = stored_ctime
            ctime_warnings.append(
                f"content_time '{content_time}' is not YYYY[-MM[-DD]] — kept the "
                f"stored value")
    ctime_changed = prev is not None and ctime != stored_ctime
    seat_owner = (prev.get("owner_id") or "") if prev is not None else None
    if (seat_owner is not None and seat_owner != owner) or \
            (seat_owner is None and any(o != owner for o in live)):
        base["error"] = ("doc_id unavailable: this id cannot be written from this "
                         "account; choose a different doc_id")
        return base
    from .mutation_contract import document_guard, MutationConflict
    try:
        document_guard(prev, owner=owner, create_only=create_only,
                       expected_content_hash=expected_content_hash)
    except MutationConflict as exc:
        return {**base, **exc.result}
    unchanged = prev is not None and (prev.get("content_hash") == content_hash and prev.get("title") == kept_title
                                      and n_live == int(prev.get("chunk_count") or 0))
    return _PutPlan(owner=owner, doc_id=doc_id, content_hash=content_hash, prev=prev,
                    n_live=n_live, kept_title=kept_title, kept_origin=kept_origin,
                    validity=validity, validity_changed=validity_changed, ctime=ctime,
                    ctime_changed=ctime_changed, ctime_warnings=ctime_warnings,
                    unchanged=unchanged)


def _put_unchanged_body(store, base: dict, plan: _PutPlan, *, text, origin, link, updated_at,
                        topic, mirror=False, rules=False) -> dict:
    owner, doc_id, prev, content_hash = plan.owner, plan.doc_id, plan.prev, plan.content_hash
    kept_title, kept_origin, validity = plan.kept_title, plan.kept_origin, plan.validity
    validity_changed, ctime, ctime_changed = plan.validity_changed, plan.ctime, plan.ctime_changed
    ctime_warnings = plan.ctime_warnings
    origin_changed = origin is not None and origin != str(prev.get("origin") or "")
    if origin_changed or validity_changed or ctime_changed:
        stamp = updated_at or _stamp_updated_at(store)
        seq = _next_doc_seq(store, owner)
        count = int(prev.get("chunk_count") or 0)
        dkey = pkns.key(owner, doc_id)
        store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $owner "
                  "SET d.chunk_count = -1", {"id": dkey, "owner": owner})
        linked = 0
        if origin_changed:
            store.run("MATCH (c:Chunk) WHERE c.doc_id = $id AND c.owner_id = $owner "
                      "SET c.source_file = $origin",
                      {"id": dkey, "owner": owner, "origin": kept_origin})
            from store.embedded_schema import body_mentions_ready
            keep_body = ("AND (m.method IS NULL OR m.method <> 'body') "
                         if body_mentions_ready(store) else "")
            store.run("MATCH (c:Chunk)-[m:MENTIONS]->() WHERE c.doc_id = $id "
                      "AND c.owner_id = $owner "
                      + keep_body + "DELETE m", {"id": dkey, "owner": owner})
            linked = _relink_mentions(store, doc_id, owner=owner,
                                      origin=kept_origin) if link else 0
        store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $owner "
                  "SET d.origin = $origin, d.updated_at = $ts, "
                  "d.sync_seq = $seq, d.chunk_count = $count, "
                  + _vy.set_clause("d") + ", d.superseded_by = $sb, "
                  "d.content_time = $ctime",
                  {"id": dkey, "owner": owner, "origin": kept_origin, "ts": stamp,
                   "seq": seq, "count": count, "sb": validity["superseded_by"],
                   "ctime": ctime, **_vy.params(validity["valid_from"], validity["valid_until"])})
        _clear_doc_tombstone(store, doc_id, owner=owner)
        base.update(executed=True, skipped=False, created=False,
                    chunks=count, replaced=0, title=kept_title,
                    content_hash=content_hash, mentions=linked,
                    updated_at=stamp, sync_seq=seq, **validity,
                    warnings=_doc_id_warnings(text, doc_id) + ctime_warnings)
        if topic:
            base["topic"] = _set_authored_topic(
                store, doc_id, topic, owner=owner, title=kept_title)
        base["warnings"] += _no_mirror_warnings(store, text, doc_id, owner=owner)
        if mirror:
            _ensure_mirror(store, doc_id, owner=owner, title=kept_title)
        base["needs_embed"] = None if prev.get("needs_embed") is None else bool(prev["needs_embed"])
        base["retrieval"] = document_retrieval(prev.get("needs_embed"))
        return base
    base.update(executed=True, skipped=True, created=False,
                chunks=int(prev.get("chunk_count") or 0), title=kept_title,
                content_hash=content_hash,
                warnings=_doc_id_warnings(text, doc_id) + ctime_warnings)
    if topic:
        base["topic"] = _set_authored_topic(store, doc_id, topic, owner=owner,
                                            title=kept_title)
    if rules:
        _write_rules(store, base, plan, text=text, topic=topic, mirror=mirror)
    base["warnings"] += _no_mirror_warnings(store, text, doc_id, owner=owner)
    if mirror:
        _ensure_mirror(store, doc_id, owner=owner, title=kept_title)
    base.update(**validity, needs_embed=None if prev.get("needs_embed") is None else bool(prev["needs_embed"]))
    base["retrieval"] = document_retrieval(prev.get("needs_embed"))
    return base


def _put_rewrite_chunks(store, plan: _PutPlan, *, text, layer, max_chars, boundaries,
                        updated_at, created_at, wipe):
    owner, doc_id, prev, n_live = plan.owner, plan.doc_id, plan.prev, plan.n_live
    kept_title, kept_origin, content_hash = plan.kept_title, plan.kept_origin, plan.content_hash
    validity, ctime = plan.validity, plan.ctime
    chunks = chunk_doc(text, max_chars=max_chars, boundaries=boundaries)
    stamp = updated_at or _stamp_updated_at(store)
    seq = _next_doc_seq(store, owner)

    dkey = pkns.key(owner, doc_id)
    removed = n_live
    if prev is not None:
        store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $owner "
                  "SET d.chunk_count = -1", {"id": dkey, "owner": owner})
    if wipe:
        store.run("MATCH (v:ChunkVec) WHERE v.doc_id = $d AND v.owner_id = $owner DETACH DELETE v",
                  {"d": dkey, "owner": owner})
        store.run("MATCH (c:Chunk) WHERE c.doc_id = $d AND c.owner_id = $owner DETACH DELETE c",
                  {"d": dkey, "owner": owner})
        _forget_chunk_tokens(doc_id)
        if dkey != doc_id:
            _forget_chunk_tokens(dkey)

    for i, c in enumerate(chunks):
        params = {
            "id": pkns.key(owner, chunk_id_of(doc_id, c["index"])), "doc": dkey, "owner": owner,
            "origin": kept_origin, "sec": c["section_title"], "idx": c["index"],
            "cs": c["start"], "ce": c["end"], "cc": len(c["text"]), "text": c["text"],
        }
        params["lyr"] = layer
        params["lex"] = lex_text(c["text"])
        sets = ("c.doc_id = $doc, c.owner_id = $owner, c.source_file = $origin, "
                "c.section_title = $sec, c.chunk_index = $idx, c.layer = $lyr, "
                "c.char_start = $cs, c.char_end = $ce, c.char_count = $cc, "
                "c.token_count = 0, c.text = $text, c.lex = $lex")
        store.run(f"MERGE (c:Chunk {{chunk_id: $id}}) SET {sets}", params)

    needs_embed = 1
    if prev is None:
        born = created_at or stamp
    else:
        born = str(prev.get("created_at") or "")
    store.run(
        "MERGE (d:_DocMeta {doc_id: $id}) SET d.owner_id = $owner, d.title = $title, "
        "d.origin = $origin, d.content_hash = $hash, d.chunk_count = $n, "
        "d.updated_at = $ts, d.sync_seq = $seq, d.needs_embed = $ne, "
        "d.created_at = $born, d.content_time = $ctime, "
        + _vy.set_clause("d") + ", d.superseded_by = $sb",
        {"id": dkey, "owner": owner, "title": kept_title, "origin": kept_origin,
         "hash": content_hash, "n": len(chunks), "ts": stamp, "seq": seq,
         "ne": needs_embed, "born": born, "ctime": ctime,
         "sb": validity["superseded_by"],
         **_vy.params(validity["valid_from"], validity["valid_until"])})
    if not graphmd.is_conventions_doc_id(doc_id):
        ididx.sync_doc_identifiers(store, owner, doc_id, kept_title, chunks)
    _clear_doc_tombstone(store, doc_id, owner=owner)
    return chunks, stamp, seq, removed, needs_embed


def _put_mirror_and_links(store, base: dict, plan: _PutPlan, *, text, title, topic, link, chunks,
                          stamp, seq, removed, needs_embed, mirror=False, rules=False) -> dict:
    owner, doc_id, prev = plan.owner, plan.doc_id, plan.prev
    kept_title, kept_origin, content_hash = plan.kept_title, plan.kept_origin, plan.content_hash
    validity, ctime_warnings = plan.validity, plan.ctime_warnings
    mirror_before = _mirror_title(store, doc_id, owner=owner)
    if prev is not None and title is not None:
        _follow_title(store, doc_id, owner=owner,
                      old=str(prev.get("title") or ""), new=kept_title)
    authored = _set_authored_topic(store, doc_id, topic, owner=owner,
                                   title=kept_title) if topic else ""

    linked = 0
    if link:
        linked = _relink_mentions(store, doc_id, owner=owner, origin=kept_origin)

    base.update(executed=True, skipped=False, created=prev is None,
                chunks=len(chunks), replaced=removed, title=kept_title,
                content_hash=content_hash, mentions=linked, updated_at=stamp,
                sync_seq=seq, needs_embed=bool(needs_embed),
                warnings=_doc_id_warnings(text, doc_id) + ctime_warnings,
                note="search indexes dropped — 검색 경로가 지연 재빌드(T3b)")
    if topic:
        base["topic"] = authored
    if rules:
        _write_rules(store, base, plan, text=text, topic=topic, mirror=mirror)
    base["warnings"] += _no_mirror_warnings(store, text, doc_id, owner=owner)
    if mirror:
        _ensure_mirror(store, doc_id, owner=owner, title=kept_title)
    if link:
        _link_mirror_earlier(store, doc_id, owner=owner, before=mirror_before)
    base.update(**validity)
    base["retrieval"] = document_retrieval(bool(needs_embed))
    return base


def _mirror_title(store, doc_id: str, *, owner: str) -> str | None:
    try:
        rows = store.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.title AS t",
                         {"id": pkns.key(owner, mirror_id(doc_id))}) or []
    except Exception:
        return None
    return str(rows[0].get("t") or "") if rows else None


def _link_mirror_earlier(store, doc_id: str, *, owner: str, before: str | None) -> dict:
    after = _mirror_title(store, doc_id, owner=owner)
    if after is None or after == before:
        return {}
    try:
        from engines.mentions_link import link_titles
        return link_titles(store, owner=owner, ids=[mirror_id(doc_id)], skip_doc=doc_id,
                           replace=before is not None)
    except Exception as exc:
        print(f"[docstore] earlier mentions not linked ({doc_id}): {exc}", file=sys.stderr)
        return {}


def _write_rules(store, base: dict, plan: _PutPlan, *, text, topic, mirror) -> None:
    if mirror:
        _ensure_mirror(store, plan.doc_id, owner=plan.owner, title=plan.kept_title)
    from . import write_rules
    write_rules.doc_rules(store, base, owner=plan.owner, doc_id=plan.doc_id, text=text,
                          title=plan.kept_title, topic=topic, new=plan.prev is None)


def _set_authored_topic(store, doc_id: str, topic: str, *, owner: str,
                        title: str) -> str:
    dom = domain_hierarchy.normalize(topic)
    if not dom:
        return ""
    mid = pkns.key(owner, mirror_id(doc_id))
    st = _node_stamp(store, owner)
    rows = store.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.concept_id AS id",
                     {"id": mid}) or []
    if rows:
        store.run("MATCH (n:Concept) WHERE n.concept_id = $id SET n.domain = $dom, "
                  "n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
                  {"id": mid, "dom": dom, "ua": st["updated_at"], "rev": st["rev"],
                   "seq": st["sync_seq"]})
    else:
        store.run(
            "MERGE (n:Concept {concept_id: $id}) SET n.title = $t, n.one_liner = '', "
            "n.owner_id = $owner, n.domain = $dom, n.created = $now, "
            "n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
            {"id": mid, "t": title or doc_id, "owner": owner, "dom": dom,
             "now": st["updated_at"], "ua": st["updated_at"], "rev": st["rev"],
             "seq": st["sync_seq"]})
    _link_domain(store, mid, dom)
    return dom


def _ensure_mirror(store, doc_id: str, *, owner: str, title: str) -> bool:
    mid = pkns.key(owner, mirror_id(doc_id))
    if store.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.concept_id AS id",
                 {"id": mid}):
        return False
    st = _node_stamp(store, owner)
    store.run(
        "MERGE (n:Concept {concept_id: $id}) SET n.title = $t, n.one_liner = '', "
        "n.owner_id = $owner, n.domain = '', n.created = $now, "
        "n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
        {"id": mid, "t": title or doc_id, "owner": owner, "now": st["updated_at"],
         "ua": st["updated_at"], "rev": st["rev"], "seq": st["sync_seq"]})
    return True


def _follow_title(store, doc_id: str, *, owner: str, old: str, new: str) -> bool:
    new = (new or "").strip()
    if not new or new == old:
        return False
    inherited = [t for t in {old, doc_id} if t]
    mid = pkns.key(owner, mirror_id(doc_id))
    try:
        rows = store.run(
            "MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.title AS title",
            {"id": mid}) or []
        if not rows or str(rows[0].get("title") or "") not in inherited:
            return False
        st = _node_stamp(store, owner)
        store.run("MATCH (n:Concept) WHERE n.concept_id = $id SET n.title = $t, "
                  "n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
                  {"id": mid, "t": new, "ua": st["updated_at"], "rev": st["rev"],
                   "seq": st["sync_seq"]})
        return True
    except Exception as exc:
        print(f"[docstore] mirror title not updated ({doc_id}): {exc}", file=sys.stderr)
        return False


def _link_domain(store, key: str, dom: str) -> None:
    try:
        domain_hierarchy.link_node(store, "Concept", key, dom)
    except Exception as exc:
        print(f"[docstore] domain hierarchy not updated ({key}): {exc}", file=sys.stderr)


def _forget_chunk_tokens(doc_id: str) -> None:
    from engines.mentions_link import TOKEN_CACHE
    TOKEN_CACHE.forget_doc(doc_id)


def _relink_mentions(store, doc_id: str, *, owner: str, origin: str) -> int:
    try:
        from engines.mentions_link import compute_links, fetch_concepts, merge_links
        rows = store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $d AND c.owner_id = $o RETURN c.chunk_id AS chunk_id, "
            "c.text AS text", {"d": pkns.key(owner, doc_id), "o": owner})
        chunks = [{"chunk_id": r["chunk_id"], "source_file": origin,
                   "text": r.get("text") or ""} for r in rows or []]
        concepts = fetch_concepts(store, owner=owner)
        links = compute_links(chunks, concepts)
        return merge_links(store, links, concepts, owner)
    except Exception:
        return 0


def get_doc(store, doc_id: str, *, owner: str | None = None,
            now: str | None = None) -> dict:
    base: dict[str, Any] = {"kind": "doc.get", "executed": False, "doc_id": doc_id}
    meta = _meta(store, doc_id, owner=owner)
    if meta is None or (owner is not None and meta.get("owner_id") != owner):
        return _unknown_doc(base, store, doc_id, owner)
    eff_owner = meta.get("owner_id") or owner
    dkey = pkns.key(eff_owner, doc_id)
    cwhere = "c.doc_id = $d" + (" AND c.owner_id = $o" if eff_owner else "")
    cparams: dict[str, Any] = {"d": dkey, **({"o": eff_owner} if eff_owner else {})}
    rows = store.run(
        f"MATCH (c:Chunk) WHERE {cwhere} RETURN c.chunk_index AS idx, "
        "c.char_start AS cs, c.char_end AS ce, c.text AS text "
        "ORDER BY c.chunk_index", cparams)
    rows = rows or []

    expected = int(meta.get("chunk_count") or 0)
    if expected and len(rows) != expected:
        base["chunks"], base["chunk_count"] = len(rows), expected
        base["error"] = ("document is being rewritten: its chunks are mid-replacement"
                         if expected < 0 else
                         "document is incomplete: %d of %d chunks are present"
                         % (len(rows), expected))
        base["hint"] = ("A write replaces chunks one at a time and a delete removes "
                        "them before the metadata, so a read landing in either window "
                        "sees this. Read it again in a moment. If it stays this way "
                        "the last write was interrupted: re-put the full text to heal "
                        "it. This is not an empty document, and not a missing one.")
        return base

    def _off(v) -> int:
        return -1 if v is None else int(v)

    contiguous = bool(rows) and _off(rows[0].get("cs")) == 0
    prev_end = 0
    parts: list[str] = []
    for r in rows:
        s, e = _off(r.get("cs")), _off(r.get("ce"))
        if s != prev_end or e < s:
            contiguous = False
        prev_end = e
        parts.append(r.get("text") or "")
    text = "".join(parts)
    verified = contiguous and _sha(text) == meta.get("content_hash")
    day = now or querybase._today()
    base.update(executed=True, text=text, title=meta.get("title") or "",
                origin=meta.get("origin") or "", owner_id=meta.get("owner_id"),
                content_hash=meta.get("content_hash"), chunks=len(rows),
                updated_at=meta.get("updated_at"), verified=verified,
                needs_embed=bool(int(meta.get("needs_embed") or 0)),
                created_at=meta.get("created_at") or "",
                content_time=meta.get("content_time") or "",
                valid_from=meta.get("valid_from") or "",
                valid_until=meta.get("valid_until") or "",
                superseded_by=meta.get("superseded_by") or "",
                validity=validity_state(meta.get("valid_from"), meta.get("valid_until"), now=day))
    from store.search_temporal import stamp, finish_docs
    stamp(base)
    base["validity_basis"] = "legacy_visibility"
    base["retrieval"] = document_retrieval(base["needs_embed"])
    try:
        finish_docs(store, [base], owner=owner)
    except Exception as exc:
        base["partial"] = True
        base["temporal_error"] = f"{type(exc).__name__}: {exc}"
    base["claim_validity"] = base["temporal"]["validity"]
    if not verified:
        base["note"] = ("복원 검증 실패 — 레거시(오프셋 미기록) 또는 부분 기록. "
                        "re-put 으로 치유 가능")
    return base


def _unknown_doc(base: dict, store, doc_id: str, owner: str | None) -> dict:
    base["error"] = "unknown doc_id"
    base[fc.KEY] = fc.DOCUMENT_NOT_FOUND
    cands = near_docs(store, doc_id, owner=owner)
    base["hint"] = ("doc_id must match exactly. "
                    + ("Did you mean: " + ", ".join(cands) + "? " if cands else "")
                    + "Use vinc_doc_list to browse, or vinc_search to find a "
                      "document by its content.")
    if cands:
        base["candidates"] = cands
    return base


def _nothing_deleted(base: dict, store, doc_id: str, owner: str | None) -> dict:
    base.update(executed=True, deleted_chunks=0, deleted_meta=False, found=False)
    base["error"] = "unknown doc_id — nothing was deleted"
    cands = near_docs(store, doc_id, owner=owner)
    base["hint"] = ("The delete is idempotent, so this is not an error — but "
                    "nothing matched. "
                    + ("Did you mean: " + ", ".join(cands) + "? " if cands else "")
                    + "Use vinc_doc_list to check the id.")
    if cands:
        base["candidates"] = cands
    return base


def near_docs(store, needle: str, *, owner: str | None = None,
              limit: int = 3) -> list[str]:
    if pkns.enabled() and not owner:
        return []
    import difflib
    try:
        where = "WHERE d.owner_id = $o " if owner else ""
        rows = store.run(
            f"MATCH (d:_DocMeta) {where}RETURN d.doc_id AS doc_id, d.title AS title",
            {"o": owner} if owner else None) or []
    except Exception:                                             # noqa: BLE001
        return []
    ids = [r.get("doc_id") for r in rows if r.get("doc_id")]
    hits = difflib.get_close_matches(needle, ids, n=limit, cutoff=0.5)
    if len(hits) < limit:
        by_title = {(r.get("title") or ""): r.get("doc_id") for r in rows}
        for t in difflib.get_close_matches(needle, list(by_title), n=limit, cutoff=0.5):
            if by_title[t] not in hits:
                hits.append(by_title[t])
    return hits[:limit]


def delete_doc(store, doc_id: str, *, owner: str | None = None,
               tombstone: bool = True) -> dict:
    from store import write_batch
    base: dict[str, Any] = {"kind": "doc.delete", "executed": False, "doc_id": doc_id}
    meta = _meta(store, doc_id, owner=owner)
    if meta is not None and owner is not None and meta.get("owner_id") != owner:
        return _nothing_deleted(base, store, doc_id, owner)
    known = (meta or {}).get("owner_id") or owner
    if pkns.enabled() and not known:
        return _nothing_deleted(base, store, doc_id, owner)
    ctx = nullcontext()
    if known is not None:
        from store.embedded_backend import vector_write_owners
        ctx = vector_write_owners([known])
    with ctx:
        result, _first = _with_fts_repair(
            store,
            lambda: write_batch.run_batched(
                store,
                lambda: _delete_doc_body(store, doc_id, owner, tombstone, dict(base), meta),
                what="doc.delete",
                atomic=True,
            ),
        )
    return result


def _delete_doc_body(store, doc_id, owner, tombstone, base, meta):
    owner_id = (meta or {}).get("owner_id") or owner or ""
    dkey = pkns.key(owner_id or None, doc_id)
    scoped = bool(owner_id)
    params = {"d": dkey, "o": owner_id} if scoped else {"d": dkey}
    cwhere = "c.doc_id = $d" + (" AND c.owner_id = $o" if scoped else "")
    vwhere = "v.doc_id = $d" + (" AND v.owner_id = $o" if scoped else "")
    cnt = store.run(f"MATCH (c:Chunk) WHERE {cwhere} RETURN count(c) AS c", params)
    n = int(cnt[0].get("c")) if cnt else 0
    if n:
        refusal = _remnant_refusal(store)
        if refusal:
            base["error"] = refusal
            return base
        store.run(f"MATCH (v:ChunkVec) WHERE {vwhere} DETACH DELETE v", params)
        store.run(f"MATCH (c:Chunk) WHERE {cwhere} DETACH DELETE c", params)
        _forget_chunk_tokens(doc_id)
        if dkey != doc_id:
            _forget_chunk_tokens(dkey)
    if owner_id:
        ididx.delete_target_identifiers(store, owner_id, doc_id, kind="doc")
    if meta is not None:
        if scoped:
            store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $o DELETE d",
                      {"id": dkey, "o": owner_id})
        else:
            store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id DELETE d", {"id": dkey})
    if tombstone and (meta is not None or n):
        store.run(
            "MERGE (t:_DocTombstone {doc_id: $id}) SET t.owner_id = $o, "
            "t.deleted_at = $ts, t.sync_seq = $seq",
            {"id": dkey, "o": owner_id, "ts": _stamp_updated_at(store),
             "seq": _next_doc_seq(store, owner_id)})
    base.update(executed=True, deleted_chunks=n, deleted_meta=meta is not None)
    if tombstone and meta is not None:
        _drop_topic_description_mirror(store, base, meta, doc_id, owner_id)
    if meta is None and not n:
        _nothing_deleted(base, store, doc_id, owner)
    else:
        base["found"] = True
    return base


def _drop_topic_description_mirror(store, base: dict, meta: dict, doc_id: str,
                                    owner_id: str) -> None:
    from . import graph_edit, topic_description
    if meta.get("origin") != topic_description.ORIGIN:
        return
    gone = graph_edit.delete_node(mirror_id(doc_id), owner=owner_id or None, store=store)
    if gone.get("error"):
        base.setdefault("warnings", []).append(
            f"topic description mirror not deleted: {gone['error']}")
    elif gone.get("found"):
        base["deleted_mirror"] = mirror_id(doc_id)


class MentionTally:

    __slots__ = ("dom", "con", "cdom", "ctitle", "authored")

    def __init__(self) -> None:
        self.dom: dict[str, dict[str, int]] = {}
        self.con: dict[str, dict[str, int]] = {}
        self.cdom: dict[str, str] = {}
        self.ctitle: dict[str, str] = {}
        self.authored: dict[str, tuple[str, str, str]] = {}

    def topics(self, doc_id: str) -> list[str]:
        t = self.dom.get(doc_id) or {}
        auth = (self.authored.get(doc_id) or ("", "", ""))[0]
        from store.document_topic import ranked_topics
        return ranked_topics(t, auth)

    def primary(self, doc_id: str, topic: str) -> tuple[str, str]:
        c = self.con.get(doc_id) or {}
        best = sorted(((cid, n) for cid, n in c.items() if self.cdom.get(cid, "") == topic),
                      key=lambda kv: (-kv[1], kv[0]))
        if best:
            return (best[0][0], self.ctitle.get(best[0][0], ""))
        dom, cid, ctitle = self.authored.get(doc_id) or ("", "", "")
        return (cid, ctitle) if dom and dom == topic and cid else ("", "")


def mention_tally(store, *, owner: str | None = None) -> MentionTally:
    tally = MentionTally()
    try:
        mrows = store.run(
            "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
            + ("WHERE c.owner_id = $o AND (ch.owner_id = $o OR ch.owner_id = '') " if owner else "")
            + "RETURN ch.doc_id AS doc_id, c.concept_id AS cid, c.title AS title, "
              "c.domain AS domain, count(*) AS n",
            {"o": owner} if owner else None) or []
    except Exception:
        mrows = []
    for r in mrows:
        did = r.get("doc_id") or ""
        cid = r.get("cid") or ""
        if not did or not cid:
            continue
        n = int(r.get("n") or 0)
        dom = (r.get("domain") or "").strip()
        tally.cdom[cid] = dom
        tally.ctitle[cid] = r.get("title") or ""
        cbucket = tally.con.setdefault(did, {})
        cbucket[cid] = cbucket.get(cid, 0) + n
        if dom:
            dbucket = tally.dom.setdefault(did, {})
            dbucket[dom] = dbucket.get(dom, 0) + n
    _load_authored_topics(store, tally, owner=owner)
    return tally


def _load_authored_topics(store, tally: MentionTally, *, owner: str | None) -> None:
    try:
        rows = store.run(
            "MATCH (c:Concept) "
            + ("WHERE c.owner_id = $o AND " if owner else "WHERE ")
            + "c.domain IS NOT NULL AND c.domain <> '' "
              "RETURN c.concept_id AS cid, c.title AS title, c.domain AS domain",
            {"o": owner} if owner else None) or []
    except Exception:
        return
    for r in rows:
        cid = r.get("cid") or ""
        logical = pkns.strip(cid)
        if not logical.startswith(DOC_MIRROR_PREFIX):
            continue
        did = doc_id_of(logical)
        if did:
            tally.authored[did] = ((r.get("domain") or "").strip(), cid,
                                   r.get("title") or "")


def list_docs(store, *, owner: str | None = None, limit: int | None = None,
              cursor: str | None = None, detail: str = "full",
              title: str | None = None) -> dict:
    clauses = ["d.owner_id = $o"] if owner else []
    params = {"o": owner} if owner else {}
    if title is not None:
        clauses.append("lower(d.title) = lower($title)")
        params["title"] = title.strip()
    where = "WHERE " + " AND ".join(clauses) + " " if clauses else ""
    rows = store.run(
        f"MATCH (d:_DocMeta) {where}RETURN d.doc_id AS doc_id, d.title AS title, "
        "d.origin AS origin, d.chunk_count AS chunks, d.updated_at AS updated_at, "
        "d.needs_embed AS needs_embed, d.content_hash AS content_hash, "
        "d.created_at AS created_at, d.content_time AS content_time, "
        + _vy.expr("d", "from") + " AS valid_from, " + _vy.expr("d", "until") + " AS valid_until, d.superseded_by AS superseded_by "
        "ORDER BY d.updated_at DESC", params or None)
    docs = [{**r, "needs_embed": bool(int(r.get("needs_embed") or 0))}
            for r in (rows or []) if not graphmd.is_conventions_doc_id(r.get("doc_id") or "")]

    total = len(docs)
    off = 0
    qh = query_fingerprint("doc.list", owner,
                           {"title": title.strip().lower()} if title is not None else None,
                           "summary" if detail == "summary" else "full")
    if cursor:
        data = cursor_decode(cursor)
        if data.get("qh") != qh:
            raise ValueError(
                "invalid_cursor: cursor was issued for a different query/scope")
        raw_off = data.get("off", 0)
        if not isinstance(raw_off, int) or isinstance(raw_off, bool) or raw_off < 0:
            raise ValueError("invalid_cursor: offset is not a non-negative integer")
        off = raw_off
    page = docs[off:off + limit] if limit else docs[off:]

    from store import search_temporal as temporal
    if detail != "summary" or title is not None:
        for doc in page:
            temporal.stamp(doc)
        temporal.finish_docs(store, page, owner=owner)

    if detail == "summary":
        page = [{"doc_id": d["doc_id"], "title": d.get("title") or "",
                 "updated_at": d.get("updated_at") or "", "chunks": d.get("chunks"),
                 **({"temporal": d["temporal"]} if title is not None else {})}
                for d in page]
    else:
        tally = mention_tally(store, owner=owner)
        for d in page:
            ordered = tally.topics(d["doc_id"])
            d["topics"] = ordered
            d["topic"] = ordered[0] if ordered else ""
            cid, ctitle = tally.primary(d["doc_id"], d["topic"])
            d["primary_concept_id"] = cid
            d["primary_concept_title"] = ctitle

    out = {"kind": "doc.list", "executed": True, "docs": page, "count": len(page)}
    if limit or cursor:
        nxt = off + len(page)
        out["total_count"] = total
        out["has_more"] = nxt < total
        out["next_cursor"] = (cursor_encode({"v": 1, "off": nxt, "tc": total, "qh": qh})
                              if nxt < total else None)
    return out
