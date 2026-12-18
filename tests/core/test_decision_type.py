# -*- coding: utf-8 -*-
from __future__ import annotations

from contextlib import ExitStack

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag        # noqa: E402
from api import query as q              # noqa: E402
from api import sync                    # noqa: E402
from store import pkns                  # noqa: E402

OWNER = "user:dec"


def _fresh_store():
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
    keep = {k: os.environ.get(k) for k in keys}
    with ExitStack() as cleanup:
        cleanup.callback(_restore, keep)
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
        os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
        from store.backend import open_store
        from store.config import load_config
        cfg = load_config()
        store = open_store(cfg)
        cleanup.callback(store.close)
        store.provision(dim=cfg.embedding_dim)
        cleanup.pop_all()
        return store, keep


def _restore(keep):
    for k, v in keep.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


class DecisionEndToEnd(unittest.TestCase):
    def setUp(self):
        self.store, self._keep = _fresh_store()
        self.addCleanup(_restore, self._keep)
        self.addCleanup(self.store.close)
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:chunk-ssot", "type": "concept",
                 "title": "Chunk as the single source of truth", "domain": "vinc/engineering"},
                {"id": "concept:offline", "type": "concept",
                 "title": "Offline first", "domain": "vinc/engineering"},
                {"id": "decision:d45", "type": "decision",
                 "title": "Store the document canon in chunks",
                 "domain": "vinc/engineering", "tags": ["dec"],
                 "props": {"note": "supersedes the file mirror"}},
                {"id": "decision:d19", "type": "decision",
                 "title": "Ship share packs", "domain": "vinc/product"},
                {"id": "record:memo", "type": "record", "title": "Memo",
                 "domain": "vinc/engineering"},
                {"id": "episode:s1", "type": "episode", "title": "Session 1",
                 "domain": "vinc/engineering"},
            ],
            "edges": [
                {"from": "decision:d45", "to": "concept:chunk-ssot", "type": "about",
                 "evidence": "why the value is what it is", "confidence": 0.9},
                {"from": "decision:d45", "to": "decision:d19", "type": "derives_from"},
                {"from": "concept:offline", "to": "decision:d45", "type": "derives_from"},
                {"from": "record:memo", "to": "decision:d45", "type": "relates_to"},
                {"from": "episode:s1", "to": "decision:d45", "type": "about"},
            ],
        }, store=self.store)
        self.assertEqual([w for w in res.get("warnings") or [] if "decision:d19" not in w],
                         [], res.get("warnings"))
        self.assertEqual(res["merged"]["edges"]["created"], 5, res)

    def test_노드가_전용_테이블에_값과_함께_앉는다(self):
        rows = self.store.run(
            "MATCH (d:Decision) RETURN d.decision_id AS id, d.title AS t, "
            "d.domain AS dom, d.props AS p, d.owner_id AS o ORDER BY d.decision_id")
        self.assertEqual([r["id"] for r in rows], ["decision:d19", "decision:d45"])
        d45 = [r for r in rows if r["id"] == "decision:d45"][0]
        self.assertEqual(d45["dom"], "vinc/engineering")
        self.assertIn("supersedes", d45["p"] or "")
        self.assertEqual(d45["o"], OWNER)
        self.assertEqual(self.store.run("MATCH (e:Entity) RETURN count(e) AS c")[0]["c"], 0,
                         "결정이 개방층 캐리어로 샜다 — domain·props 가 유실된다")

    def test_다섯_엣지가_제_라벨로_저장된다(self):
        got = {}
        for rel, a, b in (("ABOUT", "Decision", "Concept"),
                          ("DERIVES_FROM", "Decision", "Decision"),
                          ("DERIVES_FROM", "Concept", "Decision"),
                          ("ATTACHES_TO", "Record", "Decision"),
                          ("ABOUT", "Episode", "Decision")):
            n = self.store.run(f"MATCH (:{a})-[r:{rel}]->(:{b}) RETURN count(r) AS c")
            got[(rel, a, b)] = int(n[0]["c"]) if n else 0
        self.assertEqual(set(got.values()), {1}, got)
        ev = self.store.run("MATCH (:Decision)-[r:ABOUT]->(:Concept) "
                            "RETURN r.evidence AS e, r.confidence AS c")
        self.assertEqual(ev[0]["e"], "why the value is what it is")
        self.assertAlmostEqual(float(ev[0]["c"]), 0.9)

    def test_relates_to_는_결정에_거부되고_이유를_말한다(self):
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [{"id": "decision:d45", "type": "decision", "title": "D45"},
                      {"id": "concept:offline", "type": "concept", "title": "Offline"}],
            "edges": [{"from": "decision:d45", "to": "concept:offline",
                       "type": "relates_to"}],
        }, store=self.store)
        self.assertTrue(res.get("partial"))
        joined = " ".join(res["warnings"])
        self.assertIn("relates_to is concept", joined)
        self.assertIn("about", joined)
        self.assertIn(frag._ERR_DISALLOWED_PAIR, joined)
        self.assertEqual(
            int(self.store.run("MATCH (:Decision)-[r:RELATED_TO]->() "
                               "RETURN count(r) AS c")[0]["c"]), 0)

    def test_진단이_결정을_보고_죽지_않는다(self):
        diag = q.component_diagnosis(owner=OWNER, store=self.store)
        if not diag["executed"]:
            note = str(diag.get("note") or "")
            self.assertNotIn("Binder", note,
                             f"투영이 깨졌다(확장 부재가 아니다): {note}")
            self.assertNotIn("not projected", note, f"투영 누락: {note}")
            self.skipTest(f"algo 확장 미가용: {note}")
        members = {m for c in diag["components"] for m in c["members"]}
        self.assertIn("decision:d45", members | set(diag["orphans"]),
                      "결정이 컴포넌트에도 고아에도 없다 — id 열이 None 으로 떨어졌다")
        com = q.communities(owner=OWNER, store=self.store)
        self.assertTrue(com["executed"], com.get("note"))

    def test_시드_접두사가_Entity_로_새지_않는다(self):
        self.assertEqual(q._seed_table("decision:d45"), ("Decision", "decision_id"))

    def test_축_플랜이_결정을_kind_로_싣는다(self):
        plan = q.decision_rows_plan(owner=OWNER)
        rows = q.execute(plan, None, store=self.store).get("rows", [])
        self.assertEqual([r["id"] for r in rows], ["decision:d45"])
        self.assertEqual(rows[0]["kind"], "decision")
        self.assertEqual(rows[0]["target"], "concept:chunk-ssot")
        self.assertIn(q.decision_rows_plan, q._GRAPH_AXIS_PLANS)

    def test_동기화가_결정과_그_엣지를_나른다(self):
        out = sync.export_delta(owner=OWNER, since=0,
                                domains=["vinc/engineering", "vinc/product"],
                                store=self.store)
        self.assertTrue(out["executed"], out)
        ids = {n["id"] for n in out["nodes"]}
        self.assertIn("decision:d45", ids)
        self.assertIn("decision:d19", ids)
        self.assertEqual({n["type"] for n in out["nodes"] if n["id"].startswith("decision:")},
                         {"decision"})
        d45 = [n for n in out["nodes"] if n["id"] == "decision:d45"][0]
        self.assertEqual(d45["props"].get("note"), "supersedes the file mirror")
        edges = {(e["from"], e["type"], e["to"]) for e in out["edges"]}
        self.assertIn(("decision:d45", "about", "concept:chunk-ssot"), edges)
        self.assertIn(("decision:d45", "derives_from", "decision:d19"), edges)
        self.assertIn(("concept:offline", "derives_from", "decision:d45"), edges)

        other, keep2 = _fresh_store()
        try:
            got = sync.apply_delta(owner=OWNER, bundle=out, store=other)
            self.assertTrue(got.get("executed"), got)
            self.assertEqual(
                [r["id"] for r in other.run(
                    "MATCH (d:Decision) RETURN d.decision_id AS id ORDER BY d.decision_id")],
                ["decision:d19", "decision:d45"],
                f"받는 기기에 결정이 안 앉았다 — apply 어휘 누락: {got.get('warnings')}")
            self.assertEqual(
                int(other.run("MATCH (:Decision)-[r:ABOUT]->(:Concept) "
                              "RETURN count(r) AS c")[0]["c"]), 1)
        finally:
            other.close()
            _restore(keep2)
            _restore(self._keep)

    def test_결정_엣지_삭제가_실제로_지운다(self):
        res = q.delete_edge("decision:d45", "about", "concept:chunk-ssot",
                            owner=OWNER, store=self.store)
        self.assertTrue(res["executed"] and res["found"], res)
        self.assertEqual(res["deleted"]["edges"], 1)
        left = self.store.run("MATCH (:Decision)-[r:ABOUT]->(:Concept) RETURN count(r) AS c")
        self.assertEqual(int(left[0]["c"]), 0)

    def test_노드_삭제가_거부되지_않는다(self):
        res = q.delete_node("decision:d19", owner=OWNER, store=self.store)
        self.assertTrue(res["executed"] and res["found"], res)
        self.assertEqual(res["deleted"]["node"], 1)

    def test_스텁_재전송이_제목을_파괴하지_않는다(self):
        d45 = pkns.key(OWNER, "decision:d45")
        before = self.store.run(
            "MATCH (d:Decision) WHERE d.decision_id = $i RETURN d.title AS t",
            {"i": d45})[0]["t"]
        self.assertTrue(before and not before.startswith("decision:"), before)
        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "decision:d45", "type": "decision"},
            {"id": "concept:offline", "type": "concept"},
        ], "edges": [{"from": "decision:d45", "to": "concept:offline",
                      "type": "about"}]}, store=self.store)
        self.assertTrue(res.get("executed"), res)
        after = self.store.run(
            "MATCH (d:Decision) WHERE d.decision_id = $i RETURN d.title AS t",
            {"i": d45})[0]["t"]
        self.assertEqual(after, before, "스텁 재전송이 제목을 덮어썼다")
        c_after = self.store.run(
            "MATCH (c:Concept) WHERE c.concept_id = $i RETURN c.title AS t",
            {"i": pkns.key(OWNER, "concept:offline")})[0]["t"]
        self.assertEqual(c_after, "Offline first", "개념 제목도 같은 경로로 부서진다")
        frag.merge_fragment({"owner": OWNER,
                             "nodes": [{"id": "decision:brand-new", "type": "decision"}]},
                            store=self.store)
        fresh = self.store.run("MATCH (d:Decision) WHERE d.decision_id = $i "
                               "RETURN d.title AS t",
                               {"i": pkns.key(OWNER, "decision:brand-new")})[0]["t"]
        self.assertEqual(fresh, "decision:brand-new")

    def test_사용자_도구_전부가_결정을_본다(self):
        D = "decision:d45"
        checks = {
            "search": lambda: q.search("document canon chunks", owner=OWNER,
                                       store=self.store),
            "neighbors(결정에서)": lambda: q.neighbors(D, owner=OWNER, store=self.store),
            "neighbors(개념에서)": lambda: q.neighbors("concept:chunk-ssot", owner=OWNER,
                                                  store=self.store),
            "graph(결정 시드)": lambda: q.graph(seed=D, owner=OWNER, depth=2,
                                            store=self.store),
            "shortest_path": lambda: q.shortest_path("concept:offline", D, owner=OWNER,
                                                     store=self.store),
            "node_context": lambda: q.node_context(owner=OWNER, node=D, store=self.store),
            "suggest_ties": lambda: q.suggest_ties(owner=OWNER, node=D, store=self.store),
        }
        missing = []
        for name, fn in checks.items():
            try:
                out = str(fn())
            except Exception as exc:                      # noqa: BLE001
                missing.append(f"{name}: {type(exc).__name__}: {exc}")
                continue
            if D not in out and "Store the document canon" not in out:
                missing.append(f"{name}: 결정이 응답에 없다 — {out[:120]}")
        self.assertEqual(missing, [], "결정이 안 보이는 도구:\n  " + "\n  ".join(missing))

        doms = q.domains(owner=OWNER, store=self.store)
        rows = {r["domain"]: r for r in doms["rows"]}
        self.assertEqual(rows["vinc/engineering"]["decisions"], 1, doms)
        self.assertEqual(rows["vinc/product"]["decisions"], 1, doms)
        self.assertIn("decisions", rows["vinc/engineering"])
        self.assertIn("vinc/product", q.domain_names(owner=OWNER, store=self.store))

    def test_about_없는_결정은_적재_시점에_경고를_받는다(self):
        def _orphans(res):
            return [w for w in res.get("warnings") or [] if "has no 'about' edge" in w]

        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "decision:d-linked", "type": "decision", "title": "Linked"},
            {"id": "concept:offline", "type": "concept"},
        ], "edges": [{"from": "decision:d-linked", "to": "concept:offline",
                      "type": "about"}]}, store=self.store)
        self.assertEqual(_orphans(res), [], res)

        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "decision:d-orphan", "type": "decision", "title": "Orphan"},
        ]}, store=self.store)
        self.assertEqual(len(_orphans(res)), 1, res)
        self.assertIn("decision:d-orphan", _orphans(res)[0])
        self.assertIn("vinc_decide", _orphans(res)[0])
        self.assertNotIn("partial", res)

        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "decision:d-linked", "type": "decision", "tags": ["x"]},
        ]}, store=self.store)
        self.assertEqual(_orphans(res), [], res)

        res = frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "concept:offline", "type": "concept"}]}, store=self.store)
        self.assertEqual(_orphans(res), [], res)

    def test_문서가_결정을_언급하면_링크가_생긴다(self):
        from engines.mentions_link import link_mentions
        from store import pkns
        self.store.run(
            "MERGE (c:Chunk {chunk_id:$cid}) SET c.owner_id=$o, c.doc_id=$did, "
            "c.text='We decided to store the document canon in chunks.', "
            "c.source_file='doc1.md'",
            {"cid": pkns.key(OWNER, "ck1"), "did": pkns.key(OWNER, "doc1"), "o": OWNER})
        stats = link_mentions(self.store, owner=OWNER)
        self.assertGreater(stats["links"], 0, stats)
        n = self.store.run("MATCH (:Chunk)-[m:MENTIONS]->(:Decision) RETURN count(m) AS c")
        self.assertGreaterEqual(int(n[0]["c"]), 1,
                                "문서가 결정을 언급했는데 링크가 안 생겼다")


if __name__ == "__main__":
    unittest.main()
