# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()
OWNER = "user:ro"


class DialectTests(unittest.TestCase):
    def test_스키마에_매크로가_없다(self):
        from store.embedded_schema import render_embedded_ddl
        self.assertFalse([s for s in render_embedded_ddl(dim=8) if "MACRO" in s])

    def test_번역기가_없다(self):
        import store.embedded_backend as eb
        self.assertFalse(hasattr(eb, "to_engine_cypher"))

    def test_어댑터마다_관계_타입_식(self):
        from store.backend import rel_type
        from store.neo4j_backend import Neo4jBackend
        self.assertEqual(rel_type(object(), "r"), "label(r)")
        self.assertEqual(Neo4jBackend.rel_type("r"), "type(r)")

    def test_계획은_실행할_때_스토어_방언으로_다시_그린다(self):
        from api import query as q
        from store.neo4j_backend import Neo4jBackend
        plan = q.graph_plan(owner=OWNER)
        self.assertIn("label(r) AS rel", plan.cypher)
        self.assertIn("type(r) AS rel", plan.render(Neo4jBackend.rel_type))


def _env(tmp: str) -> dict:
    return {"MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(tmp, "store"),
            "MEMORY_EMBEDDING_MODEL": "local-en",
            "VINC_QPLAN_DIR": os.path.join(tmp, "qplan")}


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ReadOnlyCopyTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from store import pkns
        from store.backend import open_store
        from store.config import load_config
        cls.tmp = tempfile.mkdtemp(prefix="ro-copy-")
        src = os.path.join(cls.tmp, "src")
        cls.saved = {k: os.environ.get(k) for k in _env(src)}
        os.environ.update(_env(src))
        cfg = load_config()
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        k = lambda i: pkns.key(OWNER, i)  # noqa: E731
        st.run("CREATE (:Concept {concept_id:$a, owner_id:$o, title:'a', domain:'d'}), "
               "(:Concept {concept_id:$b, owner_id:$o, title:'b', domain:'e'}), "
               "(:Record {record_id:$r1, owner_id:$o, title:'r1', domain:'d'}), "
               "(:Record {record_id:$r2, owner_id:$o, title:'r2', domain:'d'})",
               {"a": k("concept:a"), "b": k("concept:b"), "r1": k("record:r1"),
                "r2": k("record:r2"), "o": OWNER})
        st.run("MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
               "CREATE (a)-[:RELATED_TO {evidence:'', confidence:0.5}]->(b)",
               {"a": k("concept:a"), "b": k("concept:b")})
        st.run("MATCH (a:Record {record_id:$a}), (b:Record {record_id:$b}) "
               "CREATE (a)-[:RELATED_TO {evidence:'', confidence:0.5}]->(b)",
               {"a": k("record:r1"), "b": k("record:r2")})
        try:
            st.run("DROP MACRO type")
        except Exception:
            pass
        st.close()
        copy = os.path.join(cls.tmp, "copy")
        shutil.copytree(src, copy)
        os.environ.update(_env(copy))
        cls.cfg = load_config()
        cls.store = open_store(cls.cfg, read_only=True)
        assert cls.store is not None, "read-only open failed"

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for k, v in cls.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_표준_type_함수는_엔진에_없다(self):
        with self.assertRaises(Exception):
            self.store.run("MATCH ()-[r]->() RETURN type(r) AS t")

    def test_graph(self):
        from api import query as q
        res = q.graph(owner=OWNER, store=self.store)
        self.assertTrue(res.get("executed"), res)
        self.assertIn("RELATED_TO", {e.get("rel") or e.get("type") for e in res.get("edges", [])})

    def test_neighbors(self):
        from api.neighbors import neighbors
        res = neighbors("concept:a", owner=OWNER, store=self.store)
        self.assertTrue(res.get("executed"), res)
        self.assertEqual([n["rel"] for n in res["neighbors"]], ["RELATED_TO"])
        res = neighbors("record:r1", owner=OWNER, store=self.store)
        self.assertTrue(res.get("executed"), res)

    def test_node_read_links(self):
        from api.node_read import _node_links, _record_links
        got = _node_links(self.store, "concept:a", owner=OWNER)
        self.assertIn("RELATED_TO", str(got))
        got = _record_links(self.store, "record:r1", owner=OWNER)
        self.assertIn("RELATED_TO", str(got))

    def test_paths(self):
        from api.paths import _weighted_shortest_path
        res = _weighted_shortest_path("concept:a", "concept:b", max_depth=3, owner=OWNER,
                                      cfg=self.cfg, store=self.store)
        self.assertNotIn("does not exist", str(res))
        self.assertTrue(res.get("executed"), res)

    def test_doc_evidence(self):
        from api.docevidence import backfill_evidence
        res = backfill_evidence(self.store, owner=OWNER)
        self.assertNotIn("does not exist", str(res))
        self.assertTrue(res.get("executed"), res)
        self.assertEqual(res.get("scanned"), 1)

    def test_coupling_and_rank_and_sync_plans(self):
        from api import query as q
        from api.graph_rank import concept_edge_ids_plan
        from api.sync import _extra_edges_plan
        from store import pkns
        res = q.coupling(owner=OWNER, a="d", b="e", store=self.store)
        self.assertTrue(res.get("executed"), res)
        rows = q.execute(concept_edge_ids_plan(["concept:a", "concept:b"], owner=OWNER),
                         store=self.store)
        self.assertEqual([r["type"] for r in rows["rows"]], ["RELATED_TO"], rows)
        plan = _extra_edges_plan(["concept:a", "concept:b"], owner=OWNER,
                                 pair=("Concept", "concept_id", "Concept", "concept_id"),
                                 rels=("RELATED_TO",))
        rows = q.execute(plan, store=self.store)
        self.assertEqual([r["rel"] for r in rows["rows"]], ["RELATED_TO"], rows)
        self.assertTrue(pkns)


if __name__ == "__main__":
    unittest.main()
