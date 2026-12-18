# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.backend import open_store        # noqa: E402
from store.config import load_config         # noqa: E402
from store import migrate                     # noqa: E402
from api import docstore as ds                # noqa: E402


class MigrationRoundTripTests(unittest.TestCase):

    def _seed(self, store):
        with store.session() as s:
            for cid, title in (("c:a", "Alpha"), ("c:b", "Beta")):
                s.run("MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.owner_id='u', "
                      "n.domain='math', n.tags=['x','y'], n.updated_at='hlc1', n.rev=2",
                      id=cid, t=title)
            s.run("MERGE (e:Episode {episode_id:'e:1'}) SET e.title='Ep', e.owner_id='u', "
                  "e.pinned=true, e.access_count=7, e.tags=['t1']")
            s.run("MATCH (a:Concept{concept_id:'c:a'}),(b:Concept{concept_id:'c:b'}) "
                  "MERGE (a)-[r:RELATED_TO]->(b) SET r.evidence='근거문', r.confidence=0.8")
            s.run("MATCH (e:Episode{episode_id:'e:1'}),(c:Concept{concept_id:'c:a'}) "
                  "MERGE (e)-[:ABOUT]->(c)")

    def test_round_trip_preserves_nodes_edges_and_signals(self):
        import tempfile
        cfg = load_config({"data_dir": tempfile.mkdtemp() + "/src"})
        src = open_store(cfg)
        src.provision(dim=cfg.embedding_dim)
        self._seed(src)
        dump = migrate.export_store(src)
        src.close()

        self.assertEqual(len(dump["nodes"]["Concept"]), 2)
        self.assertEqual(len(dump["nodes"]["Episode"]), 1)
        ep = dump["nodes"]["Episode"][0]
        self.assertTrue(ep["pinned"])
        self.assertEqual(ep["access_count"], 7)
        ca = next(n for n in dump["nodes"]["Concept"] if n["concept_id"] == "c:a")
        self.assertEqual(ca["rev"], 2)
        self.assertEqual(set(ca["tags"]), {"x", "y"})
        rel = next(e for e in dump["edges"] if e["label"] == "RELATED_TO")
        self.assertEqual(rel["props"]["evidence"], "근거문")
        self.assertAlmostEqual(rel["props"]["confidence"], 0.8)
        self.assertTrue(any(e["label"] == "ABOUT" for e in dump["edges"]))

        import tempfile
        cfg2 = load_config({"data_dir": tempfile.mkdtemp() + "/db2"})
        dst = open_store(cfg2)
        stats = migrate.import_store(dst, dump, dim=cfg2.embedding_dim)
        self.assertEqual(stats["nodes"], 3)
        self.assertGreaterEqual(stats["edges"], 2)
        got = dst.run("MATCH (e:Episode) RETURN e.pinned AS p, e.access_count AS a")
        self.assertTrue(got[0]["p"])
        self.assertEqual(got[0]["a"], 7)
        rr = dst.run("MATCH ()-[r:RELATED_TO]->() RETURN r.evidence AS e, r.confidence AS c")
        self.assertEqual(rr[0]["e"], "근거문")
        self.assertAlmostEqual(float(rr[0]["c"]), 0.8)
        dst.close()

    def test_왕복이_엣지의_출생을_보존한다(self):
        import tempfile
        from store import embedded_schema as es
        pks = {lbl: spec["pk"] for lbl, spec in es.node_table_specs().items()}
        born = {}
        cfg = load_config({"data_dir": tempfile.mkdtemp() + "/src"})
        src = open_store(cfg)
        src.provision(dim=cfg.embedding_dim)
        for i, rel in enumerate(es.EDGE_BIRTH_RELS):
            spec = next(s for s in es.rel_table_specs() if s["label"] == rel)
            a, b = spec["from"], spec["to"]
            aid, bid = f"{a.lower()}:{rel.lower()}-a", f"{b.lower()}:{rel.lower()}-b"
            born[rel] = f"2026-01-{i + 1:02d}T00:00:00Z"
            src.run(f"MERGE (x:{a} {{{pks[a]}: $i}})", {"i": aid})
            src.run(f"MERGE (y:{b} {{{pks[b]}: $i}})", {"i": bid})
            src.run(f"MATCH (x:{a} {{{pks[a]}: $a}}), (y:{b} {{{pks[b]}: $b}}) "
                    f"CREATE (x)-[:{rel} {{created: $c}}]->(y)",
                    {"a": aid, "b": bid, "c": born[rel]})
        dump = migrate.export_store(src)
        src.close()
        dumped = {e["label"]: e["props"].get("created") for e in dump["edges"]}
        self.assertEqual({r: dumped.get(r) for r in born}, born, "덤프에 출생이 없다")

        cfg2 = load_config({"data_dir": tempfile.mkdtemp() + "/dst"})
        dst = open_store(cfg2)
        migrate.import_store(dst, dump, dim=cfg2.embedding_dim)
        got = {}
        for rel in born:
            rows = dst.run(f"MATCH ()-[r:{rel}]->() RETURN r.created AS c")
            got[rel] = rows[0]["c"] if rows else None
        dst.close()
        self.assertEqual(got, born, "재적재본에서 엣지의 출생이 비었다")


