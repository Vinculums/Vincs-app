# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


class KeptFieldsTableTests(unittest.TestCase):

    def test_owner_스코프_목록이_한_벌이다(self):
        self.assertIn("Concept", frag._OWNER_SCOPED_LABELS)
        self.assertNotIn("Domain", frag._OWNER_SCOPED_LABELS)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ReadBackE2E(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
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

    def _ingest(self, nodes, **kw):
        return frag.merge_fragment({"owner": self.OWNER, "nodes": nodes},
                                   store=self.store, **kw)

    def test_기본은_꺼져_있다(self):
        res = self._ingest([{"id": "concept:off", "type": "concept", "title": "t"}])
        self.assertNotIn("stored", res)

    def test_저장형이_돌아온다(self):
        res = self._ingest([
            {"id": "concept:c1", "type": "concept", "title": "제목", "domain": "eng",
             "tags": ["a"], "one_liner": "한 줄.", "props": {"k": "v"},
             "content_time": "2026-08"}], read_back=True)
        self.assertEqual(res["merged"]["nodes"]["created"], 1, res)
        got = {n["id"]: n for n in res["stored"]}
        self.assertIn("concept:c1", got)
        n = got["concept:c1"]
        self.assertEqual(n["kind"], "concept")
        self.assertEqual(n["title"], "제목")
        self.assertEqual(n["tags"], ["a"])
        self.assertEqual(n["one_liner"], "한 줄.")
        self.assertEqual(n["props"], {"k": "v"})
        self.assertEqual(n["content_time"], "2026-08")
        self.assertTrue(n["domain"])

    def test_안_보관하는_필드는_응답에도_없다(self):
        res = self._ingest([
            {"id": "decision:d1", "type": "decision", "title": "D", "domain": "eng",
             "content_time": "2026-08"}], read_back=True)
        n = next(x for x in res["stored"] if x["id"] == "decision:d1")
        self.assertNotIn("content_time", n)
        self.assertNotIn("one_liner", n)
        self.assertIn("title", n)
        self.assertTrue(any("content_time" in w for w in res["warnings"]), res["warnings"])

    def test_열이_없는_종류가_섞여도_죽지_않는다(self):
        res = self._ingest([
            {"id": "concept:m1", "type": "concept", "title": "C"},
            {"id": "decision:m2", "type": "decision", "title": "D"},
            {"id": "record:m3", "type": "record", "title": "R"},
            {"id": "episode:m4", "type": "episode", "title": "E"},
            {"id": "tool:m5", "type": "tool", "title": "T"}], read_back=True)
        self.assertTrue(res["executed"], res)
        self.assertEqual({n["id"] for n in res["stored"]},
                         {"concept:m1", "decision:m2", "record:m3", "episode:m4", "tool:m5"})

    def test_스킵된_노드는_저장형에_없다(self):
        res = self._ingest([
            {"id": "concept:ok", "type": "concept", "title": "OK"},
            {"id": "tool:notitle", "type": "tool"}], read_back=True)
        self.assertEqual([n["id"] for n in res["stored"]], ["concept:ok"])

    def test_남의_노드는_되읽지_않는다(self):
        self._ingest([{"id": "concept:mine", "type": "concept", "title": "A"}])
        res = frag.merge_fragment(
            {"owner": "user:b", "nodes": [{"id": "concept:mine", "type": "concept",
                                           "title": "B"}]},
            store=self.store, read_back=True)
        for n in res.get("stored", []):
            self.assertNotEqual(n.get("title"), "A")

    def test_예산을_넘으면_밝히고_자른다(self):
        big = "가" * 40_000
        nodes = [{"id": f"concept:b{i}", "type": "concept", "title": "t",
                  "props": {"blob": big}} for i in range(12)]
        res = self._ingest(nodes, read_back=True)
        self.assertEqual(res["merged"]["nodes"]["created"], 12, res)
        self.assertTrue(res.get("stored_truncated"), res.keys())
        self.assertLess(len(res["stored"]), 12)


class ReadBackNeverGoesQuiet(unittest.TestCase):

    class _Empty:
        def run(self, q, p):
            return []

    class _Angry:
        def run(self, q, p):
            raise RuntimeError("boom")

    def test_병합된_것보다_적게_돌아오면_말한다(self):
        w: list = []
        out, dropped = frag._stored_nodes(
            self._Empty(), {"concept:a": "concept"}, "user:a", w)
        self.assertEqual((out, dropped), ([], 0))
        self.assertTrue(any("incomplete" in x for x in w), w)

    def test_되읽기_실패는_삼키지_않고_경고로_낸다(self):
        w: list = []
        frag._stored_nodes(self._Angry(), {"concept:a": "concept"}, "user:a", w)
        self.assertTrue(any("read-back failed" in x for x in w), w)

    def test_되읽을_것이_없으면_경고도_없다(self):
        w: list = []
        out, _ = frag._stored_nodes(self._Empty(), {"vinc/eng": "domain"}, "user:a", w)
        self.assertEqual((out, w), ([], []))


_NS_DOC = """같은 검사 전부를 **PK 네임스페이싱을 켠 채** 다시 돈다.

이 자리는 실제로 물렸다(2026-08-25 CI): 되돌림표를 물리 키로 지었는데 읽기 훅이
돌려주는 값을 이미 벗겨서 주기 때문에 조회가 전부 빗나갔고, `stored` 가 조용히 빈
목록이 됐다. 기본 스위트는 플래그가 꺼져 있어 초록으로 통과했다.

그래서 검사를 새로 쓰지 않고 **있는 검사를 두 모드로 돌린다** — 한 모드에서만 참인
것을 못 쓰게 하는 것이 요점이고, 새 단언을 더하는 것으로는 그 성질이 안 온다."""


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


ReadBackUnderNamespacing = _namespaced(ReadBackE2E)


if __name__ == "__main__":
    unittest.main()
