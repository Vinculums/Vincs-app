# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()

_ROWS = [
    {"id": "concept:web-vinc", "title": "웹 Vinc", "domain": "vinc/architecture"},
    {"id": "concept:doc.vinc.a.terms", "title": "vinc.a.terms", "domain": "vinc/governance"},
    {"id": "concept:doc.vinc.arch", "title": "vinc.arch", "domain": "vinc/architecture"},
    {"id": "concept:doc.vinc.d.graph", "title": "vinc.d.graph", "domain": "vinc/architecture"},
]


class MergeCandidateStructureTests(unittest.TestCase):

    def test_한_토큰_제목이_모든_제목의_부분집합이_되지_않는다(self):
        cands = q.merge_candidates(_ROWS, include_structural=True, limit=100)
        involved = [c for c in cands
                    if "concept:web-vinc" in (c["a_id"], c["b_id"])]
        self.assertEqual(involved, [], f"일반어 노드가 후보를 만들었다: {involved}")

    def test_문서_개념끼리는_기본으로_병합_후보가_아니다(self):
        rows = [{"id": "concept:doc.vinc.d.graph", "title": "vinc.d.graph", "domain": "d"},
                {"id": "concept:doc.vinc.d.graph-views", "title": "vinc.d.graph-views",
                 "domain": "d"}]
        det = q.merge_candidates_detail(rows)
        self.assertEqual(det["candidates"], [])
        self.assertEqual(det["suppressed"]["structural"], 1)
        back = q.merge_candidates(rows, include_structural=True)
        self.assertEqual(len(back), 1)

    def test_문서_개념과_그것이_비추는_주제_개념은_병합_후보가_아니다(self):
        rows = [{"id": "concept:view", "title": "View, the map surface", "domain": "vinc/design"},
                {"id": "concept:doc.vinc.spec.surface-view",
                 "title": "View, the map surface", "domain": "vinc/design"}]
        det = q.merge_candidates_detail(rows)
        self.assertEqual(det["candidates"], [],
                         "문서 미러가 주제 개념의 병합 후보로 올라왔다")
        self.assertEqual(det["suppressed"]["structural"], 1)
        back = q.merge_candidates(rows, include_structural=True)
        self.assertEqual(len(back), 1)
        self.assertEqual(back[0]["reason"], "exact_title")

    def test_주제_개념끼리는_계속_후보로_남는다(self):
        rows = [{"id": "concept:ipaas", "title": "iPaaS", "domain": "d"},
                {"id": "concept:ipaas-2", "title": "iPaaS", "domain": "d"}]
        det = q.merge_candidates_detail(rows)
        self.assertEqual(len(det["candidates"]), 1, det)
        self.assertEqual(det["suppressed"]["structural"], 0)

    def test_결정은_후보_소스에_아예_들어오지_않는다(self):
        import os
        import tempfile
        from store.config import load_config
        from store.backend import open_store
        keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
        keep = {k: os.environ.get(k) for k in keys}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
        os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        try:
            store.run("MERGE (d:Decision {decision_id:'decision:d45'}) SET "
                      "d.owner_id='u', d.title='Document canon (Chunk=SSoT)', d.domain='d'")
            store.run("MERGE (c:Concept {concept_id:'concept:chunk-ssot'}) SET "
                      "c.owner_id='u', c.title='Document canon (Chunk=SSoT)', c.domain='d'")
            out = q.suggest_merge_candidates(owner="u", store=store)
            self.assertTrue(out["executed"], out)
            self.assertEqual(out["candidates"], [],
                             "결정이 개념 병합 후보로 올라왔다 — 조회가 라벨을 안 가렸다")
            self.assertEqual(out["suppressed"]["structural"], 0)
        finally:
            store.close()
            for k, v in keep.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_부분집합_점수가_겹침에_따라_갈린다(self):
        rows = [{"id": "a", "title": "alpha beta gamma delta", "domain": "d"},
                {"id": "b", "title": "alpha beta gamma delta epsilon", "domain": "d"},
                {"id": "c", "title": "zeta", "domain": "d"},
                {"id": "d", "title": "zeta eta theta iota kappa", "domain": "d"}]
        by_pair = {(x["a_id"], x["b_id"]): x["score"] for x in q.merge_candidates(rows)}
        high, low = by_pair[("a", "b")], by_pair[("c", "d")]
        self.assertGreater(high, low, "겹침이 큰 쌍이 더 높아야 한다")
        self.assertGreaterEqual(low, 0.8)
        self.assertLessEqual(high, 1.0)

    def test_기각된_쌍은_다시_제안되지_않는다(self):
        rows = [{"id": "a", "title": "vector", "domain": "d"},
                {"id": "b", "title": "vector", "domain": "d"}]
        self.assertEqual(len(q.merge_candidates(rows)), 1)
        det = q.merge_candidates_detail(rows, rejected=[("b", "a")])
        self.assertEqual(det["candidates"], [])
        self.assertEqual(det["suppressed"]["rejected"], 1)

    def test_기각_키는_쌍의_순서를_타지_않는다(self):
        self.assertEqual(q.rejection_pair_key("u", "z", "a"),
                         q.rejection_pair_key("u", "a", "z"))
        self.assertNotEqual(q.rejection_pair_key("u1", "a", "z"),
                            q.rejection_pair_key("u2", "a", "z"))


