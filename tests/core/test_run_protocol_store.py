from __future__ import annotations

import datetime
import json
import os
import threading
from pathlib import Path

import pytest

from api import fragment as frag, runs
from store import pkns, querybase
from store.backend import open_store
from store.config import load_config
from vinc_mcp import run_protocol, run_tasks, tools
from vinc_mcp.bridge import Bridge

ROOT = Path(__file__).resolve().parents[2]
OWNER = "user:run-protocol-owner"
ROLE = "concept:agent-dev-core"
PROFILE = next(p for p in json.loads(
    (ROOT / "integrations" / "fixtures" / "output_gate" / "proposed-role-checks.json")
    .read_text(encoding="utf-8"))["profiles"] if p["id"] == ROLE)
PROPS = {**PROFILE, "mission": "m", "tier": "execute", "rung": "strong", "never": ["merge"],
         "act_policy": {**(PROFILE.get("act_policy") or {}), "rerun_checks": "ask_first"}}
ASK = [{"action": "rerun_checks", "reason": "flaky"}]


def _open(backend, tmp_path):
    if backend == "embedded":
        cfg = load_config({"data_dir": str(tmp_path / "db")})
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        return st
    uri = os.environ.get("VINC_CONFORMANCE_NEO4J_URI")
    if not uri:
        pytest.skip("VINC_CONFORMANCE_NEO4J_URI 없음 — Neo4j 적합성은 건너뛴다")
    from store.neo4j_backend import Neo4jBackend
    st = Neo4jBackend(uri, user=os.environ.get("VINC_CONFORMANCE_NEO4J_USER", "neo4j"),
                      password=os.environ["VINC_CONFORMANCE_NEO4J_PASSWORD"])
    st.run("MATCH (n) WHERE NOT n:_VincWriterLease CALL (n) { DETACH DELETE n } IN TRANSACTIONS OF 10000 ROWS")
    for _index in ("vinc_chunk_lex", "vinc_chunkvec_embedding", "vinc_nodevec_embedding"):
        st.run(f"DROP INDEX {_index} IF EXISTS")
    st.provision(dim=load_config({"data_dir": str(tmp_path / "db")}).embedding_dim)
    return st


@pytest.fixture(params=["embedded", "neo4j"])
def store(request, tmp_path):
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(MEMORY_STORE_BACKEND="embedded", MEMORY_EMBEDDING_MODEL="local-en")
    try:
        st = _open(request.param, tmp_path)
    except BaseException:
        _restore(previous)
        raise
    try:
        frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": ROLE, "type": "concept", "title": "Core dev", "domain": "agent",
             "props": PROPS}], "edges": []}, store=st)
        yield st
    finally:
        st.close()
        _restore(previous)


def _restore(previous):
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


class _StoreBridge(Bridge):
    def __init__(self, store, props=PROPS, owner=OWNER):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)
        self.store, self.props = store, props

    def request(self, method, path, params=None, body=None, timeout=60):
        if path == "/roles":
            return {"executed": True, "found": True, "relations": [], "peers": [],
                    "node": {"id": params["role"], "title": "Core dev",
                             "domain": "vinc/agent/roles", "props": self.props}}
        if path == "/node-edges":
            from api import query
            return query.node_edges(None, nodes=json.loads(params["nodes"]),
                                    owner=params["owner"], limit=int(params["limit"]),
                                    store=self.store)
        if path == "/runs":
            return runs.list_runs(self.store, owner=params["owner"], run=params.get("run"),
                                  cited=params.get("cited"), role=params.get("role"),
                                  limit=params.get("limit") or 50)
        if path == "/ingest/fragment":
            return frag.merge_fragment(dict(body), store=self.store)
        if path == "/runs/person-waits":
            owners = json.loads(params["owners"]) if (params or {}).get("owners") else None
            ao = (params or {}).get("after_owner") or ""
            ai = (params or {}).get("after_id") or ""
            after = (ao, ai) if ao and ai else None
            return runs.person_waits(self.store, owners=owners,
                                     limit=int((params or {}).get("limit") or runs.DEFAULT_LIMIT),
                                     after=after)
        return {"executed": False, "error": "unexpected path " + path}


