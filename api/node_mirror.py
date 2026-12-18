# -*- coding: utf-8 -*-
from __future__ import annotations
import hashlib
import json
import os
import time
from array import array

from store import memwatch
from store.backend import search as store_search
from store.node_mirror_state import EXTRA_CHARS, extra_text, mirror_text as _mirror_text

SPEC = [
    ("Concept", "concept_id", "concept", "one_liner"),
    ("Record", "record_id", "record", "props"),
    ("Decision", "decision_id", "decision", "props"),
    ("Episode", "episode_id", "episode", "summary"),
    ("Entity", "entity_id", "entity", "props"),
]
TOKEN_COLS = {
    "Concept": ("c.one_liner", "''", "c.props"),
    "Record": ("''", "''", "c.props"),
    "Decision": ("''", "''", "c.props"),
    "Episode": ("''", "c.summary", "''"),
    "Entity": ("''", "''", "c.props"),
}

INSERT_BATCH = 256
VECTOR_BATCH = 8


def vec_id(owner: str, node_id: str) -> str:
    return f"{owner}#{node_id}"


def mirror_text(title: str, extra: str, kind: str = "") -> str:
    return _mirror_text(title, extra, kind)


def collect(store, owner: str | None = None, *,
            with_tokens: bool = False) -> tuple[list[dict], list[dict]]:
    out: list[dict] = []
    seen: dict[tuple[str, str], str] = {}
    collisions: list[dict] = []
    for label, pk, kind, extra_col in SPEC:
        proj = f"c.{extra_col} AS extra" if extra_col else "'' AS extra"
        tok = (", {} AS t_one, {} AS t_summ, {} AS t_props".format(*TOKEN_COLS[label])
               if with_tokens else "")
        where = "WHERE c.owner_id = $o " if owner else ""
        rows = store.run(
            f"MATCH (c:{label}) {where}"
            f"RETURN c.{pk} AS id, c.title AS title, c.owner_id AS owner, {proj}{tok}",
            {"o": owner} if owner else None) or []
        for r in rows:
            title = " ".join(str(r.get("title") or "").split())
            text = mirror_text(title, extra_text(kind, r.get("extra")), kind)
            if not text:
                continue
            key = (r.get("owner") or "", r["id"])
            if key in seen:
                collisions.append({"id": r["id"], "owner": key[0],
                                   "kept": seen[key], "dropped": kind})
                continue
            seen[key] = kind
            row = {"id": r["id"], "kind": kind, "owner": key[0], "title": title, "text": text}
            if with_tokens:
                row["ctext"] = token_text(title, r.get("t_summ"), r.get("t_one"), r.get("t_props"))
            out.append(row)
    return out, collisions


def token_text(title: str, summary, one_liner, props_json) -> str:
    from vinc_rag.colbert import token_text as _tt
    try:
        props = json.loads(props_json) if isinstance(props_json, str) and props_json else (props_json or {})
    except ValueError:
        props = {}
    return _tt(title, str(summary or ""), str(one_liner or ""), props if isinstance(props, dict) else {})


def colbert_state(store, owner: str | None = None) -> dict[str, tuple[str, str]]:
    where = "WHERE n.owner_id = $o " if owner else ""
    got = store.run(f"MATCH (n:NodeVec) {where}RETURN n.vec_id AS v, n.colbert_hash AS h, "
                    "n.colbert_books AS b", {"o": owner} if owner else None) or []
    return {g["v"]: (g.get("h") or "", g.get("b") or "") for g in got}


def colbert_hash(ctext: str) -> str:
    return hashlib.sha256(ctext.encode("utf-8")).hexdigest()


def colbert_todo(rows: list[dict], state: dict[str, tuple[str, str]], books: str) -> list[dict]:
    out = []
    for r in rows:
        vid = vec_id(r.get("owner") or "", r["id"])
        if vid in state and state[vid] != (colbert_hash(r.get("ctext") or ""), books):
            out.append(r)
    return out


