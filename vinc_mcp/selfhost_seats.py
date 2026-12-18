# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import random
import threading
import time

from store.atomicjson import write_json_0600

from . import edverify, hubhttp, selfhost
from .selfhost_state import state_dir

BUILTIN_PUBLIC_KEY = ""
PUBLIC_KEY_ENV = "VINC_SEAT_PUBLIC_KEY"
ACCOUNT_ENV = "VINC_ACCOUNT_URL"
DEFAULT_ACCOUNT = "https://vincs.io"

INSTANCE_FILE = "selfhost-instance.json"
SEATS_FILE = "selfhost-seats.json"

CHECK_EVERY_S = 24 * 3600
JITTER_S = 1800
RETRY_FIRST_S, RETRY_MAX_S = 300, 6 * 3600
GRACE_AFTER_S = 2 * CHECK_EVERY_S
FREE_USERS = 1


def _read(name: str) -> dict:
    try:
        with open(os.path.join(state_dir(), name), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, data: dict) -> None:
    write_json_0600(os.path.join(state_dir(), name), data)


def _remove(name: str) -> None:
    try:
        os.remove(os.path.join(state_dir(), name))
    except OSError:
        pass


def account_url() -> str:
    return (os.environ.get(ACCOUNT_ENV) or DEFAULT_ACCOUNT).rstrip("/")


def public_key() -> bytes | None:
    raw = (os.environ.get(PUBLIC_KEY_ENV) or BUILTIN_PUBLIC_KEY).strip()
    if not raw:
        return None
    try:
        return edverify.load_public(raw)
    except Exception:   # noqa: BLE001 — 모양이 틀린 키는 없는 키와 같다(늘 무료)
        return None


def instance() -> dict | None:
    rec = _read(INSTANCE_FILE)
    if rec.get("instance_id") and str(rec.get("instance_key") or "").startswith("vsh_"):
        return rec
    return None


def verify(token: str, instance_id: str, now: float | None = None) -> dict | None:
    key = public_key()
    if key is None or not token:
        return None
    payload = edverify.verify_assertion(key, token, now=now)
    if not payload or payload.get("exp") is None:
        return None
    if (payload.get("typ"), payload.get("iss"), payload.get("aud")) != ("selfhost-seats", "account", "selfhost"):
        return None
    if payload.get("sub") != instance_id:
        return None
    users = payload.get("users")
    if not isinstance(users, int) or users < FREE_USERS:
        return None
    return payload