def test_a_run_survives_the_store_and_lands_in_the_runs_list(store):
    bridge = _StoreBridge(store)
    opened = tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "live-1"},
                        bridge)
    assert opened["executed"] and opened["state"] == "working"
    waiting = tools.call("vinc_run_submit", {
        "run": "live-1", "output": "Checks look flaky.", "person_only_requests": ASK}, bridge)
    assert waiting["state"] == "waiting" and waiting["pending_actions"] == ["rerun_checks"]
    assert waiting["decision"]["kind"] == "ask_first"
    shown = runs.list_runs(store, owner=OWNER, run="live-1")["runs"][0]["props"]
    assert shown["state"] == "waiting" and shown["pending"]["actions"] == ["rerun_checks"]
    answered = tools.call("vinc_run_submit", {"run": "live-1", "answer": "approve"}, bridge)
    assert answered["executed"] and answered["state"] == "working"
    assert answered["approved"] == ["rerun_checks"]
    done = tools.call("vinc_run_submit", {
        "run": "live-1", "output": "The change reads correctly; two findings follow.",
        "cited_ids": ["record:claim-x"]}, bridge)
    assert done["state"] == "done" and done["outcome"] == "success"
    listed = runs.list_runs(store, owner=OWNER, cited="record:claim-x")
    assert [r["run_id"] for r in listed["runs"]] == ["live-1"]
    assert listed["runs"][0]["outcome"] == "success" and listed["runs"][0]["role"] == ROLE
    again = tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "live-1"},
                       bridge)
    assert again["resumed"] is True and again["state"] == "done"
    assert runs.list_runs(store, owner=OWNER)["total"] == 1


def test_a_run_in_a_team_space_lands_under_its_role_topic_and_old_runs_still_list(store):
    team = "team:0198c0de-1111-7222-8333-444455556666"
    frag.merge_fragment({"owner": team, "nodes": [
        {"id": ROLE, "type": "concept", "title": "Core dev", "domain": "agent",
         "props": PROPS}], "edges": []}, store=store)
    old = _legacy(store, team, "old-team", state="done", outcome="success", pending=None)
    old_agent = run_protocol.episode_id("old-agent-run")
    frag.merge_fragment({"owner": team, "nodes": [
        {"id": old_agent, "type": "episode", "title": "Old agent/run episode", "date": "2026-11-10",
         "domain": "agent/run/dev-core", "tags": ["agent-run"],
         "props": {"run_id": "old-agent-run", "role": ROLE, "state": "done", "outcome": "success"}}],
        "edges": []}, store=store)
    bridge = _StoreBridge(store, owner=team)
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "team-1"}, bridge)
    done = tools.call("vinc_run_submit", {
        "run": "team-1", "output": "The change reads correctly; two findings follow."}, bridge)
    assert done["state"] == "done" and done["outcome"] == "success"
    stored = runs.list_runs(store, owner=team, run="team-1", stored=True)["runs"][0]["props"]
    month = stored["started_at"][:7]
    expected_domain = f"vinc/work/runs/{month}/dev-core"
    def topic_of(eid):
        rows = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.domain AS domain",
                         {"id": pkns.key(team, eid)})
        return [r["domain"] for r in rows]
    assert topic_of(run_protocol.episode_id("team-1")) == [expected_domain]
    assert topic_of(old) == ["vinc/agent/harness"]
    assert topic_of(old_agent) == ["agent/run/dev-core"]
    topics = querybase.domain_names(owner=team, store=store)
    assert expected_domain in topics
    assert "agent/run/dev-core" in topics
    listed = runs.list_runs(store, owner=team)
    assert {r["run_id"] for r in listed["runs"]} == {"team-1", "old-team", "old-agent-run"}
    assert runs.list_runs(store, owner=team, role=ROLE)["total"] == 3

def test_a_citing_role_checks_its_ids_against_the_real_store(store):
    bridge = _StoreBridge(store, {**PROPS, "cites": "required"})
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "cite-1"}, bridge)
    blocked = tools.call("vinc_run_submit", {
        "run": "cite-1", "output": "The change reads correctly.",
        "cited_ids": [ROLE, "record:never-written"]}, bridge)
    assert blocked["failed_checks"] == ["citations_missing"]
    assert blocked["missing_ids"] == ["record:never-written"]
    passed = tools.call("vinc_run_submit", {
        "run": "cite-1", "output": "The change reads correctly."}, bridge)
    assert passed["status"] == "passed"
    shown = runs.list_runs(store, owner=OWNER, run="cite-1")["runs"][0]
    assert shown["cited_ids"] == [ROLE]


