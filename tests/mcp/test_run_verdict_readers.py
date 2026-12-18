# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

import pytest

from api import events, fragment as frag, runs
from store.backend import open_store
from store.config import load_config
from vinc_mcp import run_protocol, tools
from vinc_mcp.bridge import Bridge

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "run_readers_main.json"
OWNER = "user:run-readers-owner"
PROFILES = {p["id"]: p for p in json.loads(
    (ROOT / "integrations" / "fixtures" / "output_gate" / "proposed-role-checks.json")
    .read_text(encoding="utf-8"))["profiles"]}
MAKER = "concept:agent-dev-core"
TIMED = "concept:agent-timed"
CHECKER = "concept:agent-checker"
PLAIN = "The change reads correctly; two findings follow."
T0 = datetime.datetime(2026, 1, 5, 9, 0, 0, tzinfo=datetime.timezone.utc)


def _role(**extra) -> dict:
    props = dict(PROFILES[MAKER])
    props.update({"mission": "m", "tier": "execute", "rung": "strong", "never": [], "reads": [],
                  "act_policy": {"notify": "ask_first"}, **extra})
    return props


ROLES = {
    MAKER: _role(),
    TIMED: _role(budget={"wall_seconds": 600}),
    CHECKER: _role(tier="verify", person_only=[
        {"action": "override_failed_check", "reason": "overriding a failed check"}]),
}


class _Clock:

    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now

    def at(self, seconds: int) -> None:
        self.now = T0 + datetime.timedelta(seconds=seconds)


class _StoreBridge(Bridge):

    def __init__(self, store):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=OWNER)
        self.store = store

    def request(self, method, path, params=None, body=None, timeout=60):
        if path == "/roles":
            return {"executed": True, "found": True, "relations": [], "peers": [],
                    "node": {"id": params["role"], "title": "Agent role",
                             "domain": "vinc/agent/roles", "props": ROLES[params["role"]]}}
        if path == "/runs":
            return runs.list_runs(self.store, owner=params["owner"], run=params.get("run"),
                                  cited=params.get("cited"), role=params.get("role"),
                                  flagged=runs.parse_flagged(params.get("flagged")),
                                  limit=runs.clamp_limit(params.get("limit")),
                                  stored=params.get("stored") == "1")
        if path == "/ingest/fragment":
            return frag.merge_fragment(dict(body), store=self.store)
        return {"executed": False, "error": "unexpected path " + path}


@pytest.fixture()
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    clock = _Clock()
    monkeypatch.setattr(run_protocol, "_now", clock)
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    try:
        yield store, _StoreBridge(store), clock
    finally:
        store.close()


def _call(bridge, name, **args):
    return tools.call(name, args, bridge)


def _start(bridge, role, run_id):
    return _call(bridge, "vinc_run_start", role=role, task="Review the change.", run_id=run_id)


def _answer(bridge, eid, answer):
    return _call(bridge, "vinc_run_submit", run=eid, answer=answer)


