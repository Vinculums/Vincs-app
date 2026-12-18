# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

from . import canon, chunk_store, step_timing
from .synced_copy import CopyStopped, copy_file

_ENTRY = re.compile(r"(?:commit|stage-commit|generation|stage)-(\d+)(?:\.json)?")


class GenerationError(RuntimeError):
    pass


def _digest(path: Path) -> dict[str, int | str]:
    sha, size = canon.file_sha256_size(path)
    return {"size": size, "sha256": sha}


def _live_digest(path: Path) -> dict[str, int | str]:
    try:
        return _digest(path)
    except OSError as exc:
        raise GenerationError(
            f"live base unreadable ({exc.__class__.__name__}); full snapshot required") from exc


def _copy_synced(src: Path, dst: Path, stop=None) -> dict[str, int | str]:
    return copy_file(src, dst, exclusive=True, digest=True, sync_end=True, stop=stop)


def _sync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _commit_paths(root: Path) -> list[tuple[int, Path]]:
    commits = []
    for path in root.glob("commit-*.json"):
        raw = path.name[len("commit-"):-len(".json")]
        if raw.isdecimal() and int(raw) > 0:
            commits.append((int(raw), path))
    return sorted(commits, reverse=True)


def latest_sequence(root: str | os.PathLike[str]) -> int:
    paths = _commit_paths(Path(root))
    return paths[0][0] if paths else 0


def next_sequence(root: str | os.PathLike[str]) -> int:
    root = Path(root)
    if not root.is_dir():
        return 1
    numbers = [int(m.group(1)) for path in root.iterdir()
               if (m := _ENTRY.fullmatch(path.name))]
    return max(numbers, default=0) + 1


def prune(root: str | os.PathLike[str], *, keep: int = 2) -> int:
    root = Path(root)
    commits = _commit_paths(root)[:keep]
    if not commits:
        return 0
    needed: set[int] = set()
    try:
        for seq, marker in commits:
            needed.add(seq)
            record = json.loads(marker.read_text(encoding="utf-8"))
            if record["format"] == 2:
                needed.add(int(record["base_sequence"]))
        keep_chunks = _chunks_named(root, needed, newest=commits[0][0])
    except (OSError, KeyError, TypeError, ValueError, chunk_store.ChunkError):
        return 0
    newest = commits[0][0]
    doomed = [path for path in root.iterdir()
              if (m := _ENTRY.fullmatch(path.name))
              and int(m.group(1)) < newest and int(m.group(1)) not in needed]
    doomed.sort(key=lambda path: path.is_dir())
    for path in doomed:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    removed = len(doomed)
    if keep_chunks is not None:
        removed += chunk_store.prune(root / chunk_store.CHUNKS_DIR, keep_chunks)
    return removed


def _chunks_named(root: Path, needed: set[int], *, newest: int) -> set[str] | None:
    if not (root / chunk_store.CHUNKS_DIR).is_dir():
        return None
    keep: set[str] = set()
    for path in root.iterdir():
        m = _ENTRY.fullmatch(path.name)
        if not m or not path.is_dir():
            continue
        seq = int(m.group(1))
        manifest = path / chunk_store.MANIFEST
        if (seq in needed or seq > newest) and manifest.exists():
            keep.update(chunk_store.read_manifest(manifest)["chunks"])
    return keep


def publish_chunked(root: str | os.PathLike[str], base: str | os.PathLike[str],
                    *, sequence: int, wal: str | os.PathLike[str] | None = None,
                    full: bool = False,
                    workers: int = chunk_store.UPLOAD_WORKERS, stop=None) -> dict:
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
        raise ValueError("sequence must be a positive integer")
    root = Path(root)
    base = Path(base)
    wal = Path(wal) if wal is not None else None
    if not base.is_file() or (wal is not None and not wal.is_file()):
        raise GenerationError("source pair is incomplete")
    root.mkdir(parents=True, exist_ok=True)
    newest = latest_sequence(root)
    if sequence <= newest:
        raise GenerationError(f"sequence {sequence} is not newer than {newest}")
    stage = root / f"stage-{sequence}"
    generation = root / f"generation-{sequence}"
    marker = root / f"commit-{sequence}.json"
    marker_tmp = root / f"stage-commit-{sequence}.json"
    if any(path.exists() for path in (stage, generation, marker, marker_tmp)):
        raise GenerationError("generation or stage already exists")
    with step_timing.step("hash"):
        manifest = chunk_store.hash_file(base)
    stage.mkdir()
    try:
        with step_timing.step("share_copy"):
            sent = chunk_store.upload(root / chunk_store.CHUNKS_DIR, base, manifest,
                                      full=full, workers=workers, stop=stop)
            wal_meta = _copy_synced(wal, stage / "db.wal", stop) if wal is not None else None
            chunk_store.write_manifest(stage / chunk_store.MANIFEST, manifest)
        with step_timing.step("hash"):
            changed = wal is not None and _digest(wal) != wal_meta
    except chunk_store.ChunkError as exc:
        shutil.rmtree(stage, ignore_errors=True)
        if stop is not None and stop():
            raise CopyStopped("copy stopped") from exc
        raise GenerationError(str(exc)) from exc
    except CopyStopped:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    if changed:
        raise GenerationError("source pair changed during copy")
    _sync_dir(stage)
    os.replace(stage, generation)
    _sync_dir(root)
    base_meta = {"size": manifest["size"], "sha256": manifest["sha256"]}
    record = {"format": 3, "sequence": sequence, "base": base_meta,
              "chunks": len(manifest["chunks"]), "wal": wal_meta}
    _write_marker(marker_tmp, marker, record)
    _sync_dir(root)
    return {**record, "upload": sent}


