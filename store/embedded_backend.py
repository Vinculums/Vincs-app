# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt
import functools
import json
import os
import collections
import contextvars
import re
import sys
import threading
import time
import weakref
from contextlib import contextmanager
from pathlib import Path

from . import pkns, request_timing, step_timing
from . import topic_conversion_guard
from . import vec_matrix
from .adapter_common import (CHUNK_FILTER_KEYS, OVERSAMPLE, Result,
                             exact_clause, filter_clause)
from .write_batch import Batch, BatchSlot, flush
from .backend import ReadOnlyError
from .embedded_contract import CONTRACT_CAPABILITIES, ContractReads, EmbeddedTx
from .envflag import truthy
from .open_diagnostics import emit_open_failure
from .write_waits import WRITE_WAITS
from .config import StoreConfig
from .embedded_schema import (ENTITY_TYPES_VERSION, VALIDITY_STRINGS_DROP_VERSION, drop_statements, INDEX_RELS, DOMAIN_HIERARCHY_VERSION,
                              EPISODE_TIME_BACKFILL_VERSION, LEX_INDEX_KEY,
                              NODE_VEC_REKEY_VERSION, SCHEMA_VERSION, VALIDITY_PRECISION_VERSION,
                              migration_statements, node_table_specs,
                              rel_tables_on, render_embedded_ddl,
                              render_node_table, render_rel_table)


class IndexRemnant(RuntimeError):
    def __init__(self, message: str, *, table: str = ""):
        super().__init__(message)
        self.table = table


class FtsIndexRemnant(IndexRemnant):
    pass


_EPISODE_PROMOTED_COLS: tuple[str, ...] = ("date", "summary")


def backfill_episode_time_fields(store) -> int:
    try:
        rows = store.run(
            "MATCH (e:Episode) WHERE e.props IS NOT NULL AND e.props <> '' "
            "RETURN e.episode_id AS id, e.props AS props, e.owner_id AS owner_id, "
            + ", ".join(f"e.{c} AS {c}" for c in _EPISODE_PROMOTED_COLS))
    except Exception:
        return 0
    filled = 0
    for r in rows or []:
        nid = r.get("id")
        if not nid:
            continue
        try:
            props = json.loads(r.get("props") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(props, dict):
            continue
        sets, params = [], {"id": pkns.key(r.get("owner_id") or "", nid)}
        for col in _EPISODE_PROMOTED_COLS:
            if str(r.get(col) or "").strip():
                continue
            cand = props.get(col)
            if not isinstance(cand, str) or not cand.strip():
                continue
            sets.append(f"e.{col} = ${col}")
            params[col] = cand.strip()
        if not sets:
            continue
        try:
            store.run(f"MATCH (e:Episode) WHERE e.episode_id = $id "
                      f"SET {', '.join(sets)}", params)
        except Exception:
            continue
        filled += 1
    return filled


def import_driver():
    try:
        return __import__("ladybug"), "ladybug"
    except ImportError:
        return None, None


_import_driver = import_driver


_PLAN_CACHE_SCOPE = os.environ.get("VINC_LBUG_PLAN_CACHE", "NONE").strip().upper() or "NONE"

_ALGO_UNAVAILABLE_NOTE = (
    "ladybug 0.20.x 의 algo 확장은 NetworKit·Arrow 공유 라이브러리를 링크하지만 싣지 않는다"
    "(상류 LadybugDB/ladybug#857). 구조 진단(vinc_diagnose 의 components·communities·orphans 와"
    " 그 위의 기능)은 이 빌드에서 쓸 수 없다 — 번들을 더 넣어도 풀리지 않는다.")

_DDL_STMT = re.compile(
    r"^\s*(?:(?:CREATE|DROP|ALTER)\s+(?:NODE\s+|REL\s+)?TABLE\b"
    r"|CALL\s+(?:CREATE|DROP)_\w+|CALL\s+(?:PROJECT_GRAPH|DROP_PROJECTED_GRAPH)\b"
    r"|LOAD\s+EXTENSION\b|INSTALL\b)", re.IGNORECASE)

_VEC_TABLE = re.compile(r"\b(?:ChunkVec|NodeVec)\b", re.IGNORECASE)
_VEC_WRITE = re.compile(r"\b(?:CREATE|MERGE|SET|DELETE|REMOVE|COPY|DROP|ALTER)\b", re.IGNORECASE)
_NODE_VEC_TABLE = re.compile(r"\bNodeVec\b", re.IGNORECASE)
_vector_generation = 0
_node_vector_generation = 0
_vector_generation_lock = threading.Lock()
_CHUNK_TABLE = re.compile(r"\b(?:Chunk|ChunkVec)\b")
_OWNER_KEYS = ("own", "owner", "owner_id", "o", "to", "owners")
_table_total: dict = collections.Counter()
_table_wide: dict = collections.Counter()
_owner_generation: dict = collections.Counter()
_vector_owners = contextvars.ContextVar("vinc_vector_owners", default=None)


@contextmanager
def vector_write_owners(owners):
    token = _vector_owners.set(frozenset(str(o) for o in owners if o is not None))
    try:
        yield
    finally:
        _vector_owners.reset(token)


def _owners_of(parameters):
    scoped = _vector_owners.get()
    if scoped is not None:
        return scoped
    if not isinstance(parameters, dict):
        return None
    if "to" in parameters and "o" not in parameters:
        return None
    found = set()
    for key in _OWNER_KEYS:
        val = parameters.get(key)
        if isinstance(val, str):
            found.add(val)
        elif isinstance(val, (list, tuple, set, frozenset)):
            found.update(str(v) for v in val)
    rows = parameters.get("rows")
    if isinstance(rows, list):
        for r in rows:
            if not isinstance(r, dict) or not any(k in r for k in ("owner", "owner_id", "own")):
                return None
            found.add(str(r.get("owner", r.get("owner_id", r.get("own"))) or ""))
    return frozenset(found) if found else None


_TX_BEGIN = re.compile(r"^\s*BEGIN\s+TRANSACTION\b(?!\s+READ\s+ONLY)", re.IGNORECASE)
_TX_END = re.compile(r"^\s*(?:COMMIT|ROLLBACK)\b", re.IGNORECASE)


_OWNED = r"(?: AND \1\.owner_id = \$\w+)?"
_KEYED_WRITES = (
    (re.compile(r"^MATCH \((\w+):ChunkVec\) WHERE \1\.chunk_id = \$(\w+)" + _OWNED
                + r" DETACH DELETE \1$"), "parents"),
    (re.compile(r"^MATCH \((\w+):(?:ChunkVec|Chunk)\) WHERE \1\.doc_id = \$(\w+)" + _OWNED
                + r" DETACH DELETE \1$"), "docs"),
    (re.compile(r"^MERGE \((\w+):Chunk \{chunk_id: \$(\w+)\}\) SET (?:\1\.\w+ = (?:\$\w+|\d+), )*"
                r"\1\.\w+ = (?:\$\w+|\d+)$"), "parents"),
    (re.compile(r"^MATCH \((\w+):NodeVec\) WHERE \1\.vec_id IN \$(\w+) DELETE \1$"), "ids"),
)
_UNCHANGED_WRITES = (
    re.compile(r"^MATCH \((\w+):Chunk\) WHERE \1\.doc_id = \$\w+" + _OWNED
               + r" SET \1\.source_file = \$\w+$"),
)
_CHUNK_VEC_MERGE = re.compile(
    r"^MERGE \((\w+):ChunkVec \{vec_id: \$(\w+)\}\) SET \1\.chunk_id = \$(\w+), "
    r"(?:\1\.\w+ = \$\w+, )*\1\.\w+ = \$\w+$")
_NODE_VEC_UNWIND = re.compile(
    r"^UNWIND \$(\w+) AS (\w+) CREATE \(:NodeVec \{vec_id: \2\.(\w+), [^{}()]*\}\)$")


def _key_values(value):
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set, frozenset)) and all(isinstance(v, str) for v in value):
        return list(value)
    return None


def _matrix_keys(query: str, parameters):
    if not isinstance(query, str):
        return None
    params = parameters if isinstance(parameters, dict) else {}
    text = " ".join(query.split())
    if any(p.match(text) for p in _UNCHANGED_WRITES):
        return {"ids": frozenset(), "parents": frozenset(), "docs": frozenset()}
    spec = {"ids": set(), "parents": set(), "docs": set()}
    m = _CHUNK_VEC_MERGE.match(text)
    if m:
        vid, cid = _key_values(params.get(m.group(2))), _key_values(params.get(m.group(3)))
        if not vid or not cid:
            return None
        spec["ids"].update(vid)
        spec["parents"].update(cid)
        return {k: frozenset(v) for k, v in spec.items()}
    m = _NODE_VEC_UNWIND.match(text)
    if m:
        rows = params.get(m.group(1))
        if not isinstance(rows, list) or not all(
                isinstance(r, dict) and isinstance(r.get(m.group(3)), str) for r in rows):
            return None
        spec["ids"].update(r[m.group(3)] for r in rows)
        return {k: frozenset(v) for k, v in spec.items()}
    for pattern, field in _KEYED_WRITES:
        m = pattern.match(text)
        if m:
            values = _key_values(params.get(m.group(2)))
            if values is None:
                return None
            spec[field].update(values)
            return {k: frozenset(v) for k, v in spec.items()}
    return None


def _matrix_touch(query: str, parameters):
    tables = []
    if _NODE_VEC_TABLE.search(query):
        tables.append("NodeVec")
    if _CHUNK_TABLE.search(query):
        tables.append("ChunkVec")
    if not tables:
        return None
    keys = _matrix_keys(query, parameters) if len(tables) == 1 else None
    return (tuple(tables), _owners_of(parameters), keys)


_MATRIX_LOG_MAX = 1024
_matrix_log: dict = {}


def _log_change(key, gen, keys) -> None:
    log = _matrix_log.get(key)
    if log is None:
        log = _matrix_log[key] = collections.deque(maxlen=_MATRIX_LOG_MAX)
    log.append((gen, keys))


def _bump_matrix_generation(tables, owners, keys=None) -> None:
    with _vector_generation_lock:
        for t in tables:
            _table_total[t] += 1
            _log_change((t, None), _table_total[t], keys if owners is not None else None)
            if owners is None:
                _table_wide[t] += 1
            else:
                for o in owners:
                    _owner_generation[(t, o)] += 1
                    _log_change((t, o), _owner_generation[(t, o)], keys)
    vec_matrix.forget_disk(tables, owners)


def matrix_generation(table: str, owner=None):
    if owner is None:
        return ("all", _table_total[table])
    return (_table_wide[table], _owner_generation[(table, owner)])


