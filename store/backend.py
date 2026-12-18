# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from .arm_errors import VectorWidthMismatch  # noqa: F401
from .config import StoreConfig, load_config


@runtime_checkable
class GraphStore(Protocol):
    def run(self, query: str, params: dict | None = None) -> list[dict]: ...
    def session(self): ...
    def provision(self, *, dim: int) -> list[str]: ...
    def vector_search(self, embedding: list[float], top_k: int,
                      filters: dict | None = None) -> list[dict]: ...
    def fulltext_search(self, text: str, top_k: int,
                        filters: dict | None = None) -> list[dict]: ...
    def snapshot(self, dest_dir: str) -> str: ...
    def close(self) -> None: ...


class StoreContractError(RuntimeError):
    pass


class ReadOnlyError(StoreContractError):
    pass


class ConstraintError(StoreContractError):
    pass


TRAVERSAL_SEMANTICS = ("shortest", "trail")

SEARCH_INDEXES = ("chunk_fulltext", "chunk_vector", "node_vector")


@dataclass(frozen=True)
class Eq:
    field: str
    value: object


@dataclass(frozen=True)
class In:
    field: str
    values: tuple


@dataclass(frozen=True)
class Range:
    field: str
    lo: object = None
    hi: object = None


@dataclass(frozen=True)
class ValidAt:
    start: str
    end: str


@dataclass(frozen=True)
class Filter:
    terms: tuple = ()

    @classmethod
    def of(cls, filters=None, **extra) -> "Filter":
        if isinstance(filters, Filter):
            base = filters.terms
        else:
            base = tuple(Eq(k, v) for k, v in dict(filters or {}).items() if v is not None)
        more = []
        for k, v in extra.items():
            if v is None:
                continue
            more.append(In(k, tuple(v)) if isinstance(v, (list, tuple, set, frozenset)) else Eq(k, v))
        return cls(base + tuple(more))

    def __bool__(self) -> bool:
        return bool(self.terms)


@dataclass(frozen=True)
class Seed:
    label: str
    key: str


@dataclass
class Plan:
    statement: str
    operators: list[dict] = field(default_factory=list)
    text: str = ""
    wall_ms: float = 0.0
    rows: int = 0
    profiled: bool = False

    def to_dict(self) -> dict:
        return {"statement": self.statement, "operators": list(self.operators), "text": self.text,
                "wall_ms": self.wall_ms, "rows": self.rows, "profiled": self.profiled}


@runtime_checkable
class Tx(Protocol):
    read_only: bool

    def run(self, query: str, params: dict | None = None) -> list[dict]: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def __enter__(self) -> "Tx": ...
    def __exit__(self, exc_type, exc, tb) -> bool | None: ...


@runtime_checkable
class Lifecycle(Protocol):
    capabilities: frozenset

    @classmethod
    def open(cls, cfg: StoreConfig, *, read_only: bool = False): ...
    def close(self) -> None: ...
    def snapshot(self, dest_dir: str) -> str: ...


@runtime_checkable
class Transactions(Protocol):
    def tx(self, read_only: bool = False) -> Tx: ...


@runtime_checkable
class Traversal(Protocol):
    def reach(self, seed: Seed, depth: int, *, rels: tuple[str, ...] | None = None,
              target_labels: tuple[str, ...] | None = None, semantics: str = "shortest",
              with_depth: bool = False, owner: str | None = None,
              include_seed: bool = False, edge_types: tuple[str, ...] | None = None,
              target_types: tuple[str, ...] | None = None,
              direction: str = "both") -> list[dict]: ...
    def path(self, a: Seed, b: Seed, *, rels: tuple[str, ...], max_depth: int,
             owner: str | None = None, limit: int = 25) -> list[dict]: ...
    def neighbors(self, seed: Seed, *, rels: tuple[str, ...] | None = None,
                  target_labels: tuple[str, ...] | None = None,
                  owner: str | None = None) -> list[dict]: ...


@runtime_checkable
class Search(Protocol):
    def search(self, index: str, query_or_vector, top_k: int,
               prefilter: Filter | None = None) -> list[dict]: ...


