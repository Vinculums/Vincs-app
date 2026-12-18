from __future__ import annotations

import json
import os

import pytest

from api import fragment, neighbors as nb, query
from store.backend import open_store
from store.config import load_config

OWNER = "user:neighbour-interval"
HUB = "concept:nbr-interval-hub"
INTERVAL = ("valid_from", "valid_until")
ROW_KEYS = {"rel", "dir", "id", "title", "domain", "one_liner", "rev", "updated_at",
            "valid_from", "valid_until"}


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("nbr-interval") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    nodes = [
        {"id": HUB, "type": "concept", "title": "Interval hub", "created": "2026-08-01"},
        {"id": "concept:nbr-interval-peer", "type": "concept", "title": "Peer concept",
         "created": "2026-08-02", "props": {"valid_from": "2026-01-01", "valid_until": "2026-02-02"}},
        {"id": "decision:nbr-closed", "type": "decision", "title": "Closed rule",
         "created": "2026-09-01", "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "decision:nbr-open", "type": "decision", "title": "Open rule",
         "created": "2026-09-02", "props": {"valid_from": "2026-09-02", "statement": "x"}},
        {"id": "decision:nbr-undated", "type": "decision", "title": "Undated rule",
         "created": "2026-09-03", "props": {"statement": "x"}},
        {"id": "decision:nbr-bare", "type": "decision", "title": "Bare rule", "created": "2026-09-04"},
        {"id": "record:nbr-claim", "type": "record", "title": "Retired claim", "created": "2026-09-05",
         "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
        {"id": "person:nbr-owner", "type": "Person", "title": "Rule owner", "domain": "people/rules"},
    ]
    edges = [{"from": f"decision:nbr-{k}", "to": HUB, "type": "about", "evidence": "about it"}
             for k in ("closed", "open", "undated", "bare")]
    edges += [
        {"from": "concept:nbr-interval-peer", "to": HUB, "type": "relates_to", "evidence": "near"},
        {"from": "record:nbr-claim", "to": HUB, "type": "derives_from", "evidence": "derived"},
        {"from": "record:nbr-claim", "to": "decision:nbr-closed", "type": "derives_from",
         "evidence": "derived"},
        {"from": "record:nbr-claim", "to": "decision:nbr-open", "type": "derives_from",
         "evidence": "derived"},
    ]
    edges += [{"from": f"decision:nbr-{k}", "to": "person:nbr-owner", "type": "decided_by",
               "evidence": "review"} for k in ("closed", "open", "undated")]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=store)
    assert not [w for w in out.get("warnings", []) if "skipped" in w], out
    try:
        yield store
    finally:
        store.close()
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _rows(st, node):
    out = query.neighbors(node, owner=OWNER, store=st)
    assert out["executed"] and out["found"], out
    return {r["id"]: r for r in out["neighbors"]}


def _interval(row):
    return row["valid_from"], row["valid_until"]


def test_a_concept_seed_shows_the_interval_of_each_decision_from_props(st):
    got = _rows(st, HUB)
    assert _interval(got["decision:nbr-closed"]) == ("2026-09-01", "2026-11-25")
    assert _interval(got["decision:nbr-open"]) == ("2026-09-02", "")
    assert _interval(got["decision:nbr-undated"]) == ("", "")
    assert _interval(got["decision:nbr-bare"]) == ("", "")


def test_a_record_seed_shows_the_interval_of_the_decisions_it_attaches_to(st):
    got = _rows(st, "record:nbr-claim")
    assert _interval(got["decision:nbr-closed"]) == ("2026-09-01", "2026-11-25")
    assert _interval(got["decision:nbr-open"]) == ("2026-09-02", "")
    assert _interval(got[HUB]) == ("", "")


def test_an_entity_seed_shows_the_interval_of_the_decisions_typed_to_it(st):
    got = _rows(st, "person:nbr-owner")
    assert _interval(got["decision:nbr-closed"]) == ("2026-09-01", "2026-11-25")
    assert _interval(got["decision:nbr-open"]) == ("2026-09-02", "")
    assert _interval(got["decision:nbr-undated"]) == ("", "")


