#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import ctypes
import gc
import json
import os
import secrets
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8", errors="backslashreplace")
        except Exception:
            pass

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from store.encoder_runtime import fingerprint as _encoder_fingerprint  # noqa: E402
from store import envflag  # noqa: E402
from store.envflag import truthy  # noqa: E402
ENCODER_RUNTIME = _encoder_fingerprint()
ENCODER_BUILD = os.environ.get("VINC_ENCODER_BUILD", "").strip()
ENCODER_BUILD_REQUIRED = os.environ.get("VINC_ENCODER_BUILD_REQUIRED") == "on"

SIDECAR = os.environ.get("VINC_SIDECAR", "http://127.0.0.1:8787").rstrip("/")
TOKEN = (os.environ.get("VINC_SIDECAR_TOKEN")
         or os.environ.get("VINC_TOKEN") or os.environ.get("TOKEN") or "")
MODEL = os.environ.get("VINC_EMBED_MODEL", "intfloat/multilingual-e5-base")
DOC_BATCH = int(os.environ.get("VINC_EMBED_DOC_BATCH", "16"))
CACHE = os.environ.get("VINC_EMBED_CACHE", "/data/embed-model")
MAX_TOKENS = int(os.environ.get("VINC_EMBED_MAX_TOKENS", "512"))
MAX_CONTENT = int(os.environ.get("VINC_EMBED_CONTENT_TOKENS", "500"))
EMBED_BATCH = max(1, int(os.environ.get("VINC_EMBED_BATCH", "1")))
MAX_CHARS = max(1, int(os.environ.get("VINC_EMBED_MAX_CHARS", "32768")))
QUERY_CONCURRENCY = max(1, int(os.environ.get("VINC_EMBED_QUERY_CONCURRENCY", "4")))
QUERY_PREFIX = os.environ.get(
    "VINC_EMBED_QUERY_PREFIX",
    "Represent this sentence for searching relevant passages: ")

REMOTE_ENCODE = os.environ.get("VINC_EMBED_REMOTE", "").strip().rstrip("/")
ENCODE_TOKEN = os.environ.get("VINC_EMBED_ENCODE_TOKEN", "").strip()
ENCODE_BIND = os.environ.get("VINC_EMBED_BIND", "127.0.0.1").strip() or "127.0.0.1"
REMOTE_TIMEOUT = float(os.environ.get("VINC_EMBED_REMOTE_TIMEOUT", "120"))
REMOTE_BATCH = max(1, int(os.environ.get("VINC_EMBED_REMOTE_BATCH", "16")))
QUARANTINE_AFTER = max(1, int(os.environ.get("VINC_EMBED_QUARANTINE_AFTER", "3")))
QUARANTINE_S = float(os.environ.get("VINC_EMBED_QUARANTINE_S", "21600"))
IDLE_UNLOAD_S = max(0.0, float(os.environ.get("VINC_EMBED_IDLE_UNLOAD_S", "0") or "0"))
AFTER_SNAPSHOT_POLL_S = 15.0


def _malloc_trim() -> None:
    if sys.platform != "linux":
        return
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


def _apply_paused() -> bool:
    return truthy(os.environ.get("VINC_EMBED_APPLY_PAUSED"))


