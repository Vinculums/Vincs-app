# -*- coding: utf-8 -*-
from __future__ import annotations

import shutil
import subprocess
import sys

SERVICE = "io.vincs.app"
MCP_KEY = "vinc.mcp.key"
_TIMEOUT_S = 5


def read(name: str, *, service: str = SERVICE) -> str | None:
    try:
        if sys.platform == "win32":
            value = _read_windows(f"{name}.{service}")
        elif sys.platform == "darwin":
            value = _run(["security", "find-generic-password", "-s", service, "-a", name, "-w"])
        else:
            value = _run(["secret-tool", "lookup", "service", service, "username", name])
    except Exception:  # noqa: BLE001 — 저장소 없음·거절·잠김은 전부 "없다"로
        return None
    value = (value or "").strip()
    return value or None


def _run(argv: list[str]) -> str | None:
    if not shutil.which(argv[0]):
        return None
    done = subprocess.run(argv, capture_output=True, text=True, timeout=_TIMEOUT_S)
    return done.stdout if done.returncode == 0 else None


def _read_windows(target: str) -> str | None:
    import ctypes
    from ctypes import wintypes as wt

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
                    ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
                    ("CredentialBlobSize", wt.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wt.LPWSTR),
                    ("UserName", wt.LPWSTR)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD,
                                   ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    advapi32.CredReadW.restype = wt.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    pcred = ctypes.POINTER(CREDENTIAL)()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(pcred)):
        return None
    try:
        size = pcred.contents.CredentialBlobSize
        blob = ctypes.string_at(pcred.contents.CredentialBlob, size) if size else b""
    finally:
        advapi32.CredFree(pcred)
    return _decode_blob(blob)


def _decode_blob(blob: bytes) -> str:
    if blob and len(blob) % 2 == 0 and not any(blob[1::2]):
        return blob.decode("utf-16-le")
    return blob.decode("utf-8", errors="replace")
