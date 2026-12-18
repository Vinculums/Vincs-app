from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_topic_transfer import SOURCE, TARGET, TOPIC, STAMP, RawStore, seed, insert, plan
from test_topic_transfer_boundaries import add_row
from store.embedded_schema import meta_table_specs, render_embedded_ddl
from store.scoped_topic_inventory import read_scoped_inventory
from store.topic_transfer import (fingerprint, plan_transfer,
                                  read_snapshot, transformed_snapshot,
                                  retained_history_counts)
from topic_rehearsal import apply_rehearsal  # noqa: E402


def rejection(data, a="concept:a", b="concept:b", owner=SOURCE, key=None):
    row = {column: None for column in meta_table_specs()["_MergeRejection"]["cols"]}
    row.update(pair_key=key or owner + "|" + "|".join(sorted((a, b))), owner_id=owner,
               a_id=a, b_id=b, note="Keep distinct: 원문과 판단 보존", rejected_at="2020-01-02T03:04:05Z")
    data["meta"]["_MergeRejection"].append(row)
    return row


def outside_rejection(data):
    other = copy.deepcopy(data["nodes"]["Concept"][-1])
    other["concept_id"] += "2"
    data["nodes"]["Concept"].append(other)
    return rejection(data, "concept:other", "concept:other2")


def test_selected_rejection_preserves_note_time_and_outside_history():
    data = seed()
    chosen = rejection(data)
    outside = outside_rejection(data)
    original = copy.deepcopy(data)
    selected = plan(data)
    assert selected.ready, selected.blockers
    after = transformed_snapshot(data, selected, stamp=STAMP)
    expected = {**chosen, "owner_id": TARGET,
                "pair_key": TARGET + "|concept:a|concept:b"}
    assert after["meta"]["_MergeRejection"] == [expected, outside]
    assert data == original


@pytest.mark.parametrize("a,b", [("concept:a", "concept:absent"),
                                  ("concept:absent", "concept:also-absent")])
def test_proven_absent_endpoint_history_stays_personal(a, b):
    data = seed()
    row = rejection(data, a, b)
    chosen = plan(data)
    assert chosen.ready, chosen.blockers
    after = transformed_snapshot(data, chosen, stamp=STAMP)
    assert after["meta"]["_MergeRejection"] == [row]
    assert ("_MergeRejection", row["pair_key"]) not in chosen.selected
    assert retained_history_counts(data, chosen)["_MergeRejection"] == 1


@pytest.mark.parametrize("phase", [None, "nodes", "delete", "journal"])
def test_native_retained_history_exact_scoped_verification_and_rollback(tmp_path, phase):
    store = RawStore(tmp_path / "retained.db")
    try:
        for statement in render_embedded_ddl(dim=4):
            store.run(statement)
        data = seed()
        rows = [rejection(data, "concept:a", "concept:absent"),
                rejection(data, "concept:gone", "concept:also-gone")]
        rejection(data)
        outside_rejection(data)
        insert(store, data)
        before = read_snapshot(store)
        scoped = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC)
        chosen = plan(scoped.snapshot)
        assert not scoped.blockers and chosen.ready, (scoped.blockers, chosen.blockers)
        assert set(chosen.selected) == set(plan(before).selected)
        assert retained_history_counts(scoped.snapshot, chosen)["_MergeRejection"] == 2
        if phase:
            with pytest.raises(RuntimeError):
                apply_rehearsal(store, plan(before), run_id="retained", stamp=STAMP, fail_at=phase)
            assert fingerprint(read_snapshot(store)) == fingerprint(before)
        else:
            assert apply_rehearsal(store, plan(before), run_id="retained", stamp=STAMP) == "committed"
            after = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC, after=True)
            assert fingerprint(after.snapshot) == fingerprint(transformed_snapshot(scoped.snapshot, chosen, stamp=STAMP))
            actual = read_snapshot(store)["meta"]["_MergeRejection"]
            assert all(row in actual for row in rows)
    finally:
        store.close()


