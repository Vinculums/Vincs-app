from __future__ import annotations

import re
import time

from . import pkns
from .adapter_common import SearchFamily
from .backend import TRAVERSAL_SEMANTICS, Plan, ReadOnlyError, Seed

PLAN_TIMEOUT_S = 5.0


def is_write(query: str) -> bool:
    from .embedded_backend import is_write as classify
    return classify(query)

_BOX = re.compile(r"│\s*([A-Z][A-Z0-9_]*)\[(\d+)\]\s*│")
_TUPLES = re.compile(r"NumOutputTuples:\s*(\d+)")
_EXEC = re.compile(r"ExecutionTime:\s*([\d.]+)")

CONTRACT_CAPABILITIES = frozenset({"tx", "reach", "path", "neighbors", "explain", "profile", "search"})


def embedded_rel_type(var: str) -> str:
    return f"label({var})"


def _pk(label: str) -> str:
    from .embedded_schema import node_table_specs
    specs = node_table_specs()
    if label not in specs:
        raise ValueError(f"unknown node label: {label!r}")
    return specs[label]["pk"]


def _rel_types(rels) -> str:
    for r in rels:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", r):
            raise ValueError(f"bad relationship type: {r!r}")
    return ":" + "|".join(rels)


_NATIVE_SELECTOR = {"shortest": "SHORTEST", "trail": "TRAIL", "all_shortest": "ALL SHORTEST"}
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/-]{0,199}")
DIRECTIONS = ("both", "out", "in")


def safe_name(n) -> bool:
    return isinstance(n, str) and bool(_NAME.fullmatch(n))


def type_literals(names) -> str:
    names = tuple(names or ())
    for n in names:
        if not safe_name(n):
            raise ValueError(f"bad type name: {n!r}")
    return "[" + ", ".join(f"'{n}'" for n in names) + "]"


def _arrows(direction: str) -> tuple[str, str]:
    if direction not in DIRECTIONS:
        raise ValueError(f"unknown direction: {direction!r}")
    return {"both": ("-", "-"), "out": ("-", "->"), "in": ("<-", "-")}[direction]


def native_traversal(rels, depth: int, kind: str, *, edge_types=None,
                     direction: str = "both") -> tuple[str, str]:
    from .embedded_schema import INDEX_RELS
    selector = _NATIVE_SELECTOR[kind]
    left, right = _arrows(direction)
    if edge_types:
        if not rels:
            raise ValueError("edge_types needs rels")
        return "", (f"{left}[{_rel_types(rels)}* {selector} 1..{int(depth)} "
                    f"(r, _ | WHERE r.type IN {type_literals(edge_types)})]{right}")
    if rels:
        return "", f"{left}[{_rel_types(rels)}* {selector} 1..{int(depth)}]{right}"
    banned = ", ".join(f"'{r}'" for r in INDEX_RELS)
    return "", f"-[* {selector} 1..{int(depth)} (r, _ | WHERE NOT label(r) IN [{banned}])]-"


_QPP_SELECTOR = {"shortest": "SHORTEST 1 ", "trail": "", "all_shortest": "ALL SHORTEST "}


def qpp_traversal(rels, depth: int, kind: str, *, edge_types=None,
                  direction: str = "both") -> tuple[str, str]:
    left, right = _arrows(direction)
    if edge_types:
        if not rels:
            raise ValueError("edge_types needs rels")
        rel = f"[r{_rel_types(rels)} WHERE r.type IN {type_literals(edge_types)}]"
    else:
        rel = f"[{_rel_types(rels)}]" if rels else "[]"
    return _QPP_SELECTOR[kind], f"{left}{rel}{right}{{1,{int(depth)}}}"


def _typed_hop(traverse, rels, depth, semantics, edge_types, direction):
    if not edge_types and direction == "both":
        return traverse(rels, depth, semantics)
    return traverse(rels, depth, semantics, edge_types=edge_types, direction=direction)


