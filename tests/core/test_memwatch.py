from __future__ import annotations

import json
import os
import threading

import pytest

from store import memwatch

MIB = 1024 * 1024

STATUS = """Name:\tpython
Umask:\t0022
State:\tS (sleeping)
Pid:\t42
VmPeak:\t 9000000 kB
VmHWM:\t 2097152 kB
VmRSS:\t 1048576 kB
RssAnon:\t  786432 kB
RssFile:\t  262144 kB
RssShmem:\t       0 kB
Threads:\t9
"""


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def add_proc(root, pid, argv, rss_kb, hwm_kb, anon_kb=None):
    d = root / str(pid)
    write(d / "cmdline", "\0".join(argv) + "\0")
    anon = rss_kb if anon_kb is None else anon_kb
    write(d / "status", f"Name:\tx\nPid:\t{pid}\nVmHWM:\t{hwm_kb} kB\nVmRSS:\t{rss_kb} kB\n"
                        f"RssAnon:\t{anon} kB\n")


def cgroup_v2(root, current, peak, limit="max", oom_kill=0):
    write(root / "memory.current", f"{current}\n")
    write(root / "memory.peak", f"{peak}\n")
    write(root / "memory.max", f"{limit}\n")
    write(root / "memory.events", f"low 0\nhigh 0\nmax 3\noom 1\noom_kill {oom_kill}\n")
    write(root / "memory.stat", f"anon {current // 2}\nfile {current // 4}\nkernel 0\n")


@pytest.fixture
def hub(tmp_path):
    proc = tmp_path / "proc"
    cg = tmp_path / "cg"
    write(proc / "self" / "cgroup", "0::/\n")
    add_proc(proc, 1, ["/bin/sh", "/docker-entrypoint.sh"], 2048, 4096)
    add_proc(proc, 10, ["python", "-m", "api.cli", "mcp", "serve-http", "--token", "s3cr3t-token"],
             200 * 1024, 210 * 1024)
    add_proc(proc, 11, ["python", "-m", "api.cli", "serve", "--host", "127.0.0.1",
                        "--token", "s3cr3t-token"], 900 * 1024, 1500 * 1024)
    add_proc(proc, 12, ["python", "-m", "vinc_rag.embed.worker", "--interval", "300"],
             1400 * 1024, 1450 * 1024)
    add_proc(proc, 13, ["curl", "-sS", "http://127.0.0.1:8787/node-mirror/rebuild"], 8 * 1024, 8 * 1024)
    add_proc(proc, 14, ["sh", "-c", "sleep 5"], 1024, 1024)
    cgroup_v2(cg, 2500 * MIB, 4230 * MIB, limit=str(8 * 1024 * MIB))
    return proc, cg


def make(hub, lines):
    proc, cg = hub
    return memwatch.Watch(proc_root=str(proc), cgroup_root=str(cg), every=60, tick=2,
                          emit=lines.append)


def test_parse_status_reads_rss_hwm_and_anon_in_bytes():
    got = memwatch.parse_status(STATUS)
    assert got == {"rss": 1048576 * 1024, "hwm": 2097152 * 1024, "anon": 786432 * 1024}


def test_parse_status_of_a_kernel_thread_is_empty():
    assert memwatch.parse_status("Name:\tkthreadd\nState:\tS (sleeping)\nPid:\t2\n") == {}


def test_parse_status_ignores_garbled_lines():
    assert memwatch.parse_status("VmRSS:\tnot-a-number kB\nVmHWM:\n\nVmRSS 12 kB\n") == {}


@pytest.mark.parametrize("argv,role", [
    (["python", "-m", "api.cli", "serve", "--host", "127.0.0.1"], "sidecar"),
    (["python", "-m", "api.cli", "mcp", "serve-http", "--host", "0.0.0.0"], "mcp"),
    (["python", "-m", "vinc_rag.embed.worker", "--interval", "300"], "embed"),
    (["python", "-m", "vinc_rag.embed.worker", "--serve-only"], "embed"),
    (["python", "-m", "api.cli", "migrate-dim", "--data", "/data/db"], "other"),
    (["curl", "-sS", "http://127.0.0.1:8787/health"], "other"),
    ([], "other"),
])
def test_classify_names_the_hub_processes(argv, role):
    assert memwatch.classify(argv) == role


