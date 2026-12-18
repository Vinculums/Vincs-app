# -*- coding: utf-8 -*-
from __future__ import annotations

import os


def state_dir() -> str:
    explicit = os.environ.get("VINC_SELFHOST_STATE")
    if explicit:
        root = explicit
    elif os.environ.get("VINC_MCP_STATE_SNAPSHOT"):
        root = os.path.dirname(os.environ["VINC_MCP_STATE_SNAPSHOT"])
    else:
        from .hub_state import resolve_state_dir
        root = resolve_state_dir()
    os.makedirs(root, exist_ok=True)
    return root
