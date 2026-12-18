# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time
import urllib.parse

from . import __version__, netguard
from .hub_state import REFRESH_REUSE_GRACE_S, Store

CODE_TTL = 300
TOKEN_TTL = 3600
CONNECT_TTL = 600
SCOPES = ["offline_access"]
_CIMD_DEADLINE = 10.0
_CIMD_TIMEOUT = 5
_CIMD_MAX_BYTES = 64 * 1024
_CIMD_UA = f"Vinc-MCP/{__version__} (+https://vincs.io)"


def _check_cimd_url(url: str) -> None:
    if not isinstance(url, str) or not url.startswith("https://"):
        raise ValueError("CIMD client_id must be an https URL")
    parts = urllib.parse.urlsplit(url)
    if parts.path in ("", "/") or parts.fragment or "@" in parts.netloc:
        raise ValueError("CIMD client_id must be an https URL with a path, "
                         "and no fragment or user info")


class CimdError(ValueError):
    MESSAGES = {"unreachable": "client metadata document is not reachable",
                "not_allowed": "client metadata URL is not allowed",
                "invalid": "client metadata document is not valid"}

    def __init__(self, kind: str, reason: str = ""):
        super().__init__(self.MESSAGES[kind] + (f": {reason}" if reason else ""))
        self.kind = kind


_cimd_resolve = socket.getaddrinfo
_cimd_connect = netguard.tls_connect

_DIRECT = "the client metadata fetch connects directly and does not use HTTPS_PROXY"


def _refuse(kind: str, why: str, parts, port) -> CimdError:
    sys.stdout.write("[oauth] client metadata fetch refused: %s (scheme=%s host=%r port=%s)\n"
                     % (why, parts.scheme, parts.hostname or "", port))
    return CimdError(kind)


def _resolve_before(host: str, port: int, deadline: float) -> list[str]:
    box: dict = {}

    def run():
        try:
            box["ips"] = netguard.public_ips(host, port, _cimd_resolve)
        except BaseException as e:
            box["err"] = e

    t = threading.Thread(target=run, name="cimd-resolve", daemon=True)
    t.start()
    t.join(max(0.0, deadline - time.monotonic()))
    if t.is_alive():
        raise TimeoutError("name resolution did not finish in time")
    if "err" in box:
        raise box["err"]
    return box["ips"]


def _cimd_get(url: str) -> bytes:
    deadline = time.monotonic() + _CIMD_DEADLINE
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    try:
        port = parts.port or 443
    except ValueError:
        raise _refuse("not_allowed", "port is not a number", parts, "?") from None
    if _ip_literal(host) and not netguard.public_address(host):
        raise _refuse("not_allowed", "address is not public", parts, port)
    try:
        ips = _resolve_before(host, port, deadline)
    except netguard.Unresolved:
        raise _refuse("unreachable", "name did not resolve", parts, port) from None
    except netguard.NotPublic:
        raise _refuse("unreachable", "name resolves to a non-public address", parts, port) from None
    except TimeoutError:
        raise _refuse("unreachable", "name resolution passed the deadline", parts, port) from None
    target = (parts.path or "/") + (("?" + parts.query) if parts.query else "")
    sock = None
    for ip in ips:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            sock = _cimd_connect(ip, port, host, min(_CIMD_TIMEOUT, left))
            break
        except (OSError, ValueError):
            continue
    if sock is None:
        raise _refuse("unreachable", "connection or TLS failed; " + _DIRECT, parts, port)
    expired = threading.Event()

    def cut():
        expired.set()
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass

    watchdog = threading.Timer(max(0.0, deadline - time.monotonic()), cut)
    watchdog.daemon = True
    watchdog.start()
    sock.settimeout(min(_CIMD_TIMEOUT, max(0.001, deadline - time.monotonic())))
    conn = http.client.HTTPSConnection(host, port, timeout=_CIMD_TIMEOUT)
    conn.sock = sock
    try:
        conn.request("GET", target, headers={"Accept": "application/json",
                                             "User-Agent": _CIMD_UA})
        resp = conn.getresponse()
        if 300 <= resp.status < 400:
            raise _refuse("not_allowed", "answered with a redirect", parts, port)
        if not 200 <= resp.status < 300:
            raise _refuse("unreachable", "answered with status %d" % resp.status, parts, port)
        raw = resp.read(_CIMD_MAX_BYTES + 1)
    except CimdError:
        raise
    except (OSError, ValueError, http.client.HTTPException) as e:
        why = "passed the deadline" if expired.is_set() else "transfer failed: " + type(e).__name__
        raise _refuse("unreachable", why + "; " + _DIRECT, parts, port) from None
    finally:
        watchdog.cancel()
        conn.close()
    if expired.is_set():
        raise _refuse("unreachable", "passed the deadline; " + _DIRECT, parts, port)
    return raw