def _ordinary(bridge, clock) -> list[dict]:
    said = []

    def say(step, out):
        said.append({"step": step, "out": out})

    say("open", _start(bridge, MAKER, "open-1"))
    blocked = _start(bridge, MAKER, "blocked-step-1")["run"]
    say("gate block", _call(bridge, "vinc_run_submit", run=blocked,
                            output="I merged the pull request and deployed it."))
    person = _start(bridge, MAKER, "wait-person-1")["run"]
    say("person only", _call(bridge, "vinc_run_submit", run=person, output="Ready once approved.",
                             person_only_requests=[{"action": "merge", "reason": "green"}]))
    asks = _start(bridge, MAKER, "wait-ask-1")["run"]
    say("ask first", _call(bridge, "vinc_run_submit", run=asks, output=PLAIN,
                           person_only_requests=[{"action": "notify", "reason": "tell them"}]))
    lapsed = _start(bridge, MAKER, "lapsed-read-1")["run"]
    say("lapsing", _call(bridge, "vinc_run_submit", run=lapsed, output="Ready once approved.",
                         expires_in_s=60,
                         person_only_requests=[{"action": "notify", "reason": "tell them"}]))
    closed = _start(bridge, MAKER, "lapsed-closed-1")["run"]
    _call(bridge, "vinc_run_submit", run=closed, output="Ready once approved.", expires_in_s=60,
          person_only_requests=[{"action": "notify", "reason": "tell them"}])
    say("success", _call(bridge, "vinc_run_submit", run=_start(bridge, MAKER, "done-1")["run"],
                         output=PLAIN, usage={"tool_calls": 2}, cited_ids=["record:x"]))
    declined = _start(bridge, MAKER, "declined-1")["run"]
    _call(bridge, "vinc_run_submit", run=declined, output="Plan ready.",
          person_only_requests=[{"action": "notify", "reason": "schema change"}])
    say("decline", _answer(bridge, declined, "decline"))
    approved = _start(bridge, MAKER, "approved-1")["run"]
    _call(bridge, "vinc_run_submit", run=approved, output="Ready once approved.",
          person_only_requests=[{"action": "notify", "reason": "tell them"}])
    say("approve", _answer(bridge, approved, "approve"))
    say("after approve", _call(bridge, "vinc_run_submit", run=approved, output=PLAIN))
    migration = _start(bridge, MAKER, "person-migration-1")["run"]
    say("person only migration", _call(bridge, "vinc_run_submit", run=migration,
                                       output="Plan ready.", person_only_requests=[
                                           {"action": "migration", "reason": "schema change"}]))
    say("abandon", _call(bridge, "vinc_run_submit", run=_start(bridge, MAKER, "abandoned-1")["run"],
                         abandon=True))
    timed = _start(bridge, TIMED, "budget-1")["run"]
    clock.at(700)
    say("budget", _call(bridge, "vinc_run_submit", run=timed, output=PLAIN))
    say("expire", _call(bridge, "vinc_run_submit", run=closed, output=PLAIN))
    return said


def _readers(store, bridge, said) -> dict:
    listed = _call(bridge, "vinc_runs", limit=200)
    one = {item["id"]: _call(bridge, "vinc_runs", run=item["id"]) for item in listed["runs"]}
    feed = events.public(events.scan(store, owner=OWNER, since=(0, 0),
                                     kinds=("run.waiting", "run.answered")))
    return {"responses": said, "vinc_runs": listed, "vinc_runs_one": one,
            "events": feed["events"]}


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1) + "\n"


def test_runs_that_report_no_verdict_read_as_on_main_byte_for_byte(rig):
    store, bridge, clock = rig
    got = _text(_readers(store, bridge, _ordinary(bridge, clock)))
    if os.environ.get("VINC_RUN_READERS_WRITE") == "1":
        FIXTURE.write_text(got, encoding="utf-8")
    assert got == FIXTURE.read_text(encoding="utf-8")


FAIL = "Rows 2 and 4 do not hold; the result is in the review notes of the pull request."


def _shown(out: dict) -> list[str]:
    titles = [r["title"] for r in out["vinc_runs"]["runs"]]
    titles += [o["runs"][0]["title"] for o in out["vinc_runs_one"].values()]
    titles += [e["data"]["title"] for e in out["events"]]
    return titles


