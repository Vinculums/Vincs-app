# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import json
import os
import sys
import threading
import time
import urllib.request

from store import request_timing
from store.encoder_runtime import fingerprint as encoder_fingerprint

from . import docstore

_QVEC_TIMEOUT = float(os.environ.get("VINC_EMBED_ENCODE_TIMEOUT", "1.5"))
_QVEC_COLD_TIMEOUT = float(os.environ.get("VINC_EMBED_ENCODE_COLD_TIMEOUT", "30"))
_QVEC_WARM_WINDOW = float(os.environ.get("VINC_EMBED_ENCODE_WARM_WINDOW", "300"))
_QVEC_COLD_COOLDOWN = float(os.environ.get("VINC_EMBED_ENCODE_COLD_COOLDOWN", "120"))


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, TimeoutError) or isinstance(
        getattr(exc, "reason", None), TimeoutError)


def _colbert_rescore_on() -> bool:
    from vinc_rag.colbert import rescore_on
    return rescore_on()


def _colbert():
    from vinc_rag.colbert import cached
    return cached()


_ENCODER_RESPONSE_RUNTIME = contextvars.ContextVar("encoder_response_runtime", default="")
_ENCODER_RESPONSE_COLBERT = contextvars.ContextVar("encoder_response_colbert", default="")
_ENCODER_RESPONSE_INSTANCE = contextvars.ContextVar("encoder_response_instance", default="")
_ENCODER_RESPONSE_MODEL = contextvars.ContextVar("encoder_response_model", default="")


_ENCODER_RUNTIME = encoder_fingerprint()
_ENCODER_BUILD = os.environ.get("VINC_ENCODER_BUILD", "").strip()
_ENCODER_BUILD_REQUIRED = os.environ.get("VINC_ENCODER_BUILD_REQUIRED") == "on"


def _encode_post(url: str, texts: list[str], kind: str, timeout: float) -> list:
    return _encode_call(url, texts, kind, timeout).get("vectors") or []


def _encode_call(url: str, texts: list[str], kind: str, timeout: float, *,
                 colbert: bool = False) -> dict:
    payload = {"texts": list(texts), "kind": kind}
    if colbert:
        payload["colbert"] = True
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    tok = os.environ.get("VINC_EMBED_ENCODE_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url.rstrip("/") + "/encode", data=body,
                                 headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        out = json.load(resp) or {}
    actual_runtime = out.get("encoder_runtime")
    if (not actual_runtime or
            (_ENCODER_RUNTIME and actual_runtime != _ENCODER_RUNTIME) or
            (_ENCODER_BUILD_REQUIRED and not _ENCODER_RUNTIME)):
        raise RuntimeError(
            f"remote encoder runtime differs from hub: "
            f"remote={actual_runtime or 'unknown'}; hub={_ENCODER_RUNTIME}")
    actual_build = out.get("encoder_build")
    if (_ENCODER_BUILD_REQUIRED or _ENCODER_BUILD or actual_build) and (
            not _ENCODER_BUILD or actual_build != _ENCODER_BUILD):
        raise RuntimeError(
            f"remote encoder build differs from hub: "
            f"remote={actual_build or 'unknown'}; hub={_ENCODER_BUILD or 'unknown'}")
    _ENCODER_RESPONSE_RUNTIME.set(actual_runtime)
    _ENCODER_RESPONSE_INSTANCE.set(str(out.get("encoder_instance") or ""))
    _ENCODER_RESPONSE_MODEL.set(str(out.get("model") or ""))
    return out


class EncoderClient:

    def __init__(self, reader):
        self._reader = reader
        self._mig_note = ""
        self._mig_at = 0.0
        self._mig_pending = 0
        self._mig_stored = ""
        self._qvec_ok = float("-inf")
        self._qvec_cold_until = 0.0
        self._qvec_cold_busy = False
        self._qvec_lock = threading.Lock()

    @property
    def migration_pending(self) -> int:
        return self._mig_pending

    def embed_migrating(self) -> str:
        now = time.time()
        if now - self._mig_at < 30.0:
            return self._mig_note
        note, pending, stored = "", 0, ""
        try:
            r = self._reader()
            if r is None:
                self._mig_stored = ""
                self._mig_pending = 0
                return "embed_state_unavailable: store reader unavailable: full-text results only"
            try:
                st = docstore.embed_model_state(r)
            finally:
                r.close()
            if st.get("error"):
                self._mig_stored = ""
                self._mig_pending = 0
                return f"embed_state_unavailable: {st['error']}: full-text results only"
            stored = str(st.get("stored") or "")
            if st.get("migrating"):
                note = (f"embedding migration in progress "
                        f"({st['pending']} docs pending) — FTS only")
                pending = int(st.get("pending") or 0)
        except Exception as exc:
            self._mig_stored = ""
            self._mig_pending = 0
            return (f"embed_state_unavailable: {type(exc).__name__}: {exc}: "
                    "full-text results only")
        self._mig_note, self._mig_pending, self._mig_stored = note, pending, stored
        self._mig_at = now
        return note

    @request_timing.timed("embed")
    def query_embedding(self, text: str):
        _ENCODER_RESPONSE_COLBERT.set("")
        _ENCODER_RESPONSE_RUNTIME.set("")
        _ENCODER_RESPONSE_MODEL.set("")
        url = os.environ.get("VINC_EMBED_ENCODE", "").strip()
        if not url or not text:
            return None, ""
        mig = self.embed_migrating()
        if mig:
            return None, mig
        try:
            return self.encode_query(url, text, _QVEC_TIMEOUT)
        except Exception as exc:
            if not (_is_timeout(exc) and self.claim_cold_retry()):
                return None, f"{type(exc).__name__}: {str(exc)[:120]}"
        t0 = time.monotonic()
        try:
            out = self.encode_query(url, text, _QVEC_COLD_TIMEOUT)
            print(f"vinc: 질의 임베딩 콜드 재시도 성공 — "
                  f"{time.monotonic() - t0:.1f}s 기다렸다", file=sys.stderr, flush=True)
            return out
        except Exception as exc:
            with self._qvec_lock:
                self._qvec_cold_until = time.monotonic() + _QVEC_COLD_COOLDOWN
            return None, f"{type(exc).__name__}: {str(exc)[:120]}"
        finally:
            with self._qvec_lock:
                self._qvec_cold_busy = False

    def encode_query(self, url: str, text: str, timeout: float):
        _ENCODER_RESPONSE_COLBERT.set("")
        cb = _colbert() if _colbert_rescore_on() else None
        if cb is not None:
            out = _encode_call(url, [text], "query", timeout, colbert=True)
            vecs = out.get("vectors") or []
            toks = out.get("colbert") or []
            if out.get("colbert_books") == cb.id and len(toks) == 1:
                _ENCODER_RESPONSE_COLBERT.set(toks[0])
        else:
            vecs = _encode_post(url, [text], "query", timeout)
        self._qvec_ok = time.monotonic()
        got, stored = _ENCODER_RESPONSE_MODEL.get(), self._mig_stored
        if got and stored and got != stored:
            return None, (f"query encoder model {got} differs from the stored vectors' "
                          f"model {stored}: full-text results only")
        return (list(vecs[0]), "") if vecs else (None, "encode returned no vector")

    def claim_cold_retry(self) -> bool:
        now = time.monotonic()
        with self._qvec_lock:
            if self._qvec_cold_busy or now < self._qvec_cold_until:
                return False
            if now - self._qvec_ok < _QVEC_WARM_WINDOW:
                return False
            self._qvec_cold_busy = True
            return True
