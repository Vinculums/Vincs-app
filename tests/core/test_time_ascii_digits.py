from __future__ import annotations

from store import validity

import json
import os

import pytest

from api import diagnose, docstore, fragment, node_schema, row_ingest, share, sync
from store import pkns
from test_role_discovery import role
from store.backend import open_store
from store.config import load_config

OWNER = "user:ascii-digits"
ARABIC = "٢٠٢٦-١١-٠١"
FULLWIDTH = "２０２６-１１-０１"
DEVANAGARI = "२०२६"
ASCII_OK = ["2026", "2026-11", "2026-11-01", "0001", "  2026-11-01  ", "1905-06-28"]
NOT_OK = [ARABIC, FULLWIDTH, DEVANAGARI, "2026-١١", "٢٠٢٦", "2026-11-٠١", "2026-11-01٣", "2026-11-01\n2026",
          "2026-1-1", "2026/11/01", "2026-11-01T00:00:00Z", "", "   ", None, "abc", "9" * 300_000]


@pytest.mark.parametrize("value", ASCII_OK)
def test_ascii_digits_pass_as_a_date(value):
    assert node_schema.normalize_time(value) == value.strip()


@pytest.mark.parametrize("value", NOT_OK, ids=lambda v: repr(v)[:30])
def test_anything_but_ascii_digits_is_not_a_date(value):
    assert node_schema.normalize_time(value) == ""


def test_the_other_names_of_the_check_are_the_same_function():
    assert docstore._norm_content_time is node_schema.normalize_time
    assert diagnose.normalize_time is node_schema.normalize_time
    assert docstore._norm_content_time(ARABIC) == ""


def test_a_tri_state_field_with_other_digits_is_dropped_with_a_warning_not_refused():
    warnings: list[str] = []
    assert fragment._tri_state(ARABIC, "valid_from", "concept:x", warnings) is None
    assert len(warnings) == 1 and "not YYYY[-MM[-DD]]" in warnings[0]
    assert isinstance(warnings[0], fragment._Dropped)
    assert fragment._tri_state("", "valid_from", "concept:x", []) == ""
    assert fragment._tri_state("2026-11-01", "valid_from", "concept:x", []) == "2026-11-01"


def test_a_decision_interval_with_other_digits_keeps_the_stored_value_and_warns():
    warnings: list[str] = []
    stored = json.dumps({"valid_from": "2026-01-01"})
    out = fragment._decision_interval({"valid_from": ARABIC, "valid_until": "2026-12-31"}, stored,
                                      "decision:x", warnings)
    assert out == {"valid_from": "2026-01-01", "valid_until": "2026-12-31"}
    assert len(warnings) == 1 and "not YYYY[-MM[-DD]]" in warnings[0]
    out = fragment._decision_interval({"valid_from": ARABIC}, None, "decision:y", warnings=[])
    assert "valid_from" not in out


def test_a_row_import_refuses_a_date_in_other_digits_as_it_refuses_any_bad_date():
    with pytest.raises(row_ingest._Bad) as bad:
        row_ingest._date({"column": "when"}, {"when": ARABIC})
    assert (bad.value.column, bad.value.reason) == ("when", "bad_date")
    assert row_ingest._date({"column": "when"}, {"when": "2026-11-01"}) == "2026-11-01"


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("ad") / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    try:
        yield store
    finally:
        store.close()
        for key_, value in previous.items():
            if value is None:
                os.environ.pop(key_, None)
            else:
                os.environ[key_] = value


def _concept(st, nid):
    rows = st.run("MATCH (n:Concept) WHERE n.concept_id = $k AND n.owner_id = $o "
                  "RETURN n.title AS title, " + validity.expr("n", "from", blank=True) + " AS vf, " + validity.expr("n", "until", blank=True) + " AS vu, n.content_time AS ct",
                  {"k": pkns.key(OWNER, nid), "o": OWNER})
    assert len(rows) == 1, (nid, rows)
    return rows[0]


def _dropped(result):
    return [w for w in result["warnings"] if isinstance(w, fragment._Dropped)]


