# -*- coding: utf-8 -*-
from __future__ import annotations

__all__ = ["QueryPlan", "recall", "search", "decide"]


def __getattr__(name: str):
    if name in __all__:
        from . import query
        return getattr(query, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
