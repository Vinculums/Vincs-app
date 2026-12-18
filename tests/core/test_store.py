# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import config as cfgmod  # noqa: E402
from store import embedded_schema as eschema  # noqa: E402
from store import provision  # noqa: E402


class ConfigTests(unittest.TestCase):
    def test_default_backend_is_embedded(self):
        self.assertEqual(cfgmod.StoreConfig().backend, "embedded")
        self.assertEqual(cfgmod.load_config().backend, "embedded")

    def test_default_embedding_is_local_en_768(self):
        self.assertEqual(cfgmod.DEFAULT_EMBEDDING_MODEL, "local-en")
        self.assertEqual(cfgmod.StoreConfig().embedding_dim, 768)

    def test_embedding_dim_by_model(self):
        self.assertEqual(cfgmod.StoreConfig(embedding_model="local-en-large").embedding_dim, 1024)
        self.assertEqual(cfgmod.StoreConfig(embedding_model="anthropic").embedding_dim, 1024)
        self.assertEqual(cfgmod.StoreConfig(embedding_model="local-en").embedding_dim, 768)

    def test_hf_id_도_같은_표에서_차원이_나온다(self):
        self.assertEqual(
            cfgmod.StoreConfig(embedding_model="intfloat/multilingual-e5-base").embedding_dim, 768)
        self.assertEqual(cfgmod.StoreConfig(embedding_model="BAAI/bge-m3").embedding_dim, 1024)

    def test_별칭이_없으면_워커의_HF_id_가_문이_된다(self):
        saved = {k: os.environ.get(k) for k in ("MEMORY_EMBEDDING_MODEL", "VINC_EMBED_MODEL")}
        try:
            os.environ.pop("MEMORY_EMBEDDING_MODEL", None)
            os.environ["VINC_EMBED_MODEL"] = "BAAI/bge-m3"
            self.assertEqual(cfgmod.load_config().embedding_dim, 1024)
            os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
            self.assertEqual(cfgmod.load_config().embedding_dim, 768)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_미지_모델은_768_로_강등되지_않고_죽는다(self):
        with self.assertRaises(ValueError):
            cfgmod.StoreConfig(embedding_model="bge-m3-오타").embedding_dim

    def test_모델_별칭_목록은_HF_id_를_품지_않는다(self):
        self.assertTrue(all("/" not in a for a in cfgmod.EMBEDDING_MODEL_ALIASES))
        self.assertIn(cfgmod.DEFAULT_EMBEDDING_MODEL, cfgmod.EMBEDDING_MODEL_ALIASES)

    def test_overrides_win_over_env(self):
        old = os.environ.get("MEMORY_DATA_DIR")
        os.environ["MEMORY_DATA_DIR"] = "/tmp/env-dir"
        try:
            c = cfgmod.load_config({"data_dir": "/tmp/override-dir"})
            self.assertEqual(c.data_dir, "/tmp/override-dir")
        finally:
            if old is None:
                os.environ.pop("MEMORY_DATA_DIR", None)
            else:
                os.environ["MEMORY_DATA_DIR"] = old

    def test_backend_env_override(self):
        old = os.environ.get("MEMORY_STORE_BACKEND")
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        try:
            self.assertEqual(cfgmod.load_config().backend, "embedded")
        finally:
            if old is None:
                os.environ.pop("MEMORY_STORE_BACKEND", None)
            else:
                os.environ["MEMORY_STORE_BACKEND"] = old