def matrix_changes(table: str, owner, since, now):
    if not (isinstance(since, tuple) and isinstance(now, tuple) and len(since) == len(now) == 2):
        return None
    if since[0] != now[0]:
        return None
    lo, hi = since[1], now[1]
    if not (isinstance(lo, int) and isinstance(hi, int)) or hi < lo:
        return None
    with _vector_generation_lock:
        entries = [(g, k) for g, k in _matrix_log.get((table, owner), ()) if lo < g <= hi]
    if len(entries) != hi - lo:
        return None
    merged = {"ids": set(), "parents": set(), "docs": set()}
    for _, keys in entries:
        if keys is None:
            return None
        for field in merged:
            merged[field].update(keys.get(field) or ())
    return merged


def vector_generation() -> int:
    return _vector_generation


def node_vector_generation() -> int:
    return _node_vector_generation




def _bump_vector_generation(node_mirror: bool = False) -> None:
    global _vector_generation, _node_vector_generation
    with _vector_generation_lock:
        _vector_generation += 1
        if node_mirror:
            _node_vector_generation += 1


def _forget_prepared(raw) -> None:
    cache = getattr(raw, "_pybind_implicit_prepared_cache", None)
    if not cache:
        return
    lock = getattr(raw, "_prepared_cache_lock", None)
    if lock is None:
        cache.clear()
        return
    with lock:
        cache.clear()


class _Conn:
    def __init__(self, raw, family: "weakref.WeakSet | None" = None):
        self._raw = raw
        self._family = family
        if family is not None:
            family.add(self)

    reader = False
    _tx_touched = None

    def execute(self, query, parameters=None):
        try:
            with request_timing.measure("db_execute"):
                if parameters:
                    return self._raw.execute(query, parameters)
                return self._raw.execute(query)
        except Exception:
            if parameters:
                _forget_prepared(self._raw)
            raise
        finally:
            if isinstance(query, str) and _DDL_STMT.match(query):
                for c in list(self._family or (self,)):
                    _forget_prepared(c._raw)
            if isinstance(query, str) and _VEC_TABLE.search(query) and _VEC_WRITE.search(query):
                _bump_vector_generation(node_mirror=bool(_NODE_VEC_TABLE.search(query)))
            if isinstance(query, str):
                self._track_matrix(query, parameters)

    def _track_matrix(self, query, parameters) -> None:
        if _TX_BEGIN.match(query):
            self._tx_touched = []
            return
        if _TX_END.match(query):
            touched, self._tx_touched = self._tx_touched or [], None
            for touch in touched:
                _bump_matrix_generation(*touch)
            return
        if not _VEC_WRITE.search(query):
            return
        touch = _matrix_touch(query, parameters)
        if touch is None:
            return
        if self._tx_touched is not None:
            self._tx_touched.append(touch)
            vec_matrix.forget_disk(touch[0], touch[1])
            return
        _bump_matrix_generation(*touch)

    def __getattr__(self, name):
        return getattr(self._raw, name)


def _open_connection(drv, db, family=None) -> _Conn:
    with request_timing.measure("connection_open"):
        raw = drv.Connection(db)
    try:
        with request_timing.measure("connection_config"):
            raw.execute(f"CALL enable_cached_prepared_statement='{_PLAN_CACHE_SCOPE}'")
    except Exception as exc:
        if _PLAN_CACHE_SCOPE != "BOTH" and _plan_cache_switch_exists(drv):
            raise RuntimeError(
                f"계획 캐시를 {_PLAN_CACHE_SCOPE} 로 내리지 못했다(검색이 세그폴트한다): "
                f"{_driver_error_text(exc)}") from exc
    return _Conn(raw, family)


def _plan_cache_switch_exists(drv) -> bool:
    ver = str(getattr(drv, "__version__", "") or "")
    try:
        parts = tuple(int(p) for p in ver.split(".")[:3])
    except ValueError:
        return True
    return parts >= (0, 20, 2)


def _driver_kwargs(cfg) -> dict:
    kwargs: dict = {}
    if getattr(cfg, "max_db_size", 0):
        kwargs["max_db_size"] = int(cfg.max_db_size)
    if getattr(cfg, "buffer_pool_mb", 0):
        kwargs["buffer_pool_size"] = int(cfg.buffer_pool_mb) * 1024 * 1024
    if getattr(cfg, "checkpoint_threshold_mb", 0):
        kwargs["checkpoint_threshold"] = int(cfg.checkpoint_threshold_mb) * 1024 * 1024
    wal_tolerant = truthy(os.environ.get("VINC_WAL_REPLAY_TOLERANT"))
    kwargs["throw_on_wal_replay_failure"] = not wal_tolerant
    return kwargs

def copy_synced(src: str, dst: str, *, follow_symlinks: bool = True) -> str:
    from .synced_copy import copy_file, safe_copystat
    copy_file(src, dst)
    safe_copystat(src, dst, follow_symlinks=follow_symlinks)
    return dst


_FROZEN_WAL_SUFFIX = ".wal.checkpoint"
_SHADOW_SUFFIX = ".shadow"


def _unfinished_checkpoint(src: str) -> list[str]:
    return [src + s for s in (_FROZEN_WAL_SUFFIX, _SHADOW_SUFFIX) if os.path.exists(src + s)]


def _stale_checkpoint_marker_note(data_dir: str, exc: BaseException) -> str:
    frozen = data_dir + _FROZEN_WAL_SUFFIX
    shadow = data_dir + _SHADOW_SUFFIX
    if not os.path.exists(frozen) or os.path.exists(shadow):
        return ""
    text = _driver_error_text(exc)
    if "Cannot open file" not in text or os.path.basename(shadow) not in text:
        return ""
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    aside = f"{frozen}.stale-{stamp}"
    try:
        os.replace(frozen, aside)
    except OSError as err:
        return (f"checkpoint marker '{frozen}' outlived its shadow file and could not be "
                f"set aside ({type(err).__name__}: {err})")
    return (f"checkpoint marker '{frozen}' outlived its shadow file (the engine already "
            f"applied that checkpoint); set aside as '{aside}' and reopening")


def _stable_ext_dir() -> str:
    import os
    import pathlib
    try:
        ver = getattr(__import__("ladybug"), "__version__", "") or "unknown"
    except Exception:   # noqa: BLE001 — 드라이버 미설치면 어차피 여기까지 안 온다
        ver = "unknown"
    return str(pathlib.Path.home() / ".vinc" / "lbug_extensions" / str(ver))


def _mirror_to_stable(src: str, fname: str) -> str:
    import os
    import shutil
    try:
        dstdir = _stable_ext_dir()
        os.makedirs(dstdir, exist_ok=True)
        dst = os.path.join(dstdir, fname)
        if not (os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src)):
            tmp = f"{dst}.{os.getpid()}.part"
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        return dst
    except Exception:   # noqa: BLE001 — 읽기전용 홈·디스크 부족 등
        return src


_WAL_SCANNED: set[str] = set()

_WAL_VOLATILE_EXT_RE = re.compile(
    rb"[^\x00-\x1f]{0,400}_MEI[^\x00-\x1f]{0,300}\.lbug_extension")


def _volatile_wal_note(data_dir: str) -> str:
    wal = data_dir + ".wal"
    try:
        if not os.path.exists(wal):
            return ""
        with open(wal, "rb") as fh:
            blob = fh.read()
    except Exception:   # noqa: BLE001 — 진단이 열기를 막지 않는다
        return ""
    seen: list[str] = []
    for m in _WAL_VOLATILE_EXT_RE.finditer(blob):
        p = m.group(0).decode("utf-8", "replace")
        if p not in seen:
            seen.append(p)
    if not seen:
        return ""
    gone = [p for p in seen if not os.path.exists(p)]
    if gone:
        head = f"WAL 이 이미 사라진 확장 경로를 가리킨다(기록 {len(seen)}건 중 유실 {len(gone)}건)"
        fix = (f"복구: 그 경로에 확장 파일을 되살리거나(비손실), "
               f"'{wal}' 을 지운다(체크포인트 안 된 쓰기 유실).")
    else:
        head = f"WAL 이 휘발성 확장 경로를 물고 있다(기록 {len(seen)}건)"
        fix = "지금 정상 종료를 한 번 하면 체크포인트가 이 기록을 지운다."
    return (f"{head}: {(gone or seen)[0]} · 패키징본이 급사하며 남긴 "
            f"'_MEI<랜덤>' 경로다. {fix}")


def _bundled_ext_path(ext: str) -> str | None:
    import os
    import sys
    fname = f"lib{ext}.lbug_extension"
    cands: list[tuple[str, bool]] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append((os.path.join(meipass, "lbug_extensions"), True))
    envdir = os.environ.get("VINC_LBUG_EXT_DIR")
    if envdir:
        cands.append((envdir, False))
    try:
        cands.append(
            (os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "lbug_extensions"), False))
    except Exception:
        pass
    for d, volatile in cands:
        p = os.path.join(d, fname)
        if os.path.exists(p):
            if volatile:
                p = _mirror_to_stable(p, fname)
            return p.replace("\\", "/")
    return None


_ANSI_FALLBACKS: tuple[str, ...] = ("mbcs",) if os.name == "nt" else ()


def _decode_native(raw) -> str:
    if not isinstance(raw, (bytes, bytearray)):
        return str(raw)
    import locale
    cands = ["utf-8", locale.getpreferredencoding(False), *_ANSI_FALLBACKS]
    for enc in cands:
        if not enc:
            continue
        try:
            return bytes(raw).decode(enc).strip()
        except (UnicodeDecodeError, LookupError):
            continue
    return bytes(raw).decode("utf-8", "replace").strip()


def _driver_error_text(exc: BaseException) -> str:
    cur: BaseException | None = exc
    for _ in range(5):
        if cur is None:
            break
        if isinstance(cur, UnicodeDecodeError):
            return (f"{_decode_native(cur.object)} "
                    f"[드라이버가 {cur.encoding} 로 디코드하지 못해 버린 원문을 복원함]")
        cur = cur.__cause__ or cur.__context__
    return str(exc)


_CHUNK_FILTER_KEYS = CHUNK_FILTER_KEYS
_filter_clause = filter_clause
_Result = Result


EXCLUSIVE_WAIT_S = 30.0
SHARED_WAIT_S = 60.0
REQUEST_WAIT_S = 5.0
SHARED_BATCH_S = 1.0


class DdlGuardTimeout(TimeoutError):
    pass


