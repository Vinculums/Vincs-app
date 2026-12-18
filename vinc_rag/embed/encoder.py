#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import functools
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def is_e5(model: str) -> bool:
    return "e5" in model.lower()


@functools.cache
def _load_production_worker():
    import importlib.util

    src = Path(__file__).resolve().parent / "worker.py"
    spec = importlib.util.spec_from_file_location("_vinc_embed_worker_contract", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def prefix(text: str, kind: str, model: str) -> str:
    return _load_production_worker().prefix(text, kind, model)


class Encoder:
    def __init__(self, model: str, onnx_path: str | None = None,
                 cache: str | None = None, max_tokens: int = 512,
                 batch: int = 8) -> None:
        self.model = model
        self.onnx_path = onnx_path
        self.cache = cache or os.environ.get("VINC_EMBED_CACHE") or ".cache/embed"
        self.max_tokens = max_tokens
        self.batch = batch
        self._sess = None
        self._tok = None
        self._counter = None
        self._names: list[str] = []

    def _load(self) -> None:
        if self._sess is not None:
            return
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        os.makedirs(self.cache, exist_ok=True)
        path = self.onnx_path or hf_hub_download(
            self.model, "onnx/model.onnx", cache_dir=self.cache)
        baked_tok = os.path.join(os.path.dirname(path), "tokenizer.json")
        tok_path = (baked_tok if os.path.exists(baked_tok)
                    else hf_hub_download(self.model, "tokenizer.json",
                                         cache_dir=self.cache))

        tok = Tokenizer.from_file(tok_path)
        tok.enable_truncation(self.max_tokens)
        self._counter = Tokenizer.from_file(tok_path)
        pad = tok.token_to_id("<pad>") or tok.token_to_id("[PAD]")
        if pad is None:
            tok.enable_padding()
        else:
            tok.enable_padding(pad_id=pad, pad_token=tok.id_to_token(pad))
        self._tok = tok

        opts = ort.SessionOptions()
        threads = int(os.environ.get("VINC_EVAL_THREADS", "1") or "1")
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(path, sess_options=opts,
                                          providers=["CPUExecutionProvider"])
        self._names = [i.name for i in self._sess.get_inputs()]

    def count_tokens(self, text: str) -> int:
        self._load()
        return len(self._counter.encode(text).ids)

    def split_for_embed(self, text: str, max_tokens: int = 500) -> list[str]:
        from store.chunking import chunk_doc
        parts = chunk_doc(text, max_tokens=max_tokens, count=self.count_tokens)
        return [p["text"] for p in parts if p["text"].strip()] or [text]

    def encode(self, texts: list[str], kind: str = "passage") -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch):
            out.extend(self._batch([prefix(t, kind, self.model)
                                    for t in texts[i:i + self.batch]]))
        return out

    def hidden(self, texts: list[str], kind: str = "passage") -> list:
        self._load()
        import numpy as np

        out = []
        for t in texts:
            e = self._tok.encode_batch([prefix(t, kind, self.model)])[0]
            ids = np.array([e.ids], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.array([e.attention_mask], dtype=np.int64),
                    "token_type_ids": np.array([e.type_ids], dtype=np.int64)}
            feed = {k: v for k, v in feed.items() if k in self._names}
            out.append(self._sess.run(None, feed)[0][0][:int(sum(e.attention_mask))])
        return out

    def _batch(self, texts: list[str]) -> list[list[float]]:
        self._load()
        import numpy as np

        enc = self._tok.encode_batch(texts)
        mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
        feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64)}
        feed = {k: v for k, v in feed.items() if k in self._names}
        hidden = self._sess.run(None, feed)[0]
        if hidden.ndim == 2:
            pooled = hidden
        elif is_e5(self.model):
            m = mask[..., None].astype(hidden.dtype)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        else:
            pooled = hidden[:, 0]
        norm = np.linalg.norm(pooled, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return (pooled / norm).astype(float).tolist()


def selfcheck(model: str) -> int:
    import numpy as np

    os.environ.setdefault("VINC_EMBED_MODEL", model)
    import importlib.util
    _p = Path(__file__).resolve().parent / "worker.py"
    _spec = importlib.util.spec_from_file_location("_vinc_embed_worker", _p)
    w = importlib.util.module_from_spec(_spec)
    assert _spec.loader is not None
    _spec.loader.exec_module(w)

    samples = ["Newtonian mechanics describes motion under forces.",
               "허브는 단일 라이터라 리비전 롤링 전환이 안 된다.",
               "mixed 문장 with both scripts 섞여 있다.",
               ("허브는 단일 라이터라 리비전 롤링 전환이 안 된다. " * 120).strip(),
               "단어"]
    resolved = w._resolve_model(w.MODEL, w.CACHE)
    enc, emb = Encoder(model, resolved), w._Embedder()
    worst = 1.0
    for kind in ("passage", "query"):
        mine = np.array(enc.encode(samples, kind))
        theirs = np.array(emb.encode([w._prefix(t, kind) for t in samples]))
        cos = (mine * theirs).sum(axis=1) / (
            np.linalg.norm(mine, axis=1) * np.linalg.norm(theirs, axis=1))
        worst = min(worst, float(cos.min()))
    print(f"selfcheck({model}): 최악 코사인 {worst:.8f} (기준 ≥0.9999)")
    if worst < 0.9999:
        print("🔴 두 구현이 갈라졌다 — 이 상태의 모델 비교는 구현 차이를 모델 차이로 "
              "읽는다. 풀링·접두·패딩 셋을 대조할 것.", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="intfloat/multilingual-e5-base")
    ap.add_argument("--onnx", help="ONNX 파일 경로(미지정 시 허브에서 fp32 내려받음)")
    ap.add_argument("--selfcheck", action="store_true",
                    help="프로덕션 임베더와 벡터 일치 확인(≥0.9999)")
    ap.add_argument("text", nargs="*", help="인코딩해 볼 문장")
    args = ap.parse_args()

    if args.selfcheck:
        return selfcheck(args.model)
    if not args.text:
        ap.error("문장을 주거나 --selfcheck 를 쓸 것")
    vecs = Encoder(args.model, args.onnx).encode(list(args.text), "passage")
    for t, v in zip(args.text, vecs):
        print(f"{t[:48]!r:52} dim={len(v)} head={[round(x, 4) for x in v[:4]]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
