# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass

_BODY = "\n".join(["---", "doc_id: vinc.a.declared", "layer: spec", "---", "",
                   "# 제목", "", "본문 한 줄.", ""])


class DeclaredIdReaderTests(unittest.TestCase):

    def test_프런트매터의_doc_id_를_읽는다(self):
        self.assertEqual(docstore._declared_doc_id(_BODY), "vinc.a.declared")

    def test_프런트매터가_없으면_빈_문자열(self):
        self.assertEqual(docstore._declared_doc_id("# 제목만\n\n본문"), "")

    def test_프런트매터에_doc_id_가_없으면_빈_문자열(self):
        self.assertEqual(
            docstore._declared_doc_id("---\nlayer: spec\n---\n\n# T"), "")

    def test_CRLF_본문도_읽는다(self):
        self.assertEqual(
            docstore._declared_doc_id("---\r\ndoc_id: q\r\n---\r\n\r\n# T"), "q")

    def test_본문_중간의_doc_id_는_프런트매터가_아니다(self):
        self.assertEqual(
            docstore._declared_doc_id("# T\n\n참고: doc_id: vinc.x.y 를 보라\n"), "")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class PutDocSaysWhatItDidE2E(unittest.TestCase):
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

    def _put(self, text, doc_id, title="T"):
        return docstore.put_doc(self.store, owner=self.OWNER, text=text,
                                doc_id=doc_id, title=title)

    def test_새_문서는_created_가_참이다(self):
        r = self._put("# 하나\n\n본문", "vinc.a.new")
        self.assertTrue(r["executed"])
        self.assertIs(r["created"], True)
        self.assertEqual(r["replaced"], 0)

    def test_교체는_created_가_거짓이다(self):
        self._put("# 하나\n\n본문", "vinc.a.same")
        r = self._put("# 하나\n\n본문이 바뀐다", "vinc.a.same")
        self.assertIs(r["created"], False)
        self.assertGreater(r["replaced"], 0)

    def test_replaced_0_만으로는_못_가른다(self):
        fresh = self._put("# 하나\n\n본문", "vinc.a.x")
        again = self._put("# 하나\n\n본문", "vinc.a.x")
        self.assertEqual(fresh["replaced"], again.get("replaced", 0))
        self.assertIsNot(fresh["created"], again["created"])

    def test_무변경_재적재도_같은_키를_돌려준다(self):
        self._put("# 하나\n\n본문", "vinc.a.y")
        r = self._put("# 하나\n\n본문", "vinc.a.y")
        self.assertTrue(r["skipped"])
        for key in ("created", "warnings"):
            self.assertIn(key, r)
        self.assertIs(r["created"], False)

    def test_본문_선언과_대상이_다르면_경고한다(self):
        r = self._put(_BODY, "d1234567890abcdef")
        self.assertTrue(r["warnings"], r)
        w = " ".join(r["warnings"])
        self.assertIn("vinc.a.declared", w)
        self.assertIn("d1234567890abcdef", w)
        self.assertTrue(r["executed"])
        self.assertIs(r["created"], True)

    def test_선언과_대상이_같으면_조용하다(self):
        r = self._put(_BODY, "vinc.a.declared")
        self.assertEqual(r["warnings"], [])

    def test_선언이_없으면_조용하다(self):
        self.assertEqual(self._put("# 제목만\n\n본문", "vinc.a.z")["warnings"], [])

    def test_본문은_한_글자도_안_바뀐다(self):
        self._put(_BODY, "d1234567890abcdef")
        got = docstore.get_doc(self.store, "d1234567890abcdef", owner=self.OWNER)
        self.assertTrue(got["executed"])
        self.assertIs(got["verified"], True)
        self.assertEqual(got["text"], _BODY)


if __name__ == "__main__":
    unittest.main()
