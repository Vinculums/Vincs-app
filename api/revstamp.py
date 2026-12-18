# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import time

from store import write_batch

from . import node_schema
from .syncmerge import _norm

TRACKED: dict[str, tuple[str, ...]] = node_schema.tracked_fields_table()


def tracked_fields(label: str) -> tuple[str, ...]:
    return TRACKED.get(label, ())


class _SessionRunner:

    def __init__(self, session):
        self._s = session

    def run(self, cypher: str, params: dict | None = None) -> list[dict]:
        return list(self._s.run(cypher, **(params or {})))


def session_runner(session) -> _SessionRunner:
    return _SessionRunner(session)


def meta_get(store, key: str, default: str = "0") -> str:
    batch = write_batch.current(store)
    if batch is not None and key in batch.meta:
        v = batch.meta[key]
        return default if v in (None, "") else v
    rows = store.run("MATCH (m:_SyncMeta) WHERE m.key = $k RETURN m.value AS v", {"k": key})
    v = rows[0].get("v") if rows else None
    if batch is not None:
        batch.meta[key] = "" if v is None else str(v)
    return default if v in (None, "") else str(v)


def meta_set(store, key: str, value) -> None:
    batch = write_batch.current(store)
    if batch is not None:
        batch.meta[key] = str(value)
        batch.dirty.add(key)
        return
    store.run("MERGE (m:_SyncMeta {key: $k}) SET m.value = $v", {"k": key, "v": str(value)})


_meta_get = meta_get
_meta_set = meta_set


MAX_SKEW_MS = 5 * 60 * 1000

RESET_AHEAD_MS = 24 * 60 * 60 * 1000

TRUSTED_AHEAD_MS = 3 * 366 * 24 * 60 * 60 * 1000

_LATEST_MS = 253402300799999


def fmt(ms: int) -> str:
    dt = datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{ms % 1000:03d}Z"


_fmt = fmt


def _wall_ms() -> int:
    return int(time.time() * 1000)


def ceiling_ms() -> int:
    return _wall_ms() + MAX_SKEW_MS


def beyond_ceiling(stamp) -> bool:
    if stamp is None or stamp == "":
        return False
    if not isinstance(stamp, str):
        return True
    return stamp > _fmt(ceiling_ms())


CLOCK_SKEW = "clock_skew"


def clock_skew_warning(count: int) -> str:
    return (f"{count} item(s) not stored: the sender's clock is more than "
            f"{MAX_SKEW_MS // 60000} minutes ahead of this store's clock")


HANDLES = "handles"


def declares_clock_skew(upload) -> bool:
    got = upload.get(HANDLES) if isinstance(upload, dict) else None
    return isinstance(got, list) and CLOCK_SKEW in got


TRUSTED_CLOCK = "trusted_clock"


def _parse_ms(stamp) -> int | None:
    if not stamp or not isinstance(stamp, str):
        return None
    try:
        head, _, ms = stamp.rstrip("Z").partition(".")
        dt = datetime.datetime.strptime(head, "%Y-%m-%dT%H:%M:%S").replace(
            tzinfo=datetime.timezone.utc)
        return int(dt.timestamp() * 1000) + (int(ms) if ms.isdigit() else 0)
    except Exception:
        return None


def with_clock(reply):
    return {**reply, "clock": _fmt(_wall_ms())} if isinstance(reply, dict) else reply


def note_trusted_clock(store, stamp) -> None:
    ms = _parse_ms(stamp)
    if ms is not None and ms <= _wall_ms() + TRUSTED_AHEAD_MS:
        meta_set(store, TRUSTED_CLOCK, ms)


def _trusted_clock(store, phys: int) -> int:
    got = int(meta_get(store, TRUSTED_CLOCK, "0"))
    return got if got <= phys + TRUSTED_AHEAD_MS else 0


def _last(store, phys: int) -> int:
    last = int(meta_get(store, "last_hlc", "0"))
    if last <= phys + RESET_AHEAD_MS:
        return last
    return 0 if last > max(phys, _trusted_clock(store, phys)) + RESET_AHEAD_MS else last


def hlc_now(store) -> str:
    phys = _wall_ms()
    last = _last(store, phys)
    cur = phys if phys > last else last + 1
    if cur > _LATEST_MS:
        cur = phys
    meta_set(store, "last_hlc", cur)
    return _fmt(cur)


def observe_hlc(store, remote_updated_at: str, *, trusted: bool = False) -> None:
    val = _parse_ms(remote_updated_at)
    if val is None:
        return
    phys = _wall_ms()
    if not trusted:
        val = min(val, phys + MAX_SKEW_MS)
    else:
        hub = _trusted_clock(store, phys)
        if hub and val > max(phys, hub) + MAX_SKEW_MS:
            return
    last = _last(store, phys)
    if val > last:
        meta_set(store, "last_hlc", val)


def next_seq(store, owner: str) -> int:
    key = f"seq:{owner or 'user:local'}"
    cur = int(meta_get(store, key, "0")) + 1
    meta_set(store, key, cur)
    return cur


def give_back_seq(store, owner: str, seq: int) -> None:
    batch = write_batch.current(store)
    key = f"seq:{owner or 'user:local'}"
    if batch is not None and batch.meta.get(key) == str(seq):
        batch.meta[key] = str(seq - 1)


def make_stamp(store, current: dict) -> dict:
    owner = current.get("owner") or "user:local"
    return {"updated_at": hlc_now(store),
            "rev": int(current.get("rev") or 0) + 1,
            "sync_seq": next_seq(store, owner)}


def differs(current: dict, incoming: dict) -> bool:
    for k, v in incoming.items():
        if _norm(current.get(k)) != _norm(v):
            return True
    return False