def _write_marker(tmp: Path, marker: Path, record: dict) -> None:
    with tmp.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(record, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, marker)


def publish(root: str | os.PathLike[str], base: str | os.PathLike[str],
            *, sequence: int, wal: str | os.PathLike[str] | None = None,
            stop=None) -> dict:
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
        raise ValueError("sequence must be a positive integer")
    root = Path(root)
    base = Path(base)
    wal = Path(wal) if wal is not None else None
    if not base.is_file() or (wal is not None and not wal.is_file()):
        raise GenerationError("source pair is incomplete")
    root.mkdir(parents=True, exist_ok=True)
    newest = latest_sequence(root)
    if sequence <= newest:
        raise GenerationError(f"sequence {sequence} is not newer than {newest}")
    stage = root / f"stage-{sequence}"
    generation = root / f"generation-{sequence}"
    marker = root / f"commit-{sequence}.json"
    marker_tmp = root / f"stage-commit-{sequence}.json"
    if any(path.exists() for path in (stage, generation, marker, marker_tmp)):
        raise GenerationError("generation or stage already exists")
    stage.mkdir()
    try:
        with step_timing.step("share_copy"):
            base_meta = _copy_synced(base, stage / "db", stop)
            wal_meta = _copy_synced(wal, stage / "db.wal", stop) if wal is not None else None
        with step_timing.step("hash"):
            changed = _digest(base) != base_meta or (wal is not None and _digest(wal) != wal_meta)
        if stop is not None and stop():
            raise CopyStopped("copy stopped")
    except CopyStopped:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    if changed:
        raise GenerationError("source pair changed during copy")
    _sync_dir(stage)
    os.replace(stage, generation)
    _sync_dir(root)
    record = {"format": 1, "sequence": sequence, "base": base_meta, "wal": wal_meta}
    with marker_tmp.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(record, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(marker_tmp, marker)
    _sync_dir(root)
    return record


def base_stat(path: str | os.PathLike[str]) -> list[int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def trust_for(live_base: str | os.PathLike[str], record: dict) -> dict | None:
    before = base_stat(live_base)
    if before is None:
        return None
    try:
        same = _digest(Path(live_base)) == record["base"]
    except OSError:
        return None
    if not same or base_stat(live_base) != before:
        return None
    base_sequence = record["sequence"] if record["format"] != 2 else record["base_sequence"]
    return {"base_sequence": base_sequence, "base": record["base"], "stat": before}


def publish_wal(root: str | os.PathLike[str], live_base: str | os.PathLike[str],
                *, sequence: int, trust: dict | None = None) -> dict:
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
        raise ValueError("sequence must be a positive integer")
    root = Path(root)
    live_base = Path(live_base)
    wal = Path(f"{live_base}.wal")
    if not wal.is_file():
        raise GenerationError("live WAL is missing; publish a new full base")
    if any(Path(f"{live_base}{suffix}").exists()
           for suffix in (".wal.checkpoint", ".shadow")):
        raise GenerationError("unfinished checkpoint companion; WAL promotion refused")
    commits = _commit_paths(root)
    if not commits:
        raise GenerationError("no committed base generation")
    newest, marker = commits[0]
    if sequence <= newest:
        raise GenerationError(f"sequence {sequence} is not newer than {newest}")
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
        base_sequence = (record["sequence"] if record["format"] != 2
                         else record["base_sequence"])
        base_meta = record["base"]
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise GenerationError(f"committed generation {newest} is invalid: {exc}") from exc
    trusted = (trust is not None and trust.get("base_sequence") == base_sequence
               and trust.get("base") == base_meta and trust.get("stat") == base_stat(live_base))
    if not trusted:
        with step_timing.step("hash"):
            base_changed = _live_digest(live_base) != base_meta
        if base_changed:
            raise GenerationError("local base changed since committed base; full snapshot required")
        with step_timing.step("validate"):
            _validated(root, newest, marker)
    stage = root / f"stage-{sequence}"
    generation = root / f"generation-{sequence}"
    next_marker = root / f"commit-{sequence}.json"
    marker_tmp = root / f"stage-commit-{sequence}.json"
    if any(path.exists() for path in (stage, generation, next_marker, marker_tmp)):
        raise GenerationError("generation or stage already exists")
    stage.mkdir()
    with step_timing.step("share_copy"):
        wal_meta = _copy_synced(wal, stage / "db.wal")
    with step_timing.step("hash"):
        live_changed = (base_stat(live_base) != trust["stat"] if trusted
                        else _live_digest(live_base) != base_meta)
        changed = live_changed or _digest(wal) != wal_meta
    if changed:
        raise GenerationError("local base or WAL changed during copy")
    if any(Path(f"{live_base}{suffix}").exists()
           for suffix in (".wal.checkpoint", ".shadow")):
        raise GenerationError("checkpoint began during WAL copy")
    _sync_dir(stage)
    os.replace(stage, generation)
    _sync_dir(root)
    committed = {"format": 2, "sequence": sequence,
                 "base_sequence": base_sequence, "base": base_meta,
                 "wal": wal_meta}
    with marker_tmp.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(committed, out, sort_keys=True, separators=(",", ":"))
        out.write("\n")
        out.flush()
        os.fsync(out.fileno())
    os.replace(marker_tmp, next_marker)
    _sync_dir(root)
    return committed


def _base_of(root: Path, sequence: int, record: dict) -> Path | dict:
    generation = root / f"generation-{sequence}"
    if record["format"] != 3:
        return generation / "db"
    manifest = chunk_store.read_manifest(generation / chunk_store.MANIFEST)
    if (manifest["size"] != record["base"]["size"]
            or manifest["sha256"] != record["base"]["sha256"]
            or len(manifest["chunks"]) != record["chunks"]):
        raise ValueError("chunk manifest does not match the commit")
    return manifest


def _validated(root: Path, sequence: int, marker: Path) -> tuple[Path | dict, Path | None]:
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
        if record["format"] not in (1, 2, 3) or record["sequence"] != sequence:
            raise ValueError("wrong format or sequence")
        generation = root / f"generation-{sequence}"
        if record["format"] == 2:
            base_sequence = record["base_sequence"]
            if (not isinstance(base_sequence, int) or base_sequence <= 0 or
                    base_sequence >= sequence):
                raise ValueError("invalid base sequence")
            base_record = json.loads((root / f"commit-{base_sequence}.json").read_text(
                encoding="utf-8"))
            if (base_record["format"] not in (1, 3) or base_record["sequence"] != base_sequence
                    or base_record["base"] != record["base"]):
                raise ValueError("base generation manifest mismatch")
            base = _base_of(root, base_sequence, base_record)
        else:
            base = _base_of(root, sequence, record)
        if isinstance(base, Path):
            if _digest(base) != record["base"]:
                raise ValueError("base digest mismatch")
        else:
            chunk_store.verify(root / chunk_store.CHUNKS_DIR, base)
        wal = generation / "db.wal"
        if record["wal"] is None:
            if wal.exists():
                raise ValueError("unexpected WAL")
            return base, None
        if _digest(wal) != record["wal"]:
            raise ValueError("WAL digest mismatch")
        return base, wal
    except (OSError, KeyError, TypeError, ValueError, chunk_store.ChunkError) as exc:
        raise GenerationError(f"committed generation {sequence} is invalid: {exc}") from exc


def restore(root: str | os.PathLike[str], live_path: str | os.PathLike[str], *,
            newer_than: int = 0, skip_invalid: bool = False) -> str:
    root = Path(root)
    live = Path(live_path)
    if live.exists():
        return "present"
    if Path(f"{live}.wal").exists():
        raise GenerationError("orphan live WAL after interrupted restore")
    skipped: list[str] = []
    for seq, marker in _commit_paths(root):
        if seq <= newer_than:
            break
        try:
            base, wal = _validated(root, seq, marker)
        except GenerationError as exc:
            if not skip_invalid:
                raise
            skipped.append(str(exc))
            continue
        live.parent.mkdir(parents=True, exist_ok=True)
        stage = live.with_name(live.name + ".restore-stage")
        if stage.exists() or Path(f"{stage}.wal").exists():
            raise GenerationError("stale restore stage requires inspection")
        if isinstance(base, Path):
            shutil.copyfile(base, stage)
            base_changed = _digest(stage) != _digest(base)
        else:
            try:
                chunk_store.assemble(root / chunk_store.CHUNKS_DIR, base, stage)
            except chunk_store.ChunkError as exc:
                stage.unlink(missing_ok=True)
                raise GenerationError(f"committed generation {seq} is invalid: {exc}") from exc
            base_changed = _digest(stage) != {"size": base["size"], "sha256": base["sha256"]}
        if wal is not None:
            shutil.copyfile(wal, Path(f"{stage}.wal"))
        if base_changed or (wal is not None and _digest(Path(f"{stage}.wal")) != _digest(wal)):
            raise GenerationError("restore copy changed")
        if wal is not None:
            os.replace(Path(f"{stage}.wal"), Path(f"{live}.wal"))
        os.replace(stage, live)
        return f"restored:{seq}" + _skipped_note(skipped)
    return "empty" + _skipped_note(skipped)


def _skipped_note(skipped: list[str]) -> str:
    return f"; skipped {len(skipped)} invalid: {' | '.join(skipped)}" if skipped else ""
