from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import qplan  # noqa: E402
from store.backend import Plan  # noqa: E402


def codes(stmt, rows=None):
    return {n["code"] for n in qplan.lint(stmt, rows=rows)}


def test_lint_codes():
    assert "vinc.unlabeled_traversal" in codes("MATCH SHORTEST 1 (n)-[]-{1,3}(m) RETURN m")
    assert "vinc.unlabeled_traversal" not in codes("MATCH SHORTEST 1 (n)-[:R]-{1,3}(m) RETURN m")
    assert "vinc.trail_into_distinct" in codes("MATCH (n)-[:R]-{1,3}(m) RETURN DISTINCT m.id")
    assert "vinc.trail_into_distinct" not in codes("MATCH SHORTEST 1 (n)-[:R]-{1,3}(m) RETURN DISTINCT m")
    assert "vinc.native_walk" in codes("MATCH (a)-[:PARENT_OF*0..3]->(b) RETURN b")
    assert "vinc.or_seed_predicate" in codes("MATCH (n) WHERE n.a = $x OR n.b = $x MATCH (n)-[]-{1,2}(m) RETURN m")
    assert "vinc.hub_fanout" in codes("MATCH SHORTEST 1 (n)-[:R]-{1,2}(m) RETURN m", rows=10_000)
    assert "vinc.hub_fanout" not in codes("MATCH (n) RETURN n", rows=10_000)
    for note in qplan.lint("MATCH (n)-[]-{1,3}(m) RETURN DISTINCT m"):
        assert note["relate_decline"]


def test_semantics_and_depth():
    assert qplan.semantics_of("MATCH p = ALL SHORTEST (a)-[:R]-{1,6}(b) RETURN p") == ("ALL_SHORTEST", 6)
    assert qplan.semantics_of("MATCH SHORTEST 1 (a)-[]-{1,2}(b) RETURN b") == ("SHORTEST", 2)
    assert qplan.semantics_of("MATCH (a)-[]-{1,4}(b) RETURN b") == ("TRAIL", 4)


def test_hash_strips_literals():
    assert qplan.statement_hash("MATCH (n) WHERE n.x = 'a' LIMIT 5") == \
        qplan.statement_hash("MATCH (n)  WHERE n.x = 'b' LIMIT 9")


class Fake:
    def __init__(self, tmp):
        self.tmp = tmp
        self.explained = []
        self.profiled = threading.Event()
        self.profiled_statements = []

    def explain(self, q, p=None):
        self.explained.append(q)
        return Plan(statement=q, operators=[{"operator": "SCAN", "rows": 1, "time_ms": 0.1}])

    def profile(self, q, p=None, *, timeout_s=None):
        self.timeouts = getattr(self, "timeouts", []) + [timeout_s]
        self.profiled_statements.append(q)
        self.profiled.set()
        return Plan(statement=q, operators=[{"operator": "SCAN", "rows": 1, "time_ms": 0.1}],
                    profiled=True)


def records(folder):
    return [json.loads(line) for f in sorted(Path(folder).glob("*.jsonl"))
            for line in f.read_text().splitlines()]


