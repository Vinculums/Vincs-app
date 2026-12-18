# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store import embedded_backend as eb  # noqa: E402
from store import persistence  # noqa: E402

_DRIVER, _NAME = eb.import_driver()


def _open(data_dir: str):
    from store.backend import open_store
    from store.config import load_config
    s = open_store(load_config({"data_dir": data_dir}))
    assert s is not None, eb.EmbeddedBackend.last_open_error
    s.provision(dim=4)
    return s


_CHILD = r"""
import os, random, sys, threading, time
if sys.platform.startswith("linux"):
    import ctypes
    ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)
sys.path.insert(0, sys.argv[1])
from store.backend import open_store
from store.config import load_config
mode, seconds = sys.argv[3], float(sys.argv[4])
rows = int(sys.argv[5]) if len(sys.argv) > 5 else 4000
s = open_store(load_config({"data_dir": sys.argv[2]}))
s.provision(dim=4)
for a in range(0, rows, 500):
    s.run("UNWIND range($a, $b) AS k MERGE (c:Concept {concept_id: 'c' + string(k)}) "
          "SET c.title = 'title ' + string(k), c.owner_id = 'user:a'", {"a": a, "b": a + 499})
stop = time.time() + seconds
errs = []

def reader(seed):
    rv = s.reader_view()
    rnd = random.Random(seed)
    try:
        while time.time() < stop:
            k = rnd.randrange(rows)
            if k % 2:
                rv.run("MATCH (c:Concept {concept_id: $id}) RETURN c.title", {"id": f"c{k}"})
            else:
                rv.run("MATCH (c:Concept) WHERE c.title CONTAINS $t "
                       "RETURN c.concept_id, c.title LIMIT 200", {"t": str(k % 97)})
    except Exception as e:
        errs.append(f"{type(e).__name__}: {e}"[:200])
    finally:
        rv.close()

ts = [threading.Thread(target=reader, args=(i,)) for i in range(6)]
for t in ts:
    t.start()
n, ckpts = rows, 0
while time.time() < stop:
    for _ in range(20):
        n += 1
        s.run("MERGE (c:Concept {concept_id: $id}) SET c.title = $t", {"id": f"w{n}", "t": "x" * 200})
        # 있는 행도 고친다 — 체크포인트가 리더가 훑는 열 조각을 다시 쓰게 된다.
        s.run("MATCH (c:Concept {concept_id: $id}) SET c.title = $t",
              {"id": f"c{random.randrange(rows)}", "t": "y" * 150})
    if mode == "alone":
        s._checkpoint_alone()
    else:
        s.run("CHECKPOINT")
    ckpts += 1
for t in ts:
    t.join()
print("checkpoints", ckpts, flush=True)
for e in errs[:3]:
    print("reader error", e, flush=True)
s.close()
print("survived", flush=True)
"""


def run_child(data_dir: str, mode: str, seconds: float, rows: int = 4000) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", _CHILD, str(ROOT), data_dir, mode, str(seconds),
                           str(rows)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=300)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class CheckpointAloneTests(unittest.TestCase):

    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(), "store")

    def test_snapshot_checkpoints_with_the_store_held_alone(self):
        s = _open(self.dir)
        seen: list[bool] = []
        real = s.run

        def spy(query, params=None, **kw):
            if query == "CHECKPOINT":
                seen.append(eb.DDL_GUARD._owner == threading.get_ident())
            return real(query, params, **kw)

        s.run = spy
        try:
            s.snapshot(tempfile.mkdtemp())
        finally:
            s.run = real
            s.close()
        self.assertTrue(seen, "스냅샷이 CHECKPOINT 를 돌리지 않았다")
        self.assertTrue(all(seen), "CHECKPOINT 가 배타 가드 없이 돌았다 — 읽기와 겹치면 엔진이 죽는다")

    def test_reads_on_other_connections_survive_snapshot_checkpoints(self):
        r = run_child(self.dir, "alone", 8.0)
        self.assertEqual(r.returncode, 0,
                         f"rc={r.returncode} (0x{r.returncode & 0xFFFFFFFF:08X})\n"
                         f"{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
        lines = r.stdout.splitlines()
        self.assertIn("survived", lines)
        self.assertFalse([ln for ln in lines if ln.startswith("reader error")], lines)
        ckpts = [int(ln.split()[1]) for ln in lines if ln.startswith("checkpoints ")]
        self.assertTrue(ckpts and ckpts[0] > 0, lines)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class UnfinishedCheckpointTests(unittest.TestCase):

    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(), "store")
        self.snap = os.path.join(tempfile.mkdtemp(), "store")

    def test_a_leftover_companion_blocks_the_copy_and_keeps_the_old_generation(self):
        s = _open(self.dir)
        s._checkpoint_alone = lambda: None
        s._recover_checkpoint = eb._unfinished_checkpoint
        try:
            for suffix in (".wal.checkpoint", ".shadow"):
                with self.subTest(suffix=suffix):
                    with open(self.snap, "wb") as f:
                        f.write(b"OLD")
                    left = self.dir + suffix
                    with open(left, "wb") as f:
                        f.write(b"x")
                    try:
                        state = persistence.save_snapshot(s, snapshot_path=self.snap)
                    finally:
                        os.remove(left)
                    self.assertTrue(state.startswith("error:"), state)
                    self.assertIn("unfinished checkpoint", state)
                    with open(self.snap, "rb") as f:
                        self.assertEqual(f.read(), b"OLD", "옛 세대가 바뀌었다")
                    self.assertFalse(os.path.exists(self.snap + persistence.PREV_SUFFIX),
                                     "옛 세대를 .prev 로 물렸다")
            self.assertEqual(persistence.save_snapshot(s, snapshot_path=self.snap), "ok")
        finally:
            s.close()


