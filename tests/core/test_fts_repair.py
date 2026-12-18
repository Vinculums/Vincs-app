# -*- coding: utf-8 -*-
from __future__ import annotations

import unittest

from api import docstore
from store.embedded_backend import EmbeddedBackend

LIVE_MSG = ("Runtime exception: FTS index 'chunk_ft' is inconsistent: document for "
            "node offset 992 is missing during delete. Drop and recreate the FTS index.")

def _is_chunk_delete(query: str) -> bool:
    return query.startswith("MATCH (c:Chunk) WHERE c.doc_id = $d") and "DETACH DELETE c" in query


class _Store:

    def __init__(self, *, fail_times: int = 1, msg: str = LIVE_MSG,
                 has_rebuild: bool = True):
        self.queries: list[str] = []
        self.rebuilds = 0
        self._left = fail_times
        self._msg = msg
        if not has_rebuild:
            del self.rebuild_fts_index

    def rebuild_fts_index(self) -> None:
        self.rebuilds += 1

    def is_fts_inconsistent(self, exc: BaseException) -> bool:
        return EmbeddedBackend.is_fts_inconsistent(exc)

    def run(self, query: str, params: dict | None = None):
        self.queries.append(query)
        if _is_chunk_delete(query) and self._left > 0:
            self._left -= 1
            raise RuntimeError(self._msg)
        if "count(c) AS c" in query:
            return [{"c": 3}]
        if "_DocMeta" in query and "RETURN" in query:
            return [{"doc_id": "d1", "owner_id": "u1", "content_hash": "h"}]
        if "count" in query.lower():
            return [{"c": 0}]
        return []


class _StoreNoRebuild(_Store):

    rebuild_fts_index = None


class FtsRepairTest(unittest.TestCase):

    def test_delete_doc_rebuilds_and_retries_once(self):
        s = _Store(fail_times=1)
        res = docstore.delete_doc(s, "d1", owner="u1", tombstone=False)
        self.assertTrue(res.get("executed"), res)
        self.assertEqual(s.rebuilds, 1, "재빌드가 정확히 한 번 돌아야 한다")
        self.assertEqual(sum(1 for q in s.queries if _is_chunk_delete(q)), 2, "실패 1 + 재시도 1")

    def test_retry_is_exactly_once_not_a_loop(self):
        s = _Store(fail_times=99)
        with self.assertRaises(RuntimeError):
            docstore.delete_doc(s, "d1", owner="u1", tombstone=False)
        self.assertEqual(s.rebuilds, 1)
        self.assertEqual(sum(1 for q in s.queries if _is_chunk_delete(q)), 2)

    def test_unrelated_error_does_not_trigger_rebuild(self):
        s = _Store(fail_times=1, msg="Runtime exception: Buffer manager exception: OOM")
        with self.assertRaises(RuntimeError):
            docstore.delete_doc(s, "d1", owner="u1", tombstone=False)
        self.assertEqual(s.rebuilds, 0)
        self.assertEqual(sum(1 for q in s.queries if _is_chunk_delete(q)), 1, "재시도하지 않는다")

    def test_backend_without_rebuild_reraises(self):
        s = _StoreNoRebuild(fail_times=1)
        with self.assertRaises(RuntimeError):
            docstore.delete_doc(s, "d1", owner="u1", tombstone=False)

    def test_put_doc_delete_path_is_also_wrapped(self):
        s = _Store(fail_times=1)
        res = docstore.put_doc(s, owner="u1", text="hello world\n\nsecond block",
                               doc_id="d1", title="t")
        self.assertTrue(res.get("executed") or res.get("chunks"), res)
        self.assertEqual(s.rebuilds, 1)


class MarkerTest(unittest.TestCase):

    def test_live_message_is_detected(self):
        self.assertTrue(EmbeddedBackend.is_fts_inconsistent(RuntimeError(LIVE_MSG)))

    def test_index_missing_is_not_this_condition(self):
        for m in ("Table Chunk doesn't have an index with name chunk_ft",
                  "Table Chunk does not exist",
                  "Runtime exception: Node(nodeOffset: 992) has connected edges in "
                  "table MENTIONS in the fwd direction, which cannot be deleted."):
            with self.subTest(m=m[:40]):
                self.assertFalse(EmbeddedBackend.is_fts_inconsistent(RuntimeError(m)))

    def test_both_marks_required(self):
        self.assertFalse(EmbeddedBackend.is_fts_inconsistent(
            RuntimeError("FTS index 'chunk_ft' query failed")))
        self.assertFalse(EmbeddedBackend.is_fts_inconsistent(
            RuntimeError("catalog is inconsistent")))


if __name__ == "__main__":
    unittest.main()
