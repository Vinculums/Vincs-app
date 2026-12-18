# -*- coding: utf-8 -*-
from __future__ import annotations

import glob
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import embedded_backend as eb  # noqa: E402
from store.config import load_config  # noqa: E402

try:
    import ladybug as _DRIVER  # noqa: F401
except Exception:   # noqa: BLE001
    _DRIVER = None

_CHECKPOINT_RECORD = bytes.fromhex("0100000000000000fe773cb3d5173d7b25")

_CHILD = """
import os, sys, ladybug
db, lo, hi, how = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
d = ladybug.Database(db, checkpoint_threshold=1 << 30)
c = ladybug.Connection(d)
if lo == 0 and hi > 0:
    c.execute("CREATE NODE TABLE T(id INT64, s STRING, PRIMARY KEY(id))")
for i in range(lo, hi):
    c.execute(f"CREATE (:T {{id:{i}, s:'r{i}'}})")
if how == "checkpoint":
    c.execute("CHECKPOINT"); c.close(); d.close()
else:
    os._exit(0)
"""


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치")
class StaleCheckpointMarkerTest(unittest.TestCase):

    def setUp(self):
        root = Path(__file__).resolve().parents[2] / ".tmp"
        root.mkdir(exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix="stale-marker-", dir=str(root))
        self.db = os.path.join(self.dir, "db")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _rows(self, lo: int, hi: int, how: str) -> None:
        subprocess.run([sys.executable, "-c", _CHILD, self.db, str(lo), str(hi), how],
                       check=True, timeout=120, stdout=subprocess.DEVNULL)

    def _files(self) -> list[str]:
        return sorted(os.listdir(self.dir))

    def _open_and_count(self):
        err = io.StringIO()
        with redirect_stderr(err):
            store = eb.EmbeddedBackend.open(load_config({"data_dir": self.db}))
        self.assertIsNotNone(store, eb.EmbeddedBackend.last_open_error)
        try:
            rows = store.run("MATCH (t:T) RETURN count(*) AS n, count(DISTINCT t.id) AS d")
        finally:
            store.close()
        return rows[0]["n"], rows[0]["d"], err.getvalue()

    def _fabricate_marker_with_checkpoint_record(self) -> None:
        self._rows(0, 300, "exit")
        frozen = Path(self.db + ".wal").read_bytes()
        self._rows(0, 0, "checkpoint")
        self.assertEqual(self._files(), ["db"])
        self._rows(300, 400, "exit")
        Path(self.db + ".wal.checkpoint").write_bytes(frozen + _CHECKPOINT_RECORD)
        self.assertEqual(self._files(), ["db", "db.wal", "db.wal.checkpoint"])

    def test_the_engine_refuses_the_state_without_help(self):
        self._fabricate_marker_with_checkpoint_record()
        with self.assertRaises(Exception) as cm:
            _DRIVER.Database(self.db, throw_on_wal_replay_failure=False)
        self.assertIn("Cannot open file", str(cm.exception))
        self.assertIn("db.shadow", str(cm.exception))

    def test_marker_that_outlived_its_shadow_is_set_aside_and_every_row_survives(self):
        self._fabricate_marker_with_checkpoint_record()
        n, d, err = self._open_and_count()
        self.assertEqual((n, d), (400, 400))
        self.assertIn("outlived its shadow file", err)
        aside = glob.glob(self.db + ".wal.checkpoint.stale-*")
        self.assertEqual(len(aside), 1, self._files())
        self.assertFalse(os.path.exists(self.db + ".wal.checkpoint"))
        n, d, err = self._open_and_count()
        self.assertEqual((n, d), (400, 400))
        self.assertEqual(err, "")

    def test_marker_without_a_checkpoint_record_is_left_for_the_engine(self):
        self._rows(0, 300, "exit")
        os.replace(self.db + ".wal", self.db + ".wal.checkpoint")
        n, d, err = self._open_and_count()
        self.assertEqual((n, d), (300, 300))
        self.assertEqual(err, "")
        self.assertEqual(glob.glob(self.db + ".wal.checkpoint.stale-*"), [])

    def test_marker_beside_a_shadow_file_is_not_touched(self):
        Path(self.db + ".wal.checkpoint").write_bytes(b"\x00" * 16)
        Path(self.db + ".shadow").write_bytes(b"\x00" * 16)
        exc = RuntimeError(f"IO exception: Cannot open file {self.db}.shadow: No such file")
        self.assertEqual(eb._stale_checkpoint_marker_note(self.db, exc), "")
        self.assertEqual(self._files(), ["db.shadow", "db.wal.checkpoint"])

    def test_other_open_failures_do_not_move_the_marker(self):
        Path(self.db + ".wal.checkpoint").write_bytes(b"\x00" * 16)
        exc = RuntimeError("Checksum verification failed, the WAL file is corrupted.")
        self.assertEqual(eb._stale_checkpoint_marker_note(self.db, exc), "")
        self.assertEqual(self._files(), ["db.wal.checkpoint"])


if __name__ == "__main__":
    unittest.main()
