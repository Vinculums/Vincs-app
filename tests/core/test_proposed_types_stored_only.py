# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag          # noqa: E402


class _FakeStore:
    def __init__(self, responses: dict | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.responses = responses or {}

    def run(self, cypher: str, params: dict | None = None):
        self.calls.append((cypher, dict(params or {})))
        for key, rows in self.responses.items():
            if key in cypher:
                return rows
        return []

    def close(self):
        pass


class SkippedNodesProposeNothing(unittest.TestCase):

    def test_placeholder_without_title_proposes_no_type(self):
        res = frag.merge_fragment({"nodes": [{"id": "skip:x", "type": "skip"}]},
                                  store=_FakeStore())
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 0})
        self.assertTrue(any("title" in w for w in res["warnings"]), res["warnings"])
        self.assertNotIn("proposed_types", res)

    def test_prefix_mismatch_proposes_no_type(self):
        res = frag.merge_fragment(
            {"nodes": [{"id": "concept:x", "type": "skip", "title": "X"}]},
            store=_FakeStore())
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 0})
        self.assertNotIn("proposed_types", res)

    def test_id_owned_by_another_tenant_proposes_no_type(self):
        fake = _FakeStore({"n.rev AS rev": [
            {"rev": 1, "type": "policy", "title": "P", "tags": [],
             "theme_id": "", "owner_id": "user:bob"}]})
        res = frag.merge_fragment(
            {"nodes": [{"id": "policy:p1", "type": "policy", "title": "P"}],
             "owner": "user:alice"}, store=fake)
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 0})
        self.assertNotIn("proposed_types", res)

    def test_stored_node_next_to_a_skipped_one_still_proposes(self):
        fake = _FakeStore()
        res = frag.merge_fragment({"nodes": [
            {"id": "skip:x", "type": "skip"},
            {"id": "policy:p1", "type": "policy", "title": "P1"}]},
            store=fake)
        self.assertEqual(res["merged"]["nodes"]["created"], 1)
        self.assertEqual(res["proposed_types"], [{"kind": "node", "name": "policy"}])
        ent = [p for c, p in fake.calls if "MERGE (n:Entity" in c]
        self.assertTrue(ent and all(p.get("theme_id") == "" for p in ent))


class SkippedEdgesProposeNothing(unittest.TestCase):

    def test_edge_to_a_skipped_node_proposes_no_type(self):
        res = frag.merge_fragment({
            "nodes": [{"id": "policy:p1", "type": "policy", "title": "P1"},
                      {"id": "policy:p2", "type": "policy"}],
            "edges": [{"from": "policy:p1", "to": "policy:p2", "type": "blocks"}],
        }, store=_FakeStore())
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        self.assertEqual(res["proposed_types"], [{"kind": "node", "name": "policy"}])


if __name__ == "__main__":
    unittest.main()
