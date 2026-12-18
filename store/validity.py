from __future__ import annotations

import datetime as _dt
import json

from .querybase import _INTERVAL_STAMP, interval_value

def _parts(raw):
    value = interval_value(raw, stamps=True)
    match = _INTERVAL_STAMP.fullmatch(value) if value else None
    if match is None:
        return None
    year, month, day = match.groups()
    try:
        date = _dt.date(int(year), int(month or 1), int(day or 1))
    except ValueError:
        date = None
    return value, date, month, day


def split(raw, *, end: bool = False) -> tuple[str | None, str | None]:
    parts = _parts(raw)
    if parts is None:
        return None, None
    value, date, month, day = parts
    if date is None:
        return None, "X" + value
    if len(value) > 10:
        return (date + _dt.timedelta(days=1) if end else date).isoformat(), "T" + value[10:]
    return date.isoformat(), ("D" if day else "M" if month else "Y")


def date_value(param: str) -> str:
    return f"CASE WHEN {param} = '' THEN NULL ELSE date({param}) END"


def cast_value(column: str, param: str) -> str:
    return date_value(param) if column.endswith("_date") else param


def is_cast(column: str) -> bool:
    return column.startswith("valid_") and column.endswith("_date")


def param(column: str, value):
    if not is_cast(column):
        return value
    return "" if value is None else str(value)


def precision_of(raw) -> str | None:
    if raw is None:
        return None
    prec = split(raw)[1]
    if prec:
        return prec
    text = str(raw)
    return "X" + text if text else ""


def stamped(raw) -> bool:
    value = interval_value(raw, stamps=True)
    return len(value) > 10


def render(date, prec, *, end: bool = False) -> str:
    if prec and prec.startswith("X"):
        return prec[1:]
    if date is None or not prec:
        return ""
    if isinstance(date, str):
        date = _dt.date.fromisoformat(date[:10])
    elif isinstance(date, _dt.datetime):
        date = date.date()
    if prec.startswith("T"):
        return (date - _dt.timedelta(days=1) if end else date).isoformat() + prec[1:]
    width = {"Y": 4, "M": 7, "D": 10}.get(prec)
    return date.isoformat()[:width] if width else ""


def expr(alias: str, bound: str, *, blank: bool = False) -> str:
    d, p = f"{alias}.valid_{bound}_date", f"{alias}.valid_{bound}_prec"
    empty = "''" if blank else f"CASE WHEN {p} IS NULL THEN NULL ELSE '' END"
    day = f"{d} - interval('1 day')" if bound == "until" else d
    return (f"CASE WHEN {p} STARTS WITH 'X' THEN right({p}, size({p}) - 1) WHEN {d} IS NULL THEN {empty} WHEN {p} = 'Y' THEN substring(cast({d}, 'STRING'), 1, 4) "
            f"WHEN {p} = 'M' THEN substring(cast({d}, 'STRING'), 1, 7) "
            f"WHEN {p} STARTS WITH 'T' THEN substring(cast({day}, 'STRING'), 1, 10) + right({p}, size({p}) - 1) "
            f"ELSE cast({d}, 'STRING') END")


def column(alias: str, col: str, name: str | None = None) -> str:
    if col in ("valid_from", "valid_until"):
        return f"{expr(alias, col[6:])} AS {name or col}"
    return f"{alias}.{col} AS {name or col}"


def cols(alias: str, prefix: str = "", names: tuple[str, str] = ("valid_from", "valid_until")) -> str:
    return ", ".join(f"{expr(alias, b, blank=True)} AS {prefix}{n}" for b, n in zip(("from", "until"), names))


def values(valid_from, valid_until) -> dict:
    out = {}
    for bound, raw in (("from", valid_from), ("until", valid_until)):
        date, prec = split(raw, end=bound == "until")
        out[f"valid_{bound}_date"] = date or ""
        out[f"valid_{bound}_prec"] = prec or precision_of(raw)
    return out


def params(valid_from, valid_until, *, prefix: str = "v") -> dict:
    out = {}
    for bound, raw in (("from", valid_from), ("until", valid_until)):
        date, prec = split(raw, end=bound == "until")
        out[f"{prefix}{bound}_d"], out[f"{prefix}{bound}_p"] = date or "", prec or precision_of(raw)
    return out


def set_clause(alias: str, *, prefix: str = "v") -> str:
    parts = []
    for bound in ("from", "until"):
        d, p = f"${prefix}{bound}_d", f"${prefix}{bound}_p"
        parts.append(f"{alias}.valid_{bound}_date = CASE WHEN {d} = '' THEN NULL ELSE date({d}) END")
        parts.append(f"{alias}.valid_{bound}_prec = {p}")
    return ", ".join(parts)


def decision_expr(alias: str, prefix: str = "") -> str:
    return f"{expr(alias, 'from')} AS {prefix}_vf, {expr(alias, 'until')} AS {prefix}_vu"


def merge_props(props, valid_from, valid_until) -> dict:
    from .querybase import _props_to_obj
    out = dict(_props_to_obj(props))
    if valid_from is not None:
        out["valid_from"] = valid_from
    if valid_until is not None:
        out["valid_until"] = valid_until
    return out


def merge_props_json(props_raw, valid_from, valid_until) -> str:
    if valid_from is None and valid_until is None:
        return props_raw if isinstance(props_raw, str) else json.dumps(props_raw or {}, ensure_ascii=False, sort_keys=True)
    return json.dumps(merge_props(props_raw, valid_from, valid_until), ensure_ascii=False, sort_keys=True)


def strip_props(props) -> tuple[dict, object, object, bool]:
    from .querybase import _props_to_obj
    obj = dict(_props_to_obj(props))
    had = "valid_from" in obj or "valid_until" in obj
    vf = obj.pop("valid_from", None)
    vu = obj.pop("valid_until", None)
    return obj, vf, vu, had


def strip_props_json(props_raw) -> tuple[str, object, object, bool]:
    obj, vf, vu, had = strip_props(props_raw)
    if not had:
        raw = props_raw if isinstance(props_raw, str) else json.dumps(obj, ensure_ascii=False, sort_keys=True)
        return raw, vf, vu, False
    return json.dumps(obj, ensure_ascii=False, sort_keys=True), vf, vu, True