def test_a_merge_that_is_not_authored_writes_the_node_and_drops_only_the_other_digit_fields(st):
    node = {"id": "concept:ad-fresh", "type": "concept", "title": "Fresh", "valid_from": ARABIC,
            "valid_until": "2026-12-31", "content_time": FULLWIDTH}
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [node], "edges": []}, store=st)
    assert out["executed"] is True and not out.get("error"), out
    assert out["merged"]["nodes"]["created"] == 1
    assert len(_dropped(out)) == 2 and out["partial"] is True
    row = _concept(st, "concept:ad-fresh")
    assert (row["title"], row["vf"] or "", row["vu"], row["ct"] or "") == ("Fresh", "", "2026-12-31", "")


def test_a_merge_keeps_the_stored_value_and_clearing_still_works(st):
    base = {"id": "concept:ad-held", "type": "concept", "title": "Held", "valid_from": "2026-01-01"}
    fragment.merge_fragment({"owner": OWNER, "nodes": [base], "edges": []}, store=st)
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [{**base, "valid_from": ARABIC}], "edges": []}, store=st)
    assert out["executed"] is True and len(_dropped(out)) == 1
    assert _concept(st, "concept:ad-held")["vf"] == "2026-01-01"
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [{**base, "valid_from": ""}], "edges": []}, store=st)
    assert out["executed"] is True and not _dropped(out)
    assert not _concept(st, "concept:ad-held")["vf"]


def test_a_decision_interval_in_other_digits_is_dropped_on_a_merge_that_is_not_authored(st):
    node = {"id": "decision:ad-rule", "type": "decision", "title": "Rule",
            "props": {"valid_from": ARABIC, "valid_until": "2026-12-31"}}
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [node], "edges": []}, store=st)
    assert out["executed"] is True and not out.get("error"), out
    assert len(_dropped(out)) == 1
    rows = st.run("MATCH (n:Decision) WHERE n.decision_id = $k RETURN n.props AS p, "
                  + validity.cols("n"), {"k": pkns.key(OWNER, "decision:ad-rule")})
    assert json.loads(rows[0]["p"]) == {}
    assert (rows[0]["valid_from"], rows[0]["valid_until"]) == ("", "2026-12-31")


def test_a_role_snapshot_with_other_digits_in_props_raises_no_warning_for_the_community_import(st):
    node = {**role("ad-snapshot", "agent", valid_until=ARABIC, active=False, status="proposed"),
            "create_only": True}
    out = fragment.merge_fragment({"owner": OWNER, "nodes": [node], "edges": []}, store=st)
    assert out["executed"] is True and not out.get("error"), out
    assert not out.get("warnings") and not out.get("partial"), out


def test_a_sync_apply_takes_the_node_and_reports_the_dropped_fields(st):
    bundle = {"nodes": [{"id": "concept:ad-synced", "type": "concept", "title": "Synced", "domain": "ad",
                         "tags": [], "props": {}, "valid_from": ARABIC, "valid_until": "2026-12-31",
                         "content_time": DEVANAGARI, "_rev": 1, "_updated_at": "2026-11-01T00:00:00.000Z"}],
              "edges": [], "tombstones": [], "edge_tombstones": []}
    out = sync.apply_delta(owner=OWNER, store=st, bundle=bundle)
    assert out["executed"] is True and out["applied"] == 1, out
    assert len([w for w in out["warnings"] if "not YYYY[-MM[-DD]]" in w]) == 2
    row = _concept(st, "concept:ad-synced")
    assert (row["title"], row["vf"] or "", row["vu"], row["ct"] or "") == ("Synced", "", "2026-12-31", "")


def test_a_pack_import_takes_the_nodes_and_the_documents_it_can_and_does_not_fail(st):
    pack = {"vinc_pack": share.PACK_VERSION,
            "fragment": {"nodes": [{"id": "concept:ad-packed", "type": "concept", "title": "Packed",
                                    "valid_from": ARABIC, "valid_until": "2026-12-31"}], "edges": []},
            "documents": [{"title": "Packed doc", "text": "# Packed doc\n\nA synthetic document body.\n",
                           "origin": "pack", "content_time": ARABIC}]}
    out = share.import_share_pack(pack, owner=OWNER, store=st)
    assert out["executed"] is True and not out.get("error"), out
    assert out["merged"]["nodes"]["created"] == 1
    assert out["documents"] == {"applied": 1, "skipped": 0, "total": 1}
    row = _concept(st, "concept:ad-packed")
    assert (row["vf"] or "", row["vu"]) == ("", "2026-12-31")
