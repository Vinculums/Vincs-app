from __future__ import annotations

import collections
import hashlib
import heapq
import json
import logging
import math
import operator
import os
import threading
import time
import weakref
from array import array

try:
    import numpy as np
except ImportError:
    np = None

ROW_OVERHEAD_BYTES = 160
_GIB = 1 << 30
_FLOOR = 512 << 20
_log = logging.getLogger("vinc.store.vec_matrix")


def _available_bytes():
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (ValueError, OSError, AttributeError):
        return None


def default_budget_bytes() -> int:
    avail = _available_bytes()
    if avail is None or avail >= 2 * _GIB:
        return 2 * _GIB
    return max(_FLOOR, avail // 2)


def budget_bytes() -> int:
    raw = os.environ.get("VINC_VEC_MATRIX_MB")
    if raw:
        try:
            return max(0, int(float(raw) * 1024 * 1024))
        except ValueError:
            pass
    return default_budget_bytes()


def quantize(vec) -> tuple[array, float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm == 0.0:
        return array("b", bytes(len(vec))), 0.0
    peak = max(abs(float(x)) for x in vec) / norm
    if peak == 0.0:
        return array("b", bytes(len(vec))), 0.0
    step = peak / 127.0
    return array("b", (max(-127, min(127, round(float(x) / norm / step))) for x in vec)), step


def _unit(q) -> list[float]:
    norm = math.sqrt(sum(float(x) * float(x) for x in q))
    return [float(x) / norm for x in q] if norm else [0.0 for _ in q]


_COLS = ("kind", "doc_id", "parent_id", "layer", "doc_key")
_BLOCK = 8192


def _spec_sets(spec) -> tuple[set, set, set]:
    spec = spec or {}
    return set(spec.get("ids") or ()), set(spec.get("parents") or ()), set(spec.get("docs") or ())


def _sorted_unique(ids) -> list[int]:
    last = {v: i for i, v in enumerate(ids)}
    return sorted(last.values(), key=ids.__getitem__)


class PyVecMatrix:
    def __init__(self, generation=0):
        self.generation = generation
        self._state = ([], [], [], {c: [] for c in _COLS})
        self._lock = threading.Lock()

    @classmethod
    def build(cls, generation, batches) -> "PyVecMatrix":
        m = cls(generation)
        ids, rows, scales = [], [], []
        cols = {c: [] for c in _COLS}
        for b_ids, vecs, b_cols in batches:
            b_ids = list(b_ids)
            b_cols = b_cols or {}
            for vec in vecs:
                row, scale = quantize(vec)
                rows.append(row)
                scales.append(scale)
            ids.extend(b_ids)
            for c in _COLS:
                values = b_cols.get(c)
                cols[c].extend(values if values is not None else [None] * len(b_ids))
        order = _sorted_unique(ids)
        m._state = ([ids[i] for i in order], [rows[i] for i in order], [scales[i] for i in order],
                    {c: [v[i] for i in order] for c, v in cols.items()})
        return m

    @property
    def ids(self) -> list:
        return self._state[0]

    @property
    def rows(self) -> list:
        return self._state[1]

    @property
    def scales(self) -> list:
        return self._state[2]

    @property
    def cols(self) -> dict:
        return self._state[3]

    def __len__(self) -> int:
        return len(self._state[0])

    def nbytes(self) -> int:
        return sum(len(r) + ROW_OVERHEAD_BYTES for r in self._state[1])

    def matching(self, spec) -> set:
        want_ids, parents, docs = _spec_sets(spec)
        ids, _, _, cols = self._state
        parent_col, doc_col = cols["parent_id"], cols["doc_key"]
        return {v for i, v in enumerate(ids)
                if v in want_ids or parent_col[i] in parents or doc_col[i] in docs}

    def apply(self, drop, ids, vecs, cols: dict | None = None) -> None:
        cols = cols or {}
        ids = list(ids)
        quant = [quantize(v) for v in vecs]
        with self._lock:
            old_ids, old_rows, old_scales, old_cols = self._state
            gone = set(drop).difference(ids)
            keep = [i for i, v in enumerate(old_ids) if v not in gone]
            new_ids = [old_ids[i] for i in keep]
            rows = [old_rows[i] for i in keep]
            scales = [old_scales[i] for i in keep]
            new_cols = {k: [v[i] for i in keep] for k, v in old_cols.items()}
            index = {v: i for i, v in enumerate(new_ids)}
            for n, (vid, (row, scale)) in enumerate(zip(ids, quant)):
                at = index.get(vid)
                if at is None:
                    at = index[vid] = len(new_ids)
                    new_ids.append(vid)
                    rows.append(row)
                    scales.append(scale)
                    for k in new_cols:
                        new_cols[k].append(None)
                else:
                    rows[at], scales[at] = row, scale
                for k in new_cols:
                    values = cols.get(k)
                    if values is not None:
                        new_cols[k][at] = values[n]
            self._state = (new_ids, rows, scales, new_cols)

    def upsert(self, ids, vecs, cols: dict | None = None) -> None:
        self.apply((), ids, vecs, cols)

    def delete(self, ids) -> None:
        self.apply(ids, [], [])

    def search(self, q, k, *, kinds=None, doc_ids=None, layers=None,
               fold_parent=False, rescore=None) -> list[tuple[str, float]]:
        ids, rows, scales, cols = self._state
        k = int(k)
        if k <= 0 or not ids:
            return []
        if len(q) != len(rows[0]):
            from .arm_errors import VectorWidthMismatch
            raise VectorWidthMismatch(len(q), len(rows[0]))
        unit = _unit(q)
        l1 = sum(abs(x) for x in unit) / 2.0
        kind_set = set(kinds) if kinds else None
        doc_set = set(doc_ids) if doc_ids else None
        layer_set = set(layers) if layers else None
        kind_col, doc_col, layer_col = cols["kind"], cols["doc_id"], cols["layer"]
        group = cols["parent_id"] if fold_parent else None
        mul = operator.mul
        scored = []
        for i in range(len(ids)):
            if kind_set is not None and kind_col[i] not in kind_set:
                continue
            if doc_set is not None and doc_col[i] not in doc_set:
                continue
            if layer_set is not None and layer_col[i] not in layer_set:
                continue
            scored.append((scales[i] * sum(map(mul, rows[i], unit)), scales[i] * l1, i))
        if not scored:
            return []
        if rescore is not None:
            lows: dict = {}
            for s_, b_, i in scored:
                g = group[i] if group is not None else i
                lows[g] = max(lows.get(g, -9.0), s_ - b_)
            floor = heapq.nlargest(k, lows.values())[-1] if len(lows) >= k else -9.0
            keep = [i for s_, b_, i in scored if s_ + b_ >= floor]
            exact = rescore([ids[i] for i in keep])
            scored = [(float(exact[ids[i]]), 0.0, i) for i in keep if ids[i] in exact]
        if group is not None:
            best: dict = {}
            for score, _, i in scored:
                p = group[i]
                if p not in best or score > best[p][0]:
                    best[p] = (score, p)
            top = heapq.nlargest(k, best.values(), key=lambda t: (t[0], _neg(t[1])))
            return [(str(p), float(s_)) for s_, p in top]
        top = heapq.nlargest(k, scored, key=lambda t: (t[0], _neg(ids[t[2]])))
        return [(ids[i], float(s_)) for s_, _, i in top]


def VecMatrix(generation=0):
    return NpVecMatrix(generation) if np is not None else PyVecMatrix(generation)


def build_matrix(generation, batches):
    cls = NpVecMatrix if np is not None else PyVecMatrix
    return cls.build(generation, batches)


def _np_quantize(vecs, n):
    v = np.asarray(vecs, dtype=np.float32).reshape(n, -1)
    norm = np.linalg.norm(v, axis=1)
    safe = np.where(norm > 0, norm, 1.0)
    unit = v / safe[:, None]
    peak = np.abs(unit).max(axis=1) if v.shape[1] else np.zeros(n, dtype=np.float32)
    step = np.where((norm > 0) & (peak > 0), peak / 127.0, 0.0).astype(np.float32)
    q = np.clip(np.rint(unit / np.where(step > 0, step, 1.0)[:, None]), -127, 127).astype(np.int8)
    q[step == 0] = 0
    return q, step


class NpVecMatrix:
    def __init__(self, generation=0):
        self.generation = generation
        self._lock = threading.Lock()
        self._vocab = {c: {} for c in _COLS}
        self._names = {c: [] for c in _COLS}
        self._state = ([], {}, np.zeros((0, 0), dtype=np.int8), np.zeros(0, dtype=np.float32),
                       {c: np.zeros(0, dtype=np.int32) for c in _COLS})

    @classmethod
    def build(cls, generation, batches) -> "NpVecMatrix":
        m = cls(generation)
        ids: list = []
        mats, steps = [], []
        codes = {c: [] for c in _COLS}
        for b_ids, vecs, b_cols in batches:
            b_ids = list(b_ids)
            if not b_ids:
                continue
            b_cols = b_cols or {}
            q, step = _np_quantize(vecs, len(b_ids))
            mats.append(q)
            steps.append(step)
            ids.extend(b_ids)
            for c in _COLS:
                values = b_cols.get(c)
                if values is None:
                    codes[c].append(np.full(len(b_ids), m._code(c, None), dtype=np.int32))
                else:
                    codes[c].append(np.fromiter((m._code(c, x) for x in values), dtype=np.int32,
                                                count=len(b_ids)))
        if not ids:
            return m
        order = np.asarray(_sorted_unique(ids), dtype=np.int64)
        mat = np.concatenate(mats)
        del mats
        mat = mat[order]
        scales = np.concatenate(steps)[order]
        cols = {c: np.concatenate(a)[order] for c, a in codes.items()}
        ids = [ids[i] for i in order]
        m._state = (ids, {v: i for i, v in enumerate(ids)}, mat, scales, cols)
        return m

    def arrays(self) -> dict:
        ids, _, mat, scales, codes = self._state
        out = {"ids": np.asarray(ids, dtype=str), "mat": mat, "scales": scales,
               "names": np.asarray(json.dumps({c: self._names[c] for c in _COLS}))}
        for c in _COLS:
            out[f"code_{c}"] = codes[c]
        return out

    @classmethod
    def from_arrays(cls, generation, arrays) -> "NpVecMatrix":
        m = cls(generation)
        names = json.loads(str(arrays["names"]))
        for c in _COLS:
            m._names[c] = list(names.get(c) or [])
            m._vocab[c] = {v: i for i, v in enumerate(m._names[c])}
        ids = [str(x) for x in arrays["ids"].tolist()]
        m._state = (ids, {v: i for i, v in enumerate(ids)}, np.ascontiguousarray(arrays["mat"]),
                    np.ascontiguousarray(arrays["scales"]),
                    {c: np.ascontiguousarray(arrays[f"code_{c}"]) for c in _COLS})
        return m

    def __len__(self) -> int:
        return len(self._state[0])

    def nbytes(self) -> int:
        ids, _, mat, _, _ = self._state
        return int(mat.nbytes) + len(ids) * ROW_OVERHEAD_BYTES

    def _code(self, col, value) -> int:
        vocab = self._vocab[col]
        code = vocab.get(value)
        if code is None:
            code = vocab[value] = len(self._names[col])
            self._names[col].append(value)
        return code

    def _codes_of(self, col, values):
        vocab = self._vocab[col]
        return np.asarray([vocab[x] for x in values if x in vocab], dtype=np.int32)

    def matching(self, spec) -> set:
        want_ids, parents, docs = _spec_sets(spec)
        ids, index, _, _, codes = self._state
        hit = {v for v in want_ids if v in index}
        mask = np.zeros(len(ids), dtype=bool)
        if parents:
            mask |= np.isin(codes["parent_id"], self._codes_of("parent_id", parents))
        if docs:
            mask |= np.isin(codes["doc_key"], self._codes_of("doc_key", docs))
        hit.update(ids[i] for i in np.nonzero(mask)[0])
        return hit

    def apply(self, drop, ids, vecs, cols: dict | None = None) -> None:
        cols = cols or {}
        ids = list(ids)
        q = step = None
        if ids:
            q, step = _np_quantize(vecs, len(ids))
        with self._lock:
            old_ids, index, mat, scales, codes = self._state
            gone = {v for v in set(drop).difference(ids) if v in index}
            if gone:
                keep = np.array([v not in gone for v in old_ids], dtype=bool)
                old_ids = [v for v in old_ids if v not in gone]
                index = {v: i for i, v in enumerate(old_ids)}
                mat, scales = mat[keep], scales[keep]
                codes = {c: a[keep] for c, a in codes.items()}
            if not ids:
                self._state = (old_ids, index, mat, scales, codes)
                return
            if mat.shape[1] == 0 and not old_ids:
                mat = np.zeros((0, q.shape[1]), dtype=np.int8)
            new_ids = list(old_ids)
            index = dict(index)
            at = np.empty(len(ids), dtype=np.int64)
            for n, vid in enumerate(ids):
                i = index.get(vid)
                if i is None:
                    i = index[vid] = len(new_ids)
                    new_ids.append(vid)
                at[n] = i
            grow = len(new_ids) - len(old_ids)
            mat = np.concatenate([mat, np.zeros((grow, q.shape[1]), dtype=np.int8)]) if grow else mat.copy()
            scales = np.concatenate([scales, np.zeros(grow, dtype=np.float32)]) if grow else scales.copy()
            mat[at] = q
            scales[at] = step
            new_codes = {}
            for c in _COLS:
                arr = np.concatenate([codes[c], np.full(grow, self._code(c, None), dtype=np.int32)])
                values = cols.get(c)
                if values is not None:
                    arr[at] = [self._code(c, x) for x in values]
                new_codes[c] = arr
            self._state = (new_ids, index, mat, scales, new_codes)

    def upsert(self, ids, vecs, cols: dict | None = None) -> None:
        self.apply((), ids, vecs, cols)

    def delete(self, ids) -> None:
        self.apply(ids, [], [])

    def _mask(self, codes, col, values, n):
        vocab = self._vocab[col]
        wanted = [vocab[x] for x in set(values) if x in vocab]
        return np.isin(codes[col], np.asarray(wanted, dtype=np.int32)) if wanted else np.zeros(n, dtype=bool)

    def search(self, q, k, *, kinds=None, doc_ids=None, layers=None,
               fold_parent=False, rescore=None) -> list[tuple[str, float]]:
        ids, _, mat, scales, codes = self._state
        k = int(k)
        n = len(ids)
        if k <= 0 or not n:
            return []
        qv = np.asarray(q, dtype=np.float32).ravel()
        if qv.shape[0] != mat.shape[1]:
            from .arm_errors import VectorWidthMismatch
            raise VectorWidthMismatch(int(qv.shape[0]), int(mat.shape[1]))
        qn = float(np.linalg.norm(qv))
        unit = qv / qn if qn else qv
        mask = np.ones(n, dtype=bool)
        for col, values in (("kind", kinds), ("doc_id", doc_ids), ("layer", layers)):
            if values:
                mask &= self._mask(codes, col, values, n)
        idx = np.nonzero(mask)[0]
        if not len(idx):
            return []
        full = len(idx) == n
        unit = unit.astype(np.float32)
        if full:
            raw = np.einsum("ij,j->i", mat, unit, dtype=np.float32)
        else:
            raw = np.empty(len(idx), dtype=np.float32)
            for s in range(0, len(idx), _BLOCK):
                raw[s:s + _BLOCK] = np.einsum("ij,j->i", mat[idx[s:s + _BLOCK]], unit,
                                              dtype=np.float32)
        sc = scales[idx]
        score = raw * sc
        group = codes["parent_id"][idx] if fold_parent else None
        if rescore is not None:
            bound = sc * (float(np.abs(unit).sum()) / 2.0)
            low = score - bound
            if group is not None:
                lows = np.full(len(self._names["parent_id"]), -np.inf, dtype=np.float32)
                np.maximum.at(lows, group, low)
                lows = lows[np.isfinite(lows)]
            else:
                lows = low
            floor = np.partition(lows, len(lows) - k)[len(lows) - k] if len(lows) >= k else -np.inf
            keep = np.nonzero(score + bound >= floor)[0]
            exact = rescore([ids[i] for i in idx[keep]])
            got = np.array([ids[i] in exact for i in idx[keep]], dtype=bool)
            keep = keep[got]
            idx = idx[keep]
            score = np.array([exact[ids[i]] for i in idx], dtype=np.float64)
            if group is not None:
                group = group[keep]
            if not len(idx):
                return []
        if group is not None:
            names = self._names["parent_id"]
            best = np.full(len(names), -np.inf, dtype=np.float64)
            np.maximum.at(best, group, score.astype(np.float64))
            alive = np.nonzero(np.isfinite(best))[0]
            pick = alive if len(alive) <= k else alive[np.argpartition(-best[alive], k - 1)[:k]]
            out = sorted(((float(best[p]), names[p]) for p in pick), key=lambda t: (-t[0], str(t[1])))
            return [(str(p), s) for s, p in out]
        pick = np.arange(len(idx)) if len(idx) <= k else np.argpartition(-score, k - 1)[:k]
        out = sorted(((float(score[j]), int(idx[j])) for j in pick), key=lambda t: (-t[0], ids[t[1]]))
        return [(ids[i], s) for s, i in out]


def _neg(value) -> str:
    return "".join(chr(0x10FFFF - ord(c)) for c in str(value))


_DISKS: "weakref.WeakSet" = weakref.WeakSet()


def _owner_tag(owner) -> str:
    if owner is None:
        return "all"
    return "o-" + hashlib.sha1(str(owner).encode("utf-8")).hexdigest()[:20]


def forget_disk(tables, owners) -> None:
    for disk in list(_DISKS):
        disk.forget(tables, owners)


class MatrixDisk:
    def __init__(self, directory: str, identity, dim):
        self.directory = directory
        self._identity = list(identity)
        self._dim = dim
        _DISKS.add(self)

    def _path(self, table, owner, dim) -> str:
        return os.path.join(self.directory, f"{table}.{_owner_tag(owner)}.{int(dim)}.npz")

    def _stamp(self, table, owner, generation, dim) -> str:
        return json.dumps({"table": table, "owner": owner, "dim": int(dim),
                           "identity": self._identity, "pid": os.getpid(),
                           "generation": list(generation) if isinstance(generation, tuple)
                           else generation})

    def load(self, table, owner, generation, conn=None):
        if np is None:
            return None
        dim = self._dim(table, conn)
        if not dim:
            return None
        path = self._path(table, owner, dim)
        try:
            with np.load(path, allow_pickle=False) as z:
                stamp = json.loads(str(z["stamp"]))
                if (stamp.get("table") != table or stamp.get("owner") != owner
                        or stamp.get("dim") != int(dim) or stamp.get("identity") != self._identity):
                    return None
                gen = list(generation) if isinstance(generation, tuple) else generation
                if stamp.get("pid") == os.getpid() and stamp.get("generation") != gen:
                    return None
                arrays = {k: z[k] for k in z.files}
        except (OSError, ValueError, KeyError):
            return None
        m = NpVecMatrix.from_arrays(generation, arrays)
        if len(m) and m._state[2].shape[1] != int(dim):
            return None
        return m

    def save(self, table, owner, generation, matrix, current) -> None:
        if np is None or not isinstance(matrix, NpVecMatrix) or not len(matrix):
            return
        dim = int(matrix._state[2].shape[1])
        path = self._path(table, owner, dim)
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            os.makedirs(self.directory, exist_ok=True)
            with open(tmp, "wb") as f:
                np.savez(f, stamp=np.asarray(self._stamp(table, owner, generation, dim)),
                         **matrix.arrays())
            if current() != generation:
                os.unlink(tmp)
                return
            os.replace(tmp, path)
            if current() != generation:
                os.unlink(path)
        except OSError as exc:
            _log.warning("vec matrix disk cache write failed for %s: %s", table, exc)
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def forget(self, tables, owners) -> None:
        try:
            names = os.listdir(self.directory)
        except OSError:
            return
        for table in tables:
            if owners is None:
                prefixes = (f"{table}.",)
            else:
                prefixes = tuple(f"{table}.{_owner_tag(o)}." for o in owners) + (f"{table}.all.",)
            for name in names:
                if name.startswith(prefixes):
                    try:
                        os.unlink(os.path.join(self.directory, name))
                    except OSError:
                        pass


class VecMatrixCache:
    def __init__(self, loader, generation, *, budget=None, changes=None, fetch=None, disk=None):
        self._loader = loader
        self._generation = generation
        self._budget = budget
        self._changes = changes
        self._fetch = fetch
        self.disk = disk
        self._entries: collections.OrderedDict = collections.OrderedDict()
        self._lock = threading.Lock()
        self._build_locks: dict = {}
        self._warned: set = set()
        self.builds = 0
        self.deltas = 0
        self.disk_hits = 0
        self.last_build_ms = 0.0

    def budget(self) -> int:
        return budget_bytes() if self._budget is None else int(self._budget)

    def nbytes(self) -> int:
        with self._lock:
            return sum(m.nbytes() for m in self._entries.values())

    def keys(self) -> list:
        with self._lock:
            return list(self._entries)

    def _hit(self, key, gen):
        with self._lock:
            m = self._entries.get(key)
            if m is not None and m.generation == gen:
                self._entries.move_to_end(key)
                return m, m
            return None, m

    def get(self, table: str, owner: str | None, conn=None):
        key = (table, owner)
        hit, _ = self._hit(key, self._generation(table, owner))
        if hit is not None:
            return hit
        with self._lock:
            build_lock = self._build_locks.setdefault(key, threading.Lock())
        with build_lock:
            gen = self._generation(table, owner)
            hit, old = self._hit(key, gen)
            if hit is not None:
                return hit
            if old is not None and self._apply_changes(key, old, gen, conn):
                return old
            started = time.perf_counter()
            fresh = self.disk.load(table, owner, gen, conn) if self.disk is not None else None
            if fresh is not None:
                self.disk_hits += 1
            else:
                fresh = build_matrix(gen, self._loader(table, owner, conn))
                self.builds += 1
                if self.disk is not None:
                    self.disk.save(table, owner, gen, fresh,
                                   lambda: self._generation(table, owner))
            self.last_build_ms = (time.perf_counter() - started) * 1000
            if self._generation(table, owner) != gen:
                return fresh
            with self._lock:
                self._entries[key] = fresh
                self._entries.move_to_end(key)
                self._evict(keep=key)
            return fresh

    def _apply_changes(self, key, m, gen, conn) -> bool:
        if self._changes is None or self._fetch is None:
            return False
        table, owner = key
        spec = self._changes(table, owner, m.generation, gen)
        if spec is None:
            return False
        if any(spec.values()):
            got = self._fetch(table, owner, spec, conn)
            if got is None:
                return False
            ids, vecs, cols = got
            m.apply(m.matching(spec), ids, vecs, cols)
        m.generation = gen
        self.deltas += 1
        with self._lock:
            if self._entries.get(key) is m:
                self._entries.move_to_end(key)
                self._evict(keep=key)
        return True

    def _evict(self, keep) -> None:
        cap = self.budget()
        sizes = {k: m.nbytes() for k, m in self._entries.items()}
        if sizes.get(keep, 0) > cap:
            if keep not in self._warned:
                self._warned.add(keep)
                _log.warning("vec matrix %s needs %d bytes, over the %d byte budget "
                             "(VINC_VEC_MATRIX_MB); it stays resident without evicting others",
                             keep, sizes[keep], cap)
            return
        total = sum(sizes.values())
        for victim in list(self._entries):
            if total <= cap:
                break
            if victim == keep:
                continue
            total -= sizes[victim]
            self._entries.pop(victim, None)

    def invalidate(self, table: str, owner: str | None = None, *, all_owners: bool = True) -> None:
        with self._lock:
            for key in list(self._entries):
                if key[0] == table and (key[1] == owner or (owner is None and all_owners)):
                    self._entries.pop(key, None)
