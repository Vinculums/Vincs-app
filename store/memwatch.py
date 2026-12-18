from __future__ import annotations

import json
import os
import sys
import threading
import time
from contextlib import contextmanager

MIB = 1024 * 1024
CGROUP_ROOT = "/sys/fs/cgroup"
MARKER = "memwatch: "
_STATUS_FIELDS = {"VmRSS": "rss", "VmHWM": "hwm", "RssAnon": "anon"}
_OFF = {"", "0", "off", "no", "false"}
_ON = {"1", "on", "yes", "true"}
_UNLIMITED = 1 << 60

_WATCH: Watch | None = None
_LOCK = threading.Lock()


def parse_status(text: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        name = _STATUS_FIELDS.get(key)
        if not sep or name is None:
            continue
        parts = rest.split()
        if len(parts) == 2 and parts[1] == "kB" and parts[0].isdigit():
            out[name] = int(parts[0]) * 1024
    return out if "rss" in out else {}


def classify(argv: list[str]) -> str:
    if "vinc_rag.embed.worker" in argv:
        return "embed"
    if "api.cli" in argv:
        rest = argv[argv.index("api.cli") + 1:]
        if rest[:2] == ["mcp", "serve-http"]:
            return "mcp"
        if rest[:1] == ["serve"]:
            return "sidecar"
    return "other"


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def processes(proc_root: str = "/proc") -> dict[str, dict[str, int]]:
    try:
        pids = sorted(int(n) for n in os.listdir(proc_root) if n.isdigit())
    except OSError:
        return {}
    out: dict[str, dict[str, int]] = {}
    other = {"n": 0, "rss": 0}
    for pid in pids:
        raw = _read(os.path.join(proc_root, str(pid), "cmdline"))
        status = _read(os.path.join(proc_root, str(pid), "status"))
        if raw is None or status is None:
            continue
        mem = parse_status(status)
        if not mem:
            continue
        role = "entrypoint" if pid == 1 else classify([a for a in raw.split("\0") if a])
        if role == "other":
            other["n"] += 1
            other["rss"] += mem["rss"]
            continue
        key = role if role not in out else f"{role}:{pid}"
        out[key] = {"pid": pid, **mem}
    if other["n"]:
        out["other"] = other
    return out


def _int(text: str | None) -> int | None:
    if text is None:
        return None
    text = text.strip()
    return int(text) if text.isdigit() else None


def _keyed(text: str | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            out[parts[0]] = int(parts[1])
    return out


class PeakWindow:
    def __init__(self, path: str):
        self.fd: int | None = None
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            return
        try:
            os.write(fd, b"reset\n")
        except OSError:
            os.close(fd)
            return
        self.fd = fd

    def read(self) -> int | None:
        if self.fd is None:
            return None
        try:
            os.lseek(self.fd, 0, os.SEEK_SET)
            return _int(os.read(self.fd, 64).decode("ascii", "replace"))
        except OSError:
            return None

    def close(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None


class Cgroup:
    def __init__(self, base: str, version: int, kernel: bool):
        self.base = base
        self.version = version
        self.kernel = kernel

    @classmethod
    def find(cls, root: str = CGROUP_ROOT, self_cgroup: str = "/proc/self/cgroup") -> Cgroup | None:
        kernel = os.path.realpath(root) == CGROUP_ROOT
        for line in (_read(self_cgroup) or "").splitlines():
            if line.startswith("0::"):
                nested = os.path.join(root, line[3:].strip().lstrip("/"))
                if os.path.exists(os.path.join(nested, "memory.current")):
                    return cls(nested, 2, kernel)
        if os.path.exists(os.path.join(root, "memory.current")):
            return cls(root, 2, kernel)
        if os.path.exists(os.path.join(root, "memory", "memory.usage_in_bytes")):
            return cls(os.path.join(root, "memory"), 1, kernel)
        return None

    def _file(self, name: str) -> str | None:
        return _read(os.path.join(self.base, name))

    def read(self) -> dict[str, int | None]:
        if self.version == 2:
            limit = _int(self._file("memory.max"))
            stat = _keyed(self._file("memory.stat"))
            return {"current": _int(self._file("memory.current")),
                    "peak": _int(self._file("memory.peak")),
                    "limit": limit,
                    "oom_kill": _keyed(self._file("memory.events")).get("oom_kill"),
                    "anon": stat.get("anon"), "file": stat.get("file")}
        limit = _int(self._file("memory.limit_in_bytes"))
        stat = _keyed(self._file("memory.stat"))
        return {"current": _int(self._file("memory.usage_in_bytes")),
                "peak": _int(self._file("memory.max_usage_in_bytes")),
                "limit": limit if limit is not None and limit < _UNLIMITED else None,
                "oom_kill": _keyed(self._file("memory.oom_control")).get("oom_kill"),
                "anon": stat.get("total_rss", stat.get("rss")),
                "file": stat.get("total_cache", stat.get("cache"))}

    def window(self) -> PeakWindow | None:
        if self.version != 2 or not self.kernel:
            return None
        w = PeakWindow(os.path.join(self.base, "memory.peak"))
        return w if w.fd is not None else None


def _mib(value: int | None) -> int | None:
    return None if value is None else int(round(value / MIB))


def _utc(wall: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(wall))


class _Window:
    def __init__(self, cgroup: Cgroup | None, start: dict | None = None):
        self.cur_max: int | None = None
        self.rss_max: dict[str, int] = {}
        self.start = start
        self.peak = cgroup.window() if cgroup is not None else None

    def add(self, snap: dict) -> None:
        cur = snap["cg"].get("current")
        if cur is not None and (self.cur_max is None or cur > self.cur_max):
            self.cur_max = cur
        for role, p in snap["procs"].items():
            if p["rss"] > self.rss_max.get(role, -1):
                self.rss_max[role] = p["rss"]

    def top(self) -> str | None:
        named = {k: v for k, v in self.rss_max.items() if k != "other"}
        return max(named, key=named.get) if named else None

    def close(self) -> None:
        if self.peak is not None:
            self.peak.close()


def format_line(record: dict) -> str:
    return MARKER + json.dumps(record, ensure_ascii=True, separators=(",", ":"))


def _stderr(record: dict) -> None:
    sys.stderr.write(format_line(record) + "\n")
    sys.stderr.flush()


class Watch:
    def __init__(self, *, proc_root: str = "/proc", cgroup_root: str = CGROUP_ROOT,
                 every: float = 60.0, tick: float = 2.0, emit=None):
        self.proc_root = proc_root
        self.cgroup = Cgroup.find(cgroup_root, os.path.join(proc_root, "self", "cgroup"))
        self.every = every
        self.tick = tick
        self.emit = emit or _stderr
        self.started = time.monotonic()
        self._lock = threading.Lock()
        self._phases: list[tuple[str, _Window]] = []
        self._period = _Window(self.cgroup)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _snap(self) -> dict:
        cg = self.cgroup.read() if self.cgroup is not None else {}
        return {"cg": cg, "procs": processes(self.proc_root)}

    def _send(self, record: dict) -> None:
        try:
            self.emit(record)
        except Exception:
            pass

    def sample(self) -> dict:
        snap = self._snap()
        with self._lock:
            self._period.add(snap)
            for _, w in self._phases:
                w.add(snap)
            snap["phases"] = [name for name, _ in self._phases]
        return snap

    def report(self) -> None:
        snap = self.sample()
        with self._lock:
            w, self._period = self._period, _Window(self.cgroup)
        cg = snap["cg"]
        rec_cg = {"cur_mib": _mib(cg.get("current")), "max_seen_mib": _mib(w.cur_max),
                  "peak_mib": _mib(cg.get("peak")), "limit_mib": _mib(cg.get("limit")),
                  "anon_mib": _mib(cg.get("anon")), "file_mib": _mib(cg.get("file")),
                  "oom_kill": cg.get("oom_kill")}
        if w.peak is not None:
            rec_cg["window_peak_mib"] = _mib(w.peak.read())
        w.close()
        procs = {}
        for role, p in snap["procs"].items():
            if role == "other":
                procs[role] = {"n": p["n"], "rss_mib": _mib(p["rss"])}
                continue
            procs[role] = {"pid": p["pid"], "rss_mib": _mib(p["rss"]),
                           "rss_max_mib": _mib(w.rss_max.get(role, p["rss"])),
                           "hwm_mib": _mib(p.get("hwm")), "anon_mib": _mib(p.get("anon"))}
        self._send({"kind": "sample", "t": _utc(time.time()),
                    "up_s": round(time.monotonic() - self.started),
                    "phases": snap["phases"], "cg": rec_cg, "procs": procs, "top": w.top()})

    @contextmanager
    def phase(self, name: str, **fields):
        first = self._snap()
        w = _Window(self.cgroup, first)
        w.add(first)
        with self._lock:
            self._phases.append((name, w))
        self._send({"kind": "phase_start", "phase": name, "t": _utc(time.time()),
                    "cg": {"cur_mib": _mib(first["cg"].get("current"))}})
        t0 = time.monotonic()
        note: dict = dict(fields)
        ok = False
        try:
            yield note
            ok = True
        finally:
            self._finish(name, w, note, ok, time.monotonic() - t0)

    def _finish(self, name: str, w: _Window, note: dict, ok: bool, seconds: float) -> None:
        last = self._snap()
        with self._lock:
            w.add(last)
            self._phases = [(n, x) for n, x in self._phases if x is not w]
        first = w.start or {"cg": {}, "procs": {}}
        cg = {"start_mib": _mib(first["cg"].get("current")),
              "end_mib": _mib(last["cg"].get("current")),
              "max_seen_mib": _mib(w.cur_max),
              "peak_start_mib": _mib(first["cg"].get("peak")),
              "peak_end_mib": _mib(last["cg"].get("peak")),
              "oom_kill_start": first["cg"].get("oom_kill"),
              "oom_kill_end": last["cg"].get("oom_kill")}
        if w.peak is not None:
            cg["window_peak_mib"] = _mib(w.peak.read())
        w.close()
        procs = {}
        for role in sorted(set(first["procs"]) | set(last["procs"])):
            if role == "other":
                continue
            a, b = first["procs"].get(role, {}), last["procs"].get(role, {})
            procs[role] = {"rss_start_mib": _mib(a.get("rss")), "rss_end_mib": _mib(b.get("rss")),
                           "rss_max_mib": _mib(w.rss_max.get(role)),
                           "hwm_start_mib": _mib(a.get("hwm")), "hwm_end_mib": _mib(b.get("hwm"))}
        extra = {k: v for k, v in note.items() if isinstance(v, (int, float, str, bool))}
        self._send({**extra, "kind": "phase_end", "phase": name, "t": _utc(time.time()),
                    "s": round(seconds, 1), "ok": ok, "cg": cg, "procs": procs, "top": w.top()})

    def _run(self) -> None:
        due = time.monotonic()
        while not self._stop.is_set():
            try:
                if time.monotonic() >= due:
                    self.report()
                    due = time.monotonic() + self.every
                else:
                    self.sample()
            except Exception:
                pass
            self._stop.wait(self.tick)

    def start(self) -> Watch:
        self._thread = threading.Thread(target=self._run, name="vinc-memwatch", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


def interval_from_env(env) -> float | None:
    raw = str(env.get("VINC_MEMWATCH", "")).strip().lower()
    if raw in _OFF:
        return None
    if raw in _ON:
        return float(env.get("VINC_MEMWATCH_EVERY_S") or 60)
    try:
        every = float(raw)
    except ValueError:
        return None
    return every if every > 0 else None


def start_from_env(env=None, **kw) -> Watch | None:
    global _WATCH
    env = os.environ if env is None else env
    every = interval_from_env(env)
    if every is None or not os.path.isdir(kw.get("proc_root", "/proc")):
        return None
    tick = float(env.get("VINC_MEMWATCH_TICK_S") or 2)
    with _LOCK:
        if _WATCH is None:
            _WATCH = Watch(every=every, tick=min(tick, every), **kw).start()
        return _WATCH


def stop() -> None:
    global _WATCH
    with _LOCK:
        w, _WATCH = _WATCH, None
    if w is not None:
        w.stop()


def current() -> Watch | None:
    return _WATCH


@contextmanager
def phase(name: str, **fields):
    w = _WATCH
    if w is None:
        yield dict(fields)
        return
    with w.phase(name, **fields) as note:
        yield note