def test_record_has_no_parameter_values_and_explains_once(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN_SAMPLE", "0")
    monkeypatch.setenv("VINC_QPLAN", "on")
    st = Fake(tmp_path)
    q = "MATCH SHORTEST 1 (n)-[]-{1,2}(m:Concept) WHERE n.id = $seed RETURN m.id AS id unique_one"
    for _ in range(3):
        assert qplan.observe(st, "subgraph_ids", q, {"seed": "owner-secret"}, lambda: [{"id": 1}]) == [{"id": 1}]
    recs = records(tmp_path)
    assert len(recs) == 3 and len(st.explained) == 1
    blob = json.dumps(recs)
    assert "owner-secret" not in blob
    r = recs[0]
    for key in ("plan_name", "statement_hash", "engine", "engine_version", "semantics", "depth",
                "wall_ms", "rows", "notifications", "params_hash"):
        assert key in r
    assert r["schema"] == "vinc.qplan/v1" and r["semantics"] == "SHORTEST" and r["depth"] == 2
    assert not st.profiled_statements


def test_profile_mode_runs_in_background_and_never_on_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN", "profile")
    st = Fake(tmp_path)
    qplan.observe(st, "w", "MERGE (n:Concept {concept_id: $x})", {"x": 1}, lambda: [])
    qplan.observe(st, "r", "MATCH (n:Concept) RETURN n profile_case", None, lambda: [])
    qplan.observe(st, "w", "CALL DROP_FTS_INDEX('Chunk', 'chunk_ft')", None, lambda: [])
    qplan.observe(st, "w", "CHECKPOINT", None, lambda: [])
    assert st.profiled.wait(5)
    assert st.profiled_statements == ["MATCH (n:Concept) RETURN n profile_case"]
    assert st.timeouts == [qplan.PROFILE_TIMEOUT_S]


def test_off_records_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN", "off")
    qplan.observe(Fake(tmp_path), "x", "MATCH (n) RETURN n", None, lambda: [])
    assert records(tmp_path) == []


def test_errors_are_recorded_and_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN_SAMPLE", "0")
    monkeypatch.delenv("VINC_QPLAN", raising=False)

    def boom():
        raise ValueError("x")
    with pytest.raises(ValueError):
        qplan.observe(Fake(tmp_path), "x", "MATCH (n) RETURN n err_case", None, boom)
    assert records(tmp_path)[0]["error_class"] == "ValueError"


def test_ring_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(qplan, "RING_BYTES", 2000)
    for i in range(3):
        (tmp_path / f"2026-01-0{i + 1}.jsonl").write_text("x" * 900 + "\n")
    qplan.write({"schema": qplan.SCHEMA, "plan_name": "p", "pad": "y" * 300}, tmp_path)
    total = sum(f.stat().st_size for f in tmp_path.glob("*.jsonl"))
    assert total <= 2000
    assert not (tmp_path / "2026-01-01.jsonl").exists()


def test_summary_and_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    for ms in (1, 2, 3, 4, 100):
        qplan.write({"schema": qplan.SCHEMA, "plan_name": "subgraph_ids", "wall_ms": ms,
                     "notifications": [{"code": "vinc.unlabeled_traversal"}]}, tmp_path)
    s = qplan.summarize(tmp_path)["plans"][0]
    assert s["count"] == 5 and s["p50_ms"] == 3 and s["p95_ms"] == 100
    assert s["notifications"] == {"vinc.unlabeled_traversal": 5}
    from api import cli_parser, cli_tools
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    cli_parser.add_diagnose(sub)
    out, code = cli_tools.run(ap.parse_args(["diagnose", "qplan"]))
    assert code is None and out["plans"][0]["plan_name"] == "subgraph_ids"


def _hub_lines(err):
    return [l for l in err.getvalue().splitlines() if l.startswith("vinc: qplan ")]


def test_hub_emits_only_slow_or_noted_reads_and_a_minute_aggregate(tmp_path, monkeypatch, capsys):
    import io
    import contextlib
    monkeypatch.setenv("VINC_HUB_MODE", "1")
    monkeypatch.setattr(qplan, "_hub_agg", {})
    monkeypatch.setattr(qplan, "_hub_noted_at", {})
    monkeypatch.setattr(qplan, "_hub_minute", [0])
    err = io.StringIO()
    base = {"schema": qplan.SCHEMA, "plan_name": "p", "statement_hash": "h1", "wall_ms": 3.0,
            "notifications": []}
    with contextlib.redirect_stderr(err):
        for i in range(100):
            qplan.hub_emit(base, now=600.0 + i * 0.1)
    assert _hub_lines(err) == []
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        qplan.hub_emit({**base, "wall_ms": 900.0}, now=620.0)
        noted = {**base, "statement_hash": "h2", "notifications": [{"code": "vinc.hub_fanout"}]}
        for i in range(5):
            qplan.hub_emit(noted, now=621.0 + i)
        qplan.hub_emit(noted, now=621.0 + qplan.HUB_NOTE_EVERY_S + 1)
    assert len(_hub_lines(err)) == 3
    agg = [l for l in err.getvalue().splitlines() if l.startswith("vinc: qplan-agg ")]
    assert agg and json.loads(agg[0].split(" ", 2)[2])["count"] == 106


def test_observe_on_hub_does_not_print_every_read(tmp_path, monkeypatch):
    import io
    import contextlib
    monkeypatch.setenv("VINC_HUB_MODE", "1")
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN_SAMPLE", "0")
    monkeypatch.delenv("VINC_QPLAN", raising=False)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        for i in range(100):
            qplan.observe(Fake(tmp_path), "subgraph_ids", "MATCH (n) WHERE n.id=$s RETURN n hubcase",
                          {"s": i}, lambda: [{"id": 1}])
    assert _hub_lines(err) == []
    assert len(records(tmp_path)) == 100


def test_only_one_profile_runs_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path))
    monkeypatch.setenv("VINC_QPLAN", "profile")
    gate = threading.Event()
    calls = []

    class Slow(Fake):
        def profile(self, q, p=None, *, timeout_s=None):
            calls.append(q)
            gate.wait(5)
            return Plan(statement=q, profiled=True)
    st = Slow(tmp_path)
    for i in range(5):
        qplan.observe(st, "x", f"MATCH (n) RETURN n single_{i}", None, lambda: [])
    assert len(calls) == 1
    gate.set()
