# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag        # noqa: E402
from api import neighbors as nb         # noqa: E402
from api import query as q              # noqa: E402

OWNER = "user:nbr"
OTHER = "user:other"


class ExistenceFailure(unittest.TestCase):
    def test_failed_exact_lookup_cannot_be_replaced_by_fuzzy_candidates(self):
        for candidates in ([], [{"id": "record:x"}]):
            with self.subTest(candidates=candidates), \
                 mock.patch.object(nb, "execute", side_effect=[
                     {"executed": True, "rows": []}, {"executed": True, "rows": []},
                     {"executed": True, "rows": []}, {"executed": False, "note": "store_busy"}]), \
                 mock.patch.object(nb, "near_nodes", return_value=candidates) as fuzzy:
                result = q.neighbors("record:x", owner=OWNER, store=object())
                self.assertFalse(result["executed"])
                self.assertNotIn("found", result)
                fuzzy.assert_not_called()


def _fresh_store():
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
    keep = {k: os.environ.get(k) for k in keys}
    os.environ["MEMORY_STORE_BACKEND"] = "embedded"
    os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
    os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    return store, keep


def _restore(keep):
    for k, v in keep.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


_DRIVER_MISSING = None
try:
    import ladybug  # noqa: F401
except Exception as exc:              # noqa: BLE001
    _DRIVER_MISSING = f"{type(exc).__name__}: {exc}"


@unittest.skipIf(_DRIVER_MISSING, f"임베디드 드라이버 미설치 — {_DRIVER_MISSING}")
class EdgelessNodesExist(unittest.TestCase):

    def setUp(self):
        self.store, self._keep = _fresh_store()
        frag.merge_fragment({"owner": OWNER, "nodes": [
            {"id": "record:zzz-1", "type": "record", "title": "A measurement with prose only"},
            {"id": "episode:zzz-2", "type": "episode", "title": "Something that happened once"},
            {"id": "bridge:zzz-3", "type": "bridge", "title": "A junction between two areas"},
            {"id": "concept:zzz-4", "type": "concept", "title": "An idea worth reusing"},
        ]}, store=self.store)

    def tearDown(self):
        try:
            self.store.close()
        finally:
            _restore(self._keep)

    def test_엣지_0인_노드가_존재로_보고된다(self):
        broken = []
        for nid in ("record:zzz-1", "episode:zzz-2", "bridge:zzz-3", "concept:zzz-4"):
            r = q.neighbors(nid, owner=OWNER, store=self.store)
            if not r.get("found"):
                broken.append(f"{nid}: found={r.get('found')} error={r.get('error')!r}")
            elif r.get("count"):
                broken.append(f"{nid}: 이웃이 0이어야 하는데 {r.get('count')}")
        self.assertEqual(broken, [], "엣지 0인 노드가 없는 것으로 보고됐다:\n  "
                                     + "\n  ".join(broken))

    def test_이웃이_없다는_사실은_그대로_전달된다(self):
        r = q.neighbors("record:zzz-1", owner=OWNER, store=self.store)
        self.assertTrue(r["found"])
        self.assertEqual(r["count"], 0)
        self.assertEqual(r["neighbors"], [])
        self.assertIsNone(r.get("error"))
        self.assertIn("no relations yet", r.get("hint", ""))

    def test_진짜_없는_id_는_여전히_없다고_한다(self):
        r = q.neighbors("record:does-not-exist-at-all", owner=OWNER, store=self.store)
        self.assertFalse(r["found"])
        self.assertIn("unknown node", r.get("error") or "")

    def test_남의_노드는_없는_것과_같이_보인다(self):
        r = q.neighbors("record:zzz-1", owner=OTHER, store=self.store)
        self.assertFalse(r["found"], f"남의 노드가 보인다: {r}")


if __name__ == "__main__":
    unittest.main()
