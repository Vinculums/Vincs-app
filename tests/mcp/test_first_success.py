import base64
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote
from uuid import uuid4

import pytest

from vinc_mcp import edverify, first_success
from vinc_mcp.http_server import MCPHTTPApp, _owner_tag, make_server
from vinc_mcp.hub_state import Store
from vinc_mcp.owner_tag import owner_tag

SEED = bytes(range(32))
A = "0191f0aa-1111-7abc-8def-0123456789ab"
B = "0191f0aa-3333-7abc-8def-0123456789ab"
OWNER_A, OWNER_B = f"user:{A}", f"user:{B}"
KEYS = {"vinc_sk_a": OWNER_A, "vinc_sk_b": OWNER_B}
D, E, OTHER = "decision:ship-it", "decision:hold-it", "decision:unrelated"


def _read_reply(tool, nid):
    return {
        "vinc_node": {"kind": "node", "executed": True, "found": True, "node": {"id": nid, "title": "t"}},
        "vinc_search": {"kind": "search", "executed": True, "rows": [{"id": nid, "title": "t"}],
                        "has_more": False, "next_cursor": None},
        "vinc_brief": {"kind": "brief", "executed": True, "status": "ok", "query": "q",
                       "candidates": [{"id": nid, "cite_id": nid}], "grounds": []},
        "vinc_decide": {"kind": "decide", "executed": True, "found": True, "topic": "t",
                        "nodes": [{"id": nid}], "edges": [], "conflicts": []},
        "vinc_neighbors": {"kind": "neighbors", "executed": True, "found": True, "node": nid,
                           "neighbors": [], "by_rel": {}, "count": 0},
    }[tool]


_PATHS = {"/node": "vinc_node", "/search": "vinc_search", "/brief": "vinc_brief",
          "/decide": "vinc_decide", "/neighbors": "vinc_neighbors"}


class Sidecar:
    owner = "user:local"

    def __init__(self):
        self.changes = []
        self.read_id = D
        self.read_override = None
        self.fail_reads = False
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path))
        if path == "/ingest/fragment":
            return {"executed": True, "merged": {"nodes": {"created": 1, "matched": 0}},
                    "stored": [], "changes": list(self.changes)}
        if path in _PATHS:
            if self.fail_reads:
                raise ConnectionError("sidecar unreachable")
            if self.read_override is not None:
                return dict(self.read_override)
            return _read_reply(_PATHS[path], self.read_id)
        return {"executed": True, "rows": []}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Hub:
    def __init__(self, path):
        self.sidecar = Sidecar()
        self.store = Store(path)
        self.app = MCPHTTPApp(self.sidecar, verify_key=lambda token, team=None: (
            {"owner": KEYS[token], "scope": "full", "plan": "free"} if token in KEYS else None),
            account_public=edverify.secret_to_public(SEED), store=self.store)
        self.clock, self.lines = Clock(), []
        self.app.first_success = first_success.Tracker(self.store, clock=self.clock, emit=self.lines.append)
        self.server = make_server(self.app, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.store.close()

    def web_write(self, owner_uuid=A, *, change="created", nid=D, kind="decision", **claims):
        self.sidecar.changes = [{"id": nid, "kind": kind, "change": change}]
        args = {"nodes": [{"id": nid, "type": kind, "title": "x"}]}
        raw = json.dumps(args).encode()
        now = int(time.time())
        payload = {"typ": "proxy", "iss": "account", "aud": "mcp", "sub": owner_uuid,
                   "op": "ingest-fragment", "scope": "full", "iat": now, "exp": now + 60,
                   "jti": uuid4().hex, "via": "session",
                   "bh": base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()}
        payload.update(claims)
        payload = {k: v for k, v in payload.items() if v is not None}
        return self.app.graph_owner_request(edverify.sign_assertion(SEED, payload), args, raw_body=raw)

    def _http(self, method, path, body=None, key="vinc_sk_a"):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + key})
        try:
            resp = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as exc:
            resp = exc
        with resp:
            return resp.status, json.loads(resp.read() or b"null")

    def mcp(self, tool, args, key="vinc_sk_a"):
        status, body = self._http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                   "params": {"name": tool, "arguments": args}}, key)
        assert status == 200, body
        return body

    def mcp_read(self, tool="vinc_node", key="vinc_sk_a"):
        args = {"vinc_node": {"node_id": D}, "vinc_search": {"query": "ship"},
                "vinc_brief": {"query": "ship"}, "vinc_decide": {"topic": "concept:ship"},
                "vinc_neighbors": {"node": D}}[tool]
        return self.mcp(tool, args, key)

    def rest_read(self, tool="vinc_node", key="vinc_sk_a"):
        method, path, body = {
            "vinc_node": ("GET", "/v1/nodes/" + quote(D, safe=""), None),
            "vinc_neighbors": ("GET", "/v1/nodes/" + quote(D, safe="") + "/neighbors", None),
            "vinc_search": ("POST", "/v1/search", {"query": "ship"}),
            "vinc_brief": ("POST", "/v1/brief", {"query": "ship"}),
            "vinc_decide": ("GET", "/v1/decide?topic=concept%3Aship", None),
        }[tool]
        return self._http(method, path, body, key)

    def rows(self):
        return self.store.first_success_rows()

    def signals(self):
        return [l for l in self.lines if l.startswith("[signal]")]


