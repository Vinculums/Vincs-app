# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docembed, docreader, docstore as ds, docsync, fragment, nav, query as q  # noqa: E402
from store import pkns  # noqa: E402
from store.backend import open_store  # noqa: E402
from store.config import StoreConfig  # noqa: E402
from store.doc_pkns_migrate import migrate_doc_pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _ = import_driver()

A = "user:019fae48-aaaa-7000-8000-000000000001"
B = "user:019fae48-bbbb-7000-8000-000000000002"
SHARED = "governance.policy"
GHOST = "governance.never-created"


def _open_temp_store(td: str, name: str = "db", *, dim: int = 4):
    st = open_store(StoreConfig(data_dir=os.path.join(td, name)))
    assert st is not None
    st.provision(dim=dim)
    return st


def _strip_doc_id(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("doc_id", "updated_at", "sync_seq")}


@unittest.skipIf(_DRIVER is None, "embedded driver not installed")
class DocPknsIsolationTests(unittest.TestCase):

    def setUp(self):
        prev = os.environ.get("VINC_PK_NAMESPACED")
        self.addCleanup(
            lambda: os.environ.pop("VINC_PK_NAMESPACED", None)
            if prev is None else os.environ.__setitem__("VINC_PK_NAMESPACED", prev))
        os.environ["VINC_PK_NAMESPACED"] = "on"
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.store = _open_temp_store(self._td.name)
        self.addCleanup(self.store.close)

    def tearDown(self):
        pass

    def test_physical_keys_and_no_bare_read(self):
        res = ds.put_doc(self.store, owner=A, doc_id=SHARED, title="Alice Policy",
                         text="Alpha clause about security boundaries.", mirror=True)
        self.assertTrue(res["executed"], res)
        pend = docembed.pending_embed_chunks(self.store, limit=16)
        self.assertEqual(len(pend), 1)
        self.assertEqual(pend[0]["owner"], A)
        self.assertEqual(pend[0]["doc_id"], SHARED)
        emb_res = docembed.apply_embeddings(
            self.store, SHARED, {pend[0]["chunk_id"]: [[1.0, 0.0, 0.0, 0.0]]},
            "test-rt", owner=A)
        self.assertTrue(emb_res["executed"], emb_res)

        dm = self.store.run("MATCH (d:_DocMeta) RETURN d.doc_id AS id, d.owner_id AS o", raw=True)
        self.assertEqual(dm, [{"id": f"{A}{pkns.SEP}{SHARED}", "o": A}])
        ch = self.store.run(
            "MATCH (c:Chunk) RETURN c.chunk_id AS cid, c.doc_id AS did, c.owner_id AS o", raw=True)
        self.assertEqual(ch, [{"cid": f"{A}{pkns.SEP}{SHARED}#00000",
                               "did": f"{A}{pkns.SEP}{SHARED}", "o": A}])
        cv = self.store.run(
            "MATCH (v:ChunkVec) RETURN v.vec_id AS vid, v.chunk_id AS cid, v.doc_id AS did, v.owner_id AS o",
            raw=True)
        self.assertEqual(cv, [{"vid": f"{A}{pkns.SEP}{SHARED}#00000#000",
                               "cid": f"{A}{pkns.SEP}{SHARED}#00000",
                               "did": f"{A}{pkns.SEP}{SHARED}", "o": A}])

        self.assertIsNone(ds.doc_meta(self.store, SHARED))
        self.assertFalse(ds.get_doc(self.store, SHARED)["executed"])
        self.assertEqual(ds.delete_doc(self.store, SHARED).get("deleted_chunks", 0), 0)
        self.assertTrue(ds.get_doc(self.store, SHARED, owner=A)["verified"])

        del_res = ds.delete_doc(self.store, SHARED, owner=A)
        self.assertTrue(del_res["executed"] and del_res["found"])
        tb = self.store.run("MATCH (t:_DocTombstone) RETURN t.doc_id AS id, t.owner_id AS o", raw=True)
        self.assertEqual(tb, [{"id": f"{A}{pkns.SEP}{SHARED}", "o": A}])

    def test_cross_owner_zero_detection_and_shared_human_ids_across_routes(self):
        put_a = ds.put_doc(self.store, owner=A, doc_id=SHARED, title="Alice Governance",
                           text="Alice secret keyword alphaquark.\n\n## Rules\nOnly Alice sees alphaquark.",
                           topic="governance", mirror=True)
        self.assertTrue(put_a["executed"] and put_a["created"], put_a)

        fragment.merge_fragment({"owner": A, "nodes": [
            {"id": "concept:alphaquark", "type": "concept", "title": "alphaquark", "domain": "governance"}]},
            store=self.store)
        fragment.merge_fragment({"owner": B, "nodes": [
            {"id": "concept:alphaquark", "type": "concept", "title": "alphaquark", "domain": "governance"}]},
            store=self.store)

        self.assertEqual(_strip_doc_id(ds.get_doc(self.store, SHARED, owner=B)),
                         _strip_doc_id(ds.get_doc(self.store, GHOST, owner=B)))
        self.assertEqual(_strip_doc_id(ds.delete_doc(self.store, SHARED, owner=B)),
                         _strip_doc_id(ds.delete_doc(self.store, GHOST, owner=B)))
        self.assertEqual(_strip_doc_id(ds.extract_doc(self.store, SHARED, owner=B)),
                         _strip_doc_id(ds.extract_doc(self.store, GHOST, owner=B)))
        self.assertEqual(_strip_doc_id(docembed.reembed_doc(self.store, SHARED, owner=B)),
                         _strip_doc_id(docembed.reembed_doc(self.store, GHOST, owner=B)))
        self.assertEqual(_strip_doc_id(docreader.doc_highlights(self.store, SHARED, "concept:alphaquark", owner=B)),
                         _strip_doc_id(docreader.doc_highlights(self.store, GHOST, "concept:alphaquark", owner=B)))
        self.assertEqual(_strip_doc_id(docreader.doc_context(self.store, SHARED, owner=B)),
                         _strip_doc_id(docreader.doc_context(self.store, GHOST, owner=B)))

        node_b_shared = q.node(f"concept:doc.{SHARED}", owner=B, store=self.store)
        node_b_ghost = q.node(f"concept:doc.{GHOST}", owner=B, store=self.store)
        self.assertFalse(node_b_shared["found"])
        self.assertEqual(node_b_shared["found"], node_b_ghost["found"])

        self.assertEqual(ds.list_docs(self.store, owner=B)["docs"], [])
        b_range = nav.docs_in_range(owner=B, start="2000-01-01", end="2099-01-01",
                                    store=self.store)["items"]
        self.assertFalse(any(SHARED in it["id"] for it in b_range), b_range)

        put_b = ds.put_doc(self.store, owner=B, doc_id=SHARED, title="Bob Governance",
                           text="Bob secret keyword betaquark.\n\n## Rules\nOnly Bob sees betaquark.",
                           topic="governance", mirror=True)
        self.assertTrue(put_b["executed"] and put_b["created"], put_b)
        self.assertEqual(put_b["doc_id"], SHARED)

        got_a = ds.get_doc(self.store, SHARED, owner=A)
        got_b = ds.get_doc(self.store, SHARED, owner=B)
        self.assertIn("alphaquark", got_a["text"])
        self.assertNotIn("betaquark", got_a["text"])
        self.assertIn("betaquark", got_b["text"])
        self.assertNotIn("alphaquark", got_b["text"])

        ctx_a = docreader.doc_context(self.store, SHARED, owner=A)
        ctx_b = docreader.doc_context(self.store, SHARED, owner=B)
        self.assertTrue(ctx_a["executed"] and ctx_b["executed"])
        hl_a = docreader.doc_highlights(self.store, SHARED, "concept:alphaquark", owner=A)
        hl_b = docreader.doc_highlights(self.store, SHARED, "concept:alphaquark", owner=B)
        self.assertTrue(hl_a["executed"] and len(hl_a["ranges"]) > 0)
        self.assertTrue(hl_b["executed"] and len(hl_b["ranges"]) == 0)

        ext_b = ds.extract_doc(self.store, SHARED, owner=B, apply=True,
                               candidates=[{"title": "BetaRule", "one_liner": "Bob rule"}])
        self.assertTrue(ext_b["executed"], ext_b)

        pend = docembed.pending_embed_chunks(self.store, limit=16)
        owners_pending = {(c["owner"], c["doc_id"]) for c in pend}
        self.assertEqual(owners_pending, {(A, SHARED), (B, SHARED)})
        for c in pend:
            vec = [1.0, 0.0, 0.0, 0.0] if c["owner"] == A else [0.0, 1.0, 0.0, 0.0]
            ap = docembed.apply_embeddings(self.store, c["doc_id"], {c["chunk_id"]: [vec]},
                                           "rt", owner=c["owner"])
            self.assertTrue(ap["executed"] and ap["cleared"], ap)

        try:
            self.store.build_search_indexes(dim=4)
        except Exception:
            pass
        fts_a = self.store.fulltext_search("alphaquark", 5, {"owner_id": A, "doc_id": SHARED})
        fts_b = self.store.fulltext_search("alphaquark", 5, {"owner_id": B, "doc_id": SHARED})
        self.assertTrue(len(fts_a) >= 1 and len(fts_b) == 0)
        vec_a = self.store.vector_search([1.0, 0.0, 0.0, 0.0], 5, {"owner_id": A, "doc_id": SHARED})
        vec_b = self.store.vector_search([0.0, 1.0, 0.0, 0.0], 5, {"owner_id": B, "doc_id": SHARED})
        self.assertEqual(len(vec_a), 1)
        self.assertEqual(len(vec_b), 1)
        self.assertIn("alphaquark", vec_a[0]["text"])
        self.assertIn("betaquark", vec_b[0]["text"])

        exp_a = docsync.export_docs(self.store, owner=A, since=0)
        exp_b = docsync.export_docs(self.store, owner=B, since=0)
        self.assertEqual([d["doc_id"] for d in exp_a["docs"]], [SHARED])
        self.assertEqual([d["doc_id"] for d in exp_b["docs"]], [SHARED])
        self.assertNotIn(pkns.SEP, str(exp_a))
        self.assertNotIn(pkns.SEP, str(exp_b))

        dst = _open_temp_store(self._td.name, "sync_dst")
        try:
            imp_a = docsync.import_docs(dst, owner=A, payload=exp_a, trusted_sender=True)
            imp_b = docsync.import_docs(dst, owner=B, payload=exp_b, trusted_sender=True)
            self.assertEqual(imp_a["applied"], 1)
            self.assertEqual(imp_b["applied"], 1)
            self.assertIn("alphaquark", ds.get_doc(dst, SHARED, owner=A)["text"])
            self.assertIn("betaquark", ds.get_doc(dst, SHARED, owner=B)["text"])
        finally:
            dst.close()

        reemb_b = docembed.reembed_doc(self.store, SHARED, owner=B)
        self.assertTrue(reemb_b["executed"])
        self.assertFalse(ds.get_doc(self.store, SHARED, owner=A)["needs_embed"])
        self.assertTrue(ds.get_doc(self.store, SHARED, owner=B)["needs_embed"])

        bare_get = ds.get_doc(self.store, SHARED)
        self.assertFalse(bare_get["executed"])
        self.assertNotIn("candidates", bare_get)
        self.assertNotIn(SHARED, bare_get.get("hint", ""))
        bare_del = ds.delete_doc(self.store, SHARED)
        self.assertFalse(bare_del.get("found"))
        self.assertNotIn("candidates", bare_del)
        self.assertNotIn(SHARED, bare_del.get("hint", ""))

        g_a = ds.put_doc(self.store, owner=A, doc_id="graph.md", title="A Graph", text="# A conventions")
        g_b = ds.put_doc(self.store, owner=B, doc_id="graph.md", title="B Graph", text="# B conventions")
        self.assertTrue(g_a["executed"] and g_b["executed"])
        self.assertEqual(g_a["doc_id"], "graph.md")
        self.assertEqual(g_b["doc_id"], "graph.md")
        self.assertEqual(ds.resolve_conventions_doc_id(self.store, A), "graph.md")
        self.assertEqual(ds.resolve_conventions_doc_id(self.store, B), "graph.md")
        self.assertIn("A conventions", ds.get_doc(self.store, "graph.md", owner=A)["text"])
        self.assertIn("B conventions", ds.get_doc(self.store, "graph.md", owner=B)["text"])

        refused_no_owner = docembed.apply_embeddings(self.store, SHARED, {f"{SHARED}#00000": [[1.0, 0.0, 0.0, 0.0]]})
        self.assertFalse(refused_no_owner["executed"])

        del_b = ds.delete_doc(self.store, SHARED, owner=B)
        self.assertTrue(del_b["executed"] and del_b["found"])
        self.assertFalse(ds.get_doc(self.store, SHARED, owner=B)["executed"])
        still_a = ds.get_doc(self.store, SHARED, owner=A)
        self.assertTrue(still_a["executed"] and still_a["verified"])
        self.assertIn("alphaquark", still_a["text"])
        tomb_imp = docsync.import_docs(
            self.store, owner=A,
            payload={"docs": [], "tombstones": [{"doc_id": SHARED, "deleted_at": "2099-01-01T00:00:00Z"}]},
            trusted_sender=True)
        self.assertEqual(tomb_imp["deleted"], 1)
        self.assertFalse(ds.get_doc(self.store, SHARED, owner=A)["executed"])
        self.assertTrue(ds.put_doc(self.store, owner=B, doc_id=SHARED, title="B back",
                                   text="beta returned").get("executed"))
        self.assertIn("beta returned", ds.get_doc(self.store, SHARED, owner=B)["text"])

    def test_in_place_migration_preserves_content_vectors_mentions_and_fts(self):
        os.environ["VINC_PK_NAMESPACED"] = "off"
        leg = _open_temp_store(self._td.name, "legacy")
        try:
            fragment.merge_fragment({"owner": A, "nodes": [
                {"id": "concept:photon", "type": "concept", "title": "photon", "domain": "physics"}]},
                store=leg)
            r1 = ds.put_doc(leg, owner=A, doc_id="research.optics", title="Optics",
                            text="A photon travels through vacuum with zero rest mass.", mirror=True)
            self.assertTrue(r1["executed"], r1)
            r2 = ds.put_doc(leg, owner=B, doc_id="research.tomb", title="Drop", text="To delete.")
            self.assertTrue(r2["executed"], r2)
            ds.delete_doc(leg, "research.tomb", owner=B)
            pend = docembed.pending_embed_chunks(leg, limit=16)
            docembed.apply_embeddings(leg, "research.optics",
                                      {pend[0]["chunk_id"]: [[0.6, 0.8, 0.0, 0.0]]},
                                      "legacy-rt", owner=A)
            try:
                leg.build_search_indexes(dim=4)
            except Exception:
                pass
            before_mentions = leg.run("MATCH (:Chunk)-[m:MENTIONS]->(:Concept) RETURN count(m) AS c", raw=True)[0]["c"]
            self.assertGreaterEqual(before_mentions, 1)
            leg.close()

            os.environ["VINC_PK_NAMESPACED"] = "on"
            mig = _open_temp_store(self._td.name, "legacy")
            try:
                again = migrate_doc_pkns(mig, apply=True)
                self.assertFalse(again["migrated"])
                self.assertEqual(again["reason"], "already_migrated")

                got = ds.get_doc(mig, "research.optics", owner=A)
                self.assertTrue(got["executed"] and got["verified"], got)
                self.assertIn("photon", got["text"])
                self.assertFalse(ds.get_doc(mig, "research.optics", owner=B)["executed"])

                after_mentions = mig.run(
                    "MATCH (:Chunk)-[m:MENTIONS]->(:Concept) RETURN count(m) AS c", raw=True)[0]["c"]
                self.assertEqual(after_mentions, before_mentions)

                vec_hits = mig.vector_search([0.6, 0.8, 0.0, 0.0], 5, {"owner_id": A})
                self.assertEqual(len(vec_hits), 1)
                self.assertEqual(vec_hits[0]["id"], "research.optics#00000")
                self.assertAlmostEqual(vec_hits[0]["distance"], 0.0, places=4)

                fts_hits = mig.fulltext_search("photon", 5, {"owner_id": A, "doc_id": "research.optics"})
                self.assertEqual(len(fts_hits), 1)
                self.assertEqual(fts_hits[0]["id"], "research.optics#00000")

                tomb = mig.run("MATCH (t:_DocTombstone) RETURN t.doc_id AS id, t.owner_id AS o", raw=True)
                self.assertEqual(tomb, [{"id": f"{B}{pkns.SEP}research.tomb", "o": B}])
            finally:
                mig.close()
        finally:
            try:
                leg.close()
            except Exception:
                pass

    def test_pre_v29_doc_validity_dates_survive_migrate_under_pkns_on(self):
        os.environ["VINC_PK_NAMESPACED"] = "off"
        leg = _open_temp_store(self._td.name, "pre_v29")
        try:
            r = ds.put_doc(leg, owner=A, doc_id="policy.v28", title="Policy", text="Old validity body.")
            self.assertTrue(r["executed"], r)
            try:
                leg.run("ALTER TABLE _DocMeta ADD valid_from STRING DEFAULT ''")
            except Exception:
                pass
            try:
                leg.run("ALTER TABLE _DocMeta ADD valid_until STRING DEFAULT ''")
            except Exception:
                pass
            leg.run(
                "MATCH (d:_DocMeta) WHERE d.doc_id = $id "
                "SET d.valid_from = '2026-01-01', d.valid_until = '2027-01-01', "
                "d.valid_from_date = NULL, d.valid_from_prec = NULL, "
                "d.valid_until_date = NULL, d.valid_until_prec = NULL",
                {"id": "policy.v28"})
            leg.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = '28'")
            leg.run("MATCH (m:_SchemaMeta) WHERE m.key = 'path_index_v28' DELETE m")
            leg.close()

            os.environ["VINC_PK_NAMESPACED"] = "on"
            mig = _open_temp_store(self._td.name, "pre_v29")
            try:
                rows = mig.run(
                    "MATCH (d:_DocMeta) WHERE d.doc_id = $id "
                    "RETURN d.valid_from_date AS vfd, d.valid_from_prec AS vfp, "
                    "d.valid_until_date AS vud, d.valid_until_prec AS vup",
                    {"id": pkns.key(A, "policy.v28")}, raw=True)
                self.assertEqual(len(rows), 1)
                self.assertEqual(str(rows[0]["vfd"]), "2026-01-01")
                self.assertEqual(str(rows[0]["vud"]), "2027-01-01")
                self.assertIsNotNone(rows[0]["vfp"])
                self.assertIsNotNone(rows[0]["vup"])
            finally:
                mig.close()
        finally:
            try:
                leg.close()
            except Exception:
                pass

    def test_relate_chunk_where_namespaces_doc_id(self):
        from store.relate_backend import RelateBackend
        params = {}
        where = RelateBackend._chunk_where("node", {"owner_id": A, "doc_id": SHARED}, params)
        self.assertIn("node.doc_id = $doc_id", where)
        self.assertEqual(params["doc_id"], pkns.key(A, SHARED))
        self.assertEqual(params["owner_id"], A)

    def test_reader_view_runs_pending_embed_and_state_with_raw(self):
        res = ds.put_doc(self.store, owner=A, doc_id=SHARED, title="Reader Pending",
                         text="Reader view must accept raw=True for embed state.")
        self.assertTrue(res["executed"], res)
        reader = self.store.reader_view()
        try:
            pend = docembed.pending_embed_chunks(reader, limit=16)
            self.assertEqual(len(pend), 1)
            self.assertEqual(pend[0]["doc_id"], SHARED)
            self.assertEqual(pend[0]["owner"], A)
            st = docembed.embed_model_state(reader)
            self.assertEqual(st["pending"], 1)
            self.assertNotIn("pending_without_chunks_error", st)
        finally:
            reader.close()

    def test_neo4j_reader_view_forwards_raw_kwarg(self):
        from store import neo4j_backend as nb
        seen = []

        class _Backend:
            def run(self, query, params=None, *, raw=False):
                seen.append((query, params, raw))
                return [{"ok": 1}]

        view = nb._ReaderView(_Backend())
        self.assertEqual(view.run("RETURN 1 AS ok", {"x": 2}, raw=True), [{"ok": 1}])
        self.assertEqual(seen, [("RETURN 1 AS ok", {"x": 2}, True)])


if __name__ == "__main__":
    unittest.main()