def set_colbert(store, updates: list[dict], books: str) -> int:
    for i in range(0, len(updates), INSERT_BATCH):
        store.run("UNWIND $rows AS r MATCH (n:NodeVec) WHERE n.vec_id = r.vid "
                  "SET n.colbert = r.codes, n.colbert_books = $b, n.colbert_hash = r.hash",
                  {"rows": updates[i:i + INSERT_BATCH], "b": books})
    return len(updates)


def existing(store, owner: str | None = None) -> dict[str, tuple[str, str, str]]:
    where = "WHERE n.owner_id = $o " if owner else ""
    got = store.run(f"MATCH (n:NodeVec) {where}RETURN n.vec_id AS v, n.text AS t, "
                    "n.model AS m, n.encoder_runtime AS r", {"o": owner} if owner else None) or []
    return {g["v"]: (g.get("t") or "", g.get("m") or "", g.get("r") or "") for g in got}


def plan(rows: list[dict], have: dict, model: str,
         encoder_runtime: str) -> tuple[list[dict], list[str]]:
    want: set[str] = set()
    todo: list[dict] = []
    for r in rows:
        vid = vec_id(r.get("owner") or "", r["id"])
        want.add(vid)
        if have.get(vid) != (r["text"], model, encoder_runtime):
            todo.append(r)
    redo = {vec_id(r.get("owner") or "", r["id"]) for r in todo}
    return todo, [v for v in have if v not in want or v in redo]


def index_answers(store) -> bool:
    got = store.run("MATCH (n:NodeVec) RETURN n.embedding AS e LIMIT 1") or []
    try:
        return bool(got and got[0].get("e")
                    and store_search(store, "node_vector", got[0]["e"], 1))
    except RuntimeError as exc:
        if str(exc) in ("node_vector_extension_unavailable", "node_vector_query_failed"):
            return False
        raise


def replace(store, rows: list[dict], model: str, encoder_runtime: str = "",
            stale: list[str] | None = None) -> dict:
    owners = sorted({str(r.get("owner") or "") for r in rows})
    from store.embedded_backend import vector_write_owners
    touched = set(owners) | {str(v).split("#", 1)[0] for v in (stale or [])}
    with vector_write_owners(touched):
        return _replace(store, rows, model, encoder_runtime, stale, owners)


def _replace(store, rows, model, encoder_runtime, stale, owners):
    if stale is None:
        store.run("MATCH (n:NodeVec) WHERE n.owner_id IN $o DELETE n", {"o": owners})
    gone = stale or []
    for i in range(0, len(gone), INSERT_BATCH):
        store.run("MATCH (n:NodeVec) WHERE n.vec_id IN $v DELETE n",
                  {"v": gone[i:i + INSERT_BATCH]})
    for i in range(0, len(rows), VECTOR_BATCH):
        store.run(
            "UNWIND $rows AS r CREATE (:NodeVec {vec_id: r.vid, node_id: r.id, "
            "kind: r.kind, owner_id: r.owner, title: r.title, text: r.text, "
            "model: $m, embedding: r.emb, encoder_runtime: $runtime})",
            {"rows": [{"vid": vec_id(r.get("owner") or "", r["id"]), "id": r["id"],
                       "kind": r["kind"], "owner": r.get("owner") or "",
                       "title": r["title"], "text": r["text"], "emb": list(r["emb"])}
                      for r in rows[i:i + VECTOR_BATCH]],
             "m": model, "runtime": encoder_runtime})
    return {"kind": "node-mirror.replace", "rows": len(rows), "owners": owners,
            "model": model, "index_ok": index_answers(store)}


