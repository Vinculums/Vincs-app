# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _pkseed import _seed  # noqa: E402  (스토어 직접 시드용 — tests/_pkseed.py)
from store.lexical import lex_text  # noqa: E402  (직접 심는 청크도 put_doc 처럼 lex 를 쓴다)


_DRIVER, _NAME = import_driver()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class EmbeddedE2E(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {
            "MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
            "MEMORY_EMBEDDING_MODEL": "local-en",
        }.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_provision_renders_node_tables(self):
        from store.config import load_config
        from store.backend import open_store
        store = open_store(load_config())
        self.assertIsNotNone(store)
        stmts = store.provision(dim=load_config().embedding_dim)
        self.assertTrue(any("CREATE NODE TABLE Episode" in s for s in stmts))
        store.close()

    def test_write_tenancy_2owner_scoped(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)

        def ingest(owner, nid, title="x"):
            frag.merge_fragment(
                {"owner": owner, "nodes": [{"id": nid, "type": "concept", "title": title}],
                 "edges": []}, store=store)

        def exists(nid, owner="user:A"):
            r = store.run("MATCH (c:Concept) WHERE c.concept_id = $id RETURN count(c) AS c",
                          {"id": pkns.key(owner, nid)})
            return bool(r and r[0]["c"])

        ingest("user:A", "concept:shared", "A owns")
        ingest("user:B", "concept:bonly", "B owns")

        r = q.delete_node("concept:shared", owner="user:B", store=store)
        self.assertIs(r.get("found"), False)
        self.assertTrue(exists("concept:shared"))
        r = q.delete_node("concept:shared", owner="user:A", store=store)
        self.assertTrue(r.get("found") and r.get("deleted"))
        self.assertFalse(exists("concept:shared"))

        out = frag.merge_fragment(
            {"owner": "user:A",
             "nodes": [{"id": "concept:bonly", "type": "concept", "title": "HIJACK"}], "edges": []},
            store=store)
        row = store.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                        "RETURN c.owner_id AS o, c.title AS t",
                        {"i": pkns.key("user:B", "concept:bonly")})[0]
        self.assertEqual(row["o"], "user:B")
        self.assertNotEqual(row["t"], "HIJACK")
        if not pkns.enabled():
            self.assertTrue(any("another tenant" in str(w)
                                for w in (out.get("warnings") or [])))

        ingest("user:A", "concept:a1")
        ingest("user:A", "concept:a2")
        r = q.merge_nodes("concept:a1", "concept:a2", owner="user:B", store=store)
        self.assertIs(r.get("found"), False)
        self.assertTrue(exists("concept:a2"))
        r = q.merge_nodes("concept:a1", "concept:a2", owner="user:A", store=store)
        self.assertTrue(r.get("found"))
        self.assertFalse(exists("concept:a2"))
        store.close()

    def test_recall_engine_write_and_query_roundtrip(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.recall_ingest import merge_episode
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        ep = {
            "episode_id": "s1", "title": "Refund policy session",
            "date": "2026-07-04", "owner_id": "user:weg1456",
            "tenant_id": "tenant:local", "domain": "billing",
            "workspace": "planning", "mode": "advisor",
            "summary": "discussed refunds", "completed_items": ["refund flow"],
            "patterns": ["p1", "p2"], "source_file": "recall/s1.md",
        }
        with store.session() as session:
            merge_episode(session, ep)
            merge_episode(session, ep)
        store.close()

        res = q.recall(owner="user:weg1456", domain="billing")
        self.assertTrue(res["executed"])
        self.assertEqual(len(res["rows"]), 1, "MERGE 멱등 실패(2회 적재→1행 기대)")
        self.assertEqual(res["rows"][0]["title"], "Refund policy session")

    def test_preference_recall_ranks_on_embedded(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.recall_ingest import merge_episode
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        base = {"date": "2026-07-01", "tenant_id": "t", "workspace": "w",
                "mode": "m", "summary": "s", "completed_items": [],
                "patterns": [], "source_file": "f"}
        with store.session() as s:
            merge_episode(s, {**base, "episode_id": "plain", "title": "plain",
                              "owner_id": "u", "domain": "d", "date": "2026-07-03"})
            merge_episode(s, {**base, "episode_id": "pinned", "title": "pinned",
                              "owner_id": "u", "domain": "d"})
            _seed(s.run, "MATCH (e:Episode {episode_id:$i}) "
                  "SET e.pinned=true, e.access_count=10",
                  i=pkns.key("u", "pinned"))
        store.close()

        r = q.recall(owner="u", rank="preference")
        self.assertTrue(r["executed"])
        self.assertEqual(r["rows"][0]["id"], "pinned")
        self.assertGreater(r["rows"][0]["score"], r["rows"][1]["score"])

    def test_graph_query_uses_label_on_embedded(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid, dom in [("a", "math"), ("b", "math"), ("iso", "art")]:
                _seed(s.run, f"MERGE (n:Concept {{concept_id:'{cid}'}}) "
                      f"SET n.title='{cid}', n.owner_id='u', n.domain='{dom}'")
            _seed(s.run, "MATCH (a:Concept{concept_id:'a'}), (b:Concept{concept_id:'b'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
        store.close()

        g = q.graph(owner="u")
        self.assertTrue(g["executed"])
        concepts = [n for n in g["nodes"] if not n["id"].startswith("domain:")]
        self.assertEqual(len(concepts), 3)
        self.assertEqual(len(g["edges"]), 1)
        self.assertEqual(g["edges"][0]["type"], "RELATED_TO")

    def test_memory_relation_tables_usable(self):
        from store.config import load_config
        from store.backend import open_store

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            _seed(s.run, "MERGE (a:Concept {concept_id:'c1'}) SET a.title='A'")
            _seed(s.run, "MERGE (b:Concept {concept_id:'c2'}) SET b.title='B'")
            for rel in ("PREREQUISITE_OF", "DERIVES_FROM", "RELATED_TO"):
                _seed(s.run, f"MATCH (a:Concept {{concept_id:'c1'}}), "
                      f"(b:Concept {{concept_id:'c2'}}) MERGE (a)-[:{rel}]->(b)")
            _seed(s.run, "MERGE (br:Bridge {bridge_id:'br1'}) SET br.title='X'")
            _seed(s.run, "MERGE (d:Domain {name:'art'})")
            _seed(s.run, "MATCH (br:Bridge {bridge_id:'br1'}), (d:Domain {name:'art'}) "
                  "MERGE (br)-[:CROSSES]->(d)")
            _seed(s.run, "MATCH (br:Bridge {bridge_id:'br1'}), (c:Concept {concept_id:'c1'}) "
                  "MERGE (br)-[r:CONNECTS {role:'input'}]->(c)")
        rows = store.run("MATCH (a:Concept)-[r]->(b:Concept) "
                         "RETURN count(r) AS c")
        store.close()
        self.assertEqual(rows[0]["c"], 3)

    def test_tag_set_union_on_embedded(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.recall_ingest import merge_episode
        from api import preference as pref
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            merge_episode(s, {"episode_id": "t1", "title": "T", "date": "2026-07-01",
                              "owner_id": "u", "tenant_id": "t", "domain": "d",
                              "workspace": "w", "mode": "m", "summary": "s",
                              "completed_items": [], "patterns": [], "source_file": "f"})
        store.close()

        pref.tag("t1", tags=["billing", "kr"], owner="u")
        pref.tag("t1", tags=["kr", "refund"], owner="u")
        r = q.recall(owner="u")
        row = next(x for x in r["rows"] if x["id"] == "t1")
        self.assertEqual(set(row["tags"]), {"billing", "kr", "refund"})
        self.assertEqual(len(row["tags"]), 3)

    def test_decide_traversal_on_embedded(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("a", "b", "c"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$t, "
                      "n.owner_id='u'", id=cid, t=cid)
            for src, dst in (("a", "b"), ("b", "c"), ("c", "a")):
                _seed(s.run, "MATCH (x:Concept{concept_id:$s}),(y:Concept{concept_id:$t}) "
                      "MERGE (x)-[:RELATED_TO]->(y)", s=src, t=dst)
        store.close()

        r = q.decide("a", depth=4, owner="u")
        self.assertTrue(r["executed"], r.get("note"))
        self.assertTrue(r["found"])
        self.assertGreater(len(r["nodes"]), 0)
        self.assertGreater(len(r["edges"]), 0)

    def test_vector_and_fts_search(self):
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        store = open_store(cfg)
        self.assertIsNotNone(store)
        store.provision(dim=4)
        with store.session() as s:
            for cid, txt, emb in [
                ("a", "refund policy billing", [1.0, 0.1, 0.0, 0.0]),
                ("b", "login oauth flow", [0.0, 1.0, 0.1, 0.0]),
                ("c", "refund dispute", [0.9, 0.2, 0.0, 0.0])]:
                _seed(s.run, "MERGE (c:Chunk {chunk_id:$id}) SET c.text=$t, c.lex=$l", id=cid, t=txt,
                      l=lex_text(txt))
                _seed(s.run, "MERGE (v:ChunkVec {vec_id:$vid}) SET v.chunk_id=$id, "
                      "v.doc_id='d', v.owner_id='', v.seq=0, v.embedding=$e",
                      vid=f"{cid}#000", id=cid, e=emb)
        try:
            store.build_search_indexes(dim=4)
        except RuntimeError as exc:
            store.close()
            self.skipTest(f"검색 확장 미가용({store.driver_name}) — §9 번들 필요: {exc}")
        v = store.vector_search([1.0, 0.0, 0.0, 0.0], top_k=2)
        f = store.fulltext_search("refund", top_k=3)
        store.close()
        self.assertEqual(v[0]["id"], "a")
        self.assertEqual({r["id"] for r in f}, {"a", "c"})

    def test_두_팔_다_owner_필터로_실제로_돈다(self):
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        store = open_store(cfg)
        self.assertIsNotNone(store)
        store.provision(dim=4)
        with store.session() as s:
            for cid, txt, emb, own in [
                ("u1a", "refund policy billing", [1.0, 0.1, 0.0, 0.0], "u1"),
                ("u2a", "refund policy billing", [1.0, 0.1, 0.0, 0.0], "u2")]:
                _seed(s.run, "MERGE (c:Chunk {chunk_id:$id}) SET c.text=$t, c.lex=$l, c.owner_id=$o",
                      id=cid, t=txt, l=lex_text(txt), o=own)
                _seed(s.run, "MERGE (v:ChunkVec {vec_id:$vid}) SET v.chunk_id=$id, "
                      "v.doc_id='d', v.owner_id=$o, v.seq=0, v.embedding=$e",
                      vid=f"{cid}#000", id=cid, o=own, e=emb)
        try:
            store.build_search_indexes(dim=4)
        except RuntimeError as exc:
            store.close()
            self.skipTest(f"검색 확장 미가용({store.driver_name}) — §9 번들 필요: {exc}")
        f = {"owner_id": "u1"}
        vec = store.vector_search([1.0, 0.0, 0.0, 0.0], top_k=5, filters=f)
        fts = store.fulltext_search("refund", top_k=5, filters=f)
        store.close()
        self.assertEqual({r["id"] for r in vec}, {"u1a"},
                         f"벡터 팔 owner 필터가 깨졌다: {vec}")
        self.assertEqual({r["id"] for r in fts}, {"u1a"},
                         f"FTS 팔 owner 필터가 깨졌다: {fts}")

    def test_hybrid_search_rrf_via_api(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=4)
        with store.session() as s:
            for cid, txt, emb in [
                ("a", "refund policy billing", [1.0, 0.1, 0.0, 0.0]),
                ("b", "login oauth flow", [0.0, 1.0, 0.1, 0.0]),
                ("c", "refund dispute resolution", [0.9, 0.2, 0.0, 0.0])]:
                _seed(s.run, "MERGE (c:Chunk {chunk_id:$id}) SET c.text=$t, c.lex=$l", id=cid, t=txt,
                      l=lex_text(txt))
                _seed(s.run, "MERGE (v:ChunkVec {vec_id:$vid}) SET v.chunk_id=$id, "
                      "v.doc_id='d', v.owner_id='', v.seq=0, v.embedding=$e",
                      vid=f"{cid}#000", id=cid, e=emb)
        try:
            store.build_search_indexes(dim=4)
        except RuntimeError as exc:
            store.close()
            self.skipTest(f"검색 확장 미가용 — §9: {exc}")
        store.close()
        r1 = q.search("refund", top_k=3)
        self.assertTrue(r1["executed"])
        self.assertTrue({"a", "c"} <= {row["id"] for row in r1["rows"]})
        r2 = q.search("refund", query_embedding=[1.0, 0.0, 0.0, 0.0], top_k=3)
        self.assertTrue(r2["executed"])
        self.assertTrue(all("rrf_score" in row for row in r2["rows"]))
        self.assertEqual(r2["rows"][0]["id"], "a")

    def test_eg1_graph_arm_surfaces_mentioned_concepts(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.mentions_link import link_mentions
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=4)
        with store.session() as s:
            _seed(s.run, "MERGE (c:Chunk {chunk_id:$cid}) SET c.text=$t, c.lex=$l, c.embedding=$e, "
                  "c.owner_id='u', c.source_file='/abs/topo.md'",
                  cid=pkns.key("u", "ch1"),
                  t="refund policy and dispute resolution",
                  l=lex_text("refund policy and dispute resolution"), e=[1.0, 0.1, 0.0, 0.0])
            _seed(s.run, "MERGE (c:Concept {concept_id:'gauge'}) SET c.title='gauge', "
                  "c.owner_id='u', c.domain='physics', c.source_file='physics/topo.md'")
            _seed(s.run, "MERGE (c:Concept {concept_id:'refund-policy'}) "
                  "SET c.title='refund policy', c.owner_id='u', c.domain='physics', "
                  "c.source_file='physics/topo.md'")
            _seed(s.run, "MERGE (c:Concept {concept_id:'duality'}) SET c.title='duality', "
                  "c.owner_id='u', c.domain='physics', c.source_file='physics/x.md'")
            _seed(s.run, "MATCH (a:Concept{concept_id:'gauge'}),(b:Concept{concept_id:'duality'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
        try:
            store.build_search_indexes(dim=4)
        except RuntimeError as exc:
            store.close()
            self.skipTest(f"검색 확장 미가용 — §9: {exc}")
        stats = link_mentions(store, owner="u")
        store.close()
        self.assertGreaterEqual(stats["links"], 1)
        self.assertEqual(stats["by_method"].get("source"), 1)
        self.assertEqual(stats["by_method"].get("title"), 1)

        r = q.search("refund", owner="u", top_k=5)
        self.assertTrue(r["executed"])
        hit_ids = {h["id"] for h in r["node_hits"]}
        self.assertIn("gauge", hit_ids)
        self.assertIn("duality", hit_ids)
        gauge = next(h for h in r["node_hits"] if h["id"] == "gauge")
        self.assertIn("graph", gauge["arms"])

    def test_eg5_neighbors_and_eg7_shortest_path(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("a", "b", "c", "d", "e"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='m'", id=cid)
            for x, y in (("a", "b"), ("a", "c"), ("c", "e"), ("e", "d")):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=x, y=y)

        nb = q.neighbors("a", owner="u", store=store)
        self.assertTrue(nb["executed"])
        self.assertEqual({n["id"] for n in nb["neighbors"]}, {"b", "c"})
        self.assertEqual(nb["by_rel"].get("RELATED_TO"), 2)

        sp = q.shortest_path("a", "d", owner="u", store=store)
        store.close()
        self.assertTrue(sp["executed"])
        self.assertTrue(sp["found"])
        self.assertEqual(sp["length"], 3)
        self.assertEqual(sp["paths"][0]["ids"], ["a", "c", "e", "d"])
        self.assertEqual(sp["weight"], "hops")

    def test_eg8_confidence_weighted_path_diverges_from_hops(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("a", "b", "c", "y", "z"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='m'", id=cid)
            for x, y, conf in (("a", "b", 0.9), ("b", "c", 0.9), ("c", "z", 0.9),
                               ("a", "y", 0.2), ("y", "z", 0.2)):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[r:RELATED_TO]->(t) SET r.confidence = $c",
                      x=x, y=y, c=conf)

        hops = q.shortest_path("a", "z", owner="u", store=store)
        conf = q.shortest_path("a", "z", owner="u", weight="confidence", store=store)
        bogus = q.shortest_path("a", "z", owner="u", weight="nonsense", store=store)
        missing = q.shortest_path("a", "nope", owner="u", weight="confidence", store=store)
        store.close()

        self.assertTrue(hops["found"])
        self.assertEqual(hops["paths"][0]["ids"], ["a", "y", "z"])

        self.assertTrue(conf["executed"])
        self.assertTrue(conf["found"])
        self.assertEqual(conf["weight"], "confidence")
        self.assertEqual(conf["paths"][0]["ids"], ["a", "b", "c", "z"])
        self.assertEqual(conf["paths"][0]["titles"], ["a", "b", "c", "z"])
        self.assertAlmostEqual(conf["cost"], 0.3, places=6)
        self.assertEqual(conf["length"], 3)

        self.assertEqual(bogus["weight"], "hops")
        self.assertEqual(bogus["paths"][0]["ids"], ["a", "y", "z"])
        self.assertTrue(missing["executed"])
        self.assertFalse(missing["found"])

    def test_g1_shortest_reach_set_matches_trail(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("s", "n1", "n2", "n3", "n4"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='m'", id=cid)
            for x, y in (("s", "n1"), ("n1", "n2"), ("n2", "s"),
                         ("n2", "n3"), ("n3", "n4")):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=x, y=y)

        def reach(sem: str) -> set:
            cy = ("MATCH (n:Concept) WHERE n.concept_id = $s AND n.owner_id = 'u' "
                  f"MATCH (n)-[* {sem} 1..3]-(m:Concept) WHERE m.owner_id = 'u' "
                  "RETURN DISTINCT m.concept_id AS id")
            return {r["id"] for r in store.run(cy, {"s": pkns.key("u", "s")})}

        trail, shortest = reach("TRAIL"), reach("SHORTEST")
        plan_ids = {r["id"] for r in q.execute(
            q.subgraph_ids_plan("s", depth=3, owner="u"), cfg, store=store).get("rows", [])}
        store.close()

        self.assertEqual(trail - shortest, {"s"})
        self.assertEqual(shortest - trail, set())
        self.assertEqual(plan_ids, shortest)
        self.assertEqual({"s", *plan_ids}, {"s", *trail})

    def test_a110_natural_question_ranks_the_right_concept(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid, title, dom, summary in (
                ("concept:payment-failure", "결제 실패 처리", "billing",
                 "카드 승인이 거절되면 재시도하고 실패하면 유예 상태로 돌린다."),
                ("concept:idempotency-key", "멱등 키", "billing",
                 "같은 요청이 두 번 와도 한 번만 처리되게 하는 식별자다."),
                ("concept:refund-policy", "환불 정책", "billing",
                 "결제 후 7일 이내 전액 환불한다."),
                ("concept:optimistic-locking", "낙관적 동시성 제어", "db",
                 "커밋 시점에 버전을 검사해 어긋나면 실패시킨다."),
            ):
                _seed(s.run, "MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u', c.title=$t, "
                      "c.domain=$d, c.one_liner='', c.props=$p",
                      id=cid, t=title, d=dom, p='{"summary": "%s"}' % summary)

        def top(question):
            r = q.search(question, owner="u", top_k=10, store=store)
            hits = r.get("node_hits") or []
            return (hits[0]["id"] if hits else None), hits

        first, hits = top("결제 실패하면 어떻게 되나요?")
        self.assertEqual(first, "concept:payment-failure",
                         f"멱등 키 오답 재발: {[(h['id'], h.get('hit_tokens')) for h in hits]}")
        self.assertGreaterEqual(hits[0].get("hit_tokens", 0), 1)
        self.assertEqual(hits[0].get("matched_in"), "title")

        first, _ = top("환불은 며칠 이내에 되나요?")
        self.assertEqual(first, "concept:refund-policy")

        first, hits = top("what is optimistic locking?")
        self.assertEqual(first, "concept:optimistic-locking")
        self.assertEqual(hits[0].get("matched_in"), "id")
        store.close()

    def test_eg3_component_diagnosis_and_communities(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("a", "b", "c", "d", "e", "lone"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='math'", id=cid)
            for x, y in (("a", "b"), ("b", "c"), ("c", "a"), ("d", "e")):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=x, y=y)
        diag = q.component_diagnosis(owner="u", store=store)
        if not diag["executed"]:
            store.close()
            self.skipTest(f"algo 확장 미가용 — §9: {diag.get('note')}")
        self.assertIn("lone", diag["orphans"])
        self.assertEqual(diag["orphan_count"], 1)
        self.assertEqual(diag["component_count"], 3)
        self.assertEqual(diag["components"][0]["size"], 3)

        com = q.communities(owner="u", store=store)
        store.close()
        self.assertTrue(com["executed"])
        sizes = {c["size"] for c in com["communities"]}
        self.assertIn(3, sizes)
        self.assertTrue(all(c["dominant_domain"] == "math" for c in com["communities"]))

    def test_eg3_community_context_ranks_by_mentions_and_attaches_excerpts(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("a", "b", "c", "d", "e", "lone"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='math'", id=cid)
            for x, y in (("a", "b"), ("b", "c"), ("c", "a"), ("d", "e")):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=x, y=y)
            for i, target in enumerate(("a", "a", "b")):
                _seed(s.run, "MERGE (ch:Chunk {chunk_id:$cid}) SET ch.owner_id='u', "
                      "ch.doc_id='doc:1', ch.section_title='S', ch.text=$t "
                      "WITH ch MATCH (c:Concept{concept_id:$target}) "
                      "MERGE (ch)-[:MENTIONS {method:'fts'}]->(c)",
                      cid=f"ch{i}", t=f"about {target}", target=target)

        diag = q.component_diagnosis(owner="u", store=store)
        if not diag["executed"]:
            store.close()
            self.skipTest(f"algo 확장 미가용 — §9: {diag.get('note')}")

        ctx = q.community_context(owner="u", node="a", store=store)
        self.assertTrue(ctx["executed"])
        self.assertEqual(ctx["size"], 3)
        self.assertEqual(ctx["dominant_domain"], "math")
        rep_ids = [r["id"] for r in ctx["representatives"]]
        self.assertEqual(rep_ids, ["a", "b", "c"])
        self.assertIn("about a", ctx["representatives"][0]["excerpt"])
        self.assertEqual(ctx["representatives"][2]["excerpt"], "")
        self.assertEqual(ctx["members"], [])

        ctx_b = q.community_context(owner="u", node="b", store=store)
        self.assertEqual(ctx_b["community"], ctx["community"])

        lone = q.community_context(owner="u", node="lone", store=store)
        self.assertFalse(lone["executed"])
        self.assertIn("lone", lone["note"])

        ghost = q.community_context(owner="u", node="concept:ghost", store=store)
        store.close()
        self.assertFalse(ghost["executed"])

    def test_eg3_community_context_caps_representatives_and_reports_the_rest(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        n = 6
        with store.session() as s:
            for i in range(n):
                _seed(s.run, "MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u', "
                      "c.title=$id, c.domain='math'", id=f"n{i}")
            for i in range(n):
                for j in range(i + 1, n):
                    _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                          "MERGE (p)-[:RELATED_TO]->(t)", x=f"n{i}", y=f"n{j}")

        diag = q.component_diagnosis(owner="u", store=store)
        if not diag["executed"]:
            store.close()
            self.skipTest(f"algo 확장 미가용 — §9: {diag.get('note')}")

        ctx = q.community_context(owner="u", node="n0", store=store)
        store.close()
        self.assertTrue(ctx["executed"])
        self.assertEqual(ctx["size"], n)
        self.assertEqual(len(ctx["representatives"]), 5)
        self.assertEqual(len(ctx["members"]), n - 5)
        self.assertFalse(ctx["members_truncated"])
        self.assertTrue(all(set(m) == {"id", "title"} for m in ctx["members"]))

    def test_eg3_member_lists_declare_truncation(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        n = 60
        with store.session() as s:
            for i in range(n):
                _seed(s.run, "MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u', "
                      "c.title=$id, c.domain='math'", id=f"n{i}")
            for i in range(n - 1):
                _seed(s.run, "MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=f"n{i}", y=f"n{i+1}")

        diag = q.component_diagnosis(owner="u", store=store)
        if not diag["executed"]:
            store.close()
            self.skipTest(f"algo 확장 미가용 — §9: {diag.get('note')}")
        big = diag["components"][0]
        self.assertEqual(big["size"], n)
        self.assertEqual(len(big["members"]), 50)
        self.assertTrue(big["members_truncated"])

        full = q.component_diagnosis(owner="u", store=store, member_limit=n)
        big2 = full["components"][0]
        self.assertEqual(len(big2["members"]), n)
        self.assertFalse(big2["members_truncated"])

        com = q.communities(owner="u", store=store)
        if com["executed"]:
            self.assertTrue(all("members_truncated" in c for c in com["communities"]))
            cut = [c for c in com["communities"] if c["size"] > 50]
            self.assertTrue(all(c["members_truncated"] for c in cut))

        nb = q.neighbors(node="n1", owner="u", store=store)
        store.close()
        self.assertIn("neighbors_truncated", nb)
        self.assertFalse(nb["neighbors_truncated"])

    def test_tool_descriptions_do_not_lie_about_their_return_shape(self):
        import re
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        from vinc_mcp.rpc import _tool_specs

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("alpha", "beta"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.owner_id='u', "
                      "n.title=$id, n.domain='math'", id=cid)
            _seed(s.run, "MATCH (p:Concept{concept_id:'alpha'}),(t:Concept{concept_id:'beta'}) "
                  "MERGE (p)-[:RELATED_TO]->(t)")

        calls = {
            "vinc_domains":      lambda: q.domains(owner="u", store=store),
            "vinc_recall":       lambda: q.recall(owner="u", store=store, page=True),
            "vinc_graph":        lambda: q.graph(owner="u", seed="concept:alpha",
                                                 depth=1, store=store),
            "vinc_decide":       lambda: q.decide("concept:alpha", depth=1, owner="u",
                                                  store=store),
            "vinc_suggest_ties": lambda: q.suggest_ties(owner="u", node="concept:alpha",
                                                        store=store),
            "vinc_neighbors":    lambda: q.neighbors("concept:alpha", owner="u",
                                                     store=store),
            "vinc_merge_candidates": lambda: q.suggest_merge_candidates(owner="u",
                                                                        store=store),
            "vinc_merge_reject": lambda: q.reject_merge_pair(
                owner="u", a_id="concept:alpha", b_id="concept:beta", store=store),
        }
        def _returns_block(text):
            i = text.find("Returns {")
            if i < 0:
                return None
            i += len("Returns ")
            depth = 0
            for j in range(i, len(text)):
                if text[j] == "{":
                    depth += 1
                elif text[j] == "}":
                    depth -= 1
                    if depth == 0:
                        return text[i + 1:j]
            return None

        from vinc_mcp.tools import HOST_TOOLS, TOOLS
        by_name = {t["name"]: t for t in TOOLS + HOST_TOOLS}
        assert set(calls) <= {t["name"] for t in _tool_specs()}
        try:
            for name, call in calls.items():
                desc = by_name[name]["reference"]
                block = _returns_block(desc)
                self.assertIsNotNone(block, f"{name}: 참조문에 Returns 절이 없다")
                flat = block
                while "{" in flat:
                    new_flat = re.sub(r"\[?\{[^{}]*\}\]?", "", flat)
                    if new_flat == flat:
                        break
                    flat = new_flat
                claimed = {k.strip().rstrip(":") for k in flat.split(",")
                           if re.fullmatch(r"[a-z_]+:?", k.strip())}
                self.assertTrue(claimed, f"{name}: Returns 절에서 키를 못 뽑았다")
                got = call()
                missing = sorted(k for k in claimed if k not in got)
                self.assertFalse(missing,
                                 f"{name}: 설명이 주장한 키 {missing} 가 실제 반환에 없다 "
                                 f"(실제: {sorted(got)})")
        finally:
            store.close()

    def test_neighbors_sees_attachments_not_just_concepts(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        with store.session() as s:
            for cid in ("hub", "other"):
                _seed(s.run, "MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u', "
                      "c.title=$id, c.domain='infra'", id=cid)
            _seed(s.run, "MATCH (a:Concept{concept_id:'hub'}),(b:Concept{concept_id:'other'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
            _seed(s.run, "MERGE (r:Record {record_id:'record:fact-1'}) SET r.owner_id='u', "
                  "r.title='붙은 사실', r.domain='infra'")
            _seed(s.run, "MATCH (r:Record{record_id:'record:fact-1'}),(c:Concept{concept_id:'hub'}) "
                  "MERGE (r)-[:ATTACHES_TO {type:'relates_to'}]->(c)")
            _seed(s.run, "MERGE (e:Episode {episode_id:'episode:2026-01-01-x'}) SET e.owner_id='u', "
                  "e.title='일어난 일', e.domain='infra', e.date='2026-01-01'")
            _seed(s.run, "MATCH (e:Episode{episode_id:'episode:2026-01-01-x'}),"
                  "(c:Concept{concept_id:'hub'}) MERGE (e)-[:ABOUT]->(c)")

        nb = q.neighbors("hub", owner="u", store=store)
        store.close()
        ids = {n["id"] for n in nb["neighbors"]}
        self.assertIn("other", ids, "개념 축이 사라지면 안 된다")
        self.assertIn("record:fact-1", ids, "Record 부착이 안 보인다(F14)")
        self.assertIn("episode:2026-01-01-x", ids, "Episode 부착이 안 보인다(F14)")
        self.assertEqual(nb["count"], 3)
        self.assertEqual(nb["by_rel"].get("ATTACHES_TO"), 1)
        self.assertEqual(nb["by_rel"].get("ABOUT"), 1)

    def test_neighbors_attachments_respect_owner_scope(self):
        from store.config import load_config
        from store.backend import open_store
        from api import query as q
        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        shared = pkns.key("a", "shared")
        with store.session() as s:
            s.run("MERGE (c:Concept {concept_id:$i}) SET c.owner_id='a', "
                  "c.title='shared', c.domain='infra'", i=shared)
            for owner, rid in (("a", "record:mine"), ("b", "record:theirs")):
                key = pkns.key(owner, rid)
                s.run("MERGE (r:Record {record_id:$rid}) SET r.owner_id=$o, "
                      "r.title=$t, r.domain='infra'", rid=key, o=owner, t=rid)
                s.run("MATCH (r:Record{record_id:$rid}),(c:Concept{concept_id:$c}) "
                      "MERGE (r)-[:ATTACHES_TO {type:'relates_to'}]->(c)",
                      rid=key, c=shared)

        nb = q.neighbors("shared", owner="a", store=store)
        store.close()
        ids = {n["id"] for n in nb["neighbors"]}
        self.assertIn("record:mine", ids)
        self.assertNotIn("record:theirs", ids, "다른 소유자의 Record 가 샜다")

    def test_scope_filter_isolates_owners(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.recall_ingest import merge_episode
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        base = {"date": "2026-07-04", "tenant_id": "tenant:local",
                "workspace": "", "mode": "", "summary": "", "completed_items": [],
                "patterns": [], "source_file": ""}
        with store.session() as session:
            merge_episode(session, {**base, "episode_id": "a", "title": "A",
                                    "owner_id": "user:alice", "domain": "d"})
            merge_episode(session, {**base, "episode_id": "b", "title": "B",
                                    "owner_id": "user:bob", "domain": "d"})
        store.close()

        res = q.recall(owner="user:alice")
        ids = {r["id"] for r in res["rows"]}
        self.assertEqual(ids, {"a"}, "스코프 밖(bob) 데이터가 혼입됨 — §1 위반")

    def test_purge_owner_deletes_only_that_owner(self):
        from store.config import load_config
        from store.backend import open_store
        from engines.recall_ingest import merge_episode
        from api import query as q
        from api import fragment as frag

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        base = {"date": "2026-07-04", "tenant_id": "tenant:local", "workspace": "",
                "mode": "", "summary": "", "completed_items": [], "patterns": [],
                "source_file": ""}
        with store.session() as s:
            merge_episode(s, {**base, "episode_id": "ea", "title": "A",
                              "owner_id": "user:alice", "domain": "d"})
            merge_episode(s, {**base, "episode_id": "eb", "title": "B",
                              "owner_id": "user:bob", "domain": "d"})
        frag.merge_fragment({"owner": "user:alice",
                             "nodes": [{"id": "concept:a", "type": "concept", "title": "CA"}]},
                            store=store)
        frag.merge_fragment({"owner": "user:bob",
                             "nodes": [{"id": "concept:b", "type": "concept", "title": "CB"}]},
                            store=store)

        from api import revstamp
        revstamp.next_seq(store, "user:alice")
        revstamp.next_seq(store, "user:bob")

        out = q.purge_owner("user:alice", store=store)
        self.assertTrue(out["executed"], out)
        self.assertEqual(out["deleted"]["Episode"], 1)
        self.assertEqual(out["deleted"]["Concept"], 1)
        self.assertGreaterEqual(out["deleted"]["_SyncMeta"], 1)

        def _count(label: str, owner: str) -> int:
            r = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN count(n) AS c",
                          {"o": owner})
            return int(r[0]["c"]) if r else -1

        self.assertEqual(_count("Episode", "user:alice"), 0, "alice 에피소드가 남음")
        self.assertEqual(_count("Concept", "user:alice"), 0, "alice 개념이 남음")
        self.assertEqual(_count("Episode", "user:bob"), 1, "bob 에피소드가 함께 지워짐 — 격리 위반")
        self.assertEqual(_count("Concept", "user:bob"), 1, "bob 개념이 함께 지워짐 — 격리 위반")

        def _meta(key: str) -> int:
            r = store.run("MATCH (m:_SyncMeta) WHERE m.key = $k RETURN count(m) AS c", {"k": key})
            return int(r[0]["c"]) if r else -1

        self.assertEqual(_meta("seq:user:alice"), 0, "alice 의 seq 메타가 남음")
        self.assertEqual(_meta("seq:user:bob"), 1, "bob 의 seq 메타가 함께 지워짐 — 격리 위반")

        again = q.purge_owner("user:alice", store=store)
        self.assertTrue(again["executed"])
        self.assertEqual(again["total"], 0)
        store.close()

    def test_open_layer_typed_merge_semantics(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        fragment = {
            "nodes": [{"id": "policy:p1", "type": "policy", "title": "P1"},
                      {"id": "policy:p2", "type": "policy", "title": "P2"}],
            "edges": [{"from": "policy:p1", "to": "policy:p2", "type": "blocks"}],
            "owner": "user:alice",
        }
        r1 = frag.merge_fragment(fragment, store=store)
        self.assertEqual(r1["merged"]["nodes"]["created"], 2, r1)
        r2 = frag.merge_fragment(fragment, store=store)
        self.assertEqual(r2["merged"]["nodes"], {"created": 0, "matched": 2})
        frag.merge_fragment({**fragment, "edges": [
            {"from": "policy:p1", "to": "policy:p2", "type": "enables"}]}, store=store)
        rows = store.run("MATCH (:Entity)-[r:TYPED]->(:Entity) RETURN count(r) AS c")
        self.assertEqual(int(rows[0]["c"]), 2)
        rev = store.run("MATCH (n:Entity) WHERE n.entity_id = $i "
                        "RETURN n.rev AS r",
                        {"i": pkns.key("user:alice", "policy:p1")})
        self.assertEqual(int(rev[0]["r"]), 1)
        store.close()

    def test_bridge_domain_field_warns_not_crashes_batch(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        fragment = {
            "nodes": [
                {"id": "concept:c1", "type": "concept", "title": "C1"},
                {"id": "bridge:b1", "type": "bridge", "title": "B1", "domain": "cs"},
            ],
            "edges": [{"from": "bridge:b1", "to": "concept:c1", "type": "connects_via"}],
            "owner": "user:alice",
        }
        r = frag.merge_fragment(fragment, store=store)
        self.assertTrue(r["executed"])
        self.assertEqual(r["merged"]["nodes"]["created"], 2, r)
        self.assertTrue(any("Bridge" in w and "domain" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(r["merged"]["edges"]["created"], 1, r)
        rows = store.run("MATCH (b:Bridge) WHERE b.bridge_id = $i "
                         "RETURN b.title AS title",
                         {"i": pkns.key("user:alice", "bridge:b1")})
        self.assertEqual(rows[0]["title"], "B1")
        store.close()

    def test_about_edge_roundtrip_and_graph_visibility(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        frag.merge_fragment({
            "nodes": [{"id": "episode:e1", "type": "episode", "title": "E1", "domain": "d"},
                      {"id": "concept:c1", "type": "concept", "title": "C1", "domain": "d"}],
            "edges": [{"from": "episode:e1", "to": "concept:c1", "type": "about"}],
            "owner": "user:alice",
        }, store=store)
        res = q.graph(owner="user:alice", domain="d", store=store)
        by_id = {n["id"]: n for n in res["nodes"]}
        self.assertIn("episode:e1", by_id, res)
        self.assertEqual(by_id["episode:e1"]["kind"], "episode")
        self.assertEqual(by_id["concept:c1"]["degree"], 1)
        self.assertTrue(any(e["type"] == "ABOUT" for e in res["edges"]))
        store.close()

    def test_bridge_owner_scoping_2owner_with_legacy(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag
        from api import query as q

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)

        def _mk(owner: str, bid: str) -> None:
            frag.merge_fragment({"nodes": [{"id": bid, "type": "bridge", "title": bid}],
                                 "owner": owner}, store=store)
            store.run("MATCH (b:Bridge) WHERE b.bridge_id = $id "
                      "SET b.source_domain = 'm', b.target_domain = 'p'",
                      {"id": pkns.key(owner, bid)})

        _mk("user:alice", "bridge:a")
        _mk("user:bob", "bridge:b")
        store.run("MERGE (b:Bridge {bridge_id:'bridge:legacy'}) "
                  "SET b.source_domain='m', b.target_domain='p', b.owner_id=''")
        res = q.view_l0(owner="user:alice", store=store)
        ties = {(t["source"], t["target"]): t["ties"] for t in res["ties"]}
        self.assertEqual(ties.get(("m", "p")), 2, res)
        store.close()

    def test_edge_tombstone_roundtrip(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag
        from api import query as q
        from api import sync

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        frag.merge_fragment({
            "nodes": [{"id": "concept:ea", "type": "concept", "title": "A", "domain": "d"},
                      {"id": "concept:eb", "type": "concept", "title": "B", "domain": "d"}],
            "edges": [{"from": "concept:ea", "to": "concept:eb", "type": "relates_to"}],
            "owner": "user:alice",
        }, store=store)
        seq = store.run("MATCH (n:Concept) WHERE n.concept_id = $i "
                        "RETURN n.sync_seq AS s",
                        {"i": pkns.key("user:alice", "concept:ea")})
        self.assertGreater(int(seq[0]["s"]), 0)
        res = q.delete_edge("concept:ea", "relates_to", "concept:eb",
                            owner="user:alice", store=store)
        self.assertTrue(res["found"], res)
        left = store.run("MATCH (:Concept)-[r:RELATED_TO]->(:Concept) RETURN count(r) AS c")
        self.assertEqual(int(left[0]["c"]), 0)
        ts = store.run("MATCH (t:_EdgeTombstone) RETURN count(t) AS c")
        self.assertEqual(int(ts[0]["c"]), 1)
        out = sync.export_delta(owner="user:alice", since=0, domains=["d"], store=store)
        self.assertEqual(len(out["edge_tombstones"]), 1, out)
        self.assertEqual(out["edge_tombstones"][0]["src"], "concept:ea")
        frag.merge_fragment({
            "nodes": [{"id": "concept:ea", "type": "concept", "title": "A"},
                      {"id": "concept:eb", "type": "concept", "title": "B"}],
            "edges": [{"from": "concept:ea", "to": "concept:eb", "type": "relates_to"}],
            "owner": "user:alice",
        }, store=store)
        ts2 = store.run("MATCH (t:_EdgeTombstone) RETURN count(t) AS c")
        self.assertEqual(int(ts2[0]["c"]), 0)
        store.close()

    def test_migrate_records_schema_version_4(self):
        from store.config import load_config
        from store.backend import open_store
        from store.embedded_schema import SCHEMA_VERSION

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' "
                         "RETURN m.value AS v")
        self.assertEqual(rows[0]["v"], str(SCHEMA_VERSION))
        store.run("CREATE (:NodeVec {vec_id:'user:x#concept:t1', node_id:'concept:t1', "
                  "kind:'concept', owner_id:'user:x', title:'T', text:'T. 한 줄 설명', "
                  f"model:'m', embedding:{[0.0] * cfg.embedding_dim}}})")
        mir = store.run("MATCH (n:NodeVec) RETURN n.title AS t, n.text AS x")
        self.assertEqual(mir[0]["t"], "T")
        self.assertNotEqual(mir[0]["t"], mir[0]["x"],
                            "라벨(title)과 찾는 표면(text)은 다른 열이어야 한다")
        store.run("MERGE (d:Decision {decision_id:'decision:t1'}) "
                  "SET d.owner_id='user:x', d.title='T', d.domain='vinc/design'")
        store.run("MERGE (c:Concept {concept_id:'concept:t1'}) SET c.owner_id='user:x'")
        store.run("MATCH (a:Decision{decision_id:'decision:t1'}), "
                  "(b:Concept{concept_id:'concept:t1'}) "
                  "MERGE (a)-[r:ABOUT]->(b) SET r.evidence='왜 이 값인가'")
        ab = store.run("MATCH (:Decision)-[r:ABOUT]->(:Concept) RETURN r.evidence AS e")
        self.assertEqual(ab[0]["e"], "왜 이 값인가",
                         "Decision→Concept ABOUT 쌍이 안 열렸다 — v12 ALTER 누락")
        store.run("MERGE (d2:Decision {decision_id:'decision:t2'}) SET d2.owner_id='user:x'")
        store.run("MATCH (a:Decision{decision_id:'decision:t1'}), "
                  "(b:Decision{decision_id:'decision:t2'}) "
                  "MERGE (a)-[:DERIVES_FROM]->(b)")
        lin = store.run("MATCH (:Decision)-[:DERIVES_FROM]->(:Decision) RETURN count(*) AS c")
        self.assertEqual(int(lin[0]["c"]), 1, "결정 계보(Decision→Decision) 쌍 누락")
        store.run("MERGE (c:Chunk {chunk_id:'k0'}) SET c.owner_id='user:x', "
                  "c.char_start=0, c.char_end=5, c.text='hello', c.doc_id='d0'")
        got = store.run("MATCH (c:Chunk) WHERE c.owner_id='user:x' "
                        "RETURN c.char_start AS cs, c.char_end AS ce")
        self.assertEqual((int(got[0]["cs"]), int(got[0]["ce"])), (0, 5))
        store.run("MERGE (d:_DocMeta {doc_id:'d0'}) SET d.owner_id='user:x', "
                  "d.content_hash='h', d.chunk_count=1, d.sync_seq=3")
        dm = store.run("MATCH (d:_DocMeta) RETURN d.content_hash AS h, d.sync_seq AS s")
        self.assertEqual(dm[0]["h"], "h")
        self.assertEqual(int(dm[0]["s"]), 3)
        store.run("MERGE (t:_DocTombstone {doc_id:'d9'}) SET t.owner_id='user:x', "
                  "t.deleted_at='2026', t.sync_seq=4")
        ts = store.run("MATCH (t:_DocTombstone) RETURN count(t) AS c")
        self.assertEqual(int(ts[0]["c"]), 1)
        store.run("MERGE (b:Bridge {bridge_id:'b0'}) SET b.owner_id = 'user:x'")
        got = store.run("MATCH (b:Bridge) WHERE b.owner_id = 'user:x' RETURN count(b) AS c")
        self.assertEqual(int(got[0]["c"]), 1)
        for cid in ("x", "y"):
            store.run("MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u'", {"id": cid})
        store.run("MATCH (a:Concept{concept_id:'x'}),(b:Concept{concept_id:'y'}) "
                  "MERGE (a)-[r:RELATED_TO]->(b) SET r.evidence='원문', r.confidence=0.75")
        ev = store.run("MATCH ()-[r:RELATED_TO]->() "
                       "RETURN r.evidence AS e, r.confidence AS c")
        self.assertEqual(ev[0]["e"], "원문")
        self.assertAlmostEqual(float(ev[0]["c"]), 0.75)
        from store import validity
        store.run("MERGE (r:Record {record_id:'record:v15'}) SET r.owner_id='user:x', "
                  + validity.set_clause("r"), validity.params("2026-01", "2026-08"))
        vv = store.run("MATCH (r:Record) WHERE r.record_id='record:v15' "
                       "RETURN " + validity.cols("r", names=("vf", "vu")))
        self.assertEqual((vv[0]["vf"], vv[0]["vu"]), ("2026-01", "2026-08"))
        store.run("MATCH (r:Record {record_id:'record:v15'}), "
                  "(c:Concept {concept_id:'x'}) "
                  "MERGE (r)-[a:ATTACHES_TO]->(c) "
                  "SET a.type='supports', a.evidence='근거 문장', a.confidence=0.8")
        av = store.run("MATCH (:Record)-[a:ATTACHES_TO]->(:Concept) "
                       "RETURN a.evidence AS e, a.confidence AS c")
        self.assertEqual(av[0]["e"], "근거 문장")
        self.assertAlmostEqual(float(av[0]["c"]), 0.8)
        store.close()

    def test_hub_pull_delta_serves_data_without_local_domain_selection(self):
        from store.config import load_config
        from store.backend import open_store
        from api import fragment as frag
        from api.server import VincApp

        cfg = load_config()
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        frag.merge_fragment({
            "nodes": [{"id": "concept:pulltest", "type": "concept", "title": "Pull Test",
                      "domain": "cs"}],
            "owner": "user:alice",
        }, store=store)

        app = VincApp(store=store)
        code, out = app.read_sync_pull_delta({"owner": "user:alice", "since": "0"})
        self.assertEqual(code, 200, out)
        self.assertTrue(out.get("executed"), out)
        ids = {n["id"] for n in (out.get("nodes") or [])}
        self.assertIn("concept:pulltest", ids,
                       "허브 pull 이 로컬전용 도메인선택 폴백에 걸려 빈 번들을 반환함 — 회귀")
        self.assertRegex(out.get("clock") or "", r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        store.close()


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class TwoStoreTimeRoundtrip(unittest.TestCase):

    OWNER = "user:alice"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_EMBEDDING_MODEL": "local-en",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "a")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        self.a = self._store("a")
        self.b = self._store("b")

    def _store(self, tag):
        from store.config import load_config
        from store.backend import open_store
        os.environ["MEMORY_DATA_DIR"] = os.path.join(self._tmp, tag)
        cfg = load_config()
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        return st

    def tearDown(self):
        for st in (self.a, self.b):
            try:
                st.close()
            except Exception:
                pass
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _row(self, store, cid):
        rows = store.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                         "RETURN c.created AS created, c.content_time AS ct",
                         {"i": pkns.key(self.OWNER, cid)})
        return rows[0] if rows else {}

    BORN = "2019-01-01T00:00:00.000Z"

    def test_both_devices_agree_on_birth_and_content_time(self):
        from api import fragment as frag
        from api import sync

        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:relativity", "type": "concept", "title": "Relativity",
             "domain": "phys", "content_time": "1905", "created": self.BORN}]},
            store=self.a)
        bundle = sync.export_delta(owner=self.OWNER, since=0, domains=["phys"],
                                   store=self.a)
        res = sync.apply_delta(owner=self.OWNER, bundle=bundle, store=self.b)
        self.assertTrue(res["executed"], res)

        a, b = self._row(self.a, "concept:relativity"), self._row(self.b, "concept:relativity")
        self.assertEqual(a["created"], self.BORN, "A 가 실은 출생을 잃었다")
        self.assertEqual(b["created"], self.BORN,
                         "출생이 기기를 못 건넜다 — B 가 자기 시각을 찍었다")
        self.assertEqual(b["ct"], "1905", "내용 시점이 기기를 못 건넜다")

    def test_birth_takes_the_earliest_even_when_the_local_row_is_older(self):
        from api import fragment as frag
        from api import sync

        for st in (self.a, self.b):
            frag.merge_fragment({"owner": self.OWNER, "nodes": [
                {"id": "concept:c", "type": "concept", "title": "C", "domain": "phys"}]},
                store=st)
        self.b.run("MATCH (c:Concept) WHERE c.concept_id=$i "
                   "SET c.created = '2019-01-01T00:00:00.000Z'",
                   {"i": pkns.key(self.OWNER, "concept:c")})
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:c", "type": "concept", "title": "C 고침", "domain": "phys"}]},
            store=self.a)
        bundle = sync.export_delta(owner=self.OWNER, since=0, domains=["phys"], store=self.a)
        sync.apply_delta(owner=self.OWNER, bundle=bundle, store=self.b)
        self.assertEqual(self._row(self.b, "concept:c")["created"],
                         "2019-01-01T00:00:00.000Z",
                         "늦은 원격 출생이 이른 로컬 출생을 덮었다")

    def test_birth_converges_even_when_the_merge_changes_nothing(self):
        from api import fragment as frag
        from api import sync

        for st in (self.a, self.b):
            frag.merge_fragment({"owner": self.OWNER, "nodes": [
                {"id": "concept:same", "type": "concept", "title": "S", "domain": "phys"}]},
                store=st)
        self.b.run("MATCH (c:Concept) WHERE c.concept_id=$i "
                   "SET c.created = '2099-01-01T00:00:00.000Z'",
                   {"i": pkns.key(self.OWNER, "concept:same")})
        bundle = sync.export_delta(owner=self.OWNER, since=0, domains=["phys"], store=self.a)
        out = sync.apply_delta(owner=self.OWNER, bundle=bundle, store=self.b)
        self.assertEqual(out["merged"], 0, "이 시나리오는 필드 변화가 없어야 한다")
        self.assertEqual(self._row(self.b, "concept:same")["created"],
                         self._row(self.a, "concept:same")["created"])

    class _InProcessHub:

        def __init__(self, store, owner, domains):
            self.store, self.owner, self.domains = store, owner, domains

        def pull(self, since):
            from api import sync
            return sync.export_delta(owner=self.owner, since=since,
                                     domains=self.domains, store=self.store)

        def push(self, chunks):
            from api import sync
            for c in chunks:
                sync.apply_delta(owner=self.owner, bundle=c, store=self.store)
            return {"ok": True}

    def _diverged_pair(self, a_born, b_born):
        from api import fragment as frag
        for st in (self.a, self.b):
            frag.merge_fragment({"owner": self.OWNER, "nodes": [
                {"id": "concept:old", "type": "concept", "title": "Old", "domain": "phys"}]},
                store=st)
            from api import sync
            sync.set_selected_domains(st, ["phys"])
        old = pkns.key(self.OWNER, "concept:old")
        self.a.run("MATCH (c:Concept) WHERE c.concept_id=$i SET c.created=$v",
                   {"i": old, "v": a_born})
        self.b.run("MATCH (c:Concept) WHERE c.concept_id=$i SET c.created=$v",
                   {"i": old, "v": b_born})

    def test_oneshot_resync_converges_a_birth_that_diverged_before_the_fix(self):
        from api import sync
        self._diverged_pair("2019-01-01T00:00:00.000Z", "2099-01-01T00:00:00.000Z")
        sync.set_cursor(self.a, "push", 999)
        sync.set_cursor(self.a, "pull", 999)

        out = sync.run(self.a, None, owner=self.OWNER,
                       remote=self._InProcessHub(self.b, self.OWNER, ["phys"]))
        self.assertTrue(out["birth_resync"], "일회성 되감기가 안 돌았다")
        self.assertEqual(self._row(self.a, "concept:old")["created"],
                         "2019-01-01T00:00:00.000Z")
        self.assertEqual(self._row(self.b, "concept:old")["created"],
                         "2019-01-01T00:00:00.000Z", "허브가 더 이른 출생을 못 들었다")

    def test_without_the_oneshot_the_divergence_survives(self):
        from api import sync
        from api import revstamp
        self._diverged_pair("2019-01-01T00:00:00.000Z", "2099-01-01T00:00:00.000Z")
        revstamp.meta_set(self.a, sync._ONESHOT_KEY, "done")
        sync.set_cursor(self.a, "push", 999)
        sync.set_cursor(self.a, "pull", 999)

        out = sync.run(self.a, None, owner=self.OWNER,
                       remote=self._InProcessHub(self.b, self.OWNER, ["phys"]))
        self.assertFalse(out["birth_resync"])
        self.assertEqual(self._row(self.b, "concept:old")["created"],
                         "2099-01-01T00:00:00.000Z")

    def test_records_and_their_typed_edges_cross_to_the_other_device(self):
        from api import fragment as frag
        from api import sync
        sync.set_selected_domains(self.a, ["phys"])
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:target", "type": "concept", "title": "T", "domain": "phys"},
            {"id": "record:measured", "type": "record", "title": "재 봤다",
             "domain": "phys", "content_time": "1905",
             "props": {"note": "0.3% 아래로 유지됐다"}},
        ], "edges": [
            {"from": "record:measured", "to": "concept:target", "type": "derives_from",
             "evidence": "그 값은 대상에서 나왔다"},
        ]}, store=self.a)

        out = sync.run(self.a, None, owner=self.OWNER,
                       remote=self._InProcessHub(self.b, self.OWNER, ["phys"]))
        self.assertTrue(out["executed"])

        rid = pkns.key(self.OWNER, "record:measured")
        got = self.b.run("MATCH (r:Record) WHERE r.record_id = $i "
                         "RETURN r.title AS t, r.domain AS d, r.props AS p, "
                         "r.content_time AS ct, r.created AS born", {"i": rid})
        self.assertTrue(got, "기록이 반대편 기기에 아예 없다")
        self.assertEqual(got[0]["t"], "재 봤다")
        self.assertEqual(got[0]["d"], "phys")
        self.assertEqual(got[0]["ct"], "1905")
        self.assertTrue(got[0]["born"], "출생이 안 실렸다 — _BIRTH_LABELS 확인")
        self.assertIn("0.3%", got[0]["p"] or "")

        edge = self.b.run(
            "MATCH (a:Record)-[e:ATTACHES_TO]->(b:Concept) "
            "WHERE a.record_id = $i RETURN e.type AS t", {"i": rid})
        self.assertTrue(edge, "엣지가 안 넘어왔다")
        self.assertEqual(edge[0]["t"], "derives_from",
                         "원 타입이 ATTACHES_TO 라벨로 뭉개졌다")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class EdgeBirth(unittest.TestCase):

    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_EMBEDDING_MODEL": "local-en",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        self.store = open_store(cfg)
        self.store.provision(dim=cfg.embedding_dim)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    _NODES = [
        {"id": "concept:a", "type": "concept", "title": "A", "domain": "d"},
        {"id": "concept:b", "type": "concept", "title": "B", "domain": "d"},
        {"id": "decision:d1", "type": "decision", "title": "D", "domain": "d"},
        {"id": "record:r1", "type": "record", "title": "R", "domain": "d"},
        {"id": "bridge:br", "type": "bridge", "title": "BR"},
        {"id": "theory:t1", "type": "theory", "title": "T1"},
        {"id": "theory:t2", "type": "theory", "title": "T2"},
    ]
    _EDGES = [
        {"from": "concept:a", "to": "concept:b", "type": "relates_to"},
        {"from": "decision:d1", "to": "concept:a", "type": "about"},
        {"from": "record:r1", "to": "concept:a", "type": "derives_from"},
        {"from": "bridge:br", "to": "concept:a", "type": "connects_via", "role": "x"},
        {"from": "theory:t1", "to": "theory:t2", "type": "implies"},
    ]

    def _births(self, rel):
        return [r["c"] for r in
                self.store.run(f"MATCH ()-[r:{rel}]->() RETURN r.created AS c")]

    def test_every_authored_relation_gets_a_birth(self):
        from api import fragment as frag
        res = frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES,
                                   "edges": self._EDGES}, store=self.store)
        self.assertEqual(res["merged"]["edges"]["created"], 5, res.get("warnings"))
        for rel in ("RELATED_TO", "ABOUT", "ATTACHES_TO", "CONNECTS", "TYPED"):
            got = self._births(rel)
            self.assertTrue(got and all(got), f"{rel} 에 출생이 안 찍혔다: {got}")
        all_births = {b for rel in ("RELATED_TO", "ABOUT", "ATTACHES_TO", "CONNECTS", "TYPED")
                      for b in self._births(rel)}
        self.assertEqual(len(all_births), 1, f"한 배치가 여러 시각을 썼다: {all_births}")

    def test_remerge_never_moves_an_edge_birth(self):
        from api import fragment as frag
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES,
                             "edges": self._EDGES}, store=self.store)
        first = self._births("RELATED_TO")[0]
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES,
                             "edges": self._EDGES}, store=self.store)
        self.assertEqual(self._births("RELATED_TO")[0], first)
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES,
                             "edges": [dict(self._EDGES[0],
                                            created="1999-01-01T00:00:00.000Z")]},
                            store=self.store)
        self.assertEqual(self._births("RELATED_TO")[0], first)

    def test_a_supplied_birth_is_taken_on_a_new_edge(self):
        from api import fragment as frag
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES[:2],
                             "edges": [{"from": "concept:a", "to": "concept:b",
                                        "type": "relates_to",
                                        "created": "2019-05-05T00:00:00.000Z"}]},
                            store=self.store)
        self.assertEqual(self._births("RELATED_TO"), ["2019-05-05T00:00:00.000Z"])

    def test_legacy_edges_are_not_backfilled(self):
        from api import fragment as frag
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES[:2],
                             "edges": [self._EDGES[0]]}, store=self.store)
        self.store.run("MATCH ()-[r:RELATED_TO]->() SET r.created = ''")
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES[:2],
                             "edges": [self._EDGES[0]]}, store=self.store)
        self.assertEqual(self._births("RELATED_TO"), [""])

    def test_edge_birth_survives_a_sync_hop(self):
        from api import fragment as frag
        from api import sync
        frag.merge_fragment({"owner": self.OWNER, "nodes": self._NODES[:2],
                             "edges": [self._EDGES[0]]}, store=self.store)
        born = self._births("RELATED_TO")[0]
        bundle = sync.export_delta(owner=self.OWNER, since=0, domains=["d"],
                                   store=self.store)
        self.assertTrue(bundle["edges"], "번들에 엣지가 없다")
        self.assertEqual(bundle["edges"][0].get("created"), born,
                         "번들이 엣지 출생을 안 실었다")

        os.environ["MEMORY_DATA_DIR"] = os.path.join(self._tmp, "b")
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        b = open_store(cfg)
        b.provision(dim=cfg.embedding_dim)
        try:
            sync.apply_delta(owner=self.OWNER, bundle=bundle, store=b)
            got = [r["c"] for r in
                   b.run("MATCH ()-[r:RELATED_TO]->() RETURN r.created AS c")]
            self.assertEqual(got, [born], "수신 기기에서 엣지가 다시 태어났다")
        finally:
            b.close()