def test_records_and_concepts_are_read_as_before(st):
    got = _rows(st, HUB)
    assert _interval(got["record:nbr-claim"]) == ("2026-09-05", "2026-10-07")
    assert _interval(got["concept:nbr-interval-peer"]) == ("", "")
    assert _interval(_rows(st, "decision:nbr-closed")[HUB]) == ("", "")


def test_a_row_keeps_its_keys_and_values_apart_from_the_decision_interval(st):
    rows = query.neighbors(HUB, owner=OWNER, store=st)["neighbors"]
    assert rows
    for row in rows:
        assert ROW_KEYS <= row.keys() and set(row) - ROW_KEYS <= {"subtype"}, row
        assert all(isinstance(row[k], str) for k in INTERVAL), row
    closed = next(r for r in rows if r["id"] == "decision:nbr-closed")
    assert closed["title"] == "Closed rule" and closed["dir"] == "in" and closed["rev"] >= 1


def _plans(monkeypatch, rows_by_plan):
    def run(plan, cfg=None, store=None):
        return {"executed": True, "rows": list(rows_by_plan.get(plan.kind, []))}
    monkeypatch.setattr(nb, "execute", run)


def _decision_row(node_props, **over):
    return {"rel": "ABOUT", "dir": "in", "id": "decision:x", "title": "X", "domain": "d",
            "one_liner": "", "rev": 1, "updated_at": "t", "node_props": node_props, **over}


def _one(monkeypatch, node_props, plan="neighbors", seed="concept:seed"):
    _plans(monkeypatch, {plan: [_decision_row(node_props)]})
    out = nb.neighbors(seed, owner=OWNER)
    assert out["count"] == 1, out
    return out["neighbors"][0]


@pytest.mark.parametrize("props", [
    json.dumps({"valid_from": "2026-10-01", "valid_until": "2026-11-20", "statement": "x"}),
    {"valid_from": "2026-10-01", "valid_until": "2026-11-20", "statement": "x"},
])
def test_props_arrive_as_json_text_or_as_an_object(monkeypatch, props):
    row = _one(monkeypatch, props)
    assert _interval(row) == ("2026-10-01", "2026-11-20")


@pytest.mark.parametrize("props", [
    json.dumps({"valid_until": "2026-11-20"}),
    {"valid_until": "2026-11-20"},
])
def test_a_closed_decision_without_a_start_keeps_its_end(monkeypatch, props):
    assert _interval(_one(monkeypatch, props)) == ("", "2026-11-20")


@pytest.mark.parametrize("props", [
    "", None, "   ", "not json", "[1, 2]", "null", "7", "{}", {}, [], 7,
    json.dumps({"statement": "x"}),
    json.dumps({"valid_from": "", "valid_until": None}),
    json.dumps({"valid_from": False}),
])
def test_an_undated_or_unreadable_props_gives_empty_strings(monkeypatch, props):
    assert _interval(_one(monkeypatch, props)) == ("", "")


def test_a_non_string_date_reads_as_unset(monkeypatch):
    assert _interval(_one(monkeypatch, json.dumps({"valid_until": 20261125}))) == ("", "")


def test_the_same_reading_serves_every_plan_that_returns_a_decision(monkeypatch):
    props = json.dumps({"valid_from": "2026-10-01", "valid_until": "2026-11-20"})
    for plan, seed in (("neighbors", "concept:seed"), ("node_attachments", "record:seed"),
                       ("entity_neighbors", "person:seed")):
        row = _one(monkeypatch, props, plan=plan, seed=seed)
        assert _interval(row) == ("2026-10-01", "2026-11-20"), plan


def test_a_row_without_the_props_column_keeps_its_own_interval_columns(monkeypatch):
    _plans(monkeypatch, {"node_attachments": [
        {"rel": "ATTACHES_TO", "dir": "in", "id": "record:r", "title": "R", "domain": "d",
         "rev": 1, "updated_at": "t", "valid_from": "2026-09-01", "valid_until": "2026-10-01"}]})
    row = nb.neighbors("concept:seed", owner=OWNER)["neighbors"][0]
    assert _interval(row) == ("2026-09-01", "2026-10-01")