_MIRROR_BATCH = int(os.environ.get("VINC_NODE_MIRROR_BATCH", "32"))
_MIRROR_ENCODE_TIMEOUT = float(os.environ.get("VINC_NODE_MIRROR_ENCODE_TIMEOUT", "120"))
_MIRROR_REPLACE_TIMEOUT = float(os.environ.get("VINC_NODE_MIRROR_REPLACE_TIMEOUT", "600"))
_COLBERT_BATCH = int(os.environ.get("VINC_NODE_COLBERT_BATCH", "8"))
_COLBERT_FILL_MAX = int(os.environ.get("VINC_NODE_COLBERT_FILL_MAX", "3000"))


def rebuild(body, *, jobs, reader, store, lock, unavailable):
    from .encoder_client import _colbert
    parts = {"jobs": jobs, "reader": reader, "store": store, "lock": lock,
             "unavailable": unavailable}
    code, res = rebuild_dense(body, **parts)
    if code == 200 and _colbert() is not None:
        res = {**res, "colbert": rebuild_colbert(body, **parts)}
    return code, res


def rebuild_colbert(body, **parts) -> dict:
    with memwatch.phase("mirror.colbert") as note:
        res = _rebuild_colbert(body, **parts)
        note.update(rows=res.get("rows", 0), done=res.get("done", 0),
                    ok_fill=bool(res.get("executed")) and not res.get("error"))
    return res


def _rebuild_colbert(body, *, jobs, reader, store, lock, unavailable) -> dict:
    from .encoder_client import _colbert, _encode_call
    url = os.environ.get("VINC_EMBED_ENCODE", "").strip()
    cb = _colbert()
    if not url or cb is None:
        return {"executed": False, "error": "colbert not configured"}
    if not lock.acquire(blocking=False):
        return {"executed": False, "error": "미러 재구축이 이미 돌고 있다"}
    try:
        r = reader()
        if r is None:
            return {"executed": False, **unavailable()}
        try:
            owner = (body.get("owner") or "").strip() or None
            rows, _ = collect(r, owner, with_tokens=True)
            todo = colbert_todo(rows, colbert_state(r, owner), cb.id)
        finally:
            r.close()
        del rows
        left = max(0, len(todo) - _COLBERT_FILL_MAX) if _COLBERT_FILL_MAX > 0 else 0
        if left:
            todo = todo[:_COLBERT_FILL_MAX]
        t0, done = time.monotonic(), 0
        for i in range(0, len(todo), _COLBERT_BATCH):
            batch = todo[i:i + _COLBERT_BATCH]
            out = _encode_call(url, [b["ctext"] for b in batch], "passage",
                               _MIRROR_ENCODE_TIMEOUT, colbert=True)
            codes = out.get("colbert")
            if out.get("colbert_books") != cb.id or not isinstance(codes, list)                         or len(codes) != len(batch):
                return {"executed": done > 0, "rows": len(todo), "done": done, "left": left,
                        "error": out.get("colbert_error")
                        or f"encoder books {out.get('colbert_books')} != sidecar {cb.id}"}
            updates = [{"vid": vec_id(b.get("owner") or "", b["id"]), "codes": c,
                        "hash": colbert_hash(b["ctext"])} for b, c in zip(batch, codes)]
            jobs.run_sync("node-mirror.colbert",
                               lambda u=updates: {"set": set_colbert(store(), u, cb.id)},
                               timeout=_MIRROR_REPLACE_TIMEOUT)
            done += len(batch)
        return {"executed": True, "rows": len(todo), "done": done, "left": left, "books": cb.id,
                "encode_s": round(time.monotonic() - t0, 1)}
    finally:
        lock.release()


def rebuild_dense(body, **parts):
    with memwatch.phase("mirror.dense") as note:
        code, res = _rebuild_dense(body, **parts)
        note.update(http=code, rows=res.get("rows", 0), encoded=res.get("encoded", 0))
    return code, res


