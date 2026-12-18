# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from typing import Any

from store import pkns
from store.embedded_backend import DDL_GUARD
from store.querybase import now_iso


def _age_s(iso_ts):
    from .docstore import age_s
    return age_s(iso_ts)


def _meta(store, doc_id, **kw):
    from .docstore import doc_meta
    return doc_meta(store, doc_id, **kw)


def reembed_doc(store, doc_id: str, *, owner: str | None) -> dict:
    base: dict[str, Any] = {"kind": "doc.reembed", "executed": False, "doc_id": doc_id}
    meta = _meta(store, doc_id, owner=owner)
    if meta is None or (owner is not None and meta.get("owner_id") != owner):
        base["error"] = "unknown doc_id"
        return base
    eff_owner = meta.get("owner_id") or owner
    dkey = pkns.key(eff_owner, doc_id)
    where = "d.doc_id = $id" + (" AND d.owner_id = $o" if eff_owner else "")
    params: dict[str, Any] = {"id": dkey, **({"o": eff_owner} if eff_owner else {})}
    store.run(f"MATCH (d:_DocMeta) WHERE {where} SET d.needs_embed = 1", params)
    base.update(executed=True, queued=True)
    return base


def pending_embed_chunks(store, *, limit: int = 16) -> list[dict]:
    docs = _fair_pending_docs(store, int(limit))
    out: list[dict] = []
    for d in docs:
        own = d.get("owner") or ""
        phys_doc = d["doc_id"]
        logical_doc = pkns.strip(phys_doc)
        cwhere = "c.doc_id = $d" + (" AND c.owner_id = $o" if own else "")
        cparams: dict[str, Any] = {"d": phys_doc, **({"o": own} if own else {})}
        rows = store.run(
            f"MATCH (c:Chunk) WHERE {cwhere} "
            "RETURN c.chunk_id AS chunk_id, c.text AS text ORDER BY c.chunk_index",
            cparams) or []
        for r in rows:
            out.append({"doc_id": logical_doc, "chunk_id": r["chunk_id"],
                        "owner": own,
                        "text": r.get("text") or "",
                        "content_hash": d.get("content_hash") or ""})
    return out


def _fair_pending_docs(store, limit: int) -> list[dict]:
    if limit <= 0:
        return []
    owners = store.run(
        "MATCH (d:_DocMeta) WHERE d.needs_embed = 1 "
        "WITH coalesce(d.owner_id, '') AS owner, min(coalesce(d.updated_at, '')) AS since "
        "RETURN owner, since ORDER BY since, owner LIMIT $lim", {"lim": limit}) or []
    queues = []
    for row in owners:
        queues.append(list(store.run(
            "MATCH (d:_DocMeta) WHERE d.needs_embed = 1 AND coalesce(d.owner_id, '') = $o "
            "RETURN d.doc_id AS doc_id, coalesce(d.owner_id, '') AS owner, "
            "d.content_hash AS content_hash "
            "ORDER BY d.updated_at, d.doc_id LIMIT $lim",
            {"o": row["owner"], "lim": limit}, raw=True) or []))
    out: list[dict] = []
    for turn in range(limit):
        for queue in queues:
            if turn < len(queue) and len(out) < limit:
                out.append(queue[turn])
    return out


def _vec_width(store) -> int | None:
    try:
        for r in store.run("CALL TABLE_INFO('ChunkVec') RETURN *") or []:
            if r.get("name") == "embedding":
                m = re.search(r"\[(\d+)\]", str(r.get("type") or ""))
                return int(m.group(1)) if m else None
    except Exception:          # noqa: BLE001 — 폭을 모르면 호출부가 약한 대조로 물러난다
        return None
    return None


def apply_embeddings(store, doc_id: str, embeddings: dict[str, Any],
                     encoder_runtime: str = "", *, content_hash: str | None = None,
                     model: str | None = None, owner: str | None = None) -> dict:
    with DDL_GUARD.exclusive():
        return _apply_embeddings(store, doc_id, embeddings, encoder_runtime,
                                 content_hash=content_hash, model=model, owner=owner)


