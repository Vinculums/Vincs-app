# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds  # noqa: E402
from api import query as q  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


class ContentTimeFormatTests(unittest.TestCase):
    def test_accepts_year_month_day(self):
        for ok in ("1905", "1905-06", "1905-06-28", "0001", "2026-12-31"):
            self.assertEqual(ds._norm_content_time(ok), ok, ok)

    def test_rejects_anything_that_breaks_lexicographic_order(self):
        for bad in ("1905-6", "1905/06", "05-06-1905", "기원전 300", "1905-06-28T00:00",
                    "", "   ", None, "abc"):
            self.assertEqual(ds._norm_content_time(bad), "", repr(bad))

    def test_trims_surrounding_space(self):
        self.assertEqual(ds._norm_content_time("  1905-06  "), "1905-06")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class TimeAxisE2E(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {
            "MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
        }.items():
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

    def _meta(self, did):
        return ds._meta(self.store, did, owner=self.OWNER)

    def test_created_at_set_once_and_preserved_on_edit(self):
        out = ds.put_doc(self.store, owner=self.OWNER, text="처음.", title="t")
        did = out["doc_id"]
        born = self._meta(did)["created_at"]
        self.assertTrue(born, "신규 문서는 최초 시각을 받아야 한다")
        ds.put_doc(self.store, owner=self.OWNER, text="고쳤다.", doc_id=did, title="t")
        m = self._meta(did)
        self.assertEqual(m["created_at"], born)
        self.assertNotEqual(m["updated_at"], born)

    def test_legacy_row_without_created_at_is_not_backfilled(self):
        out = ds.put_doc(self.store, owner=self.OWNER, text="구 문서.", title="old")
        did = out["doc_id"]
        from store import pkns
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $i SET d.created_at = ''",
                       {"i": pkns.key(self.OWNER, did)})
        ds.put_doc(self.store, owner=self.OWNER, text="구 문서 수정.", doc_id=did, title="old")
        self.assertEqual(self._meta(did)["created_at"], "")

    def test_content_time_validated_preserved_and_clearable(self):
        out = ds.put_doc(self.store, owner=self.OWNER, text="상대성.", title="rel",
                         content_time="1905-06")
        did = out["doc_id"]
        self.assertEqual(self._meta(did)["content_time"], "1905-06")
        ds.put_doc(self.store, owner=self.OWNER, text="상대성 2.", doc_id=did, title="rel")
        self.assertEqual(self._meta(did)["content_time"], "1905-06")
        ds.put_doc(self.store, owner=self.OWNER, text="상대성 3.", doc_id=did, title="rel",
                   content_time="")
        self.assertEqual(self._meta(did)["content_time"], "")
        r = ds.put_doc(self.store, owner=self.OWNER, text="상대성 4.", doc_id=did,
                       title="rel", content_time="1905/06")
        self.assertTrue(r["executed"])
        self.assertEqual(self._meta(did)["content_time"], "")

    def test_extract_propagates_content_time_without_overwriting(self):
        text = "---\ndomain: physics\n---\n# 문서\n\n## 특수상대성\n\n광속은 불변이다.\n"
        out = ds.put_doc(self.store, owner=self.OWNER, text=text, title="물리",
                         content_time="1905")
        ap = ds.extract_doc(self.store, out["doc_id"], owner=self.OWNER, apply=True)
        self.assertEqual(ap["applied"]["created"], 1)
        cid = pkns.key(self.OWNER, "concept:특수상대성")
        row = self.store.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                             "RETURN c.content_time AS ct", {"i": cid})
        self.assertEqual(row[0]["ct"], "1905")
        self.store.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                       "SET c.content_time = '1916'", {"i": cid})
        ds.put_doc(self.store, owner=self.OWNER, text=text + "\n덧.", doc_id=out["doc_id"],
                   title="물리", content_time="1905")
        ds.extract_doc(self.store, out["doc_id"], owner=self.OWNER, apply=True)
        row = self.store.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                             "RETURN c.content_time AS ct", {"i": cid})
        self.assertEqual(row[0]["ct"], "1916")

    def _ingest(self, node):
        from api import fragment as frag
        return frag.merge_fragment({"owner": self.OWNER, "nodes": [node]}, store=self.store)

    def _ct(self, label, pk, nid):
        rows = self.store.run(f"MATCH (n:{label}) WHERE n.{pk} = $i "
                              "RETURN n.content_time AS ct, n.sync_seq AS seq",
                              {"i": pkns.key(self.OWNER, nid)})
        return rows[0] if rows else {}

    def test_a_field_the_kind_cannot_keep_is_reported_not_dropped(self):
        out = self._ingest({"id": "decision:d1", "type": "decision", "title": "D",
                            "domain": "x", "content_time": "2026-08-24"})
        self.assertEqual(out["merged"]["nodes"]["created"], 1, "쓰기 자체는 성공한다")
        msg = " ".join(out.get("warnings") or [])
        self.assertIn("content_time", msg)
        self.assertIn("decision:d1", msg)
        self.assertIn("Decision", msg)
        rows = self.store.run("MATCH (n:Decision) WHERE n.decision_id = $i "
                              "RETURN n.title AS t",
                              {"i": pkns.key(self.OWNER, "decision:d1")})
        self.assertEqual(rows[0]["t"], "D")

    def test_a_field_the_kind_does_keep_stays_quiet(self):
        out = self._ingest({"id": "concept:quiet", "type": "concept", "title": "C",
                            "content_time": "1905"})
        self.assertEqual([w for w in (out.get("warnings") or [])
                          if "not persisted" in w], [])

    def test_fragment_writes_content_time_on_concept_and_record(self):
        self._ingest({"id": "concept:c1", "type": "concept", "title": "C",
                      "content_time": "1905-06"})
        self._ingest({"id": "record:r1", "type": "record", "title": "R",
                      "content_time": "1916"})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c1")["ct"], "1905-06")
        self.assertEqual(self._ct("Record", "record_id", "record:r1")["ct"], "1916")

    def test_fragment_preserves_content_time_on_partial_resend(self):
        self._ingest({"id": "concept:c2", "type": "concept", "title": "C",
                      "content_time": "1905"})
        self._ingest({"id": "concept:c2", "type": "concept", "title": "C 고침"})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c2")["ct"], "1905")
        self._ingest({"id": "concept:c2", "type": "concept", "content_time": ""})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c2")["ct"], "")

    def test_fragment_refuses_a_malformed_content_time_and_says_so(self):
        self._ingest({"id": "concept:c3", "type": "concept", "title": "C",
                      "content_time": "1905"})
        res = self._ingest({"id": "concept:c3", "type": "concept",
                            "content_time": "yesterday"})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c3")["ct"], "1905")
        self.assertTrue(any("content_time" in w for w in res.get("warnings") or []),
                        f"조용한 유실 금지 — 경고가 있어야 한다: {res.get('warnings')}")

    def test_fragment_promotes_content_time_from_props(self):
        self._ingest({"id": "concept:c4", "type": "concept", "title": "C",
                      "props": {"content_time": "1687"}})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c4")["ct"], "1687")
        self._ingest({"id": "concept:c5", "type": "concept", "title": "C",
                      "content_time": "1905", "props": {"content_time": "1687"}})
        self.assertEqual(self._ct("Concept", "concept_id", "concept:c5")["ct"], "1905")

    def test_editing_only_content_time_bumps_the_sync_cursor(self):
        self._ingest({"id": "concept:c6", "type": "concept", "title": "C",
                      "content_time": "1905"})
        before = int(self._ct("Concept", "concept_id", "concept:c6")["seq"])
        self._ingest({"id": "concept:c6", "type": "concept", "content_time": "1916"})
        after = int(self._ct("Concept", "concept_id", "concept:c6")["seq"])
        self.assertGreater(after, before)
        self._ingest({"id": "concept:c6", "type": "concept", "content_time": "1916"})
        self.assertEqual(int(self._ct("Concept", "concept_id", "concept:c6")["seq"]), after)

    def _concept(self, cid, *, domain="phys", created="2026-01-01", content=""):
        self.store.run(
            "MERGE (c:Concept {concept_id:$id}) SET c.title=$t, c.domain=$d, "
            "c.owner_id=$o, c.created=$cr, c.content_time=$ct",
            {"id": pkns.key(self.OWNER, cid), "t": cid.split(":")[-1], "d": domain,
             "o": self.OWNER, "cr": created, "ct": content})

    def test_graph_basis_swaps_ts_and_echoes(self):
        self._concept("concept:relativity", created="2026-01-01", content="1905")
        self._concept("concept:gravity", created="2026-02-01", content="")
        rec = q.graph(owner=self.OWNER, store=self.store)
        self.assertEqual(rec["basis"], "recorded")
        by = {n["id"]: n for n in rec["nodes"]}
        self.assertEqual(by["concept:relativity"]["ts"], "2026-01-01")
        self.assertEqual(by["concept:relativity"]["content_ts"], "1905")
        con = q.graph(owner=self.OWNER, basis="content", store=self.store)
        self.assertEqual(con["basis"], "content")
        by2 = {n["id"]: n for n in con["nodes"]}
        self.assertEqual(by2["concept:relativity"]["ts"], "1905")
        self.assertEqual(by2["concept:gravity"]["ts"], "")
        self.assertEqual(q.graph(owner=self.OWNER, basis="bogus",
                                 store=self.store)["basis"], "recorded")

    def test_docs_in_range_follows_the_same_basis(self):
        self._concept("concept:relativity", created="2026-01-01", content="1905-06")
        rec = q.docs_in_range(owner=self.OWNER, start="2026-01", end="2026-02",
                              store=self.store)
        self.assertEqual(rec["basis"], "authored-or-updated")
        self.assertIn("concept:relativity", {i["id"] for i in rec["items"]})
        con = q.docs_in_range(owner=self.OWNER, start="1905", end="1906",
                              basis="content", store=self.store)
        self.assertEqual(con["basis"], "content")
        self.assertIn("concept:relativity", {i["id"] for i in con["items"]})
        empty = q.docs_in_range(owner=self.OWNER, start="2026-01", end="2026-02",
                                basis="content", store=self.store)
        self.assertEqual(empty["items"], [])

    def test_all_graph_plans_still_execute(self):
        self._concept("concept:relativity")
        plans = [
            q.graph_plan(owner=self.OWNER),
            q.graph_rows_for_ids_plan(["concept:relativity"], owner=self.OWNER),
            q.episode_rows_plan(owner=self.OWNER),
            q.record_rows_plan(owner=self.OWNER),
            q.bridge_rows_plan(owner=self.OWNER),
            q.entity_rows_for_ids_plan(["entity:x"], owner=self.OWNER),
        ]
        for p in plans:
            res = q.execute(p, None, store=self.store)
            self.assertTrue(res.get("executed"), f"{p.kind}: {res.get('note')}")


if __name__ == "__main__":
    unittest.main()
