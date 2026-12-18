# -*- coding: utf-8 -*-
from __future__ import annotations

import os

__all__ = ["pid_alive", "alive_windows"]


def alive_windows(pid: int, k32) -> bool:
    from ctypes import wintypes
    SYNCHRONIZE = 0x00100000
    WAIT_TIMEOUT = 0x00000102
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        return k32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
    finally:
        k32.CloseHandle(handle)


def pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        return alive_windows(pid, ctypes.windll.kernel32)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
