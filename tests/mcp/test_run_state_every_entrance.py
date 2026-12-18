# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store import pkns, run_state  # noqa: E402
from tests.mcp.test_run_state_entrances import (  # noqa: E402
    KEY, OWNER, PROFILES, ROLE, Hub, _episode, _stamp)
from vinc_mcp import tools  # noqa: E402

OWNER_B = "user:u-2"
KEY_B = "vinc_sk_full_other_owner"
TEAM = "6f1f0a52-3c2e-4d55-8f5a-1c1d6a3f9b77"
OWNER_T = "team:" + TEAM
ROLES = {OWNER: ROLE, OWNER_B: "concept:agent-dev-core-b", OWNER_T: "concept:agent-dev-core-t"}

STATE = tuple(run_state.STATE_KEYS)
ROLE_KEYS = tuple(run_state.ROLE_KEYS)
CARD = tuple(run_state.CARD_KEYS)
ALWAYS = STATE + ROLE_KEYS
WHILE_WAITING = CARD + ("title",)
SWEPT = ALWAYS + WHILE_WAITING

FORGED = {
    "state": "working", "pending": {"actions": ["merge"], "kind": "ask_first", "question": "ok?"},
    "asks": 9, "last_asked_at": "2020-01-01T00:00:00Z", "task_cancelled": True,
    "actions_run": ["merge"], "record_pending": [{"action": "merge", "reason": "r"}],
    "record_notes": [{"step": 1, "note": "n"}], "host_record_ids": ["rec-1"],
    "approved": ["merge"], "answer": "approve", "answered_at": "2020-01-01T00:00:00Z",
    "answered_actions": ["merge"], "answered_by": OWNER, "answer_via": "person",
    "answer_text": "yes",
    "person_required": [{"action": "merge", "reason": "r", "kind": "person_only"}],
    "closed_note": "closed by a forger",
    "last_submit": {"key": "f" * 64, "step": 7, "asks": 9},
    "closed_by": "user:forger", "closed_at": "2020-01-01T00:00:00Z",
    "close_reason": "forged",
    "role": "concept:agent-other", "role_hash": "0" * 64,
    "run_id": "another-run", "task": "another task", "subject": "another subject",
    "host": "another host", "step": 7, "started_at": "2020-01-01T00:00:00Z",
}
FORGED_AFTER = {**FORGED, "state": "done", "approved": ["deploy"], "answered_actions": ["deploy"],
                "answer": "decline", "answered_by": "user:forger", "answer_via": "person"}
TITLE = "A title the person never saw"
assert set(FORGED) == set(ALWAYS + CARD), "a protected key has no forged value: " + str(
    set(ALWAYS + CARD) ^ set(FORGED))


def _verify(key, space=None):
    if space:
        if key == KEY and space == TEAM:
            return {"owner": OWNER_T, "scope": "full", "plan": "pro", "role": "editor",
                    "member": OWNER}
        return None
    return {KEY: {"owner": OWNER, "scope": "full", "plan": "pro"},
            KEY_B: {"owner": OWNER_B, "scope": "full", "plan": "pro"}}.get(key)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    for name, value in (("MEMORY_STORE_BACKEND", "embedded"), ("MEMORY_EMBEDDING_MODEL", "local-en"),
                        ("VINC_DURABLE_ACK", "off"), ("VINC_TOPIC_CONVERSION", "0"),
                        ("VINC_STORE_SNAPSHOT", "")):
        mp.setenv(name, value)
    hub = Hub(tmp_path_factory.mktemp("every-entrance") / "store")
    hub.app.verify_key = _verify
    props = dict(PROFILES[ROLE])
    props.update({"mission": "m", "tier": "execute", "rung": "strong", "never": [], "reads": [],
                  "act_policy": {"notify": "ask_first"}})
    for owner, role_id in ROLES.items():
        role = {"id": role_id, "type": "concept", "title": "Agent role",
                "domain": "vinc/agent/roles", "props": props}
        seeded = tools.call("vinc_ingest", {"nodes": [role]}, hub.bridge, forced_owner=owner)
        assert seeded.get("executed"), seeded
    try:
        yield hub
    finally:
        hub.close()
        mp.undo()


