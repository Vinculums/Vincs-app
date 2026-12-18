# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import jobs as jobs_mod  # noqa: E402
from api import routes  # noqa: E402
from api import server as sidecar  # noqa: E402
from api.auth import SessionAuth  # noqa: E402
from api.jobs import JobQueue  # noqa: E402
from store import graph_access  # noqa: E402
from store.config import load_config  # noqa: E402
from vinc_mcp import edverify as ev  # noqa: E402
from vinc_mcp import http_server as hub  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402

SIDECAR_TOKEN = "sidecar-session-token"
ACCT_SEED = bytes((i * 7 + 3) & 0xFF for i in range(32))
PREFIX = graph_access.Wire.LOG_PREFIX + " "
WAIT_S = 0.25
ACK_S = 0.15


class _Clock:
    def __init__(self, start: float = 0.0) -> None:
        self._now = start
        self._lock = threading.Lock()

    def __call__(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> None:
        with self._lock:
            self._now += seconds


class _FakeTime:
    def __init__(self, clock: _Clock) -> None:
        self._clock = clock

    def perf_counter(self) -> float:
        return self._clock()

    def __getattr__(self, name: str):
        return getattr(time, name)


def _serve(httpd):
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return thread


def _post(base, op, args, *, seed=ACCT_SEED):
    raw = json.dumps(args).encode()
    now = int(time.time())
    payload = {"typ": "proxy", "iss": "account", "aud": "mcp", "sub": "alice", "op": op,
               "iat": now, "exp": now + 120, "jti": uuid.uuid4().hex,
               "bh": base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()}
    req = urllib.request.Request(
        base + "/internal/graph-owner", data=raw, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Vinc-Assertion": ev.sign_assertion(seed, payload)})
    try:
        resp = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        resp = exc
    with resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _lines(text):
    return [json.loads(line[len(PREFIX):]) for line in text.splitlines()
            if line.startswith(PREFIX)]


@pytest.fixture
def stack(tmp_path, monkeypatch):
    clock = _Clock()
    fake_time = _FakeTime(clock)
    monkeypatch.setattr(jobs_mod, "time", fake_time)
    monkeypatch.setattr(hub, "time", fake_time)
    on_queued = []

    def ack(job, result):
        if job.kind != "blocker":
            clock.advance(ACK_S)
        if result.get("deleted") == "concept:uncertain":
            raise RuntimeError("commit uncertain")

    def route_post(app, path, body):
        if path == "/delete":
            hook = on_queued.pop(0) if on_queued else None
            return 200, app.jobs.run_sync("delete", lambda: {"deleted": body.get("node")},
                                          on_queued=hook)
        return 404, {"error": "no such route"}

    def route_get(app, path, params):
        return 200, {"read": path}

    monkeypatch.setattr(routes, "route_post", route_post)
    monkeypatch.setattr(routes, "route_get", route_get)
    jobs = JobQueue(on_before_done=ack)
    app = sidecar.VincApp(load_config({"data_dir": str(tmp_path / "db")}), store=None,
                          auth=SessionAuth(SIDECAR_TOKEN), jobs=jobs, quiet_boot=True)
    side = sidecar.make_server(app)
    side_thread = _serve(side)
    side_base = f"http://127.0.0.1:{side.server_address[1]}"
    hub_app = hub.MCPHTTPApp(Bridge(base=side_base, token=SIDECAR_TOKEN, owner="user:local"),
                             static_token="t", account_public=ev.secret_to_public(ACCT_SEED))
    front = hub.make_server(hub_app, "127.0.0.1", 0)
    front_thread = _serve(front)
    yield {"app": app, "hub": f"http://127.0.0.1:{front.server_address[1]}",
           "side": side_base, "hub_app": hub_app, "clock": clock, "on_queued": on_queued}
    for httpd, thread in ((front, front_thread), (side, side_thread)):
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    jobs.shutdown(drain=True)


def test_a_successful_write_logs_op_status_queue_wait_and_run_time(stack, capsys):
    blocker_started = threading.Event()
    delete_queued = threading.Event()

    def hold_queue():
        blocker_started.set()
        assert delete_queued.wait(timeout=5)
        stack["clock"].advance(WAIT_S)
        return {}

    stack["on_queued"].append(lambda _job: delete_queued.set())
    blocker = stack["app"].jobs.submit("blocker", hold_queue)
    assert blocker_started.wait(timeout=5)
    status, out = _post(stack["hub"], "delete", {"node": "concept:x"})
    assert (status, out) == (200, {"deleted": "concept:x"})
    (line,) = _lines(capsys.readouterr().out)
    assert (line["op"], line["status"]) == ("delete", 200)
    assert line["wait_ms"] == WAIT_S * 1000
    assert line["run_ms"] == ACK_S * 1000
    assert line["wait_ms"] != line["run_ms"]
    assert line["total_ms"] == (WAIT_S + ACK_S) * 1000
    assert blocker.status == "done"


def test_a_read_is_logged_without_queue_numbers(stack, capsys):
    status, out = _post(stack["hub"], "view", {})
    assert (status, out) == (200, {"read": "/view"})
    (line,) = _lines(capsys.readouterr().out)
    assert (line["op"], line["status"], line["wait_ms"], line["run_ms"]) == ("view", 200, None, None)
    assert line["total_ms"] >= 0.0


def test_a_write_whose_ack_failed_reports_the_sidecar_status_and_its_run_time(stack, capsys):
    status, out = _post(stack["hub"], "delete", {"node": "concept:uncertain"})
    cap = capsys.readouterr()
    assert status == 200 and out["error"] == "internal_error" and out.get("request_id")
    assert "commit uncertain" in cap.err
    (line,) = _lines(cap.out)
    assert (line["op"], line["status"]) == ("delete", 500)
    assert line["run_ms"] >= ACK_S * 1000 - 10


def test_the_line_carries_no_request_material(stack, capsys):
    _post(stack["hub"], "delete", {"node": "concept:secret-node"})
    out = capsys.readouterr().out
    (line,) = _lines(out)
    assert sorted(line) == ["op", "run_ms", "status", "total_ms", "wait_ms"]
    raw = next(row for row in out.splitlines() if row.startswith(PREFIX))
    for material in ("concept:secret-node", "user:alice", "alice"):
        assert material not in raw


def test_a_refused_call_leaves_no_access_line(stack, capsys):
    status, _ = _post(stack["hub"], "delete", {"node": "concept:x"}, seed=bytes(range(32)))
    assert status == 401
    assert _lines(capsys.readouterr().out) == []


def test_an_unreachable_sidecar_leaves_the_existing_error_line_and_no_access_line(stack, capsys):
    stack["hub_app"].bridge.base = "http://127.0.0.1:1"
    status, _ = _post(stack["hub"], "view", {})
    out = capsys.readouterr().out
    assert status == 502
    assert "[graph-owner] sidecar unreachable" in out
    assert _lines(out) == []


def test_the_sidecar_answers_a_write_with_the_timing_header_and_a_read_without(stack):
    def get(path):
        req = urllib.request.Request(stack["side"] + path,
                                     headers={"Authorization": "Bearer " + SIDECAR_TOKEN})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.headers.get("Server-Timing")

    def post(path, body):
        req = urllib.request.Request(
            stack["side"] + path, data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": "Bearer " + SIDECAR_TOKEN,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.headers.get("Server-Timing")

    assert get("/view") is None
    timing = post("/delete", {"node": "concept:x", "owner": "user:a"})
    wait_ms, run_ms = graph_access.parse(timing)
    assert wait_ms >= 0.0 and run_ms >= ACK_S * 1000 - 10


def test_the_header_parser_takes_only_bounded_finite_numbers():
    assert graph_access.parse("write_wait;dur=1.5, write_run;dur=20") == (1.5, 20.0)
    assert graph_access.parse("sidecar;dur=3, write_wait;dur=1.5, write_run;dur=20") == (1.5, 20.0)
    for bad in (None, "", "write_wait;dur=1", "write_wait;dur=nan, write_run;dur=1",
                "write_wait;dur=-1, write_run;dur=1", "write_wait;dur=1, write_run;dur=inf",
                "write_wait;dur=x, write_run;dur=1", 7):
        assert graph_access.parse(bad) is None, bad


def test_jobs_outside_a_captured_request_record_nothing():
    jobs = JobQueue()
    try:
        assert jobs.run_sync("write", lambda: {"ok": True}) == {"ok": True}
        assert graph_access.header() == ""
    finally:
        jobs.shutdown(drain=True)


def test_one_request_that_runs_two_jobs_adds_their_times(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(jobs_mod, "time", _FakeTime(clock))
    jobs = JobQueue(on_before_done=lambda job, result: clock.advance(0.05))
    try:
        with graph_access.capture() as access:
            jobs.run_sync("a", lambda: {})
            jobs.run_sync("b", lambda: {})
        assert access.run_ms == pytest.approx(100.0)
        assert access.wait_ms == 0.0
    finally:
        jobs.shutdown(drain=True)
