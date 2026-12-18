from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store import durable_generation as dg  # noqa: E402

MB = 1024 * 1024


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


def _write(path: str, size: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as out:
        out.write(os.urandom(size))


_CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
marks = []
real = {n: getattr(os, n) for n in ("fsync", "fdatasync") if hasattr(os, n)}
def spy_for(n):
    def spy(fd):
        if os.path.realpath(os.readlink(f"/proc/self/fd/{fd}")) == os.path.realpath(sys.argv[3]):
            marks.append(os.fstat(fd).st_size)
        real[n](fd)
    return spy
for n in real:
    setattr(os, n, spy_for(n))
from store import embedded_backend as eb
eb.copy_synced(sys.argv[2], sys.argv[3])
print(json.dumps(marks))
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc/self/fd")
class DurableGenerationDirtyBoundTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.volume = os.path.join(self.tmp, "volume")
        self.root = os.path.join(self.volume, "db.generations")
        self.env = {"VINC_STORE_SNAPSHOT": os.path.join(self.volume, "db"),
                    "VINC_SNAPSHOT_FLUSH_MB": "1"}

    def _check(self, path: Path, marks: dict[str, list[int]]) -> None:
        size = path.stat().st_size
        staged = path.parent.with_name(path.parent.name.replace("generation-", "stage-")) / path.name
        self.assertGreater(size, MB)
        self.assertLessEqual(largest_unsynced(marks.get(os.path.realpath(staged), []), size), MB,
                             f"{path.name}: more than 1 MB was left unsynced on the volume")

    def test_full_generation_onto_the_volume_syncs_within_the_bound(self):
        base = os.path.join(self.tmp, "live", "db")
        _write(base, 5 * MB)
        _write(base + ".wal", 3 * MB)
        with patch.dict(os.environ, self.env), recording_syncs() as marks:
            record = dg.publish(self.root, base, sequence=1, wal=base + ".wal")
        generation = Path(self.root) / "generation-1"
        self._check(generation / "db", marks)
        self._check(generation / "db.wal", marks)
        self.assertEqual(record["base"]["sha256"],
                         hashlib.sha256(Path(base).read_bytes()).hexdigest())

    def test_wal_generation_onto_the_volume_syncs_within_the_bound(self):
        base = os.path.join(self.tmp, "live", "db")
        _write(base, MB // 2)
        with patch.dict(os.environ, self.env):
            dg.publish(self.root, base, sequence=1)
        _write(base + ".wal", 3 * MB)
        with patch.dict(os.environ, self.env), recording_syncs() as marks:
            record = dg.publish_wal(self.root, base, sequence=2)
        self._check(Path(self.root) / "generation-2" / "db.wal", marks)
        self.assertEqual(record["wal"]["sha256"],
                         hashlib.sha256(Path(base + ".wal").read_bytes()).hexdigest())

    def test_full_generation_off_the_volume_keeps_one_final_sync(self):
        base = os.path.join(self.tmp, "live", "db")
        _write(base, 3 * MB)
        local_root = os.path.join(self.tmp, "local-generations")
        with patch.dict(os.environ, {}), recording_syncs() as marks:
            os.environ.pop("VINC_STORE_SNAPSHOT", None)
            dg.publish(local_root, base, sequence=1)
        self.assertEqual(marks.get(os.path.realpath(Path(local_root) / "stage-1" / "db")),
                         [3 * MB])

    def _child_marks(self, value: str, size: int) -> list[int]:
        src = os.path.join(self.tmp, "src.bin")
        _write(src, size)
        dst = os.path.join(self.volume, "stage", "copy.bin")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        env = {**os.environ, **self.env, "VINC_SNAPSHOT_FLUSH_MB": value}
        run = subprocess.run([sys.executable, "-c", _CHILD, str(ROOT), src, dst],
                             env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, f"VINC_SNAPSHOT_FLUSH_MB={value!r}: {run.stderr[-400:]}")
        return json.loads(run.stdout.strip().splitlines()[-1])

    def test_unusable_flush_values_fall_back_to_the_default(self):
        for value in ("0", "-3", "abc", "nan", "inf", ""):
            with self.subTest(value=value):
                self.assertEqual(self._child_marks(value, 4096), [4096])

    def test_flush_values_below_one_megabyte_are_floored(self):
        self.assertEqual(self._child_marks("0.25", 3 * MB), [MB, 2 * MB, 3 * MB])

    def test_ephemeral_copy_evicts_page_cache_without_extra_fsyncs(self):
        from store import synced_copy
        src = os.path.join(self.tmp, "ephemeral_src.bin")
        dst = os.path.join(self.tmp, "ephemeral_dst.bin")
        _write(src, 3 * MB)
        forgets = []
        writebacks = []
        with patch.dict(os.environ, {"VINC_SNAPSHOT_FLUSH_MB": "1"}), \
                recording_syncs() as marks, \
                patch.object(synced_copy, "_forget", side_effect=lambda *a: forgets.append(a)), \
                patch.object(synced_copy, "_writeback", side_effect=lambda *a: writebacks.append(a)):
            os.environ.pop("VINC_STORE_SNAPSHOT", None)
            synced_copy.copy_file(src, dst)
        self.assertEqual(marks.get(os.path.realpath(dst)), None)
        self.assertGreaterEqual(len(writebacks), 3)
        self.assertGreaterEqual(len(forgets), 3)


if __name__ == "__main__":
    unittest.main()
