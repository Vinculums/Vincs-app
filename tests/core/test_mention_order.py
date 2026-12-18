# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docextract  # noqa: E402
from api import docstore as ds  # noqa: E402
from engines import mentions_link as ml  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from store.querybase import mirror_id  # noqa: E402

_DRIVER, _ = import_driver()
A, B = "user:a", "user:b"
MENTIONS_MAYA = "We met Maya Chen on Monday to talk about the grant draft."
ABOUT_MAYA = "Maya Chen is a researcher who works on knowledge graphs."
MENTIONS_COMMITTEE = "The draft went to the Grant Committee for a first read."
ABOUT_COMMITTEE = "---\ndomain: research/funding\n---\nThe committee reviews every proposal."


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class MentionOrder(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ.update({"MEMORY_STORE_BACKEND": "embedded",
                           "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")})
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=4)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _put(self, owner, title, text, **kw):
        out = ds.put_doc(self.store, owner=owner, title=title, text=text, **kw)
        self.assertTrue(out.get("executed"), out)
        return out["doc_id"]

    def _links_to(self, node):
        rows = self.store.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(c:Concept) RETURN ch.doc_id AS doc, "
            "c.concept_id AS node, m.method AS method") or []
        return sorted((r["doc"], r["method"]) for r in rows if pkns.strip(r["node"]) == node)

    def test_대상을_먼저_넣으면_이어진다(self):
        b = self._put(A, "Maya Chen", ABOUT_MAYA, topic="research/people")
        a = self._put(A, "Monday meeting", MENTIONS_MAYA)
        self.assertIn((a, "title"), self._links_to(mirror_id(b)))

    def test_대상을_나중에_넣어도_이어진다(self):
        a = self._put(A, "Monday meeting", MENTIONS_MAYA)
        b = self._put(A, "Maya Chen", ABOUT_MAYA, topic="research/people")
        self.assertIn((a, "title"), self._links_to(mirror_id(b)))

    def test_앱이_만든_빈_미러도_먼저_들어온_청크에_이어진다(self):
        a = self._put(A, "Monday meeting", MENTIONS_MAYA)
        b = self._put(A, "Maya Chen", ABOUT_MAYA, mirror=True)
        self.assertIn((a, "title"), self._links_to(mirror_id(b)))

    def test_추출로_생긴_개념도_먼저_들어온_청크에_이어진다(self):
        a = self._put(A, "Draft log", MENTIONS_COMMITTEE)
        b = self._put(A, "Committee", ABOUT_COMMITTEE)
        out = docextract.extract_doc(self.store, b, owner=A, apply=True,
                                     candidates=[{"title": "Grant Committee"}])
        self.assertEqual(out["applied"]["created"], 1, out)
        self.assertIn((a, "title"), self._links_to("concept:grant-committee"))

    def test_제목이_바뀐_미러는_옛_제목의_링크를_버린다(self):
        a = self._put(A, "Monday meeting", MENTIONS_MAYA)
        b = self._put(A, "Maya Chen", ABOUT_MAYA, topic="research/people")
        self.assertIn((a, "title"), self._links_to(mirror_id(b)))
        self._put(A, "Grant draft", ABOUT_MAYA + " Rewritten.", doc_id=b)
        self.assertEqual([lk for lk in self._links_to(mirror_id(b)) if lk[0] == a],
                         [(a, "title")])
        self._put(A, "Zebra notes", ABOUT_MAYA + " Again.", doc_id=b)
        self.assertEqual([lk for lk in self._links_to(mirror_id(b)) if lk[0] == a], [])

    def test_남의_청크에는_잇지_않는다(self):
        a = self._put(B, "Monday meeting", MENTIONS_MAYA)
        b = self._put(A, "Maya Chen", ABOUT_MAYA, topic="research/people")
        self.assertNotIn(a, [d for d, _ in self._links_to(mirror_id(b))])

    def test_한_글자_제목은_잇지_않는다(self):
        self._put(A, "Monday meeting", "I wrote a note about a plan.")
        b = self._put(A, "A", "Letter a.", topic="research/letters")
        self.assertEqual(self._links_to(mirror_id(b)), [])

    def test_흔한_제목은_상한까지만_잇는다(self):
        docs = [self._put(A, f"day {i}", f"Some notes from day {i} about the plan.")
                for i in range(6)]
        with mock.patch.object(ml, "LATE_SCAN_LIMIT", 3):
            b = self._put(A, "Notes", "Where notes go.", topic="research/meta")
        earlier = [d for d, _ in self._links_to(mirror_id(b)) if d in docs]
        self.assertEqual(len(earlier), 3)

    def test_창_밖에_흩어진_토큰은_잇지_않는다(self):
        far = "Maya " + " ".join(f"word{i}" for i in range(20)) + " Chen"
        a = self._put(A, "Far apart", far)
        b = self._put(A, "Maya Chen", ABOUT_MAYA, topic="research/people")
        self.assertNotIn(a, [d for d, _ in self._links_to(mirror_id(b))])


if __name__ == "__main__":
    unittest.main()