class _EngineCase(unittest.TestCase):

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

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _ingest(self, owner, nodes, edges=()):
        from api import fragment as fr
        res = fr.merge_fragment(
            {"owner": owner,
             "nodes": [{"id": i, "type": "concept", "title": t, "domain": d, "tags": list(g)}
                       for i, t, d, g in nodes],
             "edges": [{"from": a, "type": "relates_to", "to": b} for a, b in edges]},
            store=self.store)
        self.assertTrue(res.get("executed", True), res)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class MergeRejectionE2E(_EngineCase):

    OWNER = "user:a"

    def _pairs(self, owner=None, **kw):
        res = q.suggest_merge_candidates(owner=owner or self.OWNER,
                                         store=self.store, **kw)
        self.assertTrue(res["executed"], res)
        return res

    def test_기각하면_사라지고_되돌리면_돌아온다(self):
        self._ingest(self.OWNER, [
            ("concept:ipaas", "iPaaS", "tech", []),
            ("concept:ipaas-2", "ipaas", "tech", []),
        ])
        before = self._pairs()
        self.assertEqual(before["count"], 1, before)
        self.assertEqual(before["suppressed"]["rejected"], 0)

        rej = q.reject_merge_pair(owner=self.OWNER, a_id="concept:ipaas-2",
                                  b_id="concept:ipaas", note="철자만 다른 별개",
                                  store=self.store)
        self.assertTrue(rej["executed"], rej)

        after = self._pairs()
        self.assertEqual(after["candidates"], [])
        self.assertEqual(after["suppressed"]["rejected"], 1)

        listed = q.list_merge_rejections(owner=self.OWNER, store=self.store)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["rejections"][0]["note"], "철자만 다른 별개")

        undo = q.reject_merge_pair(owner=self.OWNER, a_id="concept:ipaas",
                                   b_id="concept:ipaas-2", undo=True, store=self.store)
        self.assertTrue(undo["executed"], undo)
        self.assertEqual(self._pairs()["count"], 1)

    def test_기각은_멱등이다(self):
        self._ingest(self.OWNER, [("concept:x", "vector", "d", []),
                                  ("concept:y", "vector", "d", [])])
        for _ in range(3):
            r = q.reject_merge_pair(owner=self.OWNER, a_id="concept:x", b_id="concept:y",
                                    store=self.store)
            self.assertTrue(r["executed"], r)
        self.assertEqual(q.list_merge_rejections(owner=self.OWNER,
                                                 store=self.store)["count"], 1)

    def test_남의_기각이_내_제안을_지우지_못한다(self):
        self._ingest(self.OWNER, [("concept:a1", "vector", "d", []),
                                  ("concept:a2", "vector", "d", [])])
        self._ingest("user:b", [("concept:b1", "vector", "d", []),
                                ("concept:b2", "vector", "d", [])])
        q.reject_merge_pair(owner="user:b", a_id="concept:a1", b_id="concept:a2",
                            store=self.store)
        mine = self._pairs()
        self.assertEqual(mine["count"], 1, "남의 기각이 내 후보를 먹었다")
        self.assertEqual(mine["suppressed"]["rejected"], 0)
        self.assertEqual(q.list_merge_rejections(owner=self.OWNER,
                                                 store=self.store)["count"], 0)

    def test_owner_없는_기각은_거부된다(self):
        r = q.reject_merge_pair(owner="", a_id="a", b_id="b", store=self.store)
        self.assertFalse(r["executed"])
        self.assertIn("owner", r["error"])
        r2 = q.reject_merge_pair(owner="user:a", a_id="a", b_id="a", store=self.store)
        self.assertFalse(r2["executed"])

    def test_계정_삭제가_기각_기록도_지운다(self):
        self._ingest(self.OWNER, [("concept:p1", "vector", "d", []),
                                  ("concept:p2", "vector", "d", [])])
        q.reject_merge_pair(owner=self.OWNER, a_id="concept:p1", b_id="concept:p2",
                            store=self.store)
        self.assertEqual(q.list_merge_rejections(owner=self.OWNER,
                                                 store=self.store)["count"], 1)
        res = q.purge_owner(self.OWNER, store=self.store)
        self.assertTrue(res["executed"], res)
        self.assertIn("_MergeRejection", res["deleted"])
        self.assertEqual(res["deleted"]["_MergeRejection"], 1)
        self.assertEqual(q.list_merge_rejections(owner=self.OWNER,
                                                 store=self.store)["count"], 0)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class TieSignalE2E(_EngineCase):

    OWNER = "user:a"

    def _seed(self):
        self._ingest(self.OWNER, [
            ("concept:seed", "Seed", "d", ["core", "rare"]),
            ("concept:hub", "Hub", "d", ["core"]),
            ("concept:near", "Near", "d", ["core"]),
            ("concept:rare-mate", "Rare mate", "d", ["core", "rare"]),
            ("concept:plain1", "Plain one", "d", ["core"]),
            ("concept:plain2", "Plain two", "d", ["core"]),
            ("concept:plain3", "Plain three", "d", ["core"]),
        ], edges=[("concept:seed", "concept:hub"), ("concept:hub", "concept:near")])

    def _ties(self, node="concept:seed", limit=50):
        res = q.suggest_ties(owner=self.OWNER, node=node, limit=limit, store=self.store)
        self.assertTrue(res["executed"], res)
        return res

    def test_2홉_근접이_포화_태그를_이긴다(self):
        self._seed()
        res = self._ties()
        by_id = {s["id"]: s for s in res["suggestions"]}
        self.assertIn("concept:near", by_id)
        near, plain = by_id["concept:near"], by_id["concept:plain1"]
        self.assertGreater(near["score"], plain["score"])
        self.assertEqual(near["reason"], "shared_neighbors")
        self.assertEqual(near["signals"]["common_neighbors"], 1)
        self.assertEqual(near["shared_neighbors"], ["concept:hub"])
        self.assertEqual(res["suggestions"][0]["id"], "concept:near")

    def test_희소_태그가_포화_태그보다_무겁다(self):
        self._seed()
        by_id = {s["id"]: s for s in self._ties()["suggestions"]}
        mate, plain = by_id["concept:rare-mate"], by_id["concept:plain1"]
        self.assertEqual(mate["shared_tags"], ["core", "rare"])
        self.assertEqual(plain["shared_tags"], ["core"])
        self.assertGreater(mate["signals"]["tags"], plain["signals"]["tags"])
        self.assertEqual(plain["signals"]["tags"], 0.0)

    def test_점수에_해상도가_있다(self):
        self._seed()
        sug = self._ties()["suggestions"]
        self.assertGreaterEqual(len(sug), 5)
        self.assertGreaterEqual(len(set(s["score"] for s in sug)), 3,
                                f"점수가 뭉쳤다: {[(s['id'], s['score']) for s in sug]}")

    def test_산식과_절단을_응답이_말한다(self):
        self._seed()
        res = self._ties(limit=2)
        self.assertIn("common neighbors", res["formula"])
        self.assertEqual(len(res["suggestions"]), 2)
        self.assertTrue(res["truncated"])
        self.assertGreater(res["total"], 2)
        self.assertFalse(self._ties(limit=50)["truncated"])

    def test_기존_필드는_그대로다(self):
        self._seed()
        s = self._ties()["suggestions"][0]
        for k in ("id", "title", "domain", "shared_tags"):
            self.assertIn(k, s)
        self.assertIsInstance(s["shared_tags"], list)


if __name__ == "__main__":
    unittest.main()