def entitlement(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    inst = instance()
    rec = _read(SEATS_FILE)
    out = {"linked": inst is not None, "state": "free", "users_allowed": FREE_USERS,
           "seats": 0, "features": [], "last_check": rec.get("checked_at"),
           "last_attempt": rec.get("attempted_at"), "last_error": rec.get("error"),
           "expires_at": None, "revoked": bool(rec.get("revoked"))}
    if inst is None or rec.get("revoked"):
        return out
    payload = verify(str(rec.get("token") or ""), inst["instance_id"], now=now)
    if payload is None:
        return out
    checked = float(rec.get("checked_at") or 0)
    out.update(state="grace" if now - checked > GRACE_AFTER_S else "paid",
               users_allowed=int(payload["users"]), seats=int(payload.get("seats") or 0),
               features=[f for f in payload.get("features") or [] if isinstance(f, str)],
               expires_at=payload["exp"])
    return out


def _post(url: str, body: dict | None = None, *, bearer: str | None = None,
          timeout: float = 20.0) -> tuple[int, dict]:
    data = json.dumps(body or {}).encode("utf-8")
    try:
        resp = hubhttp.request(url, token=bearer, data=data, timeout=timeout,
                               headers={"User-Agent": "vinc-selfhost-hub"})
        return resp.status, json.loads(resp.text or "{}")
    except hubhttp.HubHTTPError as e:
        if e.status is None or 300 <= e.status < 400:
            raise
        try:
            return e.status, json.loads(e.body or "{}")
        except ValueError:
            return e.status, {}


def check_once(now: float | None = None) -> str:
    inst = instance()
    if inst is None:
        return "not_linked"
    now = time.time() if now is None else now
    rec = _read(SEATS_FILE)
    rec["attempted_at"] = now
    try:
        code, body = _post(account_url() + "/api/selfhost/check", bearer=inst["instance_key"])
    except Exception as exc:   # noqa: BLE001 — 끊긴 연결은 유예로 버틴다
        rec["error"] = f"unreachable: {type(exc).__name__}"
        _write(SEATS_FILE, rec)
        return "unreachable"
    if code == 401 and ((body.get("error") or {}).get("reason") == "revoked"):
        _write(SEATS_FILE, {"revoked": True, "attempted_at": now, "error": "revoked"})
        return "revoked"
    if code != 200:
        rec["error"] = f"http_{code}"
        _write(SEATS_FILE, rec)
        return "rejected"
    token = str(body.get("token") or "")
    if verify(token, inst["instance_id"], now=now) is None:
        rec["error"] = "bad_token"
        _write(SEATS_FILE, rec)
        return "bad_token"
    _write(SEATS_FILE, {"token": token, "checked_at": now, "attempted_at": now, "error": None})
    return "ok"


class Checker(threading.Thread):
    def __init__(self, *, clock=time.time, sleep=None):
        super().__init__(name="selfhost-seat-check", daemon=True)
        self._clock = clock
        self._halt = threading.Event()
        self._sleep = sleep or (lambda s: self._halt.wait(s))
        self.outcomes: list[str] = []

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        retry = RETRY_FIRST_S
        while not self._halt.is_set():
            try:
                outcome = check_once(self._clock())
            except Exception:   # noqa: BLE001 — 스레드가 죽으면 자격이 영영 안 바뀐다
                outcome = "error"
            self.outcomes.append(outcome)
            if outcome in ("ok", "revoked", "not_linked"):
                retry = RETRY_FIRST_S
                wait = CHECK_EVERY_S + random.uniform(-JITTER_S, JITTER_S)
            else:
                wait, retry = retry, min(retry * 2, RETRY_MAX_S)
            if outcome in ("revoked", "not_linked"):
                return
            self._sleep(wait)


def start_checker() -> Checker | None:
    if not selfhost.enabled() or instance() is None:
        return None
    ch = Checker()
    ch.start()
    return ch


def link(name: str | None = None, *, say=print, sleep=time.sleep) -> int:
    base = account_url()
    code, start = _post(base + "/api/selfhost/link/start", {"name": name} if name else {})
    if code != 200 or not start.get("device_code"):
        say(f"could not start linking ({code}): {(start.get('error') or {}).get('message') or start}")
        return 1
    say(f"Open {start.get('verification_uri_complete') or start.get('verification_uri')} "
        f"and approve the code {start.get('user_code')}.")
    interval = max(1, int(start.get("interval") or 5))
    deadline = time.monotonic() + int(start.get("expires_in") or 600)
    while time.monotonic() < deadline:
        sleep(interval)
        code, poll = _post(base + "/api/selfhost/link/poll", {"device_code": start["device_code"]})
        status = poll.get("status")
        if status == "slow_down":
            interval += 5
            continue
        if status == "pending":
            continue
        if status == "approved" and poll.get("instance_id") and \
                str(poll.get("instance_key") or "").startswith("vsh_"):
            _write(INSTANCE_FILE, {"instance_id": poll["instance_id"],
                                   "instance_key": poll["instance_key"], "name": name,
                                   "linked_at": time.time()})
            _remove(SEATS_FILE)
            say(f"Linked as {poll['instance_id']}.")
            outcome = check_once()
            say(f"First seat check: {outcome}.")
            return 0
        say(f"linking {status or 'failed'}.")
        return 1
    say("linking expired.")
    return 1


def unlink(*, say=print) -> int:
    _remove(INSTANCE_FILE)
    _remove(SEATS_FILE)
    say("Unlinked. This hub is back to one person.")
    return 0
