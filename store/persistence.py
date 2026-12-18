# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

from . import durable_generation as dg
from . import step_timing
from . import topic_conversion_guard
from .backend import operation
from .synced_copy import CopyStopped, copy_tree
from .envflag import truthy

DEFAULT_SNAPSHOT_EVERY = 300.0

STAGE_PREFIX = ".stage-"

PREV_SUFFIX = ".prev"

WRITER_SUFFIX = ".writer"

REVISION_ENV = "CONTAINER_APP_REVISION"
REPLICA_ENV = "CONTAINER_APP_REPLICA_NAME"
REPLICA_SEP = "@"

_REVISION_NO = re.compile(r"--(\d+)$")

DURABLE_ENV = "VINC_DURABLE_ACK"

GENERATIONS_SUFFIX = ".generations"

SEEN_SUFFIX = ".generation-seen"

DURABLE_KEEP = 2

CHUNKS_ENV = "VINC_DURABLE_CHUNKS"

CHUNK_FULL_EVERY_S = 3600.0

_last_full: dict[str, float] = {}


def chunk_writer_enabled() -> bool:
    return truthy(os.environ.get(CHUNKS_ENV), default=False)


def _chunk_store_present(snapshot_path: str) -> bool:
    return os.path.isdir(os.path.join(generations_root(snapshot_path), "chunks"))


def _full_due(root: str, clock=time.monotonic) -> bool:
    last = _last_full.get(root)
    return last is None or clock() - last >= CHUNK_FULL_EVERY_S


def durable_ack_enabled(snapshot_path: str | None = None) -> bool:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    return bool(snapshot_path) and truthy(os.environ.get(DURABLE_ENV))


def generations_root(snapshot_path: str) -> str:
    return snapshot_path + GENERATIONS_SUFFIX


def _snapshot_seen(snapshot_path: str) -> int:
    try:
        with open(snapshot_path + SEEN_SUFFIX, encoding="utf-8") as f:
            return int(f.read().strip())
    except FileNotFoundError:
        return 0


def _mark_seen(snapshot_path: str) -> None:
    root = generations_root(snapshot_path)
    if not os.path.isdir(root):
        return
    marker = snapshot_path + SEEN_SUFFIX
    tmp = marker + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(f"{dg.latest_sequence(root)}\n")
    _replace(tmp, marker)


def resolve_snapshot_path() -> str | None:
    p = (os.environ.get("VINC_STORE_SNAPSHOT") or "").strip()
    return p or None


def resolve_snapshot_every() -> float:
    raw = (os.environ.get("VINC_STORE_SNAPSHOT_EVERY") or "").strip()
    try:
        v = float(raw) if raw else DEFAULT_SNAPSHOT_EVERY
    except ValueError:
        return DEFAULT_SNAPSHOT_EVERY
    return v if v > 0 else 0.0


def _parts(path: str) -> list[tuple[str, bool]]:
    return [(path, True), (path + ".wal", False)]


