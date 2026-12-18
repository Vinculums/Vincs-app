from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from store import chunk_store as cs                     # noqa: E402
from store import durable_generation as dg             # noqa: E402
from store import persistence                          # noqa: E402

MIB = cs.CHUNK_BYTES


def _blob(n_chunks: int, seed: int) -> bytes:
    return b"".join(bytes([(seed + i) % 251]) * MIB for i in range(n_chunks)) + b"tail" * seed


class _FakeStore:
    def __init__(self, live: str):
        self.live = live
        Path(live).write_bytes(_blob(4, 1))

    def write(self, data: bytes) -> dict:
        with open(self.live + ".wal", "ab") as f:
            f.write(data)
        return {"ok": True}

    def snapshot(self, dest_dir: str) -> str:
        wal = Path(self.live + ".wal")
        if wal.exists():
            Path(self.live).write_bytes(Path(self.live).read_bytes() + wal.read_bytes())
            wal.unlink()
        dest = os.path.join(dest_dir, os.path.basename(self.live))
        shutil.copy2(self.live, dest)
        return dest


def _tree(root: str) -> set[str]:
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            out.add(os.path.relpath(os.path.join(dirpath, name), root))
    return out


class _Env(unittest.TestCase):
    chunks = "0"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.live = str(self.tmp / "local" / "db")
        self.snap = str(self.tmp / "share" / "db")
        self.root = persistence.generations_root(self.snap)
        os.makedirs(os.path.dirname(self.live))
        os.makedirs(os.path.dirname(self.snap))
        env = mock.patch.dict(os.environ, {"VINC_STORE_SNAPSHOT": self.snap,
                                           "VINC_TOPIC_CONVERSION": "0",
                                           persistence.DURABLE_ENV: "on",
                                           persistence.CHUNKS_ENV: self.chunks})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(persistence.REVISION_ENV, None)
        persistence._last_full.clear()
        self.addCleanup(persistence._last_full.clear)
        self.err = io.StringIO()
        quiet = contextlib.redirect_stderr(self.err)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def restored(self) -> bytes:
        target = self.tmp / "restored" / "db"
        shutil.rmtree(target.parent, ignore_errors=True)
        state = persistence.restore_newest(str(target), self.snap)
        self.assertIsNone(persistence.restore_state_is_fatal(state), state)
        data = target.read_bytes()
        wal = Path(f"{target}.wal")
        return data + (wal.read_bytes() if wal.exists() else b"")

    def live_bytes(self) -> bytes:
        wal = Path(self.live + ".wal")
        return Path(self.live).read_bytes() + (wal.read_bytes() if wal.exists() else b"")


class ChunkStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.src = self.tmp / "base"
        self.src.write_bytes(_blob(5, 3))
        self.chunks = self.tmp / "chunks"

    def test_upload_is_idempotent_and_only_sends_missing_chunks(self):
        manifest = cs.hash_file(self.src)
        self.assertEqual(6, len(manifest["chunks"]))
        first = cs.upload(self.chunks, self.src, manifest)
        self.assertEqual(6, first["chunks_uploaded"])
        self.assertEqual(manifest["size"], first["bytes_uploaded"])
        again = cs.upload(self.chunks, self.src, manifest)
        self.assertEqual(0, again["chunks_uploaded"])
        data = bytearray(self.src.read_bytes())
        data[MIB + 7] ^= 1
        self.src.write_bytes(bytes(data))
        changed = cs.hash_file(self.src)
        delta = cs.upload(self.chunks, self.src, changed)
        self.assertEqual((1, MIB), (delta["chunks_uploaded"], delta["bytes_uploaded"]))
        forced = cs.upload(self.chunks, self.src, changed, full=True)
        self.assertEqual(6, forced["chunks_uploaded"])
        self.assertFalse([p for p in self.chunks.rglob(".tmp-*")])

    def test_assemble_round_trips_and_verifies_each_chunk_and_the_whole_file(self):
        manifest = cs.hash_file(self.src)
        cs.upload(self.chunks, self.src, manifest)
        out = self.tmp / "out"
        cs.assemble(self.chunks, manifest, out)
        self.assertEqual(self.src.read_bytes(), out.read_bytes())
        victim = cs.chunk_path(self.chunks, manifest["chunks"][2])
        victim.write_bytes(b"x" * MIB)
        with self.assertRaises(cs.ChunkError):
            cs.verify(self.chunks, manifest)
        victim.unlink()
        with self.assertRaises(cs.ChunkError):
            cs.verify(self.chunks, manifest)
        cs.upload(self.chunks, self.src, manifest)
        bad = dict(manifest, sha256="0" * 64)
        with self.assertRaises(cs.ChunkError):
            cs.verify(self.chunks, bad)

    def test_a_source_that_changes_under_the_upload_is_refused(self):
        manifest = cs.hash_file(self.src)
        self.src.write_bytes(_blob(5, 9))
        with self.assertRaises(cs.ChunkError):
            cs.upload(self.chunks, self.src, manifest)

    def test_prune_keeps_named_chunks_and_fresh_temp_files(self):
        manifest = cs.hash_file(self.src)
        cs.upload(self.chunks, self.src, manifest)
        keep = set(manifest["chunks"][:2])
        shard = cs.chunk_path(self.chunks, manifest["chunks"][0]).parent
        fresh = shard / ".tmp-fresh"
        old = shard / ".tmp-old"
        fresh.write_bytes(b"1")
        old.write_bytes(b"1")
        os.utime(old, (time.time() - 2 * cs.TMP_GRACE_S,) * 2)
        cs.prune(self.chunks, keep)
        left = {p.name for p in self.chunks.rglob("*") if p.is_file()}
        self.assertEqual(keep | {".tmp-fresh"}, left)

    def test_a_malformed_manifest_is_refused(self):
        path = self.tmp / "m.json"
        cs.write_manifest(path, dict(cs.hash_file(self.src), chunks=["a" * 64]))
        with self.assertRaises(cs.ChunkError):
            cs.read_manifest(path)


class RestoreEachFormat(_Env):
    def _publish(self, fn, **kw):
        return fn(self.root, self.live, sequence=dg.next_sequence(self.root), **kw)

    def test_format_1_2_3_and_wal_on_chunks_all_restore(self):
        store = _FakeStore(self.live)
        self._publish(dg.publish)
        self.assertEqual(self.live_bytes(), self.restored())
        store.write(b"+a")
        self.assertEqual(2, self._publish(dg.publish_wal)["format"])
        self.assertEqual(self.live_bytes(), self.restored())
        store.snapshot(str(self.tmp))
        record = self._publish(dg.publish_chunked)
        self.assertEqual(3, record["format"])
        self.assertEqual(self.live_bytes(), self.restored())
        store.write(b"+b")
        record = self._publish(dg.publish_wal)
        self.assertEqual((2, record["sequence"] - 1), (record["format"], record["base_sequence"]))
        self.assertEqual(self.live_bytes(), self.restored())

    def test_a_corrupt_chunk_stops_the_boot(self):
        store = _FakeStore(self.live)
        record = self._publish(dg.publish_chunked)
        store.write(b"+a")
        self._publish(dg.publish_wal)
        manifest = cs.read_manifest(Path(self.root) / f"generation-{record['sequence']}" / cs.MANIFEST)
        victim = cs.chunk_path(Path(self.root) / cs.CHUNKS_DIR, manifest["chunks"][1])
        victim.write_bytes(b"\0" * MIB)
        target = self.tmp / "restored" / "db"
        state = persistence.restore_newest(str(target), self.snap)
        self.assertTrue(state.startswith("error"), state)
        self.assertIsNotNone(persistence.restore_state_is_fatal(state))
        self.assertFalse(target.exists())
        self.assertFalse(Path(f"{target}.restore-stage").exists())

    def test_a_manifest_that_disagrees_with_its_commit_stops_the_boot(self):
        _FakeStore(self.live)
        record = self._publish(dg.publish_chunked)
        path = Path(self.root) / f"generation-{record['sequence']}" / cs.MANIFEST
        manifest = cs.read_manifest(path)
        other = Path(self.tmp / "other")
        other.write_bytes(_blob(4, 7))
        cs.write_manifest(path, cs.hash_file(other))
        cs.upload(Path(self.root) / cs.CHUNKS_DIR, other, cs.hash_file(other))
        self.assertNotEqual(manifest["sha256"], cs.read_manifest(path)["sha256"])
        state = persistence.restore_newest(str(self.tmp / "restored" / "db"), self.snap)
        self.assertTrue(state.startswith("error"), state)


