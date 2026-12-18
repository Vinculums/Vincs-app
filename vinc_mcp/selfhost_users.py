# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
import threading
import time

from store.atomicjson import write_json_0600

from .selfhost_state import state_dir

USERS_FILE = "selfhost-users.json"
_NAME = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_lock = threading.Lock()


def _path() -> str:
    return os.path.join(state_dir(), USERS_FILE)


def _load() -> list[dict]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    rows = data.get("users") if isinstance(data, dict) else None
    return [r for r in rows or [] if isinstance(r, dict) and r.get("username") and r.get("hash")]


def _save(rows: list[dict]) -> None:
    write_json_0600(_path(), {"users": rows})


def legacy_name() -> str:
    return (os.environ.get("VINC_LOCAL_USER_NAME") or "local").strip() or "local"


def users() -> list[dict]:
    return sorted(_load(), key=lambda r: float(r.get("created") or 0))


def find(username: str) -> tuple[int, dict] | None:
    want = username.strip().lower()
    for rank, row in enumerate(users()):
        if row["username"].lower() == want:
            return rank, row
    return None


class UserError(ValueError):
    pass


def add(username: str, password: str, *, allowed: int) -> dict:
    from .selfhost_web import hash_password, password_hash
    name = username.strip()
    if not _NAME.fullmatch(name):
        raise UserError("a username is 1 to 64 letters, digits or . _ @ -")
    with _lock:
        rows = users()
        if not rows:
            legacy = password_hash()
            if legacy and name.lower() != legacy_name().lower():
                rows.append({"username": legacy_name(), "hash": legacy, "created": time.time() - 1})
        if any(r["username"].lower() == name.lower() for r in rows):
            raise UserError(f"{name} already exists")
        if len(rows) + 1 > allowed:
            raise UserError(f"this hub has {allowed} seat(s) for people and {len(rows)} in use: "
                            "buy more on your vincs.io account, then run `vinc selfhost link`")
        row = {"username": name, "hash": hash_password(password), "created": time.time()}
        rows.append(row)
        _save(rows)
    return {"username": name, "created": row["created"]}


def remove(username: str) -> bool:
    with _lock:
        rows = users()
        keep = [r for r in rows if r["username"].lower() != username.strip().lower()]
        if len(keep) == len(rows):
            return False
        _save(keep)
        return True


def listing(allowed: int) -> list[dict]:
    return [{"username": r["username"], "created": r.get("created"), "can_write": rank < allowed}
            for rank, r in enumerate(users())]
