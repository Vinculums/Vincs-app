from __future__ import annotations

from contextlib import nullcontext

import pytest

from api import fragment, type_cache, type_reasoning
from api.server import VincApp
from tests.core.test_space_shape_write import app_for, env, store  # noqa: F401
from tests.core.test_type_cache import seed
from tests.core.test_type_contract import OWNER


def _data(st):
    nodes = [{"id": "x:r1", "type": "rock", "title": "r1"}, {"id": "x:p1", "type": "person", "title": "p1"}]
    nodes += [{"id": f"x:e{i}", "type": "person", "title": f"e{i}"} for i in range(7)]
    edges = [{"from": "x:r1", "to": "x:p1", "type": "manages", "confidence": 0.9}]
    edges += [{"from": f"x:e{i}", "to": f"x:e{i + 1}", "type": "reports_to", "confidence": 0.9} for i in range(6)]
    fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=st)


@pytest.fixture
def seeded(store):  # noqa: F811
    seed(store)
    _data(store)
    type_cache.CACHE.clear()
    return store


def _count(st):
    return (st.run("MATCH (n) RETURN count(n) AS n") or [{}])[0]["n"], \
        (st.run("MATCH ()-[r]->() RETURN count(r) AS n") or [{}])[0]["n"]


class TestReason:
    def test_reports_only_what_read_time_expansion_misses(self, seeded):
        rep = type_reasoning.run(seeded, OWNER)
        assert rep["state"] == "done" and rep["stored_in_graph"] is False
        types = {(t["node"], t["type"]) for t in rep["entailments"]["types"]}
        assert ("x:r1", "person") in types and ("x:e0", "employee") in types
        assert not [t for t in rep["entailments"]["types"] if t["type"] == "agent" and t["node"].startswith("x:e")]
        edges = {(e["from"], e["rel"], e["to"]) for e in rep["entailments"]["edges"]}
        assert ("x:e0", "reports_to", "x:e5") in edges and ("x:e0", "reports_to", "x:e6") in edges
        assert ("x:e0", "reports_to", "x:e2") not in edges
        assert ("x:e0", "manages", "x:e1") not in edges and ("x:p1", "managed_by", "x:r1") not in edges
        assert ("x:e1", "managed_by", "x:e0") in edges

    def test_entailed_disjointness_is_an_inconsistency(self, seeded):
        rep = type_reasoning.run(seeded, OWNER)
        dw = [i for i in rep["inconsistencies"]["items"] if i["rule"] == "cax-dw"]
        assert {(i["node"], tuple(i["types"]), i["via"]) for i in dw} == {
            ("x:r1", ("agent", "rock"), "entailed"), ("x:r1", ("person", "rock"), "entailed")}
        assert rep["consistent"] is False

    def test_run_writes_nothing_to_the_graph(self, seeded):
        before = _count(seeded)
        type_reasoning.run(seeded, OWNER)
        assert _count(seeded) == before

    def test_caps_stop_cleanly(self, seeded):
        assert type_reasoning.run(seeded, OWNER, max_nodes=3)["reason"] == "node_cap"
        assert type_reasoning.run(seeded, OWNER, max_triples=5)["reason"] == "triple_cap"
        ticks = iter([0.0, 0.0, 100.0] + [100.0] * 50)
        rep = type_reasoning.run(seeded, OWNER, max_seconds=1, clock=lambda: next(ticks))
        assert rep["state"] == "stopped" and rep["reason"] == "time_cap"
        rep = type_reasoning.run(seeded, OWNER, memory=lambda: {"current": 90, "limit": 100})
        assert rep["state"] == "stopped" and rep["reason"] == "memory_watch"

    def test_another_owner_sees_nothing(self, seeded):
        rep = type_reasoning.run(seeded, "user:someone-else")
        assert rep["input"]["nodes"] == 0 and rep["entailments"]["total"] == 0


class _Now:
    def __init__(self, target, name, daemon):
        self.target = target

    def start(self):
        self.target()


class TestJobs:
    def test_route_runs_off_thread_and_saves_a_report_outside_the_graph(self, seeded, tmp_path, monkeypatch):
        app = app_for(seeded)
        app._open_reader = lambda: nullcontext(seeded)
        app._type_reasoning = type_reasoning.Jobs(str(tmp_path), memory=lambda: None, thread=_Now)
        status, res = VincApp.write_type_reason(app, {"owner": OWNER})
        assert status == 200 and res["state"] == "started"
        status, got = VincApp.read_type_reason(app, {"owner": OWNER})
        assert status == 200 and got["state"] == "done" and got["running"] is False
        assert (tmp_path / "reports" / "type-reasoning").is_dir()
        fresh = type_reasoning.Jobs(str(tmp_path))
        assert fresh.report(OWNER)["entailments"]["total"] == got["entailments"]["total"]
        assert fresh.report("user:someone-else")["state"] == "none"
        status, diag = VincApp.read_diagnose(app, {"owner": OWNER, "kind": "type_reasoning"})
        assert status == 200 and diag["state"] == "done"

    def test_memory_pressure_refuses_and_one_run_at_a_time(self, seeded, tmp_path):
        app = app_for(seeded)
        app._open_reader = lambda: nullcontext(seeded)
        jobs = type_reasoning.Jobs(str(tmp_path), memory=lambda: (lambda: {"current": 80, "limit": 100}))
        assert jobs.start(app._open_reader, OWNER)["reason"] == "memory_watch"
        held = type_reasoning.Jobs(str(tmp_path), memory=lambda: None, thread=lambda **kw: type("T", (), {"start": lambda s: None})())
        assert held.start(app._open_reader, OWNER)["state"] == "started"
        assert held.start(app._open_reader, OWNER)["state"] == "busy"
        assert held.report(OWNER)["running"] is True


class _Tax:
    types = frozenset()
    relations = {"concept:relation.p": {"super_relations": [], "sub_relations": [], "inverse": None,
                                         "symmetric": False, "transitive": False, "max_depth": None,
                                         "domain": [], "range": []}}
    definitions = {"concept:relation.p": {"asymmetric": True, "irreflexive": False}}

    def memberships(self, asserted):
        return set(asserted)

    def disjoint_with(self, a, b):
        return False


def test_asymmetric_self_loop_reports_once_and_pairs_once():
    budget = type_reasoning.Budget(max_seconds=60, max_triples=10**6)
    rep = type_reasoning.reason(_Tax(), {"nodes": {}, "edges": [("a", "p", "a"), ("b", "p", "c"), ("c", "p", "b")]},
                                budget)
    asyp = sorted((i["from"], i["to"]) for i in rep["inconsistencies"]["items"] if i["rule"] == "prp-asyp")
    assert asyp == [("a", "a"), ("b", "c")]


def test_a_save_crash_does_not_leave_the_job_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(type_reasoning, "save", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    jobs = type_reasoning.Jobs(str(tmp_path), memory=lambda: None, thread=_Now,
                               runner=lambda *a, **k: {"kind": "type_reasoning", "owner": "u", "state": "done"})
    assert jobs.start(lambda: nullcontext(None), "u")["state"] == "started"
    assert jobs.report("u")["running"] is False and jobs.report("u")["saved"] is False
    assert jobs.start(lambda: nullcontext(None), "u")["state"] == "started"
