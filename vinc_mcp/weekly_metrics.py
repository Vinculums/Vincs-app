from __future__ import annotations

import datetime
import re
import statistics
import time
from typing import Iterable

from .owner_tag import owner_tag

_iso_week_re = re.compile(r"\A(\d{4})-W(0[1-9]|[1-4]\d|5[0-3])\Z")
_day_re = re.compile(r"\A\d{4}-\d{2}-\d{2}\Z")

_query_tools = frozenset({
    "vinc_search",
    "vinc_brief",
    "vinc_decide",
    "vinc_decide_paths",
    "vinc_recall",
    "vinc_node",
    "vinc_neighbors",
    "vinc_edges",
    "vinc_path",
    "vinc_doc_get",
    "vinc_role_check",
    "vinc_diagnose",
    "vinc_topic_nodes",
    "vinc_graph",
    "search",
    "fetch",
})

_query_proxy_ops = frozenset({
    "search",
    "brief",
    "decide",
    "recall",
    "node",
    "node-context",
    "node-edges",
    "edge-context",
    "doc",
    "doc-context",
    "doc-highlights",
    "role-check",
    "graph",
})

_doc_get_names = frozenset({"vinc_doc_get", "doc"})
_host_fetch_names = frozenset({"fetch"})

_definitions = {
    "active_external_spaces": (
        "distinct non-exempt spaces with at least one successful hub request by a non-exempt principal during the UTC week"
    ),
    "verified_queries": (
        "successful, non-error, verified read/query calls per active external space during the UTC week"
    ),
    "mau": "distinct non-exempt active principals in the trailing 30 UTC days ending on week.end",
}


def normalize_owner(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    return cleaned or None


def activity_tag(value: str | None) -> str | None:
    norm = normalize_owner(value)
    return owner_tag(norm) if norm else None


def utc_day(now: float | None = None) -> str:
    t = time.time() if now is None else now
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def utc_iso(now: float | None = None) -> str:
    t = time.time() if now is None else now
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def is_successful(result) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("isError"):
        return False
    if result.get("executed") is False:
        return False
    return not result.get("error")


def is_verified_query(name: str, result) -> bool:
    if name not in _query_tools and name not in _query_proxy_ops:
        return False
    if not is_successful(result):
        return False
    if (result.get("search_error") or result.get("partial") or result.get("node_error")
            or result.get("temporal_error") or result.get("unreadable")):
        return False
    diag = result.get("diagnostics")
    if isinstance(diag, dict) and diag.get("search_error"):
        return False
    if result.get("verified") is False:
        return False
    if name in _doc_get_names and result.get("verified") is not True:
        return False
    if name in _host_fetch_names:
        meta = result.get("metadata")
        if not (isinstance(meta, dict) and meta.get("verified") is True):
            return False
    return True


def resolve_week(week: str | None = None, week_start: str | None = None, *,
                 now: float | None = None) -> tuple[str, str, str]:
    if week is not None and week_start is not None:
        raise ValueError("pass week or week_start, not both")
    if week is not None:
        if not isinstance(week, str):
            raise ValueError("week must be an ISO week string YYYY-Www")
        m = _iso_week_re.fullmatch(week.strip())
        if not m:
            raise ValueError("week must be an ISO week string YYYY-Www")
        year, wk = int(m.group(1)), int(m.group(2))
        try:
            start = datetime.date.fromisocalendar(year, wk, 1)
        except ValueError as exc:
            raise ValueError(f"invalid ISO week: {week!r}") from exc
    elif week_start is not None:
        if not isinstance(week_start, str) or not _day_re.fullmatch(week_start.strip()):
            raise ValueError("week_start must be a Monday YYYY-MM-DD")
        try:
            start = datetime.date.fromisoformat(week_start.strip())
        except ValueError as exc:
            raise ValueError(f"invalid week_start date: {week_start!r}") from exc
        if start.weekday() != 0:
            raise ValueError("week_start must be a Monday YYYY-MM-DD")
    else:
        today = datetime.date.fromisoformat(utc_day(now))
        current_monday = today - datetime.timedelta(days=today.weekday())
        start = current_monday - datetime.timedelta(days=7)
    end = start + datetime.timedelta(days=6)
    iso_year, iso_wk, _ = start.isocalendar()
    return f"{iso_year:04d}-W{iso_wk:02d}", start.isoformat(), end.isoformat()


def mau_window(end_day: str) -> tuple[str, str]:
    end = datetime.date.fromisoformat(end_day)
    start = end - datetime.timedelta(days=29)
    return start.isoformat(), end.isoformat()


def _exempt_tags(exempt_owners: Iterable[str]) -> set[str]:
    tags: set[str] = set()
    for raw in exempt_owners or ():
        tag = activity_tag(raw)
        if tag:
            tags.add(tag)
    return tags


def aggregate(store, *, exempt_owners: Iterable[str] = (), week: str | None = None,
              week_start: str | None = None, now: float | None = None) -> dict:
    iso_week, start_day, end_day = resolve_week(week, week_start, now=now)
    mau_start, mau_end = mau_window(end_day)
    exempt = _exempt_tags(exempt_owners)

    per_space_verified: dict[str, int] = {}
    week_rows = store.weekly_activity_rows(start_day, end_day) if store is not None else []
    for row in week_rows:
        stag = row.get("space_tag")
        atag = row.get("actor_tag")
        if not stag or stag in exempt or (atag and atag in exempt):
            continue
        reqs = int(row.get("requests") or 0)
        vq = int(row.get("verified_queries") or 0)
        if reqs <= 0 and vq <= 0:
            continue
        per_space_verified[stag] = per_space_verified.get(stag, 0) + max(0, vq)

    active_spaces = len(per_space_verified)
    total_vq = sum(per_space_verified.values())
    median_vq = float(statistics.median(per_space_verified.values())) if active_spaces else 0.0

    actors: set[str] = set()
    mau_rows = store.weekly_activity_rows(mau_start, mau_end) if store is not None else []
    for row in mau_rows:
        stag = row.get("space_tag")
        atag = row.get("actor_tag")
        if not stag or not atag or stag in exempt or atag in exempt:
            continue
        if int(row.get("requests") or 0) <= 0 and int(row.get("verified_queries") or 0) <= 0:
            continue
        actors.add(atag)

    return {
        "kind": "weekly_metrics.aggregate",
        "executed": True,
        "generated_at": utc_iso(now),
        "week": {"iso_week": iso_week, "start": start_day, "end": end_day},
        "mau_window": {"start": mau_start, "end": mau_end},
        "active_external_spaces": active_spaces,
        "verified_queries": {
            "total": total_vq,
            "median_per_active_external_space": median_vq,
        },
        "mau": len(actors),
        "definitions": dict(_definitions),
    }
