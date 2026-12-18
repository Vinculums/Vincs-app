# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from store import failure_codes


def serialize_result(value) -> str:
    role = isinstance(value, dict) and (value.get("kind") == "role" or
        isinstance(value.get("role"), dict) and value["role"].get("kind") == "role")
    return json.dumps(value, ensure_ascii=False, **({"separators": (",", ":")} if role else {}))


def public_result(result):
    if isinstance(result, dict) and failure_codes.KEY in result:
        return {key: value for key, value in result.items() if key != failure_codes.KEY}
    return result