def _apply_embeddings(store, doc_id: str, embeddings: dict[str, Any],
                      encoder_runtime: str = "", *, content_hash: str | None = None,
                      model: str | None = None, owner: str | None = None) -> dict:
    if owner is None and pkns.SEP in doc_id:
        owner, doc_id = doc_id.split(pkns.SEP, 1)
    base: dict[str, Any] = {"kind": "doc.embed.apply", "executed": False, "doc_id": doc_id}
    if not embeddings:
        base["error"] = "no embeddings"
        return base
    if pkns.enabled() and not owner:
        base["error"] = "unknown doc_id"
        return base
    dkey = pkns.key(owner, doc_id)
    cwhere = "c.doc_id = $d" + (" AND c.owner_id = $o" if owner else "")
    cparams: dict[str, Any] = {"d": dkey, **({"o": owner} if owner else {})}
    rows = store.run(f"MATCH (c:Chunk) WHERE {cwhere} "
                     "RETURN c.chunk_id AS id, c.owner_id AS owner", cparams) or []
    all_ids = {r["id"] for r in rows}
    owner_of = {r["id"]: (r.get("owner") or "") for r in rows}
    if not all_ids:
        base["error"] = "unknown doc_id"
        return base
    eff_owner = owner or next((o for o in owner_of.values() if o), None)
    current = str((_meta(store, doc_id, owner=eff_owner) or {}).get("content_hash") or "")
    if content_hash is not None and current != content_hash:
        base["error"] = "content_changed"
        return base
    if model is not None and stored_embed_model(store) != model:
        base["error"] = "model_changed"
        return base
    norm = {pkns.strip(cid): (val if (val and isinstance(val[0], (list, tuple))) else [val])
            for cid, val in embeddings.items() if pkns.strip(cid) in all_ids}
    width = _vec_width(store)
    widths = {len(vec) for many in norm.values() for vec in many}
    ok = widths == {width} if width else (len(widths) == 1 and 0 not in widths)
    if norm and not ok:
        base.update(error="vector_width_mismatch", expected=width, got=sorted(widths))
        return base
    from store.embedded_backend import vector_write_owners
    with vector_write_owners({owner_of.get(cid, "") for cid in norm}):
        return _write_vectors(store, doc_id, norm, owner_of, encoder_runtime, base,
                              all_ids, {pkns.strip(k) for k in embeddings.keys()}, eff_owner)


def _write_vectors(store, doc_id, norm, owner_of, encoder_runtime, base, all_ids, emb_keys, owner):
    applied = vecs = 0
    for cid, many in norm.items():
        own = owner_of.get(cid, "") or (owner or "")
        ckey = pkns.key(own or None, cid)
        dkey = pkns.key(own or None, doc_id)
        if own:
            store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $id AND v.owner_id = $own DETACH DELETE v",
                      {"id": ckey, "own": own})
        else:
            store.run("MATCH (v:ChunkVec) WHERE v.chunk_id = $id DETACH DELETE v", {"id": ckey})
        for seq, vec in enumerate(many):
            store.run(
                "MERGE (v:ChunkVec {vec_id: $vid}) SET v.chunk_id = $cid, v.doc_id = $doc, "
                "v.owner_id = $own, v.seq = $seq, v.embedding = $emb, "
                "v.encoder_runtime = $runtime",
                {"vid": pkns.key(own or None, f"{cid}#{seq:03d}"), "cid": ckey, "doc": dkey,
                 "own": own, "seq": seq, "emb": list(vec),
                 "runtime": encoder_runtime})
            vecs += 1
        applied += 1
    base["vectors"] = vecs
    if all_ids <= emb_keys:
        dkey = pkns.key(owner, doc_id)
        dwhere = "d.doc_id = $id" + (" AND d.owner_id = $o" if owner else "")
        dparams: dict[str, Any] = {"id": dkey, **({"o": owner} if owner else {})}
        store.run(f"MATCH (d:_DocMeta) WHERE {dwhere} SET d.needs_embed = 0", dparams)
        base["cleared"] = True
        left = store.run(
            "MATCH (d:_DocMeta) WHERE d.needs_embed = 1 RETURN count(d) AS c") or []
        if not (left and int(left[0].get("c") or 0)):
            store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k DELETE m",
                      {"k": _EMBED_MIGRATING_KEY})
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = $v",
              {"k": _EMBED_APPLIED_KEY, "v": now_iso()})
    base.update(executed=True, embedded=applied)
    return base


_EMBED_MODEL_KEY = "embed_model"


def stored_embed_model(store) -> str | None:
    try:
        rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                         {"k": _EMBED_MODEL_KEY}) or []
    except Exception:
        return None
    return (rows[0].get("v") or "") if rows else ""
