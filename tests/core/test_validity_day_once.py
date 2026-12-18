from __future__ import annotations

import datetime as dt
import os

import pytest

from api import brief, docstore, docsync, node_read, query_base
from store import pkns, querybase
from store.backend import open_store
from store.config import load_config

OWNER = "user:validity-day-once"
DAY = dt.date(2026, 12, 6)
TODAY = DAY.isoformat()
NEXT_DAY = (DAY + dt.timedelta(days=1)).isoformat()


@pytest.fixture()
def store(tmp_path):
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_EMBEDDING_MODEL")
    previous = {k: os.environ.get(k) for k in keys}
    os.environ.update(MEMORY_STORE_BACKEND="embedded", MEMORY_EMBEDDING_MODEL="local-en")
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    st = open_store(cfg)
    st.provision(dim=cfg.embedding_dim)
    try:
        yield st
    finally:
        st.close()
        for k, v in previous.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _tick_clock(monkeypatch):
    calls: list[str] = []
    reads = iter([TODAY] + [NEXT_DAY] * 20)

    def _fake_today() -> str:
        val = next(reads)
        calls.append(val)
        return val

    monkeypatch.setattr(querybase, "_today", _fake_today)
    return calls


def test_brief_scope_material_reads_the_day_once_across_midnight(store, monkeypatch):
    calls = _tick_clock(monkeypatch)
    excerpts = [
        {"doc_id": f"doc.{i}", "excerpt": f"line {i}", "temporal": {"valid_from": "", "valid_until": NEXT_DAY}}
        for i in ("a", "b", "c")
    ]
    ctx, note = brief._brief_scope_material(
        {"excerpts": excerpts, "links": {}},
        store,
        {},
        owner=OWNER,
        mode=None,
        historical=False,
        as_of_scope=None,
        known_scope=None,
    )
    assert [r["doc_id"] for r in ctx["excerpts"]] == ["doc.a", "doc.b", "doc.c"]
    assert note == ""
    assert len(calls) == 1


def test_brief_quote_pool_reads_the_day_once_across_midnight(store, monkeypatch):
    for name in ("a", "b", "c"):
        docstore.put_doc(
            store,
            owner=OWNER,
            doc_id=f"quote.{name}",
            title=f"Quote {name}",
            text=f"# Quote {name}\n\nSentence {name}.\n",
            valid_until=NEXT_DAY,
        )
    calls = _tick_clock(monkeypatch)
    chunks = [{"cid": f"quote.{name}#00000", "doc_id": f"quote.{name}", "text": f"Sentence {name}."}
              for name in ("a", "b", "c")]
    kept = brief._brief_quote_pool(
        store,
        chunks,
        owner=OWNER,
        mode=None,
        historical=False,
        as_of_scope=None,
        known_scope=None,
    )
    assert [r["doc_id"] for r in kept] == ["quote.a", "quote.b", "quote.c"]
    assert len(calls) == 1


def test_node_context_mirror_stamps_validity_with_one_day_across_midnight(store, monkeypatch):
    docstore.put_doc(
        store,
        owner=OWNER,
        doc_id="mirror.tick",
        title="Mirror Tick",
        text="# Mirror Tick\n\nBody.\n",
        valid_until=NEXT_DAY,
    )
    mirror = f"concept:doc.mirror.tick"
    store.run(
        "MERGE (c:Concept {concept_id: $id}) "
        "SET c.owner_id = $o, c.title = 'Mirror Tick', c.one_liner = 'Mirror', "
        "c.domain = 'vinc/test', c.props = '{}'",
        {"id": pkns.key(OWNER, mirror), "o": OWNER},
    )
    calls = _tick_clock(monkeypatch)
    res = node_read.node_context(owner=OWNER, node=mirror, store=store)
    assert res["executed"] is True
    assert res["validity"] == "current"
    assert len(calls) == 1


def test_stamp_validity_accepts_fixed_day_across_midnight(monkeypatch):
    calls = _tick_clock(monkeypatch)
    day = querybase._today()
    rows = [{}, {}, {}]
    for base in rows:
        query_base._stamp_validity(base, "", NEXT_DAY, now=day)
    assert [b["validity"] for b in rows] == ["current", "current", "current"]
    assert len(calls) == 1


def test_docstore_get_doc_and_docsync_read_the_day_once_across_midnight(store, monkeypatch):
    ids = ["doc.tick.a", "doc.tick.b", "doc.tick.c"]
    for did in ids:
        docstore.put_doc(
            store,
            owner=OWNER,
            doc_id=did,
            title=did,
            text=f"# {did}\n\nBody for {did}.\n",
            valid_until=NEXT_DAY,
        )
    calls = _tick_clock(monkeypatch)
    day = querybase._today()
    got = [docstore.get_doc(store, did, owner=OWNER, now=day) for did in ids]
    assert [g["validity"] for g in got] == ["current", "current", "current"]
    assert len(calls) == 1

    calls_sync = _tick_clock(monkeypatch)
    exported = docsync.export_docs(store, owner=OWNER, since=0)
    assert len(exported["docs"]) == 3
    assert len(calls_sync) == 1
