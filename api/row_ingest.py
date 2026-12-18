from __future__ import annotations

import csv
import io
import json
import math
import re

from store import run_state

from . import node_schema, operation_receipts

MAX_ROWS = 5_000
MAX_ITEMS = 20_000
MAX_TEXT_BYTES = operation_receipts.MAX_REQUEST_BYTES
MAX_REPORTED = 50
SAMPLE_NODES = 20

FORMATS = ("csv", "ndjson")
BAD_ROW_POLICIES = ("refuse", "skip")
LINK_TYPES = ("relates_to", "derives_from", "prerequisite_of", "inherits_from", "supersedes")
PROP_TYPES = ("string", "number", "integer", "boolean", "json")
DATE_FIELDS = ("valid_from", "valid_until", "content_time")
MAP_KEYS = ("id", "title", "topic", "props", "valid_from", "valid_until", "content_time", "tags",
            "links", "fragment", "type", "align")
ALIGN = ("suggest", "strict")
ABOUT_NOTE = "a Record cannot be about a node; use relates_to"

_FIELD = re.compile(r"\{([^{}]*)\}")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"^record:\S+$")
_ENTITY_ID = re.compile(r"^[^\s:{}]+:\S+$")
_SPEC_KEYS = {"column", "type", "required", "const", "template"}
_TRUE = {"true", "1", "yes"}
_FALSE = {"false", "0", "no"}


class Refusal(Exception):
    def __init__(self, error: str, note: str, **extra):
        super().__init__(note)
        self.body = {"executed": False, "error": error, "note": note, **extra}


class _Bad(Exception):
    def __init__(self, column: str, reason: str):
        super().__init__(reason)
        self.column = column
        self.reason = reason


def request(body: dict) -> dict:
    fmt = body.get("format")
    if fmt not in FORMATS:
        raise Refusal("invalid_rows_request", "format must be csv or ndjson")
    text = body.get("text")
    if not isinstance(text, str):
        raise Refusal("invalid_rows_request", "text must be the file's contents as a string")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise Refusal("invalid_text", f"text is not valid Unicode at character {exc.start}",
                      position=exc.start) from None
    if size > MAX_TEXT_BYTES:
        raise Refusal("text_too_large", f"text is {size} bytes; one call takes at most {MAX_TEXT_BYTES}",
                      limit=MAX_TEXT_BYTES, bytes=size)
    mapping = body.get("map")
    if not isinstance(mapping, dict):
        raise Refusal("invalid_map", "map must be a JSON object")
    if not _encodable(mapping):
        raise Refusal("invalid_map", "map holds a string that is not valid Unicode")
    policy = body.get("on_bad_row", "refuse")
    if policy not in BAD_ROW_POLICIES:
        raise Refusal("invalid_rows_request", "on_bad_row must be refuse or skip")
    out = {"format": fmt, "text": text, "map": mapping, "on_bad_row": policy}
    for key in ("create_only", "review_claims", "dry_run"):
        if key in body and body[key] is not None:
            if type(body[key]) is not bool:
                raise Refusal("invalid_rows_request", f"{key} must be true or false")
            out[key] = body[key]
    delimiter = body.get("delimiter")
    if delimiter is not None:
        if fmt != "csv" or not isinstance(delimiter, str) or len(delimiter) != 1 or delimiter in "\r\n\"":
            raise Refusal("invalid_rows_request", "delimiter is one character, for csv only")
        out["delimiter"] = delimiter
    return out


def _encodable(value) -> bool:
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, TypeError, ValueError):
        return False
    return True


