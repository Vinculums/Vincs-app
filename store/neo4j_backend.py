# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import datetime as _dt
import os
import re
import socket
import sys
import threading
import time
import uuid
from contextlib import contextmanager

from . import pkns
from .adapter_common import CHILD_FANOUT, OVERSAMPLE, Result, SearchFamily, exact_clause, filter_clause, fold_children
from .backend import Plan, ReadOnlyError
from .embedded_contract import PLAN_TIMEOUT_S, TraversalBuilders, is_write, qpp_traversal
from .write_batch import Batch, BatchSlot, flush
from .embedded_schema import derived_table_specs, meta_table_specs, node_table_specs

VERSION_FLOOR = (2026, 1)
DEFAULT_TIMEOUT_S = 8.0
_READER_REFUSAL = "write refused on a reader view; send it through the write point"
_request_control = contextvars.ContextVar("vinc_neo4j_request_control", default=None)

_FTS_INDEX = "vinc_chunk_lex"
_VEC_INDEX = "vinc_chunkvec_embedding"
_NODE_VEC_INDEX = "vinc_nodevec_embedding"
_LUCENE_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/&|])')


class Neo4jVersionError(RuntimeError):
    pass


LEASE_LABEL = "_VincWriterLease"
_LEASE_ACQUIRE = (
    f"MERGE (l:{LEASE_LABEL} {{key: 'writer'}}) "
    "SET l._touch = coalesce(l._touch, 0) + 1 "
    "WITH l, timestamp() AS now "
    "WITH l, now, (l.holder IS NULL OR l.holder = $h OR coalesce(l.expires, 0) < now "
    "              OR coalesce(l.holder = $prev, false)) AS ok "
    "SET l.holder = CASE WHEN ok THEN $h ELSE l.holder END, "
    "    l.expires = CASE WHEN ok THEN now + $ttl ELSE l.expires END "
    "RETURN ok, l.holder AS holder, l.expires AS expires")
_HOLDER = re.compile(r"^(?P<inst>[0-9a-f]{32})@(?P<host>[^:]+):(?P<pid>\d+)$")


def installation_holder(installation: str, *, host: str | None = None, pid: int | None = None) -> str:
    return f"{installation}@{host or socket.gethostname()}:{pid or os.getpid()}"


_LEASE_CONSTRAINT = "vinc_writer_lease_key"
_LEASE_UNIQUE = (f"CREATE CONSTRAINT {_LEASE_CONSTRAINT} IF NOT EXISTS "
                 f"FOR (l:{LEASE_LABEL}) REQUIRE l.key IS UNIQUE")
_lease_dedup = (
    f"MATCH (l:{LEASE_LABEL} {{key: 'writer'}}) "
    "WITH l ORDER BY coalesce(l.expires, 0) DESC, elementId(l) DESC "
    "WITH collect(l) AS nodes "
    "WHERE size(nodes) > 1 "
    "UNWIND nodes[1..] AS dup "
    "DELETE dup "
    "RETURN count(dup) AS removed")
_lease_fence = (
    f"MATCH (l:{LEASE_LABEL} {{key: 'writer'}}) "
    "SET l._touch = coalesce(l._touch, 0) + 1 "
    "WITH l "
    "WHERE l.holder = $h AND coalesce(l.expires, 0) > timestamp() "
    "RETURN count(l) AS fenced")
_LEASE_RELEASE = (f"MATCH (l:{LEASE_LABEL} {{key: 'writer'}}) WHERE l.holder = $h "
                  "SET l.expires = 0")
_show_stmt = re.compile(r"^SHOW\b", re.IGNORECASE)
_neo4j_read_proc = re.compile(
    r"^CALL\s+(?:db\.index\.(?:fulltext|vector)\.queryNodes|db\.labels|"
    r"db\.schema\.nodeTypeProperties|db\.awaitIndexes|dbms\.components)\s*\(",
    re.IGNORECASE)
_write_clause = re.compile(
    r"\b(?:CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|ALTER)\b",
    re.IGNORECASE)
_schema_ddl = re.compile(
    r"^(?:CREATE|DROP|ALTER)\s+(?:(?:OR\s+REPLACE\s+)?"
    r"(?:RANGE|TEXT|POINT|FULLTEXT|VECTOR|LOOKUP)\s+)?(?:INDEX|CONSTRAINT|DATABASE)\b",
    re.IGNORECASE)
_in_transactions = re.compile(
    r"\bCALL\s*(?:\([^)]*\)\s*)?\{[\s\S]*\}\s*IN\s+(?:(?:\d+\s+)?CONCURRENT\s+)?TRANSACTIONS\b",
    re.IGNORECASE)


def _cypher_code(query: str) -> str:
    return "".join(
        " " if tok[0] in ("'", '"', "`") or tok.startswith("//") or tok.startswith("/*") else tok
        for tok in _CYPHER_TOKEN.findall(query or "")
    )


def _is_neo4j_write(query: str) -> bool:
    code = _cypher_code(query).lstrip()
    if (_show_stmt.match(code) or _neo4j_read_proc.match(code)) and not _write_clause.search(code):
        return False
    return is_write(query)


def _is_schema_ddl(query: str) -> bool:
    code = _cypher_code(query).lstrip()
    return bool(_schema_ddl.match(code) or _in_transactions.search(code))


def _statement_label(query: str) -> str:
    m = re.match(r"\s*([A-Za-z]+)", _cypher_code(query))
    return m.group(1).upper() if m else "STATEMENT"


def _timed_out(exc: BaseException) -> bool:
    return "TransactionTimedOut" in str(getattr(exc, "code", "") or "")


def _timeout_error(query: str, limit: float) -> TimeoutError:
    return TimeoutError(f"{_statement_label(query)} timeout after {limit:g}s")


def _safe_error(exc: Exception) -> str:
    text = " ".join(str(getattr(exc, "message", None) or exc).split())
    return re.sub(r"(?i)(password|credentials?)\s*[=:]\s*\S+", r"\1=<hidden>", text)[:300]


