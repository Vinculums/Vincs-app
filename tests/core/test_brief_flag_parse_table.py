# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from pathlib import Path

import pytest

from api import brief as brief_mod
from api import query as q

TABLE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "brief_flag_parse_table.json")
                   .read_text(encoding="utf-8"))
ENV = TABLE["env"]
VALUES = TABLE["values"]

REQUIRED = [None, "", " ", "0", "1", "on", "off", "true", "false", "yes", "no",
            "On", "OFF", "True", "FALSE", "Yes", "NO", " off ", "\tyes\t", "maybe", "offf", "2"]

CASES = [(fn, i) for fn in ENV for i in range(len(VALUES))]

TABLE_FIELDS = {
    "_brief_rule_v3": lambda: brief_mod._BRIEF_RULES[brief_mod._brief_rule()].needs_rescore,
    "_brief_rule_colbert": lambda: brief_mod._BRIEF_RULES[brief_mod._brief_rule()].uses_colbert,
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in set(ENV.values()):
        monkeypatch.delenv(var, raising=False)


def test_table_shape_and_required_values():
    assert set(TABLE["answers"]) == set(ENV)
    for fn, col in TABLE["answers"].items():
        assert len(col) == len(VALUES), fn
    for v in REQUIRED:
        assert v in VALUES, repr(v)
    assert set(ENV.values()) == {"VINC_BRIEF_" + n for n in (
        "RULE", "EXPOSE")}


@pytest.mark.parametrize("fn,i", CASES, ids=[f"{fn}[{i}]" for fn, i in CASES])
def test_parser_answers_match_the_recorded_table(monkeypatch, fn, i):
    value = VALUES[i]
    if value is not None:
        monkeypatch.setenv(ENV[fn], value)
    want = TABLE["answers"][fn][i]
    got = TABLE_FIELDS[fn]() if fn in TABLE_FIELDS else getattr(brief_mod, fn)()
    assert got == want and type(got) is type(want), (fn, ENV[fn], value, got, want)


@pytest.mark.parametrize("fn", sorted(set(ENV) - set(TABLE_FIELDS)))
def test_query_reexport_is_the_same_function(fn):
    assert getattr(q, fn) is getattr(brief_mod, fn)


def test_rule_returns_only_the_two_names(monkeypatch):
    for value in VALUES:
        if value is None:
            monkeypatch.delenv("VINC_BRIEF_RULE", raising=False)
        else:
            monkeypatch.setenv("VINC_BRIEF_RULE", value)
        assert brief_mod._brief_rule() in ("v3", "production"), value
