# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import json
import os
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from store import run_state  # noqa: E402
from vinc_mcp import modern, run_protocol, run_tasks, tools  # noqa: E402
from test_run_state_entrances import (  # noqa: E402,F401
    KEY, OWNER, PLAIN, ROLE, Hub, _episode, _push, _stamp, hub)

_DROP = object()


def _nested(depth: int):
    value = "x"
    for _ in range(depth):
        value = [value, [1]]
    return value


SHAPES = {
    "missing": _DROP, "null": None, "empty-text": "", "text": "x", "zero": 0, "minus-one": -1,
    "fraction": 1.5, "nan": float("nan"), "inf": float("inf"), "-inf": float("-inf"),
    "true": True, "empty-list": [], "text-list": ["x"], "empty-dict": {}, "dict": {"a": 1},
    "nested-list": _nested(6), "json-object-text": '{"a": 1}', "long-text": "A" * 100_000,
}
_EVERY = ("missing", "null", "text", "nan")
_ONLY = {
    "dict": ("role", "run_id", "approved", "answered_actions", "pending", "used"),
    "inf": ("used",), "-inf": ("used",), "long-text": ("run_id",),
}
FULL = os.environ.get("VINC_RUN_PROPERTY_FULL") == "1"


def _shapes(path: str) -> list[str]:
    if FULL:
        return list(SHAPES)
    head = path.split(".")[0]
    return [name for name in SHAPES
            if name in _EVERY or path in _ONLY.get(name, ()) or head in _ONLY.get(name, ())]


PATHS = (list(run_state.PROPS) + [f"pending.{k}" for k in run_state.PENDING_PROPS]
         + [f"used.{k}" for k in run_protocol.USAGE_KEYS])
HELD_PATHS = [p for p in PATHS if p.split(".")[0] not in
              run_state.STATE_KEYS + run_state.ROLE_KEYS + run_state.CARD_KEYS]
ACTIONS = ("vinc_runs list", "vinc_runs run", "vinc_run_start", "vinc_run_submit output",
           "tasks/get", "tasks/cancel", "events feed", "notification payload",
           "vinc_run_submit answer decline", "vinc_run_submit answer approve")
_TASKS = {"extensions": {run_tasks.EXTENSION: {}}}
_LIMIT = 200


def _set(props: dict, path: str, value) -> dict:
    head, _, tail = path.partition(".")
    target = props
    if tail:
        inner = props.get(head)
        target = props[head] = dict(inner) if isinstance(inner, dict) else {}
        head = tail
    if value is _DROP:
        target.pop(head, None)
    else:
        target[head] = copy.deepcopy(value)
    return props


def _unseen_props(run_id: str) -> dict:
    now = _stamp(0)
    return {"run_id": run_id, "role": ROLE, "task": "Review the change.", "outcome": "waiting",
            "step": 1, "state": "waiting", "asks": 1, "last_asked_at": now, "started_at": now,
            "host": "device-cli 1.0", "subject": "PR 12", "used": {"tool_calls": 1},
            "cited_ids": ["concept:x"], "capabilities_used": ["github.pr.read"],
            "capability_flags": [{"id": "github.pr.merge", "flag": "denied", "step": 1}],
            "pending": {"actions": ["notify"], "checks": [], "kind": "ask_first",
                        "asked_at": now, "expires_at": _stamp(3600),
                        "requests": [{"action": "notify", "reason": "r", "kind": "ask_first"}]}}


def _rpc(hub: Hub, method: str, params: dict) -> dict:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    req = urllib.request.Request(hub.base + "/mcp", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + KEY,
                                          **modern.request_headers(body)})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


class _Case:

    def __init__(self, path: str, shape: str, how: str, n: int):
        self.path, self.shape, self.how = path, shape, how
        self.run_ids = [f"prop-{how}-{n}-a", f"prop-{how}-{n}-b"]
        self.eids = [run_protocol.episode_id(r) for r in self.run_ids]

    def __repr__(self) -> str:
        return f"{self.how}:{self.path}={self.shape}"


def _answered(case, name: str, out) -> None:
    assert isinstance(out, dict) and isinstance(out.get("executed"), bool), (case, name, out)
    if out["executed"] is False:
        assert isinstance(out.get("error"), str) and out["error"], (case, name, out)


def _tool(hub: Hub, case, name: str, *, too_large: bool, **arguments) -> dict | None:
    reply = _rpc(hub, "tools/call", {"name": name, "arguments": arguments})
    assert "result" in reply, (case, name, reply)
    result = reply["result"]
    if (result.get("_meta") or {}).get("vinc_too_large"):
        assert too_large, (case, name, result)
        return None
    out = result.get("structuredContent")
    if not isinstance(out, dict):
        out = json.loads(result["content"][0]["text"])
    _answered(case, name, out)
    return out