class CrashDuringChunkPublish(_Env):
    chunks = "1"

    def _acked_chain(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        job = mock.Mock(kind="write")
        store.write(b"+acked")
        ack(job, None)
        store.write(b"+acked2")
        ack(job, None)
        self.assertEqual("wal", ack.last)
        return store, ack, self.live_bytes()

    def _crash(self, target, attr, after):
        real = getattr(target, attr)

        def boom(*a, **kw):
            out = after(real, *a, **kw)
            raise OSError("crash")
        return mock.patch.object(target, attr, boom)

    def _assert_survives(self, patcher):
        store, ack, acked = self._acked_chain()
        with patcher, self.assertRaises(OSError):
            dg.publish_chunked(self.root, store.snapshot(str(self.tmp)),
                               sequence=dg.next_sequence(self.root))
        self.assertEqual(acked, self.restored())
        store.write(b"+later")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual(self.live_bytes(), self.restored())

    def test_mid_chunk(self):
        def partial(real, chunks, digest, data, overwrite):
            tmp = cs.chunk_path(chunks, digest).with_name(".tmp-partial")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data[: len(data) // 2])
        self._assert_survives(self._crash(cs, "_write_chunk", partial))

    def test_after_chunks_before_manifest(self):
        self._assert_survives(self._crash(cs, "write_manifest", lambda real, *a, **kw: None))

    def test_after_manifest_before_commit(self):
        self._assert_survives(self._crash(dg, "_write_marker", lambda real, *a, **kw: None))

    def test_after_commit_the_new_generation_restores(self):
        store, ack, _ = self._acked_chain()
        self.assertEqual("ok", ack.snapshot_chunks())
        self.assertEqual(self.live_bytes(), self.restored())


class ChunkWriterOn(_Env):
    chunks = "1"

    def test_snapshot_uploads_only_changed_chunks_and_writes_chain_on_it(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        self.assertEqual("ok", ack.snapshot_chunks())
        first = json.loads(self.err.getvalue().strip().splitlines()[-1].split(" ", 1)[1])
        self.assertEqual("chunk", first["kind"])
        self.assertEqual(first["chunks_total"], first["chunks_uploaded"])
        store.write(b"+one")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("wal", ack.last)
        self.assertEqual("ok", ack.snapshot_chunks())
        line = json.loads(self.err.getvalue().strip().splitlines()[-1].split(" ", 1)[1])
        self.assertEqual(1, line["chunks_uploaded"])
        self.assertLess(line["bytes_uploaded"], 2 * MIB)
        self.assertIn("total_ms", line)
        self.assertEqual("unchanged", ack.rebase())
        ack(mock.Mock(kind="snap"), None)
        self.assertEqual("unchanged", ack.last)
        store.write(b"+two")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("wal", ack.last)
        self.assertEqual(self.live_bytes(), self.restored())
        self.assertFalse(os.path.exists(self.snap))

    def test_a_scheduled_full_upload_rewrites_every_chunk(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        ack.snapshot_chunks()
        persistence._last_full[self.root] -= persistence.CHUNK_FULL_EVERY_S + 1
        ack.snapshot_chunks()
        line = json.loads(self.err.getvalue().strip().splitlines()[-1].split(" ", 1)[1])
        self.assertEqual(line["chunks_total"], line["chunks_uploaded"])

    def test_prune_keeps_every_chunk_a_kept_manifest_names(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        for i in range(5):
            Path(self.live).write_bytes(_blob(4, 10 + i))
            ack.snapshot_chunks()
            store.write(b"+w%d" % i)
            ack(mock.Mock(kind="write"), None)
        named = set()
        for path in Path(self.root).glob("generation-*/" + cs.MANIFEST):
            named.update(cs.read_manifest(path)["chunks"])
        stored = {p.name for p in (Path(self.root) / cs.CHUNKS_DIR).rglob("*") if p.is_file()}
        self.assertEqual(named, stored)
        self.assertEqual(self.live_bytes(), self.restored())
        for seq, marker in dg._commit_paths(Path(self.root)):
            dg._validated(Path(self.root), seq, marker)

    def test_a_fenced_writer_publishes_nothing(self):
        store = _FakeStore(self.live)
        Path(self.snap + persistence.WRITER_SUFFIX).write_text("vinc-hub--0099\n")
        with mock.patch.dict(os.environ, {persistence.REVISION_ENV: "vinc-hub--0001"}):
            state = persistence.DurableAck(lambda: store, self.live).snapshot_chunks()
        self.assertTrue(state.startswith("fenced"), state)
        self.assertFalse(os.path.isdir(self.root))


class OldFormatsUnderEitherSetting(_Env):
    def _legacy_store(self):
        store = _FakeStore(self.live)
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "0"}):
            self.assertEqual("ok", persistence.save_snapshot(store, self.snap))
            ack = persistence.DurableAck(lambda: store, self.live)
            store.write(b"+a")
            ack(mock.Mock(kind="write"), None)
            store.write(b"+b")
            ack(mock.Mock(kind="write"), None)
        return self.live_bytes()

    def test_legacy_generations_and_snapshot_restore_with_the_knob_off_and_on(self):
        expected = self._legacy_store()
        for knob in ("0", "1"):
            with self.subTest(knob=knob), mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: knob}):
                self.assertEqual(expected, self.restored())

    def test_a_plain_snapshot_restores_with_the_knob_on_and_durable_off(self):
        store = _FakeStore(self.live)
        persistence.save_snapshot(store, self.snap)
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "1", persistence.DURABLE_ENV: ""}):
            self.assertEqual(Path(self.live).read_bytes(), self.restored())

    def test_chunk_generations_restore_after_the_knob_is_turned_off(self):
        store = _FakeStore(self.live)
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "1", persistence.DURABLE_ENV: ""}):
            state, _ = persistence.save_chunk_snapshot(store, self.live, self.snap)
            self.assertEqual("ok", state)
        Path(self.live).write_bytes(b"newer")
        with mock.patch.dict(os.environ, {persistence.DURABLE_ENV: ""}):
            self.assertEqual(_blob(4, 1), self.restored())


