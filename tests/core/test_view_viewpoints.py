# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.embedded_backend import import_driver  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import pkns  # noqa: E402
from _pkseed import _seed  # noqa: E402  (스토어 직접 시드용 — tests/_pkseed.py)

_DRIVER, _NAME = import_driver()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ViewViewpointsBackend(unittest.TestCase):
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

    def _fresh_store(self):
        from store.config import load_config
        from store.backend import open_store
        cfg = load_config()
        store = open_store(cfg)
        self.assertIsNotNone(store)
        store.provision(dim=cfg.embedding_dim)
        return store

    def test_widened_plans_bind_on_fresh_schema(self):
        from api import query as q

        store = self._fresh_store()
        plans = {
            "graph_plan": q.graph_plan(owner="u"),
            "graph_plan(domain)": q.graph_plan(owner="u", domain="d"),
            "graph_rows_for_ids_plan": q.graph_rows_for_ids_plan(["concept:a"], owner="u"),
            "episode_rows_plan(domain)": q.episode_rows_plan(owner="u", domain="d"),
            "episode_rows_plan(ids)": q.episode_rows_plan(owner="u", ids=["concept:a"]),
            "bridge_rows_plan(domain)": q.bridge_rows_plan(owner="u", domain="d"),
            "bridge_rows_plan(ids)": q.bridge_rows_plan(owner="u", ids=["concept:a"]),
            "record_rows_plan(domain)": q.record_rows_plan(owner="u", domain="d"),
            "record_rows_plan(ids)": q.record_rows_plan(owner="u", ids=["concept:a"]),
            "entity_rows_for_ids_plan": q.entity_rows_for_ids_plan(["entity:a"], owner="u"),
            "ledger_origin_plan": q.ledger_origin_plan(owner="u"),
            "ledger_origin_plan(domain)": q.ledger_origin_plan(owner="u", domain="d"),
            "ledger_link_plan": q.ledger_link_plan(owner="u"),
            "ledger_link_plan(domain)": q.ledger_link_plan(owner="u", domain="d"),
        }
        failed = []
        for name, plan in plans.items():
            res = q.execute(plan, store=store)
            if not res.get("executed"):
                failed.append(f"{name}: {res.get('note')}")
        store.close()
        self.assertEqual(failed, [], "플랜이 실엔진에서 바인드 실패 — /graph 전면 정지 위험")

    def test_graph_carries_node_ts_and_edge_evidence(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, title in (("a", "A"), ("b", "B"), ("c", "C")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.owner_id='u', "
                      "n.domain='math', n.created='2026-07-01', n.updated_at='2026-07-02'",
                      id=cid, t=title)
            _seed(s.run, "MATCH (x:Concept{concept_id:'a'}),(y:Concept{concept_id:'b'}) "
                  "MERGE (x)-[r:RELATED_TO]->(y) SET r.evidence='본문 근거', r.confidence=0.8")
            _seed(s.run, "MATCH (x:Concept{concept_id:'b'}),(y:Concept{concept_id:'c'}) "
                  "MERGE (x)-[:PREREQUISITE_OF]->(y)")

        g = q.graph(owner="u", store=store)
        store.close()
        self.assertTrue(g["executed"], g.get("note"))
        by_id = {n["id"]: n for n in g["nodes"]}
        self.assertEqual(by_id["a"]["ts"], "2026-07-01")

        edges = {(e["source"], e["target"]): e for e in g["edges"]}
        sourced = edges[("a", "b")]
        self.assertAlmostEqual(sourced["confidence"], 0.8)
        self.assertEqual(sourced["evidence"], "본문 근거")
        bare = edges[("b", "c")]
        self.assertNotIn("confidence", bare)
        self.assertNotIn("evidence", bare)

    def test_ts_falls_back_to_updated_at_and_may_be_empty(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (n:Concept {concept_id:'nots'}) SET n.title='N', n.owner_id='u', "
                  "n.domain='d'")
            _seed(s.run, "MERGE (n:Concept {concept_id:'upd'}) SET n.title='U', n.owner_id='u', "
                  "n.domain='d', n.updated_at='2026-07-05T00:00:00.000Z'")
            _seed(s.run, "MERGE (e:Episode {episode_id:'ep'}) SET e.title='E', e.owner_id='u', "
                  "e.domain='d', e.date='2026-07-03', e.updated_at='2026-07-09'")
            _seed(s.run, "MATCH (e:Episode{episode_id:'ep'}),(c:Concept{concept_id:'upd'}) "
                  "MERGE (e)-[:ABOUT]->(c)")

        g = q.graph(owner="u", domain="d", store=store)
        store.close()
        self.assertTrue(g["executed"], g.get("note"))
        by_id = {n["id"]: n for n in g["nodes"]}
        self.assertEqual(by_id["nots"]["ts"], "")
        self.assertEqual(by_id["upd"]["ts"], "2026-07-05T00:00:00.000Z")
        self.assertEqual(by_id["ep"]["ts"], "2026-07-03")

    def test_graph_scopes_edge_targets_to_owner(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (n:Concept {concept_id:'ca'}) SET n.title='Alice A', "
                  "n.owner_id='user:alice', n.domain='math', n.created='2026-07-01'")
            _seed(s.run, "MERGE (n:Concept {concept_id:'cb'}) SET n.title='Bob Secret', "
                  "n.owner_id='user:bob', n.domain='math', n.created='2026-07-02'")
            _seed(s.run, "MATCH (x:Concept{concept_id:'ca'}),(y:Concept{concept_id:'cb'}) "
                  "MERGE (x)-[r:RELATED_TO]->(y) SET r.evidence='밥의 비밀 근거', "
                  "r.confidence=0.9")

        g = q.graph(owner="user:alice", store=store)
        store.close()
        self.assertTrue(g["executed"], g.get("note"))
        concepts = [n["id"] for n in g["nodes"] if not n["id"].startswith("domain:")]
        self.assertEqual(concepts, ["ca"], "bob 노드 노출 — SEC-1 위반")
        self.assertEqual(g["edges"], [], "교차 소유자 엣지 노출 — SEC-1 위반")
        blob = json.dumps(g, ensure_ascii=False)
        for leak in ("밥의 비밀 근거", "Bob Secret", "2026-07-02"):
            self.assertNotIn(leak, blob, f"bob 의 데이터({leak})가 alice 응답에 실림")

    def test_topic_scope_includes_the_subtree_and_takes_several(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("a", "vinc"), ("b", "vinc/design"),
                             ("c", "vinc/design/tokens"), ("d", "vincent"),
                             ("e", "neo4j/storage")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, "
                      "n.owner_id='u', n.domain=$dom", id=cid, dom=dom)

        def ids(**kw):
            return {n["id"] for n in q.graph(owner="u", store=store, **kw)["nodes"]
                    if n["id"] in {"a", "b", "c", "d", "e"}}

        self.assertEqual(ids(domain="vinc"), {"a", "b", "c"})
        self.assertEqual(ids(domain="vinc/design"), {"b", "c"})
        self.assertEqual(ids(domain="vinc/design/tokens"), {"c"})
        self.assertEqual(ids(domains=["vinc/design", "neo4j/storage"]), {"b", "c", "e"})
        self.assertEqual(ids(domains=["vinc", "vinc/design"]), {"a", "b", "c"})
        store.close()

    def test_episode_seeded_l2_keeps_concept_dates(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (n:Concept {concept_id:'ca'}) SET n.title='A', n.owner_id='u', "
                  "n.domain='math', n.created='2026-07-01'")
            _seed(s.run, "MERGE (n:Concept {concept_id:'cb'}) SET n.title='B', n.owner_id='u', "
                  "n.domain='math', n.updated_at='2026-07-04T00:00:00.000Z'")
            _seed(s.run, "MERGE (e:Episode {episode_id:'episode:ep'}) SET e.title='E', "
                  "e.owner_id='u', e.domain='math', e.date='2026-07-03'")
            for cid in ("ca", "cb"):
                _seed(s.run, "MATCH (e:Episode{episode_id:'episode:ep'}),(c:Concept{concept_id:$id}) "
                      "MERGE (e)-[:ABOUT]->(c)", id=cid)

        g = q.graph(owner="u", seed="episode:ep", store=store)
        store.close()
        self.assertTrue(g["executed"], g.get("note"))
        by_id = {n["id"]: n for n in g["nodes"]}
        self.assertEqual(sorted(by_id), ["ca", "cb", "episode:ep"])
        self.assertEqual(by_id["episode:ep"]["ts"], "2026-07-03")
        self.assertEqual(by_id["ca"]["ts"], "2026-07-01")
        self.assertEqual(by_id["cb"]["ts"], "2026-07-04T00:00:00.000Z")
        self.assertEqual([n["id"] for n in g["nodes"] if not n["ts"]], [])

    def test_ledger_origin_is_a_strict_partition(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid in ("both", "epi", "rec", "none"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain='math'", id=cid)
            _seed(s.run, "MERGE (e:Episode {episode_id:'ep'}) SET e.owner_id='u', e.domain='math'")
            _seed(s.run, "MERGE (rc:Record {record_id:'rc'}) SET rc.owner_id='u', rc.domain='math'")
            for cid in ("both", "epi"):
                _seed(s.run, "MATCH (e:Episode{episode_id:'ep'}),(c:Concept{concept_id:$id}) "
                      "MERGE (e)-[:ABOUT]->(c)", id=cid)
            for cid in ("both", "rec"):
                _seed(s.run, "MATCH (rc:Record{record_id:'rc'}),(c:Concept{concept_id:$id}) "
                      "MERGE (rc)-[:ATTACHES_TO]->(c)", id=cid)

        res = q.ledger(owner="u", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        m = {r["domain"]: r for r in res["rows"]}["math"]
        self.assertEqual(m["concepts"], 4)
        self.assertEqual((m["episodic"], m["record"], m["unsourced"]), (2, 1, 1))
        self.assertEqual(m["episodic"] + m["record"] + m["unsourced"], m["concepts"])
        self.assertEqual(m["connected"] + m["gateway"] + m["orphan"], m["concepts"])

    def test_ledger_rollup_counts_origin_and_link_state(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid in ("linked", "gate", "lone", "rec"):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain='math'", id=cid)
            _seed(s.run, "MERGE (n:Concept {concept_id:'far'}) SET n.title='far', n.owner_id='u', "
                  "n.domain='art'")
            _seed(s.run, "MATCH (a:Concept{concept_id:'linked'}),(b:Concept{concept_id:'gate'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
            _seed(s.run, "MATCH (a:Concept{concept_id:'gate'}),(b:Concept{concept_id:'far'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
            _seed(s.run, "MERGE (e:Episode {episode_id:'ep'}) SET e.owner_id='u', e.domain='math'")
            _seed(s.run, "MATCH (e:Episode{episode_id:'ep'}),(c:Concept{concept_id:'linked'}) "
                  "MERGE (e)-[:ABOUT]->(c)")
            _seed(s.run, "MERGE (rc:Record {record_id:'rc'}) SET rc.owner_id='u', rc.domain='math'")
            _seed(s.run, "MATCH (rc:Record{record_id:'rc'}),(c:Concept{concept_id:'rec'}) "
                  "MERGE (rc)-[:ATTACHES_TO]->(c)")

        res = q.ledger(owner="u", store=store)
        self.assertTrue(res["executed"], res.get("note"))
        rows = {r["domain"]: r for r in res["rows"]}
        m = rows["math"]
        self.assertEqual(m["concepts"], 4)
        self.assertEqual((m["episodic"], m["record"], m["unsourced"]), (1, 1, 2))
        self.assertEqual((m["connected"], m["gateway"], m["orphan"]), (1, 1, 2))
        self.assertEqual(res["rows"][0]["domain"], "math")

        scoped = q.ledger(owner="u", domain="art", store=store)
        store.close()
        self.assertTrue(scoped["executed"], scoped.get("note"))
        self.assertEqual([r["domain"] for r in scoped["rows"]], ["art"])
        self.assertEqual(scoped["rows"][0]["gateway"], 1)

    def test_ledger_isolates_owners_and_keeps_legacy_bridges(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for owner, cid in (("user:alice", "ca"), ("user:bob", "cb")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id=$o, "
                      "n.domain='math'", id=cid, o=owner)
            _seed(s.run, "MATCH (a:Concept{concept_id:'ca'}),(b:Concept{concept_id:'cb'}) "
                  "MERGE (a)-[:RELATED_TO]->(b)")
            _seed(s.run, "MERGE (e:Episode {episode_id:'eb'}) SET e.owner_id='user:bob', e.domain='math'")
            _seed(s.run, "MATCH (e:Episode{episode_id:'eb'}),(c:Concept{concept_id:'ca'}) "
                  "MERGE (e)-[:ABOUT]->(c)")
            _seed(s.run, "MERGE (b:Bridge {bridge_id:'legacy'}) SET b.owner_id='', "
                  "b.source_domain='math', b.target_domain='art'")
            _seed(s.run, "MATCH (b:Bridge{bridge_id:'legacy'}),(c:Concept{concept_id:'ca'}) "
                  "MERGE (b)-[:CONNECTS]->(c)")

        res = q.ledger(owner="user:alice", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        rows = {r["domain"]: r for r in res["rows"]}
        self.assertEqual(list(rows), ["math"])
        m = rows["math"]
        self.assertEqual(m["concepts"], 1)
        self.assertEqual(m["episodic"], 0, "bob 에피소드가 alice 원장에 실림 — SEC-1 위반")
        self.assertEqual(m["unsourced"], 1)
        self.assertEqual(m["orphan"], 0)
        self.assertEqual(m["gateway"], 1)

    def test_ledger_route_requires_owner(self):
        from api.server import VincApp

        store = self._fresh_store()
        app = VincApp(store=store)
        code, out = app.read_ledger({"owner": "u"})
        self.assertEqual(code, 200, out)
        self.assertTrue(out.get("executed"), out)
        with self.assertRaises(Exception):
            app.read_ledger({})
        store.close()

    def test_ego_ledger_plans_bind_on_fresh_schema(self):
        from api import query as q

        store = self._fresh_store()
        plans = {
            "ledger_origin_plan(ids)": q.ledger_origin_plan(owner="u", ids=["concept:a"]),
            "ledger_link_plan(ids)": q.ledger_link_plan(owner="u", ids=["concept:a"]),
        }
        failed = []
        for name, plan in plans.items():
            res = q.execute(plan, store=store)
            if not res.get("executed"):
                failed.append(f"{name}: {res.get('note')}")
        store.close()
        self.assertEqual(failed, [], "ego 원장 플랜이 실엔진에서 바인드 실패")

    def test_ego_ledger_rollup_splits_domains(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("s", "math"), ("n1", "math"), ("n2", "art"),
                             ("deep2", "math"), ("deep3", "math")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain=$d", id=cid, d=dom)
            for a, b in (("s", "n1"), ("s", "n2"), ("n1", "deep2"), ("deep2", "deep3")):
                _seed(s.run, "MATCH (x:Concept{concept_id:$a}),(y:Concept{concept_id:$b}) "
                      "MERGE (x)-[:RELATED_TO]->(y)", a=a, b=b)
            _seed(s.run, "MERGE (e:Episode {episode_id:'ep'}) SET e.owner_id='u', e.domain='math'")
            _seed(s.run, "MATCH (e:Episode{episode_id:'ep'}),(c:Concept{concept_id:'s'}) "
                  "MERGE (e)-[:ABOUT]->(c)")

        res = q.ledger(owner="u", seed="s", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "seed")
        self.assertEqual(res["population"], 4)
        rows = {r["domain"]: r for r in res["rows"]}
        self.assertEqual(sorted(rows), ["art", "math"])
        m = rows["math"]
        self.assertEqual(m["concepts"], 3)
        self.assertEqual((m["episodic"], m["record"], m["unsourced"]), (1, 0, 2))
        self.assertEqual((m["connected"], m["gateway"], m["orphan"]), (2, 1, 0))
        self.assertEqual(m["episodic"] + m["record"] + m["unsourced"], m["concepts"])
        self.assertEqual(m["connected"] + m["gateway"] + m["orphan"], m["concepts"])
        a = rows["art"]
        self.assertEqual((a["concepts"], a["gateway"], a["orphan"]), (1, 1, 0))
        self.assertEqual(res["rows"][0]["domain"], "math")

    def test_ego_ledger_link_state_is_global(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("s", "math"), ("n1", "math"), ("ext", "art")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain=$d", id=cid, d=dom)
            for a, b in (("s", "n1"), ("n1", "ext")):
                _seed(s.run, "MATCH (x:Concept{concept_id:$a}),(y:Concept{concept_id:$b}) "
                      "MERGE (x)-[:RELATED_TO]->(y)", a=a, b=b)

        res = q.ledger(owner="u", seed="s", depth=1, store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "seed")
        self.assertEqual(res["population"], 2)
        self.assertEqual([r["domain"] for r in res["rows"]], ["math"])
        m = res["rows"][0]
        self.assertEqual(m["concepts"], 2)
        self.assertEqual((m["connected"], m["gateway"], m["orphan"]), (1, 1, 0))

    def test_ego_ledger_isolates_owners(self):
        from api import query as q

        store = self._fresh_store()
        a_key = pkns.key("user:alice", "as")
        b_key = pkns.key("user:bob", "bs")
        e_key = pkns.key("user:bob", "eb")
        with store.session() as s:
            for owner, cid, key in (("user:alice", "as", a_key),
                                    ("user:bob", "bs", b_key)):
                s.run("MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.owner_id=$o, "
                      "n.domain='math'", id=key, t=cid, o=owner)
            s.run("MATCH (a:Concept{concept_id:$a}),(b:Concept{concept_id:$b}) "
                  "MERGE (a)-[:RELATED_TO]->(b)", a=a_key, b=b_key)
            s.run("MERGE (e:Episode {episode_id:$i}) SET e.owner_id='user:bob', "
                  "e.domain='math'", i=e_key)
            s.run("MATCH (e:Episode{episode_id:$i}),(c:Concept{concept_id:$c}) "
                  "MERGE (e)-[:ABOUT]->(c)", i=e_key, c=a_key)

        res = q.ledger(owner="user:alice", seed="as", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "seed")
        self.assertEqual(res["population"], 1, "bob 개념이 모집단에 혼입 — SEC-1 위반")
        m = {r["domain"]: r for r in res["rows"]}["math"]
        self.assertEqual(m["concepts"], 1)
        self.assertEqual(m["episodic"], 0, "bob 에피소드가 출처로 실림 — SEC-1 위반")
        self.assertEqual(m["unsourced"], 1)
        self.assertEqual(m["orphan"], 1, "교차 소유자 엣지가 차수에 기여 — SEC-1 위반")
        self.assertEqual(m["gateway"], 0)

    def test_ego_ledger_orphan_seed(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (n:Concept {concept_id:'lone'}) SET n.title='L', n.owner_id='u', "
                  "n.domain='math'")

        res = q.ledger(owner="u", seed="lone", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "seed")
        self.assertEqual(res["population"], 1)
        m = res["rows"][0]
        self.assertEqual((m["domain"], m["concepts"]), ("math", 1))
        self.assertEqual((m["unsourced"], m["orphan"]), (1, 1))

    def test_ego_ledger_episode_seed_population_is_attachments(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("c1", "math"), ("c2", "art")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain=$d", id=cid, d=dom)
            _seed(s.run, "MERGE (e:Episode {episode_id:'episode:ep'}) SET e.title='E', "
                  "e.owner_id='u', e.domain='math'")
            for cid in ("c1", "c2"):
                _seed(s.run, "MATCH (e:Episode{episode_id:'episode:ep'}),(c:Concept{concept_id:$id}) "
                      "MERGE (e)-[:ABOUT]->(c)", id=cid)

        res = q.ledger(owner="u", seed="episode:ep", store=store)
        store.close()
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "seed")
        self.assertEqual(res["population"], 2)
        rows = {r["domain"]: r for r in res["rows"]}
        self.assertEqual(sorted(rows), ["art", "math"])
        for dom in ("math", "art"):
            self.assertEqual((rows[dom]["concepts"], rows[dom]["episodic"],
                              rows[dom]["orphan"]), (1, 1, 1))

    def test_ego_ledger_empty_ego_reports_population_zero(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (e:Episode {episode_id:'episode:bare'}) SET e.owner_id='u', "
                  "e.domain='math'")

        for seed in ("ghost", "episode:bare"):
            res = q.ledger(owner="u", seed=seed, store=store)
            self.assertTrue(res["executed"], f"{seed}: {res.get('note')}")
            self.assertEqual(res["rows"], [], seed)
            self.assertEqual(res["scope"], "seed", seed)
            self.assertEqual(res["population"], 0, seed)
        store.close()

    def test_ledger_without_seed_keeps_scope_echo(self):
        from api import query as q

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("a", "math"), ("b", "art")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u', "
                      "n.domain=$d", id=cid, d=dom)

        res = q.ledger(owner="u", store=store)
        self.assertTrue(res["executed"], res.get("note"))
        self.assertEqual(res["scope"], "all")
        self.assertEqual(res["population"], 2)
        scoped = q.ledger(owner="u", domain="math", store=store)
        store.close()
        self.assertTrue(scoped["executed"], scoped.get("note"))
        self.assertEqual(scoped["scope"], "domain")
        self.assertEqual(scoped["population"], 1)
        self.assertEqual([r["domain"] for r in scoped["rows"]], ["math"])

    def test_graph_route_parses_comma_joined_topics(self):
        from api.server import VincApp

        store = self._fresh_store()
        with store.session() as s:
            for cid, dom in (("p", "vinc"), ("q", "vinc/design"),
                             ("z", "neo4j/storage"), ("w", "other")):
                _seed(s.run, "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, "
                      "n.owner_id='u', n.domain=$dom", id=cid, dom=dom)
        app = VincApp(store=store)

        def ids(params):
            code, out = app.read_graph({"owner": "u", **params})
            self.assertEqual(code, 200, out)
            return {n["id"] for n in out.get("nodes", []) if n["id"] in {"p", "q", "z", "w"}}

        self.assertEqual(ids({"domains": "vinc"}), {"p", "q"})
        self.assertEqual(ids({"domains": "vinc,neo4j/storage"}), {"p", "q", "z"})
        self.assertEqual(ids({"domains": " vinc , , "}), {"p", "q"})
        self.assertEqual(ids({}), {"p", "q", "z", "w"})
        store.close()

    def test_ledger_route_forwards_seed_and_depth(self):
        from api.server import VincApp

        store = self._fresh_store()
        with store.session() as s:
            _seed(s.run, "MERGE (n:Concept {concept_id:'rs'}) SET n.title='R', n.owner_id='u', "
                  "n.domain='math'")
        app = VincApp(store=store)
        code, out = app.read_ledger({"owner": "u", "seed": "rs", "depth": "1"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out.get("scope"), "seed", out)
        self.assertEqual(out.get("population"), 1, out)
        code, out = app.read_ledger({"owner": "u"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out.get("scope"), "all", out)
        store.close()


class _HalfBrokenStore:

    def __init__(self, rows):
        self._rows = rows

    def run(self, cypher, params=None):
        if "CONNECTS" in cypher:
            raise RuntimeError("Binder exception: rel table not found")
        return self._rows

    def close(self):
        raise AssertionError("주입 스토어를 execute 가 닫았다")


class ViewViewpointsPureContracts(unittest.TestCase):

    def test_ledger_degrades_when_the_link_plan_fails(self):
        from api import query as q

        store = _HalfBrokenStore([{"id": "c1", "domain": "math", "ts": "", "mark": "all"}])
        res = q.ledger(owner="u", store=store)
        self.assertFalse(res["executed"], "연결 축이 죽었는데 executed=true 로 응답")
        self.assertEqual(res["rows"], [])
        self.assertIn("RuntimeError", res.get("note", ""))

    def test_shape_graph_upgrades_empty_ts_only(self):
        from api import query as q

        rows = [
            {"id": "a", "label": "A", "domain": "math", "ts": "2026-07-01",
             "target": "b", "target_label": "B", "target_domain": "math"},
            {"id": "b", "label": "B 나중", "domain": "art", "ts": "2026-07-02"},
        ]
        by_id = {n["id"]: n for n in q.shape_graph(rows)["nodes"]}
        self.assertEqual(by_id["b"]["ts"], "2026-07-02")
        self.assertEqual(by_id["b"]["label"], "B")
        self.assertEqual(by_id["b"]["domain"], "math")
        self.assertEqual(by_id["a"]["ts"], "2026-07-01")


if __name__ == "__main__":
    unittest.main()
