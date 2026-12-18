from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sys
import threading
import time
from pathlib import Path

from .backend import operation

SCHEMA = "vinc.qplan/v1"
RING_BYTES = 50 * 1024 * 1024
DAY_FILES = 14
BUDGET_MS = 200.0
SAMPLE_RATE = 0.01
PROFILE_TIMEOUT_S = 10.0
HUB_FANOUT_ROWS = 500

_LITERAL = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"|\b\d+(?:\.\d+)?\b")
_SPACE = re.compile(r"\s+")
_QUANT = re.compile(r"-\[(\w*)(:[\w|]+)?\]-?>?\{\s*\d+\s*,\s*(\d+)\s*\}")
_NATIVE = re.compile(r"\*\s*(?:\d+)?\s*\.\.\s*\d+|\[[^\]]*\*\s*(?:TRAIL|WALK)\b")
_SELECTOR = re.compile(r"\b(ALL SHORTEST|SHORTEST\s+\d+|SHORTEST)\b")
_SEED_OR = re.compile(r"MATCH\s*\(\w+\)\s*WHERE[^M]*?\bOR\b", re.IGNORECASE)

_seen: set[str] = set()
_lock = threading.Lock()
_written: dict[str, int] = {}
_profiled_at: dict[str, float] = {}
_hub_noted_at: dict[str, float] = {}
_hub_agg: dict[str, list[float]] = {}
_hub_minute = [0]
_profile_slot = threading.Semaphore(1)
PROFILE_EVERY_S = 3600.0
HUB_NOTE_EVERY_S = 3600.0


def mode() -> str:
    raw = (os.environ.get("VINC_QPLAN") or "on").strip().lower()
    return raw if raw in ("on", "off", "profile", "noexplain") else "on"


def sample_rate() -> float:
    try:
        return max(0.0, min(1.0, float(os.environ.get("VINC_QPLAN_SAMPLE", SAMPLE_RATE))))
    except ValueError:
        return SAMPLE_RATE


