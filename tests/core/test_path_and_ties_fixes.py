# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from api import fragment, query as q
from store import pkns
from test_decision_type import _fresh_store, _restore

OWNER = "user:path-ties"


class PathAndTiesConceptLayer(unittest.TestCase):
    def setUp(self):
        self.store, self.keep = _fresh_store()
        self.addCleanup(_restore, self.keep)
        self.addCleanup(self.store.close)
        res = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:c1", "type": "concept", "title": "C1", "domain": "vinc/x"},
                {"id": "concept:c2", "type": "concept", "title": "C2", "domain": "vinc/x"},
                {"id": "concept:c3", "type": "concept", "title": "C3", "domain": "vinc/x"},
                {"id": "decision:d", "type": "decision", "title": "A decision", "domain": "vinc/x"},
            ],
            "edges": [{"from": "concept:c1", "to": "concept:c2", "type": "relates_to"},
                      {"from": "decision:d", "to": "concept:c1", "type": "about"}],
        }, store=self.store)
        self.assertFalse(res.get("partial"), res)
        self.store.run(
            "MERGE (ch:Chunk {chunk_id:$chunk}) "
            "SET ch.owner_id=$owner, ch.doc_id=$doc, ch.text=$text, ch.chunk_index=0",
            {"chunk": pkns.key(OWNER, "chunk:prd"), "owner": OWNER,
             "doc": "prd", "text": "FR-01 and FR-05 in one PRD chunk"})
        for cid in ("concept:c1", "concept:c3"):
            self.store.run(
                "MATCH (ch:Chunk {chunk_id:$chunk}), (n:Concept {concept_id:$id}) "
                "MERGE (ch)-[:MENTIONS {method:'title'}]->(n)",
                {"chunk": pkns.key(OWNER, "chunk:prd"), "id": pkns.key(OWNER, cid)})

    def test_authored_concept_edge_is_a_real_length_one_path(self):
        r = q.shortest_path("concept:c1", "concept:c2", owner=OWNER, store=self.store)
        self.assertTrue(r["found"], r)
        self.assertEqual(r["length"], 1)
        self.assertEqual(r["paths"][0]["ids"], ["concept:c1", "concept:c2"])

    def test_a_shared_chunk_is_not_a_path(self):
        r = q.shortest_path("concept:c1", "concept:c3", owner=OWNER, store=self.store)
        self.assertFalse(r["found"], r)
        self.assertEqual(r["paths"], [])
        self.assertIn("no path within max_depth", r.get("error", ""))

    def test_suggest_ties_refuses_a_decision_without_offering_itself(self):
        r = q.suggest_ties(owner=OWNER, node="decision:d", store=self.store)
        self.assertTrue(r["executed"] and not r["found"], r)
        self.assertIn("concept layer only", r.get("error", ""))
        self.assertNotIn("unknown concept", r.get("error", ""))
        self.assertNotIn("decision:d", str(r.get("candidates", [])))
        self.assertEqual(r["suggestions"], [])

    def test_suggest_ties_on_a_real_concept_still_scores(self):
        r = q.suggest_ties(owner=OWNER, node="concept:c1", store=self.store)
        self.assertTrue(r["executed"], r)
        self.assertNotIn("concept layer only", r.get("error", ""))
        self.assertNotIn("concept:c1", [s["id"] for s in r["suggestions"]])
        self.assertNotIn("concept:c2", [s["id"] for s in r["suggestions"]])


if __name__ == "__main__":
    unittest.main()