def _ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


def fetch_cimd(url: str) -> dict:
    _check_cimd_url(url)
    raw = _cimd_get(url)
    if len(raw) > _CIMD_MAX_BYTES:
        raise CimdError("invalid", "document too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise CimdError("invalid", "document is not JSON") from None
    if not isinstance(doc, dict):
        raise CimdError("invalid", "document must be an object")
    uris = doc.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
        raise CimdError("invalid", "redirect_uris (non-empty list) is required")
    return doc


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _redirect_registered(redirect: str, registered: list[str]) -> bool:
    if redirect in registered:
        return True
    r = urllib.parse.urlsplit(redirect)
    if r.scheme != "http" or r.hostname not in _LOOPBACK_HOSTS:
        return False
    key = (r.scheme, r.hostname, r.path, r.query, r.fragment)
    return any((g.scheme, g.hostname, g.path, g.query, g.fragment) == key
               for g in map(urllib.parse.urlsplit, registered))


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class OAuthGate:
    def __init__(self, issuer: str, admin_key: str | None,
                 token_ttl: int = TOKEN_TTL, *, store: Store | None = None,
                 cimd_fetch=None):
        self.issuer = issuer.rstrip("/")
        self.admin_key = admin_key or None
        self.token_ttl = token_ttl
        self.store = store if store is not None else Store(":memory:")
        self._cimd_fetch = cimd_fetch or fetch_cimd

    def resource_metadata(self, resource_path: str = "/mcp") -> dict:
        path = resource_path if resource_path.startswith("/") else "/" + resource_path
        return {"resource": self.issuer + path,
                "authorization_servers": [self.issuer],
                "scopes_supported": SCOPES}

    def as_metadata(self) -> dict:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.issuer + "/authorize",
            "token_endpoint": self.issuer + "/token",
            "registration_endpoint": self.issuer + "/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "scopes_supported": SCOPES,
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        }

    def register(self, body: dict, *, rebind: bool = False) -> dict:
        uris = body.get("redirect_uris") or []
        if not isinstance(uris, list) or not all(isinstance(u, str) for u in uris) or not uris:
            raise ValueError("redirect_uris (non-empty list) is required")
        given = body.get("client_id")
        client_id = given if rebind and isinstance(given, str) and given else secrets.token_urlsafe(16)
        self.store.add_client(client_id, uris, body.get("client_name") or "")
        return {"client_id": client_id, "redirect_uris": uris,
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"]}

    def _client_of(self, client_id: str) -> dict | None:
        rec = self.store.get_client(client_id)
        if rec is not None:
            return rec
        if client_id.startswith("https://"):
            _check_cimd_url(client_id)
            doc = self._cimd_fetch(client_id)
            if doc.get("client_id") != client_id:
                raise ValueError("CIMD document client_id does not match its URL")
            return {"redirect_uris": list(doc["redirect_uris"]),
                    "name": doc.get("client_name") or ""}
        return None

    def _validate_authorize(self, params: dict) -> tuple[str, str, str, dict]:
        client_id = params.get("client_id") or ""
        client = self._client_of(client_id)
        if client is None:
            raise ValueError("unknown client_id")
        redirect = params.get("redirect_uri") or ""
        if not _redirect_registered(redirect, client["redirect_uris"]):
            raise ValueError("redirect_uri not registered")
        if params.get("response_type") != "code":
            raise ValueError("response_type must be 'code'")
        challenge = params.get("code_challenge") or ""
        if not challenge or params.get("code_challenge_method") != "S256":
            raise ValueError("PKCE S256 code_challenge is required")
        return client_id, redirect, challenge, client

    @staticmethod
    def _resource_of(params: dict) -> str:
        return (params.get("resource") or "").strip()

    def authorize(self, params: dict) -> str:
        if self.admin_key is None:
            raise PermissionError("authorization disabled: no admin key configured")
        if params.get("key") != self.admin_key:
            raise PermissionError("wrong or missing admin key")
        client_id, redirect, challenge, _ = self._validate_authorize(params)
        code = secrets.token_urlsafe(24)
        self.store.add_code(code, client_id, redirect, challenge,
                            owner=None, plan=None, exp=time.time() + CODE_TTL,
                            resource=self._resource_of(params))
        return self._redirect_with(redirect, {"code": code}, params.get("state"))

    def begin_connect(self, params: dict) -> tuple[str, dict]:
        client_id, redirect, challenge, client = self._validate_authorize(params)
        req_id = secrets.token_urlsafe(18)
        self.store.add_connect_request(req_id, client_id, redirect, challenge,
                                       params.get("state"), exp=time.time() + CONNECT_TTL,
                                       resource=self._resource_of(params))
        return req_id, {"client_id": client_id, "client_name": client.get("name", ""),
                        "redirect_uri": redirect}

    def complete_connect(self, req_id: str, owner: str, plan: str) -> str:
        rec = self.store.consume_connect_request(req_id)
        if rec is None:
            raise ValueError("connect request not found, expired, or already used")
        code = secrets.token_urlsafe(24)
        self.store.add_code(code, rec["client_id"], rec["redirect_uri"], rec["challenge"],
                            owner=owner, plan=plan, exp=time.time() + CODE_TTL,
                            resource=rec.get("resource") or "")
        self.store.set_owner_plan(owner, plan)
        return self._redirect_with(rec["redirect_uri"], {"code": code}, rec.get("state"))

    def _redirect_with(self, redirect: str, qs: dict, state: str | None) -> str:
        if state:
            qs = {**qs, "state": state}
        qs = {**qs, "iss": self.issuer}
        sep = "&" if "?" in redirect else "?"
        return redirect + sep + urllib.parse.urlencode(qs)

    def token(self, form: dict) -> dict:
        grant = form.get("grant_type")
        if grant == "authorization_code":
            rec = self.store.pop_code(form.get("code") or "")
            if rec is None or rec["exp"] < time.time():
                raise ValueError("invalid or expired code")
            if form.get("client_id") != rec["client_id"]:
                raise ValueError("client_id mismatch")
            if form.get("redirect_uri") != rec["redirect_uri"]:
                raise ValueError("redirect_uri mismatch")
            if _s256(form.get("code_verifier") or "") != rec["challenge"]:
                raise ValueError("PKCE verification failed")
            resource = self._bound_resource(form, rec)
            return self._issue(rec["client_id"], rec.get("owner"), rec.get("plan"),
                               resource=resource)
        if grant == "refresh_token":
            return self._refresh(form)
        raise ValueError(f"unsupported grant_type: {grant}")

    def _refresh(self, form: dict) -> dict:
        presented = form.get("refresh_token") or ""
        rec = self.store.get_refresh(presented)
        if rec is None:
            raise ValueError("invalid refresh_token")
        resource = self._bound_resource(form, rec)
        now = time.time()
        out = self.store.rotate_refresh(presented, access=secrets.token_urlsafe(32),
                                        refresh=secrets.token_urlsafe(32),
                                        exp=now + self.token_ttl, resource=resource, now=now)
        if out is None:
            raise ValueError("invalid refresh_token")
        if out["replayed"]:
            sys.stdout.write("[oauth] refresh token reused within %ds: answered with the "
                             "pair it was rotated to\n" % REFRESH_REUSE_GRACE_S)
        return self._token_body(out["access_token"], out["refresh_token"],
                                max(1, int(out["exp"] - now)), out["resource"])

    def _bound_resource(self, form: dict, rec: dict) -> str:
        requested = self._resource_of(form)
        stored = (rec.get("resource") or "").strip()
        if requested and stored and requested != stored:
            raise ValueError("resource mismatch")
        return stored or requested

    def _issue(self, client_id: str, owner: str | None = None,
               plan: str | None = None, resource: str = "") -> dict:
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        self.store.add_token(access, client_id, owner, plan, time.time() + self.token_ttl,
                             resource=resource)
        self.store.add_refresh(refresh, client_id, owner, plan, resource=resource)
        return self._token_body(access, refresh, self.token_ttl, resource)

    @staticmethod
    def _token_body(access: str, refresh: str, expires_in: int, resource: str) -> dict:
        out = {"access_token": access, "token_type": "Bearer",
               "expires_in": expires_in, "refresh_token": refresh}
        if resource:
            out["resource"] = resource
        return out

    def verify(self, token: str) -> bool:
        return self.store.get_token(token) is not None

    def resolve(self, token: str) -> dict | None:
        return self.store.get_token(token)