def _task(hub: Hub, case, method: str, eid: str, ask: int, waits: bool) -> None:
    reply = _rpc(hub, method, {"taskId": run_tasks.task_id(eid, ask),
                               "_meta": {modern.META_VERSION: modern.MODERN_VERSIONS[0],
                                         modern.META_CAPABILITIES: _TASKS}})
    if "result" in reply:
        return
    error = reply.get("error") or {}
    assert not waits and isinstance(error.get("code"), int), (case, method, reply)
    assert error.get("message", "").startswith("Failed to retrieve task"), (case, method, reply)


def _snapshot(hub: Hub, eids) -> dict:
    out = {}
    for eid in eids:
        got = hub.bridge.request("GET", "/runs", params={"owner": OWNER, "run": eid, "limit": 1,
                                                         "stored": "1"})
        assert got.get("executed") and [r["id"] for r in got["runs"]] == [eid], got
        out[eid] = run_state.props_of(got["runs"][0]["props"])
    return out


def _waits(props: dict) -> bool:
    return run_protocol.as_read(run_state.readable(props)).get("state") == "waiting"


def _unanswered(case, props: dict) -> None:
    assert run_state.readable(props).get("approved", []) == [], (case, props)
    assert "answer" not in props and "answered_at" not in props, (case, props)


def _write(hub: Hub, cases: list[_Case], template: dict) -> None:
    nodes = []
    for case in cases:
        for run_id, eid in zip(case.run_ids, case.eids):
            if case.how == "unseen":
                nodes.append(_episode(eid, _set(_unseen_props(run_id), case.path,
                                                SHAPES[case.shape])))
                continue
            run = hub.tool("vinc_run_start", role=ROLE, task=template["task"], run_id=run_id)
            out = hub.tool("vinc_run_submit", run=run["run"], output=PLAIN,
                           person_only_requests=[{"action": "notify", "reason": "tell the channel"}])
            assert out["state"] == "waiting" and run["run"] == eid, out
    if nodes:
        status, out = _push(hub, *nodes)
        assert status == 200 and out.get("executed") is True and out["applied"] == len(nodes), out
    patches = []
    for case in cases:
        if case.how != "patch":
            continue
        head, _, tail = case.path.partition(".")
        value = None if SHAPES[case.shape] is _DROP else copy.deepcopy(SHAPES[case.shape])
        for eid in case.eids:
            node = tools.call("vinc_node", {"node_id": eid, "raw": True}, hub.bridge,
                              forced_owner=OWNER)["node"]
            assert _waits(node["props"]), node
            patches.append({"id": eid, "type": "episode", "title": node["title"],
                            "props_patch": {head: {tail: value} if tail else value},
                            "expected_rev": node["rev"]})
    if patches:
        out = tools.call("vinc_ingest", {"nodes": patches}, hub.bridge, forced_owner=OWNER)
        assert out.get("executed") is True and out.get("error") is None, out


def _ask(props: dict) -> int:
    return run_state.readable(props).get("asks") or 1


def _lists(hub: Hub, cases: list[_Case], goods: list[str], cursor: str, stored: dict,
           too_large: bool) -> None:
    runs = _tool(hub, cases, "vinc_runs", too_large=too_large, limit=_LIMIT)
    if runs is not None:
        assert runs["executed"] is True and not runs["truncated"], runs
        assert set(goods) <= {r["id"] for r in runs["runs"]}, runs
    feed = _tool(hub, cases, "vinc_events", too_large=too_large, since=cursor,
                 kinds=["run.waiting", "run.answered"], limit=_LIMIT)
    if feed is not None:
        assert feed["executed"] is True, feed
        assert set(goods) <= {e["data"]["run"] for e in feed["events"]}, feed
    for case in cases:
        for eid in case.eids:
            if _waits(stored[eid]) and runs is not None:
                assert eid in {r["id"] for r in runs["runs"]}, (case, eid)


def _agent_side(hub: Hub, case: _Case, stored: dict) -> None:
    run_id, eid = case.run_ids[0], case.eids[0]
    big = case.shape == "long-text"
    waits = _waits(stored[eid])
    _unanswered(case, stored[eid])
    one = _tool(hub, case, "vinc_runs", too_large=big, run=eid)
    if one is not None:
        assert one["executed"] is True and [r["id"] for r in one["runs"]] == [eid], (case, one)
    _tool(hub, case, "vinc_run_start", too_large=big, role=ROLE, task="Review the change.",
          run_id=run_id)
    out = _tool(hub, case, "vinc_run_submit", too_large=big, run=eid, output=PLAIN)
    if out is not None and waits:
        assert out["executed"] is False, (case, out)
    ask = _ask(stored[eid])
    _task(hub, case, "tasks/get", eid, ask, waits)
    _task(hub, case, "tasks/cancel", eid, ask, waits)