def test_processes_name_roles_and_fold_the_rest(hub):
    proc, _ = hub
    got = memwatch.processes(str(proc))
    assert got["sidecar"] == {"pid": 11, "rss": 900 * MIB, "hwm": 1500 * MIB, "anon": 900 * MIB}
    assert got["embed"]["rss"] == 1400 * MIB
    assert got["mcp"]["pid"] == 10
    assert got["entrypoint"]["pid"] == 1
    assert got["other"] == {"n": 2, "rss": 9 * MIB}


def test_processes_skip_a_process_that_vanished(hub):
    proc, _ = hub
    (proc / "13" / "status").unlink()
    got = memwatch.processes(str(proc))
    assert got["other"] == {"n": 1, "rss": 1 * MIB}


def test_a_second_process_of_one_role_keeps_its_own_key(hub):
    proc, _ = hub
    add_proc(proc, 20, ["python", "-m", "api.cli", "serve", "--port", "8787"], 100 * 1024, 100 * 1024)
    got = memwatch.processes(str(proc))
    assert got["sidecar"]["pid"] == 11
    assert got["sidecar:20"]["rss"] == 100 * MIB


def test_cgroup_v2_reads_current_peak_limit_and_oom_kills(hub):
    _, cg = hub
    got = memwatch.Cgroup.find(str(cg), "/nonexistent").read()
    assert got == {"current": 2500 * MIB, "peak": 4230 * MIB, "limit": 8192 * MIB,
                   "oom_kill": 0, "anon": 1250 * MIB, "file": 625 * MIB}


def test_cgroup_v2_unlimited_has_no_limit(tmp_path):
    cgroup_v2(tmp_path, 10 * MIB, 20 * MIB, limit="max")
    assert memwatch.Cgroup.find(str(tmp_path), "/nonexistent").read()["limit"] is None


def test_cgroup_v2_follows_the_path_in_proc_self_cgroup(tmp_path):
    cgroup_v2(tmp_path / "kubepods" / "pod1", 30 * MIB, 40 * MIB)
    write(tmp_path / "self" / "cgroup", "0::/kubepods/pod1\n")
    got = memwatch.Cgroup.find(str(tmp_path), str(tmp_path / "self" / "cgroup")).read()
    assert got["current"] == 30 * MIB


def test_cgroup_v1_reads_usage_and_max_usage(tmp_path):
    m = tmp_path / "memory"
    write(m / "memory.usage_in_bytes", f"{100 * MIB}\n")
    write(m / "memory.max_usage_in_bytes", f"{300 * MIB}\n")
    write(m / "memory.limit_in_bytes", "9223372036854771712\n")
    write(m / "memory.oom_control", "oom_kill_disable 0\nunder_oom 0\noom_kill 2\n")
    write(m / "memory.stat", f"cache {10 * MIB}\nrss {80 * MIB}\ntotal_rss {80 * MIB}\n")
    got = memwatch.Cgroup.find(str(tmp_path), "/nonexistent").read()
    assert got == {"current": 100 * MIB, "peak": 300 * MIB, "limit": None, "oom_kill": 2,
                   "anon": 80 * MIB, "file": 10 * MIB}


def test_no_cgroup_reads_nothing(tmp_path):
    assert memwatch.Cgroup.find(str(tmp_path), "/nonexistent") is None


def test_sample_line_is_one_json_line_with_a_marker_and_no_secrets(hub):
    lines = []
    w = make(hub, lines)
    w.sample()
    w.report()
    assert len(lines) == 1
    text = memwatch.format_line(lines[0])
    assert text.startswith("memwatch: {") and "\n" not in text
    assert "s3cr3t" not in text and "--token" not in text
    rec = json.loads(text[len("memwatch: "):])
    assert rec["kind"] == "sample"
    assert rec["cg"]["cur_mib"] == 2500
    assert rec["cg"]["max_seen_mib"] == 2500
    assert rec["cg"]["peak_mib"] == 4230
    assert rec["cg"]["limit_mib"] == 8192
    assert rec["cg"]["oom_kill"] == 0
    assert rec["procs"]["sidecar"] == {"pid": 11, "rss_mib": 900, "rss_max_mib": 900,
                                       "hwm_mib": 1500, "anon_mib": 900}
    assert rec["procs"]["other"] == {"n": 2, "rss_mib": 9}
    assert rec["top"] == "embed"
    assert rec["phases"] == []