def _template(where: str, value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Refusal("invalid_map", f"map.{where} must be a nonempty template string")
    for name in _FIELD.findall(value):
        if not name.strip():
            raise Refusal("invalid_map", f"map.{where} has an empty {{}} field")
    return value


def _column(where: str, value) -> str:
    if not isinstance(value, str) or not value:
        raise Refusal("invalid_map", f"map.{where} must name a column")
    return value


def _prop_spec(where: str, spec):
    if isinstance(spec, str):
        return _column(where, spec)
    if not isinstance(spec, dict) or not spec:
        raise Refusal("invalid_map", f"map.{where} must be a column name or an object")
    if not _SPEC_KEYS & spec.keys():
        return {k: _prop_spec(f"{where}.{k}", v) for k, v in spec.items()}
    if "const" in spec:
        if set(spec) != {"const"}:
            raise Refusal("invalid_map", f"map.{where}: const stands alone")
        return spec
    if "template" in spec:
        if set(spec) != {"template"}:
            raise Refusal("invalid_map", f"map.{where}: template stands alone")
        _template(where, spec["template"])
        return spec
    extra = set(spec) - {"column", "type", "required"}
    if extra:
        raise Refusal("invalid_map", f"map.{where}: unknown key {sorted(extra)[0]}")
    _column(f"{where}.column", spec.get("column"))
    if spec.get("type", "string") not in PROP_TYPES:
        raise Refusal("invalid_map", f"map.{where}.type must be one of {', '.join(PROP_TYPES)}")
    if type(spec.get("required", False)) is not bool:
        raise Refusal("invalid_map", f"map.{where}.required must be true or false")
    return spec


def _date_spec(where: str, spec):
    if isinstance(spec, str):
        return {"column": _column(where, spec)}
    if not isinstance(spec, dict) or set(spec) - {"column", "truncate"}:
        raise Refusal("invalid_map", f"map.{where} must be a column name or {{column, truncate}}")
    _column(f"{where}.column", spec.get("column"))
    if spec.get("truncate") not in (None, "day"):
        raise Refusal("invalid_map", f"map.{where}.truncate must be day")
    return spec


def _check_edge_type(where: str, kind, *, from_record: bool):
    if kind == "about" and from_record:
        raise Refusal("invalid_map", ABOUT_NOTE, field=where)


def check_map(mapping: dict) -> dict:
    unknown = sorted(set(mapping) - set(MAP_KEYS))
    if unknown:
        raise Refusal("invalid_map", f"unknown map key {unknown[0]}")
    _template("id", mapping.get("id"))
    if "type" in mapping:
        _entity_map(mapping)
    elif "align" in mapping:
        raise Refusal("invalid_map", "map.align needs map.type")
    elif not mapping["id"].startswith("record:"):
        raise Refusal("invalid_map", "map.id must start with record:")
    _template("title", mapping.get("title"))
    _template("topic", mapping.get("topic"))
    props = mapping.get("props", {})
    if not isinstance(props, dict):
        raise Refusal("invalid_map", "map.props must be an object")
    for key, spec in props.items():
        _prop_spec(f"props.{key}", spec)
    for field in DATE_FIELDS:
        if field in mapping:
            _date_spec(field, mapping[field])
    tags = mapping.get("tags", [])
    if not isinstance(tags, list):
        raise Refusal("invalid_map", "map.tags must be a list of templates")
    for i, tag in enumerate(tags):
        _template(f"tags[{i}]", tag)
    links = mapping.get("links", [])
    if not isinstance(links, list):
        raise Refusal("invalid_map", "map.links must be a list")
    for i, link in enumerate(links):
        where = f"links[{i}]"
        if not isinstance(link, dict):
            raise Refusal("invalid_map", f"map.{where} must be an object")
        _check_edge_type(f"{where}.type", link.get("type"), from_record=True)
        if link.get("type") not in LINK_TYPES:
            raise Refusal("invalid_map", f"map.{where}.type must be one of {', '.join(LINK_TYPES)}")
        extra = set(link) - {"type", "to", "evidence"}
        if extra:
            raise Refusal("invalid_map", f"map.{where}: unknown key {sorted(extra)[0]}")
        _template(f"{where}.to", link.get("to"))
        if "evidence" in link:
            _template(f"{where}.evidence", link["evidence"])
    static = mapping.get("fragment", {})
    if not isinstance(static, dict) or set(static) - {"nodes", "edges"}:
        raise Refusal("invalid_map", "map.fragment holds only nodes and edges")
    for key in ("nodes", "edges"):
        items = static.get(key, [])
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise Refusal("invalid_map", f"map.fragment.{key} must be a list of objects")
    for i, edge in enumerate(static.get("edges", [])):
        _check_edge_type(f"fragment.edges[{i}].type", edge.get("type"),
                         from_record=str(edge.get("from") or "").strip().startswith("record:"))
    blocked = run_state.writes(static.get("nodes", []))
    if blocked:
        raise Refusal("run_state_protected", "map.fragment cannot change a run record's protocol state",
                      nodes=blocked)
    return mapping


def _entity_map(mapping: dict) -> None:
    name = mapping.get("type")
    if not isinstance(name, str) or not name.strip() or "{" in name:
        raise Refusal("invalid_map", "map.type must be a type name")
    if name.strip() in node_schema.NODE_MAP or name.strip().lower() in node_schema.NODE_MAP:
        raise Refusal("invalid_map", f"map.type {name!r} is a built-in kind; leave map.type out to write Records")
    if mapping.get("align", "suggest") not in ALIGN:
        raise Refusal("invalid_map", "map.align must be suggest or strict")
    prefix = mapping["id"].split(":", 1)[0] if ":" in mapping["id"] else ""
    if not prefix or "{" in prefix or prefix.lower() in node_schema.NODE_MAP:
        raise Refusal("invalid_map", "with map.type, map.id needs a fixed prefix that is not a built-in kind, "
                                     "such as entity:")


def _count_refusal(rows: int):
    return Refusal("too_many_rows", f"one call takes at most {MAX_ROWS} rows; split the file",
                   limit=MAX_ROWS, rows=rows)


def parse(fmt: str, text: str, delimiter: str | None = None) -> list[tuple[int, object]]:
    if text.startswith("\ufeff"):
        text = text[1:]
    rows: list[tuple[int, object]] = []
    if fmt == "ndjson":
        for number, line in enumerate(text.split("\n"), start=1):
            line = line.strip()
            if not line:
                continue
            if len(rows) >= MAX_ROWS:
                raise _count_refusal(len(rows) + 1)
            try:
                row = json.loads(line)
            except ValueError:
                rows.append((number, _Bad("", "invalid_json")))
                continue
            rows.append((number, row if _encodable(row) else _Bad("", "invalid_text")))
        return rows
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter or ",")
    try:
        header = next(reader, None)
        while header is not None and not any(cell.strip() for cell in header):
            header = next(reader, None)
        if header is None:
            raise Refusal("missing_header", "a csv file starts with a header row of column names")
        names = [cell.strip() for cell in header]
        if "" in names or len(set(names)) != len(names):
            raise Refusal("invalid_header", "every header column needs a distinct nonempty name")
        while True:
            start = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not any(cell.strip() for cell in cells):
                continue
            if len(rows) >= MAX_ROWS:
                raise _count_refusal(len(rows) + 1)
            if len(cells) > len(names):
                rows.append((start, _Bad("", "column_count")))
                continue
            rows.append((start, dict(zip(names, cells))))
    except csv.Error as exc:
        raise Refusal("invalid_csv", f"csv line {reader.line_num}: {exc}", line=reader.line_num) from None
    return rows


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _render(template: str, row: dict, line: int, *, missing_ok: bool = False) -> str:
    def field(match):
        name = match.group(1)
        if name == "_line":
            return str(line)
        if name not in row:
            if missing_ok:
                return ""
            raise _Bad(name, "missing_column")
        return _text(row[name])
    return _FIELD.sub(field, template).strip()