class RebuildPathTests(unittest.TestCase):

    def _mkstore(self, dim: int | None = None):
        import tempfile
        over = {"data_dir": tempfile.mkdtemp() + "/db"}
        if dim == 1024:
            over["embedding_model"] = "BAAI/bge-m3"
        cfg = load_config(over)
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        return st, cfg

    def _seed_docs(self, store, n: int):
        for i in range(n):
            ds.put_doc(store, owner="u", doc_id=f"doc:{i}", title=f"T{i}",
                       text=f"재구축 리허설 문서 {i}\n\nrebuild rehearsal body {i}",
                       link=False)
        ds.switch_embed_model(store, "intfloat/multilingual-e5-base")

    def test_왕복이_문서_정체성과_커서를_보존한다(self):
        from store import pkns
        src, _ = self._mkstore()
        self._seed_docs(src, 3)
        d0 = pkns.key("u", "doc:0")
        dgone = pkns.key("u", "doc:gone")
        src.run("MATCH (d:_DocMeta) WHERE d.doc_id=$d SET d.sync_seq = 41", {"d": d0})
        src.run("MERGE (t:_DocTombstone {doc_id:$d}) SET t.owner_id='u', "
                "t.deleted_at='hlc9', t.sync_seq=40", {"d": dgone})
        src.run("MERGE (m:_SyncMeta {key:'cursor:u'}) SET m.value='42'")
        before = src.run("MATCH (d:_DocMeta) WHERE d.doc_id=$d "
                         "RETURN d.content_hash AS h, d.sync_seq AS s", {"d": d0})[0]
        self.assertTrue(before["h"], "seed 가 content_hash 를 안 남겼다 — 전제 붕괴")

        dump = migrate.export_store(src, raw=pkns.enabled())
        src.close()
        dst, cfg2 = self._mkstore()
        migrate.import_store(dst, dump, dim=cfg2.embedding_dim)

        got = dst.run("MATCH (d:_DocMeta) WHERE d.doc_id=$d "
                      "RETURN d.content_hash AS h, d.sync_seq AS s, d.title AS t", {"d": d0})[0]
        self.assertEqual(got["h"], before["h"], "content_hash 유실 — 변경감지가 죽는다")
        self.assertEqual(int(got["s"]), 41, "sync_seq 유실 — 동기화 커서가 되감긴다")
        self.assertEqual(got["t"], "T0")
        tomb = dst.run("MATCH (t:_DocTombstone) RETURN count(t) AS c")[0]["c"]
        self.assertEqual(int(tomb), 1, "삭제 표식 유실 — 다음 동기화에서 부활한다")
        cur = dst.run("MATCH (m:_SyncMeta) WHERE m.key='cursor:u' RETURN m.value AS v")
        self.assertEqual(cur[0]["v"], "42", "_SyncMeta 커서 유실")
        dst.close()

    def test_스키마_버전은_덤프가_아니라_대상의_사실이다(self):
        from store import embedded_schema as es
        src, _ = self._mkstore()
        dump = migrate.export_store(src)
        src.close()
        dump["meta"]["_SchemaMeta"] = [{"key": "schema_version", "value": "3"}]
        dst, cfg2 = self._mkstore()
        migrate.import_store(dst, dump, dim=cfg2.embedding_dim)
        v = dst.run("MATCH (m:_SchemaMeta) WHERE m.key='schema_version' "
                    "RETURN m.value AS v")
        self.assertEqual(int(v[0]["v"]), es.SCHEMA_VERSION)
        dst.close()

    def test_재구축이_전_문서를_재큐한다(self):
        n = 4
        src, _ = self._mkstore()
        self._seed_docs(src, n)
        dst, cfg2 = self._mkstore(dim=1024)
        self.assertEqual(cfg2.embedding_dim, 1024, "차원이 안 바뀌면 재구축 시험이 아니다")
        out = migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
        src.close()

        self.assertEqual(out["docs"], n)
        self.assertEqual(out["requeued"], n, "재큐 0건 = 재임베딩이 안 일어난다")
        pend = dst.run("MATCH (d:_DocMeta) WHERE d.needs_embed = 1 RETURN count(d) AS c")
        self.assertEqual(int(pend[0]["c"]), n)
        dims = [r for r in dst.run("CALL TABLE_INFO('ChunkVec') RETURN *")
                if r.get("name") == "embedding"]
        self.assertIn("1024", str(dims[0]["type"]), f"벡터 열이 안 넓어졌다: {dims}")
        dst.close()

    def test_재구축_직후_FTS_가_답한다__재임베딩_전에(self):
        src, _ = self._mkstore()
        self._seed_docs(src, 3)
        dst, _ = self._mkstore(dim=1024)
        try:
            migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        finally:
            src.close()
        self.assertEqual(int(dst.run("MATCH (v:ChunkVec) RETURN count(v) AS c")[0]["c"]), 0)
        hits = dst.fulltext_search("rehearsal", 5)
        dst.close()
        self.assertTrue(hits, "재구축 직후 FTS 가 답하지 않는다 — 재충전 창이 검색 불능")

    def test_재임베딩이_중간에_끊겨도_검색이_산다(self):
        src, _ = self._mkstore()
        self._seed_docs(src, 4)
        dst, _ = self._mkstore(dim=1024)
        try:
            migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        finally:
            src.close()
        pend = ds.pending_embed_chunks(dst, limit=1)
        self.assertTrue(pend, "재큐가 비어 있다 — 앞의 테스트가 먼저 깨질 것이다")
        ds.apply_embeddings(dst, pend[0]["doc_id"],
                            {r["chunk_id"]: [[0.0] * 1024] for r in pend},
                            owner=pend[0]["owner"])
        left = dst.run("MATCH (d:_DocMeta) WHERE d.needs_embed = 1 RETURN count(d) AS c")
        self.assertGreater(int(left[0]["c"]), 0, "전부 끝나 버려 중단 상황이 아니다")
        hits = dst.fulltext_search("rehearsal", 5)
        dst.close()
        self.assertTrue(hits, "재임베딩 중단 상태에서 FTS 가 죽었다")

    def test_재구축이_노드_미러_벡터도_버린다(self):
        src, _ = self._mkstore()
        self._seed_docs(src, 2)
        src.run("CREATE (:NodeVec {vec_id:'u#concept:x', node_id:'concept:x', kind:'concept', "
                "owner_id:'u', title:'X', text:'X', model:'e5', embedding:$e})",
                {"e": [0.0] * 768})
        dst, _ = self._mkstore(dim=1024)
        try:
            out = migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        finally:
            src.close()
        self.assertEqual(out["node_vectors_dropped"], 1)
        self.assertEqual(int(dst.run("MATCH (v:NodeVec) RETURN count(v) AS c")[0]["c"]), 0)
        self.assertEqual(migrate.vector_dim(dst, "NodeVec"), 1024)
        dst.close()

    def test_차원_이행_훅은_다를_때만_재구축해_갈아_끼운다(self):
        import os
        import tempfile
        from unittest import mock
        src, cfg = self._mkstore()
        self._seed_docs(src, 3)
        path = cfg.data_dir
        src.close()
        snap = tempfile.mkdtemp() + "/snap"
        try:
            with mock.patch.dict(os.environ, {"VINC_STORE_SNAPSHOT": snap}):
                out = migrate.migrate_dim_if_needed(path, model="BAAI/bge-m3", target_dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        self.assertTrue(out["changed"])
        self.assertEqual(out["previous_dim"], 768)
        self.assertEqual((out["docs"], out["requeued"]), (3, 3))
        self.assertTrue(os.path.exists(out["kept"]), "옛 스토어가 되돌림용으로 남아야 한다")
        self.assertEqual(out.get("kept_on_volume"), f"{snap}.pre-768",
                         out.get("kept_on_volume_error"))
        self.assertTrue(os.path.exists(f"{snap}.pre-768"), "되돌림 사본이 볼륨에 없다")
        st = open_store(load_config({"data_dir": path, "embedding_model": "BAAI/bge-m3"}))
        try:
            self.assertEqual(migrate.vector_dim(st, "ChunkVec"), 1024)
            n = st.run("MATCH (d:_DocMeta) RETURN count(d) AS c")[0]["c"]
            self.assertEqual(int(n), 3, "문서가 재구축에서 사라졌다")
            self.assertEqual(ds.embed_model_state(st)["stored"], "BAAI/bge-m3",
                             "워커가 같은 이름을 들고 와야 재큐를 두 번 하지 않는다")
        finally:
            st.close()
        again = migrate.migrate_dim_if_needed(path, model="BAAI/bge-m3", target_dim=1024, requeue=ds.switch_embed_model)
        self.assertFalse(again["changed"], "차원이 같으면 아무것도 안 해야 한다(멱등)")

    def _seed_v17_source(self, store):
        from store import pkns
        self._seed_docs(store, 3)
        a, b = pkns.key("user:a", "concept:a"), pkns.key("user:a", "concept:b")
        for k in (a, b):
            store.run("MERGE (c:Concept {concept_id: $k}) SET c.owner_id = 'user:a', "
                      "c.title = 'X'", {"k": k})
        store.run("MATCH (a:Concept {concept_id: $a}), (b:Concept {concept_id: $b}) "
                  "MERGE (a)-[:RELATED_TO]->(b)", {"a": a, "b": b})
        store.run("DROP TABLE NodeVec")
        store.run("CREATE NODE TABLE NodeVec(node_id STRING, kind STRING, owner_id STRING, "
                  "title STRING, text STRING, model STRING, embedding FLOAT[768], "
                  "PRIMARY KEY(node_id))")
        store.run("CREATE (:NodeVec {node_id:'concept:a', kind:'concept', owner_id:'user:a', "
                  "title:'X', text:'X', model:'e5', embedding:$e})", {"e": [0.0] * 768})
        store.run("MERGE (m:_SchemaMeta {key:'schema_version'}) SET m.value = '17'")
        return a, b

    def _assert_rebuilt_intact(self, store, a, b):
        n = store.run("MATCH (c:Concept) RETURN count(c) AS c")[0]["c"]
        self.assertEqual(int(n), 2, "개념이 재구축에서 사라졌다")
        e = store.run("MATCH (x:Concept {concept_id: $a})-[r:RELATED_TO]->"
                      "(y:Concept {concept_id: $b}) RETURN count(r) AS c", {"a": a, "b": b})
        self.assertEqual(int(e[0]["c"]), 1, "엣지가 재구축에서 사라졌다")
        d = store.run("MATCH (d:_DocMeta) RETURN count(d) AS c")[0]["c"]
        self.assertEqual(int(d), 3, "_DocMeta 가 재구축에서 사라졌다")
        self.assertEqual(migrate.vector_dim(store, "NodeVec"), 1024)

    def test_v17_노드_미러를_가진_원본도_재구축된다(self):
        src, _ = self._mkstore()
        a, b = self._seed_v17_source(src)
        dst, _ = self._mkstore(dim=1024)
        try:
            out = migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        finally:
            src.close()
        try:
            self.assertEqual((out["docs"], out["requeued"]), (3, 3))
            self.assertEqual(out["node_vectors_dropped"], 1)
            self._assert_rebuilt_intact(dst, a, b)
        finally:
            dst.close()

    def test_차원_이행_훅이_v17_노드_미러_원본을_읽기만_하고_갈아_끼운다(self):
        import os
        import tempfile
        from unittest import mock
        src, cfg = self._mkstore()
        a, b = self._seed_v17_source(src)
        path = cfg.data_dir
        src.close()
        try:
            with mock.patch.dict(os.environ, {"VINC_STORE_SNAPSHOT": tempfile.mkdtemp() + "/s"}):
                out = migrate.migrate_dim_if_needed(path, model="BAAI/bge-m3", target_dim=1024, requeue=ds.switch_embed_model)
        except RuntimeError as exc:
            if "확장" in str(exc) or "extension" in str(exc).lower():
                self.skipTest(f"FTS 확장 미가용 — {exc}")
            raise
        self.assertTrue(out["changed"])
        self.assertEqual((out["docs"], out["requeued"]), (3, 3))
        st = open_store(load_config({"data_dir": path, "embedding_model": "BAAI/bge-m3"}))
        try:
            self._assert_rebuilt_intact(st, a, b)
        finally:
            st.close()
        kept = open_store(load_config({"data_dir": out["kept"]}))
        try:
            v = kept.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
            self.assertEqual(v[0]["v"], "17", "되돌림 사본이 마이그레이션됐다")
            self.assertFalse(kept._node_vec_rekeyed(), "되돌림 사본의 미러가 재키잉됐다")
        finally:
            kept.close()

    def test_네임스페이스_스토어의_재구축은_물리_키를_지킨다(self):
        import os
        from unittest import mock
        from store import pkns
        with mock.patch.dict(os.environ, {"VINC_PK_NAMESPACED": "on"}):
            src, _ = self._mkstore()
            for o in ("user:a", "user:b"):
                src.run("MERGE (c:Concept {concept_id: $k}) SET c.owner_id = $o, c.title = 'X'",
                        {"k": pkns.key(o, "concept:x"), "o": o})
            dst, _ = self._mkstore(dim=1024)
            try:
                migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
            except RuntimeError as exc:
                if "확장" in str(exc) or "extension" in str(exc).lower():
                    self.skipTest(f"FTS 확장 미가용 — {exc}")
                raise
            finally:
                src.close()
            rows = dst.run("MATCH (c:Concept) WHERE c.title = 'X' RETURN c.owner_id AS o")
            self.assertEqual(len(rows), 2, "두 소유자의 같은 논리 id 가 한 행으로 접혔다")
            for o in ("user:a", "user:b"):
                hit = dst.run("MATCH (c:Concept {concept_id: $k}) RETURN c.owner_id AS o",
                              {"k": pkns.key(o, "concept:x")})
                self.assertEqual([r["o"] for r in hit], [o], f"{o} 의 물리 키로 정확 조회가 안 된다")
            dst.close()

    def test_네임스페이스_런타임에서_논리_키_스토어는_재구축을_거절한다(self):
        import os
        from unittest import mock
        for label, pk in (("Concept", "concept_id"), ("Bridge", "bridge_id"),
                          ("Entity", "entity_id")):
            with self.subTest(label=label):
                src, _ = self._mkstore()
                src.run(f"MERGE (c:{label} {{{pk}: '{label.lower()}:bare'}}) "
                        "SET c.owner_id = 'user:a', c.title = 'B'")
                dst, _ = self._mkstore(dim=1024)
                with mock.patch.dict(os.environ, {"VINC_PK_NAMESPACED": "on"}):
                    with self.assertRaises(RuntimeError) as ctx:
                        migrate.rebuild_store(src, dst, model="BAAI/bge-m3", dim=1024, requeue=ds.switch_embed_model)
                self.assertIn("migrate_pk_namespacing", str(ctx.exception))
                self.assertIn(label, str(ctx.exception))
                src.close()
                dst.close()


class SchemaLagExportTests(unittest.TestCase):

    def _mkstore(self):
        import tempfile
        cfg = load_config({"data_dir": tempfile.mkdtemp() + "/db"})
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        return st, cfg

    def test_열이_모자란_라벨도_행을_잃지_않는다(self):
        st, _cfg = self._mkstore()
        try:
            with st.session() as s:
                s.run("MERGE (n:Record {record_id:'r:1'}) SET n.title='보존', "
                      "n.owner_id='u', n.content_time='2026-01-01'")
            st.run("ALTER TABLE Record DROP content_time")
            dump = migrate.export_store(st)
            rows = dump["nodes"].get("Record") or []
            self.assertEqual(len(rows), 1, "열 하나가 없다고 행이 사라지면 안 된다")
            self.assertEqual(rows[0]["record_id"], "r:1")
            self.assertEqual(rows[0]["title"], "보존")
            self.assertNotIn("content_time", rows[0], "없는 열은 덤프에도 없다")
        finally:
            st.close()

    def test_출생_열이_없는_관계도_엣지를_잃지_않는다(self):
        st, _cfg = self._mkstore()
        try:
            with st.session() as s:
                s.run("MERGE (a:Concept {concept_id:'c:a'}) SET a.owner_id='u'")
                s.run("MERGE (b:Concept {concept_id:'c:b'}) SET b.owner_id='u'")
                s.run("MATCH (a:Concept{concept_id:'c:a'}),(b:Concept{concept_id:'c:b'}) "
                      "CREATE (a)-[:RELATED_TO {evidence: '근거'}]->(b)")
            st.run("ALTER TABLE RELATED_TO DROP created")
            dump = migrate.export_store(st)
            rels = [e for e in dump["edges"] if e["label"] == "RELATED_TO"]
            self.assertEqual(len(rels), 1, "출생 열이 없다고 엣지가 사라지면 안 된다")
            self.assertEqual(rels[0]["props"].get("evidence"), "근거")
            self.assertNotIn("created", rels[0]["props"], "없는 열은 덤프에도 없다")
        finally:
            st.close()

    def test_미프로비저닝_스토어는_그대로_빈_집합이다(self):
        import tempfile
        cfg = load_config({"data_dir": tempfile.mkdtemp() + "/db"})
        st = open_store(cfg)
        try:
            dump = migrate.export_store(st)
            self.assertEqual(dump["nodes"].get("Record"), [])
            self.assertEqual(dump["nodes"].get("Concept"), [])
            self.assertEqual(dump["edges"], [])
        finally:
            st.close()


class DialectMatrixTests(unittest.TestCase):

    def setUp(self):
        import tempfile
        cfg = load_config({"data_dir": tempfile.mkdtemp() + "/db"})
        self.store = open_store(cfg)
        self.store.provision(dim=cfg.embedding_dim)
        with self.store.session() as s:
            for cid in ("a", "b", "c"):
                s.run("MERGE (n:Concept {concept_id:$id}) SET n.title=$id, n.owner_id='u'", id=cid)
            for x, y in (("a", "b"), ("b", "c"), ("c", "a")):
                s.run("MATCH (p:Concept{concept_id:$x}),(t:Concept{concept_id:$y}) "
                      "MERGE (p)-[:RELATED_TO]->(t)", x=x, y=y)

    def tearDown(self):
        self.store.close()

    def test_m3_trail_guards_cycle_blowup(self):
        rows = self.store.run(
            "MATCH (n:Concept) WHERE n.concept_id='a' "
            "MATCH p = (n)-[* TRAIL 1..8]-(m) RETURN count(p) AS c")
        self.assertLess(int(rows[0]["c"]), 50)

    def test_m4_label_function_on_relationship(self):
        rows = self.store.run(
            "MATCH (:Concept)-[r]->(:Concept) RETURN DISTINCT label(r) AS rel")
        self.assertIn("RELATED_TO", {r["rel"] for r in rows})

    def test_union_all_ignores_outer_limit(self):
        single = self.store.run("MATCH (c:Concept) RETURN c.concept_id AS id")
        doubled = self.store.run(
            "MATCH (c:Concept) RETURN c.concept_id AS id "
            "UNION ALL MATCH (c:Concept) RETURN c.concept_id AS id")
        self.assertEqual(len(doubled), 2 * len(single))

    def test_shortest_path_dialect(self):
        rows = self.store.run(
            "MATCH p = (a:Concept{concept_id:'a'})-[* ALL SHORTEST 1..8]-(b:Concept{concept_id:'c'}) "
            "RETURN length(p) AS len")
        self.assertTrue(rows)
        self.assertGreaterEqual(int(rows[0]["len"]), 1)


if __name__ == "__main__":
    unittest.main()
