# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from api import fragment as frag
from api import node_mirror
from api import brief as brief_mod
from api import query as q

try:
    import ladybug                          # noqa: F401
    _DRIVER = True
except Exception:
    _DRIVER = None


def _tie(lead=None, **top):
    first = {"id": "concept:a", "title": "cache policy live", "hit_tokens": 2,
             "title_tokens": 2, "arms": ["semantic", "title"], "sem_decisive": True, **top}
    if lead is not None:
        first["sem_lead"] = lead
    return [first, {"id": "concept:b", "title": "cache policy notes", "hit_tokens": 2,
                    "title_tokens": 2, "arms": ["semantic", "title"]}]


class PromoteRule(unittest.TestCase):

    def test_the_bar_is_where_it_was_decided(self):
        self.assertEqual(q._SEM_PROMOTE, 0.10)

    def test_on_it_promotes_at_the_bar_and_not_below(self):
        ko = {"title": "캐시 정책 문서"}
        status, picked = q._brief_resolve("캐시 정책", _tie(q._SEM_PROMOTE, **ko))
        self.assertEqual((status, [h["id"] for h in picked]),
                         ("resolved", ["concept:a", "concept:b"]))
        self.assertEqual(q._brief_resolve("캐시 정책", _tie(q._SEM_PROMOTE - 1e-6, **ko))[0], "choose")
        self.assertEqual(q._brief_resolve("캐시 정책", _tie(**ko))[0], "choose")

    def test_a_token_less_first_can_be_promoted_in_the_ranking_branch(self):
        hits = _tie(0.2, hit_tokens=0, title_tokens=0, arms=["semantic"])
        hits[1].update(hit_tokens=0, title_tokens=0, arms=["graph"])
        self.assertEqual(q._brief_resolve("무엇이든", hits)[0], "resolved")

    def test_a_lead_on_a_row_that_is_not_first_does_not_promote(self):
        hits = [{"id": "concept:a", "title": "cache policy live", "hit_tokens": 2,
                 "title_tokens": 2, "arms": ["title"]},
                {"id": "concept:b", "title": "cache notes", "hit_tokens": 1,
                 "title_tokens": 1, "arms": ["title"], "sem_lead": 0.3}]
        self.assertEqual(q._brief_resolve("cache policy", hits)[0], "choose")

    def test_a_lone_token_less_candidate_still_asks_back(self):
        hits = [{"id": "concept:a", "title": "alpha", "hit_tokens": 0, "title_tokens": 0,
                 "arms": ["semantic"], "sem_lead": 0.5}]
        self.assertEqual(q._brief_resolve("무엇이든", hits)[0], "choose")

    def test_exact_title_twins_still_ask_back(self):
        hits = _tie(0.5, title="alpha")
        hits[1]["title"] = "Alpha"
        self.assertEqual(q._brief_resolve("alpha", hits)[0], "choose")


