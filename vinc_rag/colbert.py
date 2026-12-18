from __future__ import annotations

import base64
import hashlib
import os
import pickle
import threading
import zipfile

try:
    import numpy as np
except ImportError:
    np = None

DIM = 1024
SUBSPACES = 64
CENTROIDS = 256
SUB_DIM = DIM // SUBSPACES

LINEAR_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
LINEAR_SHA256 = "19bfbae397c2b7524158c919d0e9b19393c5639d098f0a66932c91ed8f5f9abb"


class _TorchState(pickle.Unpickler):
    _STORAGE = {"HalfStorage": "float16", "FloatStorage": "float32"}

    def __init__(self, fh, zf: zipfile.ZipFile, root: str):
        super().__init__(fh)
        self._zf, self._root = zf, root

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            import collections
            return collections.OrderedDict
        if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
            return self._rebuild
        if module == "torch" and name in self._STORAGE:
            return np.dtype(self._STORAGE[name])
        raise pickle.UnpicklingError(f"허용하지 않은 전역: {module}.{name}")

    def persistent_load(self, pid):
        _tag, dtype, key, _loc, numel = pid
        raw = self._zf.read(f"{self._root}/data/{key}")
        arr = np.frombuffer(raw, dtype=np.dtype(dtype).newbyteorder("<"))
        if arr.size != numel:
            raise ValueError(f"저장소 {key} 크기가 어긋난다: {arr.size} != {numel}")
        return arr

    @staticmethod
    def _rebuild(storage, offset, size, stride, *_rest):
        n = int(np.prod(size)) if size else 1
        flat = storage[offset:offset + n]
        if tuple(stride) != tuple(int(np.prod(size[i + 1:])) for i in range(len(size))):
            raise ValueError("연속 배치가 아닌 텐서는 지원하지 않는다")
        return flat.reshape(size)


def load_linear(path: str) -> tuple[np.ndarray, np.ndarray]:
    with open(path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    if digest != LINEAR_SHA256:
        raise ValueError(f"colbert_linear 해시가 고정값과 다르다: {digest}")
    with zipfile.ZipFile(path) as zf:
        pkl = next(n for n in zf.namelist() if n.endswith("/data.pkl"))
        root = pkl.rsplit("/", 1)[0]
        with zf.open(pkl) as fh:
            state = _TorchState(fh, zf, root).load()
    w = np.asarray(state["weight"], dtype=np.float32)
    b = np.asarray(state["bias"], dtype=np.float32)
    if w.shape != (DIM, DIM) or b.shape != (DIM,):
        raise ValueError(f"colbert_linear 모양이 어긋난다: {w.shape} {b.shape}")
    return w, b


def token_text(title: str, summary: str = "", one_liner: str = "", props=None) -> str:
    parts = [title or "", summary or "", one_liner or ""]

    def walk(x):
        if isinstance(x, str):
            parts.append(x)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(props or {})
    seen, keep = set(), []
    for s in parts:
        s = s.strip()
        if s and s not in seen:
            seen.add(s)
            keep.append(s)
    return "\n".join(keep)


def books_id(books: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(books, dtype=np.float32).tobytes()).hexdigest()[:16]


class Colbert:
    def __init__(self, linear_path: str, books_path: str):
        self.w, self.b = load_linear(linear_path)
        self.wt = np.ascontiguousarray(self.w.T)
        books = np.load(books_path).astype(np.float32)
        if books.shape != (SUBSPACES, CENTROIDS, SUB_DIM):
            raise ValueError(f"코드북 모양이 어긋난다: {books.shape}")
        self.books = books
        self.books_sq = (books ** 2).sum(axis=2)
        self.id = books_id(books)

    def project(self, hidden: np.ndarray) -> np.ndarray:
        v = hidden[1:].astype(np.float32) @ self.wt + self.b
        norm = np.linalg.norm(v, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return (v / norm).astype(np.float32)

    def encode_codes(self, vecs: np.ndarray) -> np.ndarray:
        codes = np.empty((len(vecs), SUBSPACES), dtype=np.uint8)
        for s in range(SUBSPACES):
            sub = vecs[:, s * SUB_DIM:(s + 1) * SUB_DIM]
            codes[:, s] = np.argmin(self.books_sq[s][None] - 2 * sub @ self.books[s].T, axis=1)
        return codes

    def decode(self, codes: np.ndarray) -> np.ndarray:
        out = np.empty((len(codes), DIM), dtype=np.float32)
        for s in range(SUBSPACES):
            out[:, s * SUB_DIM:(s + 1) * SUB_DIM] = self.books[s][codes[:, s]]
        norm = np.linalg.norm(out, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        return out / norm


def maxsim(q: np.ndarray, d: np.ndarray) -> float:
    if not len(q) or not len(d):
        return float("-inf")
    return float((q @ d.T).max(axis=1).mean())


def pack_codes(codes: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(codes, dtype=np.uint8).tobytes()).decode("ascii")


def unpack_codes(text: str) -> np.ndarray:
    raw = np.frombuffer(base64.b64decode(text), dtype=np.uint8)
    if raw.size % SUBSPACES:
        raise ValueError("pq64 코드 길이가 64의 배수가 아니다")
    return raw.reshape(-1, SUBSPACES)


def pack_query(vecs: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(vecs, dtype="<f4").tobytes()).decode("ascii")


def unpack_query(text: str) -> np.ndarray:
    raw = np.frombuffer(base64.b64decode(text), dtype="<f4")
    if raw.size % DIM:
        raise ValueError("질의 토큰 길이가 1024의 배수가 아니다")
    return raw.reshape(-1, DIM).astype(np.float32)


def from_env() -> Colbert | None:
    lp = os.environ.get("VINC_COLBERT_LINEAR", "").strip()
    bp = os.environ.get("VINC_COLBERT_BOOKS", "").strip()
    if not lp or not bp or np is None:
        return None
    return Colbert(lp, bp)


class _Cache:
    lock = threading.Lock()
    tried = False
    value: "Colbert | None" = None


def cached() -> Colbert | None:
    with _Cache.lock:
        if not _Cache.tried:
            _Cache.tried = True
            try:
                _Cache.value = from_env()
            except Exception as exc:
                import sys
                print(f"vinc: colbert 적재 실패 — {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
    return _Cache.value


def rescore_on() -> bool:
    from store.envflag import default_off
    return np is not None and default_off("VINC_NODE_COLBERT")


if __name__ == "__main__":
    import sys
    if "--check" in sys.argv:
        c = from_env()
        if c is None:
            sys.exit("FATAL: VINC_COLBERT_LINEAR / VINC_COLBERT_BOOKS 가 비어 있다")
        print(f"colbert: linear ok, books {c.id}", flush=True)
