# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds       # noqa: E402
from api import docsync              # noqa: E402
from api import revstamp             # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


class PureTests(unittest.TestCase):
    def test_newer_hlc_ordering(self):
        self.assertTrue(docsync._newer("2026-07-24T00:00:01Z", "2026-07-24T00:00:00Z"))
        self.assertFalse(docsync._newer("2026", "2026"))
        self.assertFalse(docsync._newer("", "2026"))
        self.assertTrue(docsync._newer("2026", ""))


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DocSyncE2E(unittest.TestCase):
    def _open(self, name):
        d = os.path.join(self._tmp, name)
        cfg = self._cfg(d)
        from store.backend import open_store
        st = open_store(cfg)
        st.provision(dim=4)
        return st

    def _cfg(self, data_dir):
        from store.config import load_config
        return load_config({"data_dir": data_dir})

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._saved = {k: os.environ.get(k) for k in
                       ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ.pop("MEMORY_DATA_DIR", None)
        self.A = self._open("A")
        self.B = self._open("B")

    def tearDown(self):
        self.A.close()
        self.B.close()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _chunks(self, store, doc_id, owner="user:a"):
        from store import pkns
        r = store.run("MATCH (c:Chunk) WHERE c.doc_id=$d RETURN count(c) AS c",
                      {"d": pkns.key(owner, doc_id)})
        return int(r[0]["c"])

    def test_roundtrip_text_only_reembed(self):
        text = "# 정본\n\n" + "동기화 본문입니다. " * 300
        out = ds.put_doc(self.A, owner="user:a", text=text, title="정본")
        did = out["doc_id"]

        delta = docsync.export_docs(self.A, owner="user:a", since=0)
        self.assertEqual(len(delta["docs"]), 1)
        self.assertGreater(delta["cursor"], 0)
        self.assertNotIn("embedding", delta["docs"][0])
        self.assertNotIn("chunks", delta["docs"][0])

        res = docsync.import_docs(self.B, owner="user:a", payload=delta)
        self.assertEqual((res["applied"], res["updated"]), (1, 0))
        got = ds.get_doc(self.B, did, owner="user:a")
        self.assertTrue(got["verified"])
        self.assertEqual(got["text"], text)
        self.assertGreater(self._chunks(self.B, did), 1)

        again = docsync.import_docs(self.B, owner="user:a",
                                    payload=docsync.export_docs(self.A, owner="user:a", since=0))
        self.assertEqual((again["applied"], again["updated"]), (0, 0))
        empty = docsync.export_docs(self.A, owner="user:a", since=delta["cursor"])
        self.assertEqual(empty["docs"], [])

    def test_lww_newer_wins(self):
        did = ds.doc_id_for_origin("user:a", "note")
        ds.put_doc(self.A, owner="user:a", text="원본", doc_id=did,
                   updated_at="2026-07-24T00:00:00Z")
        docsync.import_docs(self.B, owner="user:a",
                            payload=docsync.export_docs(self.A, owner="user:a"))
        ds.put_doc(self.A, owner="user:a", text="개정본(더 새것)", doc_id=did,
                   updated_at="2026-07-24T09:00:00Z")
        r1 = docsync.import_docs(self.B, owner="user:a",
                                 payload=docsync.export_docs(self.A, owner="user:a"))
        self.assertEqual(r1["updated"], 1)
        self.assertEqual(ds.get_doc(self.B, did, owner="user:a")["text"], "개정본(더 새것)")
        ds.put_doc(self.B, owner="user:a", text="B 로컬 최신", doc_id=did,
                   updated_at="2026-07-24T12:00:00Z")
        stale = {"docs": [{"doc_id": did, "title": "", "origin": "",
                           "content_hash": ds._sha("낡은 원격"),
                           "updated_at": "2026-07-24T10:00:00Z", "text": "낡은 원격"}],
                 "tombstones": []}
        r2 = docsync.import_docs(self.B, owner="user:a", payload=stale)
        self.assertEqual(r2["skipped"], 1)
        self.assertEqual(ds.get_doc(self.B, did, owner="user:a")["text"], "B 로컬 최신")

    def test_deleted_document_rejects_stale_equal_and_foreign_replay(self):
        from store import pkns
        did = "deleted-replay"
        ds.put_doc(self.A, owner="user:a", text="Original", doc_id=did)
        ds.delete_doc(self.A, did, owner="user:a")
        tkey = pkns.key("user:a", did)
        tomb = self.A.run("MATCH (t:_DocTombstone) WHERE t.doc_id=$id RETURN t.deleted_at AS time",
                          {"id": tkey})[0]["time"]
        later = revstamp._fmt(revstamp._wall_ms() + 60_000)
        cases = (("user:a", "2000-01-01"), ("user:a", tomb))
        if not pkns.enabled():
            cases = (*cases, ("user:b", later))
        for owner, stamp in cases:
            result = docsync.import_docs(self.A, owner=owner, payload={"docs": [
                {"doc_id": did, "text": "Stale", "updated_at": stamp}]})
            self.assertEqual(result["skipped"], 1)
            self.assertEqual(self._chunks(self.A, did, owner="user:a"), 0)
        if pkns.enabled():
            res_b = docsync.import_docs(self.A, owner="user:b", payload={"docs": [
                {"doc_id": did, "text": "Bob own copy", "updated_at": later}]})
            self.assertEqual(res_b["applied"], 1)
            self.assertEqual(self._chunks(self.A, did, owner="user:a"), 0)
        self.assertEqual(self.A.run("MATCH (t:_DocTombstone) WHERE t.doc_id=$id RETURN t.deleted_at AS time",
                                    {"id": tkey}), [{"time": tomb}])
        result = docsync.import_docs(self.A, owner="user:a", payload={"docs": [
            {"doc_id": did, "text": "Deliberate later recreation", "updated_at": later}]})
        self.assertEqual(result["applied"], 1)

    def test_delete_propagation_and_recreate_wins(self):
        did = ds.doc_id_for_origin("user:a", "temp")
        ds.put_doc(self.A, owner="user:a", text="지울 문서", doc_id=did,
                   updated_at="2026-07-24T00:00:00Z")
        docsync.import_docs(self.B, owner="user:a",
                            payload=docsync.export_docs(self.A, owner="user:a"))
        self.assertTrue(ds.get_doc(self.B, did, owner="user:a")["executed"])
        ds.delete_doc(self.A, did, owner="user:a")
        delta = docsync.export_docs(self.A, owner="user:a")
        self.assertEqual(len(delta["tombstones"]), 1)
        r = docsync.import_docs(self.B, owner="user:a", payload=delta)
        self.assertEqual(r["deleted"], 1)
        self.assertIn("error", ds.get_doc(self.B, did, owner="user:a"))
        gone = delta["tombstones"][0]["deleted_at"]
        later = revstamp._fmt(revstamp._parse_ms(gone) + 60_000)
        payload = {"docs": [{"doc_id": did, "title": "부활", "origin": "",
                             "content_hash": ds._sha("부활본"),
                             "updated_at": later, "text": "부활본"}],
                   "tombstones": [{"doc_id": did, "deleted_at": gone}]}
        docsync.import_docs(self.B, owner="user:a", payload=payload)
        self.assertEqual(ds.get_doc(self.B, did, owner="user:a")["text"], "부활본")

    def test_run_carries_documents(self):
        from api import sync
        A, B = self.A, self.B
        cfgA = self._cfg(os.path.join(self._tmp, "A"))

        class Stub:
            def pull(self, since):
                return {"executed": True, "nodes": [], "edges": [],
                        "tombstones": [], "edge_tombstones": [], "next_cursor": since}

            def push(self, chunks):
                return {"executed": True}

            def docs_pull(self, since):
                return docsync.export_docs(B, owner="user:a", since=since)

            def docs_push(self, payload):
                return docsync.import_docs(B, owner="user:a", payload=payload)

        local_id = ds.put_doc(A, owner="user:a", text="로컬 문서", title="로컬")["doc_id"]
        hub_id = ds.put_doc(B, owner="user:a", text="허브 문서", title="허브")["doc_id"]
        out = sync.run(A, cfgA, owner="user:a", remote=Stub())
        self.assertTrue(out["docs_pull"]["executed"])
        self.assertTrue(out["docs_push"]["executed"])
        self.assertEqual(out["docs_pull"]["applied"], 1)
        self.assertEqual(ds.get_doc(A, hub_id, owner="user:a")["text"], "허브 문서")
        self.assertEqual(ds.get_doc(B, local_id, owner="user:a")["text"], "로컬 문서")
        self.assertEqual(out["docs_push"]["remote"]["applied"], 1)
        out2 = sync.run(A, cfgA, owner="user:a", remote=Stub())
        self.assertEqual(out2["docs_push"]["sent"], 0)
        self.assertEqual(out2["docs_pull"]["applied"], 0)

    def test_run_without_doc_transport_soft_fails(self):
        from api import sync
        cfgA = self._cfg(os.path.join(self._tmp, "A"))

        class OldStub:
            def pull(self, since):
                return {"executed": True, "nodes": [], "edges": [],
                        "tombstones": [], "edge_tombstones": [], "next_cursor": since}

            def push(self, chunks):
                return {"executed": True}

        out = sync.run(self.A, cfgA, owner="user:a", remote=OldStub())
        self.assertTrue(out["executed"])
        self.assertFalse(out["docs_pull"]["executed"])
        self.assertIn("note", out["docs_pull"])

    def test_chunk_docs_respects_body_cap(self):
        from api import sync
        payload = {"docs": [{"doc_id": f"d{i}", "text": "가" * 400_000}
                            for i in range(6)],
                   "tombstones": [{"doc_id": "gone", "deleted_at": "2026"}]}
        chunks = sync._chunk_docs(payload, max_bytes=1_500_000)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(sum(len(c["docs"]) for c in chunks), 6)
        self.assertEqual(chunks[-1]["tombstones"], payload["tombstones"])
        for c in chunks[:-1]:
            self.assertEqual(c["tombstones"], [])

    def test_sec1_owner_fixed_to_caller(self):
        from store import pkns
        payload = {"docs": [{"doc_id": "dX", "title": "t", "origin": "",
                             "content_hash": ds._sha("남의 것"),
                             "updated_at": "2026-07-24T00:00:00Z", "text": "남의 것"}],
                   "tombstones": []}
        docsync.import_docs(self.B, owner="user:legit", payload=payload)
        row = self.B.run("MATCH (d:_DocMeta) WHERE d.doc_id=$id RETURN d.owner_id AS o",
                         {"id": pkns.key("user:legit", "dX")})
        self.assertEqual(row[0]["o"], "user:legit")

    def test_an_ownerless_local_document_is_skipped_not_claimed(self):
        from store import pkns
        ds.put_doc(self.B, owner="user:x", text="레거시", doc_id="dL", title="t")
        xkey = pkns.key("user:x", "dL")
        self.B.run("MATCH (d:_DocMeta) WHERE d.doc_id=$id SET d.owner_id = ''", {"id": xkey})
        payload = {"docs": [{"doc_id": "dL", "title": "t", "origin": "",
                             "content_hash": ds._sha("가져가기"),
                             "updated_at": revstamp._fmt(revstamp._wall_ms() + 60_000),
                             "text": "가져가기"}],
                   "tombstones": []}
        res = docsync.import_docs(self.B, owner="user:legit", payload=payload)
        if pkns.enabled():
            self.assertEqual(res["applied"], 1, res)
        else:
            self.assertEqual((res["updated"], res["skipped"]), (0, 1), res)
        row = self.B.run("MATCH (d:_DocMeta) WHERE d.doc_id=$id RETURN d.owner_id AS o",
                         {"id": xkey})
        self.assertEqual(row[0]["o"], "")

    def test_same_hash_heals_a_broken_local_copy(self):
        from store import pkns
        did = ds.put_doc(self.A, owner="user:a", text="원본", title="A 제목",
                         updated_at="2026-07-24T00:00:00Z")["doc_id"]
        delta = docsync.export_docs(self.A, owner="user:a")
        docsync.import_docs(self.B, owner="user:a", payload=delta)
        dkey = pkns.key("user:a", did)
        self.B.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.title = 'B 제목', "
                   "d.updated_at = '2026-07-24T05:00:00Z'", {"d": dkey})
        self.B.run("CREATE (c:Chunk {chunk_id:$id, doc_id:$d, owner_id:'user:a', "
                   "text:'꼬리', source_file:'', chunk_index:1, char_start:9, char_end:11})",
                   {"id": pkns.key("user:a", ds.chunk_id_of(did, 1)), "d": dkey})
        self.assertFalse(ds.get_doc(self.B, did, owner="user:a")["executed"])

        res = docsync.import_docs(self.B, owner="user:a", payload=delta)
        self.assertEqual((res["updated"], res["skipped"]), (1, 0), res)
        got = ds.get_doc(self.B, did, owner="user:a")
        self.assertTrue(got["verified"], got)
        self.assertEqual((got["text"], got["title"], got["updated_at"]),
                         ("원본", "B 제목", "2026-07-24T05:00:00Z"))
        again = docsync.import_docs(self.B, owner="user:a", payload=delta)
        self.assertEqual((again["updated"], again["skipped"]), (0, 1))

    def test_metaless_chunks_of_another_owner_are_not_claimed(self):
        from store import pkns
        ds.put_doc(self.B, owner="user:x", text="남의 잔해", doc_id="dM", title="t")
        xkey = pkns.key("user:x", "dM")
        self.B.run("MATCH (d:_DocMeta) WHERE d.doc_id = $id DELETE d", {"id": xkey})
        payload = {"docs": [{"doc_id": "dM", "title": "t", "origin": "",
                             "content_hash": ds._sha("가져가기"),
                             "updated_at": revstamp._fmt(revstamp._wall_ms() + 60_000),
                             "text": "가져가기"}],
                   "tombstones": []}
        res = docsync.import_docs(self.B, owner="user:legit", payload=payload)
        if pkns.enabled():
            self.assertEqual(res["applied"], 1, res)
        else:
            self.assertEqual(res["applied"], 0, res)
        self.assertNotIn("clock_skew", res)
        rows = self.B.run("MATCH (c:Chunk) WHERE c.doc_id = $id RETURN c.owner_id AS o",
                          {"id": xkey})
        self.assertEqual({r["o"] for r in rows}, {"user:x"})


if __name__ == "__main__":
    unittest.main()