def test_a_person_only_action_ends_the_run_with_the_report_and_no_waiting_state(store):
    bridge = _StoreBridge(store)
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "person-1"}, bridge)
    ended = tools.call("vinc_run_submit", {
        "run": "person-1", "output": "Ready to merge.",
        "person_only_requests": [{"action": "merge", "reason": "green"}]}, bridge)
    assert ended["state"] == "done" and ended["outcome"] == "blocked"
    assert ended["status"] == "person_required"
    assert ended["person_required"] == [{"action": "merge", "reason": "green", "kind": "person_only"}]
    raw = runs.list_runs(store, owner=OWNER, run="person-1", stored=True)["runs"][0]
    assert raw["outcome"] == "blocked" and raw["end_reason"] == "a person must act: merge (green)"
    props = raw["props"]
    assert props["state"] == "done" and "pending" not in props and props["approved"] == []
    assert props["person_required"] == ended["person_required"]
    assert not {"answer", "answered_at", "answered_by", "answer_via"} & set(props)
    assert raw["title"].endswith(": blocked")
    again = tools.call("vinc_run_submit", {"run": "person-1", "answer": "approve"}, bridge)
    assert again["state"] == "done" and again["person_required"] == ended["person_required"]
    assert runs.list_runs(store, owner=OWNER, run="person-1", stored=True)["runs"][0]["props"][
        "approved"] == []


LEGACY = {"run_id": "old-1", "role": ROLE, "outcome": "waiting", "state": "waiting", "step": 1,
          "asks": 1, "task": "Review it.", "started_at": "2026-11-01T00:00:00Z", "approved": [],
          "last_asked_at": "2026-11-01T00:05:00Z",
          "pending": {"actions": ["merge"], "checks": ["person_only"], "kind": "person_only",
                      "question": "A person decides before the role goes on: merge.",
                      "asked_at": "2026-11-01T00:05:00Z", "expires_at": "2099-01-01T00:00:00Z",
                      "requests": [{"action": "merge", "reason": "green", "kind": "person_only"}]}}


def _legacy(store, owner, run_id, **extra):
    eid = run_protocol.episode_id(run_id)
    props = {**LEGACY, "run_id": run_id, **extra}
    out = frag.merge_fragment({"owner": owner, "nodes": [
        {"id": eid, "type": "episode", "title": f"Run {run_id}: waiting", "date": "2026-11-01",
         "domain": run_protocol.LEGACY_TOPIC, "props": props}], "edges": []}, store=store)
    assert out.get("executed") is not False, out
    return eid


def test_the_hub_closes_runs_waiting_on_a_person_once_in_every_space_and_says_why(store):
    other = "user:run-protocol-other"
    frag.merge_fragment({"owner": other, "nodes": [
        {"id": ROLE, "type": "concept", "title": "Core dev", "domain": "agent",
         "props": PROPS}], "edges": []}, store=store)
    first = _legacy(store, OWNER, "old-1")
    second = _legacy(store, other, "old-2")
    bridge = _CountingBridge(store)
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "ask-1"}, bridge)
    asked = tools.call("vinc_run_submit", {"run": "ask-1", "output": "Checks look flaky.",
                                           "person_only_requests": ASK}, bridge)
    assert asked["state"] == "waiting"
    listed = runs.person_waits(store)
    assert {(r["owner"], r["id"]) for r in listed["runs"]} == {(OWNER, first), (other, second)}
    out = run_protocol.close_person_waits(bridge)
    assert out["executed"] and out["failed"] == []
    assert {(r["owner"], r["id"]) for r in out["closed"]} == {(OWNER, first), (other, second)}
    for owner, run_id in ((OWNER, "old-1"), (other, "old-2")):
        props = runs.list_runs(store, owner=owner, run=run_id, stored=True)["runs"][0]["props"]
        assert props["state"] == "done" and props["outcome"] == "blocked"
        assert props["end_reason"] == "a person must act: merge (green)"
        assert props["closed_note"] == run_protocol.CLOSED_NOTE
        assert props["person_required"] == [{"action": "merge", "reason": "green",
                                             "kind": "person_only"}]
        assert props["approved"] == [] and "pending" not in props and "answer" not in props
    still = runs.list_runs(store, owner=OWNER, run="ask-1", stored=True)["runs"][0]["props"]
    assert still["state"] == "waiting" and still["pending"]["kind"] == "ask_first"
    assert runs.person_waits(store)["runs"] == []
    again = run_protocol.close_person_waits(bridge)
    assert again["executed"] and again["closed"] == [] and again["failed"] == []


