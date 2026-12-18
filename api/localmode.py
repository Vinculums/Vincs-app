# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

_SYNCED_MARKERS: tuple[tuple[str, str], ...] = (
    ("com~apple~clouddocs", "iCloud Drive"),
    ("mobile documents", "iCloud Drive"),
    ("icloud drive", "iCloud Drive"),
    ("icloudrive", "iCloud Drive"),
    ("dropbox", "Dropbox"),
    ("onedrive", "OneDrive"),
    ("google drive", "Google Drive"),
    ("googledrive", "Google Drive"),
    ("my drive", "Google Drive"),
    ("box sync", "Box"),
    ("pcloud drive", "pCloud"),
    ("nextcloud", "Nextcloud"),
    ("owncloud", "ownCloud"),
    ("yandex.disk", "Yandex Disk"),
    ("mega", "MEGA"),
)

_NETWORK_FS = frozenset({
    "nfs", "nfs4", "cifs", "smb3", "smbfs", "smb", "afpfs", "webdav", "davfs",
    "fuse.sshfs", "sshfs", "fuse.rclone", "9p", "ncpfs", "fuse.davfs2",
})


def _synced_provider(path: pathlib.Path) -> str | None:
    parts = [p.lower() for p in path.parts]
    for i, part in enumerate(parts):
        if part == "cloudstorage" and i > 0 and parts[i - 1] == "library":
            nxt = path.parts[i + 1] if i + 1 < len(path.parts) else ""
            return nxt.split("-")[0] or "a cloud storage provider"
        for marker, name in _SYNCED_MARKERS:
            if (len(marker) <= 4 and part == marker) or (len(marker) > 4 and marker in part):
                return name
    return None


def _mount_fstype(path: pathlib.Path) -> str | None:
    target = str(path)
    rows: list[tuple[str, str]] = []
    try:
        if sys.platform.startswith("linux"):
            with open("/proc/mounts", encoding="utf-8") as f:
                for line in f:
                    bits = line.split()
                    if len(bits) >= 3:
                        rows.append((bits[1].replace("\\040", " "), bits[2]))
        elif sys.platform == "darwin":
            out = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=2)
            for line in out.stdout.splitlines():
                if " on " not in line or "(" not in line:
                    continue
                mp = line.split(" on ", 1)[1].rsplit(" (", 1)[0]
                fstype = line.rsplit("(", 1)[1].split(",")[0].strip(" )")
                rows.append((mp, fstype))
    except (OSError, subprocess.SubprocessError):
        return None
    best = ""
    kind = None
    for mp, fstype in rows:
        if (target == mp or target.startswith(mp.rstrip("/") + "/")) and len(mp) > len(best):
            best, kind = mp, fstype
    return kind


def _is_network(path: pathlib.Path) -> bool:
    raw = str(path)
    if raw.startswith("\\\\") or raw.startswith("//"):
        return True
    if sys.platform == "win32":
        try:
            import ctypes
            drive = os.path.splitdrive(raw)[0]
            if drive:
                return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4  # type: ignore[attr-defined]
        except Exception:                            # noqa: BLE001 — 모르면 네트워크 아님
            return False
        return False
    fstype = _mount_fstype(path)
    return bool(fstype and fstype.lower() in _NETWORK_FS)


def _nearest_existing(path: pathlib.Path) -> pathlib.Path:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def inspect_folder(raw: str) -> dict:
    out: dict = {"path": raw, "ok": False, "exists": False, "has_store": False,
                 "store_bytes": 0, "writable": False, "synced": None, "network": False,
                 "risks": [], "problem": None}
    if not isinstance(raw, str) or not raw.strip():
        out["problem"] = "empty"
        return out
    path = pathlib.Path(os.path.expanduser(raw.strip()))
    if not path.is_absolute():
        out["problem"] = "not_absolute"
        return out
    out["path"] = str(path)
    if path.exists() and not path.is_dir():
        out["problem"] = "not_a_folder"
        return out
    out["exists"] = path.is_dir()
    db = path / "db"
    if db.is_file():
        out["has_store"] = True
        try:
            out["store_bytes"] = db.stat().st_size
        except OSError:
            pass
    elif db.exists():
        out["problem"] = "db_is_a_folder"
        return out
    probe = path if out["exists"] else _nearest_existing(path)
    out["writable"] = os.access(probe, os.W_OK)
    if not out["writable"]:
        out["problem"] = "not_writable"
        return out
    out["synced"] = _synced_provider(path)
    out["network"] = _is_network(probe)
    if out["synced"]:
        out["risks"].append("synced")
    if out["network"]:
        out["risks"].append("network")
    out["ok"] = True
    return out


def suggested_folder(home: pathlib.Path) -> str:
    if (home / "db").is_file():
        return str(home)
    docs = pathlib.Path.home() / "Documents"
    return str((docs if docs.is_dir() else pathlib.Path.home()) / "Vinc")
