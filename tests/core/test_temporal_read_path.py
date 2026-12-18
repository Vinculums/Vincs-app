# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from api import fragment as frag
from api import query as q

try:
    import ladybug                          # noqa: F401
    _DRIVER = True
except Exception:
    _DRIVER = None


class DerivedState(unittest.TestCase):

    NOW = "2026-09-09"

    def state(self, vf, vu):
        return q.validity_state(vf, vu, now=self.NOW)

    def test_unstated_validity_is_current(self):
        self.assertEqual(self.state("", ""), "current")
        self.assertEqual(self.state(None, None), "current")

    def test_an_open_ended_claim_is_current(self):
        self.assertEqual(self.state("2026-01-01", ""), "current")

    def test_only_an_explicit_end_makes_it_historical(self):
        self.assertEqual(self.state("2026-01-01", "2026-09-01"), "historical")
        self.assertEqual(self.state("", "2026-09-01"), "historical")

    def test_the_interval_is_half_open(self):
        self.assertEqual(self.state("", "2026-09-09"), "historical")
        self.assertEqual(self.state("", "2026-09-10"), "current")

    def test_a_start_in_the_future_is_future(self):
        self.assertEqual(self.state("2026-12-01", ""), "future")

    def test_a_year_only_bound_compares_lexicographically(self):
        self.assertEqual(self.state("2026", ""), "current")
        self.assertEqual(self.state("", "2026"), "historical")
        self.assertEqual(self.state("2027", ""), "future")

    def test_now_defaults_to_today_rather_than_a_frozen_constant(self):
        self.assertEqual(q.validity_state("", ""), "current")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ReadPathDefault(unittest.TestCase):
    OWNER = "user:temporal-read-path"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:quorum-note-unstated", "type": "record",
             "title": "quorum settings for the cluster", "domain": "eng"},
            {"id": "record:quorum-note-current", "type": "record",
             "title": "quorum settings for the cluster today", "domain": "eng",
             "valid_from": "2026-01-01"},
            {"id": "record:quorum-note-retired", "type": "record",
             "title": "quorum settings for the cluster before the move", "domain": "eng",
             "valid_from": "2025-01-01", "valid_until": "2026-01-01"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _ids(self, **kw):
        res = q.search("quorum settings", owner=self.OWNER, top_k=10,
                       store=self.store, **kw)
        return [h["id"] for h in res.get("node_hits") or []], res

    def test_the_default_keeps_unstated_and_current_and_drops_the_retired_one(self):
        ids, _ = self._ids()
        self.assertIn("record:quorum-note-unstated", ids,
                      "미기재를 걸렀다 — 이 코퍼스의 7할이 그 상태다")
        self.assertIn("record:quorum-note-current", ids)
        self.assertNotIn("record:quorum-note-retired", ids)

    def test_a_future_dated_claim_is_not_hidden_but_an_expired_one_still_is(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:quorum-note-ahead", "type": "record",
             "title": "quorum settings for the cluster next year", "domain": "eng",
             "valid_from": "2099-01-01"},
            {"id": "record:unrelated-note-ahead", "type": "record",
             "title": "an unrelated claim not yet in force", "domain": "eng",
             "valid_from": "2099-01-01"},
        ]}, store=self.store)
        ids, _ = self._ids()
        self.assertIn("record:quorum-note-ahead", ids,
                      "시작이 미래라는 이유로 감췄다 — 정책은 valid_until 만 감춘다")
        self.assertNotIn("record:quorum-note-retired", ids,
                         "명시된 valid_until 은 그대로 감춰야 한다")
        self.store.node_vector_search = lambda emb, k, owner=None: [
            {"id": "record:unrelated-note-ahead", "title": "a", "kind": "record",
             "distance": 0.1, "text": "an unrelated claim not yet in force"},
            {"id": "record:quorum-note-retired", "title": "b", "kind": "record",
             "distance": 0.2, "text": q.node("record:quorum-note-retired", owner=self.OWNER,
                                           store=self.store)["node"]["title"]}]
        sem, _ = self._ids(query_embedding=[0.0, 0.0, 0.0, 1.0])
        self.assertIn("record:unrelated-note-ahead", sem, "의미 팔이 미래 시작을 감췄다")
        self.assertNotIn("record:quorum-note-retired", sem, "의미 팔이 폐기 기록을 되살렸다")

    def test_the_historical_switch_brings_the_retired_one_back(self):
        ids, _ = self._ids(historical=True)
        self.assertIn("record:quorum-note-retired", ids)
        self.assertEqual(len(ids), 3)

    def test_filtering_is_announced_rather_than_silent(self):
        _, res = self._ids()
        self.assertEqual(res.get("validity_filtered"), 1)
        self.assertIn("historical=true", res.get("validity_note") or "")

    def test_nothing_is_announced_when_nothing_was_hidden(self):
        _, res = self._ids(historical=True)
        self.assertIsNone(res.get("validity_filtered"))

    def test_brief_inherits_the_default_and_the_switch(self):
        out = q.brief("quorum settings for the cluster before the move",
                      owner=self.OWNER, store=self.store)
        self.assertNotEqual((out.get("node") or {}).get("id"),
                            "record:quorum-note-retired")
        back = q.brief("quorum settings for the cluster before the move",
                       owner=self.OWNER, store=self.store, historical=True)
        self.assertEqual((back.get("node") or {}).get("id"),
                         "record:quorum-note-retired")

    def test_a_direct_id_reference_is_not_filtered(self):
        out = q.brief("what does record:quorum-note-retired say",
                      owner=self.OWNER, store=self.store)
        self.assertEqual(out.get("status"), "resolved")
        self.assertEqual(out["node"]["id"], "record:quorum-note-retired")
        self.assertEqual(out.get("resolved_via"), "id")

    def test_other_kinds_carry_no_interval_and_are_never_hidden(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:quorum", "type": "concept", "title": "quorum settings"},
            {"id": "decision:quorum-three", "type": "decision",
             "title": "quorum settings are three"},
            {"id": "episode:2026-02-02-quorum-change", "type": "episode",
             "title": "quorum settings changed", "date": "2026-02-02"},
        ]}, store=self.store)
        ids, _ = self._ids()
        for nid in ("concept:quorum", "decision:quorum-three",
                    "episode:2026-02-02-quorum-change"):
            self.assertIn(nid, ids, f"{nid} 가 유효구간 필터에 걸렸다")


