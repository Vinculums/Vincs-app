from __future__ import annotations

import json

from api import import_common as ic
from api import vault_import


def _size(chunk: list[dict]) -> int:
    payload = {"nodes": [i for i in chunk if "id" in i], "edges": [i for i in chunk if "from" in i]}
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def test_batches_without_a_byte_bound_slice_by_items_only():
    items = [{"id": f"concept:n{i}", "props": {"t": "x" * 50_000}} for i in range(450)]
    got = ic.batches(items, max_bytes=None)
    assert [len(b) for b in got] == [400, 50]
    assert got == vault_import.batches(items, max_bytes=None)


def test_batches_split_by_items_when_small():
    items = [{"id": f"concept:n{i}"} for i in range(801)]
    assert [len(b) for b in ic.batches(items)] == [400, 400, 1]


def test_batches_split_by_bytes_and_every_call_stays_under_the_bound():
    items = [{"id": f"concept:n{i}", "props": {"t": "한" * 20_000}} for i in range(120)]
    got = ic.batches(items)
    assert len(got) > 1
    assert [i for b in got for i in b] == items
    assert all(_size(b) < ic.BATCH_BYTES for b in got)
    assert all(_size(b + [items[0]]) > ic.BATCH_BYTES for b in got[:-1])


def test_an_item_larger_than_the_bound_travels_alone():
    big = {"id": "concept:big", "props": {"t": "x" * (ic.BATCH_BYTES + 1)}}
    small = {"from": "concept:a", "to": "concept:b", "type": "relates_to"}
    assert ic.batches([small, big, small]) == [[small], [big], [small]]


def test_batches_of_nothing_are_empty():
    assert ic.batches([]) == []
    assert ic.batches([], max_bytes=None) == []


def test_the_report_skeleton_keeps_its_sections_between_target_and_calls():
    report = ic.report_skeleton("import.graph", dry_run=True, target="local", source="x", rows={})
    assert list(report) == ["kind", "executed", "applied", "dry_run", "target", "source", "rows",
                            "calls"]
    assert report["applied"] is False and report["calls"] == {"planned": 0, "made": 0}


def test_stop_exit_maps_stop_reasons_only():
    assert ic.stop_exit({"stopped": {"reason": "quota_exceeded"}}) == 6
    assert ic.stop_exit({"stopped": {"reason": "outcome_unknown"}}) == 7
    assert ic.stop_exit({"stopped": {"reason": "ingest_failed"}}) is None
    assert ic.stop_exit({}) is None


def test_quota_and_rate_messages_name_the_unit():
    report: dict = {}
    fit = ic._quota_fit(report, {"metered": True, "remaining": 5}, 10, 0, 1, noun="rows")
    assert fit == 4 and "sending 4 of 10 rows now" in report["stopped"]["message"]
    assert "rows already stored unchanged" in report["stopped"]["message"]
    session = ic._Session(lambda name, args: {}, lambda s: None)
    text = ic._stop_message("rate_limited", "slow", path=None, session=session, done=2, total=9,
                            noun="rows")
    assert "Stopped after 2 of 9 rows." in text