def test_close_person_waits_advances_past_a_full_page_of_failing_rows(store):
    bad1 = _legacy(store, OWNER, "a-fail-1")
    bad2 = _legacy(store, OWNER, "a-fail-2")
    ok1 = _legacy(store, OWNER, "z-ok-1")
    ok2 = _legacy(store, OWNER, "z-ok-2")

    class _PartialFailBridge(_CountingBridge):
        def request(self, method, path, params=None, body=None, timeout=60):
            if path == "/ingest/fragment":
                ids = {n.get("id") for n in (body or {}).get("nodes") or []}
                if ids & {bad1, bad2}:
                    return {"executed": False, "error": "simulated_write_failure"}
            return super().request(method, path, params, body, timeout)

    bridge = _PartialFailBridge(store)
    out = run_protocol.close_person_waits(bridge, page=2)
    assert out["executed"] is True and out["truncated"] is False
    assert {r["id"] for r in out["failed"]} == {bad1, bad2}
    assert {r["id"] for r in out["closed"]} == {ok1, ok2}
    assert {r["id"] for r in runs.person_waits(store)["runs"]} == {bad1, bad2}


def test_a_run_still_waiting_on_a_person_reads_closed_before_the_hub_closes_it(store):
    _legacy(store, OWNER, "old-3")
    bridge = _CountingBridge(store)
    before = len(bridge.writes())
    one = tools.call("vinc_runs", {"run": "old-3"}, bridge)["runs"][0]
    assert one["props"]["state"] == "done" and one["props"]["outcome"] == "blocked"
    assert one["props"]["person_required"][0]["action"] == "merge"
    assert len(bridge.writes()) == before
    closed = tools.call("vinc_run_submit", {"run": "old-3", "answer": "approve"}, bridge)
    assert closed["state"] == "done" and closed["outcome"] == "blocked"
    raw = runs.list_runs(store, owner=OWNER, run="old-3", stored=True)["runs"][0]["props"]
    assert raw["state"] == "done" and raw["approved"] == [] and "answer" not in raw


class _CountingBridge(_StoreBridge):

    def __init__(self, store):
        super().__init__(store)
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, dict(params or {})))
        if path == "/runs":
            return runs.list_runs(self.store, owner=params["owner"], run=params.get("run"),
                                  cited=params.get("cited"), role=params.get("role"),
                                  limit=params.get("limit") or 50,
                                  stored=params.get("stored") in ("1", "true", True))
        return super().request(method, path, params, body, timeout)

    def writes(self):
        return [c for c in self.calls if c[1] == "/ingest/fragment"]


def _wait(bridge, run_id, ttl=600):
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": run_id}, bridge)
    out = tools.call("vinc_run_submit", {
        "run": run_id, "output": "Checks look flaky.", "expires_in_s": ttl,
        "person_only_requests": ASK}, bridge)
    assert out["state"] == "waiting", out
    return out


def _at(monkeypatch, stamp, seconds):
    import datetime
    moment = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=datetime.timezone.utc) + datetime.timedelta(seconds=seconds)
    monkeypatch.setattr(run_protocol, "_now", lambda: moment)


def test_an_expired_request_lists_as_blocked_without_anyone_answering(store, monkeypatch):
    bridge = _CountingBridge(store)
    out = _wait(bridge, "exp-1")
    _at(monkeypatch, out["expires_at"], 1)
    before = len(bridge.writes())
    listed = tools.call("vinc_runs", {}, bridge)
    item = next(r for r in listed["runs"] if r["run_id"] == "exp-1")
    assert item["outcome"] == "blocked" and item["end_reason"] == run_protocol.EXPIRED_REASON
    assert item["title"].endswith(": blocked")
    one = tools.call("vinc_runs", {"run": "exp-1"}, bridge)["runs"][0]
    assert one["props"]["state"] == "done" and one["props"]["outcome"] == "blocked"
    assert one["props"]["end_reason"] == run_protocol.EXPIRED_REASON
    assert one["props"]["ended_at"] == out["expires_at"] and "pending" not in one["props"]
    again = tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "exp-1"},
                       bridge)
    assert again["state"] == "done" and again["outcome"] == "blocked"
    assert again["end_reason"] == run_protocol.EXPIRED_REASON
    assert len(bridge.writes()) == before
    raw = runs.list_runs(store, owner=OWNER, run="exp-1", stored=True)["runs"][0]
    assert raw["outcome"] == "waiting" and raw["props"]["state"] == "waiting"


