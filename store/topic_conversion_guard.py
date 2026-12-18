# -*- coding: utf-8 -*-
from __future__ import annotations

import os

FLAG = "_topic_conversion_guard"
TERMINALS = "_topic_conversion_terminals"
ENV = "VINC_TOPIC_CONVERSION"


def enabled_by_env() -> bool:
    return os.environ.get(ENV) == "1"


def guard_active(store) -> bool:
    return bool(getattr(store, FLAG, False))


def activate(store) -> None:
    setattr(store, FLAG, True)


def terminals(store) -> set:
    return getattr(store, TERMINALS, set())


def add_terminal(store, journal_json: str) -> None:
    if not hasattr(store, TERMINALS):
        setattr(store, TERMINALS, set())
    getattr(store, TERMINALS).add(journal_json)
