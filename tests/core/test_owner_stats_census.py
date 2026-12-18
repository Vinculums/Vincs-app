# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.embedded_backend import import_driver  # noqa: E402

SEP = "\x1f"
TEAM = "team:t"
SEED = (
    "CREATE (:_DocMeta {doc_id:'d1', owner_id:'user:a', origin:''})",
    "CREATE (:_DocMeta {doc_id:'t1', owner_id:'user:a', origin:'vinc:topic-description'})",
    "CREATE (:_DocMeta {doc_id:'d0', owner_id:'user:a', origin:'', superseded_by:'d1'})",
    "CREATE (:Concept {concept_id:'concept:doc.d1', owner_id:'user:a'})",
    "CREATE (:Concept {concept_id:'concept:doc.t1', owner_id:'user:a', domain:'m'})",
    "CREATE (:Concept {concept_id:'concept:doc.d0', owner_id:'user:a'})",
    "CREATE (:Concept {concept_id:'concept:c1', owner_id:'user:a', props:'{\"x\": 1}'})",
    "CREATE (:Concept {concept_id:'concept:s1', owner_id:'user:a', props:'{\"starter\": true}'})",
    "CREATE (:Concept {concept_id:'concept:new', owner_id:'user:a'})",
    "CREATE (:Concept {concept_id:'concept:old', owner_id:'user:a'})",
    "CREATE (:Record {record_id:'record:r1', owner_id:'user:a', valid_until_date: date('2020-01-01')})",
    "CREATE (:Record {record_id:'record:r2', owner_id:'user:a', valid_until_date: date('2999-01-01')})",
    "MATCH (a:Concept {concept_id:'concept:new'}), (b:Concept {concept_id:'concept:old'}) "
    "CREATE (a)-[:SUPERSEDES]->(b)",
    "MATCH (a:Concept {concept_id:'concept:c1'}), (b:Concept {concept_id:'concept:new'}) "
    "CREATE (a)-[:RELATED_TO]->(b)",
    "MATCH (a:Record {record_id:'record:r2'}), (b:Concept {concept_id:'concept:c1'}) "
    "CREATE (a)-[:ATTACHES_TO]->(b)",
    f"CREATE (:_DocMeta {{doc_id:'{TEAM}{SEP}d9', owner_id:'{TEAM}', origin:''}})",
    f"CREATE (:Concept {{concept_id:'{TEAM}{SEP}concept:doc.d9', owner_id:'{TEAM}'}})",
    f"CREATE (:Concept {{concept_id:'{TEAM}{SEP}concept:k', owner_id:'{TEAM}'}})",
    f"CREATE (:Decision {{decision_id:'{TEAM}{SEP}decision:gone', owner_id:'{TEAM}', "
    "valid_until_date: date('2021-06-01')})",
    f"CREATE (:Decision {{decision_id:'{TEAM}{SEP}decision:live', owner_id:'{TEAM}'}})",
    f"MATCH (a:Decision {{decision_id:'{TEAM}{SEP}decision:live'}}), "
    f"(b:Concept {{concept_id:'{TEAM}{SEP}concept:k'}}) CREATE (a)-[:ABOUT]->(b)",
)


@pytest.fixture(scope="module")
def stats():
    if import_driver()[0] is None:
        pytest.fail("the embedded driver is required")
    tmp = tempfile.mkdtemp(prefix="owner-stats-")
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL", "VINC_QPLAN_DIR")
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update(MEMORY_STORE_BACKEND="embedded", MEMORY_DATA_DIR=os.path.join(tmp, "s"),
                      MEMORY_EMBEDDING_MODEL="local-en", VINC_QPLAN_DIR=os.path.join(tmp, "q"))
    try:
        from api import query as q
        from store.backend import open_store
        from store.config import load_config
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        for cy in SEED:
            store.run(cy)
        out = q.owner_stats(store=store, cfg=cfg, today="2026-12-02")
        close = getattr(store, "close", None)
        if close:
            close()
        yield out
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def test_document_mirrors_are_not_concepts(stats):
    assert stats["executed"], stats
    a, t = stats["owners"]["user:a"], stats["owners"][TEAM]
    assert a["doc_mirrors"] == 3 and t["doc_mirrors"] == 1
    assert t["concepts"] == 1