@pytest.mark.parametrize("foreign", [False, True])
def test_existing_ambiguous_endpoint_is_not_absence(foreign):
    data = seed()
    row = copy.deepcopy(data["nodes"]["Concept"][0])
    row["concept_id"] = SOURCE + "\x1fconcept:absent"
    row["owner_id"] = "user:foreign" if foreign else SOURCE
    row["domain"] = "outside"
    data["nodes"]["Concept"].append(row)
    rejection(data, "concept:a", "concept:absent")
    assert not plan(data).ready


@pytest.mark.parametrize("a,b,key,code", [
    ("concept:a", "concept:other", None, "merge_rejection_history_not_supported"),
    ("concept:missing", "concept:other", None, "merge_rejection_topic_membership_unknown"),
    ("concept:a", "concept:b", "malformed", "unsupported_merge_rejection_key"),
    ("concept:a", "concept:a", None, "unsupported_merge_rejection_key"),
])
def test_ambiguous_and_malformed_history_refused(a, b, key, code):
    data = seed()
    rejection(data, a, b, key=key)
    assert code in {blocker.split(":", 1)[0] for blocker in plan(data).blockers}


def test_unknown_membership_and_history_blockers_name_the_cause_without_raw_ids():
    data = seed()
    rejection(data, "concept:missing", "concept:other")
    add_row(data, "_Tombstone", node_id="concept:a", owner_id=SOURCE, label="Concept")
    blockers = plan(data).blockers
    unknown = [b for b in blockers if b.startswith("merge_rejection_topic_membership_unknown:")]
    deleted = [b for b in blockers if b.startswith("existing_tombstone_history_not_supported:")]
    assert [b.rsplit(":", 1)[0] for b in unknown] == ["merge_rejection_topic_membership_unknown:missing+outside"]
    assert [b.rsplit(":", 1)[0] for b in deleted] == ["existing_tombstone_history_not_supported:_Tombstone"]
    assert not any("concept:" in b for b in unknown + deleted)


def test_native_history_full_scoped_after_and_retry(tmp_path):
    store = RawStore(tmp_path / "history.db")
    try:
        for statement in render_embedded_ddl(dim=4):
            store.run(statement)
        data = seed()
        rejection(data)
        outside_rejection(data)
        insert(store, data)
        before = read_snapshot(store)
        chosen = plan(before)
        scoped = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC)
        scoped_plan = plan_transfer(scoped.snapshot, source=SOURCE, target=TARGET, topic=TOPIC)
        assert not scoped.blockers and scoped_plan.ready
        assert set(scoped_plan.selected) == set(chosen.selected)
        expected = transformed_snapshot(before, chosen, stamp=STAMP)
        assert apply_rehearsal(store, chosen, run_id="history", stamp=STAMP) == "committed"
        assert apply_rehearsal(store, chosen, run_id="history", stamp=STAMP) == "already_committed"
        actual = read_snapshot(store)
        actual["meta"]["_SyncMeta"] = [r for r in actual["meta"]["_SyncMeta"]
                                       if not r["key"].startswith("topic-transfer:run:")]
        assert fingerprint(actual) == fingerprint(expected)
        after = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC, after=True)
        assert fingerprint(after.snapshot) == fingerprint(transformed_snapshot(scoped.snapshot, scoped_plan, stamp=STAMP))
    finally:
        store.close()


@pytest.mark.parametrize("direction", ["incoming", "outgoing"])
def test_history_note_references_do_not_expand_selection(direction):
    data = seed()
    row = outside_rejection(data) if direction == "incoming" else rejection(data)
    target = "concept:a" if direction == "incoming" else "concept:other"
    row["note"] = "[[" + target + "]]"
    p = plan(data)
    if direction == "incoming":
        assert any(code.startswith("incoming_reference:") for code in p.blockers)
    else:
        assert "external_reference:" + target in p.preserved
        assert not any(code.startswith("external_reference:") for code in p.blockers)


