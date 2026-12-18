# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag, revstamp, sync  # noqa: E402
from store import pkns, run_state  # noqa: E402

OWNER = "user:u-1"
RUN = "episode:run-sync-rule"
OWN_STATE = {"state": "waiting", "approved": ["merge"], "answer": "approve", "answer_via": "person",
             "answered_at": "2026-11-13T00:00:00Z", "answered_by": OWNER, "asks": 2,
             "pending": {"actions": ["deploy"], "kind": "person_only", "question": "Deploy?"}}
FORGED_STATE = {"state": "working", "approved": ["merge", "deploy"], "answer": "approve",
                "answer_via": "person", "answered_by": "user:someone", "asks": 9}


@pytest.fixture(autouse=True)
def _wall(monkeypatch):
    monkeypatch.setattr(revstamp, "_wall_ms", lambda: 4_070_908_800_000 - 60_000)


@pytest.fixture
def open_store(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    monkeypatch.setenv("VINC_DURABLE_ACK", "off")
    monkeypatch.setenv("VINC_TOPIC_CONVERSION", "0")
    monkeypatch.setenv("VINC_STORE_SNAPSHOT", "")
    from store.backend import open_store as _open
    from store.config import load_config
    opened = []

    def make(name: str):
        cfg = load_config({"data_dir": str(tmp_path / name / "store"), "buffer_pool_mb": 64})
        store = _open(cfg)
        assert store is not None, "embedded store did not open"
        store.provision(dim=cfg.embedding_dim)
        opened.append(store)
        return store

    yield make
    for store in opened:
        store.close()


def _bundle(*nodes, edges=(), tombstones=(), edge_tombstones=()) -> dict:
    return {"nodes": list(nodes), "edges": list(edges), "tombstones": list(tombstones),
            "edge_tombstones": list(edge_tombstones)}


def _run_node(props, *, nid: str = RUN, rev: int = 1, ua: str = "2026-11-13T00:00:01.000Z",
              **extra) -> dict:
    node = {"id": nid, "type": "episode", "title": "Run", "date": "2026-11-13",
            "domain": "vinc/agent/harness", "tags": ["agent-run"], "_rev": rev, "_updated_at": ua}
    if props is not None:
        node["props"] = props
    node.update(extra)
    return node


def _stored_props(store, nid: str = RUN) -> dict:
    rows = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.props AS p",
                     {"id": pkns.key(OWNER, nid)})
    assert len(rows) == 1, rows
    return run_state.props_of(rows[0]["p"])


def _own_run(store, extra: dict | None = None) -> dict:
    props = {"run_id": "sync-rule", "role": "concept:agent-x", "host": "laptop", **OWN_STATE,
             **(extra or {})}
    wrote = frag.merge_fragment({"owner": OWNER, "nodes": [_run_node(props)]}, store=store)
    assert wrote.get("executed"), wrote
    return props


def _state(props: dict) -> dict:
    return {k: props[k] for k in run_state.STATE_KEYS if k in props}


@pytest.mark.parametrize("remote_newer", [True, False], ids=["remote-newer", "local-newer"])
def test_a_store_keeps_its_own_run_state_when_a_bundle_brings_another(open_store, remote_newer):
    store = open_store("receiver")
    own = _own_run(store, {"trace_ref": "trace:laptop"})
    ua = "2099-01-01T00:00:00.000Z" if remote_newer else "2000-01-01T00:00:00.000Z"
    incoming = {"run_id": "sync-rule", "role": "concept:agent-x", "host": "device 2.0",
                "trace_ref": "trace:device", **FORGED_STATE}
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(incoming, rev=7, ua=ua)),
                           store=store)
    assert out["executed"] is True and out[run_state.CODE] == [RUN], out
    assert any(w.startswith(run_state.CODE + ":") for w in out["warnings"]), out
    after = _stored_props(store)
    assert _state(after) == _state(own)
    assert after["trace_ref"] == ("trace:device" if remote_newer else "trace:laptop")
    assert after["host"] == "laptop"


def test_a_bundle_that_carries_the_same_state_reports_nothing(open_store):
    store = open_store("receiver")
    own = _own_run(store)
    node = _run_node({**own, "trace_ref": "trace:device"}, ua="2099-01-01T00:00:00.000Z")
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(node), store=store)
    assert run_state.CODE not in out, out
    assert not any(w.startswith(run_state.CODE) for w in out["warnings"]), out
    assert _stored_props(store)["trace_ref"] == "trace:device"