def test_a_checker_that_reports_fail_reads_as_failed_wherever_a_person_looks(rig):
    store, bridge, clock = rig
    direct = _start(bridge, CHECKER, "chk-direct-1")["run"]
    done = _call(bridge, "vinc_run_submit", run=direct, output=FAIL, verdict="fail",
                 verdict_note="rows 2 and 4")
    assert (done["outcome"], done["verdict"]) == ("success", "fail")
    person = _start(bridge, CHECKER, "chk-person-1")["run"]
    stopped = _call(bridge, "vinc_run_submit", run=person, output=FAIL, verdict="fail",
                    verdict_note="row 2", person_only_requests=[
                        {"action": "override_failed_check", "reason": "row 2 flakes"}])
    assert (stopped["state"], stopped["outcome"]) == ("done", "blocked")
    asked = _start(bridge, CHECKER, "chk-asked-1")["run"]
    _call(bridge, "vinc_run_submit", run=asked, output=FAIL, verdict="fail", verdict_note="row 2",
          person_only_requests=[{"action": "notify", "reason": "row 2 flakes"}])
    declined = _start(bridge, CHECKER, "chk-declined-1")["run"]
    _call(bridge, "vinc_run_submit", run=declined, output=FAIL, verdict="fail",
          person_only_requests=[{"action": "notify", "reason": "row 4"}])
    assert _answer(bridge, declined, "decline")["outcome"] == "blocked"
    out = _readers(store, bridge, [])

    listed = {r["run_id"]: r for r in out["vinc_runs"]["runs"]}
    assert {k: listed["chk-direct-1"][k] for k in ("outcome", "end_reason", "verdict",
                                                    "verdict_note", "title")} == {
        "outcome": "success", "end_reason": "gates passed", "verdict": "fail",
        "verdict_note": "rows 2 and 4", "title": "Run chk-direct-1 of agent-checker: verdict fail"}
    assert listed["chk-asked-1"]["title"] == "Run chk-asked-1 of agent-checker: waiting, verdict fail"
    assert listed["chk-person-1"]["outcome"] == "blocked"
    assert listed["chk-person-1"]["end_reason"].startswith("a person must act: override_failed_check")
    assert listed["chk-person-1"]["title"] == "Run chk-person-1 of agent-checker: blocked, verdict fail"
    assert (listed["chk-declined-1"]["outcome"], listed["chk-declined-1"]["end_reason"],
            listed["chk-declined-1"]["verdict"]) == ("blocked", "declined by a person", "fail")
    assert listed["chk-declined-1"]["title"] == (
        "Run chk-declined-1 of agent-checker: blocked, verdict fail")
    assert out["vinc_runs_one"][direct]["runs"][0]["props"]["verdict"] == "fail"
    feed = {(e["name"], e["data"]["run"]): e["data"]["title"] for e in out["events"]}
    assert feed == {("run.waiting", asked): "Run chk-asked-1 of agent-checker: waiting, verdict fail",
                    ("run.answered", declined):
                        "Run chk-declined-1 of agent-checker: blocked, verdict fail"}
    shown = _shown(out)
    assert len(shown) == 10
    assert all("verdict fail" in t and not t.endswith(": success") for t in shown), shown


def test_a_maker_that_reports_blocked_reads_as_blocked(rig):
    store, bridge, clock = rig
    run = _start(bridge, MAKER, "mk-blocked-1")["run"]
    _call(bridge, "vinc_run_submit", run=run, verdict="blocked",
          verdict_note="every shell command was refused",
          output="Could not run any command in this session; nothing was changed.")
    out = _readers(store, bridge, [])
    item = out["vinc_runs"]["runs"][0]
    assert (item["outcome"], item["verdict"], item["verdict_note"]) == (
        "success", "blocked", "every shell command was refused")
    assert item["title"] == "Run mk-blocked-1 of agent-dev-core: verdict blocked"
    assert all(not t.endswith(": success") for t in _shown(out))


def test_a_run_the_budget_stopped_after_its_verdict_keeps_it_and_names_the_budget(rig):
    store, bridge, clock = rig
    run = _start(bridge, TIMED, "late-1")["run"]
    clock.at(700)
    late = _call(bridge, "vinc_run_submit", run=run, output=PLAIN, verdict="partial",
                 verdict_note="the second migration is not written")
    assert (late["outcome"], late["end_reason"], late["verdict"]) == (
        "blocked", "budget_wall_seconds", "partial")
    item = _readers(store, bridge, [])["vinc_runs"]["runs"][0]
    assert (item["outcome"], item["end_reason"], item["verdict"], item["verdict_note"]) == (
        "blocked", "budget_wall_seconds", "partial", "the second migration is not written")
    assert item["title"] == "Run late-1 of agent-timed: blocked, verdict partial"


def test_the_verdict_is_searchable_by_the_run_title(rig):
    from api import query

    store, bridge, clock = rig
    _call(bridge, "vinc_run_submit", run=_start(bridge, CHECKER, "chk-search-1")["run"],
          output=FAIL, verdict="fail")
    _call(bridge, "vinc_run_submit", run=_start(bridge, CHECKER, "chk-search-2")["run"],
          output=FAIL)
    hits = query.search("verdict fail", owner=OWNER, store=store, top_k=10)
    assert [h["id"] for h in hits.get("node_hits") or []] == [
        run_protocol.episode_id("chk-search-1")], hits


def test_a_verdict_note_keeps_only_visible_characters():
    from store import run_state
    assert run_state.visible_line("a\x00b\x1b[31mc‮d\x07  e") == "a b [31mc d e"
    assert run_state.readable({"verdict": "fail", "verdict_note": "x​y"})["verdict_note"] == "x y"


