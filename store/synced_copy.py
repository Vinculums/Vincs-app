from __future__ import annotations

import ctypes
import errno
import hashlib
import math
import os
import re
import shutil
import sys

DEFAULT_FLUSH_MB = 32
MIN_FLUSH_BYTES = 1024 * 1024
STEP = 1024 * 1024
NETWORK_FS = frozenset({"cifs", "smb3", "smbfs", "nfs", "nfs4"})
_OCTAL = re.compile(r"\\([0-7]{3})")
_sync_file_range_flags = 1 | 2 | 4


def _load_sync_file_range():
    if sys.platform != "linux":
        return None
    try:
        fn = ctypes.CDLL("libc.so.6").sync_file_range
        fn.argtypes = [ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong, ctypes.c_uint]
        fn.restype = ctypes.c_int
        return fn
    except Exception:
        return None


_sync_file_range = _load_sync_file_range()


def flush_bytes() -> int:
    raw = (os.environ.get("VINC_SNAPSHOT_FLUSH_MB") or "").strip()
    try:
        mb = float(raw) if raw else float(DEFAULT_FLUSH_MB)
    except ValueError:
        mb = float(DEFAULT_FLUSH_MB)
    if not math.isfinite(mb) or mb <= 0:
        mb = float(DEFAULT_FLUSH_MB)
    return max(MIN_FLUSH_BYTES, int(mb * 1024 * 1024))


def _mounts() -> list[tuple[str, str]]:
    try:
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as stream:
            lines = stream.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        fields = line.split()
        if len(fields) >= 3:
            out.append((_OCTAL.sub(lambda m: chr(int(m.group(1), 8)), fields[1]), fields[2]))
    return out


def _under(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root if root.endswith(os.sep) else root + os.sep)


def on_persistent_volume(directory: str | os.PathLike[str]) -> bool:
    real = os.path.realpath(os.fspath(directory))
    snap = (os.environ.get("VINC_STORE_SNAPSHOT") or "").strip()
    if snap and _under(real, os.path.realpath(os.path.dirname(os.path.abspath(snap)))):
        return True
    best, kind = "", ""
    for mount, fstype in _mounts():
        if _under(real, mount) and len(mount) >= len(best):
            best, kind = mount, fstype
    return kind in NETWORK_FS


def _writeback(fd: int, offset: int = 0, length: int = 0) -> None:
    if _sync_file_range is not None:
        try:
            _sync_file_range(fd, offset, length, _sync_file_range_flags)
        except Exception:
            pass


def _forget(fd: int, offset: int = 0, length: int = 0) -> None:
    advise = getattr(os, "posix_fadvise", None)
    if advise is not None:
        try:
            advise(fd, offset, length, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass


class CopyStopped(OSError):
    pass


def safe_copystat(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
                  follow_symlinks: bool = True) -> None:
    try:
        shutil.copystat(src, dst, follow_symlinks=follow_symlinks)
    except PermissionError as exc:
        if exc.errno != errno.EPERM or not on_persistent_volume(os.path.abspath(os.fspath(dst))):
            raise


def copy_file_preserve_meta(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> str:
    target = os.fspath(dst)
    shutil.copyfile(src, target)
    safe_copystat(src, target)
    return target


def copy_tree(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
              dirs_exist_ok: bool = False, copy_function=None) -> str:
    src_path = os.fspath(src)
    dst_path = os.fspath(dst)
    if not os.path.isdir(src_path):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), src_path)
    fn = copy_function or copy_file_preserve_meta
    for root, _dirs, files in os.walk(src_path):
        rel = os.path.relpath(root, src_path)
        target_dir = dst_path if rel == "." else os.path.join(dst_path, rel)
        os.makedirs(target_dir, exist_ok=dirs_exist_ok or rel != ".")
        for name in files:
            fn(os.path.join(root, name), os.path.join(target_dir, name))
    return dst_path


def copy_file(src: str | os.PathLike[str], dst: str | os.PathLike[str], *,
              exclusive: bool = False, digest: bool = False,
              sync_end: bool = False, stop=None) -> dict[str, int | str]:
    target = os.fspath(dst)
    persistent = on_persistent_volume(os.path.dirname(os.path.abspath(target)))
    bound = flush_bytes()
    sha = hashlib.sha256() if digest else None
    size = pending = flushed = 0
    with open(src, "rb") as fin, open(target, "xb" if exclusive else "wb") as fout:
        fd = fout.fileno()
        for block in iter(lambda: fin.read(STEP), b""):
            if stop is not None and stop():
                raise CopyStopped("copy stopped")
            if pending and pending + len(block) > bound:
                fout.flush()
                if persistent:
                    os.fsync(fd)
                else:
                    _writeback(fd, flushed, pending)
                _forget(fd, flushed, pending)
                flushed += pending
                pending = 0
            fout.write(block)
            size += len(block)
            pending += len(block)
            if sha is not None:
                sha.update(block)
        fout.flush()
        if sync_end or (persistent and pending):
            os.fsync(fd)
        elif pending:
            _writeback(fd, flushed, pending)
        _forget(fd)
    out: dict[str, int | str] = {"size": size}
    if sha is not None:
        out["sha256"] = sha.hexdigest()
    return out
