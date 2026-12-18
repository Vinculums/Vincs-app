# -*- coding: utf-8 -*-
from __future__ import annotations

import concurrent.futures
import os
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from store import bulk_csv
from store.embedded_backend import vector_write_owners

from . import node_mirror

_default_batch = 32
_default_threads = 4
_default_timeout = 120.0
_delete_chunk = 256


def _length_sorted_batches(texts: Sequence[str], batch_size: int) -> list[list[tuple[int, str]]]:
    step = max(1, int(batch_size))
    indexed = sorted(enumerate(texts), key=lambda pair: (len(pair[1]), pair[0]))
    return [indexed[i:i + step] for i in range(0, len(indexed), step)]


def _run_length_sorted(
    texts: Sequence[str],
    encode_batch: Callable[[list[str]], Sequence],
    *,
    batch_size: int = _default_batch,
    threads: int = 1,
) -> list:
    if not texts:
        return []
    batches = _length_sorted_batches(texts, batch_size)
    out: list = [None] * len(texts)

    def _work(batch: list[tuple[int, str]]) -> tuple[list[int], list]:
        idxs = [i for i, _ in batch]
        vals = list(encode_batch([t for _, t in batch]))
        if len(vals) != len(batch):
            raise RuntimeError(f"encoder returned {len(vals)} outputs for batch of {len(batch)}")
        return idxs, vals

    workers = max(1, int(threads))
    if workers == 1 or len(batches) <= 1:
        for batch in batches:
            idxs, vals = _work(batch)
            for idx, val in zip(idxs, vals):
                out[idx] = val
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for idxs, vals in pool.map(_work, batches):
                for idx, val in zip(idxs, vals):
                    out[idx] = val
    return out


class HttpBatchEncoder:
    def __init__(self, url: str, *, timeout: float = _default_timeout):
        self.url = url.strip()
        self.timeout = float(timeout)
        self.encoder_runtime = ""
        self.model = ""
        self.colbert_books = ""
        self._lock = threading.Lock()

    def _record_meta(self, out: dict) -> None:
        rt = str(out.get("encoder_runtime") or "")
        model = str(out.get("model") or "")
        with self._lock:
            if self.encoder_runtime and rt and rt != self.encoder_runtime:
                raise RuntimeError("encoder runtime changed during bulk mirror")
            if rt:
                self.encoder_runtime = rt
            if model and not self.model:
                self.model = model

    def encode_dense(self, texts: list[str]) -> list[list[float]]:
        from . import encoder_client
        out = encoder_client._encode_call(self.url, texts, "passage", self.timeout, colbert=False)
        self._record_meta(out)
        vecs = out.get("vectors") if "vectors" in out else out.get("embeddings")
        if not isinstance(vecs, list) or len(vecs) != len(texts):
            raise RuntimeError("remote encoder did not return matching dense vectors")
        return vecs

    def encode_colbert(self, texts: list[str]) -> list[str]:
        from . import encoder_client
        out = encoder_client._encode_call(self.url, texts, "passage", self.timeout, colbert=True)
        self._record_meta(out)
        codes = out.get("colbert")
        books = str(out.get("colbert_books") or "")
        if not isinstance(codes, list) or len(codes) != len(texts) or not books:
            raise RuntimeError(out.get("colbert_error") or "remote encoder did not return colbert codes")
        with self._lock:
            if self.colbert_books and self.colbert_books != books:
                raise RuntimeError(f"colbert books changed during bulk mirror: {self.colbert_books} != {books}")
            self.colbert_books = books
        return [str(c) for c in codes]