@pytest.fixture
def hub(tmp_path):
    h = Hub(str(tmp_path / "oauth.db"))
    try:
        yield h
    finally:
        h.close()


def _pair(hub, after_s, read=None):
    hub.web_write()
    hub.clock.t += after_s
    (read or hub.mcp_read)()


def test_read_within_ten_minutes_records_one_row_and_one_line(hub):
    _pair(hub, 599)
    assert [(r["owner_tag"], r["elapsed_s"]) for r in hub.rows()] == [(owner_tag(OWNER_A), 599)]
    assert hub.signals() == [f"[signal] first_success owner={owner_tag(OWNER_A)} elapsed_s=599"]
    assert not any(D in line for line in hub.lines)


def test_six_hundred_seconds_is_inside_the_window(hub):
    _pair(hub, 600)
    assert [r["elapsed_s"] for r in hub.rows()] == [600]


def test_six_hundred_and_one_seconds_is_outside(hub):
    _pair(hub, 601)
    assert hub.rows() == [] and hub.signals() == []


def test_elapsed_seconds_are_floored(hub):
    _pair(hub, 59.9)
    assert [r["elapsed_s"] for r in hub.rows()] == [59]


def test_a_newer_write_of_the_same_decision_moves_the_start(hub):
    hub.web_write()
    hub.clock.t += 500
    hub.web_write(change="updated")
    hub.clock.t += 200
    hub.mcp_read()
    assert [r["elapsed_s"] for r in hub.rows()] == [200]


def test_second_success_in_the_same_space_is_not_counted(hub):
    _pair(hub, 10)
    hub.sidecar.read_id = E
    hub.web_write(nid=E, change="updated")
    hub.clock.t += 30
    hub.mcp_read()
    assert len(hub.rows()) == 1 and len(hub.signals()) == 1


def test_second_success_after_a_restart_is_not_counted(tmp_path):
    path = str(tmp_path / "oauth.db")
    first = Hub(path)
    try:
        _pair(first, 10)
        assert len(first.signals()) == 1
    finally:
        first.close()
    second = Hub(path)
    try:
        _pair(second, 10)
        assert len(second.rows()) == 1
        assert second.signals() == []
    finally:
        second.close()


