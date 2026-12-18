from __future__ import annotations

import os

import pytest

from api import docstore, fragment, query
from store.backend import open_store
from store.config import load_config

OWNER = "user:vin880-reader"
CONCEPT = "concept:sprout-plan"
V1, V2 = "prd.sprout.v1", "prd.sprout.v2"
ASK = "Sprout plan November reading list"


@pytest.fixture(scope="module", params=["0", "1"])
def st(request, tmp_path_factory):
    keys = ("VINC_PK_NAMESPACED", "MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    old = {k: os.environ.get(k) for k in keys}
    os.environ.update(VINC_PK_NAMESPACED=request.param, MEMORY_STORE_BACKEND="embedded",
                      MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path_factory.mktemp("vin880") / "db")})
    store = open_store(cfg)
    try:
        store.provision(dim=cfg.embedding_dim)
        res = fragment.merge_fragment(
            {"owner": OWNER, "nodes": [{"id": CONCEPT, "type": "concept", "title": "Sprout plan",
                                        "domain": "sprout/planning", "valid_from": "2026-06-01"}], "edges": []},
            store=store, authored=True, read_back=True)
        assert res["executed"] and not res.get("error"), res
        for doc_id, title, month, extra in (
                (V1, "PRD v1", "September", {"valid_from": "2026-06-01", "valid_until": "2026-10-20",
                                             "superseded_by": V2}),
                (V2, "PRD v2", "November", {"valid_from": "2026-10-20"})):
            put = docstore.put_doc(
                store, owner=OWNER, doc_id=doc_id, title=title,
                text=f"# {title}\n\nThe Sprout plan ships the reading list in {month}. " * 3,
                **extra)
            assert put["executed"], put
        yield store
    finally:
        store.close()
        for k, value in old.items():
            if value is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = value


def ask(st, **kw):
    out = query.brief(ASK, owner=OWNER, store=st, **kw)
    assert out["status"] == "resolved" and out["node"]["id"] == CONCEPT, out
    return out


def docs(rows):
    return {r["doc_id"] for r in rows or []}


def test_as_of_inside_v1_quotes_and_excerpts_only_v1(st):
    out = ask(st, as_of="2026-09")
    assert out.get("quotes"), out
    assert docs(out["quotes"]) == {V1}, out["quotes"]
    assert docs(out["excerpts"]) == {V1}, out["excerpts"]
    assert all("November" not in q["text"] for q in out["quotes"]), out["quotes"]


def test_as_of_inside_v2_quotes_only_v2(st):
    out = ask(st, as_of="2026-11")
    assert docs(out["quotes"]) == {V2}, out["quotes"]
    assert docs(out["excerpts"]) == {V2}, out["excerpts"]


def test_the_default_read_does_not_quote_the_retired_version(st):
    out = query.brief("Sprout plan September reading list", owner=OWNER, store=st)
    assert out["status"] == "resolved", out
    assert docs(out.get("quotes")) <= {V2}, out.get("quotes")
    assert docs(out["excerpts"]) == {V2}, out["excerpts"]


def test_historical_may_quote_the_retired_version(st):
    out = query.brief("Sprout plan September reading list", owner=OWNER, store=st,
                      historical=True)
    assert out["status"] == "resolved", out
    assert docs(out["quotes"]) == {V1}, out["quotes"]


def test_brief_quotes_follow_the_same_rule_as_search_chunks(st):
    hits = query.search(ASK, owner=OWNER, store=st, as_of="2026-09")
    assert docs(hits["rows"]) == {V1}, hits["rows"]
    assert docs(ask(st, as_of="2026-09")["quotes"]) <= docs(hits["rows"])