class XlangPromoteRule(unittest.TestCase):

    def _status(self, query, lead, title="캐시 정책 문서", mirror_text=None, **top):
        hits = _tie(lead, title=title, **top)
        return q._brief_resolve(query, hits, mirror_text=mirror_text)[0]

    def test_the_bar_is_where_it_was_decided(self):
        self.assertEqual(q._SEM_PROMOTE_XLANG, 0.06)
        self.assertLess(q._SEM_PROMOTE_XLANG, q._SEM_PROMOTE)

    def test_an_english_question_on_a_korean_first_promotes_at_the_lower_bar(self):
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE_XLANG), "resolved")
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE - 1e-6), "resolved")
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE_XLANG - 1e-6), "choose")

    def test_a_korean_question_on_a_korean_first_keeps_the_shipped_bar(self):
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG), "choose")
        self.assertEqual(self._status("캐시 policy", q._SEM_PROMOTE - 1e-6), "choose")
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE), "resolved")

    def test_an_english_question_on_an_english_first_promotes_at_the_lower_bar(self):
        en = "cache policy live"
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE_XLANG, title=en), "resolved")
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE - 1e-6, title=en), "resolved")
        self.assertEqual(self._status("cache policy", q._SEM_PROMOTE_XLANG - 1e-6, title=en), "choose")

    def test_a_korean_question_on_an_english_first_promotes_at_the_lower_bar(self):
        en = "cache policy live"
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG, title=en), "resolved")
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE - 1e-6, title=en), "resolved")
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG - 1e-6, title=en), "choose")
        self.assertEqual(self._status("캐시 policy", q._SEM_PROMOTE_XLANG, title=en), "resolved")

    def test_the_mirror_text_decides_the_language_of_the_first_for_a_korean_question(self):
        ko = lambda h: "cache policy live. 캐시 정책을 정한다"
        en = lambda h: "cache policy live. how the cache is kept"
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG,
                                      title="캐시 정책 문서", mirror_text=en), "resolved")
        self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG,
                                      title="cache policy live", mirror_text=ko), "choose")
        for lookup in (ko, en):
            self.assertEqual(self._status("cache policy", q._SEM_PROMOTE_XLANG,
                                          title="cache policy live", mirror_text=lookup), "resolved")

    def test_a_missing_or_failing_mirror_falls_back_to_the_title(self):
        def boom(h):
            raise RuntimeError("store gone")
        for lookup in (None, boom, lambda h: None):
            self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG,
                                          title="cache policy live", mirror_text=lookup), "resolved")
            self.assertEqual(self._status("캐시 정책", q._SEM_PROMOTE_XLANG,
                                          mirror_text=lookup), "choose")

    def test_the_mirror_is_read_only_for_a_korean_question_inside_the_band(self):
        seen = []

        def spy(h):
            seen.append(h["id"])
            return h["title"]
        for lead in (q._SEM_PROMOTE_XLANG - 1e-6, q._SEM_PROMOTE):
            self._status("캐시 정책", lead, mirror_text=spy)
        self.assertEqual(seen, [])
        self._status("캐시 정책", q._SEM_PROMOTE_XLANG, mirror_text=spy)
        self.assertEqual(seen, ["concept:a"])
        self._status("cache policy", q._SEM_PROMOTE_XLANG, mirror_text=spy)
        self.assertEqual(seen, ["concept:a"])

    def test_a_lone_candidate_still_asks_back(self):
        hits = [{"id": "concept:a", "title": "캐시 정책 문서", "hit_tokens": 0, "title_tokens": 0,
                 "arms": ["semantic"], "sem_lead": q._SEM_PROMOTE_XLANG}]
        self.assertEqual(q._brief_resolve("cache policy", hits)[0], "choose")


DIM = 4
Q = [1.0, 0.0, 0.0, 0.0]


