from __future__ import annotations

import json
import os
import re

import pytest

from api import fragment, node_read, query, query_base, role_contract, temporal_read
from store import path_index, validity
from store import pkns, querybase, search_temporal as temporal
from store.backend import open_store
from store.config import load_config
from vinc_mcp import tools

OWNER = "user:link-paths"
SEED = "concept:lp-seed"
RSEED = "record:lp-rseed"
ENTITY = "person:lp-owner"
HUGE = "9" * 300_000
STAMP = "2026-09-01T00:00:00Z"
BOUND = 20_000
NODE_KEYS = ("valid_from", "valid_until")


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("lp") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    nodes = [
        {"id": SEED, "type": "concept", "title": "Seed concept", "one_liner": "seed", "created": "2026-08-01"},
        {"id": RSEED, "type": "record", "title": "Seed record", "created": "2026-08-01"},
        {"id": ENTITY, "type": "Person", "title": "Owner", "domain": "people/rules"},
        {"id": "decision:lp-clean", "type": "decision", "title": "Clean rule", "created": "2026-09-01",
         "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "decision:lp-junk", "type": "decision", "title": "Rule with a stored junk end", "created": "2026-09-01",
         "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "decision:lp-stamp", "type": "decision", "title": "Rule with timestamps", "created": "2026-09-01",
         "props": {"valid_from": "2026-09-01", "valid_until": "2026-11-25"}},
        {"id": "record:lp-clean", "type": "record", "title": "Clean record", "created": "2026-09-05",
         "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
        {"id": "record:lp-junk", "type": "record", "title": "Record with a stored junk interval",
         "created": "2026-09-05", "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
        {"id": "record:lp-rel-clean", "type": "record", "title": "Related clean record", "created": "2026-09-06",
         "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
        {"id": "record:lp-rel-junk", "type": "record", "title": "Related junk record", "created": "2026-09-06",
         "valid_from": "2026-09-05", "valid_until": "2026-10-07"},
        {"id": "concept:lp-junk", "type": "concept", "title": "Concept with a stored junk interval",
         "created": "2026-08-02", "valid_from": "2026-01-01", "valid_until": "2026-02-02"},
        {"id": "record:lp-form", "type": "record", "title": "Record for the time forms", "created": "2026-09-05",
         "valid_from": "2026-09-05"},
        {"id": "decision:lp-form", "type": "decision", "title": "Rule for the time forms", "created": "2026-09-01",
         "props": {"valid_from": "2026-09-01"}},
    ]
    edges = [{"from": "decision:lp-clean", "to": SEED, "type": "about", "evidence": "about it"},
             {"from": "decision:lp-junk", "to": SEED, "type": "about", "evidence": "about it"},
             {"from": "decision:lp-stamp", "to": SEED, "type": "about", "evidence": "about it"},
             {"from": "record:lp-clean", "to": SEED, "type": "derives_from", "evidence": "derived"},
             {"from": "record:lp-junk", "to": SEED, "type": "derives_from", "evidence": "derived"},
             {"from": "concept:lp-junk", "to": SEED, "type": "relates_to", "evidence": "near"},
             {"from": "record:lp-rel-clean", "to": RSEED, "type": "derives_from", "evidence": "derived"},
             {"from": "record:lp-rel-junk", "to": RSEED, "type": "derives_from", "evidence": "derived"}]
    edges += [{"from": f"decision:lp-{k}", "to": ENTITY, "type": "decided_by", "evidence": "review"}
              for k in ("clean", "junk", "stamp")]
    out = fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=store)
    assert not [w for w in out.get("warnings", []) if "skipped" in w], out
    key = lambda nid: pkns.key(OWNER, nid)
    store.run("MATCH (n:Decision) WHERE n.decision_id = $k SET n.props = $p",
              {"k": key("decision:lp-junk"), "p": json.dumps({"valid_from": STAMP, "valid_until": HUGE})})
    store.run("MATCH (n:Decision) WHERE n.decision_id = $k SET n.props = $p",
              {"k": key("decision:lp-stamp"),
               "p": json.dumps({"valid_from": "2026-01-01T00:00:00Z", "valid_until": "2026-02-01T00:00:00+00:00"})})
    store.run("MATCH (n:Record) WHERE n.record_id = $k SET " + validity.set_clause("n"),
              {"k": key("record:lp-junk"), **validity.params(HUGE, "next week")})
    store.run("MATCH (n:Record) WHERE n.record_id = $k SET " + validity.set_clause("n"),
              {"k": key("record:lp-rel-junk"), **validity.params(HUGE, HUGE)})
    store.run("MATCH (n:Concept) WHERE n.concept_id = $k SET " + validity.set_clause("n"),
              {"k": key("concept:lp-junk"), **validity.params("2026-1-1", HUGE)})
    try:
        path_index.backfill(store)
        yield store
    finally:
        store.close()
        for key_, value in previous.items():
            if value is None:
                os.environ.pop(key_, None)
            else:
                os.environ[key_] = value


def _longest(value) -> int:
    if isinstance(value, dict):
        return max((_longest(v) for v in value.values()), default=0)
    if isinstance(value, list):
        return max((_longest(v) for v in value), default=0)
    return len(value) if isinstance(value, str) else 0


def _context(st, node):
    out = query.node_context(owner=OWNER, node=node, store=st)
    assert out["executed"], out
    return out, {i["id"]: i for i in out["links"]["items"]}


def _pair(item):
    return item["valid_from"], item["valid_until"]


def test_a_concept_seed_reads_a_stored_junk_end_as_unset_in_its_link_rows(st):
    out, rows = _context(st, SEED)
    assert _pair(rows["decision:lp-clean"]) == ("2026-09-01", "2026-11-25")
    assert _pair(rows["decision:lp-junk"]) == ("", "")
    assert _pair(rows["decision:lp-stamp"]) == ("", "")
    assert _pair(rows["record:lp-clean"]) == ("2026-09-05", "2026-10-07")
    assert _pair(rows["record:lp-junk"]) == ("", "")
    assert _pair(rows["concept:lp-junk"]) == ("", "")
    assert len(json.dumps(out)) < BOUND and _longest(out) < 1_000


def test_a_record_seed_reads_a_stored_junk_end_as_unset_in_its_link_rows(st):
    out, rows = _context(st, RSEED)
    assert _pair(rows["record:lp-rel-clean"]) == ("2026-09-05", "2026-10-07")
    assert _pair(rows["record:lp-rel-junk"]) == ("", "")
    assert len(json.dumps(out)) < BOUND and _longest(out) < 1_000


def test_an_entity_seed_reads_a_stored_junk_end_as_unset_in_its_link_rows(st):
    out, rows = _context(st, ENTITY)
    assert _pair(rows["decision:lp-clean"]) == ("2026-09-01", "2026-11-25")
    assert _pair(rows["decision:lp-junk"]) == ("", "")
    assert _pair(rows["decision:lp-stamp"]) == ("", "")
    assert len(json.dumps(out)) < BOUND and _longest(out) < 1_000


def test_the_brief_and_its_mcp_form_read_a_stored_junk_end_as_unset(st):
    brief = query.brief(SEED, owner=OWNER, store=st)
    assert brief["status"] == "resolved", brief
    lean = tools.lean_result("vinc_brief", {"query": SEED}, json.loads(json.dumps(brief)))
    for out in (brief, lean):
        rows = {i["id"]: i for i in out["links"]["items"]}
        assert {"decision:lp-junk", "record:lp-junk", "concept:lp-junk"} <= rows.keys()
        for nid in ("decision:lp-junk", "record:lp-junk", "concept:lp-junk"):
            assert not any(rows[nid].get(k) for k in NODE_KEYS), rows[nid]
        assert len(json.dumps(out)) < BOUND and _longest(out) < 1_000


def test_a_link_row_keeps_the_keys_it_had(st):
    for seed in (SEED, RSEED, ENTITY):
        _, rows = _context(st, seed)
        for item in rows.values():
            assert {"id", "title", "domain", "type", "dir", "evidence", "confidence", "note",
                    "valid_from", "valid_until", "temporal"} <= item.keys(), item
            assert all(isinstance(item[k], str) for k in NODE_KEYS), item


def test_the_link_row_temporal_block_keeps_a_timestamp_and_drops_junk(st):
    _, rows = _context(st, SEED)
    junk = rows["decision:lp-junk"]["temporal"]
    assert junk["valid_from"] == STAMP
    assert junk["valid_until"] is None
    assert junk["interval_invalid"] is True and junk["validity"] == "unknown"
    stamped = rows["decision:lp-stamp"]["temporal"]
    assert (stamped["valid_from"], stamped["valid_until"]) == ("2026-01-01T00:00:00Z", "2026-02-01T00:00:00+00:00")
    assert stamped["validity"] == "historical" and stamped["interval_invalid"] is False


def test_the_own_validity_of_a_node_reads_a_stored_junk_end_as_unset(st):
    out = query.node_context(owner=OWNER, node="decision:lp-junk", store=st)
    assert out["executed"], out
    assert (out["valid_from"], out["valid_until"]) == (STAMP, "")
    assert out["temporal"]["interval_invalid"] is True
    rec = query.node_context(owner=OWNER, node="record:lp-junk", store=st)
    assert (rec["valid_from"], rec["valid_until"]) == ("", "")
    assert rec["validity"] == "current"


@pytest.mark.parametrize("kind", ["record", "decision"])
@pytest.mark.parametrize("raw,echo,invalid", [
    ("2026-09-01", "2026-09-01", False), ("2026", "2026", False), (" 2026-09 ", "2026-09", False),
    ("2026-09-01T00:00:00Z", "2026-09-01T00:00:00Z", False),
    ("2026-10-13T09:00:00+09:00", "2026-10-13T09:00:00+09:00", False),
    ("broken", None, True), (HUGE, None, True), ("9" * 11, None, True), ("2026-13-45", "2026-13-45", True),
    ("٢٠٢٦-١١-٠١", None, True), ("２０２６", None, True), ("2026-11-01Zjunk", None, True),
    (2026, None, True)])
def test_the_search_block_keeps_timestamps_and_flags_an_unreadable_end(kind, raw, echo, invalid):
    row = ({"kind": "decision", "props": json.dumps({"valid_from": raw})} if kind == "decision"
           else {"kind": "record", "valid_from": raw})
    got = temporal.metadata(row, now="2026-12-01")
    assert got["valid_from"] == echo and got["valid_until"] is None
    assert got["interval_invalid"] is invalid
    assert len(json.dumps(got)) < 2_000
    if invalid:
        assert got["validity"] == "unknown" and got["interval_known"] is False


def test_the_search_block_flags_a_junk_end_beside_a_readable_one():
    got = temporal.metadata({"kind": "record", "valid_from": "garbage", "valid_until": "2026-12-01"},
                            now="2026-11-01")
    assert got["valid_from"] is None and got["valid_until"] == "2026-12-01"
    assert got["interval_invalid"] is True and got["validity"] == "unknown"


def test_a_node_with_a_stored_junk_interval_is_open_to_every_as_of_scope(st):
    gate = temporal_read.Gate(st, ["record:lp-junk", "concept:lp-junk", "record:lp-clean"], owner=OWNER,
                              as_of_scope=querybase.time_scope("2026"), known_scope=None)
    assert gate.keep("record:lp-junk") and gate.keep("concept:lp-junk")
    assert gate.keep("record:lp-clean")
    late = temporal_read.Gate(st, ["record:lp-junk", "record:lp-clean"], owner=OWNER,
                              as_of_scope=querybase.time_scope("2030"), known_scope=None)
    assert late.keep("record:lp-junk") and not late.keep("record:lp-clean")


@pytest.mark.parametrize("vf,vu,expect,state", [
    ("2026-09-01", "", ("2026-09-01", ""), "current"),
    ("", "2026-02", ("", "2026-02"), "historical"),
    ("", "2026-02-01T00:00:00Z", ("", "2026-02-01T00:00:00Z"), "historical"),
    ("", "!!", ("", ""), "current"), ("", HUGE, ("", ""), "current"), (HUGE, "2026-02", ("", "2026-02"), "historical"),
    (None, None, ("", ""), "current"), (20261125, False, ("", ""), "current")])
def test_the_own_validity_stamp_reads_through_the_one_grammar(vf, vu, expect, state):
    base: dict = {}
    query_base._stamp_validity(base, vf, vu)
    assert (base["valid_from"], base["valid_until"]) == expect
    assert base["validity"] == state


def test_every_path_reads_through_the_same_functions():
    assert node_read.interval_of is querybase.interval_of
    assert node_read.row_interval is querybase.row_interval
    assert temporal.interval_value is querybase.interval_value
    assert temporal_read.interval_value is querybase.interval_value
    assert query_base.interval_value is querybase.interval_value


FORMS = [
    "2026-11-01T00:00:00Z", "2026-11-01T00:00:00+0900", "2026-11-01T00:00:00+09", "2026-11-01T00:00:00+09:00",
    "2026-11-01T00:00:00.1Z", "2026-11-01T00:00:00.123456Z", "2026-11-01T00:00:00.123456789Z",
    "2026-11-01T00:00:00.123456789+0900", "2026-11-01 00:00:00+09:00"]
UNTIL = re.compile(r"([0-9]{4})(?:-([0-9]{2})(?:-([0-9]{2}))?)?"
                   r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?(?:Z|[+-][0-9]{2}(?::?[0-9]{2})?)?)?")
FUZZ_DATES = ["2026", "2026-11", "2026-11-01", "1999-12-31", "0001-01-01"]
FUZZ_TIMES = ["", "T00:00", "T23:59:59", " 12:30:45", "T00:00:00.5", "T00:00:00.123456789", "T0:00", "T00", "T00:00:0",
              "T00:00:00.", "T24:00", "t00:00", "T00:00:00 "]
FUZZ_ZONES = ["", "Z", "z", "+09", "+0900", "+09:00", "-05:30", "+9", "+09:0", "+09:000", "+090", " Z"]
FUZZ_TAILS = ["", "x", "\n", "\x00"]


def _fuzz_values():
    out = [d + t + z + tail for d in FUZZ_DATES for t in FUZZ_TIMES for z in FUZZ_ZONES for tail in FUZZ_TAILS]
    return out + ["", "!!", "-5", "soon", "20261120", "2026/11/20", "2026-11-26zzz", "1999-garbage", "9" * 100,
                  "2026-11-01T00:00:00." + "9" * 100, "٢٠٢٦-١١-٠١", None, 2026]


class TestTheStampGrammarIsTheClosedGrammar:
    @pytest.mark.parametrize("value", FORMS)
    def test_the_own_validity_stamp_reads_each_form_as_historical(self, value):
        base: dict = {}
        query_base._stamp_validity(base, "", value)
        assert base["valid_until"] == value
        assert base["validity"] == "historical"

    @pytest.mark.parametrize("value", FORMS)
    def test_the_search_block_reads_each_form_as_historical(self, value):
        got = temporal.metadata({"kind": "record", "valid_until": value}, now="2026-11-27")
        assert got["valid_until"] == value
        assert got["validity"] == "historical" and got["interval_invalid"] is False

    @pytest.mark.parametrize("kind", ["record", "decision"])
    @pytest.mark.parametrize("value", FORMS)
    def test_the_as_of_gate_hides_each_form_after_its_day_and_keeps_it_before(self, st, kind, value):
        nid = f"{kind}:lp-form"
        if kind == "record":
            st.run("MATCH (n:Record) WHERE n.record_id = $k SET n.valid_until_date = "
                   "CASE WHEN $vuntil_d = '' THEN NULL ELSE date($vuntil_d) END, n.valid_until_prec = $vuntil_p",
                   {"k": pkns.key(OWNER, nid), **validity.params(None, value)})
        else:
            st.run("MATCH (n:Decision) WHERE n.decision_id = $k SET n.props = $p",
                   {"k": pkns.key(OWNER, nid), "p": json.dumps({"valid_from": "2026-09-01", "valid_until": value})})
        path_index.backfill(st)
        for as_of, kept in (("2026-11-27", False), ("2026-10-15", True)):
            gate = temporal_read.Gate(st, [nid], owner=OWNER, as_of_scope=querybase.time_scope(as_of),
                                      known_scope=None)
            assert gate.keep(nid) is kept, (value, as_of)

    @pytest.mark.parametrize("value", FORMS)
    def test_closed_reads_each_form_as_closed(self, value):
        assert role_contract.closed(value, "2026-11-27") is True

    def test_closed_and_the_stamp_grammar_agree_value_by_value(self):
        values = _fuzz_values()
        assert len(values) > 3_000
        agreed = 0
        for value in values:
            read = querybase.interval_value(value, stamps=True)
            assert role_contract.closed(value, "9999-12-31") is bool(read), repr(value)
            if isinstance(value, str) and len(value.strip()) <= 64:
                assert bool(UNTIL.fullmatch(value.strip())) is bool(read), repr(value)
            agreed += bool(read)
        assert 100 < agreed < len(values)