def test_counts_hold_current_authored_nodes_and_report_the_rest(stats):
    a, t = stats["owners"]["user:a"], stats["owners"][TEAM]
    assert (a["concepts"], a["records"], a["decisions"]) == (2, 1, 0)
    assert (a["starter"], a["expired"], a["superseded"]) == (1, 1, 1)
    assert a["nodes"] == 3
    assert (t["decisions"], t["expired"], t["superseded"], t["starter"]) == (1, 1, 0, 0)
    assert t["nodes"] == 2
    for s in (a, t):
        assert s["nodes"] == s["concepts"] + s["records"] + s["episodes"] + s["decisions"]


def test_superseded_documents_leave_docs(stats):
    a, t = stats["owners"]["user:a"], stats["owners"][TEAM]
    assert (a["docs"], a["docs_superseded"]) == (2, 1)
    assert (t["docs"], t["docs_superseded"]) == (1, 0)


def test_edges_are_counted_per_owner_across_relation_tables(stats):
    assert stats["owners"]["user:a"]["edges"] == 3
    assert stats["owners"][TEAM]["edges"] == 1


def test_one_query_per_label_and_relation_table():
    from api import graph_edit as g

    class _Rec:
        def __init__(self):
            self.calls = []

        def run(self, cypher, params=None):
            self.calls.append(cypher)
            return []

    rec = _Rec()
    assert g.owner_stats(store=rec, today="2026-12-02")["executed"]
    from store import embedded_schema as es
    rels = [r for r in rec.calls if "-[r:" in r]
    assert len(rec.calls) == len(g._OWNER_STAT_LABELS) + 4 + len(rels)
    assert len(rels) == len(es._REL_TABLES) - 1 and not any(":PARENT_OF]" in r for r in rels)
    assert all("$o" not in cy and "owner_id =" not in cy for cy in rec.calls)


def test_entities_by_type_respects_builtin_and_five_space_threshold(tmp_path, monkeypatch):
    if import_driver()[0] is None:
        pytest.fail("the embedded driver is required")
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "s"))
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    monkeypatch.setenv("VINC_QPLAN_DIR", str(tmp_path / "q"))
    from api import query as q
    from store import pkns
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    try:
        rows = [
            ("user:s1", "entity:b1", "entity", ["entity"]),
            ("user:s1", "entity:r1", "RareSecret", ["RareSecret"]),
            ("user:s1", "entity:r2", "RareSecret", ["RareSecret"]),
            ("user:s2", "entity:r3", "RareSecret", ["RareSecret"]),
            ("user:s3", "entity:r4", "RareSecret", ["RareSecret"]),
            ("user:s4", "entity:r5", "RareSecret", ["RareSecret"]),
            ("user:s1", "entity:c1", "Customer", ["Customer", "OnlyHere"]),
            ("user:s2", "entity:c2", "customer", ["customer"]),
            ("user:s3", "entity:c3", "Customer", ["Customer"]),
            ("user:s4", "entity:c4", "Customer", ["Customer"]),
            ("team:s5", "entity:c5", "Customer", ["Customer"]),
            ("user:s1", "entity:p1", "email", ["email"]),
            ("user:s2", "entity:p2", "email", ["email"]),
            ("user:s3", "entity:p3", "email", ["email"]),
            ("user:s4", "entity:p4", "email", ["email"]),
            ("team:s5", "entity:p5", "email", ["email"]),
        ]
        for owner, eid, etype, etypes in rows:
            store.run("CREATE (:Entity {entity_id: $k, owner_id: $o, type: $t, types: $ts})",
                      {"k": pkns.key(owner, eid), "o": owner, "t": etype, "ts": etypes})
        out = q.owner_stats(store=store, cfg=cfg, today="2026-12-02")
        assert out["executed"], out
        assert out["entities_by_type"] == {"customer": 5, "entity": 1, "other": 11}
        assert "raresecret" not in out["entities_by_type"]
        assert "onlyhere" not in out["entities_by_type"]
        assert "email" not in out["entities_by_type"]
    finally:
        close = getattr(store, "close", None)
        if close:
            close()
