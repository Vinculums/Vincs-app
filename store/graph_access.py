# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import json
import math
import sys
from contextlib import contextmanager


class Wire:
    LOG_PREFIX = "[graph-owner-access]"
    HEADER = "Server-Timing"
    WAIT = "write_wait"
    RUN = "write_run"
    MAX_MS = 86_400_000.0
    MAX_OP = 64


class Access:
    __slots__ = ("op", "status", "wait_ms", "run_ms")

    def __init__(self) -> None:
        self.op: str | None = None
        self.status: int | None = None
        self.wait_ms: float | None = None
        self.run_ms: float | None = None


_current: contextvars.ContextVar[Access | None] = contextvars.ContextVar(
    "vinc_graph_access", default=None)


@contextmanager
def capture():
    access = Access()
    token = _current.set(access)
    try:
        yield access
    finally:
        _current.reset(token)


def note_op(op) -> None:
    access = _current.get()
    if access is not None and isinstance(op, str) and op:
        access.op = op[:Wire.MAX_OP]


def _valid(ms) -> bool:
    return isinstance(ms, (int, float)) and not isinstance(ms, bool) and math.isfinite(ms) \
        and 0 <= ms <= Wire.MAX_MS


def note_job(wait_ms: float, run_ms: float) -> None:
    access = _current.get()
    if access is None or not (_valid(wait_ms) and _valid(run_ms)):
        return
    access.wait_ms = (access.wait_ms or 0.0) + wait_ms
    access.run_ms = (access.run_ms or 0.0) + run_ms


def header() -> str:
    access = _current.get()
    if access is None or access.wait_ms is None or access.run_ms is None:
        return ""
    return f"{Wire.WAIT};dur={access.wait_ms:.1f}, {Wire.RUN};dur={access.run_ms:.1f}"


def parse(value) -> tuple[float, float] | None:
    if not isinstance(value, str):
        return None
    found: dict[str, float] = {}
    for item in value[:8192].split(",")[:32]:
        name, separator, duration = item.strip().partition(";dur=")
        if not separator or name not in (Wire.WAIT, Wire.RUN):
            continue
        try:
            ms = float(duration)
        except ValueError:
            continue
        if _valid(ms):
            found[name] = ms
    return (found[Wire.WAIT], found[Wire.RUN]) if Wire.WAIT in found and Wire.RUN in found else None


def note_response(status, headers) -> None:
    access = _current.get()
    if access is None:
        return
    if isinstance(status, int) and not isinstance(status, bool):
        access.status = status
    try:
        timing = parse(headers.get(Wire.HEADER, "")) if headers is not None else None
    except Exception:                                          # noqa: BLE001
        timing = None
    if timing is not None:
        access.wait_ms, access.run_ms = timing


def line(access: Access, total_ms: float) -> str:
    def ms(value):
        return None if value is None else round(value, 1)

    return Wire.LOG_PREFIX + " " + json.dumps(
        {"op": access.op, "status": access.status if access.status is not None else 200,
         "wait_ms": ms(access.wait_ms), "run_ms": ms(access.run_ms),
         "total_ms": round(total_ms, 1)},
        ensure_ascii=False, separators=(",", ":"))


def emit(access: Access, total_ms: float) -> None:
    try:
        sys.stdout.write(line(access, total_ms) + "\n")
        sys.stdout.flush()
    except Exception:                                          # noqa: BLE001
        pass
