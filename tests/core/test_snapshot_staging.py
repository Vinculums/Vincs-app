# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest

from store import persistence


class _Store:

    def __init__(self, name: str, *, body: bytes = b"NEW-DB", wal: bytes | None = b"NEW-WAL",
                 boom: bool = False):
        self.name, self.body, self.wal, self.boom = name, body, wal, boom
        self.calls = 0

    def snapshot(self, dest_dir: str) -> str:
        self.calls += 1
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, self.name)
        with open(dest, "wb") as fh:
            fh.write(self.body)
        if self.wal is not None:
            with open(dest + ".wal", "wb") as fh:
                fh.write(self.wal)
        if self.boom:
            raise RuntimeError("죽었다 — 옮기기 전")
        return dest


def _persistent(tmp: str, name: str, body: bytes, wal: bytes | None):
    p = os.path.join(tmp, name)
    with open(p, "wb") as fh:
        fh.write(body)
    if wal is not None:
        with open(p + ".wal", "wb") as fh:
            fh.write(wal)
    return p


class StagingTest(unittest.TestCase):

    def test_same_basename_still_goes_through_staging(self):
        seen = {}

        class _Spy(_Store):
            def snapshot(self, dest_dir):
                seen["dir"] = dest_dir
                return super().snapshot(dest_dir)

        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD-DB", b"OLD-WAL")
            self.assertEqual(persistence.save_snapshot(_Spy("db"), snap_path), "ok")
            self.assertNotEqual(os.path.abspath(seen["dir"]), os.path.abspath(tmp),
                                "목적지 디렉터리에 직접 떨궜다 — 영속본을 덮어쓰는 경로")
            self.assertIn(persistence.STAGE_PREFIX, seen["dir"])
            with open(snap_path, "rb") as fh:
                self.assertEqual(fh.read(), b"NEW-DB")

    def test_crash_before_move_leaves_the_old_snapshot_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD-DB", b"OLD-WAL")
            state = persistence.save_snapshot(_Store("db", boom=True), snap_path)
            self.assertTrue(state.startswith("error"), state)
            with open(snap_path, "rb") as fh:
                self.assertEqual(fh.read(), b"OLD-DB", "영속본이 훼손됐다")
            with open(snap_path + ".wal", "rb") as fh:
                self.assertEqual(fh.read(), b"OLD-WAL")

    def test_stale_sidecar_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD-DB", b"OLD-WAL")
            self.assertEqual(
                persistence.save_snapshot(_Store("db", wal=None), snap_path), "ok")
            with open(snap_path, "rb") as fh:
                self.assertEqual(fh.read(), b"NEW-DB")
            self.assertFalse(os.path.exists(snap_path + ".wal"),
                             "옛 .wal 이 새 본 파일과 짝이 됐다")

    def test_staging_is_cleaned_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD", b"OLD")
            persistence.save_snapshot(_Store("db"), snap_path)
            leftovers = [n for n in os.listdir(tmp) if n.startswith(persistence.STAGE_PREFIX)]
            self.assertEqual(leftovers, [], f"스테이징이 남았다: {leftovers}")

    def test_previous_crash_leftover_does_not_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD", b"OLD")
            stale = os.path.join(tmp, persistence.STAGE_PREFIX + "db")
            os.makedirs(stale, exist_ok=True)
            with open(os.path.join(stale, "db"), "wb") as fh:
                fh.write(b"GARBAGE")
            self.assertEqual(persistence.save_snapshot(_Store("db"), snap_path), "ok")
            with open(snap_path, "rb") as fh:
                self.assertEqual(fh.read(), b"NEW-DB")

    def test_producing_nothing_is_an_error_not_a_silent_ok(self):
        class _Empty:
            def snapshot(self, dest_dir):
                os.makedirs(dest_dir, exist_ok=True)
                return os.path.join(dest_dir, "db")
        with tempfile.TemporaryDirectory() as tmp:
            snap_path = _persistent(tmp, "db", b"OLD", None)
            self.assertTrue(
                persistence.save_snapshot(_Empty(), snap_path).startswith("error"))
            with open(snap_path, "rb") as fh:
                self.assertEqual(fh.read(), b"OLD")


if __name__ == "__main__":
    unittest.main()