def test_row_survives_through_the_snapshot(tmp_path):
    snap = str(tmp_path / "snap" / "oauth.db")
    store = Store(str(tmp_path / "work.db"), snapshot=snap)
    assert store.record_first_success(owner_tag(OWNER_A), 42, now=5.0)
    store.close()
    restored = Store(str(tmp_path / "fresh.db"), snapshot=snap)
    try:
        assert restored.restore_state == "restored"
        assert restored.first_success_rows() == [{"owner_tag": owner_tag(OWNER_A), "at": 5.0, "elapsed_s": 42}]
    finally:
        restored.close()


@pytest.mark.parametrize("via", [None, "key", "background"])
def test_only_session_proxy_writes_are_a_person(hub, via):
    hub.web_write(via=via)
    hub.clock.t += 10
    hub.mcp_read()
    assert hub.rows() == []
    hub.web_write(via="session")
    hub.clock.t += 10
    hub.mcp_read()
    assert len(hub.rows()) == 1


def test_mcp_writes_are_not_counted(hub):
    hub.sidecar.changes = [{"id": D, "kind": "decision", "change": "created"}]
    hub.mcp("vinc_ingest", {"nodes": [{"id": D, "type": "decision", "title": "x"}]})
    assert ("POST", "/ingest/fragment") in hub.sidecar.calls
    hub.clock.t += 10
    hub.mcp_read()
    assert hub.rows() == []


def test_mcp_overwrite_after_a_person_write_still_pairs_with_the_person(hub):
    hub.web_write()
    hub.clock.t += 5
    hub.mcp("vinc_ingest", {"nodes": [{"id": D, "type": "decision", "title": "y"}]})
    hub.clock.t += 5
    hub.mcp_read()
    assert [r["elapsed_s"] for r in hub.rows()] == [10]


@pytest.mark.parametrize("change, counted", [("created", True), ("updated", True), ("unchanged", False)])
def test_no_op_writes_are_not_counted(hub, change, counted):
    hub.web_write(change=change)
    hub.clock.t += 10
    hub.mcp_read()
    assert len(hub.rows()) == (1 if counted else 0)


def test_only_decisions_open_the_window(hub):
    hub.web_write(kind="concept")
    hub.clock.t += 10
    hub.mcp_read()
    assert hub.rows() == []


@pytest.mark.parametrize("reply", [
    {"kind": "node", "executed": True, "found": False, "node": None},
    {"kind": "node", "executed": False, "error": "store_busy", "node": {"id": D}},
    {"kind": "neighbors", "executed": True, "found": False, "node": D, "error": f"unknown node: {D}",
     "candidates": [{"id": D}]},
])
def test_failed_or_missing_reads_are_not_counted(hub, reply):
    hub.web_write()
    hub.clock.t += 10
    hub.sidecar.read_override = reply
    hub.mcp_read()
    hub.rest_read()
    assert hub.rows() == []


def test_a_read_that_raises_is_not_counted(hub):
    hub.web_write()
    hub.clock.t += 10
    hub.sidecar.fail_reads = True
    hub.mcp_read()
    status, _ = hub.rest_read()
    assert status >= 500
    assert hub.rows() == []


TOOLS = ["vinc_node", "vinc_brief", "vinc_decide", "vinc_search", "vinc_neighbors"]


@pytest.mark.parametrize("route", ["mcp", "rest"])
@pytest.mark.parametrize("tool", TOOLS)
def test_each_read_counts_only_with_the_id_in_its_answer(hub, route, tool):
    read = (lambda: hub.mcp_read(tool)) if route == "mcp" else (lambda: hub.rest_read(tool))
    hub.web_write()
    hub.clock.t += 10
    hub.sidecar.read_id = OTHER
    if tool == "vinc_neighbors":
        hub.sidecar.read_override = {**_read_reply(tool, OTHER), "neighbors": [{"id": OTHER, "rel": "x"}]}
    read()
    assert hub.rows() == []
    hub.sidecar.read_override = None
    hub.sidecar.read_id = D
    read()
    assert len(hub.rows()) == 1 and len(hub.signals()) == 1


