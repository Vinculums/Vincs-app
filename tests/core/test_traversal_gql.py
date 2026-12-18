# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from _pkseed import _seed  # noqa: E402

_DRIVER, _NAME = import_driver()


_SKIP = "(r, _ | WHERE NOT label(r) IN ['GOVERNS', 'PATH_PARENT_OF'])"


class BuilderTests(unittest.TestCase):
    def test_무라벨_순회는_색인_관계를_뺀다(self):
        from store.embedded_contract import native_traversal
        self.assertEqual(native_traversal(None, 3, "trail"), ("", "-[* TRAIL 1..3 " + _SKIP + "]-"))
        self.assertEqual(native_traversal((), 2, "shortest"), ("", "-[* SHORTEST 1..2 " + _SKIP + "]-"))
        self.assertEqual(native_traversal(None, 6, "all_shortest"),
                         ("", "-[* ALL SHORTEST 1..6 " + _SKIP + "]-"))

    def test_무라벨_도달은_Domain_에_닿는_관계를_타지_않는다(self):
        from store.embedded_contract import reach_query
        from store.embedded_schema import INDEX_RELS, REACH_RELS
        from store.backend import Seed
        self.assertFalse({"IN_DOMAIN", "PARENT_OF", "CROSSES", *INDEX_RELS} & set(REACH_RELS))
        self.assertIn("RELATED_TO", REACH_RELS)
        cy, _ = reach_query(Seed("Concept", "x"), 2, target_labels=("Concept",))
        self.assertIn("-[:" + "|".join(REACH_RELS) + "* SHORTEST 1..2]-", cy)
        cy, _ = reach_query(Seed("Record", "x"), 2, rels=("A",), target_labels=("Record",))
        self.assertIn("-[:A* SHORTEST 1..2]-", cy)

    def test_관계_이름이_있으면_거르지_않는다(self):
        from store.embedded_contract import native_traversal
        self.assertEqual(native_traversal(("A", "B"), 4, "trail"), ("", "-[:A|B* TRAIL 1..4]-"))

    def test_neo4j_는_표준_수량_관계다(self):
        from store.embedded_contract import qpp_traversal
        self.assertEqual(qpp_traversal(None, 3, "shortest"), ("SHORTEST 1 ", "-[]-{1,3}"))
        self.assertEqual(qpp_traversal(("A",), 2, "all_shortest"), ("ALL SHORTEST ", "-[:A]-{1,2}"))


def _old(name: str, depth: int, owner: bool, seed_label: str = "Concept") -> str:
    pk = {"Concept": "concept_id", "Decision": "decision_id"}[seed_label]
    nw = f"n.{pk} = $seed" + (" AND n.owner_id = $owner" if owner else "")
    mw = " WHERE m.owner_id = $owner" if owner else ""
    if name == "subgraph_ids":
        return (f"MATCH (n:{seed_label}) WHERE {nw} "
                f"MATCH (n)-[* SHORTEST 1..{depth}]-(m:Concept){mw} "
                "RETURN DISTINCT m.concept_id AS id")
    if name == "subgraph_hops":
        return (f"MATCH (n:{seed_label}) WHERE {nw} "
                f"MATCH (n)-[r* SHORTEST 1..{depth}]-(m:Concept){mw} "
                "RETURN m.concept_id AS id, min(length(r)) AS hops")
    if name == "path_candidates":
        arms = []
        for m_lbl, m_pk in (("Concept", "concept_id"), ("Entity", "entity_id"), ("Decision", "decision_id")):
            m_conds = []
            if m_lbl == "Concept":
                m_conds.append("m.concept_id <> $seed")
            if owner:
                m_conds.append("m.owner_id = $owner")
            mc = (" WHERE " + " AND ".join(m_conds)) if m_conds else ""
            arms.append(
                f"MATCH (n:Concept) WHERE {nw} "
                f"MATCH (n)-[* SHORTEST 1..{depth}]-(m:{m_lbl}){mc} "
                f"RETURN DISTINCT m.{m_pk} AS id"
            )
        return " UNION ALL ".join(arms)
    if name == "entity_subgraph_ids":
        nw = "n.entity_id = $seed" + (" AND n.owner_id = $owner" if owner else "")
        return (f"MATCH (n:Entity) WHERE {nw} "
                f"MATCH (n)-[* TRAIL 1..{depth}]-(m:Entity){mw} "
                "RETURN DISTINCT m.entity_id AS id")
    raise KeyError(name)


