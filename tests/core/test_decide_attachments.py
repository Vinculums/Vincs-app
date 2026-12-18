# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from api import fragment, query as q
from test_decision_type import _fresh_store, _restore

OWNER = "user:decide-attach"


class DecideSurfacesAttachments(unittest.TestCase):
    def setUp(self):
        self.store, self.keep = _fresh_store()
        self.addCleanup(_restore, self.keep)
        self.addCleanup(self.store.close)
        res = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:soil", "type": "concept", "title": "Soil moisture sensing",
                 "domain": "vinc/engineering"},
                {"id": "concept:peer", "type": "concept", "title": "Irrigation control",
                 "domain": "vinc/engineering"},
                {"id": "record:field-log", "type": "record", "title": "Field log",
                 "domain": "vinc/engineering"},
                {"id": "decision:d1", "type": "decision", "title": "Use capacitive probes",
                 "domain": "vinc/engineering"},
                {"id": "episode:e1", "type": "episode", "title": "Install run",
                 "domain": "vinc/engineering"},
            ],
            "edges": [
                {"from": "concept:soil", "to": "concept:peer", "type": "relates_to"},
                {"from": "record:field-log", "to": "concept:soil", "type": "relates_to",
                 "evidence": "Measured at 10cm", "confidence": 0.8},
                {"from": "decision:d1", "to": "concept:soil", "type": "about",
                 "evidence": "capacitive beats resistive here", "confidence": 0.9},
                {"from": "episode:e1", "to": "concept:soil", "type": "about"},
            ],
        }, store=self.store)
        self.assertFalse(res.get("partial"), res)
        self.assertEqual(res["merged"]["edges"]["created"], 4, res)

    def test_concept_seed_includes_attached_records_decisions_and_episodes(self):
        res = q.decide("concept:soil", owner=OWNER, store=self.store)
        self.assertTrue(res["executed"] and res["found"], res)
        kinds = {n["id"]: n["kind"] for n in res["nodes"]}
        self.assertEqual(kinds.get("record:field-log"), "record", res["nodes"])
        self.assertEqual(kinds.get("decision:d1"), "decision", res["nodes"])
        self.assertEqual(kinds.get("episode:e1"), "episode", res["nodes"])
        edgeset = {(e["source"], e["type"], e["target"]) for e in res["edges"]}
        self.assertIn(("record:field-log", "ATTACHES_TO", "concept:soil"), edgeset)
        self.assertIn(("decision:d1", "ABOUT", "concept:soil"), edgeset)
        self.assertIn(("episode:e1", "ABOUT", "concept:soil"), edgeset)
        self.assertIn(("concept:soil", "RELATED_TO", "concept:peer"), edgeset)
        self.assertEqual(len(res["edges"]), len(edgeset), res["edges"])

    def test_record_evidence_rides_the_attachment_edge(self):
        res = q.decide("concept:soil", owner=OWNER, store=self.store)
        attach = next(e for e in res["edges"]
                      if e["source"] == "record:field-log" and e["target"] == "concept:soil")
        self.assertEqual(attach.get("evidence"), "Measured at 10cm")
        self.assertEqual(attach.get("confidence"), 0.8)


if __name__ == "__main__":
    unittest.main()
