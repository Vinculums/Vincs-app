# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore  # noqa: E402
from api import fragment as frag  # noqa: E402
from api import query as q  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class _StoreCase(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(tempfile.mkdtemp(), "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:alpha-core", "type": "concept", "title": "alpha core",
             "domain": "eng", "one_liner": "The core of alpha."},
            {"id": "concept:alpha-edge", "type": "concept", "title": "alpha edge",
             "domain": "eng"},
        ], "edges": [
            {"from": "concept:alpha-edge", "to": "concept:alpha-core",
             "type": "relates_to", "evidence": "둘은 같은 계약을 공유한다."},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _brief(self, query, **kw):
        return q.brief(query, owner=self.OWNER, store=self.store, **kw)

    def _failing(self, marker: str):
        real = self.store.run

        def run(cypher, params=None, **kw):
            if marker in cypher:
                raise RuntimeError("Buffer manager exception: injected for " + marker)
            return real(cypher, params, **kw)
        return mock.patch.object(self.store, "run", side_effect=run)


class ChunkArmDownTests(_StoreCase):

    def setUp(self):
        super().setUp()
        docstore.put_doc(self.store, owner=self.OWNER, doc_id="notes",
                         text="alpha core notes. the core of alpha is small.")
        self.store.drop_search_indexes()
        self.store._remnants.add("Chunk")

    def test_청크_팔이_죽어도_제목이_맞는_노드를_해소한다(self):
        out = self._brief("alpha core")
        self.assertEqual(out["status"], "resolved", out)
        self.assertEqual(out["node"]["id"], "concept:alpha-core")
        self.assertIs(out["executed"], True)
        self.assertTrue(out.get("search_error", "").startswith("fts_index_remnant"), out)
        self.assertNotIn("error", out)
        from vinc_mcp import rest_api
        self.assertIsNone(rest_api._failure("vinc_brief", out), "해소된 답이 v1 에서 실패가 된다")

    def test_노드_팔도_빈손이면_그때만_일찍_돌아온다(self):
        out = self._brief("존재하지않는질문어휘")
        self.assertEqual(out["status"], "none")
        self.assertIs(out["executed"], False)
        self.assertTrue(out.get("search_error", "").startswith("fts_index_remnant"), out)
        self.assertNotIn("error", out)


class PartialContextTests(_StoreCase):

    def test_건강한_노드에는_partial_이_없다(self):
        for query in ("alpha core", "concept:alpha-core"):
            out = self._brief(query)
            self.assertEqual(out["status"], "resolved", query)
            self.assertNotIn("partial", out, query)
            self.assertNotIn("partial_note", out, query)

    def test_발췌_조회가_실패하면_partial_로_말한다(self):
        with self._failing("MENTIONS"):
            out = self._brief("concept:alpha-core")
        self.assertEqual((out["status"], out.get("resolved_via")), ("resolved", "id"), out)
        self.assertIs(out.get("partial"), True, out)
        self.assertIn("Buffer manager", out.get("partial_note", ""))
        self.assertNotIn("error", out)
        from vinc_mcp import rest_api
        self.assertIsNone(rest_api._failure("vinc_brief", out), "반쪽 답이 v1 에서 실패가 된다")

    def test_관계_조회만_실패해도_partial_로_말한다(self):
        with self._failing("'out' AS dir"):
            out = self._brief("alpha core")
        self.assertEqual(out["status"], "resolved", out)
        self.assertEqual(out["node"]["id"], "concept:alpha-core")
        self.assertIs(out.get("partial"), True, out)
        self.assertIn("links", out.get("partial_note", ""))


class MentionCapTests(_StoreCase):

    def test_둘째_언급도_시도한다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:beta", "type": "concept", "title": "beta", "domain": "eng"},
        ]}, store=self.store)
        out = self._brief("concept:gamma는 무엇이고 concept:beta는 무엇인가")
        self.assertEqual(out["status"], "resolved", out)
        self.assertEqual((out["node"]["id"], out.get("resolved_via")), ("concept:beta", "id"))
        self.assertEqual([f["id"] for f in out.get("fell_through", [])],
                         ["concept:gamma는", "concept:gamma", "concept:beta는"])

    def test_언급_수로_자르고_겹친_언급은_세지_않는다(self):
        ids = q._brief_query_ids(
            "concept:a는 concept:a concept:b는 concept:c concept:d")
        self.assertEqual(ids, ["concept:a는", "concept:a", "concept:b는", "concept:b",
                               "concept:c"])


class BriefSkipsQueryEmbeddingTests(_StoreCase):

    def _read_brief(self, query):
        from test_server import _app
        app = _app(store=self.store)
        try:
            with mock.patch.object(app, "_query_embedding",
                                   return_value=(None, "encoder unreachable")) as qe:
                code, res = app.read_brief({"query": query, "owner": self.OWNER})
            return code, res, qe.call_count
        finally:
            app.jobs.shutdown(drain=True)

    def test_id_를_담은_질문은_인코더를_부르지_않는다(self):
        code, res, calls = self._read_brief("concept:alpha-core 는 무엇인가")
        self.assertEqual((code, res["status"], res.get("resolved_via")), (200, "resolved", "id"))
        self.assertEqual(calls, 0)
        self.assertNotIn("vector_note", res)

    def test_id_없는_질문은_그대로_인코더를_부른다(self):
        code, res, calls = self._read_brief("alpha core")
        self.assertEqual(calls, 1, "대조군: 창구를 갈아 끼운 자리가 안 불렸다면 위 검사는 공허하다")
        self.assertEqual(res.get("vector_note"), "encoder unreachable")


if __name__ == "__main__":
    unittest.main()