def test_a_request_inside_its_window_still_reads_waiting(store, monkeypatch):
    bridge = _CountingBridge(store)
    out = _wait(bridge, "exp-2")
    _at(monkeypatch, out["expires_at"], -1)
    item = next(r for r in tools.call("vinc_runs", {}, bridge)["runs"] if r["run_id"] == "exp-2")
    assert item["outcome"] == "waiting" and item["end_reason"] == ""
    one = tools.call("vinc_runs", {"run": "exp-2"}, bridge)["runs"][0]["props"]
    assert one["state"] == "waiting" and one["pending"]["actions"] == ["rerun_checks"]


def test_a_submit_after_expiry_still_closes_the_stored_row_as_before(store, monkeypatch):
    bridge = _CountingBridge(store)
    out = _wait(bridge, "exp-3")
    _at(monkeypatch, out["expires_at"], 1)
    assert tools.call("vinc_runs", {"run": "exp-3"}, bridge)["runs"][0]["outcome"] == "blocked"
    refused = tools.call("vinc_run_submit", {"run": "exp-3", "answer": "approve"}, bridge)
    assert refused["error"] == "request_expired" and refused["executed"] is False
    assert [c[2].get("stored") for c in bridge.calls if c[1] == "/runs"][-1] == "1"
    raw = runs.list_runs(store, owner=OWNER, run="exp-3", stored=True)["runs"][0]["props"]
    assert raw["state"] == "done" and raw["outcome"] == "blocked" and raw["expired_at"]
    assert raw["end_reason"] == run_protocol.EXPIRED_REASON


def test_notes_from_a_host_record_are_kept_on_the_run_and_listed(store, monkeypatch):
    import time

    from vinc_mcp import edverify
    seed = bytes(range(32))
    monkeypatch.setenv(run_protocol.OBSERVER_KEYS_ENV, json.dumps(
        {OWNER: [edverify.b64u_encode(edverify.secret_to_public(seed))]}))
    bridge = _StoreBridge(store)
    eid = tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "notes-1"}, bridge)["run"]
    entries = [{"command": "gh pr merge 12 --squash", "exit_status": 0}]
    attestation = edverify.sign_assertion(seed, {
        "typ": run_protocol.HOST_RECORD_TYP, "aud": run_protocol.HOST_RECORD_AUD, "run": eid, "step": 1,
        "jti": "notes-1-step-1", "digest": run_protocol.record_digest(entries), "iat": int(time.time())})
    out = tools.call("vinc_run_submit", {"run": "notes-1", "output": "Please merge #12.",
                                         "host_record": {"entries": entries, "attestation": attestation}}, bridge)
    assert out["state"] == "done" and [r["action"] for r in out["person_required"]] == ["merge"]
    assert out["notes"] and "the record shows it" in out["notes"][0]
    listed = runs.list_runs(store, owner=OWNER, run="notes-1")["runs"][0]
    assert listed["notes"] == [{"step": 1, "note": out["notes"][0]}] == listed["props"]["record_notes"]


def test_the_hub_closes_more_person_waits_than_one_page_holds(store):
    for i in range(60):
        _legacy(store, OWNER, f"many-{i}")
    bridge = _CountingBridge(store)
    out = run_protocol.close_person_waits(bridge, page=25)
    assert out["executed"] and out["failed"] == [] and out["truncated"] is False
    assert len(out["closed"]) == 60 and out["passes"] == 3
    assert runs.person_waits(store)["runs"] == []
    for i in (0, 30, 59):
        props = runs.list_runs(store, owner=OWNER, run=f"many-{i}", stored=True)["runs"][0]["props"]
        assert props["state"] == "done" and props["closed_note"] == run_protocol.CLOSED_NOTE
    default = run_protocol.close_person_waits(bridge)
    assert default["executed"] and default["closed"] == [] and default["passes"] == 1