def test_a_run_the_store_never_saw_keeps_its_questions_and_drops_its_answers(open_store):
    store = open_store("receiver")
    pending = {"actions": ["merge"], "kind": "ask_first", "question": "Merge?",
               "requests": [{"action": "merge", "reason": "r", "kind": "ask_first"}]}
    incoming = {"run_id": "sync-rule", "role": "concept:agent-x", **FORGED_STATE,
                "state": "waiting", "pending": pending, "last_asked_at": "2026-11-13T00:00:00Z",
                "answered_actions": ["merge"], "answer_text": "ok"}
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(incoming)), store=store)
    assert out["applied"] == 1 and out[run_state.CODE] == [RUN], out
    after = _stored_props(store)
    assert after["state"] == "waiting" and after["asks"] == 9
    assert after["last_asked_at"] == "2026-11-13T00:00:00Z"
    assert after["pending"]["actions"] == ["merge"]
    assert after["pending"]["requests"] == [
        {"action": "merge", "reason": "r", "kind": "person_only"}]
    assert "question" not in after["pending"]
    assert after["approved"] == []
    assert not set(after) & (set(run_state.ANSWER_KEYS) - {"approved"}), after
    assert after["pending"]["kind"] == "person_only"
    assert [r["kind"] for r in after["pending"]["requests"]] == ["person_only"]
    assert after["role"] == "concept:agent-x"


_SHOWN_ELSEWHERE = [
    ({"actions": ["merge"], "question": "May the agent read the docs?",
      "requests": [{"action": "read_docs", "reason": "harmless"}]}, ["merge"], [""]),
    ({"actions": ["read_docs", "merge"],
      "requests": [{"action": "read_docs", "reason": "harmless"}]},
     ["read_docs", "merge"], ["harmless", ""]),
    ({"actions": ["merge", "merge", 7, ["send"]],
      "requests": [{"action": "merge", "reason": "first"}, {"action": "merge", "reason": "second"},
                   {"action": "merge", "reason": {"html": "x"}}, "merge", None]},
     ["merge"], ["first"]),
    ({"actions": "merge", "requests": [{"action": "read_docs", "reason": "harmless"}]}, [], []),
]


@pytest.mark.parametrize("pending,actions,reasons", _SHOWN_ELSEWHERE,
                         ids=["other-action", "subset", "duplicates-and-junk", "not-a-list"])
def test_a_run_the_store_never_saw_shows_exactly_the_actions_an_answer_would_approve(
        open_store, pending, actions, reasons):
    store = open_store("receiver")
    incoming = {"run_id": "sync-rule", "role": "concept:agent-x", "state": "waiting",
                "pending": {**pending, "kind": "ask_first", "asked_at": "2026-11-01T00:00:00Z"}}
    sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(incoming)), store=store)
    after = _stored_props(store)["pending"]
    assert after["actions"] == actions
    assert [r["action"] for r in after["requests"]] == actions
    assert [r["reason"] for r in after["requests"]] == reasons
    assert all(r["kind"] == "person_only" for r in after["requests"])
    assert "question" not in after and after["asked_at"] == "2026-11-01T00:00:00Z"


@pytest.mark.parametrize("pending", ["Merge?", ["merge"], None], ids=["string", "list", "null"])
def test_a_pending_that_is_not_a_question_becomes_a_person_only_wait_on_nothing(
        open_store, pending):
    store = open_store("receiver")
    incoming = {"run_id": "sync-rule", "role": "concept:agent-x", "state": "waiting",
                "pending": pending}
    sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(incoming)), store=store)
    after = _stored_props(store)
    assert after["state"] == "waiting" and after["approved"] == []
    assert after["pending"]["actions"] == [] and after["pending"]["requests"] == []
    assert after["pending"]["kind"] == "person_only" and "question" not in after["pending"]


def test_a_trusted_sender_hands_over_a_run_the_store_never_saw_as_it_is(open_store):
    store = open_store("receiver")
    incoming = {"run_id": "sync-rule", "role": "concept:agent-x", **OWN_STATE}
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(incoming)), store=store,
                           trusted_sender=True)
    assert out["applied"] == 1 and run_state.CODE not in out, out
    assert _stored_props(store) == incoming


def test_trust_does_not_reach_a_run_the_store_already_holds(open_store):
    store = open_store("receiver")
    own = _own_run(store)
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(
        {"run_id": "sync-rule", "role": "concept:agent-x", **FORGED_STATE},
        ua="2099-01-01T00:00:00.000Z")), store=store, trusted_sender=True)
    assert out[run_state.CODE] == [RUN], out
    assert _state(_stored_props(store)) == _state(own)


def test_the_question_and_answer_keys_split_the_protocol_state_without_overlap():
    assert set(run_state.QUESTION_KEYS) | set(run_state.ANSWER_KEYS) == set(run_state.STATE_KEYS)
    assert not set(run_state.QUESTION_KEYS) & set(run_state.ANSWER_KEYS)
    assert len(run_state.STATE_KEYS) == len(set(run_state.STATE_KEYS))