class _DdlGuard:
    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._owner = None
        self._depth = 0
        self._waiting = 0
        self._gen = 0
        self._batch = 0
        self._local = threading.local()

    def _mine(self) -> int:
        return getattr(self._local, "n", 0)

    def _retake(self, n: int) -> None:
        if n:
            self._cond.wait_for(lambda: self._owner is None)
            self._readers += n
            self._local.n = n

    @contextmanager
    def shared(self, timeout: float | None = None):
        me = threading.get_ident()
        if self._owner == me:
            yield
            return
        batched = False
        with self._cond:
            gen = self._gen
            if not self._mine() and not self._cond.wait_for(
                    lambda: self._owner is None and (not self._waiting or self._gen != gen),
                    SHARED_WAIT_S if timeout is None else timeout):
                raise DdlGuardTimeout("store busy: index/schema DDL held the store "
                                      f"longer than {SHARED_WAIT_S if timeout is None else timeout}s")
            if self._waiting and not self._mine():
                batched = True
                self._batch += 1
            self._readers += 1
            self._local.n = self._mine() + 1
        try:
            yield
        finally:
            with self._cond:
                if batched:
                    self._batch -= 1
                self._readers -= 1
                self._local.n -= 1
                if not self._readers:
                    self._cond.notify_all()

    @contextmanager
    def exclusive(self, timeout: float | None = None):
        me = threading.get_ident()
        with self._cond:
            if self._owner == me:
                self._depth += 1
                held = None
            else:
                held = self._mine()
                self._readers -= held
                self._local.n = 0
                self._waiting += 1
                deadline = time.monotonic() + (EXCLUSIVE_WAIT_S if timeout is None else timeout)
                try:
                    while True:
                        left = deadline - time.monotonic()
                        ok = self._cond.wait_for(
                            lambda: self._owner is None and not self._readers,
                            max(0.0, min(SHARED_BATCH_S, left)))
                        if ok or left <= SHARED_BATCH_S:
                            break
                        if not self._batch:
                            self._gen += 1
                            self._cond.notify_all()
                finally:
                    self._waiting -= 1
                if not ok:
                    self._cond.notify_all()
                    self._retake(held)
                    raise DdlGuardTimeout(
                        "index/schema DDL could not get the store alone within "
                        f"{EXCLUSIVE_WAIT_S if timeout is None else timeout}s "
                        f"({self._readers} statements still reading)")
                self._owner, self._depth = me, 1
        since = time.monotonic() if held is not None else None
        try:
            yield
        finally:
            with self._cond:
                self._depth -= 1
                if not self._depth:
                    self._owner = None
                    self._retake(held or 0)
                    self._cond.notify_all()
            if since is not None:
                WRITE_WAITS.ddl_held((time.monotonic() - since) * 1000.0)


DDL_GUARD = _DdlGuard()





def _exclusive_ddl(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        with DDL_GUARD.exclusive():
            return fn(*a, **kw)
    return wrapper


def _batched_exec(batch: Batch, conn, query: str, params, raw: bool = False) -> list[dict]:
    batch.check()
    batch.statements += 1
    try:
        return _exec_to_dicts(conn, query, params, raw=raw)
    except Exception as exc:
        batch.fail(exc)
        raise


class _Session:
    def __init__(self, conn, guard=None, batch=None):
        self._conn = conn
        self._guard = guard
        self._batch = batch

    def run(self, cypher: str, **params):
        if self._guard is not None:
            self._guard(cypher)
        b = self._batch() if self._batch is not None else None
        if b is None:
            return Result(_exec_to_dicts(self._conn, cypher, params or None))
        return Result(_batched_exec(b, self._conn, cypher, params or None))

    def close(self):
        pass


class _ReaderView(ContractReads):
    scoped_chunk_search = True
    schema_version_seen: int | None = None
    capabilities = frozenset({"ensure_search_indexes", "exact_search",
                              "reach", "path", "neighbors", "explain", "profile", "search"})

    @property
    def _topic_conversion_terminals(self):
        return topic_conversion_guard.terminals(self._b)

    def __init__(self, backend: "EmbeddedBackend", conn, writer=None):
        self._b = backend
        self._conn = conn
        self._writer = writer
        self._request_guard = None

    def _enter_request_guard(self):
        guard = request_timing.wait("ddl_shared_wait", DDL_GUARD.shared(timeout=REQUEST_WAIT_S))
        guard.__enter__()
        self._request_guard = guard

    def _leave_request_guard(self):
        guard, self._request_guard = self._request_guard, None
        if guard is not None:
            guard.__exit__(None, None, None)

    @contextmanager
    def request_read_scope(self):
        self._enter_request_guard()
        try:
            yield
        finally:
            self._leave_request_guard()

    @contextmanager
    def graph_snapshot_scope(self, control):
        self._graph_control = control
        begun = False
        try:
            self._run_on_conn("BEGIN TRANSACTION READ ONLY", None)
            begun = True
            yield
            control.check()
        finally:
            self._graph_control = None
            self._conn.set_query_timeout(0)
            if begun:
                self._run_on_conn("ROLLBACK", None)

    def _at_write_point(self, label: str, fn, timeout: float):
        if self._writer is None:
            return fn()
        held = self._request_guard is not None
        if held:
            self._leave_request_guard()
        try:
            return self._writer(label, fn, timeout)
        finally:
            if held:
                self._enter_request_guard()

    def run(self, query: str, params: dict | None = None, *, raw: bool = False) -> list[dict]:
        if is_write(query):
            raise ReadOnlyError("write refused on a reader view; send it through the write point")
        return self._run_on_conn(query, params, raw=raw)

    def _run_on_conn(self, query: str, params: dict | None, *, raw: bool = False) -> list[dict]:
        control = getattr(self, "_graph_control", None)
        if control is not None:
            control.check()
            self._conn.set_query_timeout(max(1, int(control.remaining() * 1000)))
        rows = _exec_to_dicts(self._conn, query, params or None, raw=raw)
        if control is not None:
            control.check()
        return rows

    def fulltext_search(self, text, top_k, filters=None) -> list[dict]:
        return self._b.fulltext_search(text, top_k, filters, conn=self._conn)

    def exact_search(self, terms, top_k, filters=None) -> list[dict]:
        return self._b.exact_search(terms, top_k, filters, conn=self._conn)

    def vector_search(self, embedding, top_k, filters=None) -> list[dict]:
        return self._b.vector_search(embedding, top_k, filters, conn=self._conn)

    def chunk_vector_distances(self, chunk_ids, embedding) -> dict[str, float]:
        return self._b.chunk_vector_distances(chunk_ids, embedding, conn=self._conn)

    def node_vector_search(self, embedding, top_k, *, owner=None,
                           use_index: bool = False, kinds=None) -> list[dict]:
        return self._b.node_vector_search(embedding, top_k, owner=owner,
                                          conn=self._conn, use_index=use_index, kinds=kinds)

    def validate_node_vector_hits(self, hits, *, owner=None):
        return self._b.validate_node_vector_hits(hits, owner=owner, conn=self._conn)

    def node_vector_count(self, *, owner=None):
        return self._b.node_vector_count(owner=owner, conn=self._conn)

    def ensure_search_indexes(self, *, dim: int | None = None) -> dict:
        if getattr(self._b, "fts_index_remnant", False):
            raise FtsIndexRemnant(EmbeddedBackend._remnant_note("Chunk"), table="Chunk")
        return self._at_write_point(
            "search.index", lambda: self._b.ensure_search_indexes(dim=dim) or {}, 60.0)



    @property
    def fts_index_remnant(self) -> bool:
        return getattr(self._b, "fts_index_remnant", False)

    def graph_algo(self, algo: str, **kw) -> list[dict]:
        out = self._at_write_point(
            "graph.algo", lambda: {"rows": self._b.graph_algo(algo, **kw)}, 60.0)
        return out.get("rows") or []

    def close(self) -> None:
        c, self._conn = self._conn, None
        if c is None:
            return
        try:
            c.close()
        except Exception:
            pass
        finally:
            self._leave_request_guard()


def _dates_as_text(value):
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, dict):
        if not any(isinstance(v, (_dt.date, dict)) for v in value.values()):
            return value
        return {k: _dates_as_text(v) for k, v in value.items()}
    return value


def _exec_to_dicts(conn, cypher: str, params: dict | None, *, raw: bool = False) -> list[dict]:
    out: list[dict] = []
    with request_timing.wait("ddl_shared_wait", DDL_GUARD.shared()):
        res = conn.execute(cypher, params) if params else conn.execute(cypher)
        results = res if isinstance(res, list) else [res]
        if request_timing.active():
            for r in results:
                for phase, getter in (("db_compile", "get_compiling_time"),
                                      ("db_native_exec", "get_execution_time")):
                    try:
                        request_timing.observe(phase, getattr(r, getter)())
                    except Exception:
                        pass
        with request_timing.measure("db_fetch"):
            for r in results:
                try:
                    cols = r.get_column_names()
                except Exception:
                    cols = None
                while r.has_next():
                    row = r.get_next()
                    out.append(dict(zip(cols, row)) if cols else {"_": row})
    if not raw:
        out = [_dates_as_text(row) for row in out]
    if pkns.enabled() and not raw:
        with request_timing.measure("db_decode"):
            out = [pkns.strip_deep(row) for row in out]
    return out


