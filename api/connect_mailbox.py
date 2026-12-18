# -*- coding: utf-8 -*-
from __future__ import annotations

import secrets
import threading
import time


class ConnectMailbox:
    TTL = 600.0

    def __init__(self, *, origins):
        self._entries: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._origins = origins

    def start(self):
        state = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._entries = {s: v for s, v in self._entries.items()
                             if v["expires"] > now and "key" not in v}
            self._entries[state] = {"expires": now + self.TTL}
        return 200, {"state": state, "expires_in": int(self.TTL)}

    def callback(self, body, origin):
        if origin and origin not in self._origins():
            return 403, {"error": "origin not allowed"}
        state = (body.get("state") or "").strip()
        key = (body.get("key") or "").strip()
        email = (body.get("email") or "").strip()
        username = (body.get("username") or "").strip()
        mcp_key = (body.get("mcp_key") or "").strip()
        if not (mcp_key.startswith(("vinc_sk_", "vinc_ro_")) and len(mcp_key) <= 200):
            mcp_key = ""
        if not state or not key.startswith("vinc_sk_") or len(key) > 200:
            return 400, {"error": "invalid payload"}
        now = time.monotonic()
        with self._lock:
            ent = self._entries.get(state)
            if not ent or ent["expires"] <= now or "key" in ent:
                return 400, {"error": "unknown, used or expired state"}
            ent["key"] = key
            ent["email"] = email[:200]
            ent["username"] = username[:20]
            ent["mcp_key"] = mcp_key
        return 200, {"status": "ok"}

    def status(self, state):
        now = time.monotonic()
        with self._lock:
            ent = self._entries.get(state)
            if not ent or ent["expires"] <= now:
                self._entries.pop(state, None)
                return 200, {"status": "expired"}
            if "key" not in ent:
                return 200, {"status": "pending"}
            self._entries.pop(state, None)
            return 200, {"status": "delivered", "key": ent["key"],
                         "email": ent.get("email", ""), "username": ent.get("username", ""),
                         "mcp_key": ent.get("mcp_key", "")}
