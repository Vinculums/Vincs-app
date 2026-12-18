from __future__ import annotations

from .querybase import _INTERVAL_MAX, _INTERVAL_STAMP

_stamp = _INTERVAL_STAMP.pattern.replace("\\.", "[.]")
assert "\\" not in _stamp and "'" not in _stamp

_dated = frozenset({"Concept", "Record", "Decision", "Entity"})
_start, _end = "scope_start", "scope_end"
_open = ("0001-01-01", "9999-12-31")


def _text(alias: str, bound: str) -> str:
    p = f"{alias}.valid_{bound}_prec"
    x = f"trim(substring({p}, 2, size({p})))"
    return f"(CASE size({x}) WHEN 4 THEN {x} + '-01-01' WHEN 7 THEN {x} + '-01' ELSE {x} END)"


def _bound(alias: str, bound: str, op: str, param: str) -> str:
    d, p, x = f"{alias}.valid_{bound}_date", f"{alias}.valid_{bound}_prec", _text(alias, bound)
    ok = f"(size({x}) <= {_INTERVAL_MAX} AND regexp_full_match({x}, '{_stamp}'))"
    return (f"(CASE WHEN {p} STARTS WITH 'X' THEN (NOT {ok} OR {x} {op} ${param})"
            f" ELSE ({d} IS NULL OR {d} {op} date(${param})) END)")


def overlap(alias: str, *, start: str = _start, end: str = _end) -> str:
    return f"{_bound(alias, 'from', '<', end)} AND {_bound(alias, 'until', '>', start)}"


_episode_day = ("CASE size({a}.date) WHEN 4 THEN {a}.date + '-01-01' "
                "WHEN 7 THEN {a}.date + '-01' ELSE {a}.date END")


def episode_starts_before(alias: str, *, end: str = _end) -> str:
    return f"(coalesce({alias}.date, '') = '' OR {_episode_day.format(a=alias)} < ${end})"


def params(scope, *, start: str = _start, end: str = _end) -> dict:
    lo, hi = scope or _open
    return {start: lo, end: hi}


def where(alias: str, label: str, scope, *, start: str = _start, end: str = _end) -> str:
    if scope is None:
        return ""
    if label == "Episode":
        return " AND " + episode_starts_before(alias, end=end)
    if label not in _dated:
        return ""
    return " AND " + overlap(alias, start=start, end=end)


def holds_column(alias: str, *, name: str = "holds") -> str:
    return f"{overlap(alias)} AS {name}"