class ThreadLocalOnnxEncoder:
    def __init__(
        self,
        model: str,
        *,
        onnx_path: str | None = None,
        batch: int = _default_batch,
        encoder_factory: Callable[[], object] | None = None,
        colbert_factory: Callable[[], object] | None = None,
    ):
        self.model = model
        self.onnx_path = onnx_path
        self.batch = max(1, int(batch))
        self._encoder_factory = encoder_factory
        self._colbert_factory = colbert_factory
        self._tls = threading.local()
        self.colbert_books = ""
        self._lock = threading.Lock()

    def _get_enc(self):
        enc = getattr(self._tls, "enc", None)
        if enc is None:
            if self._encoder_factory is not None:
                enc = self._encoder_factory()
            else:
                from vinc_rag.embed.encoder import Encoder
                enc = Encoder(self.model, onnx_path=self.onnx_path, batch=self.batch)
            self._tls.enc = enc
        return enc

    def _get_cb(self):
        cb = getattr(self._tls, "cb", None)
        if cb is None:
            if self._colbert_factory is not None:
                cb = self._colbert_factory()
            else:
                from vinc_rag import colbert as cbm
                cb = cbm.from_env()
            if cb is None:
                raise RuntimeError("ColBERT linear/books not configured")
            self._tls.cb = cb
            with self._lock:
                if not self.colbert_books:
                    self.colbert_books = str(getattr(cb, "id", "") or "")
        return cb

    def encode_dense(self, texts: list[str]) -> list[list[float]]:
        enc = self._get_enc()
        return [list(v) for v in enc.encode(texts, kind="passage")]

    def encode_colbert(self, texts: list[str]) -> list[str]:
        from vinc_rag import colbert as cbm
        enc = self._get_enc()
        cb = self._get_cb()
        hiddens = enc.hidden(texts, kind="passage")
        return [str(cbm.pack_codes(cb.encode_codes(cb.project(h)))) for h in hiddens]


def _delete_stale_nodevecs(store, owners: list[str], stale: list[str] | None) -> None:
    if stale is None:
        if owners:
            store.run("MATCH (n:NodeVec) WHERE n.owner_id IN $o DELETE n", {"o": owners})
        return
    for i in range(0, len(stale), _delete_chunk):
        store.run("MATCH (n:NodeVec) WHERE n.vec_id IN $v DELETE n", {"v": stale[i:i + _delete_chunk]})


def bulk_replace_nodevecs(
    store,
    rows: list[dict],
    *,
    model: str,
    encoder_runtime: str = "",
    colbert_books: str = "",
    stale: list[str] | None = None,
    tmp_dir: Path | None = None,
) -> dict:
    owners = sorted({str(r.get("owner") or "") for r in rows})
    touched = set(owners) | {str(v).split("#", 1)[0] for v in (stale or [])}
    if not bulk_csv.supports_bulk_csv(store):
        res = node_mirror.replace(store, rows, model, encoder_runtime, stale=stale)
        cb_updates = [
            {
                "vid": node_mirror.vec_id(r.get("owner") or "", r["id"]),
                "codes": r["colbert"],
                "hash": r.get("colbert_hash") or node_mirror.colbert_hash(r.get("ctext") or ""),
            }
            for r in rows
            if r.get("colbert")
        ]
        if cb_updates and colbert_books:
            node_mirror.set_colbert(store, cb_updates, colbert_books)
        return {**res, "bulk_csv": False, "colbert_rows": len(cb_updates) if colbert_books else 0}

    nv_rows: list[dict] = []
    cb_count = 0
    for r in rows:
        own = str(r.get("owner") or "")
        nid = str(r["id"])
        cb_code = str(r.get("colbert") or "")
        cb_hash = str(r.get("colbert_hash") or "")
        cb_book = colbert_books if cb_code else ""
        if cb_code:
            cb_count += 1
        nv_rows.append({
            "vec_id": node_mirror.vec_id(own, nid),
            "node_id": nid,
            "kind": str(r["kind"]),
            "owner_id": own,
            "title": str(r.get("title") or ""),
            "text": str(r.get("text") or ""),
            "model": str(model),
            "embedding": r["emb"],
            "encoder_runtime": str(encoder_runtime),
            "colbert": cb_code,
            "colbert_books": cb_book,
            "colbert_hash": cb_hash,
        })

    with vector_write_owners(touched):
        _delete_stale_nodevecs(store, owners, stale)
        if nv_rows:
            bulk_csv.copy_nodes(store, "NodeVec", nv_rows, pk_col="vec_id", tmp_dir=tmp_dir)

    return {
        "kind": "node-mirror.bulk-replace",
        "bulk_csv": True,
        "rows": len(nv_rows),
        "colbert_rows": cb_count,
        "owners": owners,
        "model": model,
        "books": colbert_books,
        "index_ok": node_mirror.index_answers(store),
    }


