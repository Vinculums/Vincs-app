# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from api import query as q


class _Store:

    def __init__(self, existing: set[str]) -> None:
        self.existing = existing
        self.similarity_calls = 0

    def run(self, cypher: str, params: dict | None = None):
        p = params or {}
        if "UNION ALL" in cypher or "CONTAINS" in cypher.upper():
            self.similarity_calls += 1
            return []
        for v in p.values():
            if isinstance(v, str):
                for e in self.existing:
                    if v.endswith(e):
                        return [{"id": e, "title": e, "kind": e.split(":")[0]}]
        return []


class PathExistence(unittest.TestCase):
    def test_an_existing_concept_is_not_called_unknown(self):
        store = _Store({"concept:hybrid-search", "concept:single-writer"})
        r = q.shortest_path("concept:hybrid-search", "concept:single-writer",
                            owner="user:x", store=store)
        self.assertNotIn("unknown node", (r.get("error") or ""),
                         "유사도가 0이라고 존재를 부정했다")

    def test_a_genuinely_absent_id_is_still_reported(self):
        store = _Store({"concept:hybrid-search"})
        r = q.shortest_path("concept:hybrid-search", "concept:not-here",
                            owner="user:x", store=store)
        self.assertIn("unknown node", (r.get("error") or ""))
        self.assertIn("concept:not-here", (r.get("error") or ""))


if __name__ == "__main__":
    unittest.main()
