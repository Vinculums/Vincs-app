# -*- coding: utf-8 -*-
from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager

_current: contextvars.ContextVar[dict[str, float] | None] = contextvars.ContextVar(
    "vinc_step_timing", default=None)


@contextmanager
def capture():
    steps: dict[str, float] = {}
    token = _current.set(steps)
    try:
        yield steps
    finally:
        _current.reset(token)


@contextmanager
def step(name: str):
    steps = _current.get()
    if steps is None:
        yield
        return
    started = time.perf_counter()
    try:
        yield
    finally:
        steps[name] = steps.get(name, 0.0) + (time.perf_counter() - started) * 1000.0
