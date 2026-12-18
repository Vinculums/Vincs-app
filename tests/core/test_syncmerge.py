# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import syncmerge  # noqa: E402


def test_divergent_fields_both_survive():
    base = {"title": "T0", "summary": "S0", "domain": "d"}
    local = {"title": "T-laptop", "summary": "S0", "domain": "d"}
    remote = {"title": "T0", "summary": "S-web", "domain": "d"}
    merged, conflicts = syncmerge.three_way(base, local, remote, remote_newer=True)
    assert merged["title"] == "T-laptop"
    assert merged["summary"] == "S-web"
    assert conflicts == []


def test_same_field_conflict_lww_remote_wins():
    base = {"title": "T0"}
    local = {"title": "T-laptop"}
    remote = {"title": "T-web"}
    merged, conflicts = syncmerge.three_way(base, local, remote, remote_newer=True)
    assert merged["title"] == "T-web" and conflicts == ["title"]


def test_same_field_conflict_lww_local_wins():
    base = {"title": "T0"}
    local = {"title": "T-laptop"}
    remote = {"title": "T-web"}
    merged, conflicts = syncmerge.three_way(base, local, remote, remote_newer=False)
    assert merged["title"] == "T-laptop"
    assert conflicts == []


def test_remote_only_change_taken():
    base = {"title": "T0", "domain": "d0"}
    local = {"title": "T0", "domain": "d0"}
    remote = {"title": "T0", "domain": "d-new"}
    merged, _ = syncmerge.three_way(base, local, remote, remote_newer=False)
    assert merged["domain"] == "d-new"


def test_local_only_change_preserved():
    base = {"title": "T0", "domain": "d0"}
    local = {"title": "T-laptop", "domain": "d0"}
    remote = {"title": "T0", "domain": "d0"}
    merged, _ = syncmerge.three_way(base, local, remote, remote_newer=True)
    assert merged["title"] == "T-laptop"


def test_converge_same_value_no_conflict():
    base = {"title": "T0"}
    merged, conflicts = syncmerge.three_way(
        base, {"title": "SAME"}, {"title": "SAME"}, remote_newer=True)
    assert merged["title"] == "SAME" and conflicts == []


def test_empty_base_treats_differences_as_conflict():
    merged, conflicts = syncmerge.three_way(
        {}, {"title": "A"}, {"title": "B"}, remote_newer=True)
    assert merged["title"] == "B" and conflicts == ["title"]
    merged2, conflicts2 = syncmerge.three_way(
        {}, {"title": "A"}, {"title": "A"}, remote_newer=True)
    assert merged2["title"] == "A" and conflicts2 == []


def test_list_and_dict_fields_normalized():
    base = {"tags": ["a", "b"], "props": {"x": 1, "y": 2}}
    local = {"tags": ["a", "b"], "props": {"y": 2, "x": 1}}
    remote = {"tags": ["a", "b", "c"], "props": {"x": 1, "y": 2}}
    merged, conflicts = syncmerge.three_way(base, local, remote, remote_newer=False)
    assert merged["tags"] == ["a", "b", "c"]
    assert conflicts == []


def test_maps_equal_absorbs_representation():
    assert syncmerge.maps_equal({"t": ["a"], "p": None}, {"t": ["a"], "p": ""}) is True
    assert syncmerge.maps_equal({"p": {"a": 1, "b": 2}}, {"p": {"b": 2, "a": 1}}) is True
    assert syncmerge.maps_equal({"t": "x"}, {"t": "y"}) is False


def test_base_roundtrip():
    fields = {"title": "T", "tags": ["a"], "props": {"k": "v"}}
    assert syncmerge.parse_base(syncmerge.dump_base(fields)) == fields
    assert syncmerge.parse_base(None) == {} and syncmerge.parse_base("bad{") == {}