def reach_query(seed: Seed, depth: int, *, rels=None, target_labels=None, semantics: str = "shortest",
                with_depth: bool = False, owner: str | None = None,
                include_seed: bool = False, traverse=native_traversal,
                edge_types=None, target_types=None, direction: str = "both") -> tuple[str, dict]:
    if semantics not in TRAVERSAL_SEMANTICS:
        raise ValueError(f"unknown traversal semantics: {semantics!r}")
    depth = int(depth)
    if depth < 1:
        raise ValueError("depth must be at least 1")
    params: dict = {"seed": pkns.key(owner, seed.key)}
    n_where = f"n.{_pk(seed.label)} = $seed"
    if owner:
        n_where += " AND n.owner_id = $owner"
        params["owner"] = owner
    labels = tuple(target_labels or ())
    if not rels:
        from .embedded_schema import REACH_RELS
        rels = REACH_RELS
    prefix, hop = _typed_hop(traverse, rels, depth, semantics, tuple(edge_types or ()), direction)
    type_cond = []
    if target_types:
        params["target_types"] = list(target_types)
        type_cond = [f"(m.type IN $target_types OR any(t IN coalesce(m.types, []) "
                     f"WHERE t IN {type_literals(target_types)}))"]
        if labels and set(labels) != {"Entity"}:
            raise ValueError("target_types applies to Entity targets only")
    bind = "p = " if with_depth else ""
    head = (f"MATCH (n:{seed.label}) WHERE {n_where} "
            f"MATCH {bind}{prefix}(n){hop}")
    tail = ("RETURN id, min(length(p)) AS hops" if with_depth else "RETURN DISTINCT id")
    if len(labels) == 1:
        id_expr = f"m.{_pk(labels[0])}"
        conds = ([] if include_seed else [f"{id_expr} <> $seed"]) + type_cond
        if owner:
            conds.append("m.owner_id = $owner")
        where = f" WHERE {' AND '.join(conds)}" if conds else ""
        ret = (f"RETURN {id_expr} AS id, min(length(p)) AS hops" if with_depth
               else f"RETURN DISTINCT {id_expr} AS id")
        return f"{head}(m:{labels[0]}){where} {ret}", params
    if not labels:
        raise ValueError("target_labels is required")
    id_expr = "coalesce(" + ", ".join(f"m.{_pk(lb)}" for lb in labels) + ")"
    conds = ["id IS NOT NULL"]
    if not include_seed:
        conds.append(f"coalesce(m.{_pk(seed.label)} <> $seed, true)")
    if owner:
        conds.append("m.owner_id = $owner")
    carry = "m, p" if with_depth else "m"
    return (f"{head}(m) WITH {carry}, {id_expr} AS id WHERE {' AND '.join(conds)} {tail}", params)


def path_query(a: Seed, b: Seed, *, rels, max_depth: int, owner: str | None = None,
               limit: int = 25, traverse=native_traversal) -> tuple[str, dict]:
    depth = int(max_depth)
    if depth < 1:
        raise ValueError("max_depth must be at least 1")
    params: dict = {"a": pkns.key(owner, a.key), "b": pkns.key(owner, b.key)}
    a_where, b_where = f"a.{_pk(a.label)} = $a", f"b.{_pk(b.label)} = $b"
    if owner:
        a_where += " AND a.owner_id = $owner"
        b_where += " AND b.owner_id = $owner"
        params["owner"] = owner
    prefix, hop = traverse(rels, depth, "all_shortest")
    return (f"MATCH (a:{a.label}) WHERE {a_where} "
            f"MATCH (b:{b.label}) WHERE {b_where} "
            f"MATCH p = {prefix}(a){hop}(b) "
            f"RETURN nodes(p) AS ns, length(p) AS len ORDER BY len LIMIT {int(limit)}", params)


