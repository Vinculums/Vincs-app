# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Callable

from . import edverify

MAX_AGE_S = 120


def verify(public: bytes, assertion: str, raw: bytes | None, typs: tuple[str, ...], *,
           refusal: str, once: Callable[[dict], bool] | None) -> dict:
    payload = edverify.verify_assertion(public, assertion or "", max_age=MAX_AGE_S)
    if not payload or payload.get("typ") not in typs \
            or payload.get("iss") != "account" or payload.get("aud") != "mcp":
        raise PermissionError(refusal)
    if not body_matches(payload, raw):
        raise PermissionError("request body does not match the signed digest")
    if once is not None and not once(payload):
        raise PermissionError("this approval was already used")
    return payload


def body_matches(payload: dict, raw: bytes | None) -> bool:
    want = payload.get("bh")
    if not isinstance(want, str) or not want:
        return False
    got = base64.urlsafe_b64encode(
        hashlib.sha256(raw or b"").digest()).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(got, want)


def claim_jti(seen: dict, payload: dict) -> bool:
    jti = payload.get("jti")
    if not isinstance(jti, str) or not jti:
        return False
    now = time.time()
    for k, exp in [(k, e) for k, e in seen.items() if e <= now]:
        seen.pop(k, None)
    if jti in seen:
        return False
    seen[jti] = now + 180
    return True