def bulk_fill_mirror(
    store,
    *,
    owner: str | None = None,
    model: str | None = None,
    onnx_path: str | None = None,
    encode_url: str | None = None,
    encode_dense: Callable[[list[str]], Sequence] | None = None,
    encode_colbert: Callable[[list[str]], Sequence[str]] | None = None,
    colbert_books: str = "",
    encoder_runtime: str = "",
    include_colbert: bool = True,
    batch_size: int = _default_batch,
    threads: int = _default_threads,
    timeout: float = _default_timeout,
    tmp_dir: Path | None = None,
) -> dict:
    t0 = time.monotonic()
    rows, collisions = node_mirror.collect(store, owner, with_tokens=include_colbert)
    if not rows:
        return {
            "kind": "node-mirror.bulk-fill",
            "executed": False,
            "rows": 0,
            "colbert_rows": 0,
            "collisions": len(collisions),
            "index_ok": False,
            "wall_s": round(time.monotonic() - t0, 3),
        }

    eff_url = (encode_url if encode_url is not None else os.environ.get("VINC_EMBED_ENCODE", "")).strip()
    eff_model = (model or os.environ.get("VINC_EMBED_MODEL", "")).strip()
    eff_runtime = encoder_runtime
    eff_books = colbert_books
    backend_kind = "custom"
    http_enc: HttpBatchEncoder | None = None
    onnx_enc: ThreadLocalOnnxEncoder | None = None

    if encode_dense is None:
        if eff_url:
            http_enc = HttpBatchEncoder(eff_url, timeout=timeout)
            encode_dense = http_enc.encode_dense
            if include_colbert and encode_colbert is None:
                encode_colbert = http_enc.encode_colbert
            backend_kind = "http"
        else:
            if not eff_model:
                raise ValueError("bulk_fill_mirror requires model or VINC_EMBED_ENCODE / encode_dense")
            onnx_enc = ThreadLocalOnnxEncoder(eff_model, onnx_path=onnx_path, batch=batch_size)
            encode_dense = onnx_enc.encode_dense
            if include_colbert and encode_colbert is None:
                encode_colbert = onnx_enc.encode_colbert
            backend_kind = "onnx_threaded"
            if not eff_runtime:
                from store.encoder_runtime import fingerprint
                eff_runtime = fingerprint()

    eff_threads = 1 if backend_kind == "http" else max(1, int(threads))
    dense_t0 = time.monotonic()
    vecs = _run_length_sorted(
        [r["text"] for r in rows],
        encode_dense,
        batch_size=batch_size,
        threads=eff_threads,
    )
    for r, v in zip(rows, vecs):
        r["emb"] = list(v)
    dense_s = time.monotonic() - dense_t0

    colbert_s = 0.0
    if include_colbert and encode_colbert is not None:
        cb_t0 = time.monotonic()
        ctexts = [r.get("ctext") or "" for r in rows]
        codes = _run_length_sorted(
            ctexts,
            encode_colbert,
            batch_size=batch_size,
            threads=eff_threads,
        )
        for r, ctext, code in zip(rows, ctexts, codes):
            r["colbert"] = str(code)
            r["colbert_hash"] = node_mirror.colbert_hash(ctext)
        colbert_s = time.monotonic() - cb_t0

    if http_enc is not None:
        if not eff_runtime:
            eff_runtime = http_enc.encoder_runtime
        if not eff_model:
            eff_model = http_enc.model
        if not eff_books:
            eff_books = http_enc.colbert_books
    elif onnx_enc is not None and not eff_books:
        eff_books = onnx_enc.colbert_books

    swap_t0 = time.monotonic()
    rep = bulk_replace_nodevecs(
        store,
        rows,
        model=eff_model,
        encoder_runtime=eff_runtime,
        colbert_books=eff_books,
        stale=None,
        tmp_dir=tmp_dir,
    )
    swap_s = time.monotonic() - swap_t0

    return {
        "kind": "node-mirror.bulk-fill",
        "executed": True,
        "backend": backend_kind,
        "bulk_csv": rep.get("bulk_csv", False),
        "rows": rep["rows"],
        "colbert_rows": rep["colbert_rows"],
        "collisions": len(collisions),
        "model": eff_model,
        "books": eff_books,
        "batch_size": max(1, int(batch_size)),
        "threads": eff_threads,
        "index_ok": rep.get("index_ok"),
        "dense_s": round(dense_s, 3),
        "colbert_s": round(colbert_s, 3),
        "swap_s": round(swap_s, 3),
        "wall_s": round(time.monotonic() - t0, 3),
    }
