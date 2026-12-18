# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from api import fragment as frag
from api import brief as brief_mod
from api import query as q

try:
    import ladybug                          # noqa: F401
    _DRIVER = True
except Exception:
    _DRIVER = None

QUERY = "cache policy live rollout window"


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class TieGuardOwnRule(unittest.TestCase):
    OWNER = "user:brief-tie-guard"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=8)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:cache-policy-live-rollout", "type": "concept",
             "title": "cache policy live rollout", "domain": "eng"},
            {"id": "concept:cache", "type": "concept", "title": "cache", "domain": "eng"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _brief(self, hidden):
        real = q.search

        def with_hidden(*a, **kw):
            res = real(*a, **kw)
            res["validity_filtered"] = 1
            res["validity_best_dropped"] = list(hidden)
            return res

        with mock.patch.object(brief_mod, "search", with_hidden):
            return q.brief(QUERY, owner=self.OWNER, store=self.store)

    def test_the_winner_resolves_without_hidden_rows(self):
        out = q.brief(QUERY, owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "resolved", out.get("candidates"))
        self.assertEqual(out["node"]["id"], "concept:cache-policy-live-rollout")

    def test_a_hidden_row_with_more_hits_but_far_behind_on_title_does_not_undo_it(self):
        out = self._brief((5, 2))
        self.assertEqual(out["status"], "resolved", out.get("validity_note"))
        self.assertNotIn("tied with", out.get("validity_note") or "")

    def test_a_hidden_row_close_on_both_axes_undoes_it(self):
        out = self._brief((3, 4))
        self.assertEqual(out["status"], "choose")
        self.assertIn("tied with the leading candidate", out.get("validity_note") or "")
        self.assertEqual(out["candidates"][0]["id"], "concept:cache-policy-live-rollout")

    def test_hidden_scores_are_collected_per_axis(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:cache-props-old", "type": "record", "title": "cache",
             "domain": "eng", "props": {"note": "policy live rollout window"},
             "valid_from": "2025-01-01", "valid_until": "2026-01-01"},
            {"id": "record:cache-policy-live-old", "type": "record",
             "title": "cache policy live rollout", "domain": "eng",
             "valid_from": "2025-01-01", "valid_until": "2026-01-01"},
        ]}, store=self.store)
        res = q.search(QUERY, owner=self.OWNER, top_k=5, store=self.store)
        self.assertEqual(res.get("validity_filtered"), 2)
        hit, title = res["validity_best_dropped"]
        self.assertEqual(title, 4)
        self.assertGreater(hit, title, res["validity_best_dropped"])


if __name__ == "__main__":
    unittest.main()