def _main_reader():
    import importlib.util
    source = (ROOT / "tests" / "fixtures" / "durable_generation_before_chunks.py").read_text(encoding="utf-8")
    spec = importlib.util.spec_from_loader("store._main_durable_generation", loader=None)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "store"
    exec(compile(source, "durable_generation_before_chunks.py", "exec"), module.__dict__)
    return module


class KnobTurnedOff(_Env):
    def _formats(self):
        out = {}
        for seq, marker in dg._commit_paths(Path(self.root)):
            out[seq] = json.loads(marker.read_text(encoding="utf-8"))
        return out

    def test_after_the_knob_goes_off_every_commit_newer_than_seen_reads_with_main(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "1"}):
            self.assertEqual("ok", ack.snapshot_chunks())
        self.assertEqual("ok", persistence.save_snapshot(store, self.snap))
        self.assertEqual(1, persistence._snapshot_seen(self.snap))
        self.assertEqual("rebase", ack.rebase())
        for i in range(3):
            store.write(b"+off%d" % i)
            ack(mock.Mock(kind="write"), None)
        seen = persistence._snapshot_seen(self.snap)
        records = self._formats()
        for seq, record in records.items():
            if seq <= seen:
                continue
            base = record if record["format"] != 2 else records[record["base_sequence"]]
            self.assertIn(record["format"], (1, 2))
            self.assertEqual(1, base["format"])
        target = self.tmp / "main" / "db"
        state = _main_reader().restore(self.root, target, newer_than=seen)
        self.assertTrue(state.startswith("restored:"), state)
        wal = Path(f"{target}.wal")
        restored = target.read_bytes() + (wal.read_bytes() if wal.exists() else b"")
        self.assertEqual(self.live_bytes(), restored)

    def test_an_ack_without_a_rebase_also_leaves_the_chunk_base(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "1"}):
            ack.snapshot_chunks()
        store.write(b"+off")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("full", ack.last)
        store.write(b"+off2")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("wal", ack.last)
        state = _main_reader().restore(self.root, self.tmp / "main" / "db")
        self.assertTrue(state.startswith("restored:"), state)