def _rebuild_dense(body, *, jobs, reader, store, lock, unavailable):
    from . import docstore
    from .encoder_client import (_ENCODER_BUILD, _ENCODER_RESPONSE_INSTANCE,
                                 _ENCODER_RESPONSE_RUNTIME, _ENCODER_RUNTIME, _encode_post)
    url = os.environ.get("VINC_EMBED_ENCODE", "").strip()
    if not url:
        return 503, {"executed": False,
                     "error": "VINC_EMBED_ENCODE 가 비어 있다 — 인코더 없이는 못 만든다"}
    if not lock.acquire(blocking=False):
        return 409, {"executed": False, "error": "미러 재구축이 이미 돌고 있다"}
    try:
        r = reader()
        if r is None:
            return 503, {"executed": False, **unavailable()}
        try:
            owner = (body.get("owner") or "").strip() or None
            rows, collisions = collect(r, owner)
            model = os.environ.get("VINC_EMBED_MODEL", "").strip()
            if not model:
                try:
                    model = str((docstore.embed_model_state(r) or {}).get("stored") or "")
                except Exception:
                    model = ""
            stale = None
            todo = rows
            if _ENCODER_RUNTIME and _ENCODER_BUILD and model:
                todo, stale = plan(rows, existing(r, owner),
                                               model, _ENCODER_RUNTIME)
            unchanged = stale is not None and not todo and not stale \
                and index_answers(r)
        finally:
            r.close()
        if not rows:
            return 200, {"kind": "node-mirror.rebuild", "executed": False, "rows": 0,
                         "note": "미러에 담을 노드가 0건이다"}
        if unchanged:
            return 200, {"kind": "node-mirror.rebuild", "executed": False,
                         "unchanged": True, "rows": len(rows), "encoded": 0,
                         "index_ok": True, "model": model}
        t0 = time.monotonic()
        mirror_runtime = ""
        mirror_instance = ""
        for i in range(0, len(todo), _MIRROR_BATCH):
            batch = todo[i:i + _MIRROR_BATCH]
            vecs = _encode_post(url, [b["text"] for b in batch], "passage",
                                _MIRROR_ENCODE_TIMEOUT)
            actual_runtime = _ENCODER_RESPONSE_RUNTIME.get()
            if mirror_runtime and actual_runtime != mirror_runtime:
                return 502, {"executed": False,
                             "error": "encoder runtime changed during mirror rebuild"}
            actual_instance = _ENCODER_RESPONSE_INSTANCE.get()
            if not _ENCODER_BUILD and (
                    not actual_instance or
                    (mirror_instance and actual_instance != mirror_instance)):
                return 502, {"executed": False,
                             "error": "encoder instance changed or unknown during mirror rebuild"}
            mirror_runtime = actual_runtime
            mirror_instance = actual_instance
            if len(vecs) != len(batch):
                return 502, {"executed": False, "error": (
                    f"인코더가 {len(batch)}건 중 {len(vecs)}건만 돌려줬다 "
                    f"(배치 {i // _MIRROR_BATCH + 1})")}
            for b, v in zip(batch, vecs):
                b["emb"] = array("f", v)
        encode_s = time.monotonic() - t0
        with memwatch.phase("mirror.replace", rows=len(todo)):
            res = jobs.run_sync(
                "node-mirror.replace",
                lambda: replace(store(), todo, model,
                                            mirror_runtime, stale=stale),
                timeout=_MIRROR_REPLACE_TIMEOUT)
    finally:
        lock.release()
    return 200, {"kind": "node-mirror.rebuild", "executed": True,
                 "rows": len(rows), "encoded": len(todo),
                 "removed": len(stale) if stale is not None else None,
                 "owners": sorted({str(b.get("owner") or "") for b in rows}),
                 "index_ok": res.get("index_ok"),
                 "id_collisions": collisions[:5],
                 "id_collision_count": len(collisions), "model": model,
                 "encode_s": round(encode_s, 1),
                 "swap_s": round(time.monotonic() - t0 - encode_s, 1),
                 "wall_s": round(time.monotonic() - t0, 1)}