def _empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _filled(template: str, row: dict) -> bool:
    return all(name == "_line" or (name in row and not _empty(row[name])) for name in _FIELD.findall(template))


def _coerce(column: str, value, kind: str):
    if kind == "string":
        if isinstance(value, (dict, list)):
            raise _Bad(column, "not_a_string")
        return _text(value)
    if kind == "json":
        if not isinstance(value, str):
            return value
        try:
            return json.loads(value)
        except ValueError:
            raise _Bad(column, "not_json") from None
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        word = _text(value).strip().lower()
        if word in _TRUE:
            return True
        if word in _FALSE:
            return False
        raise _Bad(column, "not_a_boolean")
    if isinstance(value, bool):
        raise _Bad(column, "not_a_number" if kind == "number" else "not_an_integer")
    if kind == "integer":
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        try:
            return int(str(value).strip())
        except ValueError:
            raise _Bad(column, "not_an_integer") from None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    text = str(value).strip()
    try:
        number = int(text)
    except ValueError:
        try:
            number = float(text)
        except ValueError:
            raise _Bad(column, "not_a_number") from None
        if not math.isfinite(number):
            raise _Bad(column, "not_a_number")
    return number


_ABSENT = object()


def _prop(where: str, spec, row: dict, line: int):
    if isinstance(spec, str):
        return row.get(spec, _ABSENT)
    if not _SPEC_KEYS & spec.keys():
        out = {}
        for key, inner in spec.items():
            value = _prop(f"{where}.{key}", inner, row, line)
            if value is not _ABSENT:
                out[key] = value
        return out
    if "const" in spec:
        return spec["const"]
    if "template" in spec:
        return _render(spec["template"], row, line)
    column = spec["column"]
    value = row.get(column)
    if _empty(value):
        if spec.get("required"):
            raise _Bad(column, "missing_column" if column not in row else "empty_value")
        return _ABSENT
    return _coerce(column, value, spec.get("type", "string"))


