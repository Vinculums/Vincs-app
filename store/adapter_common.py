# -*- coding: utf-8 -*-
from __future__ import annotations

CHILD_FANOUT = 4
OVERSAMPLE = 5

CHUNK_FILTER_KEYS = ("owner_id", "layer", "doc_id")


def owner_predicate(alias: str, param: str = "o") -> str:
    return f"{alias}.owner_id = ${param}"


def filter_clause(var: str, filters: dict | None, params: dict, *,
                  keyword: str = "WHERE") -> str:
    if not filters:
        return ""
    unknown = sorted(set(filters) - set(CHUNK_FILTER_KEYS))
    if unknown:
        raise ValueError(f"unsupported chunk search filter: {', '.join(unknown)} "
                         f"(Chunk columns: {', '.join(CHUNK_FILTER_KEYS)})")
    from . import pkns
    preds = []
    owner_val = filters.get("owner_id")
    for key in CHUNK_FILTER_KEYS:
        val = filters.get(key)
        if val is not None:
            if key == "doc_id" and owner_val:
                val = pkns.key(owner_val, val)
            preds.append(owner_predicate(var, key) if key == "owner_id" else f"{var}.{key} = ${key}")
            params[key] = val
    return (f"{keyword} " + " AND ".join(preds) + " ") if preds else ""


NODE_FILTER_KEYS = ("owner_id", "kind")


def validity_predicate(alias: str, term, label: str, params: dict) -> str:
    raise ValueError(f"validity window is not supported on {label} rows")


def compile_prefilter(index: str, prefilter) -> dict:
    from .backend import SEARCH_INDEXES, Eq, In, ValidAt
    if index not in SEARCH_INDEXES:
        raise ValueError(f"unknown search index: {index!r} (known: {', '.join(SEARCH_INDEXES)})")
    keys = NODE_FILTER_KEYS if index == "node_vector" else CHUNK_FILTER_KEYS
    eq: dict = {}
    among: dict = {}
    for term in getattr(prefilter, "terms", ()) or ():
        if isinstance(term, ValidAt):
            validity_predicate("node", term, "NodeVec" if index == "node_vector" else "Chunk", {})
        field_name = getattr(term, "field", None)
        if field_name not in keys:
            raise ValueError(f"unsupported {index} search filter: {field_name} "
                             f"(columns: {', '.join(keys)})")
        if field_name in eq or field_name in among:
            raise ValueError(f"{index} takes one term per field: {field_name} repeats")
        if isinstance(term, Eq):
            eq[field_name] = term.value
        elif isinstance(term, In) and index == "node_vector" and field_name == "kind":
            among[field_name] = tuple(term.values)
        else:
            raise ValueError(f"{type(term).__name__} on {field_name} is not supported by {index}")
    return {"eq": eq, "among": among}


def dispatch_search(store, index: str, query_or_vector, top_k: int, prefilter) -> list[dict]:
    spec = compile_prefilter(index, prefilter)
    eq, among = spec["eq"], spec["among"]
    if index == "chunk_fulltext":
        return store.fulltext_search(query_or_vector, top_k, eq or None)
    if index == "chunk_vector":
        return store.vector_search(query_or_vector, top_k, eq or None)
    kw: dict = {"owner": eq.get("owner_id")}
    if "kind" in eq:
        kw["kinds"] = (eq["kind"],)
    elif "kind" in among:
        kw["kinds"] = among["kind"]
    return store.node_vector_search(query_or_vector, top_k, **kw)


class SearchFamily:
    def search(self, index: str, query_or_vector, top_k: int, prefilter=None) -> list[dict]:
        return dispatch_search(self, index, query_or_vector, top_k, prefilter)


EXACT_SCAN_CAP = 200


def exact_clause(var: str, terms, params: dict) -> str:
    preds = []
    for i, t in enumerate(terms):
        params[f"exact{i}"] = str(t)
        preds.append(f"{var}.text CONTAINS $exact{i}")
    return "(" + " OR ".join(preds) + ")"


class Result:
    def __init__(self, records: list[dict]):
        self._records = records

    def __iter__(self):
        return iter(self._records)

    def single(self):
        return self._records[0] if self._records else None

    def data(self) -> list[dict]:
        return list(self._records)


def fold_children(rows, top_k) -> list[dict]:
    best: dict[str, dict] = {}
    for r in rows:
        best.setdefault(r.get("id"), r)
    return list(best.values())[:int(top_k)]