def test_sample_line_keeps_the_highest_tick_of_its_window(hub):
    proc, cg = hub
    lines = []
    w = make(hub, lines)
    w.sample()
    cgroup_v2(cg, 3900 * MIB, 4230 * MIB)
    add_proc(proc, 11, ["python", "-m", "api.cli", "serve"], 2600 * 1024, 2600 * 1024)
    w.sample()
    cgroup_v2(cg, 2400 * MIB, 4230 * MIB)
    add_proc(proc, 11, ["python", "-m", "api.cli", "serve"], 950 * 1024, 2600 * 1024)
    w.sample()
    w.report()
    rec = lines[0]
    assert rec["cg"]["cur_mib"] == 2400
    assert rec["cg"]["max_seen_mib"] == 3900
    assert rec["procs"]["sidecar"]["rss_mib"] == 950
    assert rec["procs"]["sidecar"]["rss_max_mib"] == 2600
    assert rec["top"] == "sidecar"
    w.sample()
    w.report()
    assert lines[1]["cg"]["max_seen_mib"] == 2400
    assert lines[1]["procs"]["sidecar"]["rss_max_mib"] == 950


def test_phase_writes_a_start_marker_and_a_high_water_summary(hub):
    proc, cg = hub
    lines = []
    w = make(hub, lines)
    with w.phase("mirror.colbert") as note:
        cgroup_v2(cg, 4100 * MIB, 4400 * MIB)
        add_proc(proc, 11, ["python", "-m", "api.cli", "serve"], 2700 * 1024, 2800 * 1024)
        w.sample()
        cgroup_v2(cg, 2600 * MIB, 4400 * MIB)
        add_proc(proc, 11, ["python", "-m", "api.cli", "serve"], 1000 * 1024, 2800 * 1024)
        note["rows"] = 1448
    start, end = lines
    assert start["kind"] == "phase_start" and start["phase"] == "mirror.colbert"
    assert start["cg"]["cur_mib"] == 2500
    assert end["kind"] == "phase_end" and end["phase"] == "mirror.colbert"
    assert end["ok"] is True
    assert end["rows"] == 1448
    assert end["cg"]["start_mib"] == 2500
    assert end["cg"]["end_mib"] == 2600
    assert end["cg"]["max_seen_mib"] == 4100
    assert end["cg"]["peak_start_mib"] == 4230
    assert end["cg"]["peak_end_mib"] == 4400
    side = end["procs"]["sidecar"]
    assert side == {"rss_start_mib": 900, "rss_end_mib": 1000, "rss_max_mib": 2700,
                    "hwm_start_mib": 1500, "hwm_end_mib": 2800}
    assert end["top"] == "sidecar"
    assert end["s"] >= 0


def test_a_failing_phase_is_summarised_and_the_error_still_raises(hub):
    lines = []
    w = make(hub, lines)
    with pytest.raises(ValueError):
        with w.phase("snapshot"):
            raise ValueError("boom")
    assert lines[-1]["kind"] == "phase_end" and lines[-1]["ok"] is False
    assert "boom" not in memwatch.format_line(lines[-1])


def test_overlapping_phases_each_keep_their_own_window(hub):
    _, cg = hub
    lines = []
    w = make(hub, lines)
    with w.phase("mirror.colbert"):
        cgroup_v2(cg, 3000 * MIB, 4230 * MIB)
        w.sample()
        with w.phase("snapshot"):
            assert w.sample()["phases"] == ["mirror.colbert", "snapshot"]
            cgroup_v2(cg, 3500 * MIB, 4230 * MIB)
        cgroup_v2(cg, 3800 * MIB, 4230 * MIB)
        w.sample()
    ends = {r["phase"]: r for r in lines if r["kind"] == "phase_end"}
    assert ends["snapshot"]["cg"]["start_mib"] == 3000
    assert ends["snapshot"]["cg"]["max_seen_mib"] == 3500
    assert ends["mirror.colbert"]["cg"]["max_seen_mib"] == 3800


def test_sample_line_names_the_running_phases(hub):
    lines = []
    w = make(hub, lines)
    with w.phase("snapshot"):
        w.sample()
        w.report()
    sample = [r for r in lines if r["kind"] == "sample"][0]
    assert sample["phases"] == ["snapshot"]