@pytest.mark.parametrize("role, expected", [
    ("concept:agent-maker", "vinc/work/runs/2026-12/maker"),
    ("concept:agent-Dev_Core", "vinc/work/runs/2026-12/dev-core"),
    ("concept:agent-", "vinc/work/runs/2026-12"),
    ("concept:other", "vinc/work/runs/2026-12"),
    (None, "vinc/work/runs/2026-12"),
])
def test_the_run_topic_uses_the_month_bucket_and_role_slug(role, expected):
    assert run_protocol.topic(role, "2026-12-17T08:00:00Z") == expected


def test_run_episode_domain_keeps_the_start_month_across_month_rollover(store, monkeypatch):
    bridge = _StoreBridge(store)
    start_ts = datetime.datetime(2026, 11, 30, 23, 55, 0, tzinfo=datetime.timezone.utc)
    end_ts = datetime.datetime(2026, 12, 1, 0, 5, 0, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr(run_protocol, "_now", lambda: start_ts)
    tools.call("vinc_run_start", {"role": ROLE, "task": "Cross-month run.", "run_id": "rollover-1"}, bridge)
    monkeypatch.setattr(run_protocol, "_now", lambda: end_ts)
    done = tools.call("vinc_run_submit", {
        "run": "rollover-1", "output": "Checked and verified cleanly."}, bridge)
    assert done["state"] == "done" and done["outcome"] == "success"
    rows = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.domain AS domain",
                     {"id": pkns.key(OWNER, run_protocol.episode_id("rollover-1"))})
    assert [r["domain"] for r in rows] == ["vinc/work/runs/2026-11/dev-core"]


def test_an_open_agent_run_episode_keeps_its_domain_when_saved_again(store):
    def plant(run_id, state, domain, pending=None):
        eid = run_protocol.episode_id(run_id)
        props = {
            "run_id": run_id, "role": ROLE, "outcome": "waiting", "state": state,
            "step": 0, "task": "Review it.", "started_at": "2026-10-02T00:00:00Z",
            "used": {}, "approved": [],
        }
        if pending is not None:
            props["pending"] = pending
            props["step"] = 1
            props["asks"] = 1
            props["last_asked_at"] = "2026-10-02T00:05:00Z"
        out = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": eid, "type": "episode", "title": f"Run {run_id}", "date": "2026-10-02",
             "domain": domain, "tags": ["agent-run"], "props": props}],
            "edges": []}, store=store)
        assert out.get("executed") is not False, out
        return eid

    wait_pending = {
        "actions": ["merge"], "checks": ["person_only"], "kind": "person_only",
        "question": "A person decides before the role goes on: merge.",
        "asked_at": "2026-10-02T00:05:00Z", "expires_at": "2099-01-01T00:00:00Z",
        "requests": [{"action": "merge", "reason": "green", "kind": "person_only"}],
    }
    planted = {
        "legacy-open": plant("legacy-open", "working", "agent/run/dev-core"),
        "legacy-close": plant("legacy-close", "working", "agent/run/maker"),
        "legacy-wait": plant("legacy-wait", "waiting", "agent/run/dev-core", wait_pending),
    }
    bridge = _CountingBridge(store)
    done = tools.call("vinc_run_submit", {
        "run": "legacy-open",
        "output": "The change reads correctly; two findings follow."}, bridge)
    assert done["state"] == "done" and done["outcome"] == "success", done
    closed = tools.call("vinc_run_submit", {
        "run": "legacy-close", "abandon": True, "owner_close": True,
        "close_reason": "stop the old run"}, bridge)
    assert closed["state"] == "done" and closed.get("executed") is not False, closed
    hub = run_protocol.close_person_waits(bridge)
    assert hub["executed"] and hub["failed"] == [], hub
    assert {r["id"] for r in hub["closed"]} == {planted["legacy-wait"]}

    def domain_of(eid):
        rows = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.domain AS domain",
                         {"id": pkns.key(OWNER, eid)})
        return [r["domain"] for r in rows]

    assert domain_of(planted["legacy-open"]) == ["agent/run/dev-core"]
    assert domain_of(planted["legacy-close"]) == ["agent/run/maker"]
    assert domain_of(planted["legacy-wait"]) == ["agent/run/dev-core"]
    listed = {r["run_id"] for r in runs.list_runs(store, owner=OWNER)["runs"]}
    assert {"legacy-open", "legacy-close", "legacy-wait"} <= listed


