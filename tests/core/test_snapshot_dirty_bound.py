from __future__ import annotations

import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store import embedded_backend as eb  # noqa: E402
import pytest

_DRIVER, _NAME = eb.import_driver()
BOUND = 1024 * 1024


@contextmanager
def recording_syncs():
    marks: dict[str, list[int]] = {}
    real = {name: getattr(os, name) for name in ("fsync", "fdatasync") if hasattr(os, name)}

    def spy_for(name):
        def spy(fd: int) -> None:
            try:
                path = os.path.realpath(os.readlink(f"/proc/self/fd/{fd}"))
                if os.path.isfile(path):
                    marks.setdefault(path, []).append(os.fstat(fd).st_size)
            except OSError:
                pass
            real[name](fd)
        return spy

    for name in real:
        setattr(os, name, spy_for(name))
    try:
        yield marks
    finally:
        for name, fn in real.items():
            setattr(os, name, fn)


def largest_unsynced(marks: list[int], size: int) -> int:
    points = [0] + marks
    gaps = [b - a for a, b in zip(points, points[1:])]
    tail = size - (marks[-1] if marks else 0)
    return max(gaps + [tail])


def _open(data_dir: str):
    from store.backend import open_store
    from store.config import load_config
    s = open_store(load_config({"data_dir": data_dir}))
    assert s is not None, eb.EmbeddedBackend.last_open_error
    s.provision(dim=4)
    return s


def _files(produced: str) -> list[Path]:
    root = Path(produced)
    if root.is_dir():
        return sorted(p for p in root.rglob("*") if p.is_file())
    return [p for p in (root, Path(produced + ".wal")) if p.is_file()]


@unittest.skipIf(_DRIVER is None, "embedded driver not installed")
@unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc/self/fd")
class SnapshotDirtyBoundTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.src = os.path.join(self.tmp, "work", "store")
        self.volume = os.path.join(self.tmp, "volume")
        os.makedirs(self.volume)
        self.store = _open(self.src)
        pad = "x" * 300
        for a in range(0, 12000, 500):
            self.store.run(
                "UNWIND range($a, $b) AS k MERGE (c:Concept {concept_id: 'c' + string(k)}) "
                "SET c.title = 'title ' + string(k) + ' ' + $pad, c.owner_id = 'user:a'",
                {"a": a, "b": a + 499, "pad": pad})

    def tearDown(self):
        self.store.close()

    def _snapshot(self, dest: str, env: dict[str, str]):
        os.makedirs(dest, exist_ok=True)
        with patch.dict(os.environ, env, clear=False), recording_syncs() as marks:
            for key in ("VINC_STORE_SNAPSHOT", "VINC_SNAPSHOT_FLUSH_MB"):
                if key not in env:
                    os.environ.pop(key, None)
            produced = self.store.snapshot(dest)
        return produced, marks

    def test_snapshot_onto_the_volume_never_holds_more_than_the_bound_unsynced(self):
        produced, marks = self._snapshot(
            os.path.join(self.volume, "stage"),
            {"VINC_STORE_SNAPSHOT": os.path.join(self.volume, "db"), "VINC_SNAPSHOT_FLUSH_MB": "1"})
        files = _files(produced)
        self.assertTrue(any(p.stat().st_size > BOUND for p in files),
                        "the store is too small to exercise the bound")
        for p in files:
            size = p.stat().st_size
            self.assertLessEqual(largest_unsynced(marks.get(os.path.realpath(p), []), size), BOUND,
                                 f"{p.name}: more than {BOUND} bytes were left unsynced")

    def test_snapshot_to_a_local_stage_adds_no_syncs(self):
        produced, marks = self._snapshot(os.path.join(self.tmp, "local-stage"), {})
        files = _files(produced)
        self.assertTrue(files)
        self.assertEqual({p.name: marks.get(os.path.realpath(p), []) for p in files},
                         {p.name: [] for p in files})

    @pytest.mark.slow

    def test_snapshot_copy_is_byte_identical(self):
        produced, _ = self._snapshot(
            os.path.join(self.volume, "stage"),
            {"VINC_STORE_SNAPSHOT": os.path.join(self.volume, "db"), "VINC_SNAPSHOT_FLUSH_MB": "1"})
        copied = _files(produced)
        self.assertTrue(copied)
        for p in copied:
            origin = Path(self.src + p.name[len(Path(produced).name):])
            self.assertEqual(p.read_bytes(), origin.read_bytes(), p.name)


if __name__ == "__main__":
    unittest.main()
