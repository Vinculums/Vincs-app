# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib

TAG_LEN = 12


def owner_tag(owner: str | None) -> str | None:
    if not owner:
        return None
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:TAG_LEN]
