# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Callable

from .persistence import (WRITER_SUFFIX, _newer_revision, _write_marker, resolve_snapshot_path,
                          split_identity, writer_identity)

RELEASED_SUFFIX = ".released"
FAILED_SUFFIX = ".release-failed"
FAILED_KIND = "final-snapshot-failed"
REFUSED_SUFFIX = ".refused"
ALIVE_SUFFIX = ".alive"
WAIT_ENV = "VINC_HANDOFF_WAIT_S"
DEFAULT_WAIT_S = 120.0
MAX_WAIT_ENV = "VINC_HANDOFF_MAX_WAIT_S"
TAKEOVER_ENV = "VINC_HANDOFF_TAKEOVER"
DEFAULT_MAX_WAIT_S = 600.0
BEAT_S = 10.0
FINAL_ATTEMPTS_ENV = "VINC_FINAL_SNAPSHOT_ATTEMPTS"
DEFAULT_FINAL_ATTEMPTS = 3
FINAL_BACKOFF_ENV = "VINC_FINAL_SNAPSHOT_BACKOFF_S"
DEFAULT_FINAL_BACKOFF_S = 1.0
FINAL_BUDGET_ENV = "VINC_FINAL_SNAPSHOT_BUDGET_S"
DEFAULT_FINAL_BUDGET_S = 20.0
MAX_FINAL_BUDGET_S = 30.0

EXIT_PROCEED = 0
EXIT_STALE = 3
EXIT_REFUSED = 4


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write(path: str, value: str, tag: str | None = None) -> None:
    _write_marker(path, value, tag=tag)


def _seconds(env: str, default: float) -> float:
    try:
        return float(os.environ.get(env) or default)
    except ValueError:
        return default


