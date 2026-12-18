# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

CHUNK = 1024 * 1024
_surrogate = re.compile(r"[\ud800-\udfff]")


def _escape_surrogates(text: str) -> str:
    return _surrogate.sub(lambda m: f"\\u{ord(m.group(0)):04x}", text)


def canonical_json(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return _escape_surrogates(raw) if _surrogate.search(raw) else raw


def digest(value) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def canonical_json_ascii_v1(value) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def digest_ascii_v1(value) -> str:
    return hashlib.sha256(canonical_json_ascii_v1(value).encode()).hexdigest()


def file_sha256_size(path, chunk: int = CHUNK) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(chunk), b""):
            size += len(block)
            h.update(block)
    return h.hexdigest(), size


def file_sha256(path, chunk: int = CHUNK) -> str:
    return file_sha256_size(path, chunk)[0]
