import pytest

from api import roles as api_roles, role_contract
from store import path_index, pkns, querybase, validity
from test_role_discovery import OWNER, graph, ingest, role  # noqa: F401

DAY = "2026-11-27"

CLOSES = [
    "2026-11-27", "2026-11-26", "2026-11-01", "2026-11", "2026", "1999", "0001-01-01",
    "2026-11-01T00:00:00Z", "2026-11-01T00:00:00+09:00", "2026-11-01T00:00:00.250Z", "2026-11-01T00:00:00.123456789Z",
    "2026-11-01T00:00", "2026-11-01 00:00:00", "2026-11-26T23:59:59Z", "2026-11-01T00:00:00+0900",
    "2026-11-01T00:00:00+09", "2026-11-01T00:00:00-05:30", "2026-11T00:00Z", "2026T10:00",
    "2026-11-27T00:00:00Z", "2026-11-27T23:59:59+09:00",
    "  2026-11-26  ", "2026-11-27\n",
]
OPEN = [
    "1999-garbage", "2026-11-26zzz", "!!", "-5", "soon", "20261120", "2026/11/20", "2027-garbage",
    "2026-11-27x", "2026-11-28garbage", "2026-11-28", "2026-12", "2027", "2999-12-31",
    "2026-11-28T00:00:00Z", "2027-01-01T00:00:00Z", "2026-11-28T00:00:00-05:00",
    "", "   ", "not a date", "next week", "2026-11-", "2026-1-1", "26-11-01", "+2026", "-2026",
    "2026-11-01T", "2026-11-01Tgarbage", "2026-11-01T00:00:00Zjunk", "2026-11-01T0:00", "2026-11-01Z",
    "2026-11-01T00:00:00.Z", "2026-11-01T00:00:00+9", "2026-11-01T00:00:00 Z", "2026-11-01T24",
    "2026-11-26\x00", "2026-11-26 zzz", "٢٠٢٦-١١-٠١", "２０２６", "2026-11-01T٠٠:٠٠:٠٠Z", "9" * 300_000,
    "1999" + "-garbage" * 1000, "2026-11-01T00:00:00." + "9" * 300_000 + "x", "2026-11-01T00:00:00." + "9" * 300_000,
    "2026-13-01", "2026-00", "2026-00-10", "2026-02-30", "2026-11-31", "0000", "0000-01-01",
    None, False, True, 0, 20261120, 2026, 1.5, ["2026-11-01"], {"a": "2026-11-01"},
]


@pytest.mark.parametrize("value", CLOSES, ids=repr)
def test_a_whole_date_with_an_optional_time_closes_a_role_on_or_after_its_first_day(value):
    assert role_contract.closed(value, DAY) is True


@pytest.mark.parametrize("value", OPEN, ids=lambda v: repr(v)[:40])
def test_anything_else_is_unset_and_closes_nothing(value):
    assert role_contract.closed(value, DAY) is False


@pytest.mark.parametrize("value,expected", [
    ("1999-garbage", False), ("2026-11-26zzz", False), ("!!", False), ("-5", False),
    ("soon", False), ("20261120", False), ("2026/11/20", False), ("2027-garbage", False),
    ("2026-11-27x", False), ("2026-11-28garbage", False), ("2026-11-27", True),
    ("2026-11-01T00:00:00Z", True)])
def test_the_probe_values_of_2026_11_27(value, expected):
    assert role_contract.closed(value, "2026-11-27") is expected


@pytest.mark.parametrize("value,day,expected", [
    ("2026-11-27", "2026-11-26", False), ("2026-11-27", "2026-11-27", True),
    ("2026-11", "2026-10-31", False), ("2026-11", "2026-11-01", True),
    ("2026", "2025-12-31", False), ("2026", "2026-01-01", True),
    ("2026-11-27T09:00:00Z", "2026-11-26", False), ("2026-11-27T09:00:00Z", "2026-11-27", True),
    ("2026-11-27T09:00:00+09:00", "2026-11-26", False), ("2026-11-27T23:59:59-05:00", "2026-11-27", True),
    ("2026-11T00:00Z", "2026-10-31", False), ("2026-11T00:00Z", "2026-11-01", True)])
def test_a_year_or_a_month_closes_on_its_first_day_and_a_time_is_dropped(value, day, expected):
    assert role_contract.closed(value, day) is expected


def test_the_reader_names_the_first_day_it_closes_on():
    assert [querybase.interval_day(v) for v in ("2026", "2026-11", "2026-11-05", "2026-11-05T10:00:00Z", " 2026 ")] == [
        "2026-01-01", "2026-11-01", "2026-11-05", "2026-11-05", "2026-01-01"]
    assert [querybase.interval_day(v) for v in ("1999-garbage", "2026-02-30", None, 2026)] == ["", "", "", ""]


def test_a_junk_end_in_the_column_or_in_props_does_not_take_a_role_off_the_roster():
    for value in ("!!", "-5", "1999-garbage", "2026-11-26zzz"):
        node = role("junk-end", valid_until=value)
        assert role_contract.is_role(node["id"], node["domain"], node["props"], day=DAY), value
        assert role_contract.is_role(node["id"], node["domain"], node["props"], valid_until=value, day=DAY), value


def test_a_timestamp_end_in_the_column_or_in_props_still_takes_a_role_off_the_roster():
    node = role("stamped", valid_until="2026-11-01T00:00:00Z")
    assert not role_contract.is_role(node["id"], node["domain"], node["props"], day=DAY)
    plain = role("stamped-column")
    assert not role_contract.is_role(plain["id"], plain["domain"], plain["props"],
                                     valid_until="2026-11-01T00:00:00Z", day=DAY)


def test_the_roster_stays_maker_checker_curator_when_reader_closed_and_the_rest_carry_junk(graph, monkeypatch):
    ingest(graph, [
        role("maker"),
        role("checker", valid_until="2026-11-27x"),
        role("curator"),
        {**role("reader"), "valid_until": "2026-11-20"},
        role("junk-column"),
        role("junk-props", valid_until="!!"),
        role("stamped"),
        role("stamped-props", valid_until="2026-11-01T00:00:00+09:00"),
    ])
    for slug, value in (("curator", "20261120"), ("junk-column", "1999-garbage"), ("stamped", "2026-11-01T00:00:00Z")):
        graph.run("MATCH (n:Concept) WHERE n.concept_id = $k SET n.valid_until_date = "
                  "CASE WHEN $vuntil_d = '' THEN NULL ELSE date($vuntil_d) END, n.valid_until_prec = $vuntil_p",
                  {"k": pkns.key(OWNER, "concept:agent-" + slug), **validity.params(None, value)})
    path_index.backfill(graph)
    monkeypatch.setattr(role_contract.querybase, "_today", lambda: DAY)
    got = api_roles.read(owner=OWNER, store=graph)
    assert sorted(r["id"] for r in got["roles"]) == [
        "concept:agent-checker", "concept:agent-curator", "concept:agent-junk-column",
        "concept:agent-junk-props", "concept:agent-maker"]
    monkeypatch.setattr(role_contract.querybase, "_today", lambda: "2026-11-19")
    early = {r["id"]: r for r in api_roles.read(owner=OWNER, store=graph)["roles"]}
    assert "concept:agent-reader" in early
    assert early["concept:agent-reader"]["props"]["valid_until"] == "2026-11-20"
    assert "valid_until" not in early["concept:agent-reader"]
    assert "valid_until" not in early["concept:agent-maker"]["props"]
    assert "valid_until" not in early["concept:agent-junk-props"]["props"]
