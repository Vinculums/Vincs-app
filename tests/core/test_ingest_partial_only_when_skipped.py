# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class PartialOnlyWhenSkipped(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag._REPO_CACHE.clear()
        self._ingest({"nodes": [{"id": "record:known", "type": "record", "title": "known",
                                 "props": {"subject_path": "vinc:api/sync.py"}}]})
        frag._REPO_CACHE.clear()

    def tearDown(self):
        frag._REPO_CACHE.clear()
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _ingest(self, fragment):
        return frag.merge_fragment({"owner": self.OWNER, **fragment},
                                   store=self.store, read_back=True)

    def _stored_ids(self, res):
        return {n["id"] for n in res.get("stored") or []}

    def test_new_repository_warns_without_partial(self):
        res = self._ingest({"nodes": [{"id": "record:sprout", "type": "record", "title": "schedule",
                                       "props": {"subject_path": "sprout:api/schedule.py"}}]})
        self.assertTrue(any("is new to this graph" in w for w in res["warnings"]), res)
        self.assertNotIn("partial", res)
        self.assertEqual(res["merged"]["nodes"]["created"], 1)
        self.assertIn("record:sprout", self._stored_ids(res))

    def test_bare_path_warns_without_partial(self):
        res = self._ingest({"nodes": [{"id": "record:bare", "type": "record", "title": "bare",
                                       "props": {"subject_path": "api/schedule.py"}}]})
        self.assertTrue(any("names no repository" in w for w in res["warnings"]), res)
        self.assertNotIn("partial", res)
        self.assertIn("record:bare", self._stored_ids(res))

    def test_decision_without_about_warns_without_partial(self):
        res = self._ingest({"nodes": [{"id": "decision:lonely", "type": "decision",
                                       "title": "lonely"}]})
        self.assertTrue(any("has no 'about' edge" in w for w in res["warnings"]), res)
        self.assertNotIn("partial", res)

    def test_skipped_edge_sets_partial_and_keeps_every_warning(self):
        res = self._ingest({
            "nodes": [{"id": "record:edge", "type": "record", "title": "edge",
                       "props": {"subject_path": "sprout:api/schedule.py"}}],
            "edges": [{"from": "record:edge", "to": "concept:missing", "type": "relates_to"}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertTrue(any("is new to this graph" in w for w in res["warnings"]), res)
        self.assertTrue(any("edge(s) skipped" in w for w in res["warnings"]), res)
        self.assertEqual(res["merged"]["edges"]["created"], 0)

    def test_skipped_node_sets_partial(self):
        res = self._ingest({"nodes": [{"id": "record:ok", "type": "record", "title": "ok"},
                                      {"type": "record", "title": "no id"}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertTrue(res["warnings"], res)
        self.assertEqual(res["merged"]["nodes"]["created"], 1)

    def test_dropped_field_sets_partial(self):
        res = self._ingest({"nodes": [{"id": "decision:dated", "type": "decision", "title": "dated",
                                       "valid_from": "2026-11-01"}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertTrue(any("node.valid_from not persisted on Decision" in w
                            for w in res["warnings"]), res)
        self.assertIn("decision:dated", self._stored_ids(res))

    def test_malformed_date_kept_stored_value_sets_partial(self):
        res = self._ingest({"nodes": [{"id": "record:when", "type": "record", "title": "when",
                                       "valid_from": "next tuesday"}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertTrue(any("is not YYYY[-MM[-DD]]" in w for w in res["warnings"]), res)

    def test_unstored_edge_value_sets_partial(self):
        res = self._ingest({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "a"},
                      {"id": "concept:b", "type": "concept", "title": "b"}],
            "edges": [{"from": "concept:a", "to": "concept:b", "type": "relates_to",
                       "evidence": "a needs b", "confidence": "high"}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertTrue(any("edge confidence not a number" in w for w in res["warnings"]), res)
        self.assertEqual(res["merged"]["edges"]["created"], 1)

    def test_refused_fragment_stays_partial(self):
        res = frag.merge_fragment({"owner": self.OWNER, "nodes": []}, store=None)
        self.assertIs(res.get("partial"), True, res)
        self.assertFalse(res["executed"])


if __name__ == "__main__":
    unittest.main()