def test_module_phase_is_a_no_op_without_a_running_watch(monkeypatch):
    monkeypatch.setattr(memwatch, "_WATCH", None)
    with memwatch.phase("snapshot") as note:
        note["rows"] = 3
    assert memwatch.current() is None


def test_module_phase_reaches_the_running_watch(hub, monkeypatch):
    lines = []
    w = make(hub, lines)
    monkeypatch.setattr(memwatch, "_WATCH", w)
    with memwatch.phase("mirror.dense", rows=5):
        pass
    assert [r["kind"] for r in lines] == ["phase_start", "phase_end"]
    assert lines[1]["rows"] == 5


def test_a_watch_whose_emit_fails_does_not_break_the_phase(hub):
    def boom(_):
        raise OSError("stderr closed")
    proc, cg = hub
    w = memwatch.Watch(proc_root=str(proc), cgroup_root=str(cg), emit=boom)
    with w.phase("snapshot"):
        w.sample()
    w.report()


@pytest.mark.parametrize("value,every", [
    ("", None), ("off", None), ("0", None), ("no", None),
    ("on", 60.0), ("1", 60.0), ("true", 60.0), ("30", 30.0), ("junk", None),
])
def test_interval_from_env(value, every):
    assert memwatch.interval_from_env({"VINC_MEMWATCH": value}) == every


def test_interval_from_env_unset_is_off():
    assert memwatch.interval_from_env({}) is None


def test_start_from_env_is_off_by_default(monkeypatch):
    monkeypatch.setattr(memwatch, "_WATCH", None)
    assert memwatch.start_from_env({}) is None
    assert memwatch.current() is None


def test_start_from_env_runs_the_thread_and_stop_ends_it(hub, monkeypatch):
    proc, cg = hub
    lines = []
    monkeypatch.setattr(memwatch, "_WATCH", None)
    got = threading.Event()

    def emit(rec):
        lines.append(rec)
        got.set()
    w = memwatch.start_from_env({"VINC_MEMWATCH": "on", "VINC_MEMWATCH_TICK_S": "0.01",
                                 "VINC_MEMWATCH_EVERY_S": "0.02"},
                                proc_root=str(proc), cgroup_root=str(cg), emit=emit)
    try:
        assert w is memwatch.current()
        assert got.wait(5)
    finally:
        memwatch.stop()
    assert memwatch.current() is None
    assert lines[0]["kind"] == "sample"


@pytest.mark.skipif(not os.path.exists("/proc/self/status"), reason="needs Linux /proc")
def test_the_real_proc_of_this_process_parses():
    with open("/proc/self/status", encoding="utf-8") as f:
        got = memwatch.parse_status(f.read())
    assert got["rss"] > 0 and got["hwm"] >= got["rss"]


def test_hub_mirror_steps_and_snapshots_write_phase_lines(hub, monkeypatch):
    from types import SimpleNamespace

    from api import node_mirror
    from api.server import VincApp
    lines = []
    monkeypatch.setattr(memwatch, "_WATCH", make(hub, lines))
    monkeypatch.delenv("VINC_EMBED_ENCODE", raising=False)
    parts = {"jobs": None, "reader": None, "store": None, "lock": threading.Lock(),
             "unavailable": dict}
    code, _ = node_mirror.rebuild_dense({}, **parts)
    node_mirror.rebuild_colbert({}, **parts)
    VincApp._maybe_snapshot(SimpleNamespace(store=None, _snapshots=SimpleNamespace(done=len),
                                            _snapshot_lock=threading.Lock(), _closing=threading.Event()),
                            force=True)
    ends = [r for r in lines if r["kind"] == "phase_end"]
    assert [r["phase"] for r in ends] == ["mirror.dense", "mirror.colbert", "snapshot"]
    assert ends[0]["http"] == code == 503
    assert ends[1]["rows"] == 0 and ends[1]["ok_fill"] is False
    assert ends[2]["state"] == "off" and ends[2]["forced"] is True


def test_the_hub_entrypoint_turns_the_watch_on():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[2] / "packaging" / "docker-entrypoint.sh").read_text(
        encoding="utf-8")
    assert ': "${VINC_MEMWATCH:=on}"' in text and "export VINC_MEMWATCH" in text