def _old_decide(depth: int) -> str:
    return ("MATCH (n) WHERE n.concept_id = $tkey OR n.bridge_id = $tkey "
            "OR n.title = $topic "
            f"MATCH path = (n)-[* TRAIL 1..{depth}]-(m) "
            "RETURN n, relationships(path) AS rels, m "
            "LIMIT 100")


def _old_shortest(depth: int, owner: bool) -> str:
    aw, bw = "a.concept_id = $a", "b.concept_id = $b"
    if owner:
        aw += " AND a.owner_id = $owner"
        bw += " AND b.owner_id = $owner"
    rels = "RELATED_TO|PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM|RETURNS_TO|SUPERSEDES|TYPED"
    return (f"MATCH p = (a:Concept)-[:{rels}* ALL SHORTEST 1..{depth}]-(b:Concept) "
            f"WHERE {aw} AND {bw} "
            "RETURN nodes(p) AS ns, length(p) AS len ORDER BY len LIMIT 25")


def _canon(rows: list[dict]) -> Counter:
    def v(x):
        if isinstance(x, dict):
            keep = {k: x[k] for k in sorted(x) if k.endswith("_id") or k in ("title", "_label")}
            return tuple(sorted((k, v(val)) for k, val in keep.items()))
        if isinstance(x, list):
            return tuple(v(i) for i in x)
        return x
    return Counter(tuple(sorted((k, v(val)) for k, val in r.items())) for r in rows)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class SameRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp()
        cls._saved = {}
        for k, val in {"MEMORY_STORE_BACKEND": "embedded",
                       "MEMORY_DATA_DIR": os.path.join(cls._tmp, "store"),
                       "MEMORY_EMBEDDING_MODEL": "local-en"}.items():
            cls._saved[k] = os.environ.get(k)
            os.environ[k] = val
        from store.backend import open_store
        from store.config import load_config
        cls.cfg = load_config()
        cls.store = open_store(cls.cfg)
        cls.store.provision(dim=cls.cfg.embedding_dim)
        with cls.store.session() as s:
            for owner, ids in (("u", ("s", "n1", "n2", "n3", "n4", "n5", "x")),
                               ("v", ("vs", "w1", "w2"))):
                for cid in ids:
                    _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id=$o, "
                          "n.title=$t, n.domain='m'", owner=owner, id=cid, o=owner, t=cid)
            for owner, pairs in (("u", (("s", "n1"), ("n1", "n2"), ("n2", "s"), ("n2", "n3"),
                                        ("n3", "n4"), ("n4", "n5"), ("n1", "n3"),
                                        ("s", "x"), ("x", "n3"))),
                                 ("v", (("vs", "w1"), ("w1", "w2"), ("w2", "vs"), ("vs", "s")))):
                for a, b in pairs:
                    _seed(s.run, "MATCH (p:Concept {concept_id:$a}), (t:Concept {concept_id:$b}) "
                          "MERGE (p)-[:RELATED_TO]->(t)", owner=owner, a=a, b=b)
            _seed(s.run, "MERGE (d:Decision {decision_id:'dec'}) SET d.owner_id='u', d.title='dec'")
            _seed(s.run, "MATCH (d:Decision {decision_id:'dec'}), (c:Concept {concept_id:'n4'}) "
                  "MERGE (d)-[:PREREQUISITE_OF]->(c)")
            for eid in ("e1", "e2", "e3"):
                _seed(s.run, "MERGE (e:Entity {entity_id:$id}) SET e.owner_id='u', e.title=$t, "
                      "e.type='thing'", id=eid, t=eid)
            for a, b in (("e1", "e2"), ("e2", "e3"), ("e3", "e1")):
                _seed(s.run, "MATCH (p:Entity {entity_id:$a}), (t:Entity {entity_id:$b}) "
                      "MERGE (p)-[:TYPED {type:'links'}]->(t)", a=a, b=b)

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for k, val in cls._saved.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val

    @staticmethod
    def owners():
        return ("u",) if pkns.enabled() else ("u", None)

    def same(self, plan, old_cypher):
        new = self.store.run(plan.cypher, plan.params)
        old = self.store.run(old_cypher, plan.params)
        self.assertTrue(old, f"기준 질의가 빈 결과라 비교가 무의미하다: {plan.kind}")
        self.assertEqual(_canon(new), _canon(old), plan.kind)

    def test_도달_집합과_홉_수(self):
        from api import query as q
        for owner in self.owners():
            for depth in (1, 2, 3, 4):
                for seed, label in (("s", "Concept"), ("dec", "Decision")):
                    self.same(q.subgraph_ids_plan(seed, depth=depth, owner=owner, seed_label=label),
                              _old("subgraph_ids", depth, bool(owner), label))
                    self.same(q.subgraph_hops_plan(seed, depth=depth, owner=owner, seed_label=label),
                              _old("subgraph_hops", depth, bool(owner), label))
            for depth in (2, 6, 8):
                self.same(q.path_candidates_plan("s", depth=depth, owner=owner),
                          _old("path_candidates", depth, bool(owner)))

    def test_엔티티_순회는_사이클로_시드에_돌아온다(self):
        from api import query as q
        for depth in (1, 2, 3):
            plan = q.entity_subgraph_ids_plan("e1", depth=depth, owner="u")
            self.same(plan, _old("entity_subgraph_ids", depth, True))
        ids = {r["id"] for r in self.store.run(plan.cypher, plan.params)}
        self.assertIn("e1", ids)

    def test_결정_순회와_최단_경로(self):
        from api import query as q
        for depth in (1, 2, 3):
            self.same(q.decide_plan("s", depth=depth, owner="u"), _old_decide(depth))
        for owner in self.owners():
            for a, b, depth in (("s", "n3", 6), ("n1", "n5", 8), ("s", "s", 4), ("x", "n4", 2)):
                plan = q.shortest_path_plan(a, b, max_depth=depth, owner=owner)
                new = self.store.run(plan.cypher, plan.params)
                old = self.store.run(_old_shortest(depth, bool(owner)), plan.params)
                self.assertEqual(_canon(new), _canon(old), (a, b, depth, owner))
        plan = q.shortest_path_plan("s", "n3", max_depth=6, owner="u")
        lens = [r["len"] for r in self.store.run(plan.cypher, plan.params)]
        self.assertEqual(lens, [2, 2, 2])


class DomainHopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp()
        cls._saved = {}
        for k, val in {"MEMORY_STORE_BACKEND": "embedded",
                       "MEMORY_DATA_DIR": os.path.join(cls._tmp, "store"),
                       "MEMORY_EMBEDDING_MODEL": "local-en"}.items():
            cls._saved[k] = os.environ.get(k)
            os.environ[k] = val
        from store.backend import open_store
        from store.config import load_config
        cls.cfg = load_config()
        cls.store = open_store(cls.cfg)
        cls.store.provision(dim=cls.cfg.embedding_dim)
        with cls.store.session() as s:
            for cid in ("a", "b", "c", "z"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', n.title=$id",
                      id=cid)
            for did in ("d1", "d2"):
                _seed(s.run, "MERGE (d:Domain {name:$id})", id=did)
            _seed(s.run, "MATCH (p:Concept {concept_id:'a'}), (t:Concept {concept_id:'c'}) "
                  "MERGE (p)-[:RELATED_TO]->(t)")
            for cid, did in (("a", "d1"), ("b", "d1"), ("z", "d2")):
                _seed(s.run, "MATCH (n:Concept {concept_id:$c}), (d:Domain {name:$d}) "
                      "MERGE (n)-[:IN_DOMAIN]->(d)", c=cid, d=did)
            _seed(s.run, "MATCH (p:Domain {name:'d1'}), (t:Domain {name:'d2'}) "
                  "MERGE (p)-[:PARENT_OF]->(t)")

    @classmethod
    def tearDownClass(cls):
        cls.store.close()
        for k, val in cls._saved.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val

    def test_같은_주제의_개념은_Domain_을_거쳐_이웃이_되지_않는다(self):
        from api import query as q
        for depth in (2, 4):
            plan = q.subgraph_ids_plan("a", depth=depth, owner="u")
            self.assertEqual({r["id"] for r in self.store.run(plan.cypher, plan.params)}, {"c"})
            plan = q.path_candidates_plan("a", depth=depth, owner="u")
            self.assertEqual({r["id"] for r in self.store.run(plan.cypher, plan.params)}, {"c"})


if __name__ == "__main__":
    unittest.main()