_WAL_CHILD = """
import os, sys, ladybug
d = ladybug.Database(sys.argv[1], checkpoint_threshold=1 << 30)
c = ladybug.Connection(d)
c.execute("CREATE NODE TABLE T(id INT64, PRIMARY KEY(id))")
for i in range(int(sys.argv[2])):
    c.execute(f"CREATE (:T {{id:{i}}})")
os._exit(0)
"""


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class FailedCheckpointRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.join(tempfile.mkdtemp(), "store")
        self.snap = os.path.join(tempfile.mkdtemp(), "store")

    def _leave_frozen_wal(self, s, rows: int) -> None:
        s._close_handles()
        subprocess.run([sys.executable, "-c", _WAL_CHILD, self.dir, str(rows)],
                       check=True, timeout=120, stdout=subprocess.DEVNULL)
        os.replace(self.dir + ".wal", self.dir + ".wal.checkpoint")
        raise RuntimeError("Buffer manager exception: Unable to allocate memory! "
                           "The buffer pool is full and no memory could be freed!")

    def test_the_snapshot_after_a_failed_checkpoint_recovers_and_keeps_every_commit(self):
        s = _open(self.dir)
        s.run("MERGE (c:Concept {concept_id: 'before'}) SET c.title = 'kept'")
        real = s._checkpoint_alone
        s._checkpoint_alone = lambda: self._leave_frozen_wal(s, 40)
        try:
            state = persistence.save_snapshot(s, snapshot_path=self.snap)
            self.assertEqual(state, "ok")
            self.assertEqual(eb._unfinished_checkpoint(self.dir), [])
            self.assertFalse(os.path.exists(self.snap + ".wal.checkpoint"))
            s._checkpoint_alone = real
            self.assertEqual(persistence.save_snapshot(s, snapshot_path=self.snap), "ok")
            self.assertEqual(s.run("MATCH (t:T) RETURN count(*) AS n")[0]["n"], 40)
        finally:
            s.close()
        copy = _open(self.snap)
        try:
            self.assertEqual(copy.run("MATCH (t:T) RETURN count(*) AS n")[0]["n"], 40)
            got = copy.run("MATCH (c:Concept {concept_id: 'before'}) RETURN c.title AS t")
            self.assertEqual([r["t"] for r in got], ["kept"])
        finally:
            copy.close()

    def test_a_leftover_the_reopen_cannot_finish_still_blocks_the_copy(self):
        s = _open(self.dir)
        s._checkpoint_alone = lambda: None
        reopened: list[bool] = []
        real_reopen, real_run = s._reopen_handles, s.run

        def spy(src):
            reopened.append(eb.DDL_GUARD._owner == threading.get_ident())
            real_reopen(src)

        def run(query, params=None, **kw):
            out = real_run(query, params, **kw)
            if query == "CHECKPOINT":
                with open(self.dir + ".shadow", "wb") as f:
                    f.write(b"x")
            return out

        s._reopen_handles, s.run = spy, run
        try:
            with open(self.snap, "wb") as f:
                f.write(b"OLD")
            with open(self.dir + ".shadow", "wb") as f:
                f.write(b"x")
            state = persistence.save_snapshot(s, snapshot_path=self.snap)
        finally:
            if os.path.exists(self.dir + ".shadow"):
                os.remove(self.dir + ".shadow")
            s.close()
        self.assertEqual(reopened, [True], "회복이 배타 가드 밖에서 다시 열었다")
        self.assertTrue(state.startswith("error:"), state)
        with open(self.snap, "rb") as f:
            self.assertEqual(f.read(), b"OLD")


if __name__ == "__main__":
    unittest.main()