def _date(spec: dict, row: dict):
    column = spec["column"]
    if column not in row:
        raise _Bad(column, "missing_column")
    raw = _text(row[column]).strip()
    if not raw:
        return None
    if spec.get("truncate") == "day":
        match = _DAY.match(raw)
        raw = match.group(0) if match else raw
    value = node_schema.normalize_time(raw)
    if not value:
        raise _Bad(column, "bad_date")
    return value


def _record(mapping: dict, row: dict, line: int) -> tuple[dict, list[dict]]:
    rid = _render(mapping["id"], row, line)
    etype = mapping.get("type", "").strip()
    if not (_ENTITY_ID if etype else _ID).match(rid):
        raise _Bad("id", "invalid_id")
    title = _render(mapping["title"], row, line)
    if not title:
        raise _Bad("title", "empty_title")
    topic = _render(mapping["topic"], row, line)
    if not topic:
        raise _Bad("topic", "empty_topic")
    node = {"id": rid, "type": "record", "title": title, "domain": topic}
    if etype:
        node.update(type=etype, types=[etype])
    props = {}
    for key, spec in mapping.get("props", {}).items():
        value = _prop(key, spec, row, line)
        if value is not _ABSENT:
            props[key] = value
    if props:
        node["props"] = props
    for field in DATE_FIELDS:
        if field in mapping:
            spec = mapping[field]
            value = _date({"column": spec} if isinstance(spec, str) else spec, row)
            if value is not None:
                node[field] = value
    tags = [t for t in (_render(t, row, line) for t in mapping.get("tags", [])) if t]
    if tags:
        node["tags"] = tags
    edges = []
    for link in mapping.get("links", []):
        if not _filled(link["to"], row):
            continue
        target = _render(link["to"], row, line, missing_ok=True)
        if not target:
            continue
        evidence = _render(link.get("evidence", ""), row, line, missing_ok=True)
        if not evidence and (link["type"] == "supersedes" or target.startswith("record:")):
            raise _Bad("evidence", "evidence_required")
        edge = {"from": rid, "to": target, "type": link["type"]}
        if evidence:
            edge["evidence"] = evidence
        edges.append(edge)
    return node, edges


def convert(req: dict) -> dict:
    mapping = check_map(req["map"])
    rows = parse(req["format"], req["text"], req.get("delimiter"))
    if not rows:
        raise Refusal("no_rows", "the file has no data rows")
    static = mapping.get("fragment", {})
    seen = {str(n.get("id") or "").strip() for n in static.get("nodes", [])}
    nodes, edges, problems, rejected_lines = [], [], [], []
    for line, row in rows:
        try:
            if isinstance(row, _Bad):
                raise row
            if not isinstance(row, dict):
                raise _Bad("", "not_an_object")
            node, links = _record(mapping, row, line)
            if node["id"] in seen:
                raise _Bad("id", "duplicate_id")
        except _Bad as bad:
            rejected_lines.append(line)
            if len(problems) < MAX_REPORTED:
                problems.append({"line": line, "column": bad.column, "reason": bad.reason})
            continue
        seen.add(node["id"])
        nodes.append(node)
        edges.extend(links)
    all_nodes = list(static.get("nodes", [])) + nodes
    all_edges = list(static.get("edges", [])) + edges
    items = len(all_nodes) + len(all_edges)
    if items > MAX_ITEMS:
        raise Refusal("too_many_rows", f"one call writes at most {MAX_ITEMS} nodes and edges; split the file",
                      limit=MAX_ITEMS, items=items)
    report = {"total": len(rows), "written": len(nodes), "rejected": problems,
              "rejected_count": len(rejected_lines)}
    return {"fragment": {"nodes": all_nodes, "edges": all_edges}, "rows": report}


def refused(report: dict) -> dict:
    count = report["rejected_count"]
    return {"executed": False, "error": "bad_rows",
            "note": (f"{count} of {report['total']} rows are bad and nothing was written. Fix them, or "
                     "send on_bad_row skip to write the good rows."),
            "rows": {**report, "written": 0}}