@pytest.mark.parametrize("phase", ["nodes", "delete", "journal"])
def test_native_history_failure_rolls_back_without_losing_rejection(tmp_path, phase):
    store = RawStore(tmp_path / "rollback.db")
    try:
        for statement in render_embedded_ddl(dim=4):
            store.run(statement)
        data = seed()
        rejection(data)
        insert(store, data)
        before = read_snapshot(store)
        with pytest.raises(RuntimeError):
            apply_rehearsal(store, plan(before), run_id="history", stamp=STAMP, fail_at=phase)
        assert fingerprint(read_snapshot(store)) == fingerprint(before)
    finally:
        store.close()


def test_native_foreign_target_history_collision_refused(tmp_path):
    store = RawStore(tmp_path / "collision.db")
    try:
        for statement in render_embedded_ddl(dim=4):
            store.run(statement)
        data = seed()
        rejection(data)
        rejection(data, owner="user:foreign", key=TARGET + "|concept:a|concept:b")
        insert(store, data)
        before = fingerprint(read_snapshot(store))
        scoped = read_scoped_inventory(store, source=SOURCE, target=TARGET, topic=TOPIC)
        assert "key_collision:_MergeRejection" in scoped.blockers
        assert fingerprint(read_snapshot(store)) == before
    finally:
        store.close()


def test_foreign_legacy_row_with_the_same_id_does_not_hide_a_selected_endpoint():
    data = seed()
    row = copy.deepcopy(data["nodes"]["Concept"][0])
    row["concept_id"] = "concept:a"
    row["owner_id"] = "user:foreign"
    row["domain"] = "elsewhere"
    data["nodes"]["Concept"].append(row)
    rejection(data, "concept:a", "concept:b")
    chosen = plan(data)
    assert chosen.ready, chosen.blockers
    assert any(label == "_MergeRejection" for label, _ in chosen.selected)


def test_composed_endpoint_wins_over_a_legacy_row_of_the_same_owner():
    data = seed()
    row = copy.deepcopy(data["nodes"]["Concept"][0])
    row["concept_id"] = "concept:a"
    row["domain"] = "elsewhere"
    data["nodes"]["Concept"].append(row)
    rejection(data, "concept:a", "concept:b")
    chosen = plan(data)
    assert chosen.ready, chosen.blockers
    assert any(label == "_MergeRejection" for label, _ in chosen.selected)


def test_multiple_endpoint_rows_report_their_tables_without_ids():
    data = seed()
    for table, pk in (("Decision", "decision_id"), ("Record", "record_id")):
        row = copy.deepcopy(data["nodes"][table][0])
        row[pk] = SOURCE + "\x1fconcept:missing"
        row["domain"] = "elsewhere"
        data["nodes"][table].append(row)
    rejection(data, "concept:missing", "concept:b")
    codes = [b.rsplit(":", 1)[0] for b in plan(data).blockers
             if b.startswith("merge_rejection_topic_membership_unknown:")]
    assert codes == ["merge_rejection_topic_membership_unknown:"
                     "ambiguous_multiple(Decision/own,Record/own)+selected"]


def test_owner_concept_is_the_endpoint_when_the_same_id_sits_in_other_tables():
    data = seed()
    for table, pk in (("Episode", "episode_id"), ("Record", "record_id")):
        row = copy.deepcopy(data["nodes"][table][0])
        row[pk] = SOURCE + "\x1fconcept:a"
        data["nodes"][table].append(row)
    rejection(data, "concept:a", "concept:b")
    chosen = plan(data)
    assert not any(b.startswith("merge_rejection") for b in chosen.blockers), chosen.blockers
    assert any(label == "_MergeRejection" for label, _ in chosen.selected)
