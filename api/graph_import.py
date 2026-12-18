from __future__ import annotations

import csv
import datetime
import hashlib
import io
import json
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, Callable

from engines import domain_hierarchy

from . import edge_routing, import_common, node_schema
from .import_common import (CallFailed, _code, _message, _quota,
                            _Session, _stop, batches)

DEFAULT_MAPPING_FILE = "vinc-mapping.json"
OUTSIDE = "outside the folder"
TARGET_KINDS = frozenset({"concept", "decision", "record", "episode", "entity", "skip"})
VINC_EDGES = frozenset({"relates_to", "about", "prerequisite_of", "derives_from",
                        "supersedes", "inherits_from"})
RELATION_ACTIONS = VINC_EDGES | frozenset({"keep", "fold_tags", "fold_prop", "skip"})
_DERIVES_HINTS = frozenset({"extends", "derived_from", "derives_from", "based_on", "builds_on"})
_PREREQ_HINTS = frozenset({"prerequisite_of", "requires", "depends_on"})
_SUPERSEDES_HINTS = frozenset({"supersedes", "replaces"})
_ABOUT_HINTS = frozenset({"about"})
_NOTION_URL_RE = re.compile(r"\(https?://(?:www\.)?notion\.so/[^\s)]+\)")
_NOTION_STEM_HEX_RE = re.compile(r"(?:\s+|_|-)[0-9a-f]{32}(?:_all)?$", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?$")
_ISO_PARTIAL_RE = re.compile(r"^\d{4}(?:-\d{2})?$")
_SLASH_DATE_RE = re.compile(r"^(\d{4})/(\d{1,2})/(\d{1,2})$")
_NOTION_DATE_FMTS = (
    "%B %d, %Y",
    "%b %d, %Y",
    "%B %d, %Y %I:%M %p",
    "%b %d, %Y %I:%M %p",
    "%B %d, %Y %H:%M",
    "%b %d, %Y %H:%M",
)
_CURRENCY_RE = re.compile(r"^\$([\d,]+)(?:\.(\d+))?$")
_PERCENT_RE = re.compile(r"^(-?\d+(?:\.\d+)?)%$")
_INT_RE = re.compile(r"^-?(?:0|[1-9]\d*)$")
_FLOAT_RE = re.compile(r"^-?(?:0|[1-9]\d*)\.\d+$")
_TYPED_COL_RE = re.compile(
    r"^([^:]*):(ID|LABEL|START_ID|END_ID|TYPE|IGNORE|"
    r"int|long|short|byte|float|double|boolean|bool|string|date|datetime|"
    r"string\[\]|int\[\]|long\[\]|float\[\]|double\[\]|boolean\[\])(?:\([^)]*\))?$",
    re.IGNORECASE,
)
_REFUSAL_REMEDIES = {
    "unsupported_type": "map the relation to a Vinc edge (relates_to, about, prerequisite_of, "
                        "derives_from, supersedes), fold_tags, fold_prop, or map both endpoints "
                        "to entity and use keep",
    "relates_to_decision": "use about (decision->concept), derives_from or prerequisite_of, "
                           "or set reverse: true",
    "about_pair": "about requires episode|decision -> concept|decision; set reverse: true or "
                  "change an endpoint target kind",
    "supersedes_pair": "supersedes requires two distinct nodes of the same kind (record or "
                       "decision) with evidence",
    "connects_pair": "connects_via requires bridge -> concept|decision",
    "returns_to_pair": "returns_to requires two distinct role concepts",
    "record_relation_pair": "relates_to or derives_from between records requires two distinct "
                            "records",
    "disallowed_pair": "use fold_prop or fold_tags, set reverse: true, or map endpoints to a "
                       "compatible pair (concept->concept, episode|decision->concept, or "
                       "entity->entity with keep)",
}
_LABEL_FOR_KIND = {
    "concept": "Concept",
    "decision": "Decision",
    "record": "Record",
    "episode": "Episode",
    "entity": "Entity",
}


@dataclass
class SourceNode:
    source_id: str
    source_type: str
    title: str
    props: dict[str, Any] = field(default_factory=dict)
    labels: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    topic: str | None = None
    date: str | None = None
    origin: str = ""


@dataclass
class SourceEdge:
    src: str
    dst: str
    rel_type: str
    props: dict[str, Any] = field(default_factory=dict)
    src_type: str = ""
    dst_type: str = ""
    origin: str = ""


@dataclass
class SourceGraph:
    root: Path
    fmt: str
    nodes: list[SourceNode]
    edges: list[SourceEdge]
    duplicates: list[dict] = field(default_factory=list)
    back_columns: list[dict] = field(default_factory=list)
    dangling_edges: list[dict] = field(default_factory=list)
    skipped_files: list[dict] = field(default_factory=list)
    type_columns: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class Plan:
    mapping: dict
    nodes: list[dict]
    edges: list[dict]
    id_map: dict[str, str]
    kind_map: dict[str, str]
    counts: dict
    unmapped: dict
    refused_edges: list[dict]
    dropped_fields: dict[str, list[str]]
    edge_losses: dict
    duplicates: list[dict]
    dangling_edges: list[dict]
    back_columns: list[dict]
    entity_types: list[str] = field(default_factory=list)


def _slug(text: str, fallback: str = "graph") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return cleaned or fallback


def _inside(path: Path, base: Path) -> bool:
    try:
        return path.resolve(strict=True).is_relative_to(base)
    except (OSError, RuntimeError):
        return False


def _walk_files(base: Path, skipped: list[dict], ignore: set[Path]) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        here = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            full = here / name
            if name.startswith("."):
                continue
            if full.is_symlink():
                if not _inside(full, base):
                    skipped.append({"path": full.relative_to(base).as_posix(), "reason": OUTSIDE})
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = here / name
            if name.startswith("."):
                continue
            rel = full.relative_to(base).as_posix()
            if full.is_symlink() and not _inside(full, base):
                skipped.append({"path": rel, "reason": OUTSIDE})
                continue
            if not full.is_file():
                continue
            if full.resolve() in ignore or name == DEFAULT_MAPPING_FILE:
                continue
            found.append((full, rel))
    return found


def parse_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if _ISO_DATE_RE.match(s):
        return s[:10]
    if _ISO_PARTIAL_RE.match(s):
        return s
    m = _SLASH_DATE_RE.match(s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime.date(y, mo, d).isoformat()
        except ValueError:
            return None
    for fmt in _NOTION_DATE_FMTS:
        try:
            return datetime.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _parse_typed_value(raw: str, dtype: str) -> Any:
    dt = dtype.lower()
    if dt.endswith("[]"):
        base = dt[:-2]
        return [_parse_typed_value(part.strip(), base) for part in raw.split(";") if part.strip()]
    if dt in ("int", "long", "short", "byte"):
        try:
            return int(raw)
        except ValueError:
            return raw
    if dt in ("float", "double"):
        try:
            return float(raw)
        except ValueError:
            return raw
    if dt in ("boolean", "bool"):
        low = raw.lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        return raw
    if dt in ("date", "datetime"):
        return parse_date(raw) or raw
    return raw


def _parse_notion_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return None
    dt = parse_date(s)
    if dt is not None and not _ISO_PARTIAL_RE.match(s):
        return dt
    m = _CURRENCY_RE.match(s)
    if m:
        whole = m.group(1).replace(",", "")
        if m.group(2):
            return float(f"{whole}.{m.group(2)}")
        return int(whole)
    m = _PERCENT_RE.match(s)
    if m:
        num = float(m.group(1)) / 100.0
        if num == 0.0:
            return 0
        if num == 1.0:
            return 1
        return round(num, 6)
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s):
        return float(s)
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return s


def _parse_plain_scalar(raw: str) -> Any:
    s = raw.strip()
    if not s:
        return None
    if _INT_RE.match(s):
        return int(s)
    if _FLOAT_RE.match(s):
        return float(s)
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    return s


def _extract_notion_relations(cell: str) -> list[str]:
    matches = list(_NOTION_URL_RE.finditer(cell))
    if not matches:
        return []
    titles: list[str] = []
    pos = 0
    for m in matches:
        chunk = cell[pos:m.start()].strip()
        if chunk.startswith(","):
            chunk = chunk[1:].strip()
        if chunk:
            titles.append(chunk)
        pos = m.end()
    return titles


def _clean_notion_stem(path: Path) -> str:
    cleaned = _NOTION_STEM_HEX_RE.sub("", path.stem).strip()
    return cleaned or path.stem


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    text = path.read_bytes().decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    rows = []
    for row in reader:
        cleaned = {k: (v if v is not None else "") for k, v in row.items() if k is not None}
        if any(v.strip() for v in cleaned.values()):
            rows.append(cleaned)
    return headers, rows


def _classify_csv(headers: list[str], rows: list[dict[str, str]], path: Path) -> str:
    roles = set()
    for h in headers:
        m = _TYPED_COL_RE.match(h.strip())
        if m:
            roles.add(m.group(2).upper())
    if "START_ID" in roles and "END_ID" in roles:
        return "edges"
    if "ID" in roles or "LABEL" in roles:
        return "nodes"
    for row in rows[:50]:
        for val in row.values():
            if _NOTION_URL_RE.search(val):
                return "notion"
    low = {h.strip().lower() for h in headers}
    stem = path.stem.lower()
    if ({"from", "to"} <= low or {"source", "target"} <= low or {"start_id", "end_id"} <= low):
        if stem.startswith(("edge", "rel", "link")) or "type" in low or "relation" in low:
            return "edges"
    if "id" in low and (stem.startswith("node") or "label" in low or "labels" in low):
        return "nodes"
    return "table"


def _is_json_nodelink(data: Any) -> bool:
    if isinstance(data, dict):
        return isinstance(data.get("nodes"), list) and (
            isinstance(data.get("edges"), list) or isinstance(data.get("links"), list))
    return False


def _detect_and_parse_csv_graph(base: Path, csv_files: list[tuple[Path, str, list[str], list[dict[str, str]], str]],
                                skipped: list[dict]) -> SourceGraph:
    nodes: list[SourceNode] = []
    edges: list[SourceEdge] = []
    duplicates: list[dict] = []
    dangling: list[dict] = []
    type_columns: dict[str, list[str]] = {}
    seen_ids: dict[str, SourceNode] = {}
    node_files = [item for item in csv_files if item[4] in ("nodes", "table")]
    edge_files = [item for item in csv_files if item[4] == "edges"]

    for path, rel, headers, rows, _kind in node_files:
        id_col = None
        label_col = None
        has_typed_headers = False
        prop_cols: list[tuple[str, str, str | None]] = []
        for h in headers:
            hs = h.strip()
            m = _TYPED_COL_RE.match(hs)
            if m:
                has_typed_headers = True
                role = m.group(2).upper()
                if role == "ID":
                    id_col = h
                    continue
                if role == "LABEL":
                    label_col = h
                    continue
                if role == "IGNORE":
                    continue
                prop_cols.append((h, m.group(1).strip() or hs, m.group(2)))
            else:
                low = hs.lower()
                if low == "id" and id_col is None:
                    id_col = h
                elif low in ("label", "labels", "type") and label_col is None:
                    label_col = h
                else:
                    prop_cols.append((h, hs, None))
        default_type = _clean_notion_stem(path)
        for idx, row in enumerate(rows, start=2):
            sid = (row.get(id_col, "") if id_col else "").strip()
            if not sid:
                sid = f"{default_type}:{idx}"
            raw_labels = (row.get(label_col, "") if label_col else "").strip()
            labels = [x.strip() for x in raw_labels.split(";") if x.strip()] if raw_labels else [default_type]
            stype = labels[0]
            props: dict[str, Any] = {}
            cols_seen = type_columns.setdefault(stype, [])
            for raw_h, name, dtype in prop_cols:
                raw_val = row.get(raw_h, "").strip()
                if not raw_val:
                    continue
                if name not in cols_seen:
                    cols_seen.append(name)
                if dtype is not None:
                    val = _parse_typed_value(raw_val, dtype)
                elif has_typed_headers:
                    val = raw_val
                else:
                    val = _parse_plain_scalar(raw_val)
                props[name] = val
            title = ""
            for cand in ("name", "title", "Name", "Title"):
                if cand in props and isinstance(props[cand], str) and props[cand].strip():
                    title = props[cand].strip()
                    break
            if not title:
                title = sid
            if sid in seen_ids:
                duplicates.append({"id": sid, "type": stype, "file": rel, "row": idx})
                continue
            secondary = labels[1:]
            node = SourceNode(source_id=sid, source_type=stype, title=title, props=props,
                              labels=labels, tags=list(secondary), origin=rel)
            seen_ids[sid] = node
            nodes.append(node)

    for _path, rel, headers, rows, _kind in edge_files:
        start_col = end_col = type_col = None
        has_typed_headers = False
        prop_cols = []
        for h in headers:
            hs = h.strip()
            m = _TYPED_COL_RE.match(hs)
            if m:
                has_typed_headers = True
                role = m.group(2).upper()
                if role == "START_ID":
                    start_col = h
                    continue
                if role == "END_ID":
                    end_col = h
                    continue
                if role == "TYPE":
                    type_col = h
                    continue
                if role == "IGNORE":
                    continue
                prop_cols.append((h, m.group(1).strip() or hs, m.group(2)))
            else:
                low = hs.lower()
                if low in ("from", "source", "start_id") and start_col is None:
                    start_col = h
                elif low in ("to", "target", "end_id") and end_col is None:
                    end_col = h
                elif low in ("type", "relation", "label") and type_col is None:
                    type_col = h
                else:
                    prop_cols.append((h, hs, None))
        for idx, row in enumerate(rows, start=2):
            src = (row.get(start_col, "") if start_col else "").strip()
            dst = (row.get(end_col, "") if end_col else "").strip()
            rtype = (row.get(type_col, "") if type_col else "").strip() or "relates_to"
            if not src or not dst:
                continue
            props = {}
            for raw_h, name, dtype in prop_cols:
                raw_val = row.get(raw_h, "").strip()
                if not raw_val:
                    continue
                if dtype is not None:
                    props[name] = _parse_typed_value(raw_val, dtype)
                elif has_typed_headers:
                    props[name] = raw_val
                else:
                    props[name] = _parse_plain_scalar(raw_val)
            if src not in seen_ids or dst not in seen_ids:
                dangling.append({"from": src, "to": dst, "type": rtype, "file": rel, "row": idx})
                continue
            edges.append(SourceEdge(src=src, dst=dst, rel_type=rtype, props=props,
                                    src_type=seen_ids[src].source_type,
                                    dst_type=seen_ids[dst].source_type, origin=rel))
    return SourceGraph(root=base, fmt="csv_graph", nodes=nodes, edges=edges,
                       duplicates=duplicates, dangling_edges=dangling,
                       skipped_files=skipped, type_columns=type_columns)


def _is_multiselect_column(values: list[str]) -> bool:
    non_empty = [v.strip() for v in values if v.strip()]
    if not non_empty:
        return False
    comma_rows = 0
    for val in non_empty:
        if parse_date(val) is not None:
            return False
        if _CURRENCY_RE.match(val) or val.startswith(("http://", "https://")):
            return False
        if val.endswith((".", "!", "?")):
            return False
        if ", " in val:
            parts = [p.strip() for p in val.split(",")]
            if not parts or any(not p or len(p) > 40 or "." in p for p in parts):
                return False
            comma_rows += 1
    return comma_rows > 0


def _pick_title_column(headers: list[str], rows: list[dict[str, str]], rel_cols: set[str]) -> str | None:
    for h in headers:
        if h not in rel_cols and h.strip().lower() in ("name", "title"):
            return h
    for h in headers:
        if h in rel_cols:
            continue
        vals = [r.get(h, "").strip() for r in rows if r.get(h, "").strip()]
        if not vals:
            continue
        if all(parse_date(v) is not None for v in vals):
            continue
        if all(_INT_RE.match(v) or _FLOAT_RE.match(v) or _CURRENCY_RE.match(v) or _PERCENT_RE.match(v)
               for v in vals):
            continue
        if all(v.startswith(("http://", "https://")) for v in vals):
            continue
        return h
    return headers[0] if headers else None


def _parse_notion_csv(base: Path, csv_files: list[tuple[Path, str, list[str], list[dict[str, str]], str]],
                      skipped: list[dict]) -> SourceGraph:
    nodes: list[SourceNode] = []
    duplicates: list[dict] = []
    dangling: list[dict] = []
    type_columns: dict[str, list[str]] = {}
    by_id: dict[str, SourceNode] = {}
    by_title: dict[str, list[SourceNode]] = defaultdict(list)
    db_row_counts: dict[str, int] = {}
    raw_rel_entries: list[tuple[str, str, str, list[str], str, int]] = []

    for path, rel, headers, rows, _kind in csv_files:
        db = _clean_notion_stem(path)
        db_row_counts[db] = len(rows)
        rel_cols = {h for h in headers if any(_NOTION_URL_RE.search(r.get(h, "")) for r in rows)}
        title_col = _pick_title_column(headers, rows, rel_cols)
        prop_headers = [h for h in headers if h not in rel_cols]
        multi_cols = {h for h in prop_headers if h != title_col and _is_multiselect_column([r.get(h, "") for r in rows])}
        type_columns[db] = [h for h in prop_headers if h != title_col]
        for idx, row in enumerate(rows, start=2):
            title = (row.get(title_col, "") if title_col else "").strip() or f"{db}-{idx}"
            sid = f"{db.lower()}:{title}"
            if sid in by_id:
                duplicates.append({"id": sid, "type": db, "file": rel, "row": idx})
                continue
            props: dict[str, Any] = {}
            for h in prop_headers:
                if h == title_col:
                    continue
                raw = row.get(h, "").strip()
                if not raw:
                    continue
                if h in multi_cols:
                    props[h] = [part.strip() for part in raw.split(",") if part.strip()]
                else:
                    val = _parse_notion_scalar(raw)
                    if val is not None:
                        props[h] = val
            node = SourceNode(source_id=sid, source_type=db, title=title, props=props,
                              labels=[db], origin=rel)
            by_id[sid] = node
            by_title[title.casefold()].append(node)
            nodes.append(node)
            for h in sorted(rel_cols):
                cell = row.get(h, "").strip()
                if not cell:
                    continue
                targets = _extract_notion_relations(cell)
                if targets:
                    raw_rel_entries.append((db, h, sid, targets, rel, idx))

    grouped: dict[tuple[str, str], list[SourceEdge]] = defaultdict(list)
    row_counts: dict[tuple[str, str], dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for db, col, sid, targets, rel, idx in raw_rel_entries:
        for target_title in targets:
            cands = by_title.get(target_title.casefold()) or []
            if not cands:
                dangling.append({"from": sid, "to": target_title, "type": col, "file": rel, "row": idx})
                continue
            dst = cands[0]
            grouped[(db, col)].append(SourceEdge(src=sid, dst=dst.source_id, rel_type=col,
                                                 props={}, src_type=db, dst_type=dst.source_type,
                                                 origin=rel))
            row_counts[(db, col)][sid] += 1

    keys = sorted(grouped)
    pair_sets = {k: {(e.src, e.dst) for e in grouped[k]} for k in keys}
    back_set: set[tuple[str, str]] = set()
    back_columns: list[dict] = []
    for i, k1 in enumerate(keys):
        if k1 in back_set or not pair_sets[k1]:
            continue
        inv1 = {(b, a) for a, b in pair_sets[k1]}
        for k2 in keys[i + 1:]:
            if k2 in back_set or not pair_sets[k2]:
                continue
            if inv1 != pair_sets[k2]:
                continue
            def _rank(k: tuple[str, str]) -> tuple:
                db, col = k
                counts = list(row_counts[k].values())
                max_per = max(counts) if counts else 0
                cov = len(counts) / max(1, db_row_counts.get(db, 1))
                return (max_per > 1, -cov, max_per, len(col), db, col)
            keeper, back = (k1, k2) if _rank(k1) <= _rank(k2) else (k2, k1)
            back_set.add(back)
            back_columns.append({
                "source_type": back[0],
                "column": back[1],
                "inverse_of": f"{keeper[0]}.{keeper[1]}",
                "edges_deduplicated": len(grouped[back]),
            })
            break

    edges: list[SourceEdge] = []
    for k in keys:
        if k not in back_set:
            edges.extend(grouped[k])
    return SourceGraph(root=base, fmt="notion_csv", nodes=nodes, edges=edges,
                       duplicates=duplicates, back_columns=back_columns,
                       dangling_edges=dangling, skipped_files=skipped,
                       type_columns=type_columns)


def _parse_json_nodelink(base: Path, json_files: list[tuple[Path, str, Any]],
                         skipped: list[dict]) -> SourceGraph:
    raw_nodes: list[tuple[dict, str]] = []
    raw_edges: list[tuple[dict, str]] = []
    for path, rel, data in json_files:
        if _is_json_nodelink(data):
            for item in data.get("nodes") or []:
                if isinstance(item, dict):
                    raw_nodes.append((item, rel))
            for item in (data.get("edges") if "edges" in data else data.get("links")) or []:
                if isinstance(item, dict):
                    raw_edges.append((item, rel))
        elif isinstance(data, list):
            stem = path.stem.lower()
            if stem.startswith(("edge", "link", "rel")):
                for item in data:
                    if isinstance(item, dict):
                        raw_edges.append((item, rel))
            elif stem.startswith("node"):
                for item in data:
                    if isinstance(item, dict):
                        raw_nodes.append((item, rel))

    nodes: list[SourceNode] = []
    edges: list[SourceEdge] = []
    duplicates: list[dict] = []
    dangling: list[dict] = []
    type_columns: dict[str, list[str]] = {}
    by_id: dict[str, SourceNode] = {}
    node_meta = {"id", "type", "kind", "label", "labels", "title", "name",
                 "props", "properties", "tags", "domain", "topic", "date", "content_time"}
    edge_meta = {"from", "source", "to", "target", "type", "relation", "label", "props", "properties"}

    for idx, (item, rel) in enumerate(raw_nodes, start=1):
        sid = str(item.get("id") if item.get("id") is not None else "").strip()
        if not sid:
            sid = f"node:{idx}"
        raw_labels = item.get("labels")
        if isinstance(raw_labels, list) and raw_labels:
            labels = [str(x).strip() for x in raw_labels if str(x).strip()]
            stype = str(item.get("type") or item.get("kind") or labels[0]).strip()
        else:
            stype = str(item.get("type") or item.get("kind") or item.get("label") or "Node").strip()
            labels = [stype]
        title = str(item.get("title") or item.get("name") or sid).strip()
        props: dict[str, Any] = {}
        nested = item.get("props") if isinstance(item.get("props"), dict) else (
            item.get("properties") if isinstance(item.get("properties"), dict) else {})
        props.update(nested)
        for k, v in item.items():
            if k not in node_meta and v is not None:
                props.setdefault(k, v)
        cols = type_columns.setdefault(stype, [])
        for k in props:
            if k not in cols:
                cols.append(k)
        if sid in by_id:
            duplicates.append({"id": sid, "type": stype, "file": rel, "row": idx})
            continue
        tags = [str(t) for t in (item.get("tags") or []) if str(t).strip()]
        for sec in labels[1:]:
            if sec not in tags:
                tags.append(sec)
        topic = item.get("domain") or item.get("topic")
        date = item.get("date") or item.get("content_time")
        node = SourceNode(source_id=sid, source_type=stype, title=title, props=props,
                          labels=labels, tags=tags,
                          topic=str(topic).strip() if isinstance(topic, str) and topic.strip() else None,
                          date=parse_date(date) if date is not None else None,
                          origin=rel)
        by_id[sid] = node
        nodes.append(node)

    for idx, (item, rel) in enumerate(raw_edges, start=1):
        src = str(item.get("from") if "from" in item else item.get("source", "")).strip()
        dst = str(item.get("to") if "to" in item else item.get("target", "")).strip()
        rtype = str(item.get("type") or item.get("relation") or item.get("label") or "relates_to").strip()
        if not src or not dst:
            continue
        props = {}
        nested = item.get("props") if isinstance(item.get("props"), dict) else (
            item.get("properties") if isinstance(item.get("properties"), dict) else {})
        props.update(nested)
        for k, v in item.items():
            if k not in edge_meta and v is not None:
                props.setdefault(k, v)
        if src not in by_id or dst not in by_id:
            dangling.append({"from": src, "to": dst, "type": rtype, "file": rel, "row": idx})
            continue
        edges.append(SourceEdge(src=src, dst=dst, rel_type=rtype, props=props,
                                src_type=by_id[src].source_type,
                                dst_type=by_id[dst].source_type, origin=rel))
    return SourceGraph(root=base, fmt="json_nodelink", nodes=nodes, edges=edges,
                       duplicates=duplicates, dangling_edges=dangling,
                       skipped_files=skipped, type_columns=type_columns)


def read_source(root: str | Path, *, ignore_paths: set[Path] | None = None) -> SourceGraph:
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise ValueError(f"not a directory: {root}")
    skipped: list[dict] = []
    ignore = {p.resolve() for p in (ignore_paths or set()) if p}
    files = _walk_files(base, skipped, ignore)

    csv_items: list[tuple[Path, str, list[str], list[dict[str, str]], str]] = []
    json_items: list[tuple[Path, str, Any]] = []
    for path, rel in files:
        suf = path.suffix.lower()
        if suf == ".csv":
            try:
                headers, rows = _read_csv_rows(path)
            except (UnicodeDecodeError, OSError, csv.Error) as exc:
                skipped.append({"path": rel, "reason": f"unreadable csv: {type(exc).__name__}"})
                continue
            if not headers:
                skipped.append({"path": rel, "reason": "empty csv"})
                continue
            csv_items.append((path, rel, headers, rows, _classify_csv(headers, rows, path)))
        elif suf == ".json":
            try:
                data = json.loads(path.read_bytes().decode("utf-8-sig"))
            except (UnicodeDecodeError, OSError, ValueError) as exc:
                skipped.append({"path": rel, "reason": f"unreadable json: {type(exc).__name__}"})
                continue
            if isinstance(data, dict) and "types" in data and "relations" in data and "version" in data:
                continue
            json_items.append((path, rel, data))

    if csv_items:
        kinds = {item[4] for item in csv_items}
        if "edges" in kinds or "nodes" in kinds:
            return _detect_and_parse_csv_graph(base, csv_items, skipped)
        return _parse_notion_csv(base, csv_items, skipped)

    nodelink = [item for item in json_items
                if _is_json_nodelink(item[2]) or (isinstance(item[2], list)
                and item[0].stem.lower().startswith(("node", "edge", "link", "rel")))]
    if nodelink:
        return _parse_json_nodelink(base, nodelink, skipped)

    raise ValueError(f"no supported graph files (CSV or JSON node-link) found in {root}")


def source_to_dict(graph: SourceGraph, *, namespace: str | None = None) -> dict:
    ns = _slug(namespace or graph.root.name)
    return {
        "fmt": graph.fmt,
        "namespace": ns,
        "nodes": [
            {
                "source_id": n.source_id,
                "source_type": n.source_type,
                "title": n.title,
                "props": dict(n.props),
                "labels": list(n.labels),
                "tags": list(n.tags),
                "topic": n.topic,
                "date": n.date,
                "origin": n.origin,
            }
            for n in graph.nodes
        ],
        "edges": [
            {
                "src": e.src,
                "dst": e.dst,
                "rel_type": e.rel_type,
                "props": dict(e.props),
                "src_type": e.src_type,
                "dst_type": e.dst_type,
                "origin": e.origin,
            }
            for e in graph.edges
        ],
        "duplicates": [dict(d) for d in graph.duplicates],
        "back_columns": [dict(b) for b in graph.back_columns],
        "dangling_edges": [dict(d) for d in graph.dangling_edges],
        "skipped_files": [dict(s) for s in graph.skipped_files],
        "type_columns": {k: list(v) for k, v in graph.type_columns.items()},
    }


def source_from_dict(data: Any, *, namespace: str | None = None) -> SourceGraph:
    if not isinstance(data, dict):
        raise ValueError("source must be a JSON object")
    raw_nodes = data.get("nodes")
    raw_edges = data.get("edges")
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise ValueError("source.nodes and source.edges must be lists")
    ns = _slug(namespace or data.get("namespace") or "graph")
    fmt = str(data.get("fmt") or "json_nodelink")
    nodes: list[SourceNode] = []
    for item in raw_nodes:
        if not isinstance(item, dict):
            raise ValueError("each source node must be an object")
        nodes.append(SourceNode(
            source_id=str(item.get("source_id") or ""),
            source_type=str(item.get("source_type") or ""),
            title=str(item.get("title") or ""),
            props=dict(item.get("props") or {}) if isinstance(item.get("props"), dict) else {},
            labels=[str(x) for x in (item.get("labels") or [])] if isinstance(item.get("labels"), list) else [],
            tags=[str(x) for x in (item.get("tags") or [])] if isinstance(item.get("tags"), list) else [],
            topic=str(item["topic"]) if isinstance(item.get("topic"), str) and item["topic"] else None,
            date=str(item["date"]) if isinstance(item.get("date"), str) and item["date"] else None,
            origin=str(item.get("origin") or ""),
        ))
    edges: list[SourceEdge] = []
    for item in raw_edges:
        if not isinstance(item, dict):
            raise ValueError("each source edge must be an object")
        edges.append(SourceEdge(
            src=str(item.get("src") or ""),
            dst=str(item.get("dst") or ""),
            rel_type=str(item.get("rel_type") or ""),
            props=dict(item.get("props") or {}) if isinstance(item.get("props"), dict) else {},
            src_type=str(item.get("src_type") or ""),
            dst_type=str(item.get("dst_type") or ""),
            origin=str(item.get("origin") or ""),
        ))
    type_columns_raw = data.get("type_columns")
    type_columns = ({str(k): [str(c) for c in v] for k, v in type_columns_raw.items() if isinstance(v, list)}
                    if isinstance(type_columns_raw, dict) else {})
    return SourceGraph(
        root=Path(ns),
        fmt=fmt,
        nodes=nodes,
        edges=edges,
        duplicates=[dict(d) for d in (data.get("duplicates") or []) if isinstance(d, dict)],
        back_columns=[dict(b) for b in (data.get("back_columns") or []) if isinstance(b, dict)],
        dangling_edges=[dict(d) for d in (data.get("dangling_edges") or []) if isinstance(d, dict)],
        skipped_files=[dict(s) for s in (data.get("skipped_files") or []) if isinstance(s, dict)],
        type_columns=type_columns,
    )


def _guess_date_field(nodes: list[SourceNode], columns: list[str]) -> str | None:
    for col in columns:
        if col.lower() == "date":
            vals = [n.props.get(col) for n in nodes if col in n.props]
            if vals and all(parse_date(str(v)) is not None for v in vals):
                return col
    for col in columns:
        vals = [n.props.get(col) for n in nodes if col in n.props]
        if not vals:
            continue
        if all(isinstance(v, str) and parse_date(v) is not None and not _ISO_PARTIAL_RE.match(v.strip())
               for v in vals):
            return col
    return None


def _guess_field(columns: list[str], names: tuple[str, ...]) -> str | None:
    for col in columns:
        if col.lower() in names:
            return col
    return None


_VINC_KIND_LABELS = ("concept", "decision", "record", "episode")
CODE_MODULE_LABELS = frozenset({"module", "code_module", "codemodule", "code-module",
                                "source_module", "sourcemodule", "pymodule"})
_ENTITY_TYPE_RE = re.compile(r"[A-Za-z][\w-]*\Z")


def is_valid_entity_type(name: str) -> bool:
    name = str(name or "").strip()
    return bool(_ENTITY_TYPE_RE.match(name)) and edge_routing.is_open_kind(name) \
        and name.lower() not in TARGET_KINDS


def default_target(source_type: str) -> str:
    low = str(source_type or "").strip().lower()
    if low in _VINC_KIND_LABELS:
        return low
    if low in CODE_MODULE_LABELS:
        return "concept"
    return "entity"


def draft_mapping(graph: SourceGraph, *, namespace: str | None = None,
                  keep_concept: frozenset[str] | set[str] = frozenset()) -> dict:
    ns = _slug(namespace or graph.root.name)
    by_type: dict[str, list[SourceNode]] = defaultdict(list)
    for node in graph.nodes:
        by_type[node.source_type].append(node)

    types_map: dict[str, dict] = {}
    for stype in sorted(by_type):
        group = by_type[stype]
        cols = list(graph.type_columns.get(stype) or [])
        for n in group:
            for k in n.props:
                if k not in cols:
                    cols.append(k)
        low = stype.lower()
        target = "concept" if stype in keep_concept else default_target(stype)
        title_field = _guess_field(cols, ("name", "title"))
        date_field = _guess_date_field(group, cols) if target != "entity" else None
        topic_field = _guess_field(cols, ("topic", "domain"))
        tags_field = _guess_field(cols, ("tags", "tag"))
        entry: dict[str, Any] = {
            "target": target,
            "title": title_field,
            "date": date_field,
            "topic": topic_field,
            "props": [c for c in cols if c != title_field],
        }
        if tags_field:
            entry["tags"] = tags_field
        if target == "concept" and low not in _VINC_KIND_LABELS:
            entry["source_type_prop"] = True
        elif target == "entity":
            if is_valid_entity_type(stype):
                entry["entity_type"] = stype
            elif low == "entity":
                entry["entity_type"] = "entity"
            else:
                entry["entity_type"] = "entity"
                entry["source_type_prop"] = True
        types_map[stype] = entry

    rel_pairs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for edge in graph.edges:
        st = types_map.get(edge.src_type, {}).get("target", "concept")
        dt = types_map.get(edge.dst_type, {}).get("target", "concept")
        rel_pairs[edge.rel_type].add((st, dt))

    relations_map: dict[str, dict] = {}
    for rtype in sorted(rel_pairs):
        low = rtype.strip().lower().replace(" ", "_").replace("-", "_")
        pairs = rel_pairs[rtype]
        if all(st == "entity" and dt == "entity" for st, dt in pairs):
            action = "keep"
        elif low in _DERIVES_HINTS:
            action = "derives_from"
        elif low in _PREREQ_HINTS:
            action = "prerequisite_of"
        elif low in _SUPERSEDES_HINTS and all(st == dt and st in ("record", "decision") for st, dt in pairs):
            action = "supersedes"
        elif low in _ABOUT_HINTS and all(st in ("episode", "decision") and dt in ("concept", "decision")
                                         for st, dt in pairs):
            action = "about"
        elif all(st in ("episode", "decision") and dt in ("concept", "decision") for st, dt in pairs):
            action = "about"
        else:
            action = "relates_to"
        relations_map[rtype] = {"action": action, "reverse": False}

    for bc in graph.back_columns:
        col = bc["column"]
        if col not in relations_map:
            relations_map[col] = {
                "action": "skip",
                "reverse": False,
                "reason": f"back_column_of:{bc['inverse_of']}",
            }

    return {
        "version": 1,
        "namespace": ns,
        "format": graph.fmt,
        "types": types_map,
        "relations": relations_map,
    }


LOOKUP_BATCH = 500
PROBE_PER_LABEL = 8


def store_concept_lookup(store, owner: str | None) -> Callable[[list[str]], set[str]]:
    from store import pkns
    scoped = "Concept" in node_schema.OWNER_SCOPED_LABELS

    def lookup(ids: list[str]) -> set[str]:
        found: set[str] = set()
        for i in range(0, len(ids), LOOKUP_BATCH):
            chunk = ids[i:i + LOOKUP_BATCH]
            bind = list(pkns.keys(owner, chunk)) if scoped else chunk
            rows = store.run("MATCH (n:Concept) WHERE n.concept_id IN $ids"
                             + (" AND n.owner_id = $owner" if scoped else "")
                             + " RETURN n.concept_id AS k", {"ids": bind, "owner": owner})
            found.update(pkns.strip(str(r.get("k") or "")) for r in rows)
        return found
    return lookup


def call_concept_lookup(call: Callable[[str, dict], dict]) -> Callable[[list[str]], set[str]]:
    def lookup(ids: list[str]) -> set[str]:
        found: set[str] = set()
        for nid in ids:
            try:
                res = call("vinc_node", {"node_id": nid})
            except CallFailed:
                continue
            if isinstance(res, dict) and res.get("found"):
                found.add(nid)
        return found
    return lookup


def spread_sample(ids: list[str], limit: int) -> list[str]:
    if limit <= 0 or len(ids) <= limit:
        return list(ids)
    if limit == 1:
        return [ids[0]]
    last = len(ids) - 1
    picks = [ids[0], ids[last // 2], ids[last]]
    for i in range(limit):
        idx = round(i * last / (limit - 1))
        picks.append(ids[idx])
    return _unique(picks)[:limit]


def keep_earlier_concepts(graph: SourceGraph, mapping: dict,
                          lookup: Callable[[list[str]], set[str]], *,
                          per_label: int | None = None) -> tuple[dict, list[dict]]:
    ns = _slug(mapping.get("namespace") or graph.root.name)
    by_type: dict[str, list[str]] = defaultdict(list)
    for n in graph.nodes:
        spec = (mapping.get("types") or {}).get(n.source_type) or {}
        if str(spec.get("target") or "").lower() == "entity":
            by_type[n.source_type].append(stable_id(ns, "concept", n.source_type, n.source_id))
    keep: set[str] = set()
    notices: list[dict] = []
    for stype in sorted(by_type):
        ids = _unique(by_type[stype])
        checked = spread_sample(ids, per_label) if per_label else ids
        found = lookup(checked)
        if not found:
            if len(checked) < len(ids):
                notices.append({
                    "label": stype, "kept": "entity", "checked": len(checked), "ids": len(ids),
                    "partial": True,
                    "message": (f"{stype}: checked {len(checked)} of {len(ids)} ids; if this folder was "
                                f"imported before as Concepts, pass a mapping with target: concept"),
                })
            continue
        keep.add(stype)
        notices.append({
            "label": stype, "kept": "concept", "earlier_concepts": len(found), "checked": len(checked),
            "message": (f"{stype}: kept as Concept because {len(found)} earlier Concept nodes from this "
                        f"source exist (of {len(checked)} checked); pass a mapping with target: entity "
                        f"to switch"),
        })
    if not keep:
        return mapping, notices
    return draft_mapping(graph, namespace=mapping.get("namespace"), keep_concept=keep), notices


def validate_mapping(mapping: Any) -> dict:
    if not isinstance(mapping, dict):
        raise ValueError("mapping must be a JSON object")
    types_raw = mapping.get("types")
    rels_raw = mapping.get("relations")
    if not isinstance(types_raw, dict):
        raise ValueError("mapping.types must be an object")
    if not isinstance(rels_raw, dict):
        raise ValueError("mapping.relations must be an object")
    for stype, spec in types_raw.items():
        if not isinstance(spec, dict):
            raise ValueError(f"mapping.types[{stype!r}] must be an object")
        target = str(spec.get("target") or "").strip().lower()
        if target not in TARGET_KINDS:
            raise ValueError(f"mapping.types[{stype!r}].target {target!r} is not one of "
                             f"{sorted(TARGET_KINDS)}")
    for rtype, spec in rels_raw.items():
        if not isinstance(spec, dict):
            raise ValueError(f"mapping.relations[{rtype!r}] must be an object")
        action = str(spec.get("action") or "").strip().lower()
        if action not in RELATION_ACTIONS:
            raise ValueError(f"mapping.relations[{rtype!r}].action {action!r} is not one of "
                             f"{sorted(RELATION_ACTIONS)}")
    return mapping


def stable_id(namespace: str, target_kind: str, source_type: str, source_id: str) -> str:
    digest = hashlib.sha256(f"{namespace}\x00{source_type}\x00{source_id}".encode("utf-8")).hexdigest()[:16]
    return f"{target_kind}:{namespace}.{digest}"


def _format_edge_evidence(rel_type: str, props: dict[str, Any]) -> str:
    if not props:
        return rel_type
    parts = [f"{k}={v}" for k, v in sorted(props.items())]
    return f"{rel_type}; " + ", ".join(parts)


def _as_tags(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _route_kind(target_kind: str, entity_type: str | None) -> str:
    if target_kind == "entity":
        et = (entity_type or "entity").strip()
        return et if edge_routing.is_open_kind(et) else "entity"
    return target_kind


def plan_import(graph: SourceGraph, mapping: dict, *,
                id_map: dict[str, str] | None = None,
                kind_map: dict[str, str] | None = None,
                title_map: dict[str, str] | None = None) -> Plan:
    validate_mapping(mapping)
    ns = _slug(mapping.get("namespace") or graph.root.name)
    types_cfg = mapping["types"]
    rels_cfg = mapping["relations"]

    unmapped_types = sorted({n.source_type for n in graph.nodes if n.source_type not in types_cfg})
    unmapped_rels = sorted({e.rel_type for e in graph.edges if e.rel_type not in rels_cfg})

    resolved_id_map: dict[str, str] = {str(k): str(v) for k, v in (id_map or {}).items()}
    resolved_kind_map: dict[str, str] = {str(k): str(v) for k, v in (kind_map or {}).items()}
    route_kind_map: dict[str, str] = {}
    for sid, k in resolved_kind_map.items():
        route_kind_map[sid] = _route_kind(k, None)
    resolved_title_map: dict[str, str] = {str(k): str(v) for k, v in (title_map or {}).items()}
    node_objs: dict[str, dict] = {}
    source_by_id: dict[str, SourceNode] = {}
    nodes_by_type: Counter = Counter()
    nodes_by_kind: Counter = Counter()
    dropped_fields_by_kind: dict[str, set[str]] = defaultdict(set)
    entity_types_seen: set[str] = set()

    for snode in graph.nodes:
        source_by_id[snode.source_id] = snode
        nodes_by_type[snode.source_type] += 1
        spec = types_cfg.get(snode.source_type)
        if spec is None:
            continue
        target = str(spec.get("target") or "").strip().lower()
        if target == "skip":
            nodes_by_kind["skip"] += 1
            continue
        entity_type = str(spec.get("entity_type") or snode.source_type).strip() if target == "entity" else None
        rkind = _route_kind(target, entity_type)
        nid = stable_id(ns, target, snode.source_type, snode.source_id)
        resolved_id_map[snode.source_id] = nid
        resolved_kind_map[snode.source_id] = target
        route_kind_map[snode.source_id] = rkind
        nodes_by_kind[target] += 1
        if target == "entity":
            entity_types_seen.add(rkind)

        title_col = spec.get("title")
        if title_col and title_col in snode.props and str(snode.props[title_col]).strip():
            title = str(snode.props[title_col]).strip()
        else:
            title = snode.title

        keep_props = spec.get("props")
        if keep_props is None:
            props = dict(snode.props)
        else:
            props = {k: snode.props[k] for k in keep_props if k in snode.props}
            for k in snode.props:
                if k not in props and k != title_col:
                    dropped_fields_by_kind[target].add(f"prop:{k}")

        use_source_type = spec.get("source_type_prop")
        if use_source_type is None:
            use_source_type = target == "concept" and snode.source_type.lower() not in (
                "concept", "decision", "record", "episode")
        if use_source_type and "source_type" not in props:
            props["source_type"] = snode.source_type

        tags = list(snode.tags)
        tags_field = spec.get("tags")
        if isinstance(tags_field, str) and tags_field in snode.props:
            tags.extend(_as_tags(snode.props[tags_field]))
        elif isinstance(tags_field, list):
            for tf in tags_field:
                if tf in snode.props:
                    tags.extend(_as_tags(snode.props[tf]))
        tags = _unique(tags)

        topic_val = snode.topic
        topic_field = spec.get("topic")
        if isinstance(topic_field, str) and topic_field in snode.props and str(snode.props[topic_field]).strip():
            topic_val = str(snode.props[topic_field]).strip()
        topic_norm = domain_hierarchy.normalize(topic_val) if topic_val else ""

        date_val = snode.date
        date_field = spec.get("date")
        if isinstance(date_field, str) and date_field in snode.props:
            parsed_dt = parse_date(str(snode.props[date_field]))
            if parsed_dt:
                date_val = parsed_dt

        kept = node_schema.KEPT_FIELDS[_LABEL_FOR_KIND[target]]
        payload: dict[str, Any] = {"id": nid, "type": rkind, "title": title}
        if tags:
            if "tags" in kept:
                payload["tags"] = tags
            else:
                dropped_fields_by_kind[target].add("tags")
        if topic_norm:
            if "domain" in kept:
                payload["domain"] = topic_norm
            else:
                dropped_fields_by_kind[target].add("domain")
        if date_val:
            if target == "episode":
                payload["date"] = date_val
            elif target in ("concept", "record"):
                payload["content_time"] = date_val
            elif target == "decision":
                props.setdefault("valid_from", date_val)
            else:
                dropped_fields_by_kind[target].add("date")
        summary_field = spec.get("summary")
        if isinstance(summary_field, str) and summary_field in snode.props:
            if "summary" in kept:
                payload["summary"] = str(snode.props[summary_field])
            else:
                dropped_fields_by_kind[target].add("summary")
        one_liner_field = spec.get("one_liner")
        if isinstance(one_liner_field, str) and one_liner_field in snode.props:
            if "one_liner" in kept:
                payload["one_liner"] = str(snode.props[one_liner_field])
            else:
                dropped_fields_by_kind[target].add("one_liner")
        if props:
            if "props" in kept:
                payload["props"] = props
            else:
                dropped_fields_by_kind[target].add("props")

        node_objs[snode.source_id] = payload

    edges_by_type: Counter = Counter()
    edges_by_action: Counter = Counter()
    refused_edges: list[dict] = []
    props_folded_count = 0
    props_dropped_count = 0
    props_dropped_samples: list[dict] = []
    rel_types_in_evidence: set[str] = set()
    collapsed_edges: list[dict] = []
    folded_prop_values: dict[tuple[str, str], list[str]] = defaultdict(list)
    slot_entries: dict[tuple, list[dict]] = defaultdict(list)

    def _resolve_endpoint(sid: str, stype: str) -> None:
        if sid in resolved_id_map and sid in resolved_kind_map and sid in route_kind_map:
            return
        if not stype:
            return
        tspec = types_cfg.get(stype)
        if not isinstance(tspec, dict):
            return
        target = str(tspec.get("target") or "").strip().lower()
        if not target or target == "skip":
            return
        entity_type = str(tspec.get("entity_type") or stype).strip() if target == "entity" else None
        resolved_id_map.setdefault(sid, stable_id(ns, target, stype, sid))
        resolved_kind_map.setdefault(sid, target)
        route_kind_map[sid] = _route_kind(target, entity_type)

    for sedge in graph.edges:
        edges_by_type[sedge.rel_type] += 1
        spec = rels_cfg.get(sedge.rel_type)
        if spec is None:
            continue
        action = str(spec.get("action") or "").strip().lower()
        reverse = bool(spec.get("reverse", False))
        src_sid, dst_sid = (sedge.dst, sedge.src) if reverse else (sedge.src, sedge.dst)
        src_type, dst_type = (sedge.dst_type, sedge.src_type) if reverse else (sedge.src_type, sedge.dst_type)
        edges_by_action[action] += 1
        if action == "skip":
            continue
        if not graph.nodes:
            _resolve_endpoint(src_sid, src_type)
            _resolve_endpoint(dst_sid, dst_type)
        elif src_sid not in resolved_id_map or dst_sid not in resolved_id_map:
            _resolve_endpoint(src_sid, src_type)
            _resolve_endpoint(dst_sid, dst_type)
        if src_sid not in resolved_id_map or dst_sid not in resolved_id_map:
            continue

        if action == "fold_tags":
            if src_sid not in node_objs:
                continue
            dst_title = source_by_id[dst_sid].title if dst_sid in source_by_id else resolved_title_map.get(dst_sid, dst_sid)
            tag = dst_title if spec.get("prefix") is False else f"{sedge.rel_type}:{dst_title}"
            node_p = node_objs[src_sid]
            node_p["tags"] = _unique([*(node_p.get("tags") or []), tag])
            if sedge.props:
                props_dropped_count += 1
                if len(props_dropped_samples) < 20:
                    props_dropped_samples.append({
                        "from": src_sid, "to": dst_sid, "type": sedge.rel_type,
                        "reason": "fold_tags drops edge props", "keys": sorted(sedge.props),
                    })
            continue

        if action == "fold_prop":
            if src_sid not in node_objs:
                continue
            prop_name = str(spec.get("prop") or sedge.rel_type)
            dst_title = source_by_id[dst_sid].title if dst_sid in source_by_id else resolved_title_map.get(dst_sid, dst_sid)
            folded_prop_values[(src_sid, prop_name)].append(dst_title)
            if sedge.props:
                props_dropped_count += 1
                if len(props_dropped_samples) < 20:
                    props_dropped_samples.append({
                        "from": src_sid, "to": dst_sid, "type": sedge.rel_type,
                        "reason": "fold_prop drops edge props", "keys": sorted(sedge.props),
                    })
            continue

        st = route_kind_map[src_sid]
        dt = route_kind_map[dst_sid]
        target_etype = sedge.rel_type if action == "keep" else action
        routed = edge_routing.edge_route(st, dt, target_etype)
        if isinstance(routed, edge_routing.EdgeRefusal):
            refused_edges.append({
                "from": src_sid, "to": dst_sid,
                "src_kind": resolved_kind_map[src_sid], "dst_kind": resolved_kind_map[dst_sid],
                "source_type": sedge.rel_type, "target_edge": target_etype,
                "reason": routed.reason,
                "remedy": _REFUSAL_REMEDIES.get(routed.reason, "adjust the mapping"),
            })
            continue
        if routed.route == edge_routing.RECORD_RELATION and resolved_id_map[src_sid] == resolved_id_map[dst_sid]:
            refused_edges.append({
                "from": src_sid, "to": dst_sid,
                "src_kind": resolved_kind_map[src_sid], "dst_kind": resolved_kind_map[dst_sid],
                "source_type": sedge.rel_type, "target_edge": target_etype,
                "reason": "record_relation_pair",
                "remedy": _REFUSAL_REMEDIES["record_relation_pair"],
            })
            continue
        if target_etype == "supersedes" and (src_sid == dst_sid or resolved_kind_map[src_sid] == "concept"):
            refused_edges.append({
                "from": src_sid, "to": dst_sid,
                "src_kind": resolved_kind_map[src_sid], "dst_kind": resolved_kind_map[dst_sid],
                "source_type": sedge.rel_type, "target_edge": target_etype,
                "reason": "supersedes_pair",
                "remedy": _REFUSAL_REMEDIES["supersedes_pair"],
            })
            continue

        src_nid, dst_nid = resolved_id_map[src_sid], resolved_id_map[dst_sid]
        if routed.route == edge_routing.TYPED:
            conf = None
            w = sedge.props.get("weight")
            if isinstance(w, (int, float)) and not isinstance(w, bool):
                conf = float(w)
            slot = ("typed", src_nid, target_etype, dst_nid)
            slot_entries[slot].append({
                "from": src_nid, "to": dst_nid, "type": target_etype,
                "source_type": sedge.rel_type, "source_from": src_sid, "source_to": dst_sid,
                "evidence": None, "confidence": conf,
                "props": dict(sedge.props) if sedge.props else {},
            })
        else:
            if sedge.rel_type.lower() != target_etype:
                rel_types_in_evidence.add(sedge.rel_type)
            if sedge.props:
                props_folded_count += 1
            ev = _format_edge_evidence(sedge.rel_type, sedge.props)
            conf = None
            w = sedge.props.get("weight")
            if isinstance(w, (int, float)) and not isinstance(w, bool):
                conf = float(w)
            if target_etype == "relates_to":
                pair = tuple(sorted((src_nid, dst_nid)))
                slot = ("relates_to", pair[0], pair[1])
            else:
                slot = (target_etype, src_nid, dst_nid)
            slot_entries[slot].append({
                "from": src_nid, "to": dst_nid, "type": target_etype,
                "source_type": sedge.rel_type, "source_from": src_sid, "source_to": dst_sid,
                "evidence": ev, "confidence": conf,
            })

    for (src_sid, prop_name), values in folded_prop_values.items():
        target = resolved_kind_map[src_sid]
        if "props" not in node_schema.KEPT_FIELDS[_LABEL_FOR_KIND[target]]:
            dropped_fields_by_kind[target].add(f"fold_prop:{prop_name}")
            continue
        node_p = node_objs[src_sid]
        props = node_p.setdefault("props", {})
        uniq_vals = _unique(values)
        props[prop_name] = uniq_vals[0] if len(uniq_vals) == 1 else uniq_vals

    planned_edges: list[dict] = []
    for slot, items in slot_entries.items():
        first = items[0]
        edge_payload: dict[str, Any] = {
            "from": first["from"],
            "to": first["to"],
            "type": first["type"],
        }
        if slot[0] == "typed":
            merged_props: dict[str, Any] = {}
            for item in items:
                merged_props.update(item.get("props") or {})
            if merged_props:
                edge_payload["props"] = merged_props
            confs = [item["confidence"] for item in items if item["confidence"] is not None]
            if confs:
                edge_payload["confidence"] = confs[0]
        else:
            evs = _unique([item["evidence"] for item in items if item["evidence"]])
            if evs:
                edge_payload["evidence"] = " | ".join(evs)
            confs = [item["confidence"] for item in items if item["confidence"] is not None]
            if confs:
                edge_payload["confidence"] = confs[0]
        planned_edges.append(edge_payload)
        if len(items) > 1:
            collapsed_edges.append({
                "from": first["source_from"],
                "to": first["source_to"],
                "target_edge": first["type"],
                "source_types": [item["source_type"] for item in items],
                "count": len(items),
                "evidence_combined": slot[0] != "typed",
            })

    ordered_nodes = [node_objs[n.source_id] for n in graph.nodes if n.source_id in node_objs]
    planned_entity_types = sorted(entity_types_seen)
    counts = {
        "nodes_total": len(graph.nodes),
        "nodes_planned": len(ordered_nodes),
        "nodes_by_type": dict(sorted(nodes_by_type.items())),
        "nodes_by_kind": dict(sorted(nodes_by_kind.items())),
        "edges_total": len(graph.edges),
        "edges_planned": len(planned_edges),
        "edges_by_type": dict(sorted(edges_by_type.items())),
        "edges_by_action": dict(sorted(edges_by_action.items())),
        "back_columns_deduplicated": len(graph.back_columns),
    }
    edge_losses = {
        "relation_types_in_evidence": sorted(rel_types_in_evidence),
        "props_folded_into_evidence": props_folded_count,
        "props_dropped": props_dropped_count,
        "props_dropped_samples": props_dropped_samples,
        "collapsed_edges": collapsed_edges,
    }
    return Plan(
        mapping=mapping,
        nodes=ordered_nodes,
        edges=planned_edges,
        id_map=resolved_id_map,
        kind_map=resolved_kind_map,
        counts=counts,
        unmapped={"types": unmapped_types, "relations": unmapped_rels},
        refused_edges=refused_edges,
        dropped_fields={k: sorted(v) for k, v in sorted(dropped_fields_by_kind.items())},
        edge_losses=edge_losses,
        duplicates=list(graph.duplicates),
        dangling_edges=list(graph.dangling_edges),
        back_columns=list(graph.back_columns),
        entity_types=planned_entity_types,
    )


def _report(graph: SourceGraph, plan: Plan, *, dry_run: bool, target: str,
            mapping_path: str | None) -> dict:
    return import_common.report_skeleton(
        "import.graph", dry_run=dry_run, target=target,
        folder=str(graph.root),
        format=graph.fmt,
        namespace=plan.mapping.get("namespace"),
        mapping=mapping_path,
        counts=plan.counts,
        unmapped=plan.unmapped,
        refused_edges=plan.refused_edges,
        dropped_fields=plan.dropped_fields,
        edge_losses=plan.edge_losses,
        duplicates=plan.duplicates,
        dangling_edges=plan.dangling_edges,
        back_columns=plan.back_columns,
        types={"would_create": list(plan.entity_types), "unratified": []},
        skipped_files=list(graph.skipped_files),
        nodes={"planned": len(plan.nodes), "sent": 0, "created": 0, "matched": 0,
               "batches": 0, "warnings": []},
        edges={"planned": len(plan.edges), "sent": 0, "created": 0, "unchanged": 0,
               "skipped_duplicate": 0, "batches": 0, "warnings": []},
    )


def check_unratified(types: list[str],
                     checker: Callable[[list[str]], list[str]] | None = None) -> list[str]:
    if checker is None or not types:
        return []
    found = set(checker(list(types)) or [])
    return [t for t in types if t in found]


_stop_message = partial(import_common._stop_message, noun="batches")
_quota_fit = partial(import_common._quota_fit, noun="batches")


def run(graph: SourceGraph, mapping: dict, call: Callable[[str, dict], dict], *,
        dry_run: bool = False, target: str = "local", space: str = "personal",
        metered: bool = False, mapping_path: str | None = None,
        type_checks: str = "warn",
        unratified_check: Callable[[list[str]], list[str]] | None = None,
        earlier_concepts: Callable[[list[str]], set[str]] | None = None,
        earlier_per_label: int | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        on_progress: Callable[[str, int, int], None] | None = None) -> dict:
    clock = clock or time.monotonic
    started = clock()
    notices: list[dict] = []
    looked_up: list[int] = []
    if earlier_concepts is not None:
        def counted(ids: list[str]) -> set[str]:
            looked_up.append(len(ids))
            return earlier_concepts(ids)
        mapping, notices = keep_earlier_concepts(graph, mapping, counted, per_label=earlier_per_label)
    plan = plan_import(graph, mapping)
    report = _report(graph, plan, dry_run=dry_run, target=target, mapping_path=mapping_path)
    report["notices"] = notices
    if earlier_per_label:
        report["calls"]["lookups"] = sum(looked_up)
    unratified = check_unratified(plan.entity_types, unratified_check)
    report["types"]["unratified"] = unratified
    node_chunks = batches(plan.nodes)
    edge_chunks = batches(plan.edges)
    total_batches = len(node_chunks) + len(edge_chunks)
    session = _Session(call, sleep or time.sleep)

    quota = None
    if metered:
        try:
            quota = _quota(session("vinc_whoami", {}), space)
        except CallFailed as exc:
            code = _code(exc.result) or "read_failed"
            _stop(report, code, _stop_message(code, _message(exc.result), path=None,
                                              session=session, done=0, total=total_batches),
                  exc.result)
            report["calls"]["planned"] = 1 + total_batches
            report["calls"]["made"] = session.made
            report["elapsed_s"] = round(clock() - started, 3)
            return report

    reads = session.made
    report["calls"]["planned"] = reads + total_batches
    if metered:
        report["quota"] = quota
        remaining = quota.get("remaining") if isinstance(quota, dict) and quota.get("metered") else None
        if isinstance(remaining, int):
            report["quota_fit"] = {
                "needed": total_batches,
                "remaining": remaining,
                "fits": total_batches <= remaining,
            }
    if dry_run:
        report["calls"]["made"] = session.made
        report["elapsed_s"] = round(clock() - started, 3)
        return report

    fit = _quota_fit(report, quota, total_batches, 0, 0) if metered else total_batches
    all_steps: list[tuple[str, list[dict]]] = [
        *[("nodes", chunk) for chunk in node_chunks],
        *[("edges", chunk) for chunk in edge_chunks],
    ]
    if on_progress is not None:
        on_progress("nodes" if node_chunks else "edges", 0, len(all_steps[:fit]))
    for index, (phase, chunk) in enumerate(all_steps[:fit]):
        payload = {"nodes": chunk, "edges": []} if phase == "nodes" else {"nodes": [], "edges": chunk}
        label = f"{phase} batch {index + 1}/{total_batches}"
        try:
            result = session("vinc_ingest", payload)
        except CallFailed as exc:
            code = _code(exc.result) or "ingest_failed"
            _stop(report, code, _stop_message(code, _message(exc.result), path=label,
                                              session=session, done=index, total=total_batches),
                  exc.result, label if code == "outcome_unknown" else None)
            break
        if not isinstance(result, dict) or result.get("error") or result.get("executed") is False:
            code = _code(result) or "ingest_failed"
            _stop(report, code, _message(result), result if isinstance(result, dict) else None)
            break
        merged = result.get("merged") or {}
        if phase == "nodes":
            report["nodes"]["batches"] += 1
            report["nodes"]["sent"] += len(chunk)
            nm = merged.get("nodes") or {}
            report["nodes"]["created"] += int(nm.get("created") or 0)
            report["nodes"]["matched"] += int(nm.get("matched") or 0)
            if result.get("warnings"):
                report["nodes"]["warnings"] = (report["nodes"]["warnings"] +
                                               [str(w) for w in result["warnings"]])[:30]
        else:
            report["edges"]["batches"] += 1
            report["edges"]["sent"] += len(chunk)
            em = merged.get("edges") or {}
            same = int(em.get("unchanged") or 0)
            report["edges"]["created"] += max(0, int(em.get("created") or 0) - same)
            report["edges"]["unchanged"] += same
            report["edges"]["skipped_duplicate"] += int(em.get("skipped_duplicate") or 0)
            if result.get("warnings"):
                report["edges"]["warnings"] = (report["edges"]["warnings"] +
                                               [str(w) for w in result["warnings"]])[:30]
        if on_progress is not None:
            on_progress(phase, index + 1, len(all_steps[:fit]))

    report["calls"]["made"] = session.made
    report["elapsed_s"] = round(clock() - started, 3)
    return report


def human(report: dict) -> str:
    if report.get("kind") == "import.graph.draft":
        mapping = report.get("mapping") or {}
        lines = [
            f"folder: {report.get('folder')}",
            f"format: {report.get('format')}",
            f"wrote: {report.get('written')}",
            f"types: {', '.join(sorted((mapping.get('types') or {}).keys())) or 'none'}",
            f"relations: {', '.join(sorted((mapping.get('relations') or {}).keys())) or 'none'}",
        ]
        for bc in report.get("back_columns") or []:
            lines.append(f"back-column deduplicated: {bc['source_type']}.{bc['column']} "
                         f"(inverse of {bc['inverse_of']}, {bc['edges_deduplicated']} edges)")
        return "\n".join(lines)
    counts = report["counts"]
    nodes, edges = report["nodes"], report["edges"]
    head = [
        f"folder: {report['folder']} (format: {report['format']}, namespace: {report['namespace']})",
        f"nodes: {counts['nodes_total']} source, {nodes['planned']} planned, "
        f"{nodes['sent']} sent in {nodes['batches']} batches "
        f"({nodes['created']} created, {nodes['matched']} matched)",
        f"edges: {counts['edges_total']} source, {edges['planned']} planned, "
        f"{edges['sent']} sent in {edges['batches']} batches "
        f"({edges['created']} created, {edges['unchanged']} unchanged, "
        f"{edges['skipped_duplicate']} duplicate)",
        f"entity types: {', '.join((report.get('types') or {}).get('would_create') or []) or 'none'}"
        + (f" (unratified: {', '.join(report['types']['unratified'])})"
           if (report.get('types') or {}).get('unratified') else ""),
        *[str(n.get("message")) for n in report.get("notices") or []],
    ]
    details: list[str] = []
    if counts.get("nodes_by_type"):
        details.append("source types: " + ", ".join(f"{k}={v}" for k, v in counts["nodes_by_type"].items()))
    if counts.get("edges_by_type"):
        details.append("source relations: " + ", ".join(f"{k}={v}" for k, v in counts["edges_by_type"].items()))
    unmapped = report.get("unmapped") or {}
    if unmapped.get("types"):
        details.append("unmapped types: " + ", ".join(unmapped["types"]))
    if unmapped.get("relations"):
        details.append("unmapped relations: " + ", ".join(unmapped["relations"]))
    for kind, fields in (report.get("dropped_fields") or {}).items():
        details.append(f"dropped fields ({kind}): {', '.join(fields)}")
    for ref in (report.get("refused_edges") or [])[:20]:
        details.append(f"refused edge: {ref['from']}->{ref['to']} ({ref['source_type']} as "
                       f"{ref['target_edge']}, {ref['src_kind']}->{ref['dst_kind']}): "
                       f"{ref['reason']} — {ref['remedy']}")
    losses = report.get("edge_losses") or {}
    if losses.get("relation_types_in_evidence"):
        details.append("relation types recorded in evidence: " +
                       ", ".join(losses["relation_types_in_evidence"]))
    if losses.get("props_folded_into_evidence"):
        details.append(f"edge props folded into evidence: {losses['props_folded_into_evidence']} edges")
    if losses.get("props_dropped"):
        details.append(f"edge props dropped: {losses['props_dropped']} edges")
    if losses.get("collapsed_edges"):
        details.append(f"collapsed parallel edges: {len(losses['collapsed_edges'])} pairs")
    if report.get("duplicates"):
        details.append(f"duplicate source ids: {len(report['duplicates'])}")
    if report.get("dangling_edges"):
        details.append(f"dangling edges: {len(report['dangling_edges'])}")
    for bc in report.get("back_columns") or []:
        details.append(f"back-column deduplicated: {bc['source_type']}.{bc['column']} "
                       f"(inverse of {bc['inverse_of']})")
    return import_common.human(head, report, details)


def run_cli(args, emit: Callable[[dict], int]) -> int:
    from .cli_output import usage_error
    mapping_arg = Path(args.mapping).expanduser() if getattr(args, "mapping", None) else None
    ignore = {mapping_arg} if mapping_arg else set()
    try:
        graph = read_source(args.folder, ignore_paths=ignore)
    except ValueError as exc:
        return usage_error(str(exc))

    if getattr(args, "draft_mapping", False):
        mapping = draft_mapping(graph)
        out_path = mapping_arg or (graph.root / DEFAULT_MAPPING_FILE)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(mapping, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        result = {
            "kind": "import.graph.draft",
            "executed": True,
            "applied": False,
            "folder": str(graph.root),
            "format": graph.fmt,
            "written": str(out_path),
            "back_columns": list(graph.back_columns),
            "mapping": mapping,
        }
        return import_common.emit_report(result, emit, human)

    try:
        target = import_common.resolve_target(args)
    except ValueError as exc:
        return usage_error(str(exc))

    default_file = graph.root / DEFAULT_MAPPING_FILE
    chosen_path: Path | None = None
    if mapping_arg is not None:
        if not mapping_arg.is_file():
            return usage_error(f"mapping file not found: {args.mapping}")
        chosen_path = mapping_arg
    elif default_file.is_file():
        chosen_path = default_file

    if chosen_path is not None:
        try:
            mapping = validate_mapping(json.loads(chosen_path.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError) as exc:
            return usage_error(f"invalid mapping file {chosen_path}: {exc}")
    else:
        mapping = draft_mapping(graph)

    with import_common.connect(args, target) as (call, wiring):
        extra: dict[str, Any] = {}
        if chosen_path is None:
            store = getattr(call, "store", None)
            if store is not None:
                extra["earlier_concepts"] = store_concept_lookup(store, getattr(call, "owner", None))
            else:
                extra["earlier_concepts"] = call_concept_lookup(call)
                extra["earlier_per_label"] = PROBE_PER_LABEL
        report = run(graph, mapping, call, dry_run=args.dry_run, target=target,
                     mapping_path=str(chosen_path) if chosen_path else None, **wiring, **extra)
    code = import_common.emit_report(report, emit, human)
    stopped = import_common.stop_exit(report)
    if stopped is not None:
        return stopped
    return code
