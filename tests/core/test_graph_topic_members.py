# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api import fragment as frag        # noqa: E402
from api import graph_read as gr        # noqa: E402
from api import query as q              # noqa: E402
from test_decision_type import _fresh_store, _restore   # noqa: E402

OWNER = "user:graph-topic-members"


class GraphTopicMembers(unittest.TestCase):
    def setUp(self):
        self.store, self._keep = _fresh_store()
        nodes = [{"id": f"concept:{x}", "type": "concept", "title": x.upper(),
                  "domain": "vinc/t"} for x in ("lone", "s1", "s2")]
        nodes.append({"id": "concept:sub", "type": "concept", "title": "SUB",
                      "domain": "vinc/t/u"})
        nodes.append({"id": "concept:other", "type": "concept", "title": "OTHER",
                      "domain": "vinc/o"})
        nodes.append({"id": "concept:bare", "type": "concept", "title": "BARE"})
        edges = [{"from": "concept:s1", "to": "concept:s2", "type": "relates_to"}]
        res = frag.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges},
                                  store=self.store)
        self.assertEqual(res["merged"]["edges"]["created"], 1, res)

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def _g(self, seed, **kw):
        return q.graph(seed=seed, owner=OWNER, depth=2, store=self.store, **kw)

    def _topic_ids(self, topic):
        got = q.topic_nodes(topic, owner=OWNER, store=self.store)
        return sorted(r["id"] for r in got["rows"])

    def test_a_lone_seed_offers_its_topic_members_apart_from_the_graph(self):
        g = self._g("concept:lone", max_nodes=120)
        self.assertEqual([n["id"] for n in g["nodes"]], ["concept:lone"])
        self.assertEqual(g["edges"], [])
        tm = g["topic_members"]
        self.assertEqual(tm["topic"], "vinc/t")
        self.assertEqual(sorted(r["id"] for r in tm["rows"]), self._topic_ids("vinc/t"))
        self.assertIn("concept:sub", [r["id"] for r in tm["rows"]])
        self.assertNotIn("concept:other", [r["id"] for r in tm["rows"]])
        self.assertIn("not graph nodes", tm["note"])

    def test_the_view_read_without_a_budget_also_offers_them(self):
        g = self._g("concept:lone")
        self.assertEqual(sorted(r["id"] for r in g["topic_members"]["rows"]),
                         self._topic_ids("vinc/t"))

    def test_the_member_list_respects_the_node_budget(self):
        tm = self._g("concept:lone", max_nodes=2)["topic_members"]
        self.assertEqual(len(tm["rows"]), 2)
        self.assertEqual(tm["total"], 4)
        self.assertTrue(tm["truncated"])

    def test_a_seed_with_neighbours_gets_no_member_list(self):
        g = self._g("concept:s1", max_nodes=120)
        self.assertEqual(sorted(n["id"] for n in g["nodes"]), ["concept:s1", "concept:s2"])
        self.assertNotIn("topic_members", g)

    def test_a_seed_without_a_topic_gets_no_member_list(self):
        self.assertNotIn("topic_members", self._g("concept:bare"))

    def test_the_share_and_sync_reach_is_unchanged(self):
        got = gr._ledger_ego_ids("concept:lone", owner=OWNER, depth=2, store=self.store)
        self.assertEqual(got, {"executed": True, "ids": ["concept:lone"]})

    def test_the_decide_candidate_set_is_unchanged(self):
        d = q.decide("concept:lone", owner=OWNER, store=self.store)
        self.assertTrue(d["found"], d)
        self.assertEqual(sorted(n["id"] for n in d["nodes"]), ["concept:lone"])
        self.assertNotIn("topic_members", d)


if __name__ == "__main__":
    unittest.main()
