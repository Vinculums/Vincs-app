# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import re
import tempfile
from collections.abc import Iterable, Sequence
from pathlib import Path

from . import backend, embedded_schema

_ident_re = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
_vec_type_re = re.compile(r"^(?:FLOAT|DOUBLE)\[\d+\]$")
_unsafe_list_chars = frozenset(",'\"[]\\\n\r\t")
_default_patch_chunk = 2500
_min_patch_chunk = 1


def supports_bulk_csv(store) -> bool:
    return (
        backend.operation(store, "table_columns") is not None
        and backend.operation(store, "copy_from_csv") is not None
    )


def _check_ident(name: str) -> str:
    if not isinstance(name, str) or not _ident_re.match(name):
        raise ValueError(f"invalid schema identifier: {name!r}")
    return name


def _is_safe_string_list(items: list) -> bool:
    for item in items:
        if not isinstance(item, str) or not item:
            return False
        if item != item.strip():
            return False
        if any(ch in _unsafe_list_chars for ch in item):
            return False
    return True


def _quote_csv(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def csv_cell(value: object, col_type: str) -> tuple[str, bool]:
    if value is None:
        return "", False
    ctype = col_type.upper().strip()
    if ctype == "STRING[]":
        if not isinstance(value, (list, tuple)):
            raise TypeError(f"expected list for STRING[], got {type(value).__name__}")
        items = list(value)
        if not items:
            return "[]", False
        if _is_safe_string_list(items):
            return _quote_csv("[" + ",".join(items) + "]"), False
        return "[]", True
    if _vec_type_re.match(ctype):
        if hasattr(value, "tolist"):
            value = value.tolist()
        if not isinstance(value, (list, tuple)):
            raise TypeError(f"expected sequence for {ctype}, got {type(value).__name__}")
        return _quote_csv("[" + ",".join(repr(float(x)) for x in value) + "]"), False
    if ctype == "BOOL":
        return ("true" if bool(value) else "false"), False
    if ctype in ("INT64", "INT32", "INT16", "INT8", "UINT64", "UINT32"):
        return str(int(value)), False
    if ctype in ("DOUBLE", "FLOAT"):
        return repr(float(value)), False
    if ctype == "DATE":
        if isinstance(value, datetime.datetime):
            return value.date().isoformat(), False
        if isinstance(value, datetime.date):
            return value.isoformat(), False
        s = str(value).strip()
        return (s if s else ""), False
    return _quote_csv(str(value)), False


def _resolve_pk_col(table: str, cols: list[tuple[str, str]], pk_col: str | None) -> str:
    if pk_col:
        return _check_ident(pk_col)
    spec = embedded_schema._NODE_TABLES.get(table) or embedded_schema._DERIVED_TABLES.get(table)
    if spec and spec.get("pk"):
        return _check_ident(str(spec["pk"]))
    if cols:
        return _check_ident(cols[0][0])
    raise ValueError(f"cannot determine primary key column for table {table!r}")


def _chunks(items: list[dict], size: int) -> Iterable[list[dict]]:
    step = max(_min_patch_chunk, int(size))
    for i in range(0, len(items), step):
        yield items[i:i + step]


def _patch_string_lists(
    store,
    table: str,
    pk_col: str,
    patches: dict[str, list[dict]],
    chunk_size: int,
) -> int:
    total = 0
    _check_ident(table)
    _check_ident(pk_col)
    for col_name, items in patches.items():
        if not items:
            continue
        _check_ident(col_name)
        cypher = (
            f"UNWIND $rows AS r "
            f"MATCH (n:{table} {{{pk_col}: r.pk}}) "
            f"SET n.{col_name} = r.v"
        )
        for batch in _chunks(items, chunk_size):
            store.run(cypher, {"rows": batch})
            total += len(batch)
    return total


def _write_csv(
    path: Path,
    cols: list[tuple[str, str]],
    rows: Sequence[dict],
    *,
    pk_col: str | None = None,
) -> dict[str, list[dict]]:
    patches: dict[str, list[dict]] = {}
    string_list_cols = {name for name, ctype in cols if ctype.upper().strip() == "STRING[]"}
    with path.open("w", newline="", encoding="utf-8") as fh:
        fh.write(",".join(name for name, _ in cols) + "\n")
        for row in rows:
            cells: list[str] = []
            for name, ctype in cols:
                val = row.get(name)
                cell, needs_patch = csv_cell(val, ctype)
                cells.append(cell)
                if needs_patch and name in string_list_cols:
                    if pk_col is None:
                        raise ValueError(f"cannot patch STRING[] column {name!r} without pk_col")
                    pk_val = row.get(pk_col)
                    if pk_val is None:
                        raise ValueError(f"missing primary key {pk_col!r} for STRING[] patch on {name!r}")
                    patches.setdefault(name, []).append({"pk": pk_val, "v": [str(x) for x in val]})
            fh.write(",".join(cells) + "\n")
    return patches


def copy_nodes(
    store,
    table: str,
    rows: Sequence[dict],
    *,
    pk_col: str | None = None,
    chunk_size: int = _default_patch_chunk,
    tmp_dir: Path | None = None,
) -> dict:
    _check_ident(table)
    if not rows:
        return {"rows": 0, "patched_fields": 0}
    table_cols_fn = backend.operation(store, "table_columns")
    copy_fn = backend.operation(store, "copy_from_csv")
    if table_cols_fn is None or copy_fn is None:
        raise RuntimeError("store backend does not support bulk CSV COPY FROM")
    cols = table_cols_fn(table)
    if not cols:
        raise RuntimeError(f"table {table!r} not found in store catalog")
    resolved_pk = _resolve_pk_col(table, cols, pk_col)
    owned_tmp = tmp_dir is None
    work_dir = Path(tempfile.mkdtemp(prefix="vinc_bulk_csv_")) if owned_tmp else Path(tmp_dir)
    csv_path = work_dir / f"node_{table}.csv"
    try:
        patches = _write_csv(csv_path, cols, rows, pk_col=resolved_pk)
        copy_fn(table, str(csv_path))
    finally:
        csv_path.unlink(missing_ok=True)
        if owned_tmp:
            try:
                work_dir.rmdir()
            except OSError:
                pass
    patched = _patch_string_lists(store, table, resolved_pk, patches, chunk_size)
    return {"rows": len(rows), "patched_fields": patched}


def copy_rels(
    store,
    rel_table: str,
    src_label: str,
    dst_label: str,
    rows: Sequence[dict],
    *,
    ensure_pair: bool = True,
    tmp_dir: Path | None = None,
) -> dict:
    _check_ident(rel_table)
    _check_ident(src_label)
    _check_ident(dst_label)
    if not rows:
        return {"rows": 0, "pair_added": False}
    table_cols_fn = backend.operation(store, "table_columns")
    copy_fn = backend.operation(store, "copy_from_csv")
    if table_cols_fn is None or copy_fn is None:
        raise RuntimeError("store backend does not support bulk CSV COPY FROM")
    pair_added = False
    if ensure_pair:
        ensure_fn = backend.operation(store, "ensure_rel_pair")
        if ensure_fn is not None:
            pair_added = bool(ensure_fn(rel_table, src_label, dst_label))
    prop_cols = table_cols_fn(rel_table)
    if prop_cols is None:
        raise RuntimeError(f"relationship table {rel_table!r} not found in store catalog")
    cols = [("from", "STRING"), ("to", "STRING")] + list(prop_cols)
    owned_tmp = tmp_dir is None
    work_dir = Path(tempfile.mkdtemp(prefix="vinc_bulk_csv_")) if owned_tmp else Path(tmp_dir)
    csv_path = work_dir / f"rel_{rel_table}_{src_label}_{dst_label}.csv"
    try:
        _write_csv(csv_path, cols, rows, pk_col=None)
        copy_fn(rel_table, str(csv_path), rel_from=src_label, rel_to=dst_label)
    finally:
        csv_path.unlink(missing_ok=True)
        if owned_tmp:
            try:
                work_dir.rmdir()
            except OSError:
                pass
    return {"rows": len(rows), "pair_added": pair_added}