@runtime_checkable
class Query(Protocol):
    def run(self, query: str, params: dict | None = None) -> list[dict]: ...
    def explain(self, query: str, params: dict | None = None) -> Plan: ...
    def profile(self, query: str, params: dict | None = None) -> Plan: ...


CONTRACT_FAMILIES: dict[str, frozenset[str]] = {
    "lifecycle": frozenset({"snapshot"}),
    "transactions": frozenset({"tx"}),
    "traversal": frozenset({"reach", "path", "neighbors"}),
    "search": frozenset({"search"}),
    "query": frozenset({"explain", "profile"}),
}

CONTRACT_OPERATIONS = frozenset().union(*CONTRACT_FAMILIES.values())


def lacks(store, name: str) -> bool:
    if name not in CONTRACT_OPERATIONS:
        raise KeyError(f"unknown contract operation: {name}")
    return name not in capabilities(store)


OPTIONAL_OPERATIONS = frozenset({
    "current_batch", "write_batch", "in_manual_transaction",
    "drop_vector_index", "drop_search_indexes", "ensure_search_indexes",
    "schedule_search_indexes", "is_fts_inconsistent", "rebuild_fts_index",
    "heal_fts_index", "drop_hnsw_indexes",
    "migrate_lex_index", "table_columns", "copy_from_csv", "ensure_rel_pair",
    "snapshot", "exact_search",
    "tx", "reach", "path", "neighbors", "explain", "profile", "search",
})

STATE_FLAGS = frozenset({
    "fts_index_remnant",
    "scoped_chunk_search", "read_only",
})


def capabilities(store) -> frozenset[str]:
    declared = getattr(store, "capabilities", None)
    if isinstance(declared, frozenset):
        return declared
    return frozenset(n for n in OPTIONAL_OPERATIONS if getattr(store, n, None) is not None)


def operation(store, name: str):
    if name not in OPTIONAL_OPERATIONS:
        raise KeyError(f"unknown optional store operation: {name}")
    declared = getattr(store, "capabilities", None)
    if isinstance(declared, frozenset) and name not in declared:
        return None
    return getattr(store, name, None)


def flag(store, name: str):
    if name not in STATE_FLAGS:
        raise KeyError(f"unknown store state flag: {name}")
    return getattr(store, name, False)


def rel_type(store, var: str) -> str:
    own = getattr(store, "rel_type", None)
    if callable(own):
        return own(var)
    from .embedded_contract import embedded_rel_type
    return embedded_rel_type(var)


def search(store, index: str, query_or_vector, top_k: int, prefilter=None) -> list[dict]:
    own = getattr(store, "search", None)
    if callable(own):
        return own(index, query_or_vector, top_k, Filter.of(prefilter))
    from .adapter_common import dispatch_search
    return dispatch_search(store, index, query_or_vector, top_k, Filter.of(prefilter))


def open_store(cfg: StoreConfig | None = None, *, read_only: bool = False) -> GraphStore | None:
    cfg = cfg or load_config()
    global _blocked
    _clear_open_errors()
    _blocked = str((cfg.extra or {}).get("open_blocked") or "")
    if _blocked:
        return None
    backend = (cfg.backend or "embedded").lower()
    if backend == "embedded":
        from .embedded_backend import EmbeddedBackend
        return EmbeddedBackend.open(cfg, read_only=True) if read_only else EmbeddedBackend.open(cfg)
    if backend == "neo4j":
        from .neo4j_backend import Neo4jBackend
        return Neo4jBackend.open(cfg)
    raise ValueError(
        f"unknown/unsupported store backend: {cfg.backend!r} (supported: embedded, neo4j)")


_blocked = ""


def _clear_open_errors() -> None:
    global _blocked
    _blocked = ""
    from .embedded_backend import EmbeddedBackend
    from .neo4j_backend import Neo4jBackend
    EmbeddedBackend.last_open_error = ""
    Neo4jBackend.last_open_error = ""


def last_open_error() -> str:
    from .embedded_backend import EmbeddedBackend
    from .neo4j_backend import Neo4jBackend
    return _blocked or Neo4jBackend.last_open_error or EmbeddedBackend.last_open_error