_EMBED_APPLIED_KEY = "embed_last_applied_at"
_EMBED_MIGRATING_KEY = "embed_migration_model"
_MIGRATION_GATE_MIN = 5
_MIGRATION_GATE_RATIO = 0.02


_EMBED_STALL_DEFAULT_S = 1800.0


def embed_model_state(store, *, stall_after_s: float = _EMBED_STALL_DEFAULT_S) -> dict:
    out: dict[str, Any] = {"stored": "", "migrating": False, "migration_model": "",
                           "pending": 0, "pending_without_chunks": 0, "docs": 0, "last_applied_at": "",
                           "age_s": None, "stalled": False}
    try:
        rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                         {"k": _EMBED_MODEL_KEY}) or []
        out["stored"] = (rows[0].get("v") or "") if rows else ""
        mig = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                        {"k": _EMBED_MIGRATING_KEY}) or []
        out["migration_model"] = (mig[0].get("v") or "") if mig else ""
        at = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                       {"k": _EMBED_APPLIED_KEY}) or []
        out["last_applied_at"] = (at[0].get("v") or "") if at else ""
        cnt = store.run("MATCH (d:_DocMeta) WHERE d.needs_embed = 1 RETURN count(d) AS c") or []
        out["pending"] = int(cnt[0].get("c")) if cnt else 0
        tot = store.run("MATCH (d:_DocMeta) RETURN count(d) AS c") or []
        out["docs"] = int(tot[0].get("c")) if tot else 0
    except Exception as exc:      # noqa: BLE001 — 진단이 호출부를 죽이지 않게
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    if out["pending"]:
        try:
            ids = [r.get("d") for r in store.run(
                "MATCH (d:_DocMeta) WHERE d.needs_embed = 1 RETURN d.doc_id AS d", raw=True) or []]
            seen = {r.get("d") for r in store.run(
                "MATCH (c:Chunk) WHERE c.doc_id IN $ids RETURN DISTINCT c.doc_id AS d",
                {"ids": ids}, raw=True) or []}
            out["pending_without_chunks"] = len(set(ids) - seen)
        except Exception as exc:  # noqa: BLE001
            out["pending_without_chunks_error"] = f"{type(exc).__name__}: {exc}"
    out["migrating"] = bool(out["migration_model"]) and out["pending"] > max(
        _MIGRATION_GATE_MIN, out["docs"] * _MIGRATION_GATE_RATIO)
    age = _age_s(out["last_applied_at"])
    out["age_s"] = None if age is None else round(age)
    workable = out["pending"] - out["pending_without_chunks"]
    out["stalled"] = bool(age is not None and workable > 0 and age >= stall_after_s)
    if not out["stored"] and not out["last_applied_at"] and out["pending"] > 0:
        out["note"] = ("이 스토어는 벡터를 한 번도 받은 적이 없다. 임베딩 워커가 붙은 "
                       "설치라면 첫 실행 전이고, 안 붙은 설치(데스크탑 기본)라면 이 수는 "
                       "줄지 않는다 — 그때 검색은 키워드 팔 하나로 답한다.")
    return out


def switch_embed_model(store, model: str) -> dict:
    base: dict[str, Any] = {"kind": "embed.model.switch", "executed": False, "model": model}
    if not model:
        base["error"] = "model is required"
        return base
    st = embed_model_state(store)
    base["previous"] = st["stored"]
    if st["stored"] == model:
        base.update(executed=True, changed=False)
        return base
    store.run("MATCH (v:ChunkVec) DETACH DELETE v")
    store.run("MATCH (d:_DocMeta) SET d.needs_embed = 1")
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = $v",
              {"k": _EMBED_MODEL_KEY, "v": model})
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = $v",
              {"k": _EMBED_MIGRATING_KEY, "v": model})
    cnt = store.run("MATCH (d:_DocMeta) RETURN count(d) AS c") or []
    base.update(executed=True, changed=True, requeued=int(cnt[0].get("c")) if cnt else 0)
    return base


def stale_docs(store, *, owner: str | None = None, limit: int = 50) -> list[str]:
    where = "d.needs_embed = 1"
    if owner:
        where += " AND d.owner_id = $o"
    rows = store.run(
        f"MATCH (d:_DocMeta) WHERE {where} RETURN d.doc_id AS id "
        f"ORDER BY d.updated_at LIMIT {max(1, min(int(limit), 500))}",
        {"o": owner} if owner else None) or []
    return [r["id"] for r in rows]
