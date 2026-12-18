# -*- coding: utf-8 -*-
from __future__ import annotations

import re

from . import community

UUID = (r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
UUID_RE = re.compile(r"\A" + UUID + r"\Z")


def valid_space(value: str) -> bool:
    return bool(UUID_RE.fullmatch(value)) or community.is_space(value)