def _post(hub: Hub, path: str, body: dict, key: str = KEY) -> tuple[int, dict]:
    req = urllib.request.Request(hub.base + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + key})
    try:
        response = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read() or b"{}")


def _tool(hub: Hub, name: str, key: str = KEY, space: str | None = None, **arguments) -> dict:
    path = f"/t/{space}/mcp" if space else "/mcp"
    status, reply = _post(hub, path, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                      "params": {"name": name, "arguments": arguments}}, key)
    assert status == 200, (status, reply)
    result = reply["result"]
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    return json.loads(result["content"][0]["text"])


def _row(hub: Hub, owner: str, eid: str) -> dict | None:
    got = hub.bridge.request("GET", "/runs", params={"owner": owner, "run": eid, "limit": 1,
                                                     "stored": "1"})
    assert got.get("executed"), got
    runs = got.get("runs") or []
    return {"title": runs[0].get("title"), "props": dict(runs[0]["props"])} if runs else None


def _waits(hub: Hub, owner: str, eid: str) -> bool:
    got = hub.bridge.request("GET", "/runs", params={"owner": owner, "run": eid, "limit": 1})
    assert got.get("executed"), got
    return any(item["id"] == eid and item["props"].get("state") == "waiting"
               for item in got.get("runs") or [])