def parse_plan(statement: str, text: str, *, wall_ms: float, profiled: bool) -> Plan:
    operators: list[dict] = []
    starts = [m for m in _BOX.finditer(text)]
    for i, m in enumerate(starts):
        chunk = text[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        rows = _TUPLES.search(chunk)
        took = _EXEC.search(chunk)
        operators.append({"operator": m[1], "id": int(m[2]),
                          "rows": int(rows[1]) if rows else 0,
                          "time_ms": float(took[1]) if took else 0.0})
    rows = next((op["rows"] for op in operators if op["operator"] == "RESULT_COLLECTOR"), 0)
    return Plan(statement=statement, operators=operators, text=text, wall_ms=wall_ms,
                rows=rows, profiled=profiled)


class TraversalBuilders:
    traverse = staticmethod(native_traversal)
    rel_type = staticmethod(embedded_rel_type)

    def reach_query(self, seed: Seed, depth: int, **kw) -> tuple[str, dict]:
        return reach_query(seed, depth, traverse=self.traverse, **kw)

    def path_query(self, a: Seed, b: Seed, **kw) -> tuple[str, dict]:
        return path_query(a, b, traverse=self.traverse, **kw)

    def reach(self, seed: Seed, depth: int, **kw) -> list[dict]:
        return self.run(*self.reach_query(seed, depth, **kw))

    def path(self, a: Seed, b: Seed, **kw) -> list[dict]:
        return self.run(*self.path_query(a, b, **kw))

    def neighbors(self, seed: Seed, *, rels=None, target_labels=None, owner=None) -> list[dict]:
        return self.reach(seed, 1, rels=rels, target_labels=target_labels, owner=owner)


class ContractReads(TraversalBuilders, SearchFamily):

    def _own_db(self):
        return getattr(self, "_db", None) or getattr(getattr(self, "_backend", None), "_db", None)

    def _isolated_rows(self, statement: str, params: dict | None, timeout_s: float) -> list[dict]:
        from .embedded_backend import _exec_to_dicts, _open_connection, import_driver
        db = self._own_db()
        drv, _ = import_driver()
        if db is None or drv is None:
            raise RuntimeError("no database handle for an isolated connection")
        conn = _open_connection(drv, db)
        try:
            conn.set_query_timeout(max(1, int(timeout_s * 1000)))
            return _exec_to_dicts(conn, statement, params or None)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _plan_of(self, verb: str, query: str, params: dict | None,
                 timeout_s: float | None = None) -> Plan:
        if verb == "PROFILE" and is_write(query):
            raise ReadOnlyError("PROFILE is never run on a write")
        started = time.perf_counter()
        rows = self._isolated_rows(f"{verb} {query}", params, timeout_s or PLAN_TIMEOUT_S)
        wall = (time.perf_counter() - started) * 1000
        text = "\n".join(str(v) for r in rows for v in r.values())
        return parse_plan(query, text, wall_ms=wall, profiled=verb == "PROFILE")

    def explain(self, query: str, params: dict | None = None) -> Plan:
        return self._plan_of("EXPLAIN", query, params)

    def profile(self, query: str, params: dict | None = None, *,
                timeout_s: float | None = None) -> Plan:
        return self._plan_of("PROFILE", query, params, timeout_s)


class EmbeddedTx:
    def __init__(self, backend, read_only: bool = False):
        self._backend = backend
        self.read_only = bool(read_only)
        self._open = False

    def __enter__(self) -> "EmbeddedTx":
        if self._backend.current_batch() is not None or self._backend.in_manual_transaction():
            raise RuntimeError("a transaction is already open on this connection")
        self._backend._conn.execute("BEGIN TRANSACTION READ ONLY" if self.read_only
                                    else "BEGIN TRANSACTION")
        self._backend._manual_tx.open = True
        self._open = True
        return self

    def run(self, query: str, params: dict | None = None) -> list[dict]:
        if not self._open:
            raise RuntimeError("transaction is not open")
        if self.read_only and is_write(query):
            raise ReadOnlyError("write refused in a read-only transaction")
        return self._backend._run_in_tx(query, params)

    def _end(self, verb: str) -> None:
        if not self._open:
            return
        self._open = False
        self._backend._manual_tx.open = False
        self._backend._conn.execute(verb)

    def commit(self) -> None:
        self._end("COMMIT")

    def rollback(self) -> None:
        try:
            self._end("ROLLBACK")
        except Exception as exc:
            if "no active transaction" not in str(exc).lower():
                raise

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False