class IsolatedSeedFields(unittest.TestCase):

    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_EMBEDDING_MODEL": "local-en",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        self.store = open_store(cfg)
        self.store.provision(dim=cfg.embedding_dim)

    def tearDown(self):
        try:
            self.store.close()
        except Exception:
            pass
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_isolated_record_keeps_its_fields(self):
        from api import fragment as frag
        from api import query as q
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "record:lone", "type": "record", "title": "Lone", "domain": "d",
             "tags": ["fact"], "props": {"note": "the argument lives here"},
             "content_time": "2026-08-18"}]}, store=self.store)
        res = q.graph(owner=self.OWNER, seed="record:lone", store=self.store)
        self.assertTrue(res.get("found"))
        node = next(n for n in res["nodes"] if n["id"] == "record:lone")
        self.assertEqual(node["degree"], 0, "연결이 없어야 이 갈래를 지난다")
        self.assertEqual(node["domain"], "d")
        self.assertEqual(node["tags"], ["fact"])
        self.assertEqual(node["props"].get("note"), "the argument lives here")
        self.assertEqual(node["content_ts"], "2026-08-18")

    def test_isolated_entity_has_no_domain_column_and_does_not_crash(self):
        from api import fragment as frag
        from api import query as q
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "theory:lone", "type": "theory", "title": "T", "tags": ["x"]}]},
            store=self.store)
        res = q.graph(owner=self.OWNER, seed="theory:lone", store=self.store)
        self.assertTrue(res.get("found"))
        node = next(n for n in res["nodes"] if n["id"] == "theory:lone")
        self.assertEqual(node["tags"], ["x"])
        self.assertEqual(node["domain"], "")