def restore_if_missing(live_path: str, snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    if not snapshot_path:
        return "off"
    try:
        if os.path.exists(live_path):
            return "present"
        source, state = snapshot_path, "restored"
        if not os.path.exists(snapshot_path):
            prev = snapshot_path + PREV_SUFFIX
            if not os.path.exists(prev):
                return "empty"
            source, state = prev, "restored-previous"
        os.makedirs(os.path.dirname(os.path.abspath(live_path)) or ".", exist_ok=True)
        for src, required in _parts(source):
            if not os.path.exists(src):
                if required:
                    return "empty"
                continue
            dst = live_path + src[len(source):]
            if os.path.isdir(src):
                copy_tree(src, dst, dirs_exist_ok=True, copy_function=shutil.copyfile)
            else:
                shutil.copyfile(src, dst)
        return state
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


def restore_newest(live_path: str, snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    scoped = bool(snapshot_path) and topic_conversion_guard.enabled_by_env()
    chunked = bool(snapshot_path) and (chunk_writer_enabled() or _chunk_store_present(snapshot_path))
    if not (durable_ack_enabled(snapshot_path) or scoped or chunked):
        return restore_if_missing(live_path, snapshot_path)
    if os.path.exists(live_path):
        return "present"
    try:
        state = dg.restore(generations_root(snapshot_path), live_path,
                           newer_than=_snapshot_seen(snapshot_path))
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"
    if state.startswith("restored:"):
        return "restored-generation:" + state[len("restored:"):]
    return restore_if_missing(live_path, snapshot_path)


BOOTSTRAP_ENV = "VINC_STORE_ALLOW_EMPTY"


def restore_state_is_fatal(state: str) -> str | None:
    head = state.split("; ", 1)[0]
    if (head in ("off", "present", "restored", "restored-previous")
            or head.startswith("restored-generation:")):
        return None
    if head == "empty":
        if truthy(os.environ.get(BOOTSTRAP_ENV)):
            return None
        return (f"영속 스냅샷이 보이지 않는다({resolve_snapshot_path()}). 진짜 첫 기동이면 "
                f"{BOOTSTRAP_ENV}=1 로 한 번만 켤 것. 그게 아니면 마운트·권한 문제이며, "
                f"이대로 진행하면 빈 그래프로 서빙하다가 영속본을 덮는다")
    return (f"영속 스냅샷 복원 실패 — {state}. 이대로 진행하면 빈 그래프로 서빙하면서 "
            f"다음 스냅샷이 영속본을 덮는다(2026-08-09 실증). 스토어를 열지 않는다")


def _revision_no(name: str) -> int | None:
    m = _REVISION_NO.search(split_identity(name)[0])
    return int(m.group(1)) if m else None


def writer_identity() -> str:
    rev = (os.environ.get(REVISION_ENV) or "").strip()
    if not rev:
        return ""
    rep = (os.environ.get(REPLICA_ENV) or "").strip()
    return f"{rev}{REPLICA_SEP}{rep}" if rep else rev


def split_identity(name: str) -> tuple[str, str]:
    rev, _, rep = (name or "").strip().partition(REPLICA_SEP)
    return rev, rep


def _app_of(name: str) -> str | None:
    rev = split_identity(name)[0]
    m = _REVISION_NO.search(rev)
    return rev[:m.start()] if m else None


def _newer_revision(holder: str, mine: str) -> bool:
    held, own = _revision_no(holder), _revision_no(mine)
    return (held is not None and own is not None and _app_of(holder) == _app_of(mine)
            and held > own)


def displaces(holder: str, mine: str) -> bool:
    if _newer_revision(holder, mine):
        return True
    h_rev, h_rep = split_identity(holder)
    m_rev, m_rep = split_identity(mine)
    return bool(h_rev and h_rev == m_rev and h_rep and m_rep and h_rep != m_rep)


def newer_writer(snapshot_path: str | None = None) -> str | None:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return None
    try:
        with open(snapshot_path + WRITER_SUFFIX, encoding="utf-8") as f:
            holder = f.read().strip()
    except OSError:
        return None
    return holder if displaces(holder, mine) else None


def claim_writer(snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    mine = writer_identity()
    if not snapshot_path or not mine:
        return "off"
    marker = snapshot_path + WRITER_SUFFIX
    try:
        try:
            with open(marker, encoding="utf-8") as f:
                holder = f.read().strip()
        except OSError:
            holder = ""
        if holder and _newer_revision(holder, mine):
            return f"fenced: {holder}"
        if holder == mine:
            return "claimed"
        os.makedirs(os.path.dirname(os.path.abspath(marker)) or ".", exist_ok=True)
        newer = _write_marker(marker, mine, fence=lambda: _newer_holder(marker, mine))
        return f"fenced: {newer}" if newer else "claimed"
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"


def _replace(src: str, dst: str, *, sleep=None, delays=(0.5, 1.0, 2.0, 4.0)) -> None:
    sleep = sleep or time.sleep
    for delay in (*delays, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if delay is None:
                raise
            sleep(delay)


def _newer_holder(marker: str, mine: str) -> str:
    try:
        with open(marker, encoding="utf-8") as f:
            holder = f.read().strip()
    except OSError:
        return ""
    return holder if holder and _newer_revision(holder, mine) else ""


def _write_marker(marker: str, mine: str, *, tag: str | None = None, fence=None, sleep=None,
                  delays=(0.5, 1.0, 2.0, 4.0)) -> str:
    sleep = sleep or time.sleep
    tmp = f"{marker}.{tag or mine}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(mine + "\n")
    try:
        try:
            _replace(tmp, marker, sleep=sleep, delays=delays)
            return ""
        except PermissionError:
            pass
        newer = fence() if fence else ""
        if newer:
            return newer
        with open(marker, "w", encoding="utf-8") as f:
            f.write(mine + "\n")
        with open(marker, encoding="utf-8") as f:
            if f.read().strip() != mine:
                raise OSError(f"marker {os.path.basename(marker)} did not keep {mine}")
        return ""
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _rm(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.exists(path):
        os.remove(path)


def _retire_generation(snapshot_path: str) -> None:
    if not os.path.exists(snapshot_path):
        return
    prev = snapshot_path + PREV_SUFFIX
    for stale, _required in _parts(prev):
        _rm(stale)
    _replace(snapshot_path, prev)
    for src, required in _parts(snapshot_path):
        if not required:
            _rm(src)


def save_snapshot(store, snapshot_path: str | None = None) -> str:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    if not snapshot_path or store is None:
        return "off"
    snap = operation(store, "snapshot")
    if not callable(snap):
        return "off"
    holder = newer_writer(snapshot_path)
    if holder:
        return f"fenced: {holder}"
    stage = ""
    try:
        dest_dir = os.path.dirname(os.path.abspath(snapshot_path)) or "."
        os.makedirs(dest_dir, exist_ok=True)
        stage = os.path.join(dest_dir, STAGE_PREFIX + os.path.basename(snapshot_path))
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage, exist_ok=True)
        produced = snap(stage)
        if not produced or not os.path.exists(produced):
            return "error: snapshot produced nothing"
        parts = [(src, req, snapshot_path + src[len(produced):])
                 for src, req in _parts(produced)]
        if not all(os.path.exists(s) for s, req, _ in parts if req):
            return "error: snapshot produced nothing"
        holder = newer_writer(snapshot_path)
        if holder:
            return f"fenced: {holder}"

        _retire_generation(snapshot_path)

        for src, required, dst in sorted(parts, key=lambda p: p[1]):
            if os.path.exists(src):
                _replace(src, dst)
            elif os.path.exists(dst):
                os.remove(dst)
        _mark_seen(snapshot_path)
        return "ok"
    except Exception as exc:                                   # noqa: BLE001
        return f"error: {type(exc).__name__}: {exc}"
    finally:
        if stage:
            shutil.rmtree(stage, ignore_errors=True)


def publish_base(root: str, base: str, *, wal: str | None, stop=None) -> dict:
    wal = wal if wal is not None and os.path.exists(wal) else None
    sequence = dg.next_sequence(root)
    if not chunk_writer_enabled():
        return dg.publish(root, base, sequence=sequence, wal=wal, stop=stop)
    full = _full_due(root)
    record = dg.publish_chunked(root, base, sequence=sequence, wal=wal, full=full, stop=stop)
    if full:
        _last_full[root] = time.monotonic()
    return record


def _live_trust(live_path: str, out: dict) -> None:
    try:
        before = dg.base_stat(live_path)
        digest = dg._digest(Path(live_path))
        if before is not None and dg.base_stat(live_path) == before:
            out.update(base=digest, stat=before)
    except OSError:
        pass


def _chunk_stage(store, live_path: str, snapshot_path: str) -> tuple[str, str | None, str | None]:
    snap = operation(store, "snapshot")
    if not callable(snap):
        return "off", None, None
    holder = newer_writer(snapshot_path)
    if holder:
        return f"fenced: {holder}", None, None
    stage = live_path + ".chunk-stage"
    try:
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        produced = snap(stage)
        if not produced or not os.path.exists(produced):
            raise RuntimeError("snapshot produced nothing")
        holder = newer_writer(snapshot_path)
        if holder:
            shutil.rmtree(stage, ignore_errors=True)
            return f"fenced: {holder}", None, None
        return "ok", stage, produced
    except Exception as exc:                                   # noqa: BLE001
        shutil.rmtree(stage, ignore_errors=True)
        return f"error: {type(exc).__name__}: {exc}", None, None


def _chunk_publish(snapshot_path: str, live_path: str, produced: str, *, stop=None) -> dict:
    root = generations_root(snapshot_path)
    live: dict = {}
    hasher = threading.Thread(target=_live_trust, args=(live_path, live), daemon=True)
    hasher.start()
    try:
        record = publish_base(root, produced, wal=produced + ".wal", stop=stop)
    finally:
        hasher.join()
    if live.get("base") == record["base"] and live.get("stat") == dg.base_stat(live_path):
        record = {**record, "live_stat": live["stat"]}
    try:
        dg.prune(root, keep=DURABLE_KEEP)
    except OSError as exc:
        print(f"vinc: chunk snapshot — prune failed: {exc}", file=sys.stderr, flush=True)
    return record


def _chunk_error(exc: BaseException) -> str:
    if isinstance(exc, CopyStopped):
        return "error: CopyStopped: copy stopped"
    return f"error: {type(exc).__name__}: {exc}"


def save_chunk_snapshot(store, live_path: str, snapshot_path: str | None = None, *,
                        stop=None) -> tuple[str, dict | None]:
    snapshot_path = snapshot_path if snapshot_path is not None else resolve_snapshot_path()
    if not snapshot_path or store is None or not live_path:
        return "off", None
    state, stage, produced = _chunk_stage(store, live_path, snapshot_path)
    if produced is None:
        return state, None
    try:
        return "ok", _chunk_publish(snapshot_path, live_path, produced, stop=stop)
    except Exception as exc:                                   # noqa: BLE001
        return _chunk_error(exc), None
    finally:
        shutil.rmtree(stage, ignore_errors=True)


SNAPSHOT_FAILING_AFTER_ENV = "VINC_SNAPSHOT_FAILING_AFTER"
DEFAULT_SNAPSHOT_FAILING_AFTER = 3


def _failing_after() -> int:
    try:
        return max(0, int(os.environ.get(SNAPSHOT_FAILING_AFTER_ENV) or DEFAULT_SNAPSHOT_FAILING_AFTER))
    except ValueError:
        return DEFAULT_SNAPSHOT_FAILING_AFTER


class SnapshotPolicy:
    def __init__(self, *, every: float | None = None, clock=time.monotonic):
        self.every = resolve_snapshot_every() if every is None else float(every)
        self._clock = clock
        self._last = clock()
        self._dirty = False
        self._last_ok: float | None = None
        self.last_state = "pending" if resolve_snapshot_path() else "off"
        self.failures = 0
        self.failure_count = 0
        self.last_failure: str | None = None
        self.last_failure_at: str | None = None
        self.failing_after = _failing_after()

    def _count(self, state: str) -> None:
        if state == "ok":
            self.failures = 0
        elif state.startswith("error"):
            self.failures += 1
            self.failure_count += 1
            self.last_failure = state[:200]
            self.last_failure_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    @property
    def failing(self) -> bool:
        if self.last_state.startswith("fenced:"):
            return True
        if (self._dirty and self.every > 0 and self._last_ok is not None
                and (self._clock() - self._last_ok) > 5 * self.every):
            return True
        return bool(self.failing_after) and self.failures >= self.failing_after

    def mark_dirty(self) -> None:
        self._dirty = True

    def due(self) -> bool:
        if not self.every or not self._dirty:
            return False
        return (self._clock() - self._last) >= self.every

    def started(self) -> None:
        self._last = self._clock()
        self._dirty = False
        self.last_state = "publishing"

    def finished(self, state: str) -> None:
        self.last_state = state
        self._count(state)
        if state == "ok":
            self._last_ok = self._clock()
        else:
            self._dirty = True

    def done(self, state: str) -> None:
        self._last = self._clock()
        self._dirty = state not in ("ok", "off")
        self.last_state = state
        self._count(state)
        if state == "ok":
            self._last_ok = self._last

    def detail(self) -> dict:
        out = {"state": self.last_state,
               "every_s": self.every,
               "pending_write": self._dirty,
               "age_s": None if self._last_ok is None
                        else round(self._clock() - self._last_ok),
               "failure_count": self.failure_count,
               "last_failure": self.last_failure}
        if self.last_failure_at is not None:
            out["last_failure_at"] = self.last_failure_at
        if self.failures:
            out["consecutive_failures"] = self.failures
        if self.failing:
            out["failing"] = True
        if self.last_state == "off":
            out["note"] = ("영속 스냅샷은 배포에서 켠다(VINC_STORE_SNAPSHOT). 복사해 둘 "
                           "두 번째 자리가 없는 설치에서는 꺼진 것이 정상이고, every_s 는 "
                           "그 경우 아무 일정도 뜻하지 않는다. 내구성은 POST /backup 이 맡는다.")
        return out


class DurableAckError(RuntimeError):
    pass


def _fence_strict(snapshot_path: str) -> None:
    mine = writer_identity()
    if not mine:
        return
    try:
        with open(snapshot_path + WRITER_SUFFIX, encoding="utf-8") as f:
            holder = f.read().strip()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise DurableAckError(f"writer marker unreadable: {exc}") from exc
    if _revision_no(holder) is None or _revision_no(mine) is None:
        raise DurableAckError(f"writer marker unparsable: {holder!r} (mine {mine!r})")
    if displaces(holder, mine):
        raise DurableAckError(f"fenced: {holder}")


def _size(path: str) -> int | None:
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def _fingerprint(live_path: str) -> tuple:
    out = []
    for path in (live_path, live_path + ".wal"):
        try:
            st = os.stat(path)
            out.append((st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            out.append(None)
    return tuple(out)


class DurableAck:
    LOG_PREFIX = "[durable-publish]"
    STEPS = ("checkpoint", "local_copy", "share_copy", "hash", "validate", "prune")

    def __init__(self, store, live_path: str, snapshot_path: str | None = None, *,
                 clock=time.monotonic):
        self._store = store
        self.live_path = live_path
        self.snapshot_path = snapshot_path or resolve_snapshot_path()
        self.root = generations_root(self.snapshot_path)
        self._clock = clock
        self._published: tuple | None = None
        self.sequence = 0
        self.last = "pending"
        self.last_ms: int | None = None
        self.max_ms = 0
        self.publishes = 0
        self.failures = 0
        self.published_base_bytes: int | None = None
        self.published_wal_bytes: int | None = None
        self._refused: tuple[str, float] | None = None
        self._trust: dict | None = None
        self._upload: dict | None = None
        self._chunk_base_clear = False
        self._publish_lock = threading.Lock()
        self._background: threading.Thread | None = None
        self.background_state: str | None = None

    def pending(self) -> bool:
        background = self._background
        return background is not None and background.is_alive()

    def wait_background(self, timeout: float | None = None) -> bool:
        background = self._background
        if background is not None:
            background.join(timeout)
        return not self.pending()

    def __call__(self, job, result) -> None:
        t0 = self._clock()
        with self._publish_lock, step_timing.capture() as steps:
            try:
                kind = self._publish()
            except Exception as exc:                           # noqa: BLE001
                self.failures += 1
                self.last = f"error: {type(exc).__name__}: {exc}"
                print(f"vinc: durable ack — {job.kind}: {self.last}", file=sys.stderr, flush=True)
                self._log_publish(job, "error", t0, steps, error=type(exc).__name__)
                raise DurableAckError(
                    "commit uncertain: the write may be applied locally, but its durable "
                    f"generation was not published ({type(exc).__name__}: {exc})") from exc
        self.last_ms = round((self._clock() - t0) * 1000)
        self.last = kind
        self.background_state = None
        if kind != "unchanged":
            self.publishes += 1
            self.max_ms = max(self.max_ms, self.last_ms)
        if kind == "full":
            print(f"vinc: durable ack — full generation {self.sequence} ({self.last_ms} ms)",
                  file=sys.stderr, flush=True)
        self._log_publish(job, kind, t0, steps)

    def _chunk_base_without_writer(self) -> bool:
        if chunk_writer_enabled():
            self._chunk_base_clear = False
            return False
        if self._chunk_base_clear:
            return False
        if not _chunk_store_present(self.snapshot_path):
            self._chunk_base_clear = True
            return False
        root = Path(self.root)
        commits = dg._commit_paths(root)
        if not commits:
            return False
        try:
            record = json.loads(commits[0][1].read_text(encoding="utf-8"))
            if record["format"] == 2:
                base = root / f"commit-{int(record['base_sequence'])}.json"
                record = json.loads(base.read_text(encoding="utf-8"))
        except (OSError, KeyError, TypeError, ValueError):
            return True
        if record["format"] == 3:
            return True
        self._chunk_base_clear = True
        return False

    def _publish(self) -> str:
        self._refused = None
        legacy = self._chunk_base_without_writer()
        if _fingerprint(self.live_path) == self._published and not legacy:
            return "unchanged"
        _fence_strict(self.snapshot_path)
        attempt = time.perf_counter()
        try:
            if legacy:
                raise dg.GenerationError("chunk base without the chunk writer; legacy full required")
            record = dg.publish_wal(self.root, self.live_path,
                                    sequence=dg.next_sequence(self.root), trust=self._trust)
            kind = "wal"
        except dg.GenerationError as exc:
            self._trust = None
            self._refused = (str(exc), (time.perf_counter() - attempt) * 1000)
            record = self._publish_full()
            kind = "full"
            with step_timing.step("hash"):
                self._trust = dg.trust_for(self.live_path, record)
        except BaseException:
            self._trust = None
            raise
        self._published = _fingerprint(self.live_path)
        self.sequence = record["sequence"]
        self._note_sizes(record)
        self._upload = record.get("upload")
        if not chunk_writer_enabled():
            self._chunk_base_clear = True
        try:
            with step_timing.step("prune"):
                dg.prune(self.root, keep=DURABLE_KEEP)
        except OSError as exc:
            print(f"vinc: durable ack — prune failed: {exc}", file=sys.stderr, flush=True)
        return kind

    def rebase(self, job=None, stop=None) -> str:
        t0 = self._clock()
        with self._publish_lock, step_timing.capture() as steps:
            try:
                kind = self._rebase(stop)
            except CopyStopped:
                self._trust = None
                self._log_publish(job, "stopped", t0, steps)
                return "stopped"
            except Exception as exc:                           # noqa: BLE001
                self._trust = None
                self._log_publish(job, "error", t0, steps, error=type(exc).__name__)
                return f"error: {type(exc).__name__}: {exc}"
        self._log_publish(job, kind, t0, steps)
        return kind

    def _rebase(self, stop=None) -> str:
        self._refused = None
        if dg.latest_sequence(self.root) <= 0:
            return "skipped"
        if self._chunk_base_without_writer():
            self._trust = None
        if (self._trust is not None and self._trust.get("stat") == dg.base_stat(self.live_path)
                and self._trust.get("base_sequence") == dg.latest_sequence(self.root)):
            return "unchanged"
        _fence_strict(self.snapshot_path)
        self._trust = None
        before = dg.base_stat(self.live_path)
        record = publish_base(self.root, self.live_path, wal=self.live_path + ".wal", stop=stop)
        self._published = _fingerprint(self.live_path)
        if not chunk_writer_enabled():
            self._chunk_base_clear = True
        self.sequence = record["sequence"]
        self._note_sizes(record)
        self._upload = record.get("upload")
        if before is not None and dg.base_stat(self.live_path) == before:
            self._trust = {"base_sequence": record["sequence"], "base": record["base"],
                           "stat": before}
        try:
            with step_timing.step("prune"):
                dg.prune(self.root, keep=DURABLE_KEEP)
        except OSError as exc:
            print(f"vinc: durable ack — prune failed: {exc}", file=sys.stderr, flush=True)
        return "rebase"

    def snapshot_chunks(self, job=None, stop=None) -> str:
        state = self.begin_chunks(job, stop=stop)
        if state != "started":
            return state
        self.wait_background()
        return self.background_state or "error: chunk publish ended without a state"

    def begin_chunks(self, job=None, *, stop=None, on_done=None) -> str:
        if not self._publish_lock.acquire(blocking=False):
            return "busy: a chunk publish is still running"
        handed = False
        try:
            self._refused = None
            t0 = self._clock()
            with step_timing.capture() as steps:
                try:
                    _fence_strict(self.snapshot_path)
                except DurableAckError as exc:
                    return f"fenced: {exc}"
                state, stage, produced = _chunk_stage(self._store(), self.live_path,
                                                      self.snapshot_path)
                if produced is None:
                    self._log_publish(job, "chunk-error", t0, steps, error=state[:80])
                    return state
                staged = _fingerprint(self.live_path)
            held = round((self._clock() - t0) * 1000.0, 1)
            self.background_state = None
            self._background = threading.Thread(
                target=self._finish_chunks, name="durable-chunks", daemon=True,
                args=(job, stage, produced, staged, dict(steps), t0, held, stop, on_done))
            self._background.start()
            handed = True
            return "started"
        finally:
            if not handed:
                self._publish_lock.release()

    def _finish_chunks(self, job, stage, produced, staged, steps, t0, held, stop, on_done) -> None:
        state = "ok"
        try:
            with step_timing.capture() as more:
                try:
                    record = _chunk_publish(self.snapshot_path, self.live_path, produced, stop=stop)
                except Exception as exc:                       # noqa: BLE001
                    record, state = None, _chunk_error(exc)
            for name, ms in more.items():
                steps[name] = steps.get(name, 0.0) + ms
            self._trust = None
            self._published = None
            if record is None:
                self._log_publish(job, "chunk-error", t0, steps, error=state[:80],
                                  extra={"queue_held_ms": held})
            else:
                self.sequence = record["sequence"]
                self._note_sizes(record)
                self._upload = record.get("upload")
                if record.get("live_stat") is not None:
                    self._trust = {"base_sequence": record["sequence"], "base": record["base"],
                                   "stat": record["live_stat"]}
                    self._published = staged
                self._log_publish(job, "chunk", t0, steps, extra={"queue_held_ms": held})
        except BaseException as exc:                           # noqa: BLE001
            state = _chunk_error(exc)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            self.background_state = state
            self._publish_lock.release()
            if on_done is not None:
                try:
                    on_done(state)
                except Exception:                              # noqa: BLE001
                    pass

    def _note_sizes(self, record: dict) -> None:
        try:
            self.published_base_bytes = record["base"]["size"]
            wal = record.get("wal")
            self.published_wal_bytes = wal["size"] if wal else 0
        except (KeyError, TypeError, AttributeError):
            pass

    def _log_publish(self, job, kind: str, started: float, steps: dict, *,
                     error: str | None = None, extra: dict | None = None) -> None:
        try:
            total = (self._clock() - started) * 1000.0
            line: dict = {"kind": kind, "seq": self.sequence, "job": getattr(job, "kind", None)}
            if kind in ("wal", "full", "rebase", "chunk"):
                line["base_bytes"] = self.published_base_bytes
                line["wal_bytes"] = self.published_wal_bytes
            if self._upload:
                line.update(self._upload)
                self._upload = None
            line["total_ms"] = round(total, 1)
            if extra:
                line.update(extra)
            if kind not in ("unchanged", "skipped"):
                for name in self.STEPS:
                    line[name + "_ms"] = round(steps.get(name, 0.0), 1)
                counted = sum(steps.get(name, 0.0) for name in self.STEPS)
                line["other_ms"] = round(max(0.0, total - counted), 1)
            if self._refused is not None:
                line["wal_refused"] = self._refused[0][:200]
                line["wal_refused_ms"] = round(self._refused[1], 1)
            if error is not None:
                line["error"] = error
            print(self.LOG_PREFIX + " " + json.dumps(line, ensure_ascii=False,
                                                       separators=(",", ":")),
                  file=sys.stderr, flush=True)
        except Exception:                                      # noqa: BLE001
            pass

    def _publish_full(self) -> dict:
        store = self._store()
        if store is None or not callable(operation(store, "snapshot")):
            raise DurableAckError("no store to snapshot")
        stage = self.live_path + ".durable-stage"
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        try:
            produced = store.snapshot(stage)
            return publish_base(self.root, produced, wal=produced + ".wal")
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def detail(self) -> dict:
        return {"sequence": self.sequence, "last": self.last, "last_ms": self.last_ms,
                "max_ms": self.max_ms, "publishes": self.publishes, "failures": self.failures,
                "base_bytes": _size(self.live_path), "wal_bytes": _size(self.live_path + ".wal"),
                "published_base_bytes": self.published_base_bytes}