def _at(distance):
    c = 1.0 - distance
    return [c, (1.0 - c * c) ** 0.5, 0.0, 0.0]


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class PromoteOnTheEngine(unittest.TestCase):
    OWNER = "user:brief-sem-promote"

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
        self.store.provision(dim=DIM)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:cache-policy-live", "type": "concept",
             "title": "cache policy live", "domain": "eng"},
            {"id": "concept:cache-policy-notes", "type": "concept",
             "title": "cache policy notes", "domain": "eng"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _mirror(self, gap, extra=(), live_text=None):
        self.store.run(
            "UNWIND $rows AS r CREATE (:NodeVec {vec_id: r.v, node_id: r.id, "
            "kind: r.k, owner_id: $o, title: r.t, text: r.x, model: 'test', "
            "embedding: r.emb})",
            {"o": self.OWNER, "rows": [
                {"v": node_mirror.vec_id(self.OWNER, nid), "id": nid, "t": t, "emb": _at(d),
                 "x": live_text if (live_text and nid == "concept:cache-policy-live") else t,
                 "k": nid.split(":", 1)[0]}
                for nid, t, d in (("concept:cache-policy-live", "cache policy live", 0.05),
                                  ("concept:cache-policy-notes", "cache policy notes",
                                   0.05 + gap)) + tuple(extra)]})

    def _brief(self, query="cache policy", **env):
        with mock.patch.dict(os.environ, env):
            return q.brief(query, owner=self.OWNER, query_embedding=Q, store=self.store)

    def test_node_hits_keep_the_semantic_distance_and_the_lead(self):
        self._mirror(0.06)
        res = q.search("cache policy", owner=self.OWNER, query_embedding=Q, top_k=5,
                       store=self.store)
        rows = {h["id"]: h for h in res["node_hits"]}
        for nid in ("concept:cache-policy-live", "concept:cache-policy-notes"):
            self.assertIn("title", rows[nid]["arms"])
            self.assertIsNotNone(rows[nid].get("distance"), nid)
        self.assertAlmostEqual(rows["concept:cache-policy-live"]["sem_lead"], 0.06, places=4)
        self.assertNotIn("sem_lead", rows["concept:cache-policy-notes"])

    def test_on_it_promotes_when_the_lead_clears_the_bar(self):
        self._mirror(0.15)
        out = self._brief()
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "concept:cache-policy-live")

    def test_on_it_asks_back_below_the_bar(self):
        self._mirror(0.05)
        out = self._brief()
        self.assertEqual(out["status"], "choose")
        self.assertEqual(out["candidates"][0]["id"], "concept:cache-policy-live")
        self.tearDown()
        self.setUp()
        self._mirror(0.07)
        self.assertEqual(self._brief()["status"], "resolved")

    def test_a_korean_mirror_text_lowers_the_bar_for_an_english_question(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:cache-policy-live", "type": "concept",
             "title": "cache policy live", "domain": "eng", "one_liner": "캐시 정책을 정한다"},
        ]}, store=self.store)
        self._mirror(0.07, live_text=node_mirror.mirror_text("cache policy live",
                                                             "캐시 정책을 정한다"))
        out = self._brief()
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "concept:cache-policy-live")
        self.tearDown()
        self.setUp()
        self._mirror(0.07)
        self.assertEqual(self._brief()["status"], "resolved")

    def test_a_korean_question_on_an_english_mirror_text_lowers_the_bar(self):
        self._mirror(0.07)
        out = self._brief("알림 설정")
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "concept:cache-policy-live")
        self.tearDown()
        self.setUp()
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:cache-policy-live", "type": "concept",
             "title": "cache policy live", "domain": "eng", "one_liner": "캐시 정책을 정한다"},
        ]}, store=self.store)
        self._mirror(0.07, live_text=node_mirror.mirror_text("cache policy live",
                                                             "캐시 정책을 정한다"))
        self.assertEqual(self._brief("알림 설정")["status"], "choose")

    def test_the_mirror_text_reader_returns_the_stored_text(self):
        self._mirror(0.07, live_text="cache policy live. 캐시")
        got = q._brief_mirror_text(self.store, self.OWNER, {"id": "concept:cache-policy-live"})
        self.assertEqual(got, "cache policy live. 캐시")
        self.assertIsNone(q._brief_mirror_text(self.store, self.OWNER, {"id": "concept:nope"}))

    def _retired_record(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:cache-policy-old", "type": "record", "title": "cache policy old",
             "domain": "eng", "valid_from": "2025-01-01", "valid_until": "2026-01-01"},
        ]}, store=self.store)

    def test_the_validity_tie_guard_still_demotes_a_promotion(self):
        self._retired_record()
        self._mirror(0.15, extra=[("record:cache-policy-old", "cache policy old", 0.03)])
        out = self._brief()
        self.assertEqual(out["status"], "choose", out.get("node"))
        self.assertIn("tied with the leading candidate", out.get("validity_note") or "")
        self.assertEqual(out["candidates"][0]["id"], "concept:cache-policy-live")

    def test_a_retired_row_far_on_the_semantic_arm_does_not_undo_a_promotion(self):
        self._retired_record()
        self._mirror(0.15, extra=[("record:cache-policy-old", "cache policy old", 0.40)])
        out = self._brief()
        self.assertEqual(out["status"], "resolved", out.get("candidates"))
        self.assertEqual(out["node"]["id"], "concept:cache-policy-live")
        self.assertNotIn("tied with", out.get("validity_note") or "")

    def test_a_retired_row_absent_from_the_semantic_arm_does_not_undo_a_promotion(self):
        self._retired_record()
        self._mirror(0.15)
        self.assertEqual(self._brief()["status"], "resolved")

    def test_a_token_decided_resolution_keeps_the_token_tie_guard(self):
        rows = [{"id": "a", "hit_tokens": 4, "title_tokens": 3, "distance": 0.1},
                {"id": "b", "hit_tokens": 1, "title_tokens": 1, "distance": 0.5}]
        self.assertFalse(q._brief_semantic_tie_clear(rows, {"validity_best_dropped_distance": 0.9}))

    def test_the_semantic_tie_check_reads_the_distance_gap(self):
        rows = [{"id": "a", "hit_tokens": 2, "title_tokens": 2, "distance": 0.10},
                {"id": "b", "hit_tokens": 2, "title_tokens": 2, "distance": 0.30}]
        clear = q._brief_semantic_tie_clear
        self.assertTrue(clear(rows, {}))
        self.assertTrue(clear(rows, {"validity_best_dropped_distance": 0.10 + q._SEM_PROMOTE}))
        self.assertFalse(clear(rows, {"validity_best_dropped_distance": 0.12}))
        self.assertFalse(clear(rows[:1], {}))
        self.assertFalse(clear([dict(rows[0], distance=None), rows[1]], {}))


if __name__ == "__main__":
    unittest.main()
