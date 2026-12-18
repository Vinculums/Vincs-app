from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()
DIM = 4
ROWS = 30

_CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
from store.backend import open_store
from store.config import load_config
s = open_store(load_config({"data_dir": sys.argv[2]}))
s.provision(dim=%(dim)d)
s.run("CREATE (:Chunk {chunk_id: 'c', doc_id: 'd', owner_id: 'o', text: 'alpha beta', layer: 'body'})")
for i in range(%(rows)d):
    s.run("CREATE (:ChunkVec {vec_id: $v, chunk_id: 'c', doc_id: 'd', owner_id: 'o', "
          "seq: $s, embedding: $e})",
          {"v": "c#%%03d" %% i, "s": i, "e": [float(i %% 7), float(i %% 5), 1.0, 2.0]})
s.ensure_search_indexes()
s._load_ext("vector")
s._conn.execute("CALL CREATE_VECTOR_INDEX('ChunkVec','chunk_vec','embedding')")
s.run("CHECKPOINT")
if sys.argv[3] == "remnant":
    s._conn.execute("CALL DROP_VECTOR_INDEX('ChunkVec','chunk_vec')")
    os._exit(0)
s.close()
""" % {"dim": DIM, "rows": ROWS}


@unittest.skipIf(_DRIVER is None, "embedded driver (ladybug) is not installed")
class HnswBootDropTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self.dir = os.path.join(self._tmp, "store")
        self.store = None

    def tearDown(self):
        if self.store is not None:
            self.store.close()

    def _open(self, mode: str):
        subprocess.run([sys.executable, "-c", _CHILD, str(ROOT), self.dir, mode],
                       check=True, timeout=120)
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config({"data_dir": self.dir}))
        self.store.provision(dim=DIM)
        return self.store

    def _indexes(self):
        return {(t, i) for t, i in self.store.search_indexes()}

    def test_boot_drops_hnsw_once_and_keeps_fulltext(self):
        s = self._open("plain")
        self.assertIn(("ChunkVec", "chunk_vec"), self._indexes())
        first = s.drop_hnsw_indexes(dim=DIM)
        self.assertEqual(first["state"], "dropped")
        self.assertEqual(first["tables"], ["ChunkVec"])
        self.assertEqual(s.drop_hnsw_indexes(dim=DIM), {"state": "absent"})
        self.assertNotIn(("ChunkVec", "chunk_vec"), self._indexes())
        self.assertIn(("Chunk", "chunk_ft"), self._indexes())
        hits = s.vector_search([1.0, 1.0, 1.0, 2.0], 3, {"owner_id": "o"})
        self.assertEqual([h["id"] for h in hits], ["c"])

    def test_boot_drop_repairs_a_remnant_and_keeps_rows(self):
        s = self._open("remnant")
        res = s.drop_hnsw_indexes(dim=DIM)
        self.assertIn(res["state"], ("dropped", "absent"))
        self.assertNotIn(("ChunkVec", "chunk_vec"), self._indexes())
        n = s.run("MATCH (v:ChunkVec) RETURN count(v) AS n")[0]["n"]
        self.assertEqual(n, ROWS)
        s.run("CREATE (:ChunkVec {vec_id: 'c#999', chunk_id: 'c', doc_id: 'd', owner_id: 'o', "
              "seq: 999, embedding: [1.0, 1.0, 1.0, 1.0]})")
        self.assertEqual(s.run("MATCH (v:ChunkVec) RETURN count(v) AS n")[0]["n"], ROWS + 1)


if __name__ == "__main__":
    unittest.main()
