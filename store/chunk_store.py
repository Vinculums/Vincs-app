from __future__ import annotations

import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .synced_copy import _forget

CHUNK_BYTES = 1 << 20
CHUNKS_DIR = "chunks"
MANIFEST = "base.manifest.json"
UPLOAD_WORKERS = 32
TMP_GRACE_S = 3600.0


class ChunkError(RuntimeError):
    pass


def _sync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def chunk_path(chunks: Path, digest: str) -> Path:
    return chunks / digest[:2] / digest


def hash_file(path: str | os.PathLike[str], *, chunk_bytes: int = CHUNK_BYTES) -> dict:
    whole = hashlib.sha256()
    digests: list[str] = []
    size = 0
    with open(path, "rb") as f, ThreadPoolExecutor(max_workers=1) as pool:
        pending = None
        for block in iter(lambda: f.read(chunk_bytes), b""):
            if pending is not None:
                pending.result()
            pending = pool.submit(whole.update, block)
            digests.append(hashlib.sha256(block).hexdigest())
            size += len(block)
        if pending is not None:
            pending.result()
        _forget(f.fileno())
    return {"size": size, "sha256": whole.hexdigest(), "chunk_bytes": chunk_bytes,
            "chunks": digests}


def _write_chunk(chunks: Path, digest: str, data: bytes, overwrite: bool) -> int:
    target = chunk_path(chunks, digest)
    if not overwrite and target.is_file() and target.stat().st_size == len(data):
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".tmp-{digest}-{os.getpid()}-{time.monotonic_ns()}")
    with open(tmp, "xb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
        _forget(out.fileno())
    os.replace(tmp, target)
    _sync_dir(target.parent)
    return len(data)


def upload(chunks: str | os.PathLike[str], source: str | os.PathLike[str], manifest: dict, *,
           full: bool = False, workers: int = UPLOAD_WORKERS, stop=None) -> dict:
    chunks = Path(chunks)
    chunks.mkdir(parents=True, exist_ok=True)
    step = manifest["chunk_bytes"]
    wanted: dict[str, int] = {}
    for index, digest in enumerate(manifest["chunks"]):
        if digest not in wanted and (full or not chunk_path(chunks, digest).is_file()):
            wanted[digest] = index

    def send(item: tuple[str, int]) -> int:
        digest, index = item
        if stop is not None and stop():
            raise ChunkError("upload stopped")
        with open(source, "rb") as f:
            f.seek(index * step)
            data = f.read(step)
            _forget(f.fileno(), index * step, len(data))
        if hashlib.sha256(data).hexdigest() != digest:
            raise ChunkError(f"source changed at chunk {index}")
        return _write_chunk(chunks, digest, data, full)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        written = sum(pool.map(send, wanted.items()))
    return {"chunks_total": len(manifest["chunks"]), "chunks_uploaded": len(wanted),
            "bytes_uploaded": written}


def write_manifest(path: str | os.PathLike[str], manifest: dict) -> None:
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as out:
        json.dump(manifest, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
    _sync_dir(path.parent)


def read_manifest(path: str | os.PathLike[str]) -> dict:
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
        step = manifest["chunk_bytes"]
        size = manifest["size"]
        digests = manifest["chunks"]
        if (not isinstance(step, int) or step <= 0 or not isinstance(size, int) or size < 0
                or not isinstance(digests, list) or len(digests) != -(-size // step)
                or not all(isinstance(d, str) and len(d) == 64 for d in digests)
                or not isinstance(manifest["sha256"], str)):
            raise ValueError("malformed manifest")
        return manifest
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ChunkError(f"manifest unreadable: {exc}") from exc


def verify(chunks: str | os.PathLike[str], manifest: dict) -> None:
    assemble(chunks, manifest, None)


def assemble(chunks: str | os.PathLike[str], manifest: dict,
             dst: str | os.PathLike[str] | None) -> dict:
    chunks = Path(chunks)
    whole = hashlib.sha256()
    size = 0
    out = open(dst, "xb") if dst is not None else None
    try:
        for index, digest in enumerate(manifest["chunks"]):
            try:
                data = chunk_path(chunks, digest).read_bytes()
            except OSError as exc:
                raise ChunkError(f"chunk {index} missing: {digest}") from exc
            if hashlib.sha256(data).hexdigest() != digest:
                raise ChunkError(f"chunk {index} digest mismatch: {digest}")
            whole.update(data)
            size += len(data)
            if out is not None:
                out.write(data)
        if size != manifest["size"] or whole.hexdigest() != manifest["sha256"]:
            raise ChunkError("assembled base does not match the manifest")
        if out is not None:
            out.flush()
            os.fsync(out.fileno())
    finally:
        if out is not None:
            out.close()
    return {"size": size, "sha256": whole.hexdigest()}


def prune(chunks: str | os.PathLike[str], keep: set[str], *, now: float | None = None) -> int:
    chunks = Path(chunks)
    if not chunks.is_dir():
        return 0
    now = time.time() if now is None else now
    removed = 0
    for shard in chunks.iterdir():
        if not shard.is_dir():
            continue
        for path in shard.iterdir():
            if path.name.startswith(".tmp-"):
                try:
                    stale = now - path.stat().st_mtime > TMP_GRACE_S
                except OSError:
                    continue
                if not stale:
                    continue
            elif path.name in keep:
                continue
            path.unlink(missing_ok=True)
            removed += 1
    return removed
