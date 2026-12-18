# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from store import httpbody

MAX_BODY = 4 * 1024 * 1024


class BodyRefused(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def read_json_body(headers, rfile, limit: int = MAX_BODY) -> dict:
    if headers.get("Transfer-Encoding"):
        try:
            raw = httpbody.read_body(headers, rfile, limit)
        except httpbody.BodyTooLarge:
            raise BodyRefused("too_large") from None
        except httpbody.BadContentLength:
            raise BodyRefused("bad_length") from None
        return _json_object(raw) if raw else {}
    try:
        length = int(headers.get("Content-Length") or 0)
    except ValueError:
        raise BodyRefused("bad_length") from None
    if length > limit:
        raise BodyRefused("too_large")
    if length < 0:
        raise BodyRefused("bad_length")
    if length == 0:
        return {}
    raw = httpbody.read_body(headers, rfile, limit)
    return _json_object(raw)


def _json_object(raw: bytes) -> dict:
    try:
        body = json.loads(raw)
    except ValueError:
        raise BodyRefused("not_object") from None
    if not isinstance(body, dict):
        raise BodyRefused("not_object")
    return body
