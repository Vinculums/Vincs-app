# -*- coding: utf-8 -*-
from __future__ import annotations

import atexit
import os
import shutil
import stat as _stat
import tempfile
import time

_ROOT: str | None = None

_ENV_KEYS = ("TMPDIR", "TEMP", "TMP")
_PREFIX = "vinc-tests-"
_OWNER = ".owner"
_NO_OWNER_MAX_AGE = 6 * 3600


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _read_owner(path: str) -> int | None:
    try:
        with open(os.path.join(path, _OWNER), encoding="ascii") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _is_stale(path: str, now: float) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not _stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return False
    pid = _read_owner(path)
    if pid is None:
        return now - st.st_mtime > _NO_OWNER_MAX_AGE
    return not _pid_alive(pid)


def sweep(base: str, keep: str | None = None) -> list[str]:
    removed: list[str] = []
    if os.name != "posix":
        return removed
    try:
        names = os.listdir(base)
    except OSError:
        return removed
    now = time.time()
    for name in names:
        if not name.startswith(_PREFIX):
            continue
        path = os.path.join(base, name)
        if keep and os.path.abspath(path) == os.path.abspath(keep):
            continue
        try:
            if _is_stale(path, now):
                shutil.rmtree(path, ignore_errors=True)
                removed.append(path)
        except Exception:
            continue
    return removed


def install() -> str:
    global _ROOT
    if _ROOT is not None:
        return _ROOT
    base = tempfile.gettempdir()
    _ROOT = tempfile.mkdtemp(prefix=_PREFIX)
    try:
        with open(os.path.join(_ROOT, _OWNER), "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    try:
        sweep(base, keep=_ROOT)
    except Exception:
        pass
    tempfile.tempdir = _ROOT
    for key in _ENV_KEYS:
        os.environ[key] = _ROOT
    atexit.register(_remove)
    return _ROOT


def _remove() -> None:
    if _ROOT:
        shutil.rmtree(_ROOT, ignore_errors=True)
