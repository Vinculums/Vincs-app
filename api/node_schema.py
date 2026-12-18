# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from typing import NamedTuple

from store.subject_path import normalize_subject_path, split_subject

try:
    import api.node_schema_gen as _gen
except SyntaxError:
    import importlib.util as _ilu
    from pathlib import Path as _Path
    _spec = _ilu.spec_from_file_location(
        "_vinc_schema_file", _Path(__file__).resolve().parent.parent / "store" / "schema_file.py")
    _sf = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_sf)
    _gen = _sf.module_from_source("api")

NODE_MAP: dict[str, tuple[str, str]] = _gen.NODE_MAP

CC_EDGES: dict[str, str] = _gen.CC_EDGES
EC_EDGES: dict[str, str] = _gen.EC_EDGES

SUPERSEDES_EDGE, SUPERSEDES_REL = _gen.SUPERSEDES_EDGE, _gen.SUPERSEDES_REL
SUPERSEDES_KINDS: tuple[str, ...] = _gen.SUPERSEDES_KINDS

REL_TO_FRAGMENT: dict[str, str] = {rel: ft for ft, rel in {**CC_EDGES, **EC_EDGES}.items()}

OWNER_SCOPED_LABELS: tuple[str, ...] = _gen.OWNER_SCOPED_LABELS

KEPT_FIELDS: dict[str, frozenset[str]] = _gen.KEPT_FIELDS
CONTRACT_FIELDS: frozenset[str] = _gen.CONTRACT_FIELDS

INTERVAL_FIELDS: dict[str, tuple[str, str]] = _gen.INTERVAL_FIELDS

class NodeField(NamedTuple):
    name: str
    synced: bool = False
    late: bool = False


def _f(name: str, *flags: str) -> NodeField:
    return NodeField(name, synced="sync" in flags or "late" in flags, late="late" in flags)


NODE_FIELDS: dict[str, tuple[NodeField, ...]] = {
    label: tuple(_f(*spec) for spec in specs) for label, specs in _gen.NODE_FIELD_SPECS.items()}


def tracked_fields_table() -> dict[str, tuple[str, ...]]:
    return {label: tuple(f.name for f in fields) for label, fields in NODE_FIELDS.items()}


def sync_fields_table() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for label, fields in NODE_FIELDS.items():
        early = [f.name for f in fields if f.synced and not f.late]
        late = [f.name for f in fields if f.late]
        if early or late:
            out[label] = tuple(early + late)
    return out


def late_sync_fields_table() -> dict[str, tuple[str, ...]]:
    return {label: tuple(f.name for f in fields if f.late)
            for label, fields in NODE_FIELDS.items() if any(f.late for f in fields)}


_TIME_RE = re.compile(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?")


def normalize_time(v: str | None) -> str:
    s = str(v or "").strip()
    return s if _TIME_RE.fullmatch(s) else ""


