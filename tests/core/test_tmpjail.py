# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
import tempfile
import unittest

_TESTS = str(Path(__file__).resolve().parents[1])
if _TESTS not in sys.path:
    sys.path.insert(0, _TESTS)

import _tmpjail  # noqa: E402


class TmpJailTests(unittest.TestCase):
    def test_new_temp_dirs_land_in_the_jail(self):
        d = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, d)
        self.assertIn("vinc-tests-", d,
                      "임시 디렉터리가 우리 밖에 생겼다 — 이 러너의 우리 훅이 "
                      "빠졌다(pytest 면 tests/conftest.py, unittest 면 verify.py). "
                      "이대로 두면 시스템 /tmp 가 CI 러너를 멈출 때까지 쌓인다")

    def test_child_processes_inherit_the_jail(self):
        for key in ("TMPDIR", "TEMP", "TMP"):
            self.assertIn("vinc-tests-", os.environ.get(key, ""), key)



@unittest.skipUnless(os.name == "posix", "posix only")
class TmpJailSweepTests(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.base, True)

    def _jail(self, owner):
        d = tempfile.mkdtemp(prefix="vinc-tests-", dir=self.base)
        if owner is not None:
            Path(d, ".owner").write_text(str(owner), encoding="ascii")
        return d

    def _dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def test_dead_owner_is_removed(self):
        d = self._jail(self._dead_pid())
        Path(d, "big").write_text("x")
        self.assertEqual(_tmpjail.sweep(self.base), [d])
        self.assertFalse(os.path.exists(d))

    def test_live_owner_is_kept(self):
        mine = self._jail(os.getpid())
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        other = self._jail(p.pid)
        self.assertEqual(_tmpjail.sweep(self.base), [])
        self.assertTrue(os.path.isdir(mine))
        self.assertTrue(os.path.isdir(other))

    def test_keep_is_never_removed(self):
        d = self._jail(self._dead_pid())
        self.assertEqual(_tmpjail.sweep(self.base, keep=d), [])
        self.assertTrue(os.path.isdir(d))

    def test_no_owner_old_is_removed_young_is_kept(self):
        old = self._jail(None)
        young = self._jail(None)
        past = time.time() - 7 * 3600
        os.utime(old, (past, past))
        self.assertEqual(_tmpjail.sweep(self.base), [old])
        self.assertTrue(os.path.isdir(young))

    def test_other_names_and_files_are_ignored(self):
        other = tempfile.mkdtemp(prefix="other-", dir=self.base)
        f = Path(self.base, "vinc-tests-file")
        f.write_text("x")
        os.utime(f, (0, 0))
        self.assertEqual(_tmpjail.sweep(self.base), [])
        self.assertTrue(os.path.isdir(other))
        self.assertTrue(f.exists())

    def test_removal_failure_does_not_raise(self):
        self._jail(self._dead_pid())
        orig = _tmpjail.shutil.rmtree
        def boom(*a, **k):
            raise OSError("boom")
        _tmpjail.shutil.rmtree = boom
        try:
            _tmpjail.sweep(self.base)
        finally:
            _tmpjail.shutil.rmtree = orig
        self.assertEqual(_tmpjail.sweep("/nonexistent-vinc-base"), [])

    def test_current_jail_records_its_owner(self):
        before = tempfile.gettempdir()
        root = _tmpjail._ROOT
        if root is None:
            self.skipTest("jail not installed in this runner")
        self.assertIs(sys.modules["_tmpjail"], _tmpjail)
        self.assertEqual(_tmpjail.install(), root)
        self.assertEqual(tempfile.gettempdir(), before)
        self.assertEqual(Path(root, ".owner").read_text(encoding="ascii"), str(os.getpid()))


if __name__ == "__main__":
    unittest.main()