class EmbeddedSchemaTests(unittest.TestCase):
    def test_node_tables_cover_engine_keys(self):
        ddl = eschema.render_embedded_ddl(dim=768)
        joined = "\n".join(ddl)
        for label in ("Episode", "Concept", "Bridge", "SkillExecution",
                      "Chunk", "LearnerPattern"):
            self.assertIn(f"CREATE NODE TABLE {label}", joined)

    def test_episode_declares_scope_and_preference_columns(self):
        ddl = "\n".join(eschema.render_embedded_ddl(dim=768))
        ep = [s for s in eschema.render_embedded_ddl(dim=768) if "TABLE Episode" in s][0]
        for col in ("episode_id", "owner_id", "tenant_id", "domain",
                    "pinned", "tags", "access_count"):
            self.assertIn(col, ep)
        self.assertIn("PRIMARY KEY(episode_id)", ep)

    def test_chunk_embedding_dim_substituted(self):
        chunk = [s for s in eschema.render_embedded_ddl(dim=768) if "TABLE Chunk" in s][0]
        self.assertIn("FLOAT[768]", chunk)
        self.assertNotIn("{dim}", chunk)

    def test_no_unsubstituted_placeholders(self):
        for s in eschema.render_embedded_ddl(dim=1024):
            self.assertNotIn("{dim}", s)


