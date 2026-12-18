# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import math
import os
import pathlib
import shutil
import sqlite3
import threading
import time

from .owner_tag import TAG_LEN, owner_tag

_SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
  client_id     TEXT PRIMARY KEY,
  redirect_uris TEXT NOT NULL,          -- JSON array
  name          TEXT NOT NULL DEFAULT '',
  created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS codes (
  code         TEXT PRIMARY KEY,
  client_id    TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  challenge    TEXT NOT NULL,
  owner        TEXT,
  plan         TEXT,
  exp          REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
  token     TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  owner     TEXT,
  plan      TEXT,
  exp       REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS refresh (
  token     TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  owner     TEXT,
  plan      TEXT
);
CREATE TABLE IF NOT EXISTS connect_requests (
  req_id       TEXT PRIMARY KEY,
  client_id    TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  challenge    TEXT NOT NULL,
  state        TEXT,
  exp          REAL NOT NULL,
  consumed     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage (
  owner        TEXT PRIMARY KEY,
  count        INTEGER NOT NULL DEFAULT 0,
  window_start REAL NOT NULL DEFAULT 0,
  locked_until REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS owner_plan (
  owner      TEXT PRIMARY KEY,
  plan       TEXT NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS first_success (
  owner_tag TEXT PRIMARY KEY,
  at        REAL NOT NULL,
  elapsed_s INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS weekly_activity (
  day              TEXT NOT NULL,
  actor_tag        TEXT NOT NULL,
  space_tag        TEXT NOT NULL,
  requests         INTEGER NOT NULL DEFAULT 0,
  verified_queries INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, actor_tag, space_tag)
);
"""


def resolve_state_dir(create: bool = True) -> str:
    explicit = os.environ.get("VINC_MCP_STATE_DIR")
    root = pathlib.Path(explicit) if explicit else (pathlib.Path.home() / ".vinc" / "mcp")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return str(root)


def resolve_snapshot_path() -> str | None:
    p = (os.environ.get("VINC_MCP_STATE_SNAPSHOT") or "").strip()
    return p or None


_JOURNAL_MODES = ("DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF")
_DEFAULT_JOURNAL = "DELETE"


MAX_CLIENTS = max(1, int(os.environ.get("VINC_MCP_MAX_CLIENTS") or 500))

REFRESH_REUSE_GRACE_S = 60


_activity_retention_days = 90
_activity_snapshot_interval_s = 60.0


def resolve_journal_mode() -> str:
    want = (os.environ.get("VINC_MCP_SQLITE_JOURNAL") or "").strip().upper()
    return want if want in _JOURNAL_MODES else _DEFAULT_JOURNAL


class Store:
    def __init__(self, path: str | None = None, *, snapshot: str | None = None):
        if path is None:
            path = os.path.join(resolve_state_dir(), "oauth.db")
        self.path = path
        self.snapshot_path = snapshot if snapshot is not None else resolve_snapshot_path()
        self.restore_state = "off" if not self.snapshot_path else "pending"
        self.snapshot_state = "off" if not self.snapshot_path else "pending"
        self.snapshot_error = ""
        self._activity_dirty = False
        self._activity_snapshot_at = 0.0
        self._activity_pruned_day = ""
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
        self._restore_snapshot()
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            row = self._db.execute(
                f"PRAGMA journal_mode={resolve_journal_mode()}").fetchone()
            self.journal_mode = (row[0] if row else "").lower()
            self._db.execute("PRAGMA busy_timeout=3000")
            self._db.executescript(_SCHEMA)
            for table in ("codes", "tokens", "refresh", "connect_requests"):
                self._ensure_column(table, "resource", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("refresh", "rotated_at", "REAL NOT NULL DEFAULT 0")
            self._ensure_column("refresh", "next_access", "TEXT NOT NULL DEFAULT ''")
            self._ensure_column("refresh", "next_refresh", "TEXT NOT NULL DEFAULT ''")
            self._db.commit()
        self._save_snapshot()

    def _ensure_column(self, table: str, column: str, decl: str) -> None:
        cols = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
        if column not in cols:
            self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    def _restore_snapshot(self) -> None:
        snap = self.snapshot_path
        if not snap:
            return
        try:
            if os.path.exists(self.path) and os.path.getsize(self.path) > 0:
                self.restore_state = "working-copy-kept"
                return
            if not os.path.exists(snap) or os.path.getsize(snap) == 0:
                self.restore_state = "no-snapshot"
                return
            shutil.copyfile(snap, self.path)
            self.restore_state = "restored"
        except Exception as exc:                     # noqa: BLE001 — fail-soft 가 요점
            self.restore_state = "restore-failed"
            self.snapshot_error = f"{type(exc).__name__}: {exc}"

    def _save_snapshot(self) -> None:
        snap = self.snapshot_path
        if not snap:
            return
        tmp = f"{snap}.tmp"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(snap)) or ".", exist_ok=True)
            shutil.copyfile(self.path, tmp)
            try:
                os.replace(tmp, snap)
            except OSError:
                shutil.copyfile(tmp, snap)
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            self.snapshot_state = "ok"
            self.snapshot_error = ""
        except Exception as exc:                     # noqa: BLE001
            self.snapshot_state = "save-failed"
            self.snapshot_error = f"{type(exc).__name__}: {exc}"
            try:
                os.remove(tmp)
            except OSError:
                pass

    def health(self) -> dict:
        return {"path": self.path, "journal_mode": getattr(self, "journal_mode", ""),
                "snapshot": self.snapshot_path or "", "snapshot_state": self.snapshot_state,
                "restore_state": self.restore_state,
                **({"snapshot_error": self.snapshot_error} if self.snapshot_error else {})}

    def close(self) -> None:
        with self._lock:
            if self._activity_dirty:
                self._activity_dirty = False
                self._save_snapshot()
            self._db.close()

    def add_client(self, client_id: str, redirect_uris: list[str], name: str,
                   now: float | None = None) -> None:
        t = time.time() if now is None else now
        with self._lock:
            self._purge_expired_locked(t)
            self._db.execute(
                "INSERT OR REPLACE INTO clients(client_id,redirect_uris,name,created_at) "
                "VALUES(?,?,?,?)",
                (client_id, json.dumps(redirect_uris), name or "", t))
            self._prune_clients_locked()
            self._db.commit()
            self._save_snapshot()

    def get_client(self, client_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT redirect_uris,name FROM clients WHERE client_id=?", (client_id,)).fetchone()
        if row is None:
            return None
        return {"redirect_uris": json.loads(row["redirect_uris"]), "name": row["name"]}

    def add_code(self, code: str, client_id: str, redirect_uri: str, challenge: str,
                 owner: str | None, plan: str | None, exp: float,
                 resource: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO codes(code,client_id,redirect_uri,challenge,owner,plan,exp,resource) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (code, client_id, redirect_uri, challenge, owner, plan, exp, resource or ""))
            self._db.commit()
            self._save_snapshot()

    def pop_code(self, code: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT client_id,redirect_uri,challenge,owner,plan,exp,resource "
                "FROM codes WHERE code=?",
                (code,)).fetchone()
            if row is None:
                return None
            self._db.execute("DELETE FROM codes WHERE code=?", (code,))
            self._db.commit()
            self._save_snapshot()
        return dict(row)

    def add_token(self, token: str, client_id: str, owner: str | None,
                  plan: str | None, exp: float, now: float | None = None,
                  resource: str = "") -> None:
        with self._lock:
            self._purge_expired_locked(time.time() if now is None else now)
            self._db.execute(
                "INSERT OR REPLACE INTO tokens(token,client_id,owner,plan,exp,resource) "
                "VALUES(?,?,?,?,?,?)",
                (token, client_id, owner, plan, exp, resource or ""))
            self._db.commit()
            self._save_snapshot()

    def get_token(self, token: str, now: float | None = None) -> dict | None:
        t = time.time() if now is None else now
        with self._lock:
            row = self._db.execute(
                "SELECT client_id,owner,plan,exp,resource FROM tokens WHERE token=?",
                (token,)).fetchone()
            if row is None:
                return None
            if row["exp"] < t:
                self._db.execute("DELETE FROM tokens WHERE token=?", (token,))
                self._db.commit()
                return None
            return dict(row)

    def add_refresh(self, token: str, client_id: str, owner: str | None,
                    plan: str | None, resource: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO refresh(token,client_id,owner,plan,resource) "
                "VALUES(?,?,?,?,?)",
                (token, client_id, owner, plan, resource or ""))
            self._db.commit()
            self._save_snapshot()

    def get_refresh(self, token: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT client_id,owner,plan,resource FROM refresh WHERE token=?",
                (token,)).fetchone()
        return dict(row) if row else None

    def rotate_refresh(self, token: str, *, access: str, refresh: str, exp: float,
                       resource: str = "", grace: float = REFRESH_REUSE_GRACE_S,
                       now: float | None = None) -> dict | None:
        t = time.time() if now is None else now
        with self._lock:
            row = self._db.execute(
                "SELECT client_id,owner,plan,resource,rotated_at,next_access,next_refresh "
                "FROM refresh WHERE token=?", (token,)).fetchone()
            if row is None:
                return None
            ident = {"client_id": row["client_id"], "owner": row["owner"], "plan": row["plan"]}
            if row["rotated_at"]:
                if t - row["rotated_at"] > grace:
                    return None
                succ = self._db.execute(
                    "SELECT rotated_at FROM refresh WHERE token=?",
                    (row["next_refresh"],)).fetchone()
                acc = self._db.execute(
                    "SELECT exp,resource FROM tokens WHERE token=?",
                    (row["next_access"],)).fetchone()
                if succ is None or succ["rotated_at"] or acc is None or acc["exp"] < t:
                    return None
                return {**ident, "resource": acc["resource"] or "",
                        "access_token": row["next_access"],
                        "refresh_token": row["next_refresh"],
                        "exp": acc["exp"], "replayed": True}
            bound = resource or row["resource"] or ""
            try:
                self._purge_expired_locked(t)
                self._db.execute(
                    "INSERT INTO tokens(token,client_id,owner,plan,exp,resource) "
                    "VALUES(?,?,?,?,?,?)",
                    (access, row["client_id"], row["owner"], row["plan"], exp, bound))
                self._db.execute(
                    "INSERT INTO refresh(token,client_id,owner,plan,resource) "
                    "VALUES(?,?,?,?,?)",
                    (refresh, row["client_id"], row["owner"], row["plan"], bound))
                self._db.execute(
                    "UPDATE refresh SET rotated_at=?, next_access=?, next_refresh=? "
                    "WHERE token=?", (t, access, refresh, token))
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
            self._save_snapshot()
        return {**ident, "resource": bound, "access_token": access,
                "refresh_token": refresh, "exp": exp, "replayed": False}

    def add_connect_request(self, req_id: str, client_id: str, redirect_uri: str,
                            challenge: str, state: str | None, exp: float,
                            resource: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO connect_requests"
                "(req_id,client_id,redirect_uri,challenge,state,exp,resource) "
                "VALUES(?,?,?,?,?,?,?)",
                (req_id, client_id, redirect_uri, challenge, state, exp, resource or ""))
            self._db.commit()
            self._save_snapshot()

    def consume_connect_request(self, req_id: str, now: float | None = None) -> dict | None:
        t = time.time() if now is None else now
        with self._lock:
            row = self._db.execute(
                "SELECT client_id,redirect_uri,challenge,state,exp,consumed,resource "
                "FROM connect_requests WHERE req_id=?", (req_id,)).fetchone()
            if row is None or row["consumed"] or row["exp"] < t:
                return None
            self._db.execute(
                "UPDATE connect_requests SET consumed=1 WHERE req_id=?", (req_id,))
            self._db.commit()
            self._save_snapshot()
        return dict(row)

    def set_owner_plan(self, owner: str, plan: str, now: float | None = None) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO owner_plan(owner,plan,updated_at) VALUES(?,?,?)",
                (owner, plan, time.time() if now is None else now))
            self._db.commit()
            self._save_snapshot()

    def get_owner_plan_age(self, owner: str,
                           now: float | None = None) -> tuple[str | None, float | None]:
        with self._lock:
            row = self._db.execute(
                "SELECT plan, updated_at FROM owner_plan WHERE owner=?", (owner,)).fetchone()
        if not row:
            return None, None
        age = (time.time() if now is None else now) - float(row["updated_at"])
        return row["plan"], max(0.0, age)

    def quota_check(self, owner: str, *, limit: int, window_s: float, lock_s: float,
                    aligned: bool = False, now: float | None = None) -> dict:
        t = time.time() if now is None else now
        with self._lock:
            row = self._db.execute(
                "SELECT count,window_start,locked_until FROM usage WHERE owner=?",
                (owner,)).fetchone()
            count = row["count"] if row else 0
            window_start = row["window_start"] if row else 0.0
            locked_until = row["locked_until"] if row else 0.0

            if locked_until and t < locked_until:
                return {"allowed": False, "reason": "locked", "limit": limit,
                        "count": count, "retry_after_s": int(math.ceil(locked_until - t)),
                        "locked_until": locked_until}

            window_expired = (t - window_start) >= window_s
            lock_expired = bool(locked_until) and t >= locked_until
            if window_expired or lock_expired:
                start = math.floor(t / window_s) * window_s if aligned else t
                count, window_start, locked_until = 0, start, 0.0

            if count >= limit and lock_s <= 0:
                return {"allowed": False, "reason": "exceeded", "limit": limit,
                        "count": count,
                        "retry_after_s": int(math.ceil(window_start + window_s - t)),
                        "locked_until": None, "resets_at": window_start + window_s}

            if count >= limit:
                locked_until = t + lock_s
                self._db.execute(
                    "INSERT OR REPLACE INTO usage(owner,count,window_start,locked_until) "
                    "VALUES(?,?,?,?)", (owner, count, window_start, locked_until))
                self._db.commit()
                return {"allowed": False, "reason": "exceeded", "limit": limit,
                        "count": count, "retry_after_s": int(math.ceil(lock_s)),
                        "locked_until": locked_until}

            count += 1
            self._db.execute(
                "INSERT OR REPLACE INTO usage(owner,count,window_start,locked_until) "
                "VALUES(?,?,?,?)", (owner, count, window_start, locked_until))
            self._db.commit()
            return {"allowed": True, "limit": limit, "count": count,
                    "remaining": max(0, limit - count), "resets_at": window_start + window_s}

    def quota_snapshot(self, owner: str, *, limit: int, window_s: float,
                       aligned: bool = False, now: float | None = None) -> dict:
        t = time.time() if now is None else now
        with self._lock:
            row = self._db.execute(
                "SELECT count,window_start,locked_until FROM usage WHERE owner=?",
                (owner,)).fetchone()
            count = int(row["count"]) if row else 0
            start = float(row["window_start"]) if row else 0.0
            until = float(row["locked_until"]) if row else 0.0
        locked = bool(until) and t < until
        expired = not row or (t - start) >= window_s or (bool(until) and t >= until)
        if expired and not locked:
            count, start, until = 0, None, None
        if locked:
            resets_at = until
        elif start is not None:
            resets_at = start + window_s
        else:
            resets_at = (math.floor(t / window_s) + 1) * window_s if aligned else None
        return {"count": count, "remaining": 0 if locked else max(0, limit - count),
                "window_start": start, "locked_until": until if locked else None,
                "resets_at": resets_at}

    def usage_rows(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT owner,count,window_start,locked_until FROM usage").fetchall()
        return [dict(r) for r in rows]

    def purge_owner(self, owner: str) -> dict:
        if not owner or not isinstance(owner, str):
            raise ValueError("purge_owner: owner must not be empty")
        with self._lock:
            out: dict[str, int] = {}
            for table in ("tokens", "refresh", "codes", "usage", "owner_plan"):
                out[table] = self._db.execute(
                    f"DELETE FROM {table} WHERE owner=?", (owner,)).rowcount
            tag = owner_tag(owner)
            norm_tag = owner_tag(owner.strip().lower())
            out["first_success"] = self._db.execute(
                "DELETE FROM first_success WHERE owner_tag=?", (tag,)).rowcount
            tags = (tag, norm_tag) if norm_tag and norm_tag != tag else (tag,)
            marks = ",".join("?" for _ in tags)
            out["weekly_activity"] = self._db.execute(
                f"DELETE FROM weekly_activity WHERE space_tag IN ({marks}) OR actor_tag IN ({marks})",
                tags + tags).rowcount
            self._db.commit()
            self._save_snapshot()
            if self.snapshot_state == "ok" or not self.snapshot_path:
                self._activity_dirty = False
        return out

    def record_activity(self, space_tag: str, actor_tag: str | None, *,
                        verified_query: bool = False, now: float | None = None) -> None:
        if not isinstance(space_tag, str) or len(space_tag) != TAG_LEN:
            raise ValueError("record_activity: space_tag must be the 12 character owner tag")
        atag = actor_tag if actor_tag is not None else space_tag
        if not isinstance(atag, str) or len(atag) != TAG_LEN:
            raise ValueError("record_activity: actor_tag must be the 12 character owner tag")
        t = time.time() if now is None else now
        day = time.strftime("%Y-%m-%d", time.gmtime(t))
        vq = 1 if verified_query else 0
        with self._lock:
            self._db.execute(
                "INSERT INTO weekly_activity(day, actor_tag, space_tag, requests, verified_queries) "
                "VALUES(?, ?, ?, 1, ?) "
                "ON CONFLICT(day, actor_tag, space_tag) DO UPDATE SET "
                "requests = requests + 1, verified_queries = verified_queries + excluded.verified_queries",
                (day, atag, space_tag, vq))
            if self._activity_pruned_day != day:
                cutoff = (datetime.date.fromisoformat(day)
                          - datetime.timedelta(days=_activity_retention_days)).isoformat()
                self._db.execute("DELETE FROM weekly_activity WHERE day < ?", (cutoff,))
                self._activity_pruned_day = day
            self._db.commit()
            self._activity_dirty = True
            if self.snapshot_path and (t - self._activity_snapshot_at) >= _activity_snapshot_interval_s:
                self._activity_snapshot_at = t
                self._save_snapshot()
                if self.snapshot_state == "ok":
                    self._activity_dirty = False

    def weekly_activity_rows(self, start_day: str, end_day: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT day, actor_tag, space_tag, requests, verified_queries "
                "FROM weekly_activity WHERE day >= ? AND day <= ?",
                (start_day, end_day)).fetchall()
        return [dict(r) for r in rows]

    def record_first_success(self, tag: str, elapsed_s: int, now: float | None = None) -> bool:
        if not isinstance(tag, str) or len(tag) != TAG_LEN:
            raise ValueError("record_first_success: tag must be the 12 character owner tag")
        t = time.time() if now is None else now
        with self._lock:
            inserted = self._db.execute(
                "INSERT OR IGNORE INTO first_success(owner_tag,at,elapsed_s) VALUES(?,?,?)",
                (tag, t, int(elapsed_s))).rowcount == 1
            self._db.commit()
            if inserted:
                self._save_snapshot()
        return inserted

    def first_success_rows(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT owner_tag,at,elapsed_s FROM first_success ORDER BY at").fetchall()
        return [dict(r) for r in rows]

    def _purge_expired_locked(self, t: float) -> int:
        n = self._db.execute("DELETE FROM codes WHERE exp<?", (t,)).rowcount
        n += self._db.execute("DELETE FROM tokens WHERE exp<?", (t,)).rowcount
        n += self._db.execute(
            "DELETE FROM connect_requests WHERE exp<? OR consumed=1", (t,)).rowcount
        n += self._db.execute(
            "DELETE FROM refresh WHERE rotated_at>0 AND rotated_at<?",
            (t - REFRESH_REUSE_GRACE_S,)).rowcount
        return n

    def _prune_clients_locked(self) -> int:
        total = self._db.execute("SELECT count(*) FROM clients").fetchone()[0]
        excess = int(total) - MAX_CLIENTS
        if excess <= 0:
            return 0
        return self._db.execute(
            "DELETE FROM clients WHERE client_id IN ("
            "  SELECT client_id FROM clients"
            "   WHERE client_id NOT IN (SELECT client_id FROM tokens)"
            "     AND client_id NOT IN (SELECT client_id FROM refresh)"
            "     AND client_id NOT IN (SELECT client_id FROM codes)"
            "     AND client_id NOT IN (SELECT client_id FROM connect_requests)"
            "   ORDER BY created_at ASC LIMIT ?)", (excess,)).rowcount

    def purge_expired(self, now: float | None = None) -> int:
        t = time.time() if now is None else now
        with self._lock:
            n = self._purge_expired_locked(t)
            self._db.commit()
            self._save_snapshot()
        return n