class KnobOffLayout(_Env):
    LEGACY = {"db", "db.generation-seen", "db.prev", "db.generations"}

    def _legacy_ack(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        store.write(b"+first")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("full", ack.last)
        return store, ack

    def test_an_ack_on_a_legacy_share_reads_no_commit(self):
        store, ack = self._legacy_ack()
        reads = []
        real = Path.read_text

        def counting(path, *args, **kwargs):
            if path.name.startswith("commit-"):
                reads.append(path.name)
            return real(path, *args, **kwargs)

        fresh = persistence.DurableAck(lambda: store, self.live)
        with mock.patch.object(Path, "read_text", counting):
            self.assertFalse(fresh._chunk_base_without_writer())
            self.assertFalse(ack._chunk_base_without_writer())
            ack(mock.Mock(kind="write"), None)
            unchanged = list(reads)
        self.assertEqual("unchanged", ack.last)
        self.assertEqual([], unchanged)

    def test_a_commit_read_error_on_a_legacy_share_does_not_force_a_full(self):
        store, ack = self._legacy_ack()
        fresh = persistence.DurableAck(lambda: store, self.live)
        with mock.patch.object(Path, "read_text", side_effect=OSError("transient")):
            self.assertFalse(fresh._chunk_base_without_writer())
        store.write(b"+second")
        ack(mock.Mock(kind="write"), None)
        self.assertEqual("wal", ack.last)

    def test_the_share_has_only_legacy_entries(self):
        store = _FakeStore(self.live)
        ack = persistence.DurableAck(lambda: store, self.live)
        for i in range(3):
            self.assertEqual("ok", persistence.save_snapshot(store, self.snap))
            self.assertIn(ack.rebase(), ("rebase", "skipped", "unchanged"))
            store.write(b"+w%d" % i)
            ack(mock.Mock(kind="write"), None)
        share = os.path.dirname(self.snap)
        tree = _tree(share)
        top = {p for p in tree if os.sep not in p}
        self.assertLessEqual(top, self.LEGACY)
        inner = {p.split(os.sep, 1)[1] for p in tree if p.startswith("db.generations" + os.sep)}
        allowed = (r"(commit-\d+\.json|generation-\d+|generation-\d+/db|generation-\d+/db\.wal)")
        import re
        self.assertTrue(inner and all(re.fullmatch(allowed, p) for p in inner), inner)
        self.assertFalse(any("chunk" in p or "manifest" in p for p in tree))

    def test_the_app_snapshot_takes_the_legacy_path_with_the_knob_off(self):
        from api.server import _take_snapshot
        app = mock.Mock()
        app.cfg = mock.Mock(data_dir=self.live)
        app.store = object()
        app._durable = mock.Mock()
        app._conversion_durable = None
        app._closing = mock.Mock()
        with mock.patch("api.server.save_snapshot", return_value="ok") as legacy:
            self.assertEqual("ok", _take_snapshot(app, False))
        legacy.assert_called_once()
        app._durable.begin_chunks.assert_not_called()
        with mock.patch.dict(os.environ, {persistence.CHUNKS_ENV: "1"}), \
                mock.patch("api.server.save_snapshot", return_value="ok") as legacy:
            app._durable.begin_chunks.return_value = "ok"
            self.assertEqual("ok", _take_snapshot(app, False))
            legacy.assert_not_called()
            self.assertEqual("ok", _take_snapshot(app, True))
            legacy.assert_called_once()


if __name__ == "__main__":
    unittest.main()