def _call(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        SIDECAR + path, data=data,
        method="POST" if body is not None else "GET",
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.load(resp)


def _sidecar_health() -> dict:
    return _call("/health?live=1")


def _after_snapshot_cap() -> float:
    raw = (os.environ.get("VINC_EMBED_AFTER_SNAPSHOT_S") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else 900.0
    except ValueError:
        return 900.0


def snapshot_gate(body) -> str | None:
    if not isinstance(body, dict):
        return None
    snap = body.get("snapshot")
    if not isinstance(snap, dict):
        return "no-snapshot"
    if snap.get("state") == "off":
        return "off"
    if snap.get("age_s") is not None:
        return "snapshot"
    return None


def wait_first_snapshot(cap_s: float, *, health=None, sleep=None, clock=time.monotonic,
                        poll_s: float | None = None) -> tuple[str, float]:
    if cap_s <= 0:
        return "disabled", 0.0
    health = health or _sidecar_health
    sleep = sleep or time.sleep
    poll_s = AFTER_SNAPSHOT_POLL_S if poll_s is None else poll_s
    t0 = clock()
    while True:
        try:
            body = health()
        except Exception:
            body = None
        why = snapshot_gate(body)
        waited = clock() - t0
        if why:
            return why, waited
        publishing = (isinstance(body, dict) and isinstance(body.get("snapshot"), dict)
                      and body["snapshot"].get("state") == "publishing")
        if waited >= cap_s and not (publishing and waited < 2 * cap_s):
            return "cap", waited
        sleep(poll_s)


def _mb(path: str) -> int:
    try:
        return os.path.getsize(path) >> 20
    except Exception:
        return 0


_LOG_REQUESTS = False


def _text_stats(texts: list[str]) -> str:
    lens = [len(t) for t in texts] or [0]
    return f"n={len(texts)} max_chars={max(lens)} total_chars={sum(lens)}"


def _rss_mb() -> int:
    try:
        with open("/proc/self/status", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 0


def _is_e5(model: str = "") -> bool:
    return "e5" in (model or MODEL).lower()


def _split_for_embed(text: str) -> list[str]:
    if not text:
        return [text]
    try:
        from store.chunking import chunk_doc
    except Exception:
        return [text]
    if _SPLIT.tok is None and not _SPLIT.tried:
        with _SPLIT.lock:
            if _SPLIT.tok is None and not _SPLIT.tried:
                _SPLIT.tried = True
                baked = os.environ.get("VINC_EMBED_MODEL_PATH", "").strip()
                if baked:
                    path = os.path.join(os.path.dirname(baked), "tokenizer.json")
                    try:
                        from tokenizers import Tokenizer
                        counter = Tokenizer.from_file(path)
                        _bind_split_tokenizer(counter, path)
                        print(f"[embed] split tokenizer {path} rss={_rss_mb()}MB", flush=True)
                    except Exception as exc:
                        print(f"[embed] 조각내기 토크나이저를 못 올렸다({type(exc).__name__}: "
                              f"{exc}). 추정기로 자르므로 코드·해시 조각은 512 를 넘길 수 있다",
                              file=sys.stderr, flush=True)
    parts = chunk_doc(text, max_tokens=MAX_CONTENT, count=_SPLIT.tok)
    return [p["text"] for p in parts] or [text]


class _SplitState:
    tok = None
    tried = False
    raw = None
    path: str | None = None
    lock = threading.Lock()
    tok_lock = threading.Lock()


_SPLIT = _SplitState()


def _bind_split_tokenizer(tok, path: str) -> None:
    def _count(s: str) -> int:
        with _SPLIT.tok_lock:
            if hasattr(tok, "no_truncation"):
                tok.no_truncation()
            try:
                return len(tok.encode(s).ids)
            finally:
                if hasattr(tok, "enable_truncation"):
                    tok.enable_truncation(MAX_TOKENS)
    _SPLIT.raw = tok
    _SPLIT.path = path
    _SPLIT.tok = _count
    _SPLIT.tried = True


def _clear_split_tokenizer() -> None:
    with _SPLIT.lock:
        _SPLIT.raw = None
        _SPLIT.path = None
        _SPLIT.tok = None
        _SPLIT.tried = False


def _pool(hidden, mask, np):
    if not _is_e5():
        return hidden[:, 0]
    m = mask[..., None].astype(hidden.dtype)
    return (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)


_ARTIFACT_NAMES = {
    "intfloat/multilingual-e5-base": "e5-int8-rr.onnx",
}


def _no_artifact_msg(model: str, want: str, cache: str, exc: BaseException) -> str:
    return (f"[embed] {model} 의 int8-rr 아티팩트({want})를 얻지 못했다: "
            f"{type(exc).__name__}: {exc}\n"
            f"  · 이미지에 굽기: Dockerfile.hub 의 VINC_EMBED_MODEL/VINC_EMBED_MODEL_PATH\n"
            f"  · 미리 굽기: python scripts/quantize_e5.py --model {model} "
            f"--out {os.path.join(cache, want)}\n"
            f"  · 의도적으로 fp32 로 갈 때만: VINC_EMBED_QUANTIZE=off "
            f"(허브 형상에서는 OOM 이다)")


def quantize_on() -> bool:
    return envflag.strict("VINC_EMBED_QUANTIZE", True)


def artifact_name(model: str) -> str:
    if not quantize_on():
        return f"{model.split('/')[-1].lower()}-fp32.onnx"
    return _ARTIFACT_NAMES.get(model) or f"{model.split('/')[-1].lower()}-int8-rr.onnx"


def _resolve_model(model: str, cache: str) -> str:
    want = artifact_name(model)
    baked = os.environ.get("VINC_EMBED_MODEL_PATH", "").strip()
    if baked:
        if os.path.basename(baked) != want:
            raise RuntimeError(
                f"VINC_EMBED_MODEL_PATH={baked} 는 다른 모델의 아티팩트다 — "
                f"VINC_EMBED_MODEL={model} 에는 {want} 가 필요하다. 이미지를 그 모델로 "
                f"다시 굽거나(Dockerfile.hub · bake_embed_model.py) 경로를 맞출 것")
        if os.path.exists(baked):
            return baked

    from huggingface_hub import hf_hub_download
    if not quantize_on():
        print(f"[embed] VINC_EMBED_QUANTIZE=off — fp32 로 진행({model}). "
              "허브 형상(1024MiB)에서는 OOM 이다", file=sys.stderr, flush=True)
        return hf_hub_download(model, "onnx/model.onnx", cache_dir=cache)

    made = os.path.join(cache, want)
    if os.path.exists(made):
        return made
    fp32 = hf_hub_download(model, "onnx/model.onnx", cache_dir=cache)
    try:
        from onnxruntime.quantization import QuantType, quantize_dynamic
    except Exception as exc:
        raise RuntimeError(_no_artifact_msg(model, want, cache, exc)) from exc
    tmp = made + ".part"
    print("[embed] int8 양자화(reduce_range=True) 중 — 메모리 1.5GB+ 필요", flush=True)
    try:
        quantize_dynamic(fp32, tmp, weight_type=QuantType.QInt8, per_channel=True,
                         reduce_range=True, extra_options={"MatMulConstBOnly": True})
    except (MemoryError, Exception) as exc:     # noqa: B014 — MemoryError 를 눈에 띄게
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise RuntimeError(_no_artifact_msg(model, want, cache, exc)) from exc
    os.replace(tmp, made)
    try:
        os.remove(fp32)
    except Exception:
        pass
    print(f"[embed] 양자화 완료 → {made}", flush=True)
    return made


class _Embedder:
    def __init__(self, *, prepare_split: bool = True,
                 idle_unload_s: float | None = None, clock=time.monotonic) -> None:
        self._prepare_split = prepare_split
        self._sess = None
        self._tok = None
        self._names: list[str] = []
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._query_slots = threading.BoundedSemaphore(QUERY_CONCURRENCY)
        self._inflight = 0
        self._clock = clock
        self._last_used = 0.0
        self._idle_unload_s = IDLE_UNLOAD_S if idle_unload_s is None else max(0.0, float(idle_unload_s))
        self._reaper_stop = threading.Event()
        self._reaper: threading.Thread | None = None

    def _start_reaper(self) -> None:
        if self._idle_unload_s <= 0:
            return
        if self._reaper is not None and self._reaper.is_alive():
            return
        self._reaper_stop.clear()
        interval = min(30.0, max(0.05, self._idle_unload_s / 2.0))

        def _loop() -> None:
            while not self._reaper_stop.wait(interval):
                if self.unload_if_idle():
                    return
                with self._state_lock:
                    if self._sess is None:
                        return

        t = threading.Thread(target=_loop, daemon=True, name="vinc-embed-idle")
        self._reaper = t
        t.start()

    def unload_if_idle(self) -> bool:
        if self._idle_unload_s <= 0:
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            with self._state_lock:
                if self._sess is None or self._inflight > 0:
                    return False
                idle_for = self._clock() - self._last_used
                if idle_for < self._idle_unload_s:
                    return False
                self._sess = None
                self._tok = None
                self._names = []
            _clear_split_tokenizer()
            gc.collect()
            _malloc_trim()
            print(f"[embed] unloaded idle model after {idle_for:.1f}s rss={_rss_mb()}MB", flush=True)
            return True
        finally:
            self._lock.release()

    def close(self) -> None:
        self._reaper_stop.set()
        reaper = self._reaper
        if reaper is not None and reaper.is_alive() and reaper is not threading.current_thread():
            reaper.join(2.0)

    def _load(self) -> None:
        if self._sess is not None:
            return
        import numpy as np  # noqa: F401  (여기서 실패하면 아래 except 가 사유를 싣는다)
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        os.makedirs(CACHE, exist_ok=True)
        onnx_path = _resolve_model(MODEL, CACHE)
        baked_tok = os.path.join(os.path.dirname(onnx_path), "tokenizer.json")
        tok_path = (baked_tok if os.path.exists(baked_tok)
                    else hf_hub_download(MODEL, "tokenizer.json", cache_dir=CACHE))

        with _SPLIT.lock:
            tok = _SPLIT.raw if (_SPLIT.raw is not None and _SPLIT.path == tok_path) else None
            if tok is None:
                print(f"[embed] loading tokenizer … {tok_path} ({_mb(tok_path)}MB) "
                      f"rss={_rss_mb()}MB", flush=True)
                tok = Tokenizer.from_file(tok_path)
            with _SPLIT.tok_lock:
                tok.enable_truncation(MAX_TOKENS)
                pad = tok.token_to_id("<pad>")
                if pad is None:
                    pad = tok.token_to_id("[PAD]")
                if pad is None:
                    tok.enable_padding()
                else:
                    tok.enable_padding(pad_id=pad, pad_token=tok.id_to_token(pad))
            if self._prepare_split and _SPLIT.tok is None:
                _bind_split_tokenizer(tok, tok_path)
        self._tok = tok
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = int(os.environ.get("VINC_EMBED_THREADS", "1") or "1")
        opts.inter_op_num_threads = 1
        opts.enable_cpu_mem_arena = False
        opts.enable_mem_pattern = False
        print(f"[embed] loading onnx session … {onnx_path} ({_mb(onnx_path)}MB) "
              f"rss={_rss_mb()}MB", flush=True)
        providers = [p.strip() for p in os.environ.get(
            "VINC_EMBED_PROVIDERS", "CPUExecutionProvider").split(",") if p.strip()]
        if "CUDAExecutionProvider" in providers and hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        sess = ort.InferenceSession(onnx_path, sess_options=opts, providers=providers)
        names = [i.name for i in sess.get_inputs()]
        with self._state_lock:
            self._sess = sess
            self._names = names
            self._last_used = self._clock()
        self._start_reaper()
        print(f"[embed] model ready ({MODEL}, onnx, cache={CACHE}, "
              f"providers={getattr(self._sess, 'get_providers', lambda: providers)()}, rss={_rss_mb()}MB)", flush=True)

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), EMBED_BATCH):
            out.extend(self._encode_batch(texts[i:i + EMBED_BATCH], query=query))
        return out

    def encode_with_hidden(self, texts: list[str], *, query: bool = False):
        vecs: list[list[float]] = []
        hiddens: list = []
        for t in texts:
            hidden, mask = self._forward([t], query=query)
            vecs.extend(self._pooled(hidden, mask))
            hiddens.append(hidden[0, :int(mask[0].sum())])
        return vecs, hiddens

    def _encode_batch(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        return self._pooled(*self._forward(texts, query=query))

    def _forward(self, texts: list[str], *, query: bool = False):
        if query:
            with self._state_lock:
                fast = self._sess is not None
                if fast:
                    self._inflight += 1
                    self._last_used = self._clock()
            if fast:
                try:
                    with self._query_slots:
                        return self._run(texts)
                finally:
                    with self._state_lock:
                        self._inflight -= 1
                        self._last_used = self._clock()
        with self._lock:
            self._load()
            with self._state_lock:
                self._last_used = self._clock()
            try:
                return self._run(texts)
            finally:
                with self._state_lock:
                    self._last_used = self._clock()

    @staticmethod
    def _pooled(hidden, mask) -> list[list[float]]:
        import numpy as np
        pooled = _pool(hidden, mask, np)
        norm = np.linalg.norm(pooled, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return (pooled / norm).astype(float).tolist()

    def _run(self, texts: list[str]):
        with _SPLIT.tok_lock:
            if hasattr(self._tok, "enable_truncation"):
                self._tok.enable_truncation(MAX_TOKENS)
            enc = self._tok.encode_batch([t[:MAX_CHARS] for t in texts])
        import numpy as np
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {
            "input_ids": np.array([e.ids for e in enc], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64),
        }
        feed = {k: v for k, v in feed.items() if k in self._names}
        return self._sess.run(None, feed)[0], mask


class _RemoteEncoder:
    def __init__(self, url: str) -> None:
        self._url = url.rstrip("/") + "/encode"
        self.runtime = ""
        self.instance = ""

    def encode(self, texts: list[str]) -> list[list[float]]:
        self.runtime = ""
        self.instance = ""
        out: list[list[float]] = []
        for i in range(0, len(texts), REMOTE_BATCH):
            out.extend(self._encode_once(texts[i:i + REMOTE_BATCH]))
        return out

    def _encode_once(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        body = json.dumps({"texts": texts, "raw": True}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if ENCODE_TOKEN:
            headers["Authorization"] = f"Bearer {ENCODE_TOKEN}"
        req = urllib.request.Request(self._url, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=REMOTE_TIMEOUT) as resp:
            out = json.load(resp) or {}
        actual_runtime = out.get("encoder_runtime")
        if (not actual_runtime or
                (ENCODER_RUNTIME and actual_runtime != ENCODER_RUNTIME) or
                (ENCODER_BUILD_REQUIRED and not ENCODER_RUNTIME) or
                (self.runtime and actual_runtime != self.runtime)):
            raise RuntimeError(
                f"remote encoder runtime differs from this writer: "
                f"remote={actual_runtime or 'unknown'}; local={ENCODER_RUNTIME}")
        actual_build = out.get("encoder_build")
        if (ENCODER_BUILD_REQUIRED or ENCODER_BUILD or actual_build) and (
                not ENCODER_BUILD or actual_build != ENCODER_BUILD):
            raise RuntimeError(
                f"remote encoder build differs from this writer: "
                f"remote={actual_build or 'unknown'}; local={ENCODER_BUILD or 'unknown'}")
        self.runtime = actual_runtime
        actual_instance = str(out.get("encoder_instance") or "")
        if not ENCODER_BUILD and (
                not actual_instance or
                (self.instance and actual_instance != self.instance)):
            raise RuntimeError("remote encoder instance changed or unknown")
        self.instance = actual_instance
        vecs = out.get("vectors")
        if not isinstance(vecs, list) or len(vecs) != len(texts):
            raise RuntimeError(
                f"encode 응답이 입력과 어긋난다: 입력 {len(texts)} · 응답 "
                f"{len(vecs) if isinstance(vecs, list) else type(vecs).__name__}"
                + (f" · error={out.get('error')}" if out.get("error") else ""))
        return vecs


class _EncodeServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args):
        self._drained = threading.Condition()
        self._active = 0
        super().__init__(*args)

    def process_request(self, request, client_address):
        with self._drained:
            self._active += 1
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_finished()
            raise

    def _request_finished(self):
        with self._drained:
            self._active -= 1
            self._drained.notify_all()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_finished()


class _EncodeService:
    def __init__(self, server: _EncodeServer, thread: threading.Thread):
        self.server = server
        self.thread = thread
        self.port = server.server_address[1]

    def close(self, timeout: float = 25.0) -> bool:
        deadline = time.monotonic() + timeout
        closer = threading.Thread(target=self.server.shutdown, daemon=True,
                                  name="vinc-embed-shutdown")
        closer.start()
        closer.join(max(0.0, deadline - time.monotonic()))
        self.thread.join(max(0.0, deadline - time.monotonic()))
        self.server.server_close()
        with self.server._drained:
            self.server._drained.wait_for(
                lambda: self.server._active == 0,
                timeout=max(0.0, deadline - time.monotonic()))
            pending = self.server._active
        stopped = not self.thread.is_alive() and not closer.is_alive()
        print(f"[embed] encode shutdown: pending={pending} listener_stopped={stopped}",
              flush=True)
        return stopped and pending == 0


class _ColbertSlot:
    lock = threading.Lock()
    tried = False
    value = None


_COLBERT = _ColbertSlot()


def _encode_colbert(emb: "_Embedder", texts: list[str], *, query: bool):
    with _COLBERT.lock:
        if not _COLBERT.tried:
            _COLBERT.tried = True
            try:
                from vinc_rag.colbert import from_env
                _COLBERT.value = from_env()
            except Exception as exc:
                print(f"[embed] colbert 적재 실패: {type(exc).__name__}: {exc}", flush=True)
    cb = _COLBERT.value
    if cb is None:
        vecs = emb.encode(texts, query=True) if query else emb.encode(texts)
        return vecs, {"colbert_error": "colbert not configured"}
    from vinc_rag.colbert import pack_codes, pack_query
    vecs, hiddens = emb.encode_with_hidden(texts, query=query)
    toks = [cb.project(h) for h in hiddens]
    packed = ([pack_query(t) for t in toks] if query
              else [pack_codes(cb.encode_codes(t)) for t in toks])
    return vecs, {"colbert": packed, "colbert_format": "f32" if query else "pq64",
                  "colbert_books": cb.id}


def serve_encode(emb: "_Embedder", port: int) -> int:
    return _start_encode(emb, port).port


def _start_encode(emb: "_Embedder", port: int) -> _EncodeService:
    import json as _json
    from http.server import BaseHTTPRequestHandler

    instance_id = secrets.token_hex(16)

    class _H(BaseHTTPRequestHandler):
        def log_message(self, *_a):
            pass

        def _reply(self, code: int, payload: dict) -> None:
            out = _json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def _authed(self) -> bool:
            if not ENCODE_TOKEN:
                return True
            got = (self.headers.get("Authorization") or "").strip()
            return got == f"Bearer {ENCODE_TOKEN}"

        def do_GET(self):
            if self.path.rstrip("/") in ("/health", ""):
                self._reply(200, {"status": "ok", "model": MODEL,
                                  "loaded": getattr(emb, "_sess", None) is not None,
                                  "encoder_runtime": ENCODER_RUNTIME,
                                  "encoder_build": ENCODER_BUILD,
                                  "encoder_instance": instance_id})
                return
            self.send_error(404, "no such route")

        def do_POST(self):
            if self.path.rstrip("/") != "/encode":
                self.send_error(404, "no such route")
                return
            if not self._authed():
                self._reply(401, {"error": "unauthorized"})
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = _json.loads(self.rfile.read(n) or b"{}")
                texts = [str(t) for t in (body.get("texts") or [])]
                if not texts:
                    raise ValueError("texts required")
                kind = str(body.get("kind") or "passage")
                raw = bool(body.get("raw"))
                texts = texts if raw else [_prefix(t, kind) for t in texts]
                t0, rss0 = time.monotonic(), _rss_mb()
                if _LOG_REQUESTS:
                    print(f"[embed] req> kind={kind} {_text_stats(texts)} rss={rss0}MB", flush=True)
                extra: dict = {}
                if body.get("colbert"):
                    vecs, extra = _encode_colbert(emb, texts, query=kind == "query")
                else:
                    vecs = emb.encode(texts, query=True) if kind == "query" else emb.encode(texts)
                if _LOG_REQUESTS:
                    print(f"[embed] req< kind={kind} n={len(texts)} rss={rss0}->{_rss_mb()}MB "
                          f"{time.monotonic() - t0:.2f}s", flush=True)
                out = _json.dumps({"vectors": vecs, "model": MODEL,
                                   "encoder_runtime": ENCODER_RUNTIME,
                                   "encoder_build": ENCODER_BUILD,
                                   "encoder_instance": instance_id, **extra}).encode("utf-8")
            except Exception as exc:
                out = _json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = _EncodeServer((ENCODE_BIND, port), _H)
    bound = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="vinc-embed-encode")
    service = _EncodeService(srv, t)
    try:
        t.start()
        print(f"[embed] encode service on {ENCODE_BIND}:{bound}"
              f"{' (token 인증)' if ENCODE_TOKEN else ''}", flush=True)
    except BaseException:
        if t.ident is not None:
            service.close()
        else:
            srv.server_close()
        raise
    return service


def _serve_only(emb: "_Embedder", port: int) -> int:
    global _LOG_REQUESTS
    requested = False

    def request_stop(*_):
        nonlocal requested
        requested = True

    previous = {}
    service = None
    drained = True
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, request_stop)
        _LOG_REQUESTS = True
        service = _start_encode(emb, port)
        print("[embed] serve-only — 배치 작업 없이 인코딩 요청만 받는다", flush=True)
        try:
            while not requested:
                time.sleep(0.1)
        except KeyboardInterrupt:
            pass
    finally:
        try:
            if service is not None:
                drained = service.close()
        finally:
            if hasattr(emb, "close"):
                emb.close()
            for sig, handler in previous.items():
                signal.signal(sig, handler)
    return 0 if drained else 1


def prefix(text: str, kind: str, model: str) -> str:
    m = model.lower()
    if "bge-m3" in m:
        return text
    if "e5" in m:
        return f"{'query' if kind == 'query' else 'passage'}: {text}"
    if kind != "query":
        return text
    return f"{QUERY_PREFIX}{text}" if QUERY_PREFIX else text


def _prefix(text: str, kind: str) -> str:
    return prefix(text, kind, MODEL)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="pending 을 한 번 비우고 종료")
    ap.add_argument("--interval", type=float, default=300.0,
                    help="상주 모드에서 pending 이 빌 때 대기 초")
    ap.add_argument("--encode-port", type=int, default=int(os.environ.get("VINC_EMBED_PORT", "0")),
                    help="쿼리 임베딩 루프백 서비스 포트(0=끔)")
    ap.add_argument("--serve-only", action="store_true",
                    help="인코딩 서비스만 띄우고 배치 루프는 돌지 않는다(vinc-encode 역할)")
    args = ap.parse_args()

    try:
        quantize_on()
    except ValueError as exc:
        print(f"[embed] {exc}", file=sys.stderr, flush=True)
        return 2

    if REMOTE_ENCODE:
        if args.serve_only:
            print("[embed] --serve-only 와 VINC_EMBED_REMOTE 는 함께 쓸 수 없다 "
                  "— 서버가 자기 자신에게 위임하게 된다", file=sys.stderr, flush=True)
            return 2
        emb = _RemoteEncoder(REMOTE_ENCODE)
        print(f"[embed] 원격 인코더 사용 · {REMOTE_ENCODE} "
              f"(이 프로세스는 모델을 올리지 않는다)", flush=True)
    else:
        emb = _Embedder(prepare_split=not args.serve_only)

    if args.encode_port and ENCODE_BIND not in ("127.0.0.1", "localhost", "::1") \
            and not ENCODE_TOKEN:
        print(f"[embed] VINC_EMBED_BIND={ENCODE_BIND} 인데 VINC_EMBED_ENCODE_TOKEN 이 "
              "없다 — 인증 없는 인코더는 띄우지 않는다", file=sys.stderr, flush=True)
        return 2

    if args.serve_only:
        if not args.encode_port:
            print("[embed] --serve-only 에는 --encode-port(또는 VINC_EMBED_PORT)가 "
                  "필요하다", file=sys.stderr, flush=True)
            return 2
        return _serve_only(emb, args.encode_port)
    heartbeat_rounds = int(os.environ.get("VINC_EMBED_HEARTBEAT_ROUNDS", "12"))
    if args.encode_port:
        try:
            serve_encode(emb, args.encode_port)
        except Exception as exc:
            print(f"[embed] encode service 기동 실패(무시): {exc}", file=sys.stderr, flush=True)
    if not args.once:
        cap = _after_snapshot_cap()
        if cap > 0:
            print(f"[embed] first-snapshot gate: holding the batch loop (cap {cap:g}s); "
                  "query encodes load the model on demand", flush=True)
        why, waited = wait_first_snapshot(cap)
        if why != "disabled":
            print(f"[embed] first-snapshot gate passed: {why} after {waited:.0f}s "
                  f"(cap {cap:g}s) rss={_rss_mb()}MB", flush=True)
    proved = False
    idle = 0
    stall_rounds = 0
    paused_logged_at = None
    failures: dict[str, int] = {}
    benched: dict[str, float] = {}
    while True:
        if _apply_paused():
            now = time.monotonic()
            if paused_logged_at is None or now - paused_logged_at >= 3600:
                print("[embed] paused by VINC_EMBED_APPLY_PAUSED", flush=True)
                paused_logged_at = now
            if args.once:
                return 0
            time.sleep(args.interval)
            continue
        try:
            q = urllib.parse.quote(MODEL, safe="")
            now = time.monotonic()
            for d in [d for d, until in benched.items() if until <= now]:
                del benched[d]
            lim = DOC_BATCH + len(benched)
            pending = _call(f"/embed/pending?limit={lim}&model={q}").get("chunks", [])
        except Exception as e:
            print(f"[embed] pending 조회 실패: {e}", file=sys.stderr, flush=True)
            if args.once:
                return 1
            time.sleep(args.interval)
            continue

        if not proved:
            proved = True
            print(f"[embed] loopback ok · pending={len(pending)} "
                  f"(interval={args.interval:g}s)", flush=True)

        if not pending:
            if args.once:
                return 0
            idle += 1
            if heartbeat_rounds > 0 and idle % heartbeat_rounds == 0:
                print(f"[embed] alive · idle {idle} rounds, pending=0", flush=True)
            time.sleep(args.interval)
            continue
        idle = 0

        by_doc: dict[tuple[str, str], list[dict]] = {}
        for c in pending:
            by_doc.setdefault((c.get("owner") or "", c["doc_id"]), []).append(c)

        progressed = False
        for (owner, doc_id), chunks in by_doc.items():
            bkey = (owner, doc_id)
            if bkey in benched:
                continue
            try:
                per_chunk = [_split_for_embed(c["text"]) for c in chunks]
                flat = [_prefix(p, "passage") for parts in per_chunk for p in parts]
                vecs = emb.encode(flat)
                out, at = {}, 0
                for c, parts in zip(chunks, per_chunk):
                    out[c["chunk_id"]] = vecs[at:at + len(parts)]
                    at += len(parts)
                body = {"doc_id": doc_id, "embeddings": out,
                        "encoder_runtime": (getattr(emb, "runtime", "")
                                            or ENCODER_RUNTIME),
                        "content_hash": chunks[0].get("content_hash"),
                        "model": MODEL}
                if owner:
                    body["owner"] = owner
                res = _call("/embed/apply", body)
                err = res.get("error")
                if err == "content_changed":
                    print(f"[embed] doc={doc_id} 본문이 바뀌어 다음 라운드로 미룬다", flush=True)
                    continue
                if err or not res.get("executed"):
                    raise RuntimeError(f"apply refused: {err or 'executed=false'}")
                print(f"[embed] doc={doc_id} chunks={res.get('embedded')} "
                      f"cleared={res.get('cleared')}", flush=True)
                failures.pop(bkey, None)
                progressed = True
            except Exception as e:
                print(f"[embed] doc={doc_id} 실패: {e}", file=sys.stderr, flush=True)
                n = failures.get(bkey, 0) + 1
                failures[bkey] = n
                if n >= QUARANTINE_AFTER:
                    benched[bkey] = time.monotonic() + QUARANTINE_S
                    failures.pop(bkey, None)
                    print(f"[embed] doc={doc_id} {n}회 연속 실패 — "
                          f"{QUARANTINE_S / 3600:g}시간 쉬었다가 다시 시도한다",
                          file=sys.stderr, flush=True)

        if progressed:
            stall_rounds = 0
        else:
            stall_rounds += 1
            if heartbeat_rounds > 0 and stall_rounds % heartbeat_rounds == 0:
                print(f"[embed] stall 경고 · {stall_rounds} 라운드 연속 적용 실패 "
                      f"(pending={len(pending)}, doc={len(by_doc)}건). 워커는 살아 "
                      "있지만 앞으로 못 간다", file=sys.stderr, flush=True)

        if args.once and len(by_doc) < DOC_BATCH:
            return 0

        if not progressed:
            time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