def statement_hash(statement: str) -> str:
    norm = _SPACE.sub(" ", _LITERAL.sub("?", statement)).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def params_hash(params: dict | None) -> str:
    if not params:
        return ""
    blob = json.dumps(params, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def semantics_of(statement: str) -> tuple[str, int]:
    depth = max((int(m[3]) for m in _QUANT.finditer(statement)), default=0)
    sel = _SELECTOR.search(statement)
    if _NATIVE.search(statement):
        return "WALK", depth
    if sel:
        return ("ALL_SHORTEST" if sel[1].startswith("ALL") else "SHORTEST"), depth
    if depth:
        return "TRAIL", depth
    return "", 0


def lint(statement: str, *, rows: int | None = None) -> list[dict]:
    out: list[dict] = []
    sem, _ = semantics_of(statement)
    if any(not m[1] and not m[2] for m in _QUANT.finditer(statement)):
        out.append({"code": "vinc.unlabeled_traversal", "severity": "info",
                    "relate_decline": "Cost"})
    if sem == "TRAIL" and re.search(r"\bRETURN\s+DISTINCT\b", statement):
        out.append({"code": "vinc.trail_into_distinct", "severity": "warning",
                    "relate_decline": "Mode"})
    if sem == "WALK":
        out.append({"code": "vinc.native_walk", "severity": "warning",
                    "relate_decline": "NfaShape"})
    if _SEED_OR.search(statement):
        out.append({"code": "vinc.or_seed_predicate", "severity": "warning",
                    "relate_decline": "Conjunct"})
    if rows is not None and sem and rows > HUB_FANOUT_ROWS:
        out.append({"code": "vinc.hub_fanout", "severity": "info",
                    "relate_decline": "TableBudget", "rows": rows})
    return out


def ring_dir(store) -> Path | None:
    explicit = os.environ.get("VINC_QPLAN_DIR")
    if explicit:
        return Path(explicit)
    cfg = getattr(store, "_cfg", None)
    data_dir = getattr(cfg, "data_dir", None)
    if not data_dir:
        return None
    return Path(data_dir).resolve().parent / "qplan"


def _hub() -> bool:
    return bool(os.environ.get("VINC_HUB_MODE") or os.environ.get("VINC_HOSTED"))


def _trim(folder: Path) -> None:
    files = sorted(folder.glob("*.jsonl"))
    total = sum(f.stat().st_size for f in files)
    while files and (total > RING_BYTES or len(files) > DAY_FILES):
        victim = files.pop(0)
        total -= victim.stat().st_size
        victim.unlink(missing_ok=True)


def write(record: dict, folder: Path | None) -> None:
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    if folder is None:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (time.strftime("%Y-%m-%d", time.gmtime()) + ".jsonl")
        with _lock:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            key = str(folder)
            _written[key] = _written.get(key, 0) + len(line) + 1
            if _written[key] > RING_BYTES // 20:
                _written[key] = 0
                _trim(folder)
    except OSError:
        pass


def hub_emit(record: dict, *, now: float | None = None) -> None:
    if not _hub():
        return
    now = time.time() if now is None else now
    minute = int(now // 60)
    lines: list[str] = []
    with _lock:
        if _hub_minute[0] and minute != _hub_minute[0]:
            for name, walls in sorted(_hub_agg.items()):
                lines.append("vinc: qplan-agg " + json.dumps(
                    {"schema": SCHEMA, "minute": _hub_minute[0] * 60, "plan_name": name,
                     "count": len(walls), "p50_ms": round(_pct(walls, 0.5), 3),
                     "p95_ms": round(_pct(walls, 0.95), 3)}, sort_keys=True))
            _hub_agg.clear()
        _hub_minute[0] = minute
        _hub_agg.setdefault(record.get("plan_name") or "?", []).append(float(record.get("wall_ms") or 0))
        loud = float(record.get("wall_ms") or 0) > BUDGET_MS
        if not loud and record.get("notifications"):
            digest = record.get("statement_hash") or ""
            last = _hub_noted_at.get(digest)
            if last is None or now - last >= HUB_NOTE_EVERY_S:
                _hub_noted_at[digest] = now
                loud = True
    if loud:
        lines.append("vinc: qplan " + json.dumps(record, ensure_ascii=False, sort_keys=True))
    for line in lines:
        print(line, file=sys.stderr, flush=True)


def _engine(store) -> tuple[str, str]:
    name = str(getattr(store, "driver_name", "") or type(store).__name__)
    try:
        from .embedded_backend import import_driver
        drv, _ = import_driver()
        ver = str(getattr(drv, "__version__", "") or "")
    except Exception:
        ver = ""
    return name, ver


def _profile_due(digest: str, forced: bool) -> bool:
    now = time.monotonic()
    with _lock:
        last = _profiled_at.get(digest)
        if not forced and last is not None and now - last < PROFILE_EVERY_S:
            return False
        _profiled_at[digest] = now
        return True


def _first_sight(digest: str) -> bool:
    with _lock:
        if digest in _seen:
            return False
        _seen.add(digest)
        return True


def _background_profile(store, statement: str, params, record: dict, folder) -> bool:
    if not _profile_slot.acquire(blocking=False):
        return False

    def work():
        try:
            plan = store.profile(statement, params, timeout_s=PROFILE_TIMEOUT_S)
            write({**record, "kind": "profile", "profile": plan.operators,
                   "profile_wall_ms": round(plan.wall_ms, 3)}, folder)
        except Exception as exc:
            write({**record, "kind": "profile", "profile_error": type(exc).__name__}, folder)
        finally:
            _profile_slot.release()
    t = threading.Thread(target=work, name="vinc-qplan-profile", daemon=True)
    t.start()
    return True


def observe(store, plan_name: str, statement: str, params: dict | None, run, *,
            source_text: str | None = None, display_only: bool = False,
            allow_profile: bool = True):
    m = mode()
    if m == "off" or display_only:
        return run()
    started = time.perf_counter()
    rows = None
    error = ""
    try:
        rows = run()
        return rows
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        wall = (time.perf_counter() - started) * 1000
        try:
            _record(store, plan_name, statement, params, rows, wall, error, source_text, m,
                    allow_profile)
        except Exception:
            pass


def _record(store, plan_name, statement, params, rows, wall, error, source_text, m,
                    allow_profile) -> None:
    engine_text = statement
    digest = statement_hash(engine_text)
    sem, depth = semantics_of(source_text or statement)
    n = len(rows) if isinstance(rows, list) else 0
    engine, version = _engine(store)
    record = {"schema": SCHEMA, "ts": round(time.time(), 3), "plan_name": plan_name,
              "statement_hash": digest, "params_hash": params_hash(params), "engine": engine,
              "engine_version": version, "rewritten": engine_text != statement,
              "semantics": sem, "depth": depth, "wall_ms": round(wall, 3), "rows": n,
              "error_class": error, "notifications": lint(source_text or statement, rows=n)}
    folder = ring_dir(store)
    from .embedded_backend import is_read
    readable = is_read(statement)
    explain = operation(store, "explain")
    if readable and not error and m != "noexplain" and callable(explain) and _first_sight(digest):
        try:
            record["sampled_plan"] = [op["operator"] for op in explain(statement, params).operators]
        except Exception as exc:
            record["sampled_plan_error"] = type(exc).__name__
    write(record, folder)
    hub_emit(record)
    profile = operation(store, "profile")
    if (allow_profile and readable and not error and callable(profile)
            and (m == "profile" or wall > BUDGET_MS or random.random() < sample_rate())
            and _profile_due(digest, m == "profile")):
        _background_profile(store, statement, params, record, folder)


def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    idx = min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))
    return vals[idx]


def summarize(folder: Path) -> dict:
    plans: dict[str, dict] = {}
    for f in sorted(folder.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("schema") != SCHEMA or rec.get("kind") == "profile":
                continue
            p = plans.setdefault(rec.get("plan_name") or "?", {"wall": [], "notifications": {},
                                                                  "errors": 0})
            p["wall"].append(float(rec.get("wall_ms") or 0))
            p["errors"] += bool(rec.get("error_class"))
            for note in rec.get("notifications") or ():
                p["notifications"][note["code"]] = p["notifications"].get(note["code"], 0) + 1
    out = []
    for name, p in sorted(plans.items()):
        out.append({"plan_name": name, "count": len(p["wall"]),
                    "p50_ms": round(_pct(p["wall"], 0.5), 3),
                    "p95_ms": round(_pct(p["wall"], 0.95), 3), "errors": p["errors"],
                    "notifications": dict(sorted(p["notifications"].items()))})
    return {"schema": SCHEMA, "folder": str(folder), "plans": out}


def default_folder() -> Path:
    explicit = os.environ.get("VINC_QPLAN_DIR")
    if explicit:
        return Path(explicit)
    from .config import load_config
    data_dir = load_config().data_dir
    if data_dir:
        return Path(data_dir).resolve().parent / "qplan"
    return Path.home() / ".local" / "share" / "vinc" / "qplan"
