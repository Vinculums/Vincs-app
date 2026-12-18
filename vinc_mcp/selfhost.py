# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re

from store.envflag import truthy

FLAG = "VINC_SELF_HOSTED"
DEFAULT_OWNER = "tenant:local"

NO_SPACES = ("teams and communities are not available on a self-hosted hub: it holds one "
             "personal graph. Drop the space argument.")

_OWNER = re.compile(r"^(?:tenant:local|user:[A-Za-z0-9._-]{1,64})$")


def enabled() -> bool:
    return truthy(os.environ.get(FLAG))


def owner() -> str:
    value = (os.environ.get("VINC_OWNER") or DEFAULT_OWNER).strip()
    if not _OWNER.fullmatch(value):
        raise ValueError(f"VINC_OWNER must be tenant:local or user:<id>, got {value!r}")
    return value


def public_url() -> str | None:
    raw = (os.environ.get("VINC_PUBLIC_URL") or "").strip().rstrip("/")
    return raw if raw.startswith(("https://", "http://")) else None


def check() -> None:
    if enabled():
        owner()
