# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
import urllib.parse
from collections import deque
from http.cookies import CookieError, SimpleCookie

from store.atomicjson import write_json_0600
from store.envflag import truthy

from . import selfhost
from .selfhost_state import state_dir

def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "surrogatepass"), b.encode("utf-8", "surrogatepass"))


SCRYPT_N, SCRYPT_R, SCRYPT_P, DKLEN = 2 ** 15, 8, 1, 32
_MAXMEM = 64 * 1024 * 1024
HASH_ENV = "VINC_LOCAL_PASSWORD_HASH"
HASH_FILE = "local-password"


def hash_password(password: str, *, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> str:
    if not password:
        raise ValueError("the password is empty")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM,
                        dklen=DKLEN)
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")   # noqa: E731
    return f"scrypt${n}${r}${p}${enc(salt)}${enc(dk)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        kind, n, r, p, salt, want = encoded.strip().split("$")
        if kind != "scrypt":
            return False
        dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))   # noqa: E731
        want_b = dec(want)
        got = hashlib.scrypt(password.encode("utf-8"), salt=dec(salt), n=int(n), r=int(r),
                             p=int(p), maxmem=_MAXMEM, dklen=len(want_b))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want_b)


def password_hash() -> str | None:
    value = (os.environ.get(HASH_ENV) or "").strip()
    if value:
        return value
    try:
        with open(os.path.join(state_dir(), HASH_FILE), encoding="utf-8") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


FAIL_PER_ADDR, FAIL_TOTAL, FAIL_WINDOW_S = 5, 20, 60.0

KDF_SLOTS, KDF_WAIT_S = 2, 2.0
_KDF = threading.BoundedSemaphore(KDF_SLOTS)