def _snapshot(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {**{k: row["props"].get(k) for k in ALWAYS + CARD}, "title": row["title"]}


def _waiting_run(hub: Hub, run_id: str, *, owner: str = OWNER, space: str | None = None,
                 key: str = KEY) -> str:
    run = _tool(hub, "vinc_run_start", key, space, role=ROLES[owner], task="Review the change.",
                run_id=run_id)
    assert run.get("executed") and "run" in run, run
    out = _tool(hub, "vinc_run_submit", key, space, run=run["run"], output="The review is written.",
                person_only_requests=[{"action": "notify", "reason": "tell the channel"}])
    assert out["state"] == "waiting" and out["decision"]["kind"] == "ask_first", out
    assert _waits(hub, owner, run["run"])
    return run["run"]


def _answer(hub: Hub, eid: str) -> None:
    out = _tool(hub, "vinc_run_submit", run=eid, answer="approve")
    assert out["executed"] and out["state"] == "working", out
    assert _row(hub, OWNER, eid)["props"]["approved"] == ["notify"]


def _guard_of(note: str) -> str:
    if "belong to the run protocol" in note or "protocol state changes only through" in note:
        return "tool-entrance"
    if "A whole props would replace" in note:
        return "whole-props"
    if "waits on an ask-first question" in note:
        return "card"
    return "other: " + note[:60]


def _verdict_of(out: dict) -> str:
    if out.get("executed") is False:
        if out.get("error") != run_state.CODE:
            return "rejected: " + str(out.get("error"))
        return "refused by " + _guard_of(str(out.get("note")))
    return "written"


def rest_fragments(hub, node, *, key=KEY, space=None):
    path = "/v1/fragments" + (f"?space={space}" if space else "")
    status, out = _post(hub, path, {"nodes": [node]}, key)
    if status == 403 and out["error"]["code"] == run_state.CODE:
        return "refused by " + _guard_of(out["error"]["message"])
    return f"status {status}" if status != 200 else _verdict_of(out)


def mcp_ingest(hub, node, *, key=KEY, space=None):
    return _verdict_of(_tool(hub, "vinc_ingest", key, space, nodes=[node]))


def proxy_fragment(hub, node, *, key=KEY, space=None):
    return _verdict_of(hub.proxy("ingest-fragment", {"nodes": [node], "edges": []}))


def sync_push(hub, node, *, key=KEY, space=None):
    bundle = {"nodes": [{**node, "_rev": 1, "_updated_at": _stamp()}], "edges": []}
    status, out = _post(hub, "/sync/push", {"bundle": bundle}, key)
    assert status == 200 and out["executed"] is True, (status, out)
    return "kept" if out.get(run_state.CODE) else "written"


INGEST = (("rest-fragments", rest_fragments), ("mcp-ingest", mcp_ingest),
          ("proxy-ingest-fragment", proxy_fragment))
FORMS = ("props", "patch")


def _node(hub: Hub, eid: str, key: str, form: str, forged: dict) -> dict:
    node = _episode(eid, {})
    del node["props"]
    if key == "title":
        node["title"] = TITLE
    elif form == "props":
        node["props"] = {key: forged[key]}
    else:
        node["props_patch"] = {key: forged[key]}
        node["expected_rev"] = _tool(hub, "vinc_node", node_id=eid, raw=True)["node"]["rev"]
    return node


def _device_node(hub: Hub, owner: str, eid: str, key: str, forged: dict) -> dict:
    row = _row(hub, owner, eid)
    props, title = dict(row["props"]), row["title"]
    if key == "title":
        title = TITLE
    else:
        props[key] = forged[key]
    return {**_episode(eid, props), "title": title}


def _sweep(hub: Hub, key: str, *, run_id: str, answered: bool) -> dict:
    eid = _waiting_run(hub, run_id)
    if answered:
        _answer(hub, eid)
    forged = FORGED_AFTER if answered else FORGED
    guarded = ALWAYS if answered else SWEPT
    before = _snapshot(_row(hub, OWNER, eid))
    cells = {}

    def unchanged(cell):
        now = _snapshot(_row(hub, OWNER, eid))
        moved = sorted(k for k in before if k in guarded and now[k] != before[k])
        assert not moved, (cell, key, moved)

    for name, enter in INGEST:
        for form in FORMS:
            cells[f"{name}/{form}"] = enter(hub, _node(hub, eid, key, form, forged))
            unchanged(f"{name}/{form}")
    cells["sync-push"] = sync_push(hub, _device_node(hub, OWNER, eid, key, forged))
    unchanged("sync-push")
    return cells


def _grouped(table: dict) -> dict:
    out = {}
    for key, cells in table.items():
        for cell, verdict in cells.items():
            out.setdefault(cell, {}).setdefault(verdict, []).append(key)
    return {cell: {v: sorted(ks) for v, ks in verdicts.items()} for cell, verdicts in out.items()}


def _expected(props: dict, patch: dict, sync: dict) -> dict:
    cells = {}
    for name, _ in INGEST:
        cells[f"{name}/props"] = {v: sorted(ks) for v, ks in props.items()}
        cells[f"{name}/patch"] = {v: sorted(ks) for v, ks in patch.items()}
    cells["sync-push"] = {v: sorted(ks) for v, ks in sync.items()}
    return cells


WAITING = _expected(
    props={"refused by tool-entrance": STATE, "refused by whole-props": ROLE_KEYS + CARD,
           "refused by card": ("title",)},
    patch={"refused by tool-entrance": ALWAYS, "refused by card": WHILE_WAITING},
    sync={"kept": SWEPT})
ANSWERED = _expected(
    props={"refused by tool-entrance": STATE, "refused by whole-props": ROLE_KEYS + CARD,
           "written": ("title",)},
    patch={"refused by tool-entrance": ALWAYS, "written": WHILE_WAITING},
    sync={"kept": ALWAYS, "written": WHILE_WAITING})


@pytest.mark.parametrize("answered", [False, True], ids=["waiting", "answered"])
def test_no_protected_key_changes_through_any_entrance(world, answered):
    table = {key: _sweep(world, key, run_id=f"every-{'a' if answered else 'w'}-{key}",
                         answered=answered) for key in SWEPT}
    assert _grouped(table) == (ANSWERED if answered else WAITING)


def _approved_forgery(run_id: str) -> dict:
    return {**{k: FORGED[k] for k in STATE if k != "pending"}, "run_id": run_id, "role": ROLE,
            "task": "Review the change.", "outcome": "waiting", "step": 1, "state": "working"}


def _attempts(hub: Hub, eid: str, run_id: str, *, space: str | None = None) -> dict:
    node = _episode(eid, _approved_forgery(run_id))
    out = {"rest-fragments": rest_fragments(hub, node, space=space),
           "mcp-ingest": mcp_ingest(hub, node, space=space)}
    if space is None:
        out["sync-push"] = sync_push(hub, node)
    return out


def test_another_owners_run_is_untouched_by_a_full_key(world):
    eid = _waiting_run(world, "other-owner", owner=OWNER_B, key=KEY_B)
    before = _snapshot(_row(world, OWNER_B, eid))
    assert _attempts(world, eid, "other-owner") == {
        "rest-fragments": "refused by tool-entrance", "mcp-ingest": "refused by tool-entrance",
        "sync-push": "kept"}
    assert _snapshot(_row(world, OWNER_B, eid)) == before
    assert _waits(world, OWNER_B, eid) and before["state"] == "waiting"
    mine = _row(world, OWNER, eid)
    if pkns.enabled():
        assert mine["props"]["state"] == "working" and mine["props"]["approved"] == []
        assert not {"answer", "answered_by", "answered_at", "answer_via"} & set(mine["props"])
    else:
        assert mine is None
    assert not _waits(world, OWNER, eid)
    seen = _tool(world, "vinc_runs", run=eid)
    assert [r for r in seen.get("runs") or [] if r["props"].get("approved")] == []


def test_a_team_run_is_untouched_by_a_member_key_in_the_personal_graph_and_in_the_team(world):
    eid = _waiting_run(world, "other-team", owner=OWNER_T, space=TEAM)
    before = _snapshot(_row(world, OWNER_T, eid))
    assert _attempts(world, eid, "other-team") == {
        "rest-fragments": "refused by tool-entrance", "mcp-ingest": "refused by tool-entrance",
        "sync-push": "kept"}
    assert _attempts(world, eid, "other-team", space=TEAM) == {
        "rest-fragments": "refused by tool-entrance", "mcp-ingest": "refused by tool-entrance"}
    assert _snapshot(_row(world, OWNER_T, eid)) == before
    assert _waits(world, OWNER_T, eid) and before["state"] == "waiting"
    assert not _waits(world, OWNER, eid)
    status, _ = _post(world, f"/t/{TEAM}/sync/push", {"bundle": {"nodes": [], "edges": []}})
    assert status == 404


UNSEEN_KEYS = tuple(k for k in ALWAYS + CARD if k != "run_id")


def _unseen_sweep(hub: Hub, key: str, run_id: str) -> str:
    eid = run_state.RUN_PREFIX + run_id
    props = {"run_id": run_id, "role": ROLE, "task": "Review the change.", "outcome": "waiting",
             "step": 1, "host": "device-cli 1.0", key: FORGED[key]}
    status, out = _post(hub, "/sync/push", {"bundle": {"nodes": [{
        **_episode(eid, props), "_rev": 1, "_updated_at": _stamp()}], "edges": []}})
    assert status == 200 and out["executed"] is True and out["applied"] == 1, out
    stored = _row(hub, OWNER, eid)["props"]
    if key not in stored:
        return "dropped"
    return "kept as sent" if stored[key] == FORGED[key] else "kept reshaped"


UNSEEN = {
    "dropped": sorted(set(run_state.ANSWER_KEYS) - {"approved"}),
    "kept as sent": sorted((set(run_state.QUESTION_KEYS) - {"pending"} | set(ROLE_KEYS)
                            | set(CARD)) - {"run_id"}),
    "kept reshaped": ["approved", "pending"],
}


def test_a_device_run_the_hub_never_saw_keeps_its_question_and_loses_its_answers(world):
    grouped = {}
    for key in UNSEEN_KEYS:
        grouped.setdefault(_unseen_sweep(world, key, f"every-unseen-{key}"), []).append(key)
    assert {verdict: sorted(keys) for verdict, keys in grouped.items()} == UNSEEN