def test_person_waits_pushes_filters_uses_starts_with_and_bounds_limit(store):
    alpha, beta, gamma = "user:alpha", "user:beta", "user:gamma"
    expected_all = []
    for owner, names in ((alpha, ("a1", "a2")), (beta, ("b1", "b2")), (gamma, ("g1", "g2"))):
        for name in names:
            eid = _legacy(store, owner, name)
            expected_all.append({"owner": owner, "id": eid})
    expected_all.sort(key=lambda r: (r["owner"], r["id"]))
    for i in range(5):
        _legacy(store, alpha, f"a0-ask-{i}", pending={"kind": "ask_first", "actions": ["rerun_checks"]})
    _legacy(store, beta, "b0-done", state="done", outcome="pass")
    frag.merge_fragment({"owner": alpha, "nodes": [
        {"id": "episode:note-episode:run-fake", "type": "episode", "title": "Not a run",
         "date": "2026-11-01", "domain": run_protocol.LEGACY_TOPIC,
         "props": {"state": "waiting", "pending": {"actions": ["merge"]}}}], "edges": []}, store=store)

    queries: list[tuple[str, dict]] = []
    orig_run = store.run

    def spy_run(cypher, params=None):
        queries.append((cypher, dict(params or {})))
        return orig_run(cypher, params)

    store.run = spy_run
    try:
        full = runs.person_waits(store, limit=20)
        assert full["executed"] is True
        assert full["runs"] == expected_all
        assert full["truncated"] is False
        assert full["total"] == len(expected_all)

        subset = runs.person_waits(store, owners=[gamma, alpha], limit=20)
        assert subset["executed"] is True
        assert subset["runs"] == [r for r in expected_all if r["owner"] in (alpha, gamma)]
        assert subset["truncated"] is False

        empty = runs.person_waits(store, owners=[], limit=20)
        assert empty == {"kind": "runs.person_waits", "executed": True, "runs": [],
                         "total": 0, "truncated": False}

        bounded = runs.person_waits(store, limit=3)
        assert bounded["executed"] is True
        assert bounded["runs"] == expected_all[:3]
        assert bounded["truncated"] is True
        assert bounded["total"] == 3
    finally:
        store.run = orig_run

    assert queries
    for cypher, params in queries:
        assert "STARTS WITH" in cypher
        assert "e.episode_id CONTAINS" not in cypher
        assert "LIMIT $batch" in cypher
        assert "e.props CONTAINS $waiting" in cypher
    assert any("e.owner_id IN $owners" in c and p.get("owners") == [alpha, gamma] for c, p in queries)


class _OverlapBridge(_StoreBridge):
    def __init__(self, store):
        super().__init__(store)
        self.hook, self.hooked, self.others = None, None, []

    def request(self, method, path, params=None, body=None, timeout=60):
        out = super().request(method, path, params=params, body=body, timeout=timeout)
        if path == "/runs" and self.hook and threading.current_thread() is self.hooked:
            hook, self.hook = self.hook, None
            other = threading.Thread(target=hook, daemon=True)
            other.start()
            other.join(0.5)
            self.others.append(other)
        return out


def test_an_answer_given_while_a_task_is_cancelled_survives_on_the_real_store(store):
    bridge = _OverlapBridge(store)
    tools.call("vinc_run_start", {"role": ROLE, "task": "Review it.", "run_id": "overlap-1"}, bridge)
    waiting = tools.call("vinc_run_submit", {
        "run": "overlap-1", "output": "Checks look flaky.", "person_only_requests": ASK}, bridge)
    tid = run_tasks.task_id(waiting["run"], waiting["ask"])
    answered = []
    bridge.hook = lambda: answered.append(tools.call("vinc_run_submit", {
        "run": "overlap-1", "answer": "approve"}, bridge))
    bridge.hooked = threading.current_thread()
    run_tasks.cancel(bridge, OWNER, {"taskId": tid})
    for other in bridge.others:
        other.join(30)
    assert answered and answered[0]["state"] == "working"
    shown = runs.list_runs(store, owner=OWNER, run="overlap-1")["runs"][0]["props"]
    assert shown["state"] == "working" and shown["answer"] == "approve"
    assert shown["approved"] == ["rerun_checks"]
