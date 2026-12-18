from __future__ import annotations

import os
import shutil
import time
from contextlib import contextmanager

from . import pkns
from .adapter_common import CHUNK_FILTER_KEYS, OVERSAMPLE, Result, SearchFamily
from .backend import ConstraintError, Plan, ReadOnlyError
from .embedded_contract import TraversalBuilders, is_write, qpp_traversal

STORE_DIR = "relate"
PLAN_TIMEOUT_S = 5.0
FTS_INDEX = "chunk_ft"
NODE_VEC_INDEX = "node_vec"
PK_LABELS = (("Concept", "concept_id"), ("Record", "record_id"), ("Episode", "episode_id"),
             ("Decision", "decision_id"), ("Entity", "entity_id"), ("Bridge", "bridge_id"),
             ("Chunk", "chunk_id"), ("ChunkVec", "vec_id"), ("NodeVec", "vec_id"))
RANGE_INDEXES = (("Concept", "owner_id"), ("Record", "owner_id"), ("Episode", "owner_id"),
                 ("Decision", "owner_id"), ("Chunk", "owner_id"), ("ChunkVec", "chunk_id"),
                 ("NodeVec", "owner_id"))


def import_relate():
    try:
        import relate
    except ImportError:
        return None
    return relate


def _value(v):
    if isinstance(v, dict):
        return {k: _value(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_value(x) for x in v]
    to_dict = getattr(v, "to_dict", None)
    props = getattr(v, "properties", None)
    if props is not None and callable(to_dict):
        return {k: _value(x) for k, x in dict(props() if callable(props) else props).items()}
    return v


_REGEXP_CALL = "regexp_full_match("


def _call_args(text: str, start: int) -> tuple[list[str], int]:
    args, depth, quote, i, last = [], 0, None, start, start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                args.append(text[last:i].strip())
                return args, i + 1
            depth -= 1
        elif ch == "," and depth == 0:
            args.append(text[last:i].strip())
            last = i + 1
        i += 1
    raise ValueError("unbalanced regexp_full_match call")


def to_relate_cypher(query: str) -> str:
    out, pos = [], 0
    while (at := query.find(_REGEXP_CALL, pos)) >= 0:
        args, end = _call_args(query, at + len(_REGEXP_CALL))
        if len(args) != 2:
            raise ValueError("regexp_full_match takes two arguments")
        out.append(query[pos:at] + f"({to_relate_cypher(args[0])} =~ {args[1]})")
        pos = end
    out.append(query[pos:])
    return "".join(out)


def _rows(cursor) -> list[dict]:
    return [pkns.strip_deep({k: _value(x) for k, x in dict(r).items()}) for r in cursor]


def _flatten(node: dict, out: list[dict], depth: int = 0) -> None:
    actual = node.get("actual") or {}
    out.append({"operator": node.get("operator", ""), "id": len(out), "depth": depth,
                "details": node.get("details", ""), "rows": int(actual.get("rows") or 0),
                "time_ms": float(actual.get("time_ms") or 0.0)})
    for child in node.get("children") or ():
        _flatten(child, out, depth + 1)


def parse_plan(statement: str, plan: dict | None, *, wall_ms: float, profiled: bool) -> Plan:
    operators: list[dict] = []
    root = (plan or {}).get("root")
    if root:
        _flatten(root, operators)
    rows = operators[0]["rows"] if operators and profiled else 0
    text = "\n".join("  " * op["depth"] + f"{op['operator']} {op['details']}".rstrip()
                     for op in operators)
    return Plan(statement=statement, operators=operators, text=text, wall_ms=wall_ms,
                rows=rows, profiled=profiled)


class RelateTx:
    def __init__(self, store, read_only: bool = False):
        self._store = store
        self.read_only = bool(read_only) or store.read_only
        self._open = False

    def __enter__(self) -> "RelateTx":
        if self._store._in_tx:
            raise RuntimeError("a transaction is already open on this connection")
        self._store._conn.autocommit = False
        self._store._in_tx = True
        self._open = True
        return self

    def run(self, query: str, params: dict | None = None) -> list[dict]:
        if not self._open:
            raise RuntimeError("transaction is not open")
        if self.read_only and is_write(query):
            raise ReadOnlyError("write refused in a read-only transaction")
        return self._store._exec(query, params)

    def _end(self, commit: bool) -> None:
        if not self._open:
            return
        self._open = False
        conn = self._store._conn
        try:
            conn.commit() if commit else conn.rollback()
        finally:
            conn.autocommit = True
            self._store._in_tx = False

    def commit(self) -> None:
        self._end(True)

    def rollback(self) -> None:
        self._end(False)

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._end(exc_type is None)
        return False


class _Session:
    def __init__(self, store):
        self._store = store

    def run(self, cypher: str, **params):
        return Result(self._store.run(cypher, params or None))

    def close(self):
        pass


class RelateBackend(TraversalBuilders, SearchFamily):
    driver_name = "relate"
    scoped_chunk_search = True
    capabilities = frozenset({"snapshot", "ensure_search_indexes", "tx", "reach", "path",
                              "neighbors", "explain", "profile", "search"})
    traverse = staticmethod(qpp_traversal)

    @staticmethod
    def rel_type(var: str) -> str:
        return f"type({var})"

    def __init__(self, path: str, *, read_only: bool = False, embedding_dim: int = 1024):
        relate = import_relate()
        if relate is None:
            raise RuntimeError("the relate package is not installed")
        self.store_path = path
        self.read_only = bool(read_only)
        self.embedding_dim = int(embedding_dim)
        self._relate = relate
        self._conn = relate.connect(path, read_only=self.read_only)
        self._in_tx = False

    @classmethod
    def open(cls, cfg, *, read_only: bool = False) -> "RelateBackend":
        path = os.path.join(cfg.data_dir, STORE_DIR)
        if not read_only:
            os.makedirs(path, exist_ok=True)
        return cls(path, read_only=read_only, embedding_dim=cfg.embedding_dim)

    def close(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            if not self.read_only:
                conn.flush()
            conn.close()

    def snapshot(self, dest_dir: str) -> str:
        self._conn.flush()
        target = os.path.join(dest_dir, STORE_DIR)
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(self.store_path, target)
        if os.path.exists(os.path.join(target, ".relate.writer")):
            os.remove(os.path.join(target, ".relate.writer"))
        return dest_dir

    def _exec(self, query: str, params: dict | None = None) -> list[dict]:
        try:
            return _rows(self._conn.execute(to_relate_cypher(query), params or {}))
        except self._relate.IntegrityError as exc:
            raise ConstraintError(str(exc)) from exc
        except self._relate.OperationalError as exc:
            if "ReadOnly" in str(exc):
                raise ReadOnlyError(str(exc)) from exc
            raise

    def run(self, query: str, params: dict | None = None, **_kw) -> list[dict]:
        if self.read_only and is_write(query):
            raise ReadOnlyError("this store was opened read-only")
        return self._exec(query, params)

    @contextmanager
    def session(self):
        yield _Session(self)

    def tx(self, read_only: bool = False) -> RelateTx:
        return RelateTx(self, read_only)

    def provision(self, *, dim: int) -> list[str]:
        made = []
        for label, pk in PK_LABELS:
            name = f"{label.lower()}_pk"
            self._exec(f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) "
                       f"REQUIRE n.{pk} IS UNIQUE")
            made.append(name)
        for label, prop in RANGE_INDEXES:
            name = f"{label.lower()}_{prop}"
            self._exec(f"CREATE INDEX {name} IF NOT EXISTS FOR (n:{label}) ON (n.{prop})")
            made.append(name)
        made += list(self.ensure_search_indexes(dim=dim)["indexes"])
        return made

    def ensure_search_indexes(self, *, dim: int | None = None) -> dict:
        dim = int(dim or self.embedding_dim)
        self._exec(f"CREATE FULLTEXT INDEX {FTS_INDEX} IF NOT EXISTS FOR (n:Chunk) ON EACH [n.lex] "
                   "OPTIONS {indexConfig:{`fulltext.analyzer`:'english'}}")
        self._exec(f"CREATE VECTOR INDEX {NODE_VEC_INDEX} IF NOT EXISTS FOR (n:NodeVec) "
                   "ON n.embedding WITH [n.owner_id, n.kind] OPTIONS {indexConfig:"
                   f"{{`vector.dimensions`:{dim},`vector.similarity_function`:'cosine'}}}}")
        return {"indexes": [FTS_INDEX, NODE_VEC_INDEX]}

    @staticmethod
    def _chunk_where(var: str, filters: dict | None, params: dict) -> str:
        filters = dict(filters or {})
        unknown = sorted(set(filters) - set(CHUNK_FILTER_KEYS))
        if unknown:
            raise ValueError(f"unsupported chunk search filter: {', '.join(unknown)} "
                             f"(Chunk columns: {', '.join(CHUNK_FILTER_KEYS)})")
        owner_val = filters.get("owner_id")
        preds = []
        for key in CHUNK_FILTER_KEYS:
            if filters.get(key) is not None:
                val = filters[key]
                if key == "doc_id" and owner_val:
                    val = pkns.key(owner_val, val)
                preds.append(f"{var}.{key} = ${key}")
                params[key] = val
        return " AND ".join(preds)

    def fulltext_search(self, text, top_k, filters=None) -> list[dict]:
        from .lexical import lex_query
        q = lex_query(text)
        if not q.strip():
            return []
        params: dict = {"q": q, "k": int(top_k) * (OVERSAMPLE if filters else 1),
                        "top": int(top_k)}
        where = self._chunk_where("node", filters, params)
        cypher = (f"MATCH (node:Chunk) SEARCH node IN (FULLTEXT INDEX {FTS_INDEX} FOR $q LIMIT $k) "
                  "SCORE AS score " + (f"WHERE {where} " if where else "")
                  + "RETURN node.chunk_id AS id, node.text AS text, node.lex AS lex, score "
                    "ORDER BY score DESC, id LIMIT $top")
        return self._exec(cypher, params)

    def vector_search(self, embedding, top_k, filters=None) -> list[dict]:
        params: dict = {"e": [float(x) for x in embedding], "k": int(top_k)}
        where = self._chunk_where("p", filters, params)
        cypher = ("MATCH (p:Chunk) " + (f"WHERE {where} " if where else "")
                  + "MATCH (v:ChunkVec) WHERE v.chunk_id = p.chunk_id AND v.embedding IS NOT NULL "
                    "WITH p, max(vector.similarity.cosine(v.embedding, $e)) AS s "
                    "RETURN p.chunk_id AS id, p.text AS text, 2.0 - 2.0 * s AS distance "
                    "ORDER BY distance, id LIMIT $k")
        return self._exec(cypher, params)

    def node_vector_search(self, embedding, top_k, *, owner=None, kinds=None) -> list[dict]:
        params: dict = {"e": [float(x) for x in embedding], "k": int(top_k)}
        preds = []
        if owner is not None:
            preds.append("node.owner_id = $owner")
            params["owner"] = owner
        if kinds:
            preds.append("node.kind IN $kinds")
            params["kinds"] = list(kinds)
        where = (" WHERE " + " AND ".join(preds)) if preds else ""
        cypher = (f"MATCH (node:NodeVec) SEARCH node IN (VECTOR INDEX {NODE_VEC_INDEX} FOR $e"
                  f"{where} LIMIT $k) SCORE AS s "
                  "RETURN node.node_id AS id, node.kind AS kind, node.title AS title, "
                  "node.text AS text, 2.0 - 2.0 * s AS distance ORDER BY distance, id")
        return self._exec(cypher, params)

    def _plan_of(self, verb: str, query: str, params: dict | None,
                 timeout_s: float | None = None) -> Plan:
        if verb == "PROFILE" and is_write(query):
            raise ReadOnlyError("PROFILE is never run on a write")
        conn = self._conn
        saved = conn.statement_timeout
        conn.statement_timeout = float(timeout_s or PLAN_TIMEOUT_S)
        started = time.perf_counter()
        try:
            cur = conn.execute(f"{verb} {query}", params or {})
            cur.fetchall()
            plan = cur.consume().plan
        except self._relate.OperationalError as exc:
            if "timed out" in str(exc):
                raise TimeoutError(f"statement timeout: {exc}") from exc
            raise
        finally:
            conn.statement_timeout = saved
        wall = (time.perf_counter() - started) * 1000
        return parse_plan(query, plan, wall_ms=wall, profiled=verb == "PROFILE")

    def explain(self, query: str, params: dict | None = None) -> Plan:
        return self._plan_of("EXPLAIN", query, params)

    def profile(self, query: str, params: dict | None = None, *,
                timeout_s: float | None = None) -> Plan:
        return self._plan_of("PROFILE", query, params, timeout_s)