class EmbeddedBackend(ContractReads):
    last_open_error: str = ""
    read_only: bool = False

    def __init__(self, db, conn, driver_name: str, cfg: StoreConfig):
        self._db = db
        self._conn = conn
        self._batches = BatchSlot()
        self._manual_tx = threading.local()
        self.driver_name = driver_name
        self._cfg = cfg
        self._topic_conversion_guard = topic_conversion_guard.enabled_by_env()
        if not self._topic_conversion_guard and db is not None:
            try:
                self._topic_conversion_guard = bool(_exec_to_dicts(conn,
                    "MATCH (m:_SyncMeta) WHERE m.key STARTS WITH 'topic-conversion:' RETURN m.key AS key LIMIT 1",
                    None, raw=True))
            except Exception as exc:
                text = str(exc).lower()
                if "_syncmeta" not in text or not any(s in text for s in ("does not exist", "cannot find table", "not found")):
                    raise
        self._exts: set[str] = set()
        self._ext_failed: dict[str, str] = {}
        self._vec_cache = vec_matrix.VecMatrixCache(
            self._vec_matrix_batches, matrix_generation, changes=matrix_changes,
            fetch=self._vec_matrix_rows, disk=self._vec_matrix_disk(cfg) if db is not None else None)
        self._remnants: set[str] = set()
        self._conns: "weakref.WeakSet" = weakref.WeakSet()
        self.runtime_stamps: dict = {}
        self.mirror_models: dict = {}
        self._lex_ready: bool | None = None
        self._fts_recovery_path: str | None = None

    @classmethod
    def open(cls, cfg: StoreConfig, *, read_only: bool = False) -> "EmbeddedBackend | None":
        data_dir = cfg.data_dir or os.path.join(os.getcwd(), "vinc_store")
        drv, name = import_driver()
        if drv is None:
            return None
        os.makedirs(os.path.dirname(data_dir) or ".", exist_ok=True)
        wal_note = ""
        if data_dir not in _WAL_SCANNED:
            _WAL_SCANNED.add(data_dir)
            wal_note = _volatile_wal_note(data_dir)
        kwargs = _driver_kwargs(cfg)
        if read_only:
            kwargs["read_only"] = True
        try:
            recovery = data_dir + ".fts-replay-pending"
            try:
                replay = os.path.getsize(data_dir + ".wal") > 0
            except FileNotFoundError:
                replay = False
            if replay:
                with open(recovery, "a", encoding="utf-8") as marker:
                    marker.flush()
                    os.fsync(marker.fileno())
                if os.name != "nt":
                    fd = os.open(os.path.dirname(os.path.abspath(recovery)), os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            try:
                db = drv.Database(data_dir, **kwargs)
            except Exception as first:
                note = _stale_checkpoint_marker_note(data_dir, first)
                if not note:
                    raise
                print(f"[embedded_backend] {note}", file=sys.stderr, flush=True)
                db = drv.Database(data_dir, **kwargs)
            family = weakref.WeakSet()
            conn = _open_connection(drv, db, family)
        except Exception as exc:
            cls.last_open_error = f"{type(exc).__name__}: {_driver_error_text(exc)}"
            if wal_note:
                cls.last_open_error += f" | {wal_note}"
            if emit_open_failure.get():
                print(f"[embedded_backend] store open failed: {cls.last_open_error}",
                      file=sys.stderr, flush=True)
            return None
        cls.last_open_error = ""
        if wal_note:
            print(f"[embedded_backend] ⚠ {wal_note}", file=sys.stderr, flush=True)
        backend = cls(db, conn, name, cfg)
        backend.read_only = bool(read_only)
        backend._conns = family
        backend._fts_recovery_path = recovery if os.path.exists(recovery) else None
        return backend

    @contextmanager
    def session(self):
        session = _Session(self._conn, guard=self._refuse_remnant_write, batch=self.current_batch)
        try:
            yield session
        finally:
            session.close()

    def current_batch(self) -> Batch | None:
        return self._batches.get()

    def in_manual_transaction(self) -> bool:
        return bool(getattr(self._manual_tx, "open", False))

    @contextmanager
    def write_batch(self):
        outer = self._batches.get()
        if outer is not None:
            yield outer
            return
        batch = Batch()
        self._conn.execute("BEGIN TRANSACTION")
        self._batches.set(batch)
        committed = False
        try:
            yield batch
            if batch.broken is None:
                flush(self, batch, lambda q, p: self.run(q, p))
                self._conn.execute("COMMIT")
                committed = True
        finally:
            self._batches.set(None)
            if not committed:
                try:
                    self._conn.execute("ROLLBACK")
                except Exception:   # noqa: BLE001 — 실패한 문장이 이미 되돌렸으면 '활성 트랜잭션 없음'이다
                    pass

    def tx(self, read_only: bool = False) -> EmbeddedTx:
        return EmbeddedTx(self, read_only=read_only or self.read_only)

    def _run_in_tx(self, query: str, params: dict | None) -> list[dict]:
        if self.read_only and is_write(query):
            raise ReadOnlyError("write refused on a read-only store")
        self._refuse_remnant_write(query)
        return _exec_to_dicts(self._conn, query, params or None)

    def run(self, query: str, params: dict | None = None, *, conn=None,
            raw: bool = False) -> list[dict]:
        if self.read_only and is_write(query):
            raise ReadOnlyError("write refused on a read-only store")
        self._refuse_remnant_write(query)
        batch = self._batches.get() if conn is None or conn is self._conn else None
        if batch is None and (conn is None or conn is self._conn):
            head = query.lstrip()[:20].upper()
            if head.startswith("BEGIN TRANSACTION"):
                self._manual_tx.open = True
            elif head.startswith(("COMMIT", "ROLLBACK")):
                self._manual_tx.open = False
        if batch is not None:
            return _batched_exec(batch, self._conn, query, params or None, raw=raw)
        return _exec_to_dicts(conn or self._conn, query, params or None, raw=raw)

    _WRITE_CLAUSE = re.compile(r"\b(?:CREATE|MERGE|SET|DELETE|REMOVE|COPY)\b", re.IGNORECASE)

    def _refuse_remnant_write(self, query: str) -> None:
        if not self._remnants:
            return
        for table in self._remnants:
            if re.search(rf"(?::\s*|\bCOPY\s+){table}\b", query, re.IGNORECASE) \
                    and self._WRITE_CLAUSE.search(query):
                raise self._remnant_error(table)

    def reader_view(self, *, writer=None) -> "_ReaderView":
        drv, _ = import_driver()
        conn = _open_connection(drv, self._db, self._conns)
        conn.reader = True
        return _ReaderView(self, conn, writer=writer)

    def _exec_idem(self, stmt: str) -> None:
        try:
            self._conn.execute(stmt)
        except Exception as exc:
            if "already" not in str(exc).lower():
                raise

    _USER_DATA_TABLES = (
        "Concept", "Record", "Episode", "Decision", "Bridge", "Entity", "Chunk", "_DocMeta",
    )

    def _existing_tables(self) -> set[str]:
        rows = _exec_to_dicts(self._conn, "CALL SHOW_TABLES() RETURN name AS n", None)
        return {str(r.get("n") or "") for r in rows}

    def _has_user_data(self, tables: set[str] | None = None) -> bool:
        present = self._existing_tables() if tables is None else tables
        for tbl in self._USER_DATA_TABLES:
            if tbl in present:
                rows = _exec_to_dicts(self._conn, f"MATCH (n:{tbl}) RETURN 1 AS x LIMIT 1", None)
                if rows:
                    return True
        return False

    def _schema_version(self) -> int:
        tables = self._existing_tables()
        if "_SchemaMeta" not in tables:
            if self._has_user_data(tables):
                raise RuntimeError(
                    "cannot read schema_version: _SchemaMeta table is absent on a populated store"
                )
            return 0
        rows = self.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' "
                        "RETURN m.value AS v")
        if rows and rows[0].get("v") not in (None, ""):
            return int(rows[0]["v"])
        if self._has_user_data(tables):
            raise RuntimeError(
                "cannot read schema_version: _SchemaMeta has no schema_version row on a populated store"
            )
        return 0

    @_exclusive_ddl
    def migrate(self, *, dim: int) -> dict:
        cur = self._schema_version()
        has_data = self._has_user_data()
        backup = ""
        if cur < SCHEMA_VERSION and has_data:
            backup = self._backup_before_migration(cur)
        rekeying = 0 < cur < NODE_VEC_REKEY_VERSION
        if rekeying:
            drop_idx_stmt = f"CALL DROP_VECTOR_INDEX('NodeVec','{self._NODE_VEC_INDEX}')"
            try:
                self._load_ext("vector")
                self._conn.execute(drop_idx_stmt)
            except Exception as exc:
                print(f"vinc-store: migrate skipped ({drop_idx_stmt}): "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            drop_tbl_stmt = "DROP TABLE NodeVec"
            try:
                self._conn.execute(drop_tbl_stmt)
            except Exception as exc:
                print(f"vinc-store: migrate skipped ({drop_tbl_stmt}): "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        for stmt in render_embedded_ddl(dim=dim):
            self._exec_idem(stmt)
        if rekeying and not self._node_vec_rekeyed():
            print("vinc-store: ⚠ NodeVec 재키잉 실패 — 옛 기본키가 남아 있다. 스키마"
                  " 버전을 올리지 않는다(다음 기동이 다시 시도한다). 의미 팔은 그동안"
                  " 빈 목록을 낸다.", file=sys.stderr, flush=True)
            rekeying = False
            target = cur
        else:
            target = SCHEMA_VERSION
        for stmt in migration_statements(cur):
            self._exec_idem(stmt)
        path_report: dict = {}
        if cur < VALIDITY_PRECISION_VERSION:
            from store import path_index as _pidx
            path_report = _pidx.backfill(self)
            if path_report.get("unparsed"):
                print("vinc-store: validity values that are not dates (kept as written): "
                      + _pidx.report_text(path_report["unparsed"]), file=sys.stderr, flush=True)
            if path_report.get("stamped"):
                print("vinc-store: validity values with a time of day (compared by day): "
                      + _pidx.report_text(path_report["stamped"]), file=sys.stderr, flush=True)
        if cur < VALIDITY_STRINGS_DROP_VERSION:
            from store import path_index as _pidx
            _pidx.strip_decision_validity_props(self)
        if cur < ENTITY_TYPES_VERSION:
            from store.entity_types import backfill as _et_backfill
            _et_backfill(self)
        backfilled = 0
        if cur < EPISODE_TIME_BACKFILL_VERSION:
            backfilled = backfill_episode_time_fields(self)
        domain_links = 0
        if cur < DOMAIN_HIERARCHY_VERSION:
            from store.domain_hierarchy import backfill as _dh_backfill
            domain_links = int(_dh_backfill(self).get("linked") or 0)
        dropped = drop_statements(cur, target)
        if dropped:
            if 0 < cur < VALIDITY_STRINGS_DROP_VERSION - 1:
                self.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = $v",
                         {"v": str(VALIDITY_STRINGS_DROP_VERSION - 1)})
            self._conn.execute("CHECKPOINT")
            for stmt in dropped:
                self._conn.execute(stmt)
            self._conn.execute("CHECKPOINT")
        if cur < target:
            self.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = $v",
                     {"v": str(target)})
        self.schema_version_seen = max(cur, target)
        from . import identifiers as _ididx
        _ididx.mark_ready_if_empty(self)
        lex_fresh = False
        for _e in ("fts", "vector"):
            try:
                self._load_ext(_e)
            except Exception as exc:
                print(f"vinc-store: migrate skipped (LOAD EXTENSION {_e}): "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        self._lex_ready = None
        if not self.lex_ready() and "fts" in self._exts:
            count_stmt = "MATCH (c:Chunk) RETURN count(c) AS c"
            try:
                empty = int(self.run(count_stmt)[0]["c"]) == 0
            except Exception as exc:
                print(f"vinc-store: migrate skipped ({count_stmt}): "
                      f"{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                empty = False
            if empty:
                self._drop_index(f"CALL DROP_FTS_INDEX('Chunk','{self._FTS_INDEX}')",
                                 "Chunk FTS 색인")
                self._set_lex_ready()
                lex_fresh = True
        doc_pkns_report = None
        if pkns.enabled():
            from .doc_pkns_migrate import migrate_doc_pkns
            doc_pkns_report = migrate_doc_pkns(self, apply=True)
            if doc_pkns_report.get("migrated"):
                print(f"vinc-store: doc_pkns migrated in {doc_pkns_report.get('elapsed_s')}s "
                      f"(docs={doc_pkns_report['after']['_DocMeta']}, "
                      f"chunks={doc_pkns_report['after']['Chunk']}, "
                      f"vecs={doc_pkns_report['after']['ChunkVec']})",
                      file=sys.stderr, flush=True)
        return {"migrated_from": cur, "migrated_to": target,
                "episode_time_backfilled": backfilled,
                "domain_links_backfilled": domain_links,
                "backup": backup, "path_index": path_report, "columns_dropped": len(dropped),
                "lex_index_fresh": lex_fresh, "doc_pkns": doc_pkns_report}

    def _backup_before_migration(self, cur: int) -> str:
        from .synced_copy import copy_tree
        src = self._cfg.data_dir
        if not src or not os.path.exists(src):
            return ""
        try:
            self._conn.execute("CHECKPOINT")
        except Exception as exc:
            print(f"vinc-store: pre-migration CHECKPOINT skipped: {exc}", file=sys.stderr, flush=True)
        dest = f"{src.rstrip('/')}.v{cur}-backup-{time.strftime('%Y%m%dT%H%M%S')}"
        if os.path.isdir(src):
            copy_tree(src, dest, copy_function=copy_synced)
        else:
            copy_synced(src, dest)
            if os.path.exists(src + ".wal"):
                copy_synced(src + ".wal", dest + ".wal")
        print(f"vinc-store: backed up schema v{cur} store to {dest}", file=sys.stderr, flush=True)
        return dest

    def lex_ready(self) -> bool:
        if self._lex_ready is None:
            try:
                rows = self.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                                {"k": LEX_INDEX_KEY})
                self._lex_ready = bool(rows) and rows[0].get("v") == "ready"
            except Exception:
                return False
        return bool(self._lex_ready)

    def _set_lex_ready(self) -> None:
        self.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = 'ready'", {"k": LEX_INDEX_KEY})
        self._lex_ready = True

    def _fts_columns(self) -> list[str]:
        return ["lex"] if self.lex_ready() else ["text"]

    @_exclusive_ddl
    def migrate_lex_index(self, *, batch: int = 200, force: bool = False) -> dict:
        if self.lex_ready() and not force:
            return {"migrated": False, "reason": "already ready"}
        from .lexical import lex_text
        t0 = time.perf_counter()
        self._load_ext("fts")
        self._drop_index(f"CALL DROP_FTS_INDEX('Chunk','{self._FTS_INDEX}')", "Chunk FTS 색인")
        where = "" if force else " WHERE coalesce(c.lex, '') = ''"
        rows = self.run(f"MATCH (c:Chunk){where} RETURN c.chunk_id AS id, c.text AS text", raw=True) or []
        for i in range(0, len(rows), max(1, int(batch))):
            part = [{"id": r["id"], "lex": lex_text(r.get("text") or "")}
                    for r in rows[i:i + batch]]
            self.run("UNWIND $rows AS r MATCH (c:Chunk {chunk_id: r.id}) SET c.lex = r.lex",
                     {"rows": part})
        t1 = time.perf_counter()
        self._conn.execute(f"CALL CREATE_FTS_INDEX('Chunk','{self._FTS_INDEX}',['lex'])")
        t2 = time.perf_counter()
        self._set_lex_ready()
        return {"migrated": True, "backfilled": len(rows),
                "backfill_s": round(t1 - t0, 2), "index_s": round(t2 - t1, 2)}

    def _node_vec_rekeyed(self) -> bool:
        try:
            self.run("MATCH (n:NodeVec) RETURN n.vec_id AS v LIMIT 1")
            return True
        except Exception:
            return False

    def provision(self, *, dim: int) -> list[str]:
        self.migrate(dim=dim)
        return render_embedded_ddl(dim=dim)

    scoped_chunk_search = True
    capabilities = frozenset({
        "current_batch", "write_batch", "in_manual_transaction",
        "drop_search_indexes", "ensure_search_indexes",
        "is_fts_inconsistent", "rebuild_fts_index",
        "heal_fts_index", "drop_hnsw_indexes",
        "migrate_lex_index", "table_columns", "copy_from_csv", "ensure_rel_pair",
        "snapshot", "exact_search",
    }) | CONTRACT_CAPABILITIES
    _VEC_INDEX = "chunk_vec"
    _NODE_VEC_INDEX = "node_vec"
    _FTS_INDEX = "chunk_ft"
    _OVERSAMPLE = OVERSAMPLE

    def _load_ext(self, ext: str, *, reader: bool = False) -> None:
        if ext in self._exts:
            return
        if ext in self._ext_failed:
            raise RuntimeError(self._ext_failed[ext])
        if reader:
            raise RuntimeError(
                f"임베디드 {ext} 확장 미가용({self.driver_name}) — 오프라인 배포 시 "
                f"번들 필요(§9·G0). 기동 시 로드되지 않았다(재시작 후 재확인).")
        with DDL_GUARD.exclusive():
            self._load_ext_now(ext)

    def _load_ext_now(self, ext: str) -> None:
        if ext in self._exts:
            return
        c = self._conn
        p = _bundled_ext_path(ext)
        bundled_err = ""
        if p:
            try:
                c.execute(f"LOAD EXTENSION '{p}'")
                self._exts.add(ext)
                return
            except Exception as exc:
                bundled_err = _driver_error_text(exc)
                if "already" in bundled_err.lower():
                    self._exts.add(ext)
                    return
        try:
            c.execute(f"LOAD EXTENSION {ext}")
            self._exts.add(ext)
        except Exception as exc:
            text = _driver_error_text(exc)
            low = text.lower()
            if "already" in low or "statically linked" in low:
                self._exts.add(ext)
                return
            detail = text
            if bundled_err and bundled_err != text:
                detail = f"번들 경로({p}) → {bundled_err} · 이름 기반 → {text}"
            if "transaction" in low:
                if text != str(exc):
                    raise RuntimeError(text) from exc
                raise
            if ext == "algo" and "failed to load library" in detail.lower():
                cause = bundled_err if "failed to load library" in bundled_err.lower() else text
                msg = (f"임베디드 algo 확장 미가용({self.driver_name}) — {_ALGO_UNAVAILABLE_NOTE}"
                       f" 원인: {cause}")
                self._ext_failed[ext] = msg
                raise RuntimeError(msg) from exc
            if "failed to load library" in detail.lower():
                hint = ""
                if os.name == "nt":
                    hint = (" Windows 에서는 대개 OpenSSL 3(libssl-3-x64.dll·"
                            "libcrypto-3-x64.dll)이 DLL 검색 경로에 없어서다 — "
                            "그 둘이 있는 디렉터리를 PATH 에 올려라.")
                raise RuntimeError(
                    f"임베디드 {ext} 확장 미가용({self.driver_name}) — 확장 파일은 찾았으나 "
                    f"그것이 요구하는 의존 라이브러리를 로드하지 못했다(번들 누락이 아니다)."
                    f"{hint} 원인: {detail}") from exc
            raise RuntimeError(
                f"임베디드 {ext} 확장 미가용({self.driver_name}) — 오프라인 배포 시 "
                f"번들 필요(§9·G0). 원인: {detail}") from exc

    _INDEX_ABSENT_MARK = "doesn't have an index with name"

    def _drop_index(self, stmt: str, what: str) -> None:
        try:
            self._conn.execute(stmt)
        except Exception as exc:
            if self._INDEX_ABSENT_MARK not in _driver_error_text(exc):
                raise
        else:
            self._checkpoint_after_drop(what)


    def _checkpoint_after_drop(self, what: str) -> None:
        try:
            self._conn.execute("CHECKPOINT")
        except Exception as exc:     # noqa: BLE001
            print(f"vinc: ⚠ {what} 드롭 뒤 체크포인트 실패 — 다음 체크포인트 전에 죽으면 "
                  f"잔해가 남는다: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    @_exclusive_ddl
    def drop_search_indexes(self) -> None:
        self._load_ext("fts")
        self._drop_index(f"CALL DROP_FTS_INDEX('Chunk','{self._FTS_INDEX}')", "Chunk FTS 색인")

    _FTS_INCONSISTENT_MARKS = ("fts index", "inconsistent")

    @classmethod
    def is_fts_inconsistent(cls, exc: BaseException) -> bool:
        m = str(exc).lower()
        return all(k in m for k in cls._FTS_INCONSISTENT_MARKS)

    @_exclusive_ddl
    def rebuild_fts_index(self) -> None:
        self._load_ext("fts")
        self._drop_index(f"CALL DROP_FTS_INDEX('Chunk','{self._FTS_INDEX}')",
                         "Chunk FTS 색인")
        self._conn.execute(f"CALL CREATE_FTS_INDEX('Chunk','{self._FTS_INDEX}',"
                           f"{self._fts_columns()!r})")

    @_exclusive_ddl
    def build_search_indexes(self, *, dim: int) -> None:
        self._load_ext("fts")
        self._conn.execute(f"CALL CREATE_FTS_INDEX('Chunk','{self._FTS_INDEX}',"
                           f"{self._fts_columns()!r})")

    @_exclusive_ddl
    def ensure_search_indexes(self, *, dim: int | None = None, conn=None) -> dict:
        return {"fts": self._ensure_index("Chunk", conn=conn), "vector": False}

    _REMNANT_INDEXES = {
        "Chunk": ("fts", "_FTS_INDEX", "['text']", FtsIndexRemnant),
    }
    _INDEX_REMNANT_MARKS = ("is not loaded yet", "before creating a full text search index")
    _CHUNK_VEC_REBUILD = "ChunkVecRebuild"

    @classmethod
    def is_index_remnant(cls, exc: BaseException) -> bool:
        m = str(exc).lower()
        return any(mark in m for mark in cls._INDEX_REMNANT_MARKS)

    @classmethod
    def _remnant_note(cls, table: str) -> str:
        kind = "full-text" if cls._REMNANT_INDEXES[table][0] == "fts" else "vector"
        return (f"{kind} index cannot be built: {table} holds a remnant index left by a "
                f"crash and writes to {table} are refused; restarting the sidecar repairs it")

    def _remnant_error(self, table: str) -> IndexRemnant:
        return self._REMNANT_INDEXES[table][3](self._remnant_note(table), table=table)

    @staticmethod
    def _rebuild_name(table: str) -> str:
        return f"{table}Rebuild"

    def _index_create_stmt(self, table: str) -> str:
        ext, attr, args, _ = self._REMNANT_INDEXES[table]
        fn = "CREATE_FTS_INDEX" if ext == "fts" else "CREATE_VECTOR_INDEX"
        if table == "Chunk":
            args = repr(self._fts_columns())
        return f"CALL {fn}('{table}','{getattr(self, attr)}',{args})"

    def _ensure_index(self, table: str, *, conn=None) -> bool:
        if table in self._remnants:
            raise self._remnant_error(table)
        self._load_ext(self._REMNANT_INDEXES[table][0])
        name = getattr(self, self._REMNANT_INDEXES[table][1])
        try:
            (conn or self._conn).execute(self._index_create_stmt(table))
            built = True
        except Exception as exc:
            if f"index {name} already exists" in str(exc).lower():
                built = False
            elif self.is_index_remnant(exc):
                self._remnants.add(table)
                print(f"vinc: ⚠ {self._remnant_note(table)}", file=sys.stderr, flush=True)
                raise self._remnant_error(table) from exc
            else:
                raise
        if table == "Chunk" and self._fts_recovery_path:
            if not built:
                self.rebuild_fts_index()
            self._conn.execute("CHECKPOINT")
            os.unlink(self._fts_recovery_path)
            self._fts_recovery_path = None
            built = True
        return built

    @property
    def fts_index_remnant(self) -> bool:
        return "Chunk" in self._remnants


    @_exclusive_ddl
    def heal_fts_index(self, *, dim: int) -> dict:
        return self._heal_index("Chunk", dim=dim)


    @_exclusive_ddl
    def drop_hnsw_indexes(self, *, dim: int) -> dict:
        t0 = time.monotonic()
        self._finish_interrupted_rebuild()
        dropped = []
        for table, name in (("ChunkVec", self._VEC_INDEX), ("NodeVec", self._NODE_VEC_INDEX)):
            self._drop_interrupted_rebuild(table)
            if not self._has_index(table, name):
                continue
            self._load_ext("vector")
            try:
                self._conn.execute(f"CALL DROP_VECTOR_INDEX('{table}','{name}')")
            except Exception as exc:
                if not self.is_index_remnant(exc):
                    raise
                self._rebuild_table(table, dim=self._stored_vec_dim(dim, table))
            dropped.append(table)
        if not dropped:
            return {"state": "absent"}
        self._checkpoint_after_drop("HNSW")
        return {"state": "dropped", "tables": dropped, "seconds": round(time.monotonic() - t0, 1)}

    def _heal_index(self, table: str, *, dim: int) -> dict:
        t0 = time.monotonic()
        self._drop_interrupted_rebuild(table)
        try:
            built = self._ensure_index(table)
            return {"state": "built" if built else "present",
                    "seconds": round(time.monotonic() - t0, 1)}
        except IndexRemnant:
            pass
        rows = self._rebuild_table(table, dim=dim)
        self._remnants.discard(table)
        self._ensure_index(table)
        return {"state": "repaired", "rows": rows, "seconds": round(time.monotonic() - t0, 1)}

    def _count(self, label: str) -> int:
        r = _exec_to_dicts(self._conn, f"MATCH (v:{label}) RETURN count(v) AS n", None)
        return int(r[0]["n"]) if r else 0

    def _count_rel(self, label: str) -> int:
        r = _exec_to_dicts(self._conn, f"MATCH ()-[e:{label}]->() RETURN count(e) AS n", None)
        return int(r[0]["n"]) if r else 0

    def _has_index(self, table: str, name: str) -> bool:
        rows = _exec_to_dicts(self._conn, "CALL SHOW_INDEXES() RETURN table_name AS t, "
                                          "index_name AS i", None)
        return any(r.get("t") == table and r.get("i") == name for r in rows)

    def _has_table(self, name: str) -> bool:
        rows = _exec_to_dicts(self._conn, "CALL SHOW_TABLES() RETURN name AS n", None)
        return any(r.get("n") == name for r in rows)

    def _rebuild_table(self, table: str, *, dim: int) -> int:
        tmp = self._rebuild_name(table)
        rels = rel_tables_on(table)
        specs = node_table_specs()
        swap = {table: tmp}
        rows = self._count(table)
        edges = {r["label"]: self._count_rel(r["label"]) for r in rels}
        created: list[str] = []

        def _drop_created() -> None:
            for name in created:
                try:
                    self._conn.execute(f"DROP TABLE {name}")
                except Exception:        # noqa: BLE001 — 되돌리는 중이다. 원래 예외가 중요하다
                    pass

        try:
            self._conn.execute(render_node_table(
                table, dim=self._stored_vec_dim(dim, table), as_label=tmp))
            created.append(tmp)
            self._conn.execute(f"COPY {tmp} FROM (MATCH (v:{table}) RETURN "
                               + ", ".join(f"v.{c}" for c in specs[table]["cols"]) + ")")
            for rel in rels:
                rtmp = self._rebuild_name(rel["label"])
                self._conn.execute(render_rel_table(rel["label"], as_label=rtmp, swap=swap))
                created.insert(0, rtmp)
                for src, dst in rel["pairs"]:
                    proj = ([f"a.{specs[src]['pk']}", f"b.{specs[dst]['pk']}"]
                            + [f"r.{p}" for p in rel["props"]])
                    self._conn.execute(
                        f"COPY {rtmp} FROM (MATCH (a:{src})-[r:{rel['label']}]->(b:{dst}) "
                        f"RETURN {', '.join(proj)}) "
                        f"(from='{swap.get(src, src)}', to='{swap.get(dst, dst)}')")
            short = [f"{table} {self._count(tmp)}≠{rows}"] if self._count(tmp) != rows else []
            short += [f"{lbl} {self._count_rel(self._rebuild_name(lbl))}≠{n}"
                      for lbl, n in edges.items()
                      if self._count_rel(self._rebuild_name(lbl)) != n]
            if short:
                raise RuntimeError(f"{table} 수리 중단: 옮긴 수가 다르다 ({', '.join(short)}) "
                                   "— 옛 표는 그대로다")
        except Exception:
            _drop_created()
            raise
        swap_stmts = ([f"DROP TABLE {r['label']}" for r in rels]
                      + [f"DROP TABLE {table}", f"ALTER TABLE {tmp} RENAME TO {table}"]
                      + [f"ALTER TABLE {self._rebuild_name(r['label'])} RENAME TO {r['label']}"
                         for r in rels])
        self._conn.execute("BEGIN TRANSACTION")
        try:
            for stmt in swap_stmts:
                self._conn.execute(stmt)
            self._conn.execute("COMMIT")
        except Exception:
            try:
                self._conn.execute("ROLLBACK")
            except Exception:    # noqa: BLE001
                pass
            _drop_created()
            raise
        self._conn.execute("CHECKPOINT")
        return rows

    def _stored_vec_dim(self, fallback: int, table: str = "ChunkVec") -> int:
        try:
            for r in _exec_to_dicts(self._conn, f"CALL TABLE_INFO('{table}') RETURN *", None):
                if r.get("name") == "embedding":
                    m = re.search(r"\[(\d+)\]", str(r.get("type") or ""))
                    if m:
                        return int(m.group(1))
        except Exception:
            pass
        return fallback

    def _drop_interrupted_rebuild(self, table: str) -> None:
        names = ([self._rebuild_name(r["label"]) for r in rel_tables_on(table)]
                 + [self._rebuild_name(table)])
        left = [name for name in names if self._has_table(name)]
        for name in left:
            self._conn.execute(f"DROP TABLE {name}")
        if left:
            self._conn.execute("CHECKPOINT")

    def _finish_interrupted_rebuild(self) -> None:
        tmp = self._CHUNK_VEC_REBUILD
        if not self._has_table(tmp):
            return
        if self._count("ChunkVec") == 0 and self._count(tmp) > 0:
            self._conn.execute("DROP TABLE ChunkVec")
            self._conn.execute(f"ALTER TABLE {tmp} RENAME TO ChunkVec")
        else:
            self._conn.execute(f"DROP TABLE {tmp}")
        self._conn.execute("CHECKPOINT")

    def _vector_dim(self, table: str, conn=None) -> int | None:
        cache = getattr(self, "_vec_dims", None)
        if cache is None:
            cache = self._vec_dims = {}
        if table in cache:
            return cache[table]
        try:
            rows = _exec_to_dicts(conn or self._conn, f"CALL table_info('{table}') RETURN *", None) or []
        except Exception:
            return None
        for r in rows:
            if r.get("name") == "embedding":
                typ = str(r.get("type") or "")
                m = re.search(r"\[(\d+)\]", typ)
                if m:
                    dim = int(m.group(1))
                    cache[table] = dim
                    return dim
        return None

    def _check_vector_dim(self, table: str, embedding, conn=None) -> None:
        from .arm_errors import VectorWidthMismatch
        dim = self._vector_dim(table, conn=conn)
        if dim is not None and len(embedding) != dim:
            raise VectorWidthMismatch(len(embedding), dim)

    @request_timing.timed("vector")
    def chunk_vector_distances(self, chunk_ids: list[str], embedding, *,
                               conn=None) -> dict[str, float]:
        self._check_vector_dim("ChunkVec", embedding, conn=conn)
        rows = self.run(
            "MATCH (p:Chunk) WHERE p.chunk_id IN $ids "
            "MATCH (v:ChunkVec) WHERE v.chunk_id = p.chunk_id "
            "RETURN p.chunk_id AS cid, min(1 - array_cosine_similarity(v.embedding, $emb)) AS d",
            {"ids": list(chunk_ids), "emb": list(embedding)}, conn=conn) or []
        return {str(r["cid"]): float(r["d"]) for r in rows if r.get("d") is not None}

    def vector_search(self, embedding, top_k, filters=None, *, conn=None) -> list[dict]:
        return self._matrix_vector_search(embedding, top_k, filters, conn=conn)


    _VEC_RETURN = {
        "NodeVec": ("RETURN v.vec_id AS id, v.embedding AS e, v.kind AS kind, '' AS doc_id, "
                    "v.node_id AS parent_id, '' AS layer, '' AS doc_key"),
        "ChunkVec": ("RETURN v.vec_id AS id, v.embedding AS e, '' AS kind, p.doc_id AS doc_id, "
                     "p.chunk_id AS parent_id, p.layer AS layer, p.doc_id AS doc_key"),
    }

    def _vec_matrix_disk(self, cfg):
        path = getattr(cfg, "data_dir", None)
        if not path:
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        return vec_matrix.MatrixDisk(path + ".vecmatrix", (st.st_dev, st.st_ino), self._vec_width)

    def _vec_width(self, table: str, conn=None) -> int:
        try:
            for r in _exec_to_dicts(conn or self._conn, f"CALL TABLE_INFO('{table}') RETURN *", None):
                if r.get("name") == "embedding":
                    m = re.search(r"\[(\d+)\]", str(r.get("type") or ""))
                    return int(m.group(1)) if m else 0
        except Exception:
            return 0
        return 0

    @staticmethod
    def _vec_batch(rows):
        rows = [r for r in rows if r.get("e") is not None]
        cols = {c: [r.get(c) for r in rows] for c in ("parent_id", "layer", "doc_key")}
        for c in ("kind", "doc_id"):
            cols[c] = [pkns.strip(r[c]) if isinstance(r.get(c), str) else r.get(c) for r in rows]
        return [str(r["id"]) for r in rows], [r["e"] for r in rows], cols

    def _vec_matrix_batches(self, table: str, owner, conn=None):
        size = 2000
        params: dict = {"owner": owner} if owner is not None else {}
        if table == "NodeVec":
            where = "WHERE v.owner_id = $owner " if owner is not None else ""
            head = f"MATCH (v:NodeVec) {where}"
        else:
            where = "WHERE p.owner_id = $owner " if owner is not None else ""
            head = f"MATCH (p:Chunk) {where}MATCH (v:ChunkVec) WHERE v.chunk_id = p.chunk_id "
        query = head + self._VEC_RETURN[table]
        target = conn or self._conn
        with request_timing.wait("ddl_shared_wait", DDL_GUARD.shared()):
            res = target.execute(query, params) if params else target.execute(query)
            for r in res if isinstance(res, list) else [res]:
                names = r.get_column_names()
                rows = []
                while r.has_next():
                    rows.append(dict(zip(names, r.get_next())))
                    if len(rows) >= size:
                        yield self._vec_batch(rows)
                        rows = []
                if rows:
                    yield self._vec_batch(rows)

    def _vec_matrix_rows(self, table: str, owner, spec, conn=None):
        own = " AND p.owner_id = $owner" if owner is not None else ""
        if table == "NodeVec":
            if spec.get("parents") or spec.get("docs"):
                return None
            heads = {"ids": "UNWIND $keys AS k MATCH (v:NodeVec {vec_id: k}) "
                            + ("WHERE v.owner_id = $owner " if owner is not None else "")}
        else:
            heads = {
                "ids": ("UNWIND $keys AS k MATCH (v:ChunkVec {vec_id: k}) "
                        f"MATCH (p:Chunk) WHERE p.chunk_id = v.chunk_id{own} "),
                "parents": (f"UNWIND $keys AS k MATCH (p:Chunk) WHERE p.chunk_id = k{own} "
                            "MATCH (v:ChunkVec) WHERE v.chunk_id = p.chunk_id "),
                "docs": (f"UNWIND $keys AS k MATCH (p:Chunk) WHERE p.doc_id = k{own} "
                         "MATCH (v:ChunkVec) WHERE v.chunk_id = p.chunk_id "),
            }
        found: dict = {}
        for field, head in heads.items():
            keys = sorted(spec.get(field) or ())
            for i in range(0, len(keys), 500):
                params = {"keys": keys[i:i + 500], **({"owner": owner} if owner is not None else {})}
                for r in _exec_to_dicts(conn or self._conn, head + self._VEC_RETURN[table],
                                        params, raw=True) or []:
                    found[str(r["id"])] = r
        return self._vec_batch(list(found.values()))

    def _matrix(self, table: str, owner, conn=None):
        before = self._vec_cache.builds
        started = time.perf_counter()
        m = self._vec_cache.get(table, owner, conn)
        if self._vec_cache.builds != before:
            request_timing.observe("vec_matrix_build", (time.perf_counter() - started) * 1000)
        return m

    def _exact_cosines(self, table: str, embedding, conn):
        def rescore(ids):
            if not ids:
                return {}
            rows = _exec_to_dicts(conn or self._conn,
                                  f"UNWIND $ids AS i MATCH (v:{table} {{vec_id: i}}) "
                                  "RETURN v.vec_id AS id, array_cosine_similarity(v.embedding, $emb) AS s",
                                  {"ids": list(ids), "emb": [float(x) for x in embedding]},
                                  raw=True)
            return {str(r["id"]): float(r["s"]) for r in rows or [] if r.get("s") is not None}
        return rescore

    def _matrix_vector_search(self, embedding, top_k, filters=None, *, conn=None) -> list[dict]:
        filters = dict(filters or {})
        unknown = sorted(set(filters) - set(CHUNK_FILTER_KEYS))
        if unknown:
            raise ValueError(f"unsupported chunk search filter: {', '.join(unknown)} "
                             f"(Chunk columns: {', '.join(CHUNK_FILTER_KEYS)})")
        m = self._matrix("ChunkVec", filters.get("owner_id"), conn)
        with request_timing.measure("vec_matrix_scan"):
            hits = m.search(embedding, top_k,
                            doc_ids=[filters["doc_id"]] if filters.get("doc_id") is not None else None,
                            layers=[filters["layer"]] if filters.get("layer") is not None else None,
                            fold_parent=True,
                            rescore=self._exact_cosines("ChunkVec", embedding, conn))
        if not hits:
            return []
        rows = _exec_to_dicts(conn or self._conn,
                              "UNWIND $ids AS i MATCH (p:Chunk {chunk_id: i}) RETURN p.chunk_id AS id, p.text AS text",
                              {"ids": [h[0] for h in hits]}, raw=True)
        text = {str(r["id"]): r.get("text") for r in rows or []}
        return [{"id": pkns.strip(cid), "text": text[cid], "distance": 1.0 - score}
                for cid, score in hits if cid in text]

    def _matrix_node_vector_search(self, embedding, top_k, *, owner=None, conn=None,
                                   kinds=None) -> list[dict]:
        m = self._matrix("NodeVec", owner, conn)
        with request_timing.measure("vec_matrix_scan"):
            hits = m.search(embedding, top_k, kinds=list(kinds) if kinds else None,
                            rescore=self._exact_cosines("NodeVec", embedding, conn))
        if not hits:
            return []
        rows = _exec_to_dicts(conn or self._conn,
                              "UNWIND $ids AS i MATCH (node:NodeVec {vec_id: i}) "
                              "RETURN node.vec_id AS vid, node.node_id AS id, node.kind AS kind, "
                              "node.title AS title, node.text AS text",
                              {"ids": [h[0] for h in hits]}, raw=True)
        by = {str(r["vid"]): pkns.strip_deep(r) for r in rows or []}
        out = []
        for vid, score in hits:
            r = by.get(vid)
            if r is not None:
                out.append({"id": r["id"], "kind": r["kind"], "title": r["title"],
                            "text": r["text"], "distance": 1.0 - score})
        return out


    @request_timing.timed("node_vector")
    def node_vector_search(self, embedding, top_k, *, owner=None, conn=None,
                           use_index: bool = False, kinds=None) -> list[dict]:
        from .arm_errors import VectorWidthMismatch
        try:
            return self._matrix_node_vector_search(embedding, top_k, owner=owner,
                                                   conn=conn, kinds=kinds)
        except VectorWidthMismatch:
            raise
        except Exception:
            with request_timing.measure("node_vector_query_error"):
                raise RuntimeError("node_vector_query_failed") from None

    def validate_node_vector_hits(self, hits, *, owner=None, conn=None):
        from store.node_mirror_state import validate
        try:
            return validate(lambda query, params: _exec_to_dicts(conn or self._conn, query, params),
                            hits, owner=owner)
        except Exception:
            raise RuntimeError("node_vector_validation_failed") from None

    def node_vector_count(self, *, owner=None, conn=None) -> int:
        where = " WHERE n.owner_id=$owner" if owner else ""
        try:
            rows = _exec_to_dicts(conn or self._conn,
                f"MATCH (n:NodeVec){where} RETURN count(n) AS n", {"owner": owner} if owner else {})
            return int(rows[0]["n"]) if rows else 0
        except Exception:
            raise RuntimeError("node_vector_status_unavailable") from None


    def drop_fts_index(self, what: str = "Chunk FTS 색인") -> None:
        self._load_ext("fts")
        self._drop_index(f"CALL DROP_FTS_INDEX('Chunk','{self._FTS_INDEX}')", what)

    def search_indexes(self) -> list[tuple[str, str]]:
        rows = self.run("CALL show_indexes() RETURN *", raw=True)
        return [(r["table_name"], r["index_name"]) for r in rows if r["index_name"] != "_PK"]

    def table_names(self) -> set[str]:
        return {str(r["name"]) for r in self.run("CALL show_tables() RETURN *", raw=True)}

    def table_columns(self, table: str) -> list[tuple[str, str]] | None:
        try:
            rows = self.run(f"CALL table_info('{table}') RETURN *", raw=True)
        except Exception:
            return None
        return [(str(r.get("name", "")), str(r.get("type", ""))) for r in rows]

    def copy_from_csv(self, table: str, csv_path: str, *,
                      rel_from: str | None = None, rel_to: str | None = None) -> None:
        if self.read_only:
            raise ReadOnlyError("write refused on a read-only store")
        ident = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
        if not isinstance(table, str) or not ident.match(table):
            raise ValueError(f"invalid table identifier: {table!r}")
        if (rel_from is None) != (rel_to is None):
            raise ValueError("rel_from and rel_to must both be set or both be None")
        if rel_from is not None and (
            not isinstance(rel_from, str) or not isinstance(rel_to, str)
            or not ident.match(rel_from) or not ident.match(rel_to)
        ):
            raise ValueError(f"invalid endpoint labels: {rel_from!r}, {rel_to!r}")
        escaped = str(csv_path).replace("\\", "\\\\").replace("'", "\\'")
        if rel_from is not None:
            cypher = (
                f"COPY {table} FROM '{escaped}' "
                f"(from='{rel_from}', to='{rel_to}', HEADER=true, PARALLEL=false)"
            )
        else:
            cypher = f"COPY {table} FROM '{escaped}' (HEADER=true, PARALLEL=false)"
        self.run(cypher, raw=True)

    @_exclusive_ddl
    def ensure_rel_pair(self, rel: str, src: str, dst: str) -> bool:
        if self.read_only:
            raise ReadOnlyError("write refused on a read-only store")
        ident = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
        for name in (rel, src, dst):
            if not isinstance(name, str) or not ident.match(name):
                raise ValueError(f"invalid schema identifier: {name!r}")
        try:
            self.run(f"ALTER TABLE {rel} ADD FROM {src} TO {dst}", raw=True)
            return True
        except Exception as exc:
            msg = str(exc).lower()
            if "already" in msg or "duplicate" in msg:
                return False
            raise


    @request_timing.timed("keyword")
    def fulltext_search(self, text, top_k, filters=None, *, conn=None) -> list[dict]:
        if self._fts_recovery_path:
            raise RuntimeError("FTS recovery is incomplete; rebuild the replayed index before searching")
        c = conn or self._conn
        self._load_ext("fts", reader=conn is not None)
        k = int(top_k) * (self._OVERSAMPLE if filters else 1)
        lex = self.lex_ready()
        if lex:
            from .lexical import lex_query
            text = lex_query(text)
            if not text.strip():
                return []
        params: dict = {"q": text, "k": k}
        where = filter_clause("node", filters, params)
        cypher = (
            f"CALL QUERY_FTS_INDEX('Chunk','{self._FTS_INDEX}', $q) "
            f"{where}"
            "RETURN node.chunk_id AS id, node.text AS text, "
            + ("node.lex AS lex, " if lex else "")
            + "score ORDER BY score DESC LIMIT $k"
        )
        return _exec_to_dicts(c, cypher, params)[:int(top_k)]

    @request_timing.timed("exact")
    def exact_search(self, terms, top_k, filters=None, *, conn=None) -> list[dict]:
        if not terms:
            return []
        from . import identifiers as ididx
        return ididx.exact_search_chunks(self, terms, top_k, filters)

    _ALGO_METRIC = {
        "weakly_connected_components": "group_id",
        "strongly_connected_components": "group_id",
        "louvain": "louvain_id",
        "page_rank": "rank",
    }
    _ALGO_REL_TABLES = ("RELATED_TO", "PREREQUISITE_OF", "DERIVES_FROM",
                        "INHERITS_FROM", "ABOUT", "ATTACHES_TO")

    @staticmethod
    def _algo_projection(rel_tables: tuple) -> tuple[tuple[str, ...], str]:
        from . import embedded_schema as _schema
        want = set(rel_tables)
        labels: list[str] = []
        for spec in _schema.rel_table_specs():
            if spec["label"] not in want:
                continue
            for lbl in (spec["from"], spec["to"]):
                if lbl not in labels:
                    labels.append(lbl)
        node_specs = _schema.node_table_specs()
        pks: list[str] = []
        for lbl in labels:
            pk = node_specs.get(lbl, {}).get("pk")
            if pk and pk not in pks:
                pks.append(pk)
        if not pks:
            return tuple(labels), "node.concept_id"
        expr = (f"node.{pks[0]}" if len(pks) == 1
                else "coalesce(" + ", ".join(f"node.{p}" for p in pks) + ")")
        return tuple(labels), expr

    @_exclusive_ddl
    def graph_algo(self, algo: str, *, node_tables: tuple | None = None,
                   rel_tables: tuple | None = None, id_col: str | None = None,
                   graph_name: str = "_vinc_algo", conn=None) -> list[dict]:
        c = conn or self._conn
        metric = self._ALGO_METRIC.get(algo)
        if metric is None:
            raise ValueError(f"unsupported graph algo: {algo!r} "
                             f"(지원: {sorted(self._ALGO_METRIC)})")
        self._load_ext("algo", reader=conn is not None)
        rels = tuple(rel_tables or self._ALGO_REL_TABLES)
        derived, id_expr = self._algo_projection(rels)
        if id_col:
            id_expr = f"node.{id_col}"
        nt = "[" + ", ".join(f"'{t}'" for t in (tuple(node_tables) if node_tables
                                                else derived)) + "]"
        rt = "[" + ", ".join(f"'{t}'" for t in rels) + "]"

        def _drop():
            try:
                c.execute(f"CALL drop_projected_graph('{graph_name}')")
            except Exception:
                pass

        _drop()
        c.execute(f"CALL project_graph('{graph_name}', {nt}, {rt})")
        try:
            return _exec_to_dicts(
                c, f"CALL {algo}('{graph_name}') "
                   f"RETURN {id_expr} AS id, {metric} AS value", None)
        finally:
            _drop()

    def snapshot(self, dest_dir: str) -> str:
        import os
        import shutil
        if self._fts_recovery_path:
            raise RuntimeError("FTS recovery is incomplete; not copying a snapshot without its repair marker")
        try:
            with step_timing.step("checkpoint"):
                self._checkpoint_alone()
        except Exception as exc:     # noqa: BLE001 — 방언 미지원·가드 시간 초과
            print(f"vinc: snapshot CHECKPOINT skipped: {type(exc).__name__}: {exc}",
                  file=sys.stderr, flush=True)
        src = self._cfg.data_dir or os.path.join(os.getcwd(), "vinc_store")
        if not os.path.isdir(src):
            left = _unfinished_checkpoint(src)
            if left and not self.read_only:
                with step_timing.step("checkpoint_recover"):
                    left = self._recover_checkpoint(src)
            if left:
                raise RuntimeError("store has an unfinished checkpoint; not copying "
                                   f"a partial generation ({', '.join(left)})")
        os.makedirs(dest_dir, exist_ok=True)
        base = os.path.basename(src.rstrip("/")) or "store"
        dest = os.path.join(dest_dir, base)

        def _copy() -> None:
            from .synced_copy import copy_tree
            if os.path.isdir(src):
                copy_tree(src, dest, dirs_exist_ok=True, copy_function=copy_synced)
            elif os.path.exists(src):
                copy_synced(src, dest)
                wal = src + ".wal"
                if os.path.exists(wal):
                    copy_synced(wal, dest + ".wal")

        try:
            with step_timing.step("local_copy"):
                _copy()
            return dest
        except (PermissionError, OSError):
            pass

        with step_timing.step("local_copy"), DDL_GUARD.exclusive():
            return self._snapshot_reopen(src, _copy, dest)

    def _checkpoint_alone(self) -> None:
        with DDL_GUARD.exclusive():
            self.run("CHECKPOINT")

    def _recover_checkpoint(self, src: str) -> list[str]:
        print(f"vinc: snapshot — unfinished checkpoint {_unfinished_checkpoint(src)}; "
              "reopening the store to finish it", file=sys.stderr, flush=True)
        try:
            with DDL_GUARD.exclusive():
                self._close_handles()
                self._reopen_handles(src)
                self.run("CHECKPOINT")
        except Exception as exc:     # noqa: BLE001 — 남은 짝 파일로 판정한다
            print(f"vinc: snapshot checkpoint recovery failed: {type(exc).__name__}: {exc}",
                  file=sys.stderr, flush=True)
            if self._db is None:
                raise
        return _unfinished_checkpoint(src)

    def _close_handles(self) -> None:
        for obj in (self._conn, self._db):
            try:
                closer = getattr(obj, "close", None)
                if callable(closer):
                    closer()
            except Exception:
                pass
        self._conn = None
        self._db = None

    def _reopen_handles(self, src: str) -> None:
        drv, _name = import_driver()
        if drv is None:
            return
        self._db = drv.Database(src, **_driver_kwargs(self._cfg),
                                **({"read_only": True} if self.read_only else {}))
        self._conns = weakref.WeakSet()
        self._conn = _open_connection(drv, self._db, self._conns)
        self._exts.clear()
        for _e in ("fts", "vector"):
            try:
                self._load_ext(_e)
            except Exception:
                pass

    def _snapshot_reopen(self, src: str, _copy, dest: str) -> str:
        self._close_handles()
        try:
            _copy()
        finally:
            self._reopen_handles(src)
        return dest

    def close(self) -> None:
        for obj in (self._conn, self._db):
            try:
                closer = getattr(obj, "close", None)
                if callable(closer):
                    closer()
            except Exception:
                pass
        self._conn = None
        self._db = None


READ_CALLS = frozenset({
    "QUERY_FTS_INDEX", "QUERY_VECTOR_INDEX", "SHOW_TABLES", "TABLE_INFO", "SHOW_INDEXES",
    "SHOW_CONNECTION", "SHOW_FUNCTIONS", "CURRENT_SETTING", "DB_VERSION",
})
READ_HEADS = frozenset({"MATCH", "OPTIONAL", "WITH", "UNWIND", "RETURN", "CALL"})
WRITE_WORDS = frozenset({
    "CREATE", "MERGE", "SET", "DELETE", "DETACH", "REMOVE", "COPY", "DROP", "ALTER", "LOAD",
    "INSTALL", "UNINSTALL", "CHECKPOINT", "IMPORT", "EXPORT", "ATTACH", "DETACH", "USE",
    "BEGIN", "COMMIT", "ROLLBACK", "FOREACH",
})

_SK_WORD = re.compile(r"(?<![\w.$])([A-Za-z_][A-Za-z0-9_]*)")
_SK_CALL = re.compile(r"(?<![\w.$])CALL\s+([A-Za-z_][\w.]*)?", re.IGNORECASE)
_SK_LEAD = re.compile(r"^\s*(?:EXPLAIN|PROFILE)\b", re.IGNORECASE)


def _one_is_read(stmt: str) -> bool:
    body = _SK_LEAD.sub("", stmt, count=1).strip()
    if not body:
        return True
    words = [w.upper() for w in _SK_WORD.findall(body)]
    if not words or words[0] not in READ_HEADS:
        return False
    if any(w in WRITE_WORDS for w in words):
        return False
    for m in _SK_CALL.finditer(body):
        name = (m[1] or "").upper()
        if name not in READ_CALLS:
            return False
    return True


_SK_SPAN = re.compile(
    r"//[^\n]*\n?|/\*.*?\*/|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|/\*|['\"`]",
    re.DOTALL,
)
_SK_FILL = {"/": " ", "'": "''", '"': "''", "`": "_q_"}


def _sk_blank(query: str) -> str | None:
    out: list[str] = []
    pos = 0
    for m in _SK_SPAN.finditer(query):
        span = m.group()
        if len(span) == 1 or span == "/*":
            return None
        out.append(query[pos:m.start()])
        out.append(_SK_FILL[span[0]])
        pos = m.end()
    out.append(query[pos:])
    return "".join(out)


def is_read(query: str) -> bool:
    text = _sk_blank(query or "")
    if text is None:
        return False
    parts = [p for p in text.split(";") if p.strip()]
    return bool(parts) and all(_one_is_read(p) for p in parts)


def is_write(query: str) -> bool:
    return not is_read(query)