def beat(seq: int, snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "off"
    try:
        _write(snapshot_path + ALIVE_SUFFIX, f"{mine} {seq}", tag=mine)
        return "ok"
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


def beat_until(stop: threading.Event, snapshot_path: str | None = None, *,
               every: float = BEAT_S) -> None:
    seq = 0
    while True:
        seq += 1
        beat(seq, snapshot_path)
        if stop.wait(every):
            return


def _beat_of(path: str, writer: str) -> str | None:
    name, _, seq = _read(path).partition(" ")
    return seq if name == writer and seq else None


def _newer(a: str, b: str) -> bool:
    return _newer_revision(a, b)


def _drop_failure(snapshot_path: str, *names: str) -> None:
    failed = read_failure(snapshot_path)
    if failed and failed.get("writer") in names:
        try:
            os.remove(snapshot_path + FAILED_SUFFIX)
        except OSError:
            pass


def mark_released(snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "off"
    try:
        holder = _read(snapshot_path + WRITER_SUFFIX)
        if holder != mine:
            return f"skipped: writer is {holder or '(none)'}"
        _write(snapshot_path + RELEASED_SUFFIX, mine)
        _drop_failure(snapshot_path, mine)
        return "released"
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


def read_failure(snapshot_path: str) -> dict | None:
    raw = _read(snapshot_path + FAILED_SUFFIX)
    if not raw:
        return None
    try:
        out = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(out, dict) or out.get("kind") != FAILED_KIND or not out.get("writer"):
        return None
    return out


def _failure_of(snapshot_path: str, writer: str) -> dict | None:
    failed = read_failure(snapshot_path)
    return failed if failed and failed.get("writer") == writer else None


def _utc(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def mark_release_failed(reason: str, *, attempts: int, last_ok_age_s: float | None = None,
                        snapshot_path: str | None = None, now: Callable[[], float] = time.time) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "off"
    try:
        holder = _read(snapshot_path + WRITER_SUFFIX)
        if holder != mine:
            return f"skipped: writer is {holder or '(none)'}"
        t = now()
        body = {"kind": FAILED_KIND, "writer": mine, "reason": reason, "attempts": attempts,
                "last_ok_at": None if last_ok_age_s is None else _utc(t - last_ok_age_s),
                "at": _utc(t)}
        _write(snapshot_path + FAILED_SUFFIX, json.dumps(body, ensure_ascii=False, sort_keys=True),
               tag=mine)
        return "release failed: final snapshot failed, marker written"
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


def _int_env(env: str, default: int) -> int:
    try:
        return int(os.environ.get(env) or default)
    except ValueError:
        return default


def final_snapshot_plan() -> tuple[int, float, float]:
    attempts = max(1, _int_env(FINAL_ATTEMPTS_ENV, DEFAULT_FINAL_ATTEMPTS))
    backoff = max(0.0, _seconds(FINAL_BACKOFF_ENV, DEFAULT_FINAL_BACKOFF_S))
    budget = min(MAX_FINAL_BUDGET_S, max(0.0, _seconds(FINAL_BUDGET_ENV, DEFAULT_FINAL_BUDGET_S)))
    return attempts, backoff, budget


def final_snapshot(take: Callable[[], str | None], *, attempts: int | None = None,
                   backoff_s: float | None = None, budget_s: float | None = None,
                   retryable: Callable[[str], bool] = lambda state: True,
                   clock: Callable[[], float] = time.monotonic,
                   sleep: Callable[[float], None] = time.sleep,
                   log: Callable[[str], None] = lambda m: print(m, file=sys.stderr, flush=True)
                   ) -> tuple[str | None, int]:
    planned = final_snapshot_plan()
    attempts = planned[0] if attempts is None else max(1, attempts)
    backoff_s = planned[1] if backoff_s is None else max(0.0, backoff_s)
    budget_s = planned[2] if budget_s is None else min(MAX_FINAL_BUDGET_S, max(0.0, budget_s))
    start, delay, tries = clock(), backoff_s, 0
    while True:
        tries += 1
        state = take()
        if not (state or "").startswith("error"):
            return state, tries
        if tries >= attempts or not retryable(state):
            return state, tries
        if clock() - start + delay > budget_s:
            log(f"vinc: final snapshot — attempt {tries} failed ({state}); no time left for another "
                f"inside {budget_s:.0f}s")
            return state, tries
        log(f"vinc: final snapshot — attempt {tries} of {attempts} failed ({state}); "
            f"retrying in {delay:.1f}s")
        sleep(delay)
        delay *= 2


def decide(snapshot_path: str | None = None, *, wait_s: float | None = None,
           max_wait_s: float | None = None, poll_s: float = 1.0,
           clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep,
           log: Callable[[str], None] = lambda m: print(m, file=sys.stderr, flush=True)) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "proceed: off"
    if wait_s is None:
        wait_s = _seconds(WAIT_ENV, DEFAULT_WAIT_S)
    if max_wait_s is None:
        max_wait_s = _seconds(MAX_WAIT_ENV, DEFAULT_MAX_WAIT_S)
    writer_path, released_path = snapshot_path + WRITER_SUFFIX, snapshot_path + RELEASED_SUFFIX
    alive_path = snapshot_path + ALIVE_SUFFIX
    writer = _read(writer_path)
    if not writer:
        return "proceed: no writer"
    if _newer(writer, mine):
        return f"stale: {writer}"
    w_rev, w_rep = split_identity(writer)
    m_rev, m_rep = split_identity(mine)
    if writer == mine or (w_rev == m_rev and not (w_rep and m_rep)):
        if _read(released_path) in (mine, writer):
            try:
                os.remove(released_path)
            except OSError:
                pass
        _drop_failure(snapshot_path, mine, writer)
        return "proceed: own restart"

    log(f"vinc: handoff — waiting for {writer} to release (up to {wait_s:.0f}s)")
    start = clock()
    deadline, cap = start + wait_s, start + max(wait_s, max_wait_s)
    seen, alive, failed = _beat_of(alive_path, writer), False, None
    while True:
        current = _read(writer_path)
        if current and (_newer(current, mine) or (current != writer and split_identity(current)[0] == m_rev)):
            return f"stale: {current}"
        if _read(released_path) == writer:
            return f"proceed: {writer} released"
        failed = _failure_of(snapshot_path, writer)
        if failed is not None:
            break
        now = clock()
        sign = _beat_of(alive_path, writer)
        if sign is not None and sign != seen:
            seen = sign
            deadline = min(cap, max(deadline, now + wait_s))
            if not alive:
                alive = True
                log(f"vinc: handoff — {writer} is still running; waiting for its release "
                    f"(up to {max(wait_s, max_wait_s):.0f}s)")
        if now >= deadline:
            break
        sleep(poll_s)
    waited = clock() - start
    takeover = (os.environ.get(TAKEOVER_ENV) or "").strip()
    if failed is not None:
        since = failed.get("last_ok_at") or "unknown"
        why = f"its final snapshot failed ({failed.get('reason') or 'no reason given'})"
        if takeover and takeover in (writer, w_rev):
            log(f"vinc: handoff — ⚠ {writer} stopped without releasing: {why}; operator takeover "
                f"({TAKEOVER_ENV}={takeover}): restoring the last snapshot (writes after {since} are "
                f"missing)")
            return f"proceed: {writer} taken over by operator"
        log(f"vinc: handoff — ✗ {writer} stopped without releasing: {why}; not taking the writer "
            f"role (writes after its last periodic snapshot at {since} would be lost). Set "
            f"{TAKEOVER_ENV}={w_rev} to take over deliberately.")
        return f"refuse: {writer} final snapshot failed"
    running = " while still running" if alive else ""
    if takeover and takeover in (writer, w_rev):
        log(f"vinc: handoff — ⚠ {writer} did not release in {waited:.0f}s{running}; operator takeover "
            f"({TAKEOVER_ENV}={takeover}): restoring the last snapshot (writes after its last periodic "
            f"snapshot may be missing)")
        return f"proceed: {writer} taken over by operator"
    log(f"vinc: handoff — ✗ {writer} did not release in {waited:.0f}s{running}; not taking the writer "
        f"role (writes after its last periodic snapshot would be lost). Set {TAKEOVER_ENV}={w_rev} "
        f"to take over deliberately.")
    return f"refuse: {writer} did not release"


def release_status(snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "off"
    try:
        held = _read(snapshot_path + RELEASED_SUFFIX)
        failed = _failure_of(snapshot_path, mine)
    except Exception as exc:                                   # noqa: BLE001
        return f"not released: {type(exc).__name__}: {exc}"
    if held == mine:
        return "released"
    if failed is not None:
        return f"release failed: {failed.get('reason') or 'final snapshot failed'}"
    return f"not released: marker is {held or '(none)'}"


def record_verdict(verdict: str, snapshot_path: str | None = None) -> None:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return
    path = snapshot_path + REFUSED_SUFFIX
    try:
        if verdict.startswith("refuse"):
            _write(path, f"{mine} {verdict}")
        elif verdict.startswith("proceed") and _read(path):
            os.remove(path)
    except OSError as exc:
        print(f"vinc: handoff — refusal marker not updated: {type(exc).__name__}: {exc}",
              file=sys.stderr, flush=True)


def refused_here(snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return ""
    who, _, verdict = _read(snapshot_path + REFUSED_SUFFIX).partition(" ")
    if not who or split_identity(who)[0] != split_identity(mine)[0]:
        return ""
    return verdict or "refuse"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["status"]:
        print(release_status(), flush=True)
        return 0
    if argv[:1] != ["wait"]:
        print("usage: python -m store.handoff wait|status", file=sys.stderr)
        return 2
    verdict = decide()
    print(f"vinc: handoff — {verdict}", file=sys.stderr, flush=True)
    record_verdict(verdict)
    if verdict.startswith("stale"):
        return EXIT_STALE
    if verdict.startswith("refuse"):
        return EXIT_REFUSED
    return EXIT_PROCEED


if __name__ == "__main__":
    raise SystemExit(main())
