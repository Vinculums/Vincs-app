from __future__ import annotations

import errno
import os
import shutil
from pathlib import Path
from unittest import mock

import pytest

from api import backup
from store import durable_generation as dg
from store import embedded_backend as eb
from store import migrate
from store import persistence
from store import synced_copy
from store import topic_batch_manifest as tbm


def test_safe_copystat_and_copy_synced_tolerate_eperm_on_persistent_volume(tmp_path):
    src = tmp_path / "src.bin"
    dst = tmp_path / "dst.bin"
    src.write_bytes(b"hello-cifs")

    eperm = PermissionError(errno.EPERM, "Operation not permitted")
    with mock.patch.object(shutil, "copystat", side_effect=eperm):
        with mock.patch.object(synced_copy, "on_persistent_volume", return_value=True):
            assert eb.copy_synced(str(src), str(dst)) == str(dst)
        assert dst.read_bytes() == b"hello-cifs"

        with mock.patch.object(synced_copy, "on_persistent_volume", return_value=False):
            with pytest.raises(PermissionError):
                eb.copy_synced(str(src), str(tmp_path / "dst_local.bin"))

    eacces = PermissionError(errno.EACCES, "Permission denied")
    with mock.patch.object(shutil, "copystat", side_effect=eacces):
        with mock.patch.object(synced_copy, "on_persistent_volume", return_value=True):
            with pytest.raises(PermissionError):
                eb.copy_synced(str(src), str(tmp_path / "dst_eacces.bin"))


def test_topic_batch_manifest_publish_tolerates_chmod_eperm_on_persistent_volume(tmp_path):
    src = tmp_path / "manifest.jsonl"
    src.write_bytes(b'{"header":true}\n')
    expected = dg._digest(src)["sha256"]
    run_id = "11111111-1111-1111-1111-111111111111"
    eperm = PermissionError(errno.EPERM, "Operation not permitted")

    with mock.patch.object(tbm.os, "chmod", side_effect=eperm):
        with mock.patch.object(synced_copy, "on_persistent_volume", return_value=True):
            out = tbm.publish(tmp_path / "vol", run_id, str(src), expected)
            assert out.is_file() and out.read_bytes() == b'{"header":true}\n'

        with mock.patch.object(synced_copy, "on_persistent_volume", return_value=False):
            with pytest.raises(PermissionError):
                tbm.publish(tmp_path / "local", run_id, str(src), expected)


def test_restore_and_backup_paths_succeed_when_copy2_utime_chmod_fail_with_eperm(tmp_path):
    eperm = PermissionError(errno.EPERM, "Operation not permitted")
    snap_dir = tmp_path / "snap.dir"
    (snap_dir / "nested").mkdir(parents=True)
    (snap_dir / "nested" / "part.bin").write_bytes(b"dir-payload")
    live_dir = tmp_path / "live.dir"

    snap_file = tmp_path / "snap.db"
    snap_file.write_bytes(b"base-payload")
    Path(str(snap_file) + ".wal").write_bytes(b"wal-payload")
    live_file = tmp_path / "live.db"

    gen_root = tmp_path / "gens"
    gen_wal = tmp_path / "src.wal"
    gen_base = tmp_path / "src.base"
    gen_base.write_bytes(b"gen-base")
    gen_wal.write_bytes(b"gen-wal")
    dg.publish(gen_root, gen_base, sequence=1, wal=gen_wal)

    packs = tmp_path / "packs"
    packs.mkdir()
    (packs / "p.json").write_text("{}", encoding="utf-8")
    prof = tmp_path / "profile.yml"
    prof.write_text("k: v\n", encoding="utf-8")

    class _FakeStore:
        def snapshot(self, dest_dir):
            return os.path.join(dest_dir, "store")

    with mock.patch.object(shutil, "copy2", side_effect=eperm), \
            mock.patch.object(shutil, "copystat", side_effect=eperm), \
            mock.patch.object(os, "utime", side_effect=eperm), \
            mock.patch.object(os, "chmod", side_effect=eperm), \
            mock.patch.object(synced_copy, "on_persistent_volume", return_value=True):
        assert persistence.restore_if_missing(str(live_dir), str(snap_dir)) == "restored"
        assert (live_dir / "nested" / "part.bin").read_bytes() == b"dir-payload"

        assert persistence.restore_if_missing(str(live_file), str(snap_file)) == "restored"
        assert live_file.read_bytes() == b"base-payload"
        assert Path(str(live_file) + ".wal").read_bytes() == b"wal-payload"

        gen_live = tmp_path / "gen_live" / "db"
        assert dg.restore(gen_root, gen_live) == "restored:1"
        assert gen_live.read_bytes() == b"gen-base"

        bk_dir = tmp_path / "backup_out"
        bk = backup.make_backup(_FakeStore(), bk_dir, packs_dir=packs, profile_path=prof)
        assert (bk_dir / "packs" / "p.json").is_file()
        assert Path(bk["included"]["profile"]).read_text(encoding="utf-8") == "k: v\n"


def test_copy_tree_and_migrate_preserve_local_behavior_without_copy2(tmp_path):
    assert migrate is not None
    with pytest.raises(FileNotFoundError):
        synced_copy.copy_tree(tmp_path / "missing", tmp_path / "out")

    src = tmp_path / "tree"
    (src / "sub").mkdir(parents=True)
    (src / "empty").mkdir()
    (src / "sub" / "f.txt").write_text("abc", encoding="utf-8")
    dst = tmp_path / "copy"
    synced_copy.copy_tree(src, dst)
    assert (dst / "sub" / "f.txt").read_text(encoding="utf-8") == "abc"
    assert (dst / "empty").is_dir()
    with pytest.raises(FileExistsError):
        synced_copy.copy_tree(src, dst)
