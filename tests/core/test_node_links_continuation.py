# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q  # noqa: E402
from store import pkns  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class NodeLinksContinuationE2E(unittest.TestCase):
    OWNER = "user:a"
    N = 25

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

    def _concept(self, cid, title):
        self.store.run(
            "MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.domain='d', "
            "n.owner_id=$o",
            {"id": pkns.key(self.OWNER, cid), "t": title, "o": self.OWNER})

    def _hub(self, n=None):
        self._concept("concept:hub", "허브")
        for i in range(self.N if n is None else n):
            self._concept(f"concept:n{i:02d}", f"title{i:02d}")
            self.store.run(
                "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
                "MERGE (a)-[:PREREQUISITE_OF]->(b)",
                {"a": pkns.key(self.OWNER, "concept:hub"),
                 "b": pkns.key(self.OWNER, f"concept:n{i:02d}")})

    def _links(self, offset=0):
        res = q.node_context(owner=self.OWNER, node="concept:hub", store=self.store,
                             links_offset=offset)
        self.assertTrue(res["executed"], res.get("note"))
        return res["links"]

    def test_every_neighbour_is_reachable_by_following_next_offset(self):
        self._hub()
        seen, off, pages = [], 0, 0
        while True:
            links = self._links(off)
            seen += [i["id"] for i in links["items"]]
            pages += 1
            self.assertLess(pages, 5, "페이지가 끝나지 않는다")
            if not links["truncated"]:
                self.assertNotIn("next_offset", links)
                break
            off = links["next_offset"]
        self.assertEqual(len(seen), self.N)
        self.assertEqual(len(set(seen)), self.N, "창이 겹쳐 같은 줄을 두 번 냈다")
        self.assertEqual(links["total"], self.N)

    def test_the_first_window_says_there_is_more(self):
        self._hub()
        links = self._links()
        self.assertEqual(len(links["items"]), q._NODE_LINKS_CAP)
        self.assertEqual(links["offset"], 0)
        self.assertTrue(links["truncated"])
        self.assertEqual(links["next_offset"], q._NODE_LINKS_CAP)

    def test_a_list_inside_the_cap_offers_no_continuation(self):
        self._hub(n=3)
        links = self._links()
        self.assertEqual(len(links["items"]), 3)
        self.assertFalse(links["truncated"])
        self.assertNotIn("next_offset", links)

    def test_an_offset_past_the_end_is_empty_and_final(self):
        self._hub()
        links = self._links(offset=self.N + 10)
        self.assertEqual(links["items"], [])
        self.assertFalse(links["truncated"])
        self.assertEqual(links["total"], self.N, "총수는 창과 무관하게 이웃 전체다")

    def test_a_negative_offset_reads_from_the_start(self):
        self._hub()
        self.assertEqual(self._links(offset=-5)["offset"], 0)


if __name__ == "__main__":
    unittest.main()
