from __future__ import annotations

import json

import pytest

from api import neighbors as nb, node_schema
from store import querybase, read_projection as rp

HUGE = "9" * 300_000
PASSED = ["2026", "2026-11", "2026-11-01", "0001-01-01"]
UNSET = [
    "", "   ", None, False, True, 0, 2026, 20261125, 20.26, [], ["2026"], {}, {"a": "2026"},
    "2026-1-1", "2026-1", "26-11-01", "202", "20261125", "2026-11-1", "2026-11-011",
    "2026/11/01", "2026.11.01", "2026-11-01T00:00:00Z", "2026-11-01 00:00:00",
    "2026-11-01Z", "2026-11-01\n2026", "2026-11-01\x00", "2026 11 01", "next week", "abc",
    "-2026", "+2026", "2026-", "2026-11-", "٢٠٢٦-١١-٠١", "２０２６", HUGE, HUGE + "-01-01", "1" * 11,
]
BOUND = 5_000


def _pair(source):
    return querybase.interval_of(source)


def _sources(key, value):
    return [{key: value}, json.dumps({key: value}, default=str)]


@pytest.mark.parametrize("value", PASSED)
@pytest.mark.parametrize("key", ["valid_from", "valid_until"])
def test_a_date_of_the_three_shapes_passes_as_written(key, value):
    for source in _sources(key, value):
        got = dict(zip(("valid_from", "valid_until"), _pair(source)))
        assert got[key] == value
        assert got["valid_until" if key == "valid_from" else "valid_from"] == ""


def test_a_padded_date_passes_without_its_padding():
    assert _pair({"valid_from": " 2026-09-01 ", "valid_until": "\t2026\n"}) == ("2026-09-01", "2026")


@pytest.mark.parametrize("value", UNSET, ids=lambda v: str(v)[:24] if not isinstance(v, str) else repr(v[:24]))
@pytest.mark.parametrize("key", ["valid_from", "valid_until"])
def test_anything_else_reads_as_unset(key, value):
    for source in _sources(key, value):
        assert _pair(source) == ("", "")


def test_the_shape_is_the_one_the_write_path_stores():
    for value in (v for v in PASSED + UNSET if isinstance(v, str) and v.isascii()):
        assert _pair({"valid_from": value})[0] == node_schema.normalize_time(value), repr(value[:24])
    assert _pair({"valid_from": "2026-13-45"}) == ("2026-13-45", "")


def test_one_bad_end_does_not_unset_the_other():
    assert _pair({"valid_from": "2026-09-01", "valid_until": HUGE}) == ("2026-09-01", "")
    assert _pair({"valid_from": "soon", "valid_until": "2026-11-25"}) == ("", "2026-11-25")


@pytest.mark.parametrize("source", [None, "", "   ", "not json", "[1, 2]", "null", "7", 7, [], {}, object()])
def test_a_source_that_is_not_an_object_reads_as_unset(source):
    assert _pair(source) == ("", "")


def _decision_row(value):
    return {"rel": "ABOUT", "dir": "in", "id": "decision:x", "title": "X", "domain": "d",
            "one_liner": "", "rev": 1, "updated_at": "t",
            "node_props": json.dumps({"valid_from": value, "valid_until": value})}


def _column_row(value):
    return {"rel": "ABOUT", "dir": "in", "id": "concept:x", "title": "X", "domain": "d",
            "one_liner": "", "rev": 1, "updated_at": "t", "valid_from": value, "valid_until": value}


def _by_neighbours(monkeypatch, row):
    monkeypatch.setattr(nb, "execute", lambda plan, cfg=None, store=None: {
        "executed": True, "rows": [row] if plan.kind == "neighbors" else []})
    out = nb.neighbors("concept:seed", owner="user:u")
    assert out["count"] == 1, out
    return out, (out["neighbors"][0]["valid_from"], out["neighbors"][0]["valid_until"])


def _by_summary(kind, value):
    node = {"id": f"{kind}:x", "label": "X", "kind": kind, "domain": "d", "degree": 1, "rev": 1}
    node.update({"props": {"valid_from": value, "valid_until": value}} if kind == "decision"
                else {"valid_from": value, "valid_until": value})
    out = rp.graph_summary({"kind": "graph", "executed": True, "seed": "concept:seed",
                            "nodes": [{"id": "concept:seed"}, node], "edges": []})
    got = out["nodes"][1]
    return out, (got.get("valid_from", ""), got.get("valid_until", ""))


@pytest.mark.parametrize("value", PASSED + UNSET, ids=lambda v: str(v)[:24] if not isinstance(v, str) else repr(v[:24]))
def test_the_neighbour_rows_and_the_graph_summary_read_a_value_the_same_way(monkeypatch, value):
    expect = _pair({"valid_from": value, "valid_until": value})
    for row, kind in ((_decision_row(value), "decision"), (_column_row(value), "concept"),
                      (_column_row(value), "record")):
        reply, neighbour = _by_neighbours(monkeypatch, row)
        assert neighbour == expect, (kind, "neighbours")
        assert len(json.dumps(reply)) < BOUND
        summary, node = _by_summary(kind, value)
        assert node == expect, (kind, "summary")
        assert len(json.dumps(summary)) < BOUND


def test_the_summary_leaves_the_key_out_when_the_value_reads_as_unset():
    out, _ = _by_summary("decision", HUGE)
    assert not {"valid_from", "valid_until"} & out["nodes"][1].keys()
    out, _ = _by_summary("record", "2026-11-01T00:00:00Z")
    assert not {"valid_from", "valid_until"} & out["nodes"][1].keys()


def test_a_column_wins_over_props_and_props_fill_the_gap(monkeypatch):
    row = {**_column_row("2026-01-01"), "node_props": json.dumps(
        {"valid_from": "2025-01-01", "valid_until": "2025-02-02"})}
    assert _by_neighbours(monkeypatch, row)[1] == ("2026-01-01", "2026-01-01")
    row = {**_column_row(""), "node_props": json.dumps(
        {"valid_from": "2025-01-01", "valid_until": HUGE})}
    assert _by_neighbours(monkeypatch, row)[1] == ("2025-01-01", "")
    row = {**_column_row(HUGE), "node_props": json.dumps({"valid_until": "2025-02-02"})}
    assert _by_neighbours(monkeypatch, row)[1] == ("", "2025-02-02")


def test_both_surfaces_use_the_one_reader():
    assert nb.row_interval is querybase.row_interval
    assert rp.interval_of is querybase.interval_of
    assert not hasattr(querybase, "_decision_interval")