def test_other_tools_are_not_reads(hub):
    hub.web_write()
    hub.clock.t += 10
    hub.mcp("vinc_ingest", {"nodes": [{"id": D, "type": "decision", "title": "x"}]})
    hub.mcp("vinc_edges", {"node": D})
    assert hub.rows() == []


def test_only_the_twelve_character_tag_is_kept(hub, capsys):
    _pair(hub, 10)
    tag = owner_tag(OWNER_A)
    assert len(tag) == 12 and tag != OWNER_A and A not in tag
    assert tag == _owner_tag(OWNER_A)
    (row,) = hub.rows()
    assert set(row) == {"owner_tag", "at", "elapsed_s"}
    assert all(A not in str(v) for v in row.values())
    (line,) = hub.signals()
    assert A not in line and D not in line
    out = capsys.readouterr().out
    assert A not in out and D not in out


def test_restart_between_write_and_read_loses_the_pair_quietly(tmp_path):
    path = str(tmp_path / "oauth.db")
    first = Hub(path)
    try:
        first.web_write()
    finally:
        first.close()
    second = Hub(path)
    try:
        assert any("window starts empty" in l for l in second.lines)
        second.clock.t += 10
        second.mcp_read()
        assert second.rows() == [] and second.signals() == []
    finally:
        second.close()


def test_purge_owner_removes_the_tag_row_only(hub):
    _pair(hub, 10)
    hub.store.record_first_success(owner_tag(OWNER_B), 20)
    out = hub.store.purge_owner(OWNER_A)
    assert out["first_success"] == 1
    assert [r["owner_tag"] for r in hub.rows()] == [owner_tag(OWNER_B)]


def test_no_line_when_the_insert_added_nothing(hub):
    assert hub.store.record_first_success(owner_tag(OWNER_A), 1) is True
    assert hub.store.record_first_success(owner_tag(OWNER_A), 2) is False
    _pair(hub, 10)
    assert hub.signals() == []
    assert [r["elapsed_s"] for r in hub.rows()] == [1]


def test_a_failing_line_does_not_fail_the_read(hub):
    def broken(line):
        if line.startswith("[signal]"):
            raise OSError("stdout closed")
    hub.app.first_success._emit = broken
    hub.web_write()
    hub.clock.t += 10
    status, body = hub.rest_read()
    assert status == 200 and body["node"]["id"] == D
    assert len(hub.rows()) == 1


def test_a_failing_store_does_not_fail_the_read(hub, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(hub.store, "record_first_success", broken)
    hub.web_write()
    hub.clock.t += 10
    status, _ = hub.rest_read()
    reply = hub.mcp_read()
    assert status == 200 and not reply["result"].get("isError")
    assert any(l == "[first-success] read not noted: RuntimeError" for l in hub.lines)


def test_desktop_writes_that_skip_the_hub_are_not_counted(hub):
    hub.clock.t += 10
    hub.mcp_read()
    hub.rest_read()
    assert hub.rows() == []


def test_a_read_in_another_space_is_not_counted(hub):
    hub.web_write()
    hub.clock.t += 10
    hub.mcp_read(key="vinc_sk_b")
    hub.rest_read(key="vinc_sk_b")
    assert hub.rows() == []
    hub.mcp_read(key="vinc_sk_a")
    assert [r["owner_tag"] for r in hub.rows()] == [owner_tag(OWNER_A)]


def test_window_caps_drop_the_oldest_and_say_so(hub, monkeypatch):
    monkeypatch.setattr(first_success, "MAX_PER_SPACE", 2)
    for nid in (D, E, OTHER):
        hub.web_write(nid=nid)
    assert hub.app.first_success.evicted == 1
    assert any(l == "[first-success] window full: dropped 1 pending write(s)" for l in hub.lines)
    hub.clock.t += 10
    hub.mcp_read()
    assert hub.rows() == []