def _version_tuple(text: str) -> tuple[int, int]:
    m = re.match(r"(\d+)\.(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def _value(v):
    from neo4j.graph import Node, Path, Relationship
    try:
        from neo4j.time import Date, DateTime, Time
        temporal = (_dt.date, _dt.time, Date, DateTime, Time)
    except ImportError:
        temporal = (_dt.date, _dt.time)
    if isinstance(v, Node):
        out = {"_ID": v.element_id, "_LABEL": next(iter(v.labels), None)}
        out.update({k: _value(x) for k, x in v.items()})
        return out
    if isinstance(v, Relationship):
        out = {"_ID": v.element_id, "_LABEL": v.type,
               "_SRC": v.start_node.element_id if v.start_node is not None else None,
               "_DST": v.end_node.element_id if v.end_node is not None else None}
        out.update({k: _value(x) for k, x in v.items()})
        return out
    if isinstance(v, Path):
        return {"_NODES": [_value(n) for n in v.nodes],
                "_RELS": [_value(r) for r in v.relationships]}
    if isinstance(v, temporal):
        return v.isoformat()
    if isinstance(v, list):
        return [_value(x) for x in v]
    if isinstance(v, dict):
        return {k: _value(x) for k, x in v.items()}
    return v


def _rows(result, *, raw: bool) -> list[dict]:
    out = [{k: _value(rec[k]) for k in rec.keys()} for rec in result]
    if pkns.enabled() and not raw:
        out = [pkns.strip_deep(row) for row in out]
    return out


_CYPHER_TOKEN = re.compile(
    r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`]|``)*`|//[^\n]*|/\*.*?\*/|\s+|\w+|.", re.S)
_MULTI_LABEL_HINT = re.compile(r":\s*(?:\w+|`[^`]*`)\s*:")
_CLAUSES = frozenset({
    "MATCH", "CREATE", "MERGE", "SET", "REMOVE", "DELETE", "DETACH", "WITH", "RETURN", "WHERE",
    "UNWIND", "CALL", "ORDER", "SKIP", "OFFSET", "LIMIT", "UNION", "FOREACH", "YIELD", "LOAD",
    "USE", "FINISH"})
_CLOSE = {")": "(", "]": "[", "}": "{"}
_TYPED_NULL = re.compile(r"\bCAST\(\s*NULL\s+AS\s+\w+\s*\)")
_LIST_CAST_STRING = re.compile(r"\bCAST\(\s*coalesce\(\s*([\w.]+)\s*,\s*\[\s*\]\s*\)\s+AS\s+STRING\s*\)")
_PROPS_KEY_STRIP = re.compile(r"regexp_replace\((lower\(coalesce\([\w.]+,\s*''\)\)),\s*\$props_key,\s*' ',\s*'g'\)")


def _significant(tok: str) -> bool:
    return not (tok[0].isspace() or tok.startswith("//") or tok.startswith("/*"))


def _is_name(tok: str) -> bool:
    return tok[:1].isalpha() or tok[:1] == "_" or (len(tok) > 1 and tok[0] == tok[-1] == "`")


def _extra_label_colons(toks: list[str], sig: list[int], n: int) -> list[int]:
    def at(k: int) -> str:
        return toks[sig[k]] if k < len(sig) else ""

    k = n + 1
    if _is_name(at(k)) and at(k + 1) == ":":
        k += 1
    colons = []
    while at(k) == ":" and _is_name(at(k + 1)):
        colons.append(sig[k])
        k += 2
    end = at(k)
    if len(colons) < 2 or not (end in (")", "{") or end.upper() == "WHERE"):
        return []
    return colons[1:]


def match_label_unions(cypher: str) -> str:
    if not _MULTI_LABEL_HINT.search(cypher):
        return cypher
    toks = _CYPHER_TOKEN.findall(cypher)
    sig = [i for i, t in enumerate(toks) if _significant(t)]
    clause, frames, prev = None, [], ""
    for n, i in enumerate(sig):
        tok = toks[i]
        if tok in ("(", "[", "{"):
            if tok == "(" and clause == "MATCH":
                for j in _extra_label_colons(toks, sig, n):
                    toks[j] = "|"
            frames.append((tok, clause))
        elif tok in _CLOSE:
            if frames and frames[-1][0] == _CLOSE[tok]:
                clause = frames.pop()[1]
        elif (_is_name(tok) and tok.upper() in _CLAUSES and prev not in (".", "$")
              and (not frames or frames[-1][0] == "{")
              and not (tok.upper() == "MATCH" and prev.upper() == "ON")):
            clause = tok.upper()
        prev = tok
    return "".join(toks)


_INTERVAL_DAYS = re.compile(r"\binterval\('(\d+) days?'\)", re.IGNORECASE)
_CAST_STRING = re.compile(r"\bcast\(((?:[^()]|\([^()]*\))*), 'STRING'\)")
_HEAD_OF_CAST = re.compile(r"\bsubstring\(cast\(((?:[^()]|\([^()]*\))*), 'STRING'\), 1, (\d+)\)")


def _calls(cypher: str, name: str):
    for m in re.finditer(rf"\b{name}\(", cypher):
        depth, quote, args, start = 1, "", [], m.end()
        i = start
        while i < len(cypher) and depth:
            ch = cypher[i]
            if quote:
                quote = "" if ch == quote else quote
            elif ch in "'\"":
                quote = ch
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 1:
                args.append(cypher[start:i].strip())
                start = i + 1
            i += 1
        args.append(cypher[start:i - 1].strip())
        yield m.start(), i, args


def _rewrite_calls(cypher: str, name: str, fn) -> str:
    while True:
        found = next((c for c in _calls(cypher, name) if fn(c[2]) is not None), None)
        if found is None:
            return cypher
        a, b, args = found
        cypher = cypher[:a] + fn(args) + cypher[b:]


def _substring_from_one(args: list[str]) -> str | None:
    if len(args) == 3 and args[1].isdigit() and args[2] == f"size({args[0]})":
        return f"substring({args[0]}, {int(args[1]) - 1})"
    return None


def to_neo4j_cypher(cypher: str) -> str:
    if "regexp_full_match(" in cypher:
        cypher = _rewrite_calls(cypher, "regexp_full_match",
                                lambda a: f"({a[0]} =~ {a[1]})" if len(a) == 2 else None)
    if "substring(" in cypher:
        cypher = _rewrite_calls(cypher, "substring", _substring_from_one)
    cypher = match_label_unions(cypher)
    if "interval(" in cypher:
        cypher = _INTERVAL_DAYS.sub(r"duration({days: \1})", cypher)
    if "cast(" in cypher:
        cypher = _HEAD_OF_CAST.sub(r"left(toString(\1), \2)", cypher)
        cypher = _CAST_STRING.sub(r"toString(\1)", cypher)
    if "CAST(" in cypher:
        cypher = _TYPED_NULL.sub("NULL", cypher)
        cypher = _LIST_CAST_STRING.sub(
            r"reduce(_s = '', _t IN coalesce(\1, []) | _s + ' ' + coalesce(toString(_t), ''))",
            cypher,
        )
    if "regexp_replace(" in cypher:
        cypher = _PROPS_KEY_STRIP.sub(r"\1", cypher)
    return cypher


def lucene_terms(text: str) -> str:
    return " ".join(_LUCENE_SPECIAL.sub(r"\\\1", t) for t in text.split())


class _Session:
    def __init__(self, backend):
        self._b = backend

    def run(self, cypher: str, **params):
        return Result(self._b.run(cypher, params or None))

    def close(self):
        pass


class StoreReadOnly(ReadOnlyError):
    pass


class StoreClosed(RuntimeError):
    pass


class Neo4jBackend(TraversalBuilders, SearchFamily):
    driver_name = "neo4j"
    scoped_chunk_search = True
    capabilities = frozenset({
        "current_batch", "write_batch",
        "drop_vector_index", "drop_search_indexes", "ensure_search_indexes",
        "schedule_search_indexes", "table_columns", "exact_search",
        "tx", "reach", "path", "neighbors", "search", "explain", "profile",
    })
    traverse = staticmethod(qpp_traversal)

    @staticmethod
    def rel_type(var: str) -> str:
        return f"type({var})"

    last_open_error: str = ""
    close_wait_s: float = 4.0

    @classmethod
    def open(cls, cfg) -> "Neo4jBackend | None":
        db = cfg.database or {}
        try:
            import neo4j  # noqa: F401 — 드라이버가 없으면 사유를 말하고 멈춘다
        except ImportError:
            cls.last_open_error = "the neo4j driver is not installed in this build"
            return None
        if not cfg.database_secret:
            cls.last_open_error = ("no password for the database: the app passes it from the "
                                   "keyring when it starts the sidecar")
            return None
        try:
            store = cls(db["uri"], user=db["user"], password=cfg.database_secret,
                        database=db["database"], holder=cfg.lease_holder)
        except Exception as exc:   # noqa: BLE001 — 사유를 한 줄로 남긴다
            cls.last_open_error = f"{type(exc).__name__}: {_safe_error(exc)}"
            print(f"[neo4j] store open failed: {cls.last_open_error}", file=sys.stderr, flush=True)
            return None
        cls.last_open_error = ""
        if store.read_only:
            print(f"[neo4j] opened read-only: {store.read_only_reason}", file=sys.stderr, flush=True)
        return store

    def __init__(self, uri: str, *, user: str, password: str, database: str = "neo4j",
                 writer: bool = True, lease_ttl_s: float = 60.0, heartbeat: bool = True,
                 holder: str | None = None, timeout_s: float = DEFAULT_TIMEOUT_S):
        from neo4j import GraphDatabase, NotificationMinimumSeverity
        self.timeout_s = float(timeout_s)
        self.uri, self.database = uri, database
        self.holder = holder or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._ttl_ms = int(lease_ttl_s * 1000)
        self.read_only, self.read_only_reason = not writer, "" if writer else "opened read-only"
        self._writer_mode = bool(writer)
        self._lease_until = 0.0
        self.close_aborted_queries = 0
        self._stop = threading.Event()
        self._beat: threading.Thread | None = None
        self._batches = BatchSlot()
        self._batch_tx = threading.local()
        self._use = threading.Condition()
        self._users = 0
        self._closing = False
        self._mine = threading.local()
        self._driver = GraphDatabase.driver(
            uri, auth=(user, password), connection_timeout=self.timeout_s,
            connection_acquisition_timeout=self.timeout_s,
            notifications_min_severity=NotificationMinimumSeverity.OFF)
        try:
            self._driver.verify_connectivity()
            info = self._driver.get_server_info()
            self.server_version = (info.agent or "").split("/", 1)[-1]
            if _version_tuple(self.server_version) < VERSION_FLOOR:
                raise Neo4jVersionError(
                    f"Neo4j {self.server_version} is below the supported floor "
                    f"{VERSION_FLOOR[0]}.{VERSION_FLOOR[1]:02d}")
        except Exception:
            self._driver.close()
            raise
        if writer:
            self._ensure_lease_unique()
            self.try_acquire()
            if not self.read_only and heartbeat:
                self._beat = threading.Thread(target=self._heartbeat, name="vinc-neo4j-lease",
                                              daemon=True)
                self._beat.start()

    @contextmanager
    def _in_use(self):
        with self._use:
            if self._closing:
                raise StoreClosed("this Neo4j store is closed")
            self._users += 1
        self._mine.n = getattr(self._mine, "n", 0) + 1
        try:
            yield
        finally:
            self._mine.n -= 1
            with self._use:
                self._users -= 1
                self._use.notify_all()

    def _query_timeout(self, override: float | None = None) -> float:
        if override is not None:
            return float(override)
        control = _request_control.get()
        if control is None:
            return self.timeout_s
        control.check()
        return max(0.001, float(control.remaining()))

    def _lease(self, query: str, prev: str | None = None) -> dict | None:
        with self._in_use():
            return self._lease_now(query, prev)

    def _lease_now(self, query: str, prev: str | None = None) -> dict | None:
        def work(tx):
            rec = tx.run(query, {"h": self.holder, "ttl": self._ttl_ms, "prev": prev}).single()
            return rec.data() if rec else None
        with self._driver.session(database=self.database) as s:
            return s.execute_write(work)

    def _dedup_lease_nodes(self) -> int:
        def work(tx):
            rec = tx.run(_lease_dedup).single()
            if rec is None:
                return 0
            data = rec.data() if hasattr(rec, "data") else rec
            return int((data.get("removed") if isinstance(data, dict) else 0) or 0)
        with self._driver.session(database=self.database) as s:
            return int(s.execute_write(work) or 0)

    def _ensure_lease_unique(self) -> None:
        last = None
        for attempt in range(3):
            try:
                with self._driver.session(database=self.database) as s:
                    s.run(_LEASE_UNIQUE).consume()
                    return
            except Exception as exc:   # noqa: BLE001 — 동시에 만들면 한쪽이 진다; 있으면 된다
                last = exc
            try:
                with self._driver.session(database=self.database) as s:
                    if s.run("SHOW CONSTRAINTS YIELD name WHERE name = $n RETURN name",
                             n=_LEASE_CONSTRAINT).single():
                        return
            except Exception as exc:   # noqa: BLE001
                last = exc
            try:
                removed = self._dedup_lease_nodes()
                if removed > 0:
                    print(f"[neo4j] removed {removed} duplicate writer lease node(s) before creating constraint",
                          file=sys.stderr, flush=True)
                    with self._driver.session(database=self.database) as s:
                        s.run(_LEASE_UNIQUE).consume()
                        return
            except Exception as exc:   # noqa: BLE001
                last = exc
            time.sleep(0.2 * (attempt + 1))
        print(f"[neo4j] could not create the writer lease constraint, so two processes opening "
              f"at once may both write: {type(last).__name__}: {_safe_error(last)}",
              file=sys.stderr, flush=True)

    def try_acquire(self) -> bool:
        sent = time.monotonic()
        row = self._lease(_LEASE_ACQUIRE) or {}
        stale = self._own_dead_holder(row.get("holder"))
        if not row.get("ok") and stale:
            sent = time.monotonic()
            row = self._lease(_LEASE_ACQUIRE, prev=stale) or {}
        if row.get("ok"):
            self._lease_until = sent + self._ttl_ms / 1000
            self.read_only, self.read_only_reason = False, ""
            return True
        self.read_only = True
        self.read_only_reason = f"another Vinc process holds the writer lease ({row.get('holder')})"
        return False

    def _own_dead_holder(self, holder) -> str | None:
        mine, theirs = _HOLDER.match(self.holder), _HOLDER.match(holder or "")
        if not mine or not theirs or holder == self.holder:
            return None
        if (theirs["inst"], theirs["host"]) != (mine["inst"], mine["host"]):
            return None
        from .procutil import pid_alive
        return None if pid_alive(int(theirs["pid"])) else holder

    def _heartbeat(self) -> None:
        held = True
        while not self._stop.wait(max(1.0, self._ttl_ms / 3000)):
            try:
                ok = self.try_acquire()
            except StoreClosed:
                return
            except Exception as exc:       # noqa: BLE001 — 끊김은 다음 박동이 다시 본다
                print(f"[neo4j] lease renewal failed: {type(exc).__name__}: {_safe_error(exc)}",
                      file=sys.stderr, flush=True)
                continue
            if held and not ok:
                print(f"[neo4j] {self.read_only_reason}; this process is read-only now "
                      "and keeps trying to take the lease back", file=sys.stderr, flush=True)
            elif ok and not held:
                print("[neo4j] writer lease taken back; this process writes again",
                      file=sys.stderr, flush=True)
            held = ok

    def _lease_lapsed(self) -> bool:
        return not self.read_only and time.monotonic() >= self._lease_until

    def _writes_allowed(self) -> bool:
        return not self.read_only and not self._lease_lapsed()

    def _fence_tx(self, tx) -> None:
        if not self._writer_mode:
            return
        if self.read_only:
            raise self._write_refusal()
        rec = tx.run(_lease_fence, {"h": self.holder}).single()
        data = rec.data() if (rec is not None and hasattr(rec, "data")) else (rec or {})
        fenced = int((data.get("fenced") if isinstance(data, dict) else 0) or 0)
        if fenced < 1:
            self._lease_until = 0.0
            raise self._write_refusal()

    def _write_refusal(self) -> StoreReadOnly:
        if self.read_only:
            return self._read_only_error(RuntimeError("AccessMode"))
        return StoreReadOnly(
            "this Vinc process could not renew its writer lease before it ran out, so it "
            "does not write until a renewal succeeds")

    def writer_state(self) -> dict:
        lapsed = self._lease_lapsed()
        reason = "writer lease ran out without a renewal" if lapsed else self.read_only_reason
        return {"writer": self._writes_allowed(), "holder": self.holder, "reason": reason}

    def current_batch(self) -> Batch | None:
        return self._batches.get()

    @contextmanager
    def write_batch(self):
        outer = self._batches.get()
        if outer is not None:
            yield outer
            return
        from neo4j import READ_ACCESS, WRITE_ACCESS
        mode = READ_ACCESS if self.read_only else WRITE_ACCESS
        batch = Batch()
        limit = self._query_timeout()
        with self._in_use(), \
                self._driver.session(database=self.database, default_access_mode=mode) as s:
            tx = s.begin_transaction(timeout=limit)
            self._batch_tx.tx = tx
            self._batch_tx.limit = limit
            self._batch_tx.wrote = False
            self._batches.set(batch)
            committed = False
            try:
                yield batch
                if batch.broken is None:
                    flush(self, batch, lambda q, p: self.run(q, p))
                    if self._batch_tx.wrote:
                        if not self._writes_allowed():
                            raise self._write_refusal()
                        self._fence_tx(tx)
                    tx.commit()
                    committed = True
            finally:
                self._batches.set(None)
                self._batch_tx.tx = None
                self._batch_tx.wrote = False
                if not committed:
                    try:
                        tx.rollback()
                    except Exception:   # noqa: BLE001 — 이미 끝난 트랜잭션이면 되돌릴 것이 없다
                        pass
                tx.close()

    def run(self, query: str, params: dict | None = None, *, conn=None,
            raw: bool = False, timeout_s: float | None = None) -> list[dict]:
        write = _is_neo4j_write(query)
        ddl = write and _is_schema_ddl(query)
        if write and not self._writes_allowed():
            raise self._write_refusal()
        batch = self._batches.get()
        if batch is not None:
            batch.check()
            batch.statements += 1
            if write and not ddl:
                self._batch_tx.wrote = True
            try:
                return _rows(self._batch_tx.tx.run(to_neo4j_cypher(query), params or {}), raw=raw)
            except Exception as exc:
                if _timed_out(exc):
                    err = _timeout_error(query, self._batch_tx.limit)
                    batch.fail(err)
                    raise err from exc
                batch.fail(exc)
                raise
        from neo4j import READ_ACCESS, WRITE_ACCESS, Query
        mode = READ_ACCESS if self.read_only else WRITE_ACCESS
        limit = self._query_timeout(timeout_s)
        try:
            with self._in_use(), \
                    self._driver.session(database=self.database, default_access_mode=mode) as s:
                if write and self._writer_mode and not ddl:
                    tx = s.begin_transaction(timeout=limit)
                    committed = False
                    try:
                        out = _rows(tx.run(to_neo4j_cypher(query), params or {}), raw=raw)
                        self._fence_tx(tx)
                        tx.commit()
                        committed = True
                        return out
                    finally:
                        if not committed:
                            try:
                                tx.rollback()
                            except Exception:   # noqa: BLE001
                                pass
                        tx.close()
                result = s.run(Query(to_neo4j_cypher(query), timeout=limit), params or {})
                return _rows(result, raw=raw)
        except Exception as exc:
            if _timed_out(exc):
                raise _timeout_error(query, limit) from exc
            ro = self._read_only_error(exc) if self.read_only else None
            if ro is not None:
                raise ro from exc
            raise

    def _read_run(self, query: str, params: dict | None = None, *, raw: bool = False) -> list[dict]:
        from neo4j import READ_ACCESS, Query
        limit = self._query_timeout()
        try:
            with self._in_use(), \
                    self._driver.session(database=self.database, default_access_mode=READ_ACCESS) as s:
                return _rows(s.run(Query(to_neo4j_cypher(query), timeout=limit), params or {}), raw=raw)
        except Exception as exc:
            if _timed_out(exc):
                raise _timeout_error(query, limit) from exc
            if "AccessMode" in str(getattr(exc, "code", "") or exc):
                raise ReadOnlyError(_READER_REFUSAL) from exc
            raise

    def _read_only_error(self, exc: Exception) -> Exception | None:
        if "AccessMode" in str(getattr(exc, "code", "") or exc):
            return StoreReadOnly(
                f"this Vinc process opened the database read-only: {self.read_only_reason or 'read-only'}. "
                "Close the other Vinc that writes to it, or wait for its lease to run out")
        return None

    def tx(self, read_only: bool = False) -> "Neo4jTx":
        return Neo4jTx(self, read_only=read_only)

    def _plan_of(self, verb: str, query: str, params: dict | None,
                 timeout_s: float | None = None) -> Plan:
        if verb == "PROFILE" and is_write(query):
            raise ReadOnlyError("PROFILE is never run on a write")
        from neo4j import READ_ACCESS, Query
        limit = timeout_s or PLAN_TIMEOUT_S
        marker = f"vinc-plan-{uuid.uuid4().hex}"
        started = time.perf_counter()
        with self._in_use(), \
                self._driver.session(database=self.database, default_access_mode=READ_ACCESS) as s:
            timer = threading.Timer(limit, self._terminate_marked, args=(marker,))
            timer.daemon = True
            timer.start()
            try:
                result = s.run(Query(f"{verb} /* {marker} */ {to_neo4j_cypher(query)}", timeout=limit),
                               params or {})
                records = list(result)
                summary = result.consume()
            except Exception as exc:
                if time.perf_counter() - started >= limit:
                    raise TimeoutError(f"{verb} timeout after {limit}s") from exc
                raise
            finally:
                timer.cancel()
        wall = (time.perf_counter() - started) * 1000
        tree = (summary.profile if verb == "PROFILE" else summary.plan) or {}
        operators = list(_plan_operators(tree))
        return Plan(statement=query, operators=operators, text=_plan_text(tree), wall_ms=wall,
                    rows=len(records) if verb == "PROFILE" else 0, profiled=verb == "PROFILE")

    def _terminate_marked(self, marker: str) -> None:
        try:
            with self._driver.session(database=self.database) as s:
                ids = [r["transactionId"] for r in s.run(
                    "SHOW TRANSACTIONS YIELD transactionId, currentQuery "
                    "WHERE currentQuery CONTAINS $m RETURN transactionId", m=marker)]
                if ids:
                    s.run("TERMINATE TRANSACTIONS $ids", ids=ids).consume()
        except Exception as exc:   # noqa: BLE001
            print(f"[neo4j] plan timeout could not terminate: {_safe_error(exc)}", file=sys.stderr, flush=True)

    def explain(self, query: str, params: dict | None = None) -> Plan:
        return self._plan_of("EXPLAIN", query, params)

    def profile(self, query: str, params: dict | None = None, *,
                timeout_s: float | None = None) -> Plan:
        return self._plan_of("PROFILE", query, params, timeout_s)

    @contextmanager
    def session(self):
        yield _Session(self)

    def reader_view(self, *, writer=None):
        return _ReaderView(self)

    def provision(self, *, dim: int) -> list[str]:
        stmts = []
        for label, spec in {**node_table_specs(), **meta_table_specs(), **derived_table_specs()}.items():
            stmts.append(f"CREATE CONSTRAINT vinc_{label.lower()}_pk IF NOT EXISTS "
                         f"FOR (n:`{label}`) REQUIRE n.`{spec['pk']}` IS UNIQUE")
        stmts.append("CREATE INDEX vinc_identifierindex_term IF NOT EXISTS "
                     "FOR (i:_IdentifierIndex) ON (i.term)")
        stmts.append("CREATE INDEX vinc_identifierindex_target IF NOT EXISTS "
                     "FOR (i:_IdentifierIndex) ON (i.target_id)")
        stmts.append(_LEASE_UNIQUE)
        stmts.append(f"CREATE FULLTEXT INDEX {_FTS_INDEX} IF NOT EXISTS FOR (c:Chunk) ON EACH [c.lex] "
                     "OPTIONS {indexConfig: {`fulltext.analyzer`: 'whitespace'}}")
        for name, label in ((_VEC_INDEX, "ChunkVec"), (_NODE_VEC_INDEX, "NodeVec")):
            stmts.append(f"CREATE VECTOR INDEX {name} IF NOT EXISTS FOR (v:{label}) ON v.embedding "
                         "OPTIONS {indexConfig: {`vector.dimensions`: %d, "
                         "`vector.similarity_function`: 'cosine'}}" % int(dim))
        for stmt in stmts:
            self.run(stmt)
        from .entity_types import backfill as _entity_types_backfill
        _entity_types_backfill(self)
        from .embedded_schema import SCHEMA_VERSION
        from .embedded_schema import LEX_INDEX_KEY
        self.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = $v",
                 {"v": str(SCHEMA_VERSION)})
        self.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = 'ready'", {"k": LEX_INDEX_KEY})
        self.run("CALL db.awaitIndexes(60)", timeout_s=60 + self.timeout_s)
        from . import identifiers as _ididx
        _ididx.mark_ready_if_empty(self)
        if pkns.enabled():
            from .doc_pkns_migrate import migrate_doc_pkns
            migrate_doc_pkns(self, apply=True)
        return stmts

    def lex_ready(self) -> bool:
        return True

    def ensure_search_indexes(self, *, dim: int | None = None, conn=None) -> dict:
        return {}

    def schedule_search_indexes(self, *, dim: int | None = None) -> None:
        return None

    def drop_vector_index(self) -> None:
        return None

    def drop_search_indexes(self) -> None:
        return None

    def fulltext_search(self, text, top_k, filters=None, *, conn=None) -> list[dict]:
        from .lexical import lex_query
        q = lucene_terms(lex_query(text))
        if not q:
            return []
        k = int(top_k) * (OVERSAMPLE if filters else 1)
        params: dict = {"q": q, "k": k}
        where = filter_clause("node", filters, params)
        rows = self.run(
            f"CALL db.index.fulltext.queryNodes('{_FTS_INDEX}', $q) YIELD node, score "
            f"{where}"
            "RETURN node.chunk_id AS id, node.text AS text, node.lex AS lex, score "
            "ORDER BY score DESC LIMIT $k", params)
        return rows[:int(top_k)]

    def exact_search(self, terms, top_k, filters=None, *, conn=None) -> list[dict]:
        if not terms:
            return []
        from . import identifiers as ididx
        return ididx.exact_search_chunks(self, terms, top_k, filters)

    def _vector_index_dim(self, index_name: str) -> int | None:
        cache = getattr(self, "_vec_dims", None)
        if cache is None:
            cache = self._vec_dims = {}
        if index_name in cache:
            return cache[index_name]
        try:
            rows = self.run(
                "SHOW INDEXES YIELD name, options WHERE name = $name RETURN options",
                {"name": index_name}) or []
        except Exception:
            return None
        for r in rows:
            opts = r.get("options") or {}
            cfg = opts.get("indexConfig") if isinstance(opts, dict) else None
            val = cfg.get("vector.dimensions") if isinstance(cfg, dict) else None
            if isinstance(val, (int, float)) and int(val) > 0:
                dim = int(val)
                cache[index_name] = dim
                return dim
        return None

    def _check_vector_dim(self, index_name: str, embedding) -> None:
        from .arm_errors import VectorWidthMismatch
        dim = self._vector_index_dim(index_name)
        if dim is not None and len(embedding) != dim:
            raise VectorWidthMismatch(len(embedding), dim)

    def vector_search(self, embedding, top_k, filters=None, *, conn=None) -> list[dict]:
        self._check_vector_dim(_VEC_INDEX, embedding)
        k = int(top_k) * (OVERSAMPLE if filters else 1)
        params: dict = {"emb": list(embedding), "k": k * CHILD_FANOUT}
        where = filter_clause("p", filters, params)
        rows = self.run(
            f"CALL db.index.vector.queryNodes('{_VEC_INDEX}', $k, $emb) YIELD node AS v, score "
            "MATCH (p:Chunk {chunk_id: v.chunk_id}) "
            f"{where}"
            "RETURN p.chunk_id AS id, p.text AS text, 2 - 2 * score AS distance "
            "ORDER BY distance", params)
        return fold_children(rows, top_k)

    def node_vector_search(self, embedding, top_k, *, owner=None, conn=None,
                           use_index: bool = False, kinds=None) -> list[dict]:
        self._check_vector_dim(_NODE_VEC_INDEX, embedding)
        params: dict = {"emb": list(embedding), "k": int(top_k) * (OVERSAMPLE if owner or kinds else 1)}
        where = ""
        if owner:
            where, params["owner"] = "WHERE v.owner_id = $owner ", owner
        if kinds:
            where += ("AND " if where else "WHERE ") + "v.kind IN $kinds "
            params["kinds"] = list(kinds)
        rows = self.run(
            f"CALL db.index.vector.queryNodes('{_NODE_VEC_INDEX}', $k, $emb) YIELD node AS v, score "
            f"{where}"
            "RETURN v.node_id AS id, v.kind AS kind, v.title AS title, v.text AS text, "
            "2 - 2 * score AS distance ORDER BY distance", params)
        return rows[:int(top_k)]

    def validate_node_vector_hits(self, hits, *, owner=None):
        from store.node_mirror_state import validate
        try:
            return validate(self.run, hits, owner=owner)
        except Exception:
            raise RuntimeError("node_vector_validation_failed") from None

    def node_vector_count(self, *, owner=None) -> int:
        where = " WHERE n.owner_id = $owner" if owner else ""
        try:
            rows = self.run(
                f"MATCH (n:NodeVec){where} RETURN count(n) AS n",
                {"owner": owner} if owner else {}) or []
            return int(rows[0]["n"]) if rows else 0
        except Exception:
            raise RuntimeError("node_vector_status_unavailable") from None

    def chunk_vector_distances(self, chunk_ids, embedding, *, conn=None) -> dict[str, float]:
        self._check_vector_dim(_VEC_INDEX, embedding)
        rows = self.run(
            "MATCH (v:ChunkVec) WHERE v.chunk_id IN $ids "
            "RETURN v.chunk_id AS cid, min(1 - vector.similarity.cosine(v.embedding, $emb) * 2 + 1) AS d",
            {"ids": list(chunk_ids), "emb": list(embedding)})
        return {str(r["cid"]): float(r["d"]) for r in rows if r.get("d") is not None}

    def search_indexes(self) -> list[tuple[str, str]]:
        rows = self.run("SHOW INDEXES YIELD name, type, labelsOrTypes "
                        "WHERE type IN ['FULLTEXT', 'VECTOR'] RETURN name, labelsOrTypes")
        return [((r["labelsOrTypes"] or [""])[0], r["name"]) for r in rows]

    def table_names(self) -> set[str]:
        return {r["label"] for r in self.run("CALL db.labels() YIELD label RETURN label")}

    def table_columns(self, table: str) -> list[tuple[str, str]] | None:
        rows = self.run("CALL db.schema.nodeTypeProperties() YIELD nodeLabels, propertyName, "
                        "propertyTypes WHERE $t IN nodeLabels "
                        "RETURN propertyName AS name, propertyTypes AS types", {"t": table})
        if not rows:
            return None
        return [(r["name"], ",".join(r["types"] or [])) for r in rows if r["name"]]

    def close(self) -> None:
        self._stop.set()
        if self._beat is not None:
            self._beat.join(timeout=5)
        with self._use:
            self._closing = True
            own = getattr(self._mine, "n", 0)
            self._use.wait_for(lambda: self._users <= own, timeout=self.close_wait_s)
            busy = self._users - own
        self.close_aborted_queries = max(0, int(busy))
        if busy > 0:
            print(f"[neo4j] closing while {busy} queries still run on other threads "
                  f"(waited {self.close_wait_s:g}s); closing driver to bound shutdown",
                  file=sys.stderr, flush=True)
            if not self.read_only:
                print(f"[neo4j] keeping the writer lease until it expires in at most "
                      f"{self._ttl_ms / 1000:g}s instead of releasing it under running queries",
                      file=sys.stderr, flush=True)
        elif not self.read_only:
            try:
                self._lease_now(_LEASE_RELEASE)
            except Exception:                     # noqa: BLE001 — 닫기는 막지 않는다
                pass
        self._driver.close()


def _plan_operators(tree: dict, depth: int = 0):
    if not tree:
        return
    args = tree.get("args") or {}
    yield {"operator": str(tree.get("operatorType") or "").split("@", 1)[0], "id": depth,
           "rows": int(tree.get("rows") or args.get("Rows") or 0),
           "time_ms": float(tree.get("time") or args.get("Time") or 0) / 1_000_000}
    for child in tree.get("children") or ():
        yield from _plan_operators(child, depth + 1)


def _plan_text(tree: dict, depth: int = 0) -> str:
    if not tree:
        return ""
    lines = ["  " * depth + str(tree.get("operatorType") or "")]
    lines += [_plan_text(c, depth + 1) for c in tree.get("children") or ()]
    return "\n".join(lines)


class Neo4jTx:
    def __init__(self, backend: Neo4jBackend, read_only: bool = False):
        self._backend = backend
        self._read_only = bool(read_only)
        self._session_read_only: bool | None = None
        self._wrote = False
        self._session = None
        self._tx = None
        self._use = None
        self._limit = backend.timeout_s

    @property
    def read_only(self) -> bool:
        return self._read_only or bool(self._session_read_only) or not self._backend._writes_allowed()

    def __enter__(self) -> "Neo4jTx":
        from neo4j import READ_ACCESS, WRITE_ACCESS
        b = self._backend
        if b.current_batch() is not None:
            raise RuntimeError("a transaction is already open on this connection")
        self._use = b._in_use()
        self._use.__enter__()
        try:
            self._session_read_only = self._read_only or not b._writes_allowed()
            self._limit = b._query_timeout()
            self._session = b._driver.session(
                database=b.database,
                default_access_mode=READ_ACCESS if self._session_read_only else WRITE_ACCESS)
            self._tx = self._session.begin_transaction(timeout=self._limit)
        except BaseException:
            self._finish()
            raise
        return self

    def run(self, query: str, params: dict | None = None) -> list[dict]:
        if self._tx is None:
            raise RuntimeError("transaction is not open")
        write = _is_neo4j_write(query)
        if write:
            if self._read_only:
                raise ReadOnlyError("write refused in a read-only transaction")
            if self._session_read_only:
                raise StoreReadOnly(
                    "this transaction opened while the writer lease was unavailable (READ session); "
                    "open a new transaction now that writes are allowed")
            if not self._backend._writes_allowed():
                raise self._backend._write_refusal()
            if not _is_schema_ddl(query):
                self._wrote = True
        try:
            return _rows(self._tx.run(to_neo4j_cypher(query), params or {}), raw=False)
        except Exception as exc:
            if _timed_out(exc):
                raise _timeout_error(query, self._limit) from exc
            ro = self._backend._read_only_error(exc)
            if ro is not None:
                raise ro from exc
            raise

    def _finish(self) -> None:
        tx, session, use = self._tx, self._session, self._use
        self._tx = self._session = self._use = None
        self._session_read_only = None
        try:
            if tx is not None:
                tx.close()
        finally:
            try:
                if session is not None:
                    session.close()
            finally:
                if use is not None:
                    use.__exit__(None, None, None)

    def commit(self) -> None:
        if self._tx is None:
            return
        if self._wrote:
            if not self._backend._writes_allowed():
                refusal = self._backend._write_refusal()
                self.rollback()
                raise refusal
            try:
                self._backend._fence_tx(self._tx)
            except BaseException:
                self.rollback()
                raise
        try:
            self._tx.commit()
        finally:
            self._finish()

    def rollback(self) -> None:
        if self._tx is None:
            return
        try:
            self._tx.rollback()
        finally:
            self._finish()

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


class _ReaderView(TraversalBuilders, SearchFamily):
    driver_name = Neo4jBackend.driver_name
    scoped_chunk_search = True
    traverse = staticmethod(qpp_traversal)
    rel_type = staticmethod(Neo4jBackend.rel_type)
    lex_ready = Neo4jBackend.lex_ready
    ensure_search_indexes = Neo4jBackend.ensure_search_indexes
    fulltext_search = Neo4jBackend.fulltext_search
    exact_search = Neo4jBackend.exact_search
    vector_search = Neo4jBackend.vector_search
    node_vector_search = Neo4jBackend.node_vector_search
    validate_node_vector_hits = Neo4jBackend.validate_node_vector_hits
    node_vector_count = Neo4jBackend.node_vector_count
    chunk_vector_distances = Neo4jBackend.chunk_vector_distances
    search_indexes = Neo4jBackend.search_indexes
    table_names = Neo4jBackend.table_names
    table_columns = Neo4jBackend.table_columns
    _check_vector_dim = Neo4jBackend._check_vector_dim

    def __init__(self, backend: Neo4jBackend):
        self._b = backend

    def __getattr__(self, name):
        if name == "capabilities":
            return self._b.capabilities
        raise AttributeError(name)

    def _vector_index_dim(self, index_name: str) -> int | None:
        return self._b._vector_index_dim(index_name)

    def run(self, query: str, params: dict | None = None, *, conn=None,
            raw: bool = False) -> list[dict]:
        if _is_neo4j_write(query):
            raise ReadOnlyError(_READER_REFUSAL)
        read = getattr(self._b, "_read_run", None)
        if read is not None:
            return read(query, params, raw=raw)
        return self._b.run(query, params, raw=raw)

    def explain(self, query: str, params: dict | None = None) -> Plan:
        return self._b.explain(query, params)

    def profile(self, query: str, params: dict | None = None, *,
                timeout_s: float | None = None) -> Plan:
        return self._b.profile(query, params, timeout_s=timeout_s)

    @contextmanager
    def request_read_scope(self):
        yield

    @contextmanager
    def graph_snapshot_scope(self, control):
        token = _request_control.set(control)
        try:
            yield
            control.check()
        finally:
            _request_control.reset(token)

    def close(self) -> None:
        pass


_COUNTED_LABELS = ("Episode", "Concept", "Decision", "Bridge", "Domain", "Record",
                   "SkillExecution", "LearnerPattern", "Entity")
REMOTE_LATENCY_MS = 30.0
BLOCKING_RISKS = ("version_below_floor", "read_only_user")


def vinc_labels() -> set[str]:
    return set(node_table_specs()) | set(meta_table_specs()) | set(derived_table_specs()) | {LEASE_LABEL}


def inspect_database(uri: str, *, user: str, password: str, database: str,
                     timeout_s: float = DEFAULT_TIMEOUT_S) -> dict:
    import time
    from urllib.parse import urlsplit
    out: dict = {"ok": False, "problem": None, "detail": None, "reachable": False, "auth_ok": False,
                 "server_version": None, "edition": None, "version_supported": None,
                 "write_permission": None, "latency_ms": None,
                 "vinc_schema_version": None, "vinc_counts": {"nodes": 0, "docs": 0},
                 "foreign_labels": {"count": 0, "names": [], "nodes": 0},
                 "writer_lease": None, "risks": []}
    try:
        from neo4j import GraphDatabase, NotificationMinimumSeverity
        from neo4j.exceptions import AuthError, ClientError, Forbidden, ServiceUnavailable
    except ImportError:
        out["problem"] = "driver_missing"
        return out
    from .location import is_local_uri
    if urlsplit(uri).scheme not in ("neo4j+s", "neo4j+ssc", "bolt+s", "bolt+ssc") and not is_local_uri(uri):
        out["risks"].append("unencrypted_transport")
    driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=timeout_s,
                                  connection_acquisition_timeout=timeout_s,
                                  notifications_min_severity=NotificationMinimumSeverity.OFF)
    try:
        try:
            driver.verify_connectivity()
        except AuthError as exc:
            out.update(reachable=True, problem="auth_failed", detail=_safe_error(exc))
            return out
        except (ServiceUnavailable, OSError) as exc:
            out.update(problem="unreachable", detail=_safe_error(exc))
            return out
        out.update(reachable=True, auth_ok=True)
        info = driver.get_server_info()
        out["server_version"] = (info.agent or "").split("/", 1)[-1] or None
        out["version_supported"] = _version_tuple(out["server_version"] or "") >= VERSION_FLOOR
        if not out["version_supported"]:
            out["risks"].append("version_below_floor")
        with driver.session(database=database) as s:
            try:
                rows = s.run("CALL dbms.components() YIELD edition RETURN edition").data()
                out["edition"] = rows[0]["edition"] if rows else None
            except ClientError as exc:
                if "DatabaseNotFound" in (exc.code or ""):
                    out.update(problem="database_not_found", detail=_safe_error(exc))
                    return out
                raise
            rtts = []
            for _ in range(3):
                t0 = time.perf_counter()
                s.run("RETURN 1").consume()
                rtts.append((time.perf_counter() - t0) * 1000)
            out["latency_ms"] = round(sorted(rtts)[1], 1)
            if out["latency_ms"] > REMOTE_LATENCY_MS:
                out["risks"].append("remote_latency")
            vinc = vinc_labels()
            labels = [r["label"] for r in s.run("CALL db.labels() YIELD label RETURN label").data()]
            present = [lb for lb in labels if lb in vinc]
            foreign = sorted(lb for lb in labels if lb not in vinc)
            if present:
                row = s.run("MATCH (m:_SchemaMeta {key: 'schema_version'}) RETURN m.value AS v").single()
                out["vinc_schema_version"] = int(row["v"]) if row and str(row["v"]).isdigit() else None
                out["vinc_counts"]["nodes"] = s.run(
                    "MATCH (n) WHERE any(l IN labels(n) WHERE l IN $ls) RETURN count(n) AS c",
                    {"ls": list(_COUNTED_LABELS)}).single()["c"]
                out["vinc_counts"]["docs"] = s.run("MATCH (d:_DocMeta) RETURN count(d) AS c").single()["c"]
                lease = s.run(f"MATCH (l:{LEASE_LABEL} {{key: 'writer'}}) "
                              "RETURN l.holder AS holder, l.expires > timestamp() AS active").single()
                if lease is not None:
                    out["writer_lease"] = {"holder": lease["holder"], "active": bool(lease["active"])}
            if foreign:
                n = s.run("MATCH (n) WHERE none(l IN labels(n) WHERE l IN $ls) RETURN count(n) AS c",
                          {"ls": sorted(vinc)}).single()["c"]
                out["foreign_labels"] = {"count": len(foreign), "names": foreign[:20], "nodes": n}
                if n:
                    out["risks"].append("foreign_data_present")
            tx = s.begin_transaction()
            try:
                tx.run("CREATE (p:_VincProbe) DELETE p").consume()
                out["write_permission"] = True
            except (Forbidden, ClientError) as exc:
                if "Forbidden" in type(exc).__name__ or "Security" in (exc.code or "") \
                        or "AccessMode" in (exc.code or ""):
                    out["write_permission"] = False
                    out["risks"].append("read_only_user")
                else:
                    raise
            finally:
                tx.rollback()
        out["ok"] = True
        return out
    except Exception as exc:   # noqa: BLE001 — 확인은 사유를 돌려주지 예외로 죽지 않는다
        out.update(problem=out["problem"] or "error", detail=f"{type(exc).__name__}: {_safe_error(exc)}")
        return out
    finally:
        driver.close()
