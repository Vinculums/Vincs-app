# -*- coding: utf-8 -*-
from __future__ import annotations

import json

__all__ = ["BadContentLength", "BodyTooLarge", "content_length", "read_body", "parse_json"]


class BodyTooLarge(ValueError):
    def __init__(self, length: int, limit: int):
        super().__init__(f"request body {length} bytes exceeds the {limit} byte limit")
        self.length = length
        self.limit = limit


class BadContentLength(ValueError):
    def __init__(self):
        super().__init__("invalid Content-Length")


def content_length(headers) -> int:
    raw = headers.get("Content-Length")
    if not raw:
        return 0
    try:
        n = int(raw)
    except ValueError:
        raise BadContentLength() from None
    if n < 0:
        raise BadContentLength()
    return n


def read_body(headers, rfile, limit: int) -> bytes:
    if _chunked(headers):
        return _read_chunked(rfile, limit)
    n = content_length(headers)
    if n == 0:
        return b""
    if n > limit:
        raise BodyTooLarge(n, limit)
    return rfile.read(n)


_HEX = frozenset(b"0123456789abcdefABCDEF")
_MAX_SIZE_DIGITS = 16
_MAX_TRAILERS = 64


def _transfer_encoding(headers) -> str:
    get_all = getattr(headers, "get_all", None)
    values = get_all("Transfer-Encoding") if get_all else [headers.get("Transfer-Encoding")]
    return ",".join(v for v in (values or []) if v)


def _chunked(headers) -> bool:
    te = _transfer_encoding(headers)
    if not te:
        return False
    codings = [c.strip().lower() for c in te.split(",") if c.strip()]
    if codings != ["chunked"] or headers.get("Content-Length") is not None:
        raise BadContentLength()
    return True


def _read_chunked(rfile, limit: int) -> bytes:
    out = bytearray()
    while True:
        line = rfile.readline(_MAX_SIZE_DIGITS + 1024)
        if not line.endswith(b"\n"):
            raise BadContentLength()
        size_txt = line.split(b";", 1)[0].strip()
        if not size_txt or len(size_txt) > _MAX_SIZE_DIGITS or any(c not in _HEX for c in size_txt):
            raise BadContentLength()
        size = int(size_txt, 16)
        if size == 0:
            break
        if len(out) + size > limit:
            raise BodyTooLarge(len(out) + size, limit)
        chunk = rfile.read(size)
        if len(chunk) != size or rfile.read(2) != b"\r\n":
            raise BadContentLength()
        out += chunk
    for _ in range(_MAX_TRAILERS):
        line = rfile.readline(8192)
        if line in (b"\r\n", b"\n"):
            return bytes(out)
        if not line.endswith(b"\n"):
            raise BadContentLength()
    raise BadContentLength()


def parse_json(raw: bytes):
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))