def _answer_side(hub: Hub, case: _Case) -> tuple[dict, dict]:
    answers = []
    for eid, answer in zip(case.eids, ("decline", "approve")):
        out = tools.call("vinc_run_submit", {"run": eid, "answer": answer}, hub.bridge,
                         forced_owner=OWNER)
        _answered(case, "vinc_run_submit answer " + answer, out)
        answers.append(out)
    return answers[0], answers[1]


def _same_contract(props: dict, pinned) -> bool:
    return props.get("role_hash") in (None, pinned)


def _check_after(case: _Case, before: dict, after_agent: dict, after: dict,
                 declined: dict, approved: dict, *, pinned: str) -> None:
    a, b = case.eids
    _unanswered(case, after_agent[a])
    assert _waits(after_agent[a]) == _waits(before[a]), (case, after_agent[a])
    if _waits(before[a]):
        assert declined["executed"] is True and declined["state"] == "done", (case, declined)
        assert after[a]["state"] == "done" and after[a].get("answer") == "decline", (case, after[a])
        assert run_state.readable(after[a]).get("approved", []) == [], (case, after[a])
    else:
        assert declined.get("state") != "working", (case, declined)
        _unanswered(case, after[a])
    if (_waits(before[b]) and run_protocol._role_of(before[b]) == ROLE
            and _same_contract(before[b], pinned)):
        shown = run_protocol.decision(run_state.readable(before[b])["pending"])["actions"]
        assert approved["executed"] is True and approved["state"] == "working", (case, approved)
        assert after[b]["approved"] == shown, (case, after[b], shown)
        return
    assert approved.get("state") != "working", (case, approved)
    _unanswered(case, after[b])
    assert _waits(after[b]) == _waits(before[b]), (case, after[b])


def _round(hub: Hub, cases: list[_Case], goods: list[str], cursor: str, template: dict) -> None:
    too_large = any(c.shape == "long-text" for c in cases)
    _write(hub, cases, template)
    eids = [eid for case in cases for eid in case.eids]
    before = _snapshot(hub, eids)
    _lists(hub, cases, goods, cursor, before, too_large)
    for case in cases:
        _agent_side(hub, case, before)
    after_agent = _snapshot(hub, eids)
    answers = {repr(c): _answer_side(hub, c) for c in cases}
    after = _snapshot(hub, eids)
    for case in cases:
        _check_after(case, before, after_agent, after, *answers[repr(case)],
                     pinned=template["role_hash"])
    still = _snapshot(hub, goods)
    assert all(_waits(props) for props in still.values()), still
    assert not any(_waits(after[c.eids[0]]) for c in cases), cases


@pytest.fixture
def remembered_roles(monkeypatch):
    seen: dict = {}
    read = run_protocol._fresh_role

    def fresh_role(bridge, owner, role):
        if (owner, role) not in seen:
            seen[(owner, role)] = read(bridge, owner, role)
        return copy.deepcopy(seen[(owner, role)])

    monkeypatch.setattr(run_protocol, "_fresh_role", fresh_role)


def _goods(hub: Hub) -> list[str]:
    goods = []
    for i in range(3):
        run = hub.tool("vinc_run_start", role=ROLE, task="Review the change.",
                       run_id=f"prop-good-{i}")
        out = hub.tool("vinc_run_submit", run=run["run"], output=PLAIN,
                       person_only_requests=[{"action": "notify", "reason": "tell the channel"}])
        assert out["state"] == "waiting", out
        goods.append(run["run"])
    return goods


@pytest.mark.parametrize("path", PATHS)
def test_every_wrong_shape_of_a_run_prop_leaves_every_run_readable_and_answerable(
        hub, remembered_roles, path):
    cursor = hub.tool("vinc_events", kinds=["run.waiting"])["cursor"]
    goods = _goods(hub)
    template = _snapshot(hub, goods[:1])[goods[0]]
    hows = ("unseen", "patch") if path in HELD_PATHS else ("unseen",)
    cases, n = [], 0
    for shape in _shapes(path):
        for how in hows:
            if how == "patch" and shape == "missing":
                continue
            n += 1
            cases.append(_Case(path, shape, how, n))
    _round(hub, [c for c in cases if c.shape != "long-text"], goods, cursor, template)
    _round(hub, [c for c in cases if c.shape == "long-text"], goods, cursor, template)