class FailureLimit:
    def __init__(self, per_key: int = FAIL_PER_ADDR, total: int = FAIL_TOTAL,
                 window_s: float = FAIL_WINDOW_S):
        self.per_key, self.total, self.window_s = per_key, total, window_s
        self._by_key: dict[str, deque] = {}
        self._all: deque = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque, now: float) -> None:
        while q and now - q[0] >= self.window_s:
            q.popleft()

    def wait(self, key: str, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._by_key.get(key, deque())
            self._trim(q, now)
            self._trim(self._all, now)
            waits = []
            if len(q) >= self.per_key:
                waits.append(self.window_s - (now - q[0]))
            if len(self._all) >= self.total:
                waits.append(self.window_s - (now - self._all[0]))
            return max(waits) if waits else 0.0

    def refund(self, key: str) -> None:
        with self._lock:
            q = self._by_key.get(key)
            if q:
                t = q.pop()
                try:
                    self._all.remove(t)
                except ValueError:
                    pass

    def fail(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._by_key.setdefault(key, deque()).append(now)
            self._all.append(now)
            if len(self._by_key) > 10_000:
                for k in [k for k, q in self._by_key.items() if not q or now - q[-1] >= self.window_s]:
                    self._by_key.pop(k, None)


IDLE_S, ABSOLUTE_S = 30 * 24 * 3600, 90 * 24 * 3600
_TOUCH_S = 3600
SESSIONS_FILE = "selfhost-sessions.json"


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii", "replace")).hexdigest()


class SessionStore:
    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        write_json_0600(self.path, data)

    def create(self, now: float | None = None, *, user: str | None = None) -> tuple[str, str]:
        now = time.time() if now is None else now
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self._lock:
            data = {k: v for k, v in self._load().items() if self._alive(v, now)}
            data[_digest(token)] = {"created": now, "seen": now, "csrf": csrf, "user": user}
            self._save(data)
        return token, csrf

    @staticmethod
    def _alive(rec: dict, now: float) -> bool:
        try:
            return (now - float(rec["seen"]) < IDLE_S) and (now - float(rec["created"]) < ABSOLUTE_S)
        except (KeyError, TypeError, ValueError):
            return False

    def get(self, token: str | None, now: float | None = None) -> dict | None:
        if not token:
            return None
        now = time.time() if now is None else now
        key = _digest(token)
        with self._lock:
            data = self._load()
            rec = data.get(key)
            if not isinstance(rec, dict) or not self._alive(rec, now):
                if key in data:
                    data.pop(key)
                    self._save(data)
                return None
            if now - float(rec["seen"]) >= _TOUCH_S:
                rec["seen"] = now
                self._save(data)
            return dict(rec)

    def delete(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            data = self._load()
            if data.pop(_digest(token), None) is not None:
                self._save(data)


_LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "::1")


def _host(handler) -> str:
    return (handler.headers.get("Host") or "").strip().lower()


def _hostname(host: str) -> str:
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def is_https(handler) -> bool:
    if not truthy(os.environ.get("VINC_TRUST_PROXY")):
        return False
    return (handler.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https"


def transport(handler) -> str | None:
    if is_https(handler):
        return "https"
    if _hostname(_host(handler)) in _LOCAL_HOSTS:
        return "localhost"
    return None


def cookie_names(kind: str) -> tuple[str, str]:
    return ("__Host-session", "__Host-csrf") if kind == "https" else ("vinc-session", "vinc-csrf")


def _cookies(handler) -> dict[str, str]:
    jar = SimpleCookie()
    try:
        jar.load(handler.headers.get("Cookie") or "")
    except CookieError:
        return {}
    return {k: m.value for k, m in jar.items()}


def _origin_ok(handler, kind: str) -> bool:
    origin = handler.headers.get("Origin")
    want = f"{'https' if kind == 'https' else 'http'}://{_host(handler)}"
    if origin:
        return _same(origin.strip().lower().rstrip("/"), want)
    return (handler.headers.get("Sec-Fetch-Site") or "").lower() == "same-origin"


def _send(handler, code: int, body: bytes, ctype: str, *, headers: dict | None = None,
          cookies: list[str] | None = None) -> None:
    handler.send_response(code)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "same-origin")
    for k, v in (headers or {}).items():
        handler.send_header(k, v)
    for c in cookies or ():
        handler.send_header("Set-Cookie", c)
    handler.end_headers()
    handler.wfile.write(body)


def _json(handler, code: int, obj, **kw) -> None:
    _send(handler, code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
          "application/json", **kw)


def _set_cookies(kind: str, token: str, csrf: str, max_age: int = IDLE_S) -> list[str]:
    sess, cs = cookie_names(kind)
    secure = "; Secure" if kind == "https" else ""
    tail = f"; Path=/; SameSite=Lax; Max-Age={max_age}{secure}"
    return [f"{sess}={token}{tail}; HttpOnly", f"{cs}={csrf}{tail}"]


def _clear_cookies(kind: str) -> list[str]:
    return _set_cookies(kind, "", "", max_age=0)


_LOGIN_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"


def _login_page(handler, *, message: str = "", code: int = 200) -> None:
    note = f'<p class="note">{html.escape(message)}</p>' if message else ""
    form = ("" if message.startswith("Sign-in needs HTTPS") else
            '<form method="post" action="/login"><label for="user">Name (leave empty if you are the only one)</label>'
            '<input id="user" name="username" autocomplete="username">'
            '<label for="pw">Password</label>'
            '<input id="pw" name="password" type="password" autocomplete="current-password" '
            'required autofocus><button type="submit">Sign in</button></form>')
    page = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Sign in to Vinc</title><style>"
            "body{font:16px/1.5 system-ui,sans-serif;margin:0;display:grid;place-items:center;"
            "min-height:100vh;background:#f7f7f5;color:#1d1d1b}"
            "main{width:min(20rem,calc(100% - 2rem))}h1{font-size:1.25rem}"
            "label{display:block;margin:.75rem 0 .25rem}input{width:100%;box-sizing:border-box;"
            "padding:.5rem;font:inherit}button{margin-top:1rem;padding:.5rem 1rem;font:inherit}"
            ".note{color:#a12b2b}@media(prefers-color-scheme:dark){body{background:#1b1b1a;"
            "color:#eee}}</style></head><body><main><h1>Sign in to Vinc</h1>"
            f"{note}{form}</main></body></html>")
    _send(handler, code, page.encode("utf-8"), "text/html; charset=utf-8",
          headers={"Content-Security-Policy": _LOGIN_CSP, "X-Frame-Options": "DENY"})


_PATHS = ("/login", "/logout", "/api/me", "/api/teams", "/api/selfhost/seats")


def _owns(path: str) -> bool:
    return path in _PATHS or path == "/api/graph" or path.startswith("/api/graph/")


def _web_ops() -> dict[tuple[str, str], str]:
    from .proxy_ops import _PROXY_OPS
    return {(m, p): op for op, (m, p) in _PROXY_OPS.items()
            if p and not op.startswith("community-")}


class _State:
    def __init__(self):
        self.sessions = SessionStore(os.path.join(state_dir(), SESSIONS_FILE))
        self.failures = FailureLimit()

    @classmethod
    def of(cls, app) -> "_State":
        return app.selfhost_state(cls)


_DUMMY_HASH = "scrypt$32768$8$1$AAAAAAAAAAAAAAAAAAAAAA$" + "A" * 43


def _person(rec: dict) -> dict | None:
    from . import selfhost_seats, selfhost_users
    name = rec.get("user")
    people = selfhost_users.users()
    if not people:
        return None if name else {"username": selfhost_users.legacy_name(), "can_write": True}
    if not name:
        return None
    hit = selfhost_users.find(str(name))
    if hit is None:
        return None
    allowed = selfhost_seats.entitlement()["users_allowed"]
    return {"username": hit[1]["username"], "can_write": hit[0] < allowed}


def handle(handler, method: str) -> bool:
    if not selfhost.enabled():
        return False
    url = urllib.parse.urlparse(handler.path)
    if not _owns(url.path):
        return False
    st = _State.of(handler.app)
    kind = transport(handler)
    if url.path == "/login":
        return _login(handler, method, st, kind) or True
    if kind is None:
        _json(handler, 403, {"error": "https_required",
                             "note": "This hub accepts plain HTTP only on localhost."})
        return True
    sess_name, csrf_name = cookie_names(kind)
    jar = _cookies(handler)
    token = jar.get(sess_name)
    rec = st.sessions.get(token)
    query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
    if url.path == "/api/me" and method == "GET" and rec is None and query.get("optional") == "1":
        _json(handler, 200, {"user": None})
        return True
    person = _person(rec) if rec is not None else None
    if person is None:
        _json(handler, 401, {"error": "unauthorized"})
        return True
    if method not in ("GET", "HEAD"):
        header = handler.headers.get("X-CSRF-Token") or ""
        cookie = jar.get(csrf_name) or ""
        if not _origin_ok(handler, kind):
            _json(handler, 403, {"error": "origin_mismatch"})
            return True
        if not (header and _same(header, cookie) and _same(header, rec.get("csrf") or "")):
            _json(handler, 403, {"error": "csrf"})
            return True
    if url.path == "/logout":
        if method != "POST":
            _json(handler, 405, {"error": "method_not_allowed"})
            return True
        st.sessions.delete(token)
        _json(handler, 200, {"ok": True}, cookies=_clear_cookies(kind))
        return True
    if url.path == "/api/me" and method == "GET":
        name = person["username"]
        _json(handler, 200, {"self_hosted": True, "user": {
            "email": None, "username": name, "name": name, "plan": "self_hosted",
            "teams": [], "self_hosted": True, "owner": selfhost.owner(),
            "can_write": person["can_write"]}})
        return True
    if url.path == "/api/selfhost/seats" and method == "GET":
        from . import selfhost_seats, selfhost_users
        ent = selfhost_seats.entitlement()
        rows = selfhost_users.users()
        _json(handler, 200, {k: ent[k] for k in (
            "linked", "state", "seats", "features", "last_check", "last_attempt", "last_error",
            "expires_at", "revoked")} | {"users_allowed": ent["users_allowed"],
                                         "users_used": max(1, len(rows))})
        return True
    if url.path == "/api/teams" and method == "GET":
        _json(handler, 200, [])
        return True
    if url.path.startswith("/api/graph"):
        if method != "GET" and not person["can_write"] and not url.path.endswith("/touch"):
            _json(handler, 403, {"error": "seat_read_only",
                                 "note": "This hub has fewer seats than people. You can read and "
                                         "export; ask the owner to add seats to write."})
            return True
        return _graph(handler, method, url.path[len("/api/graph"):] or "/", query) or True
    _json(handler, 404, {"error": f"no such route: {method} {url.path}"})
    return True


def _login(handler, method: str, st: _State, kind: str | None) -> None:
    wants_json = "application/json" in (handler.headers.get("Accept") or "") \
        or (handler.headers.get("Content-Type") or "").startswith("application/json")
    if kind is None:
        msg = "Sign-in needs HTTPS. Open this hub through its https:// address, or on localhost."
        if method == "GET" and not wants_json:
            return _login_page(handler, message=msg, code=403)
        return _json(handler, 403, {"error": "https_required", "note": msg})
    if method == "GET":
        return _login_page(handler, message="Wrong password." if "error=1" in handler.path else "")
    if method != "POST":
        return _json(handler, 405, {"error": "method_not_allowed"})
    if not _origin_ok(handler, kind):
        return _json(handler, 403, {"error": "origin_mismatch"})
    addr = str((handler.client_address or ("",))[0])
    wait = st.failures.wait(addr)
    if wait > 0:
        return _json(handler, 429, {"error": "too_many_attempts"},
                     headers={"Retry-After": str(int(wait) + 1)})
    body = handler._body()
    password = str(body.get("password") or "")
    from . import selfhost_users
    people = selfhost_users.users()
    user = None
    if people:
        wanted = str(body.get("username") or "").strip()
        hit = selfhost_users.find(wanted) if wanted else (
            (0, people[0]) if len(people) == 1 else None)
        encoded = hit[1]["hash"] if hit else _DUMMY_HASH
        user = hit[1]["username"] if hit else None
    else:
        encoded = password_hash()
    if encoded is None:
        return _json(handler, 503, {"error": "no_password_set",
                                    "note": f"Set {HASH_ENV} (vinc selfhost hash-password)."})
    st.failures.fail(addr)
    if not _KDF.acquire(timeout=KDF_WAIT_S):
        return _json(handler, 429, {"error": "too_many_attempts"}, headers={"Retry-After": "1"})
    try:
        ok = bool(password) and verify_password(password, encoded)
    finally:
        _KDF.release()
    if people and user is None:
        ok = False
    if ok:
        st.failures.refund(addr)
    else:
        if wants_json:
            return _json(handler, 401, {"error": "wrong_password"})
        return _send(handler, 303, b"", "text/plain", headers={"Location": "/login?error=1"})
    token, csrf = st.sessions.create(user=user)
    cookies = _set_cookies(kind, token, csrf)
    if wants_json:
        return _json(handler, 200, {"ok": True}, cookies=cookies)
    return _send(handler, 303, b"", "text/plain", headers={"Location": "/app/"}, cookies=cookies)


def _graph(handler, method: str, sub: str, query: dict) -> None:
    from . import selfhost as sh
    if query.get("team"):
        return _json(handler, 404, {"error": "space_not_found", "note": sh.NO_SPACES})
    if sub == "/spaces" and method == "GET":
        return _json(handler, 200, {"teams": [], "communities": []})
    query = {k: v for k, v in query.items() if k not in ("owner", "team")}
    if sub.startswith("/jobs/") and method == "GET":
        op, args = "job", {"id": sub[len("/jobs/"):]}
    else:
        op = _web_ops().get((method, sub))
        if op is None:
            return _json(handler, 404, {"error": f"no such route: {method} /api/graph{sub}"})
        args = query if method == "GET" else handler._body()
    try:
        out = handler.app.proxy_op(op, args, sh.owner(), actor=sh.owner(), ratify_origin="local_owner")
    except ValueError as e:
        return _json(handler, 400, {"error": str(e)})
    except Exception as e:   # noqa: BLE001 — 사이드카 도달 불가는 502 로 답한다
        return _json(handler, 502, {"error": f"sidecar unreachable: {type(e).__name__}"})
    return _json(handler, 200, out)
