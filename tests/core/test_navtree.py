# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds  # noqa: E402
from api import query as q  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


class DomainDepthTests(unittest.TestCase):

    def _depths(self, ids, edges):
        return q._domain_depths({i: "d" for i in ids}, edges)

    def test_chain(self):
        got = self._depths(["a", "b", "c"], [("a", "b"), ("b", "c")])
        self.assertEqual(got, {"a": 0, "b": 1, "c": 2})

    def test_isolated_concepts_are_roots(self):
        self.assertEqual(self._depths(["x", "y"], []), {"x": 0, "y": 0})

    def test_diamond_takes_shortest_layer(self):
        got = self._depths(["a", "b", "c", "d"],
                           [("a", "b"), ("a", "c"), ("b", "d"), ("c", "d")])
        self.assertEqual(got, {"a": 0, "b": 1, "c": 1, "d": 2})

    def test_pure_cycle_terminates_and_lands_on_floor(self):
        got = self._depths(["p", "q"], [("p", "q"), ("q", "p")])
        self.assertEqual(got, {"p": 0, "q": 0})
        got2 = self._depths(["a", "b", "p", "q"],
                            [("a", "b"), ("p", "q"), ("q", "p")])
        self.assertEqual((got2["a"], got2["b"]), (0, 1))
        self.assertEqual((got2["p"], got2["q"]), (2, 2))

    def test_self_loop_ignored(self):
        self.assertEqual(self._depths(["a", "b"], [("a", "a"), ("a", "b")]),
                         {"a": 0, "b": 1})

    def test_depth_is_capped(self):
        n = q._DEPTH_CAP + 20
        ids = [f"n{i:03d}" for i in range(n)]
        got = self._depths(ids, [(ids[i], ids[i + 1]) for i in range(n - 1)])
        self.assertLessEqual(max(got.values()), q._DEPTH_CAP)
        self.assertEqual(len(got), n)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class NavTreeE2E(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {
            "MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
        }.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _concept(self, cid, domain, owner=None, title=None):
        own = owner or self.OWNER
        self.store.run(
            "MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.domain=$d, n.owner_id=$o",
            {"id": pkns.key(own, cid), "t": title or cid.split(":")[-1], "d": domain,
             "o": own})

    def _rel(self, rel, a, b, owner=None):
        own = owner or self.OWNER
        self.store.run(
            f"MATCH (a:Concept {{concept_id:$a}}), (b:Concept {{concept_id:$b}}) "
            f"MERGE (a)-[:{rel}]->(b)",
            {"a": pkns.key(own, a), "b": pkns.key(own, b)})

    def _doc(self, body, title, owner=None):
        return ds.put_doc(self.store, owner=owner or self.OWNER, text=body,
                          title=title)["doc_id"]

    def _tree(self, owner=None, nodes=False, **kw):
        res = q.nav_tree(owner=owner or self.OWNER, store=self.store, nodes=nodes, **kw)
        self.assertTrue(res["executed"], res.get("note"))
        return res

    def _group(self, res, domain):
        return next(g for g in res["domains"] if g["domain"] == domain)

    def test_prerequisite_keeps_direction_derives_flips(self):
        for cid in ("concept:base", "concept:leaf"):
            self._concept(cid, "phys")
        self._rel("PREREQUISITE_OF", "concept:base", "concept:leaf")
        for cid in ("concept:source", "concept:derived"):
            self._concept(cid, "math")
        self._rel("DERIVES_FROM", "concept:derived", "concept:source")

        self._doc("base 를 다룬 글.", "P0")
        self._doc("leaf 를 다룬 글.", "P1")
        self._doc("source 를 다룬 글.", "M0")
        self._doc("derived 를 다룬 글.", "M1")
        res = self._tree()
        phys = {d["title"]: d["depth"] for d in self._group(res, "phys")["docs"]}
        math = {d["title"]: d["depth"] for d in self._group(res, "math")["docs"]}
        self.assertEqual(phys, {"P0": 0, "P1": 1})
        self.assertEqual(math, {"M0": 0, "M1": 1})

    def test_cross_domain_edge_does_not_set_depth(self):
        self._concept("concept:alpha", "phys")
        self._concept("concept:beta", "math")
        self._rel("PREREQUISITE_OF", "concept:alpha", "concept:beta")
        self._doc("beta 를 다룬 글.", "B")
        res = self._tree()
        self.assertEqual(self._group(res, "math")["docs"][0]["depth"], 0)

    def test_docs_sorted_by_depth_then_title(self):
        for cid in ("concept:aa", "concept:bb", "concept:cc"):
            self._concept(cid, "phys")
        self._rel("PREREQUISITE_OF", "concept:aa", "concept:bb")
        self._rel("PREREQUISITE_OF", "concept:bb", "concept:cc")
        self._doc("cc 를 다룬 글.", "zeta")
        self._doc("aa 를 다룬 글.", "yota")
        self._doc("bb 를 다룬 글.", "alpha")
        docs = self._group(self._tree(), "phys")["docs"]
        self.assertEqual([d["title"] for d in docs], ["yota", "alpha", "zeta"])
        self.assertEqual([d["depth"] for d in docs], [0, 1, 2])
        self.assertEqual(docs[0]["node_id"], "concept:aa")

    def test_empty_domain_kept_and_unlinked_doc_unfiled(self):
        self._concept("concept:lonely", "art")
        self._doc("어떤 개념도 부르지 않는 글.", "떠도는 글")
        res = self._tree()
        art = self._group(res, "art")
        self.assertEqual((art["docs"], art["concepts"]), ([], 1))
        self.assertEqual([d["title"] for d in res["unfiled"]], ["떠도는 글"])
        self.assertEqual(res["counts"]["unfiled"], 1)

    def test_owner_isolation(self):
        self._concept("concept:mine", "phys")
        self._concept("concept:theirs", "phys", owner="user:b")
        self._doc("mine 를 다룬 글.", "내 글")
        self._doc("theirs 를 다룬 글.", "남의 글", owner="user:b")
        mine = self._tree()
        self.assertEqual([d["title"] for g in mine["domains"] for d in g["docs"]], ["내 글"])
        self.assertEqual(self._group(mine, "phys")["concepts"], 1)
        theirs = self._tree(owner="user:b")
        self.assertEqual([d["title"] for g in theirs["domains"] for d in g["docs"]],
                         ["남의 글"])

    def test_nodes_are_absent_unless_asked(self):
        self._concept("concept:aa", "phys")
        self._doc("aa 를 다룬 글.", "P")
        self.assertNotIn("nodes", self._group(self._tree(), "phys"))

    def test_nodes_match_the_concept_count_and_carry_titles(self):
        for cid, title in (("concept:aa", "에이"), ("concept:bb", "비이")):
            self._concept(cid, "phys", title=title)
        self._doc("aa 를 다룬 글.", "P")
        g = self._group(self._tree(nodes=True), "phys")
        self.assertEqual(len(g["nodes"]), g["concepts"])
        self.assertEqual({n["title"] for n in g["nodes"]}, {"에이", "비이"})
        self.assertEqual({n["kind"] for n in g["nodes"]}, {"concept"})

    def test_nodes_sort_by_depth_then_title(self):
        for cid, title in (("concept:base", "지비"), ("concept:leaf", "아리"),
                           ("concept:solo", "가나")):
            self._concept(cid, "phys", title=title)
        self._rel("PREREQUISITE_OF", "concept:base", "concept:leaf")
        self._doc("base 를 다룬 글.", "P")
        nodes = self._group(self._tree(nodes=True), "phys")["nodes"]
        self.assertEqual([n["depth"] for n in nodes], [0, 0, 1])
        self.assertEqual([n["title"] for n in nodes], ["가나", "지비", "아리"])

    def test_nodes_are_owner_scoped(self):
        self._concept("concept:mine", "phys", title="내것")
        self._concept("concept:theirs", "phys", title="남것", owner="user:b")
        self._doc("mine 를 다룬 글.", "내 글")
        g = self._group(self._tree(nodes=True), "phys")
        self.assertEqual([n["title"] for n in g["nodes"]], ["내것"])

    def test_a_topic_with_no_documents_still_lists_its_nodes(self):
        self._concept("concept:lonely", "solo", title="외톨")
        self._concept("concept:aa", "phys", title="에이")
        self._doc("aa 를 다룬 글.", "P")
        g = self._group(self._tree(nodes=True), "solo")
        self.assertEqual(g["docs"], [])
        self.assertEqual([n["title"] for n in g["nodes"]], ["외톨"])

    def test_cycle_in_store_terminates(self):
        for cid in ("concept:pp", "concept:qq"):
            self._concept(cid, "phys")
        self._rel("PREREQUISITE_OF", "concept:pp", "concept:qq")
        self._rel("PREREQUISITE_OF", "concept:qq", "concept:pp")
        self._doc("pp 를 다룬 글.", "P")
        docs = self._group(self._tree(), "phys")["docs"]
        self.assertEqual(len(docs), 1)
        self.assertLessEqual(docs[0]["depth"], q._DEPTH_CAP)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class NavTreeDomainScope(NavTreeE2E):

    def _seed_agents(self):
        self._concept("concept:agent-root", "vinc/agent", title="루트역할")
        self._concept("concept:agent-dev", "vinc/agent/roles", title="개발역할")
        self._concept("concept:agent-deep", "vinc/agent/orchestration/sub", title="깊은역할")
        self._concept("concept:ordinary", "work", title="보통개념")
        self._concept("concept:agentic", "vinc/agentic", title="에이전틱")

    def _ids(self, res):
        return sorted(n["id"] for g in res["domains"] for n in g.get("nodes", []))

    def test_scope_takes_the_subtree_and_stops_at_the_slash(self):
        self._seed_agents()
        got = self._ids(self._tree(nodes=True, kind="concept", domain="vinc/agent"))
        self.assertEqual(got, ["concept:agent-deep", "concept:agent-dev",
                               "concept:agent-root"])
        self.assertEqual(self._ids(self._tree(nodes=True, kind="concept",
                                              domain="vinc/agent/roles")),
                         ["concept:agent-dev"])

    def test_counts_and_rows_come_from_the_same_predicate(self):
        self._seed_agents()
        res = self._tree(nodes=True, kind="concept", domain="vinc/agent")
        self.assertEqual(res["counts"]["kinds"]["concept"], len(self._ids(res)))
        self.assertEqual(res["counts"]["scope"], ["vinc/agent"])

    def test_scope_drops_outside_documents_and_the_unfiled_bucket(self):
        self._seed_agents()
        self._doc("보통개념 을 다룬 글.", "밖의 글")
        self._doc("아무 노드도 안 무는 글.", "미분류 글")
        res = self._tree(nodes=True, kind="concept", domain="vinc/agent")
        self.assertEqual([g["domain"] for g in res["domains"] if g["docs"]], [])
        self.assertEqual(res["unfiled"], [])
        self.assertEqual(res["counts"]["docs"], 0)

    def test_no_scope_keeps_the_old_answer(self):
        self._seed_agents()
        res = self._tree(nodes=True, kind="concept")
        self.assertEqual(len(self._ids(res)), 5)
        self.assertNotIn("scope", res["counts"])

    def test_a_closed_document_carries_its_end_date_and_stays_in_the_tree(self):
        self._concept("concept:energy", "phys")
        ds.put_doc(self.store, owner=self.OWNER, text="energy 를 다룬 옛 글.", title="Old",
                   valid_until="2026-10-01")
        ds.put_doc(self.store, owner=self.OWNER, text="energy 를 다룬 글.", title="Now")
        docs = {d["title"]: d for d in self._group(self._tree(), "phys")["docs"]}
        self.assertEqual(docs["Old"]["valid_until"], "2026-10-01")
        self.assertNotIn("valid_until", docs["Now"])


if __name__ == "__main__":
    unittest.main()
