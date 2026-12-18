from __future__ import annotations

import datetime
import json
import time

import pytest

from api import events as feed
from vinc_mcp import run_protocol as rp, team_notify as tn
from tests.core.test_team_events_feed import store, ingest, run_node, OWNER  # noqa: F401
from tests.mcp.test_team_notify import Clock, Sender, Account, DISCORD, HOOK, rig, prime, ev_of  # noqa: F401


class StoreBridge:
    def __init__(self, st):
        self.st = st

    def request(self, method, path, params=None, **_kw):
        if path != "/events":
            return {"executed": True, "owners": {OWNER: {}}}
        since = feed.parse_cursor(params["since"]) if "since" in params else None
        return feed.scan(self.st, owner=params["owner"], since=since, limit=params["limit"],
                         kinds=tuple(params["kinds"].split(",")))


def notifier(st, sender, account, clock, later=0.0):
    return tn.Notifier(StoreBridge(st), sender=sender, clock=clock, account=account, tick_s=3600,
                       wall=lambda: time.time() + later)


def decision(title):
    return {"id": "decision:ship-weekly", "type": "decision", "title": title, "domain": "vinc/notify"}


def blocked_run(first_block_at, checks):
    return run_node("r1", {"state": "working", "outcome": "waiting", "blocked_at": first_block_at,
                           "gate_results": {"verdict": "block", "failed_checks": checks}})


@pytest.mark.parametrize("kind", ["decision.recorded", "run.blocked"])
def test_after_a_hub_restart_an_edit_does_not_send_the_event_again(store, monkeypatch, kind):
    monkeypatch.setenv(tn.SWITCH_ENV, "on")
    monkeypatch.setenv(tn.TEAMS_ENV, OWNER)
    sender, clock = Sender(), Clock()
    account = Account([{**DISCORD, "events": [kind]}])
    first = notifier(store, sender, account, clock)
    first.tick()
    first_block_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if kind == "decision.recorded":
        ingest(store, [decision("Ship weekly")])
    else:
        ingest(store, [blocked_run(first_block_at, ["action_never:merge"])])
    first.tick()
    assert len(sender.sent) == 1
    second = notifier(store, sender, account, clock, later=2.0)
    second.tick()
    if kind == "decision.recorded":
        ingest(store, [decision("Ship weekly (typo fixed)")])
    else:
        ingest(store, [blocked_run(first_block_at, ["citations_missing"])])
    second.tick()
    assert len(sender.bodies()) == 1


def test_a_generic_webhook_test_sends_a_challenge(rig):
    notifier, sender, account, _, _ = rig
    account.channels = [HOOK]
    notifier.test("team:0198c0de-1111-7222-8333-444455556666", "ch_hook")
    assert "challenge" in json.loads(sender.sent[-1][2])


def test_slack_fallback_text_is_escaped(rig):
    body = tn.slack_body("decision.recorded", {"decision": "decision:x", "title": "<!channel> hi"},
                         "https://x/", "en")
    assert "<!channel>" not in body["text"]


def test_the_protocol_stamps_the_first_block_once():
    props = {}
    rp._first_block(props)
    first = props["blocked_at"]
    props["blocked_at"] = "2026-01-01T00:00:00Z"
    rp._first_block(props)
    assert props["blocked_at"] == "2026-01-01T00:00:00Z" and first.endswith("Z")
