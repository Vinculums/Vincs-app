# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag        # noqa: E402
from store import pkns                  # noqa: E402

A = "user:alice"
B = "user:bob"


def _fresh_store():
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
    keep = {k: os.environ.get(k) for k in keys}
    os.environ["MEMORY_STORE_BACKEND"] = "embedded"
    os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
    os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    return store, keep


def _restore(keep):
    for k, v in keep.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


try:
    _s, _k = _fresh_store()
    _s.close()
    _restore(_k)
    _ENGINE = True
except Exception:            # noqa: BLE001 — 드라이버 미설치 환경은 skip
    _ENGINE = False


@unittest.skipUnless(_ENGINE, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class EdgeTenancyTests(unittest.TestCase):

    def setUp(self):
        self.store, self._keep = _fresh_store()

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def _rev(self, nid: str, owner: str) -> tuple[int, int]:
        rows = self.store.run(
            "MATCH (n:Concept) WHERE n.concept_id = $id "
            "RETURN n.rev AS rev, n.sync_seq AS seq", {"id": pkns.key(owner, nid)})
        self.assertTrue(rows, f"{nid} 가 없다")
        return int(rows[0].get("rev") or 0), int(rows[0].get("seq") or 0)


    def _ingest_edges(self, edges):
        return frag.merge_fragment({"owner": A, "nodes": [
            {"id": "concept:t", "type": "concept", "title": "T"},
            {"id": "record:t", "type": "record", "title": "R"},
            {"id": "episode:t", "type": "episode", "title": "E", "date": "2026-08-30"},
            {"id": "bridge:t", "type": "bridge", "title": "B"},
        ], "edges": edges}, store=self.store)

    def test_record_edge_evidence_is_stored_since_v16(self):
        r = self._ingest_edges([{"from": "record:t", "to": "concept:t",
                                 "type": "relates_to",
                                 "evidence": "이 문장은 이제 보관된다.",
                                 "confidence": 0.7}])
        self.assertEqual(r["merged"]["edges"]["created"], 1, r)
        self.assertEqual([w for w in r["warnings"] if "not stored" in w], [])
        self.assertFalse(r.get("partial"), r)
        rows = self.store.run(
            "MATCH (:Record)-[x:ATTACHES_TO]->(:Concept) "
            "RETURN x.type AS t, x.evidence AS ev, x.confidence AS cf")
        self.assertEqual(rows[0]["t"], "relates_to")
        self.assertEqual(rows[0]["ev"], "이 문장은 이제 보관된다.")
        self.assertAlmostEqual(float(rows[0]["cf"]), 0.7)

    def test_confidence_is_named_too_and_bridge_edges_are_covered(self):
        r = self._ingest_edges([{"from": "bridge:t", "to": "concept:t",
                                 "type": "connects_via",
                                 "evidence": "사라진다", "confidence": 0.5}])
        hits = [w for w in r["warnings"] if "not stored on CONNECTS" in w]
        self.assertEqual(len(hits), 1, r["warnings"])
        self.assertIn("evidence and confidence", hits[0])

    def test_a_relation_that_has_the_column_stays_silent_and_stores(self):
        r = self._ingest_edges([{"from": "episode:t", "to": "concept:t",
                                 "type": "about", "evidence": "이건 보관된다.",
                                 "confidence": 0.9}])
        self.assertEqual([w for w in r["warnings"] if "not stored" in w], [])
        rows = self.store.run(
            "MATCH (e:Episode)-[x:ABOUT]->(c:Concept) RETURN x.evidence AS ev")
        self.assertEqual(rows[0]["ev"], "이건 보관된다.")

    def test_no_warning_when_the_author_sent_nothing(self):
        r = self._ingest_edges([{"from": "record:t", "to": "concept:t",
                                 "type": "relates_to"}])
        self.assertEqual([w for w in r["warnings"] if "not stored" in w], [])

    def test_cross_tenant_edge_leaves_victim_rev_and_tombstone_alone(self):
        r = frag.merge_fragment({
            "owner": B,
            "nodes": [{"id": "concept:bx", "type": "concept", "title": "BX"},
                      {"id": "concept:by", "type": "concept", "title": "BY"}],
        }, store=self.store)
        self.assertTrue(r["executed"], r)
        before_x = self._rev("concept:bx", B)
        before_y = self._rev("concept:by", B)
        bkey = pkns.ekey(B, "concept:bx", "RELATED_TO", "concept:by")

        self.store.run(
            "MERGE (t:_EdgeTombstone {ekey: $k}) SET t.src = $s, t.rel = 'RELATED_TO', "
            "t.dst = $d, t.owner_id = $o, t.deleted_at = '2026-01-01T00:00:00Z', "
            "t.sync_seq = 1, t.origin = 'local'",
            {"k": bkey, "s": "concept:bx", "d": "concept:by", "o": B})

        r2 = frag.merge_fragment({
            "owner": A,
            "nodes": [{"id": "concept:bx", "type": "concept", "title": "BX"},
                      {"id": "concept:by", "type": "concept", "title": "BY"}],
            "edges": [{"from": "concept:bx", "to": "concept:by", "type": "relates_to"}],
        }, store=self.store)
        self.assertTrue(r2["executed"], r2)

        if not pkns.enabled():
            self.assertTrue(
                any("owned by another tenant" in w for w in r2.get("warnings") or []),
                r2.get("warnings"))

        self.assertEqual(self._rev("concept:bx", B), before_x, "B 의 rev/seq 가 올라갔다")
        self.assertEqual(self._rev("concept:by", B), before_y, "B 의 rev/seq 가 올라갔다")

        ts = self.store.run(
            "MATCH (t:_EdgeTombstone) WHERE t.ekey = $k RETURN count(t) AS c",
            {"k": bkey})
        self.assertEqual(int(ts[0]["c"]), 1, "남의 엣지 툼스톤이 지워졌다(삭제 취소)")

    def test_same_owner_still_stamps_and_cancels_its_own_tombstone(self):
        frag.merge_fragment({
            "owner": A,
            "nodes": [{"id": "concept:ax", "type": "concept", "title": "AX"},
                      {"id": "concept:ay", "type": "concept", "title": "AY"}],
        }, store=self.store)
        before = self._rev("concept:ax", A)
        akey = pkns.ekey(A, "concept:ax", "RELATED_TO", "concept:ay")
        self.store.run(
            "MERGE (t:_EdgeTombstone {ekey: $k}) SET t.src = $s, t.rel = 'RELATED_TO', "
            "t.dst = $d, t.owner_id = $o, t.deleted_at = '2026-01-01T00:00:00Z', "
            "t.sync_seq = 1, t.origin = 'local'",
            {"k": akey, "s": "concept:ax", "d": "concept:ay", "o": A})

        frag.merge_fragment({
            "owner": A,
            "nodes": [{"id": "concept:ax", "type": "concept", "title": "AX"},
                      {"id": "concept:ay", "type": "concept", "title": "AY"}],
            "edges": [{"from": "concept:ax", "to": "concept:ay", "type": "relates_to"}],
        }, store=self.store)

        self.assertGreater(self._rev("concept:ax", A)[0], before[0],
                           "자기 노드가 스탬프 안 됐다")
        ts = self.store.run(
            "MATCH (t:_EdgeTombstone) WHERE t.ekey = $k RETURN count(t) AS c",
            {"k": akey})
        self.assertEqual(int(ts[0]["c"]), 0, "자기 툼스톤이 상쇄되지 않았다")

    def test_edge_to_skipped_node_is_not_counted_as_created(self):
        r = frag.merge_fragment({
            "owner": A,
            "nodes": [{"id": "concept:ok", "type": "concept", "title": "OK"},
                      {"id": "policy:no-title", "type": "policy"}],
            "edges": [{"from": "policy:no-title", "to": "concept:ok", "type": "relates_to"}],
        }, store=self.store)
        self.assertTrue(r["executed"], r)
        self.assertEqual(r["merged"]["nodes"]["created"], 1, r)
        self.assertEqual(r["merged"]["edges"]["created"], 0,
                         f"들어가지도 않은 노드로 향하는 엣지를 created 로 셌다: {r}")
        self.assertTrue(r.get("partial"), r)
        ws = r.get("warnings") or []
        self.assertTrue(any("title required" in w for w in ws), ws)
        self.assertTrue(any("declared but did not merge" in w for w in ws), ws)

    def _plant(self, owner: str, a: str, b: str) -> tuple[str, str]:
        ka, kb = pkns.key(owner, a), pkns.key(owner, b)
        for nid, title in ((ka, a), (kb, b)):
            self.store.run(
                "MERGE (n:Concept {concept_id: $id}) SET n.title = $t, "
                "n.owner_id = $o, n.rev = 1, n.sync_seq = 1, n.updated_at = 'x'",
                {"id": nid, "t": title, "o": owner})
        self.store.run(
            "MERGE (t:_EdgeTombstone {ekey: $k}) SET t.src = $a, t.rel = 'RELATED_TO', "
            "t.dst = $b, t.owner_id = $o, t.deleted_at = 'x', t.sync_seq = 1, "
            "t.origin = 'local'",
            {"k": pkns.ekey(owner, a, "RELATED_TO", b), "a": a, "b": b, "o": owner})
        return ka, kb

    _ENDS = (("Concept", "concept_id"), ("Concept", "concept_id"))

    def test_stamp_endpoints_scoped_skips_foreign_nodes_and_tombstone(self):
        self._plant(B, "concept:fa", "concept:fb")
        before = self._rev("concept:fa", B)
        ws: list[str] = []
        frag._stamp_edge_endpoints(self.store, "RELATED_TO", self._ENDS,
                                   pkns.key(A, "concept:fa"), pkns.key(A, "concept:fb"),
                                   A, osc=True, warnings=ws)
        self.assertEqual(self._rev("concept:fa", B), before, "남의 rev 를 올렸다")
        ts = self.store.run("MATCH (t:_EdgeTombstone) WHERE t.ekey = $k RETURN count(t) AS c",
                            {"k": pkns.ekey(B, "concept:fa", "RELATED_TO", "concept:fb")})
        self.assertEqual(int(ts[0]["c"]), 1, "남의 툼스톤을 지웠다(삭제 취소)")
        self.assertTrue(any("not yours" in w for w in ws), ws)

    def test_stamp_endpoints_unscoped_still_stamps_everything(self):
        ka, kb = self._plant(B, "concept:ua", "concept:ub")
        before = self._rev("concept:ua", B)
        frag._stamp_edge_endpoints(self.store, "RELATED_TO", self._ENDS,
                                   ka, kb, A, osc=False)
        self.assertGreater(self._rev("concept:ua", B)[0], before[0])
        ts = self.store.run("MATCH (t:_EdgeTombstone) WHERE t.ekey = $k RETURN count(t) AS c",
                            {"k": pkns.ekey(B, "concept:ua", "RELATED_TO", "concept:ub")})
        self.assertEqual(int(ts[0]["c"]), 1 if pkns.enabled() else 0)

    def test_edge_exists_scoped_does_not_see_a_foreign_edge(self):
        ka, kb = self._plant(B, "concept:ea", "concept:eb")
        self.store.run("MATCH (a:Concept), (b:Concept) WHERE a.concept_id = $a "
                       "AND b.concept_id = $b MERGE (a)-[:RELATED_TO]->(b)",
                       {"a": ka, "b": kb})
        self.assertTrue(frag._edge_exists(self.store, "RELATED_TO", self._ENDS, ka, kb))
        self.assertFalse(
            frag._edge_exists(self.store, "RELATED_TO", self._ENDS,
                              pkns.key(A, "concept:ea"), pkns.key(A, "concept:eb"),
                              owner=A, osc=True),
            "owner 스코프인데 남의 엣지를 '이미 있다'로 읽었다")

    def test_skipped_endpoint_warning_is_rolled_up_not_per_edge(self):
        nodes = [{"id": "concept:hub", "type": "concept", "title": "H"},
                 {"id": "policy:bad", "type": "policy"}]
        edges = [{"from": "policy:bad", "to": "concept:hub", "type": "relates_to"}] * 40
        r = frag.merge_fragment({"owner": A, "nodes": nodes, "edges": edges},
                                store=self.store)
        rolled = [w for w in (r.get("warnings") or []) if "did not merge" in w]
        self.assertEqual(len(rolled), 1, f"이유당 한 줄이어야 한다: {rolled}")
        self.assertIn("40 edge(s) skipped", rolled[0])


if __name__ == "__main__":
    unittest.main()