class TheFilterMustNotManufactureConfidence(ReadPathDefault):

    def setUp(self):
        super().setUp()
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:cache-policy-live", "type": "record",
             "title": "cache policy for the edge", "domain": "eng"},
            {"id": "record:cache-policy-retired", "type": "record",
             "title": "cache policy for the edge", "domain": "eng",
             "valid_from": "2025-01-01", "valid_until": "2026-01-01"},
        ]}, store=self.store)

    def test_a_tie_broken_only_by_the_filter_does_not_resolve(self):
        out = q.brief("cache policy for the edge", owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "choose",
                         "필터가 동점을 깨서 확신을 만들었다")
        self.assertIn("no longer current", out.get("validity_note") or "")

    def test_a_demoted_named_title_asks_back_with_the_rest_of_the_pool(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:cache-policy-notes", "type": "record",
             "title": "cache policy notes", "domain": "eng"},
        ]}, store=self.store)
        out = q.brief("cache policy for the edge", owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "choose")
        ids = [c["id"] for c in out["candidates"]]
        self.assertEqual(ids[0], "record:cache-policy-live")
        self.assertIn("record:cache-policy-notes", ids)

    def test_a_demoted_list_is_cut_to_the_exposure(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:edge-notes", "type": "record", "title": "edge notes",
             "domain": "eng"},
        ]}, store=self.store)
        with mock.patch.dict(os.environ, {"VINC_BRIEF_EXPOSE": "1"}):
            out = q.brief("cache policy edge", owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "choose")
        self.assertIn("no longer current", out.get("validity_note") or "")
        self.assertEqual([c["id"] for c in out["candidates"]], ["record:cache-policy-live"])

    def test_it_still_resolves_when_the_winner_is_clear_on_its_own(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:cache-policy-live-and-detailed", "type": "record",
             "title": "cache policy for the edge in detail", "domain": "eng"},
        ]}, store=self.store)
        out = q.brief("cache policy for the edge in detail",
                      owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "record:cache-policy-live-and-detailed")

    def test_the_historical_switch_brings_the_hidden_one_back_into_view(self):
        base = q.search("cache policy for the edge", owner=self.OWNER,
                        top_k=10, store=self.store)
        self.assertNotIn("record:cache-policy-retired",
                         [h["id"] for h in base["node_hits"]])
        self.assertTrue(base.get("validity_filtered"))
        both = q.search("cache policy for the edge", owner=self.OWNER,
                        top_k=10, store=self.store, historical=True)
        self.assertIn("record:cache-policy-retired",
                      [h["id"] for h in both["node_hits"]])
        self.assertIsNone(both.get("validity_filtered"))


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DecisionsAndDirectReadsCarryValidity(ReadPathDefault):

    def setUp(self):
        super().setUp()
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "decision:cache-policy-old", "type": "decision", "domain": "eng",
             "title": "cache policy is nightly",
             "props": {"valid_from": "2025-01-01", "valid_until": "2026-01-01",
                       "superseded_by": "decision:cache-policy-new"}},
            {"id": "decision:cache-policy-new", "type": "decision", "domain": "eng",
             "title": "cache policy is hourly", "props": {"valid_from": "2026-01-01"}},
            {"id": "decision:cache-policy-design", "type": "decision", "domain": "eng",
             "title": "cache policy design sketch"},
        ]}, store=self.store)

    def _hits(self, **kw):
        res = q.search("cache policy", owner=self.OWNER, top_k=10,
                       store=self.store, **kw)
        return [h["id"] for h in res.get("node_hits") or []], res

    def test_a_retired_decision_leaves_the_default_read_and_is_counted(self):
        ids, res = self._hits()
        self.assertNotIn("decision:cache-policy-old", ids, "props 의 구간을 안 읽었다")
        self.assertIn("decision:cache-policy-new", ids)
        self.assertIn("decision:cache-policy-design", ids, "미기재 결정을 걸렀다")
        self.assertEqual(res.get("validity_filtered"), 1)

    def test_the_historical_switch_brings_the_retired_decision_back(self):
        ids, res = self._hits(historical=True)
        self.assertIn("decision:cache-policy-old", ids)
        self.assertIsNone(res.get("validity_filtered"))

    def test_node_context_says_the_node_itself_is_historical(self):
        rec = q.node_context(owner=self.OWNER, node="record:quorum-note-retired",
                             store=self.store)
        self.assertEqual(rec["validity"], "historical")
        self.assertEqual(rec["valid_until"], "2026-01-01")
        dec = q.node_context(owner=self.OWNER, node="decision:cache-policy-old",
                             store=self.store)
        self.assertEqual(dec["validity"], "historical")
        self.assertEqual(dec["superseded_by"], "decision:cache-policy-new")
        live = q.node_context(owner=self.OWNER, node="decision:cache-policy-new",
                              store=self.store)
        self.assertEqual(live["validity"], "current")
        self.assertEqual(live["superseded_by"], "")

    def test_the_semantic_arm_does_not_bring_a_retired_node_back(self):
        fake = [{"id": "record:quorum-note-retired", "title": "x", "kind": "record",
                 "distance": 0.1},
                {"id": "decision:cache-policy-old", "title": "y", "kind": "decision",
                 "distance": 0.2},
                {"id": "decision:cache-policy-new", "title": "z", "kind": "decision",
                 "distance": 0.3}]
        self.store.node_vector_search = lambda emb, k, owner=None: list(fake)
        for hit in fake:
            hit["text"] = q.node(hit["id"], owner=self.OWNER, store=self.store)["node"]["title"]
        emb = [0.0, 0.0, 0.0, 1.0]
        res = q.search("cache policy", owner=self.OWNER, top_k=10, store=self.store,
                       query_embedding=emb)
        ids = [h["id"] for h in res.get("node_hits") or []]
        self.assertNotIn("record:quorum-note-retired", ids, "의미 팔이 폐기 기록을 되살렸다")
        self.assertNotIn("decision:cache-policy-old", ids, "의미 팔이 폐기 결정을 되살렸다")
        self.assertIn("decision:cache-policy-new", ids)
        self.assertEqual(res.get("validity_filtered"), 2,
                         "cache-policy-old(제목·의미 팔) + quorum-note-retired(의미 팔)")
        both = q.search("cache policy", owner=self.OWNER, top_k=10, store=self.store,
                        query_embedding=emb, historical=True)
        self.assertIn("decision:cache-policy-old", [h["id"] for h in both["node_hits"]])

    def test_brief_by_id_announces_the_retirement_and_the_successor(self):
        out = q.brief("decision:cache-policy-old", owner=self.OWNER, store=self.store)
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["resolved_via"], "id")
        self.assertEqual(out["node"]["validity"], "historical")
        self.assertIn("decision:cache-policy-new", out.get("validity_note") or "")
        fresh = q.brief("decision:cache-policy-new", owner=self.OWNER, store=self.store)
        self.assertEqual(fresh["node"]["validity"], "current")
        self.assertNotIn("validity_note", fresh)


if __name__ == "__main__":
    unittest.main()
