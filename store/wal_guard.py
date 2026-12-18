# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass

PROBE_RAISED = 70

PROBE_TIMEOUT_S = 120.0


@dataclass
class Guarded:
    open: bool = True
    note: str = ""
    set_aside: str = ""


def probe_command(data_dir: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "store-probe", "--data", data_dir]
    return [sys.executable, "-m", "api.cli", "store-probe", "--data", data_dir]


def _exit_text(rc: int) -> str:
    return f"0x{rc & 0xFFFFFFFF:08X}" if sys.platform == "win32" else str(rc)


def _native_death(rc: int) -> bool:
    if rc < 0:
        return True
    return sys.platform == "win32" and (rc & 0xFFFFFFFF) >= 0xC0000000


def _probe(data_dir: str, run, timeout: float) -> tuple[str, str]:
    kw: dict = {}
    if sys.platform == "win32":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = run(probe_command(data_dir), stdin=subprocess.DEVNULL,
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                  timeout=timeout, **kw)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return "other", type(exc).__name__
    rc = res.returncode
    if rc == 0:
        return "open", "0"
    return ("died" if _native_death(rc) else "other"), _exit_text(rc)


def guard(data_dir: str, *, run=subprocess.run, timeout: float = PROBE_TIMEOUT_S,
          now=time.time) -> Guarded:
    wal = data_dir + ".wal"
    try:
        if os.path.getsize(wal) == 0:
            return Guarded()
    except OSError:
        return Guarded()
    verdict, code = _probe(data_dir, run, timeout)
    if verdict != "died":
        return Guarded()
    stamp = time.strftime("%Y-%m-%d-%H%M%S", time.localtime(now()))
    moved = f"{wal}.corrupt-{stamp}"
    try:
        os.replace(wal, moved)
    except OSError as exc:
        return Guarded(open=False, note=(
            f"WAL 재생이 엔진을 죽였고({code}) WAL 을 옮기지 못했다({type(exc).__name__}). "
            f"스토어를 열지 않고 떴다. 앱을 끄고 '{wal}' 을 옮기면 열린다."))
    note = (f"WAL 재생이 엔진을 죽여({code}) 옆으로 옮겼다: {moved} · "
            "마지막 체크포인트 뒤의 쓰기는 이 스토어에 없다")
    verdict, code = _probe(data_dir, run, timeout)
    if verdict == "died":
        return Guarded(open=False, set_aside=moved, note=(
            f"{note} · WAL 없이도 열기가 엔진을 죽인다({code}). 스토어를 열지 않고 떴다"))
    return Guarded(note=note, set_aside=moved)
