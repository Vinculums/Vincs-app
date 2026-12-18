# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from api import fragment, query as q
from test_decision_type import _fresh_store, _restore

OWNER = "user:diag-orphans"


class DiagnoseOrphansCountAnyKind(unittest.TestCase):
    def setUp(self):
        self.store, self.keep = _fresh_store()
        self.addCleanup(_restore, self.keep)
        self.addCleanup(self.store.close)
        res = fragment.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:by-record", "type": "concept", "title": "By record",
                 "domain": "vinc/x"},
                {"id": "concept:by-episode", "type": "concept", "title": "By episode",
                 "domain": "vinc/x"},
                {"id": "concept:alone", "type": "concept", "title": "Alone",
                 "domain": "vinc/x"},
                {"id": "record:r", "type": "record", "title": "Field record",
                 "domain": "vinc/x"},
                {"id": "episode:e", "type": "episode", "title": "A run",
                 "domain": "vinc/x"},
            ],
            "edges": [
                {"from": "record:r", "to": "concept:by-record", "type": "relates_to"},
                {"from": "episode:e", "to": "concept:by-episode", "type": "about"},
            ],
        }, store=self.store)
        self.assertFalse(res.get("partial"), res)

    def _diag(self):
        d = q.component_diagnosis(owner=OWNER, store=self.store)
        if not d["executed"]:
            note = str(d.get("note") or "")
            self.assertNotIn("Binder", note, f"투영이 깨졌다: {note}")
            self.assertNotIn("not projected", note, f"투영 누락: {note}")
            self.skipTest(f"algo 확장 미가용: {note}")
        return d

    def test_a_concept_linked_only_by_a_record_is_not_an_orphan(self):
        d = self._diag()
        self.assertNotIn("concept:by-record", d["orphans"], d)

    def test_a_concept_linked_only_by_an_episode_is_not_an_orphan(self):
        d = self._diag()
        self.assertNotIn("concept:by-episode", d["orphans"], d)

    def test_a_truly_unlinked_concept_is_still_an_orphan(self):
        d = self._diag()
        self.assertIn("concept:alone", d["orphans"], d)


if __name__ == "__main__":
    unittest.main()