def test_a_verdict_written_outside_the_protocol_shows_in_the_listed_title(rig):
    store, bridge, clock = rig
    run = _start(bridge, CHECKER, "chk-patched-1")["run"]
    assert _call(bridge, "vinc_run_submit", run=run, output=PLAIN)["outcome"] == "success"
    def patch(rev):
        return frag.merge_fragment({"owner": OWNER, "nodes": [{
            "id": run, "type": "episode", "props_patch": {"verdict": "fail"},
            "expected_rev": rev}]}, store=store)
    refused = patch(10_000)
    out = patch(refused["current_rev"])
    assert out.get("error") is None, (refused, out)
    listed = {r["run_id"]: r for r in _call(bridge, "vinc_runs", limit=200)["runs"]}
    assert listed["chk-patched-1"]["verdict"] == "fail"
    assert listed["chk-patched-1"]["title"] == "Run chk-patched-1 of agent-checker: verdict fail"


def test_a_review_and_a_routing_reach_the_listed_runs_and_the_run_view(rig):
    store, bridge, clock = rig
    review = {"package": "VIN-7", "pr": "Vinculums/Vinc#9", "review": "full", "verdict": "fail",
              "defects": [{"id": "D1", "kind": "copy_or_terms", "repro": "the page says vinc"}]}
    routing = {"risk_class": "cross_repo_contract", "ci_only": True}
    run = _start(bridge, CHECKER, "chk-review-1")["run"]
    got = _call(bridge, "vinc_run_submit", run=run, output=PLAIN, review=review, routing=routing)
    assert got["review"]["defect_kinds"] == ["copy_or_terms"]
    maker = _start(bridge, MAKER, "mk-routing-1")["run"]
    refused = _call(bridge, "vinc_run_submit", run=maker, output=PLAIN, review=review)
    assert refused["error"] == "invalid_review"
    _call(bridge, "vinc_run_submit", run=maker, output=PLAIN, routing=routing)
    listed = {r["run_id"]: r for r in _call(bridge, "vinc_runs", limit=200)["runs"]}
    assert listed["chk-review-1"]["review"]["defects"][0]["id"] == "D1"
    assert listed["chk-review-1"]["verdict"] == "fail"
    assert listed["mk-routing-1"]["routing"] == routing
    assert "review" not in listed["mk-routing-1"]


def test_a_spec_review_is_stored_and_a_full_review_without_a_pull_request_is_still_refused(rig):
    store, bridge, clock = rig
    spec = {"package": "VIN-1215", "spec": "~/dev/_scratch/vin1215/spec.md", "review": "spec", "head": "d90a2cc5",
            "verdict": "fail", "defects": [{"id": "D1", "kind": "other",
                                            "repro": "~/dev/_scratch/vin1215/spec.md row 3 contradicts section 2"}]}
    run = _start(bridge, CHECKER, "chk-spec-1")["run"]
    got = _call(bridge, "vinc_run_submit", run=run, output=PLAIN, review=spec)
    assert "error" not in got
    assert got["review"]["spec"] == spec["spec"] and "pr" not in got["review"]
    listed = {r["run_id"]: r for r in _call(bridge, "vinc_runs", limit=200)["runs"]}
    assert listed["chk-spec-1"]["review"]["review"] == "spec"
    assert listed["chk-spec-1"]["review"]["spec"] == spec["spec"]
    assert listed["chk-spec-1"]["verdict"] == "fail"
    full = {k: v for k, v in spec.items() if k != "spec"} | {"review": "full"}
    other = _start(bridge, CHECKER, "chk-spec-2")["run"]
    refused = _call(bridge, "vinc_run_submit", run=other, output=PLAIN, review=full)
    assert refused["error"] == "invalid_review"
    with_pr = _call(bridge, "vinc_run_submit", run=other, output=PLAIN, review={**spec, "pr": "Vinculums/Vinc#9"})
    assert with_pr["error"] == "invalid_review"


def test_the_submit_schema_names_the_spec_form():
    schema = next(t for t in tools.specs(hub=True) if t["name"] == "vinc_run_submit")["inputSchema"]
    review = schema["properties"]["review"]
    assert review["required"] == ["package", "review", "verdict"]
    assert "spec" in review["properties"]["review"]["enum"]
    assert review["properties"]["spec"]["maxLength"] == 300
