from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import uuid
from typing import Any, Mapping

from . import edverify, hubhttp

URL_ENV = "VINC_ACCOUNT_INTERNAL_URL"
SEED_ENV = "VINC_MCP_ED25519_SEED"
DEFAULT_URL = "http://127.0.0.1:8080"
HEADER = "X-Vinc-Assertion"
LIFETIME = 120


def account_url() -> str:
    return (os.environ.get(URL_ENV) or DEFAULT_URL).rstrip("/")


def hub_seed() -> bytes | None:
    from . import selfhost
    if selfhost.enabled():
        return None
    raw = os.environ.get(SEED_ENV)
    if not raw:
        return None
    try:
        return edverify.load_seed(raw)
    except Exception:
        return None


def body_hash(raw: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode("ascii")


def encode(payload: Any, *, allow_nan: bool = True) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=allow_nan).encode("utf-8")


def sign(seed: bytes, typ: str, raw: bytes, *, sub: str | None = None) -> str:
    now = int(time.time())
    claims = {"iss": "mcp", "aud": "account", "typ": typ, "iat": now, "exp": now + LIFETIME,
              "jti": uuid.uuid4().hex, "bh": body_hash(raw)}
    if sub is not None:
        claims["sub"] = sub
    return edverify.sign_assertion(seed, claims)


def post(seed: bytes, path: str, typ: str, raw: bytes, *, timeout: float,
         sub: str | None = None) -> hubhttp.Response:
    return hubhttp.request(account_url() + path, data=raw, timeout=timeout,
                           headers={HEADER: sign(seed, typ, raw, sub=sub)})


def connect_request(seed: bytes, req: str, meta: Mapping[str, str], ttl: int) -> str:
    now = int(time.time())
    return edverify.sign_assertion(seed, {
        "typ": "cra", "iss": "mcp", "aud": "account", "req": req,
        "client_id": meta["client_id"], "client_name": meta["client_name"],
        "redirect_uri": meta["redirect_uri"], "iat": now, "exp": now + ttl})
