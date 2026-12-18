# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import sys
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import pkns  # noqa: E402


_PK = r"(concept_id|record_id|episode_id|decision_id|bridge_id|entity_id)"
_PK_LIT = re.compile(_PK + r"\s*(:|=)\s*'([^']*)'")
_PK_PARAM = re.compile(_PK + r"\s*(?::|=)\s*\$(\w+)")


def _seed(runner, cypher: str, *, owner: str = "u", **params):
    bound: dict[str, str] = {}

    def _sub(m):
        name = f"_pk{len(bound)}"
        bound[name] = pkns.key(owner, m.group(3))
        return f"{m.group(1)}{m.group(2)} ${name}"

    out = _PK_LIT.sub(_sub, cypher)
    for m in _PK_PARAM.finditer(out):
        key = m.group(2)
        if key in params and isinstance(params[key], str):
            params[key] = pkns.key(owner, params[key])
    return runner(out, **params, **bound)