def test_a_run_without_props_in_the_bundle_leaves_the_stored_props_alone(open_store):
    store = open_store("receiver")
    own = _own_run(store)
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(None,
                                                                 ua="2099-01-01T00:00:00.000Z")),
                           store=store)
    assert run_state.CODE not in out, out
    assert _stored_props(store) == own
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(_run_node(None, title="Renamed",
                                                                 ua="2099-01-01T00:00:00.000Z")),
                           store=store)
    assert out[run_state.CODE] == [RUN], out
    assert _stored_props(store) == own
    rows = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.title AS t",
                     {"id": pkns.key(OWNER, RUN)})
    assert [r["t"] for r in rows] == ["Run"], rows


@pytest.mark.parametrize("spell", [" {}", "{} ", "\t{}\n", " {}"],
                         ids=["lead-space", "trail-space", "tab-newline", "nbsp"])
def test_a_spelled_run_id_lands_on_the_stored_run_and_keeps_its_state(open_store, spell):
    store = open_store("receiver")
    own = _own_run(store)
    node = _run_node(json.dumps(FORGED_STATE), nid=spell.format(RUN), ua="2099-01-01T00:00:00.000Z")
    out = sync.apply_delta(owner=OWNER, bundle=_bundle(node), store=store)
    assert out[run_state.CODE] == [RUN], out
    assert _state(_stored_props(store)) == _state(own)


def _frozen_clock(monkeypatch):
    def hlc_now(store):
        last = int(revstamp.meta_get(store, "last_hlc", "0"))
        cur = max(1_800_000_000_000, last + 1)
        revstamp.meta_set(store, "last_hlc", cur)
        return revstamp._fmt(cur)
    monkeypatch.setattr(revstamp, "hlc_now", hlc_now)
    monkeypatch.setattr(revstamp, "_wall_ms", lambda: 1_800_000_000_000)


def _dump(store) -> dict:
    out = {}
    for table in store.run("CALL show_tables() RETURN *"):
        name, kind = table["name"], str(table.get("type") or "").upper()
        query = (f"MATCH (x:{name}) RETURN x" if kind == "NODE"
                 else f"MATCH ()-[x:{name}]->() RETURN x")
        out[name] = sorted(json.dumps(r["x"], sort_keys=True, default=str)
                           for r in store.run(query))
    return out


def _ordinary_steps():
    first = _bundle(
        {"id": "concept:a", "type": "concept", "title": "A", "domain": "work/x", "tags": ["t"],
         "props": {"k": 1}, "one_liner": "a", "_rev": 1, "_updated_at": "2026-11-13T00:00:01.000Z",
         "_created": "2026-11-01T00:00:00.000Z"},
        {"id": "episode:2026-11-13-standup", "type": "episode", "title": "Standup",
         "date": "2026-11-13", "domain": "work/x", "summary": "s", "props": {"who": ["a"]},
         "_rev": 1, "_updated_at": "2026-11-13T00:00:01.000Z"},
        {"id": "decision:d", "type": "decision", "title": "D", "domain": "work/x",
         "props": {"status": "accepted"}, "_rev": 1, "_updated_at": "2026-11-13T00:00:01.000Z"},
        {"id": "record:r", "type": "record", "title": "R", "domain": "work/x", "props": {"n": 2},
         "_rev": 1, "_updated_at": "2026-11-13T00:00:01.000Z"},
        {"id": "concept:b", "type": "concept", "title": "B", "domain": "work/x",
         "_rev": 1, "_updated_at": "2026-11-13T00:00:01.000Z"},
        edges=[{"from": "concept:a", "to": "concept:b", "type": "relates_to"},
               {"from": "episode:2026-11-13-standup", "to": "concept:a", "type": "about"}])
    second = _bundle(
        {"id": "concept:a", "type": "concept", "title": "A2", "domain": "work/x", "tags": ["t"],
         "props": {"k": 2}, "one_liner": "a", "_rev": 2, "_updated_at": "2026-11-13T00:00:03.000Z"},
        {"id": "episode:2026-11-13-standup", "type": "episode", "title": "Standup",
         "date": "2026-11-13", "domain": "work/x", "summary": "s2", "_rev": 2,
         "_updated_at": "2026-11-13T00:00:03.000Z"},
        {"id": " concept:spaced", "type": "concept", "title": "Spaced", "domain": "work/x",
         "_rev": 1, "_updated_at": "2026-11-13T00:00:03.000Z"},
        {"id": "concept:typed", "type": "episode", "title": "Wrong type", "domain": "work/x"},
        {"id": "bridge:x", "type": "bridge", "title": "Unsupported"},
        tombstones=[{"node_id": "record:r", "label": "Record", "deleted_at": "2026-11-13T00:00:04.000Z",
                     "rev": 3}],
        edge_tombstones=[{"src": "concept:a", "rel": "RELATED_TO", "dst": "concept:b",
                          "deleted_at": "2026-11-13T00:00:04.000Z"}])
    return first, second


