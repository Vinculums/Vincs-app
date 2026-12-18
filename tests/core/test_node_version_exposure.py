# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402
from api import query as q  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class NodeVersionExposureE2E(unittest.TestCase):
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

    def _ingest(self, nodes, edges=None):
        return frag.merge_fragment(
            {"owner": self.OWNER, "nodes": nodes, "edges": edges or []},
            store=self.store)

    def test_node_context_가_버전을_돌려주고_쓰기마다_오른다(self):
        self._ingest([{"id": "concept:c1", "type": "concept", "title": "T",
                       "domain": "d", "one_liner": "한 줄."}])
        first = q.node_context(owner=self.OWNER, node="concept:c1", store=self.store)
        self.assertTrue(first["executed"], first)
        self.assertGreaterEqual(first["rev"], 1, first)
        self.assertTrue(first["updated_at"], first)

        self._ingest([{"id": "concept:c1", "type": "concept", "title": "T2",
                       "domain": "d", "one_liner": "고친 한 줄."}])
        second = q.node_context(owner=self.OWNER, node="concept:c1", store=self.store)
        self.assertGreater(second["rev"], first["rev"], (first, second))
        self.assertNotEqual(second["updated_at"], "")

    def test_없는_노드도_키는_있다(self):
        out = q.node_context(owner=self.OWNER, node="concept:nope", store=self.store)
        self.assertIn("rev", out)
        self.assertIn("updated_at", out)

    def test_에피소드_갈래도_버전을_싣는다(self):
        self._ingest([{"id": "episode:e1", "type": "episode", "title": "E",
                       "domain": "d", "date": "2026-08-29", "summary": "있었던 일."}])
        out = q.node_context(owner=self.OWNER, node="episode:e1", store=self.store)
        self.assertTrue(out["executed"] and out["node_kind"] == "episode", out)
        self.assertGreaterEqual(out["rev"], 1, out)
        self.assertTrue(out["updated_at"], out)

    def test_graph_노드가_버전을_싣는다(self):
        self._ingest([{"id": "concept:g1", "type": "concept", "title": "G",
                       "domain": "d"}])
        out = q.graph(owner=self.OWNER, seed="concept:g1", depth=1, store=self.store)
        self.assertTrue(out["executed"], out)
        node = next((n for n in out["nodes"] if n["id"] == "concept:g1"), None)
        self.assertIsNotNone(node, out.get("nodes"))
        self.assertGreaterEqual(node["rev"], 1, node)
        self.assertTrue(node["updated_at"], node)

    def test_축_플랜의_매개자도_버전을_싣는다(self):
        self._ingest(
            [{"id": "concept:anchor", "type": "concept", "title": "A", "domain": "d"},
             {"id": "record:r1", "type": "record", "title": "R", "domain": "d"},
             {"id": "decision:d1", "type": "decision", "title": "D", "domain": "d"}],
            [{"from": "record:r1", "to": "concept:anchor", "type": "relates_to"},
             {"from": "decision:d1", "to": "concept:anchor", "type": "about"}])
        out = q.graph(owner=self.OWNER, seed="concept:anchor", depth=2, store=self.store)
        self.assertTrue(out["executed"], out)
        by_id = {n["id"]: n for n in out["nodes"]}
        for nid in ("record:r1", "decision:d1"):
            self.assertIn(nid, by_id, out.get("nodes"))
            self.assertGreaterEqual(by_id[nid]["rev"], 1, by_id[nid])
            self.assertTrue(by_id[nid]["updated_at"], by_id[nid])

    def test_shape_graph_는_빈_버전만_나중에_채운다(self):
        rows = [{"id": "concept:x", "label": "X", "domain": "d"},
                {"id": "concept:x", "label": "X", "domain": "d",
                 "rev": 7, "updated_at": "2026-08-29T00:00:00.000Z"},
                {"id": "concept:x", "label": "X", "domain": "d",
                 "rev": 9, "updated_at": "2026-08-30T00:00:00.000Z"}]
        node = q.shape_graph(rows)["nodes"][0]
        self.assertEqual(node["rev"], 7)
        self.assertEqual(node["updated_at"], "2026-08-29T00:00:00.000Z")

    def test_이웃이_버전을_싣고_부착_축도_죽지_않는다(self):
        self._ingest(
            [{"id": "concept:seed", "type": "concept", "title": "S", "domain": "d"},
             {"id": "concept:other", "type": "concept", "title": "O", "domain": "d"},
             {"id": "record:r2", "type": "record", "title": "R", "domain": "d"},
             {"id": "episode:e2", "type": "episode", "title": "E", "domain": "d",
              "date": "2026-08-29"}],
            [{"from": "concept:seed", "to": "concept:other", "type": "relates_to"},
             {"from": "record:r2", "to": "concept:seed", "type": "relates_to"},
             {"from": "episode:e2", "to": "concept:seed", "type": "about"}])
        out = q.neighbors(owner=self.OWNER, node="concept:seed", store=self.store)
        self.assertTrue(out["executed"] and out["neighbors"], out)
        got = {nb["id"]: nb for nb in out["neighbors"]}
        for nid in ("concept:other", "record:r2", "episode:e2"):
            self.assertIn(nid, got, out["neighbors"])
            self.assertGreaterEqual(got[nid]["rev"], 1, got[nid])
            self.assertTrue(got[nid]["updated_at"], got[nid])

    def test_부착_노드를_시드로_잡아도_버전이_온다(self):
        self._ingest(
            [{"id": "concept:anchor2", "type": "concept", "title": "A", "domain": "d"},
             {"id": "record:r3", "type": "record", "title": "R", "domain": "d"}],
            [{"from": "record:r3", "to": "concept:anchor2", "type": "relates_to"}])
        out = q.neighbors(owner=self.OWNER, node="record:r3", store=self.store)
        self.assertTrue(out["executed"] and out["neighbors"], out)
        got = {nb["id"]: nb for nb in out["neighbors"]}
        self.assertIn("concept:anchor2", got, out["neighbors"])
        self.assertGreaterEqual(got["concept:anchor2"]["rev"], 1, got)


_NS_DOC = """같은 검사를 PK 네임스페이싱 **켠 채** 다시 돈다.

읽기 경로는 id 를 물리 키로 바인딩하고 돌아온 값을 벗긴다. 한 모드에서만 초록인
투영은 층을 헷갈린 것이고, 기본 스위트는 플래그가 꺼져 있어 그것을 못 잡는다."""


def _namespaced(base):
    class _Ns(base):
        def setUp(self):
            self._pk_prev = os.environ.get("VINC_PK_NAMESPACED")
            os.environ["VINC_PK_NAMESPACED"] = "on"
            super().setUp()

        def tearDown(self):
            try:
                super().tearDown()
            finally:
                if self._pk_prev is None:
                    os.environ.pop("VINC_PK_NAMESPACED", None)
                else:
                    os.environ["VINC_PK_NAMESPACED"] = self._pk_prev

    _Ns.__name__ = _Ns.__qualname__ = base.__name__ + "UnderNamespacing"
    _Ns.__doc__ = _NS_DOC
    return _Ns


NodeVersionExposureUnderNamespacing = _namespaced(NodeVersionExposureE2E)


if __name__ == "__main__":
    unittest.main()