class ProvisionTests(unittest.TestCase):
    def test_dry_run_returns_ddl_statements(self):
        c = cfgmod.StoreConfig(embedding_model="local-en")
        res = provision.provision(c, dry_run=True)
        self.assertTrue(res.dry_run)
        self.assertEqual(len(res.statements), len(eschema.render_embedded_ddl(dim=768)))
        self.assertEqual(res.applied, 0)
        self.assertTrue(all(s.startswith(("CREATE NODE TABLE", "CREATE REL TABLE"))
                            for s in res.statements))

    def test_relation_tables_declared(self):
        ddl = "\n".join(eschema.render_embedded_ddl(dim=768))
        pairs = ", ".join(f"FROM {a} TO {b}" for a in eschema._PAGE_LABELS
                          for b in eschema._PAGE_LABELS)
        for rel in ("PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM", "RELATED_TO"):
            self.assertIn(f"CREATE REL TABLE {rel}({pairs}, evidence STRING, "
                          "confidence DOUBLE, created STRING, origin STRING)", ddl)
        self.assertIn("CREATE REL TABLE CROSSES(FROM Bridge TO Domain)", ddl)
        for derived in ("CROSSES", "IN_DOMAIN", "MENTIONS", "PARENT_OF"):
            line = next(x for x in ddl.splitlines()
                        if x.startswith(f"CREATE REL TABLE {derived}("))
            self.assertNotIn("created STRING", line, derived)
        self.assertIn("CONNECTS(FROM Bridge TO Concept, FROM Bridge TO Decision, "
                      "role STRING, created STRING)", ddl)
        self.assertIn("CREATE REL TABLE ABOUT(" + ", ".join(
            f"FROM {a} TO {b}" for a in ("Episode", "Decision") for b in eschema._PAGE_LABELS)
            + ", evidence STRING, confidence DOUBLE, created STRING, origin STRING)", ddl)
        self.assertIn("CREATE NODE TABLE Decision(decision_id STRING", ddl)
        self.assertIn("CREATE NODE TABLE _EdgeTombstone(ekey STRING", ddl)
        self.assertIn("CREATE REL TABLE PARENT_OF(FROM Domain TO Domain)", ddl)
        self.assertIn("CREATE REL TABLE PATH_PARENT_OF(FROM Path TO Path)", ddl)
        self.assertIn("CREATE REL TABLE IN_DOMAIN(FROM Concept TO Domain, "
                      "FROM Record TO Domain, FROM Episode TO Domain, "
                      "FROM Decision TO Domain, FROM Entity TO Domain)", ddl)

    def test_multi_pair_rel_specs_expand_per_pair(self):
        specs = eschema.rel_table_specs()
        pairs = {(s["from"], s["to"]) for s in specs if s["label"] == "IN_DOMAIN"}
        self.assertEqual(pairs, {("Concept", "Domain"), ("Record", "Domain"),
                                 ("Episode", "Domain"), ("Decision", "Domain"),
                                 ("Entity", "Domain")})
        self.assertEqual(1, len([s for s in specs if s["label"] == "CROSSES"]))

    def test_louvain_projection_stays_on_one_node_table(self):
        from api import query as q
        self.assertEqual(eschema._LOUVAIN_PROJECTED_LABELS, ("Concept",))
        self.assertEqual(q._LOUVAIN_LABELS, ("Concept",))
        seen = []

        class Rec:
            def run(self, cypher, params=None):
                seen.append(cypher)
                return []
        q._algo_graph(Rec(), "user:x", (eschema._LOUVAIN_PROJECTED_REL,), q._LOUVAIN_LABELS)
        self.assertTrue(seen)
        for cypher in seen:
            for other in ("Decision", "Record", "Episode"):
                self.assertNotIn(f":{other}", cypher, cypher)

    def test_bridge_owner_column_and_v2_migration(self):
        ddl = "\n".join(eschema.render_embedded_ddl(dim=768))
        bridge_ddl = next(s for s in ddl.splitlines() if s.startswith("CREATE NODE TABLE Bridge"))
        self.assertIn("owner_id STRING", bridge_ddl)
        self.assertEqual(eschema.SCHEMA_VERSION, 32)
        self.assertIn("CREATE NODE TABLE NodeVec(vec_id STRING", ddl)
        self.assertEqual(eschema.NODE_VEC_REKEY_VERSION, 18)
        self.assertEqual(eschema.DOMAIN_HIERARCHY_VERSION, 19)
        nodevec_ddl = next(s for s in ddl.splitlines()
                           if s.startswith("CREATE NODE TABLE NodeVec"))
        for col in ("title STRING", "text STRING", "owner_id STRING", "embedding FLOAT["):
            self.assertIn(col, nodevec_ddl)
        self.assertIn("CREATE NODE TABLE _MergeRejection(pair_key STRING", ddl)
        def only(v):
            later = set(eschema.migration_statements(v))
            return [s for s in eschema.migration_statements(v - 1) if s not in later]

        self.assertEqual(only(17), [], "v17 은 ALTER 스텝이 없어야 한다")

        v12 = only(12)
        self.assertIn("ALTER TABLE ABOUT ADD FROM Decision TO Concept", v12)
        self.assertIn("ALTER TABLE MENTIONS ADD FROM Chunk TO Decision", v12)
        self.assertIn("ALTER TABLE IN_DOMAIN ADD FROM Decision TO Domain", v12)
        self.assertTrue(all("Decision" in s for s in v12),
                        "v12 스텝에 결정과 무관한 문이 섞였다")
        widened = ("PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM", "RELATED_TO")
        self.assertFalse([s for s in v12 if s.split()[2] in widened
                          and ("Record" in s or "Episode" in s or "RELATED_TO" in s)], v12)
        v23 = only(23)
        self.assertEqual(len(v23), 3 * 12 + 15 + 4, v23)
        self.assertFalse(set(v23) & set(v12))
        self.assertIn("ALTER TABLE DERIVES_FROM ADD FROM Record TO Episode", v23)
        self.assertIn("ALTER TABLE RELATED_TO ADD FROM Concept TO Decision", v23)
        self.assertIn("ALTER TABLE ABOUT ADD FROM Episode TO Episode", v23)
        self.assertNotIn("ALTER TABLE RELATED_TO ADD FROM Concept TO Concept", v23)
        self.assertEqual(only(24), [f"ALTER TABLE NodeVec ADD {c} STRING DEFAULT ''"
                                    for c in ("colbert", "colbert_books", "colbert_hash")])
        self.assertIn("colbert STRING", nodevec_ddl)
        self.assertEqual([], only(13))
        v14 = only(14)
        self.assertTrue(v14 and all(s.startswith("ALTER TABLE ")
                                    and s.endswith("ADD created STRING DEFAULT ''")
                                    for s in v14), v14)
        self.assertEqual({s.split()[2] for s in v14}, set(eschema.EDGE_BIRTH_RELS))
        v15 = only(15)
        self.assertEqual(v15, ["ALTER TABLE Record ADD valid_from STRING DEFAULT ''",
                               "ALTER TABLE Record ADD valid_until STRING DEFAULT ''"])
        record_ddl = next(s for s in ddl.splitlines()
                          if s.startswith("CREATE NODE TABLE Record"))
        self.assertNotIn("valid_from STRING", record_ddl)
        self.assertNotIn("valid_until STRING", record_ddl)
        self.assertIn("valid_from_date DATE", record_ddl)
        concept_ddl = next(s for s in ddl.splitlines()
                           if s.startswith("CREATE NODE TABLE Concept"))
        self.assertNotIn("valid_from STRING", concept_ddl)
        self.assertNotIn("valid_until STRING", concept_ddl)
        self.assertIn("valid_from_date DATE", concept_ddl)
        self.assertEqual(eschema.migration_statements(26)[:2],
                         ["ALTER TABLE Concept ADD valid_from STRING DEFAULT ''",
                          "ALTER TABLE Concept ADD valid_until STRING DEFAULT ''"])
        self.assertLessEqual(eschema.DOMAIN_HIERARCHY_VERSION, eschema.SCHEMA_VERSION)
        self.assertIn("ALTER TABLE Bridge ADD owner_id STRING DEFAULT ''",
                      eschema.migration_statements(1))
        v0 = eschema.migration_statements(0)
        self.assertIn("ALTER TABLE Bridge ADD owner_id STRING DEFAULT ''", v0)
        self.assertTrue(any("ADD updated_at" in s for s in v0))
        self.assertTrue(any("ADD evidence STRING" in s for s in v0))
        self.assertTrue(any("ADD confidence DOUBLE" in s for s in v0))
        self.assertIn("ALTER TABLE Chunk ADD owner_id STRING DEFAULT ''", v0)
        self.assertIn("ALTER TABLE Chunk ADD char_start INT64 DEFAULT -1", v0)
        self.assertIn("ALTER TABLE _DocMeta ADD sync_seq INT64 DEFAULT 0", v0)
        self.assertIn("ALTER TABLE _DocMeta ADD needs_embed INT64 DEFAULT 0", v0)
        self.assertIn("ALTER TABLE _DocMeta ADD created_at STRING DEFAULT ''", v0)
        self.assertIn("ALTER TABLE Concept ADD content_time STRING DEFAULT ''", v0)
        v3 = eschema.migration_statements(3)
        self.assertTrue(any("Chunk" in s for s in v3))
        self.assertTrue(any("_DocMeta" in s for s in v3))
        v5 = eschema.migration_statements(5)
        self.assertTrue(any("needs_embed" in s for s in v5))
        v7_only = [s for s in eschema.migration_statements(6)
                   if s not in set(eschema.migration_statements(7))]
        self.assertEqual(len(v7_only), 4)
        self.assertTrue(all("DEFAULT ''" in s for s in v7_only))
        self.assertEqual([s for s in eschema.migration_statements(7)
                          if s not in set(eschema.migration_statements(9))], [])
        self.assertEqual(eschema.EPISODE_TIME_BACKFILL_VERSION, 9)

    def test_docmeta_table_and_chunk_ssot_columns(self):
        ddl = "\n".join(eschema.render_embedded_ddl(dim=768))
        chunk_ddl = next(s for s in ddl.splitlines() if s.startswith("CREATE NODE TABLE Chunk"))
        for col in ("owner_id STRING", "char_start INT64", "char_end INT64"):
            self.assertIn(col, chunk_ddl)
        self.assertIn("CREATE NODE TABLE _DocMeta(doc_id STRING", ddl)
        self.assertIn("content_hash STRING", ddl)
        self.assertIn("Chunk", eschema.owner_scoped_labels())

    def test_plan_matches_dim(self):
        c = cfgmod.StoreConfig(embedding_model="local-en-large")
        stmts = provision.plan(c)
        self.assertTrue(any("FLOAT[1024]" in s for s in stmts))


if __name__ == "__main__":
    unittest.main()
