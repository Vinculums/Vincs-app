# -*- coding: utf-8 -*-
from __future__ import annotations

import pytest

from api import docextract, fragment as frag
from api import docstore as ds
from api import query as q
from api.ties import suggest_ties
from engines import body_candidates as bc
from store import embedded_schema as schema

OWNER = "user:created-ids"
DOC = "funding-notes"
TEXT = ("---\ndomain: research/funding\n---\n# Funding notes\n\n"
        "## Grant Committee\nThe committee reviews every proposal.\n\n"
        "## Review Board\nThe board scores each proposal after the committee.\n")
BODY_TEXT = "---\ndomain: research/funding\n---\n# Notes\n\nThe Grant Committee meets monthly.\n"


@pytest.fixture
def store(tmp_path, monkeypatch):
    from store.backend import open_store
    from store.config import load_config
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    backend = open_store(load_config())
    assert backend is not None
    backend.provision(dim=4)
    yield backend
    backend.close()


def put(store, doc_id=DOC, text=TEXT, owner=OWNER):
    out = ds.put_doc(store, doc_id=doc_id, owner=owner, text=text, title="Funding notes")
    assert out.get("executed"), out


def test_heading_extraction_returns_the_ids_it_created_and_not_the_ones_it_found(store):
    put(store)
    first = docextract.extract_doc(store, DOC, owner=OWNER, apply=True)
    assert first["executed"], first
    assert first["applied"]["created"] == 2
    assert first["applied"]["created_ids"] == ["concept:grant-committee", "concept:review-board"]
    assert [c["slug"] for c in first["candidates"]] == ["grant-committee", "review-board"]
    again = docextract.extract_doc(store, DOC, owner=OWNER, apply=True)
    assert again["applied"] == {"created": 0, "matched": 2, "created_ids": []}


def test_only_the_missing_concepts_are_listed_when_one_already_exists(store):
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "concept:grant-committee", "type": "concept", "title": "Grant Committee",
         "domain": "research/funding"}]}, store=store)
    put(store)
    out = docextract.extract_doc(store, DOC, owner=OWNER, apply=True)
    assert out["applied"]["created"] == 1 and out["applied"]["matched"] == 1
    assert out["applied"]["created_ids"] == ["concept:review-board"]


def test_a_preview_names_no_created_ids_because_nothing_was_created(store):
    put(store)
    out = docextract.extract_doc(store, DOC, owner=OWNER)
    assert out["executed"] and "applied" not in out


def test_the_ids_are_the_ones_the_app_can_open_not_owner_keyed(store):
    put(store)
    out = docextract.extract_doc(store, DOC, owner=OWNER, apply=True)
    for cid in out["applied"]["created_ids"]:
        assert cid.startswith("concept:") and OWNER not in cid
        ctx = q.node_context(owner=OWNER, node=cid, store=store)
        assert ctx["executed"], ctx


def test_body_extraction_returns_the_ids_it_created(store):
    assert schema.migrate_body_mentions(store, approved=True)["changed"]
    put(store, doc_id="body-notes", text=BODY_TEXT)
    needle = "Grant Committee"
    start = BODY_TEXT.index(needle)
    raw = {"source": "body", "doc_id": "body-notes", "source_hash": bc.source_hash(BODY_TEXT),
           "title": needle, "spans": [{"char_start": start, "char_end": start + len(needle),
                                       "text": needle}],
           "extractor": {"name": "fixed-fixture", "version": "1", "runtime": "no-model"}}
    seen = docextract.extract_doc(store, "body-notes", owner=OWNER, candidates=[raw])
    assert seen["executed"], seen
    chosen = seen["candidates"][0]["candidate_id"]
    first = docextract.extract_doc(store, "body-notes", owner=OWNER, candidates=seen["candidates"],
                                   apply=True, approved_candidate_ids=[chosen])
    assert first["executed"], first
    assert first["applied"] == {"created": 1, "matched": 0, "created_ids": ["concept:grant-committee"]}
    assert first["candidates"][0]["slug"] == "grant-committee"
    again = docextract.extract_doc(store, "body-notes", owner=OWNER, candidates=seen["candidates"],
                                   apply=True, approved_candidate_ids=[chosen])
    assert again["applied"] == {"created": 0, "matched": 1, "created_ids": []}


def test_a_failed_body_apply_returns_no_ids(store):
    assert schema.migrate_body_mentions(store, approved=True)["changed"]
    put(store, doc_id="body-notes", text=BODY_TEXT)
    out = docextract.extract_doc(store, "body-notes", owner=OWNER, candidates=[], apply=True,
                                 approved_candidate_ids=["body:forged"])
    assert not out["executed"] and "applied" not in out


def test_the_created_ids_lead_to_suggestions_and_one_edges_only_fragment_links_them(store):
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "concept:site-visit", "type": "concept", "title": "Site Visit",
         "domain": "research/funding", "tags": ["funding"]}]}, store=store)
    put(store)
    created = docextract.extract_doc(store, DOC, owner=OWNER, apply=True)["applied"]["created_ids"]
    asked = {cid: suggest_ties(owner=OWNER, node=cid, store=store) for cid in created}
    for cid, res in asked.items():
        assert res["executed"], res
        assert res["suggestions"], f"{cid} should have a same topic suggestion"
    top = {cid: res["suggestions"][0]["id"] for cid, res in asked.items()}
    first, other = created
    assert top[first] != first
    edges = [{"type": "relates_to", "from": first, "to": other},
             {"type": "relates_to", "from": first, "to": "concept:site-visit"}]
    before = q.node_context(owner=OWNER, node=first, store=store)
    assert not [i for i in before["links"]["items"] if i["id"] in (other, "concept:site-visit")]
    res = frag.merge_fragment({"owner": OWNER, "edges": edges}, store=store,
                              read_back=True, authored=True)
    assert res["executed"] and not res.get("error"), res
    assert res["merged"]["edges"]["created"] == 2
    assert res["merged"]["nodes"] == {"created": 0, "matched": 0}
    after = q.node_context(owner=OWNER, node=first, store=store)
    items = {i["id"]: i for i in after["links"]["items"]}
    assert {other, "concept:site-visit"} <= set(items)
    assert {(items[i]["type"], items[i]["dir"]) for i in (other, "concept:site-visit")} == {("RELATED_TO", "out")}
    assert q.node_context(owner=OWNER, node=other, store=store)["links"]["in"] == 1
    gone = suggest_ties(owner=OWNER, node=first, store=store)
    assert other not in {s["id"] for s in gone["suggestions"]}
    assert "concept:site-visit" not in {s["id"] for s in gone["suggestions"]}