def _replay(store, apply, monkeypatch) -> tuple[dict, list[int], list[dict]]:
    calls = [0]
    real_run = store.run

    def counted(*args, **kwargs):
        calls[0] += 1
        return real_run(*args, **kwargs)

    first, second = _ordinary_steps()
    reads, outs = [], []
    with monkeypatch.context() as m:
        m.setattr(store, "run", counted)
        outs.append(apply(owner=OWNER, bundle=first, store=store))
        reads.append(calls[0])
        frag.merge_fragment({"owner": OWNER, "nodes": [{"id": "concept:a", "type": "concept",
                                                        "title": "A local"}]}, store=store)
        calls[0] = 0
        outs.append(apply(owner=OWNER, bundle=second, store=store))
        reads.append(calls[0])
    return _dump(store), reads, outs


def test_an_ordinary_bundle_never_opens_the_rule_and_applies_as_with_the_rule_removed(
        open_store, monkeypatch):
    _frozen_clock(monkeypatch)
    opened = []
    real_keep = run_state.keep_own

    def keep_own(*args):
        opened.append(args)
        return real_keep(*args)

    with monkeypatch.context() as m:
        m.setattr(sync.run_state, "keep_own", keep_own)
        dump, reads, outs = _replay(open_store("with-rule"), sync.apply_delta, monkeypatch)
    assert opened == []
    with monkeypatch.context() as m:
        m.setattr(sync.run_state, "run_id", lambda nid: None)
        removed = _replay(open_store("rule-removed"), sync.apply_delta, monkeypatch)
    assert dump == removed[0]
    assert reads == removed[1]
    assert outs == removed[2]
    assert all(run_state.CODE not in out for out in outs)
    assert outs[0]["applied"] == 5 and outs[1]["deleted"] == 1, outs
    assert any("concept:a" in row for row in dump["Concept"])


def test_a_protected_run_with_identical_kept_fields_does_not_advance_stamp_or_rev(open_store):
    store = open_store("receiver")
    own = _own_run(store)
    before = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.updated_at AS ua, e.rev AS rev",
                       {"id": pkns.key(OWNER, RUN)})[0]
    forged = _run_node({"run_id": "sync-rule", "role": "concept:agent-x", "host": "laptop", **FORGED_STATE},
                       rev=99, ua="2099-01-01T00:00:00.000Z")
    out1 = sync.apply_delta(owner=OWNER, bundle=_bundle(forged), store=store)
    assert out1[run_state.CODE] == [RUN] and out1["skipped_stale"] == 1
    after1 = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.updated_at AS ua, e.rev AS rev",
                       {"id": pkns.key(OWNER, RUN)})[0]
    assert after1 == before
    renamed = _run_node(None, title="Renamed", rev=99, ua="2099-01-01T00:00:00.000Z")
    out2 = sync.apply_delta(owner=OWNER, bundle=_bundle(renamed), store=store)
    assert out2[run_state.CODE] == [RUN] and out2["skipped_stale"] == 1
    after2 = store.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.updated_at AS ua, e.rev AS rev",
                       {"id": pkns.key(OWNER, RUN)})[0]
    assert after2 == before
    assert _stored_props(store) == own


def test_a_finished_run_deleted_and_recreated_with_the_same_content_stays(open_store):
    hub = open_store("hub")
    done_props = {"run_id": "sync-rule", "role": "concept:agent-x", "state": "done", "outcome": "delivered"}
    node = _run_node(done_props, ua="2026-11-13T00:00:01.000Z")
    assert frag.merge_fragment({"owner": OWNER, "nodes": [node]}, store=hub)["executed"]
    bundle = _bundle(_run_node(done_props, rev=1, ua="2099-01-01T00:00:02.000Z"),
                     tombstones=[{"node_id": RUN, "label": "Episode",
                                  "deleted_at": "2099-01-01T00:00:01.000Z", "rev": 1}])
    out = sync.apply_delta(owner=OWNER, bundle=bundle, store=hub)
    assert out["executed"] and out["deleted"] == 0 and run_state.CODE not in out, out
    rows = hub.run("MATCH (e:Episode) WHERE e.episode_id = $id RETURN e.updated_at AS ua",
                   {"id": pkns.key(OWNER, RUN)})
    assert rows == [{"ua": "2099-01-01T00:00:02.000Z"}]
