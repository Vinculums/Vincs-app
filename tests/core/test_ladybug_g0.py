# -*- coding: utf-8 -*-
from __future__ import annotations

import hashlib
import os
import platform
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO))

from store import embedded_backend as eb  # noqa: E402

_NEED = ("vector", "fts", "algo")


class BundledExtPathTests(unittest.TestCase):

    def test_resolves_from_env_dir(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        f = d / "libvector.lbug_extension"
        f.write_bytes(b"stub")
        old = os.environ.get("VINC_LBUG_EXT_DIR")
        os.environ["VINC_LBUG_EXT_DIR"] = str(d)
        try:
            got = eb._bundled_ext_path("vector")
            self.assertIsNotNone(got)
            self.assertTrue(got.endswith("libvector.lbug_extension"))
            self.assertNotIn("\\", got)
        finally:
            if old is None:
                os.environ.pop("VINC_LBUG_EXT_DIR", None)
            else:
                os.environ["VINC_LBUG_EXT_DIR"] = old

    def test_none_when_absent(self):
        old = os.environ.get("VINC_LBUG_EXT_DIR")
        import tempfile
        os.environ["VINC_LBUG_EXT_DIR"] = tempfile.mkdtemp()
        try:
            self.assertIsNone(eb._bundled_ext_path("vector"))
        finally:
            if old is None:
                os.environ.pop("VINC_LBUG_EXT_DIR", None)
            else:
                os.environ["VINC_LBUG_EXT_DIR"] = old

    def test_meipass_is_mirrored_off_the_volatile_dir(self):
        import tempfile
        mei = Path(tempfile.mkdtemp()) / "_MEI99999"
        (mei / "lbug_extensions").mkdir(parents=True)
        src = mei / "lbug_extensions" / "libvector.lbug_extension"
        src.write_bytes(b"stub-payload")
        old_mei = getattr(sys, "_MEIPASS", None)
        old_env = os.environ.pop("VINC_LBUG_EXT_DIR", None)
        home = Path(tempfile.mkdtemp())
        sys._MEIPASS = str(mei)
        try:
            with unittest.mock.patch.object(Path, "home", staticmethod(lambda: home)):
                got = eb._bundled_ext_path("vector")
            self.assertIsNotNone(got)
            self.assertNotIn("_MEI99999", got)
            self.assertTrue(got.startswith(str(home).replace("\\", "/")))
            self.assertEqual(Path(got).read_bytes(), b"stub-payload")
            self.assertNotIn("\\", got)
        finally:
            if old_mei is None:
                del sys._MEIPASS
            else:
                sys._MEIPASS = old_mei
            if old_env is not None:
                os.environ["VINC_LBUG_EXT_DIR"] = old_env

    def test_wal_scan_flags_a_volatile_ext_path(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "db.wal").write_bytes(
            b"\xd9B\xb1>\x00\x00\x00\x00"
            b"C:/Users/u/AppData/Local/Temp/_MEI16322/lbug_extensions/libfts.lbug_extension"
            b"\xbd*\x0cQ\xdf")
        note = eb._volatile_wal_note(str(d / "db"))
        self.assertIn("_MEI16322", note)
        self.assertIn("libfts.lbug_extension", note)
        self.assertIn("유실 1건", note)

    def test_wal_scan_is_quiet_when_clean(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        self.assertEqual(eb._volatile_wal_note(str(d / "db")), "")
        (d / "db.wal").write_bytes(b"\x00\x01ordinary wal bytes\x00")
        self.assertEqual(eb._volatile_wal_note(str(d / "db")), "")

    def test_wal_scan_never_breaks_open(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "db.wal").write_bytes(b"\x00")
        with unittest.mock.patch("builtins.open", side_effect=PermissionError("locked")):
            self.assertEqual(eb._volatile_wal_note(str(d / "db")), "")

    def test_mirror_falls_back_to_source_when_copy_fails(self):
        import tempfile
        src = Path(tempfile.mkdtemp()) / "libfts.lbug_extension"
        src.write_bytes(b"stub")
        with unittest.mock.patch.object(eb, "_stable_ext_dir",
                                        side_effect=OSError("read-only home")):
            self.assertEqual(eb._mirror_to_stable(str(src), src.name), str(src))


class LadybugOfflineLoadTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        try:
            import ladybug  # noqa: F401
        except Exception:
            raise unittest.SkipTest("ladybug 미설치 — 개발 환경 확인")

    def test_offline_bundled_load(self):
        import ladybug, shutil
        home = Path.home()
        cache = home / ".lbdb"
        bundle = Path(tempfile.mkdtemp(prefix="g0bundle_"))
        try:
            sources = _seed_bundle(ladybug, cache, bundle)
        except EngineMismatch as e:
            self.fail(str(e))
        except BundleUnavailable as e:
            self.skipTest(f"핀과 같은 확장이 이 기기에 없다: {e}")

        moved = home / ".lbdb__g0test"
        if moved.exists():
            shutil.rmtree(moved)
        if cache.exists():
            shutil.move(str(cache), str(moved))
        old = os.environ.get("VINC_LBUG_EXT_DIR")
        os.environ["VINC_LBUG_EXT_DIR"] = str(bundle)
        try:
            db = ladybug.Database(os.path.join(tempfile.mkdtemp(), "g"))
            conn = ladybug.Connection(db)

            class _Cfg:
                data_dir = None

            be = eb.EmbeddedBackend(db, conn, "ladybug", _Cfg())
            for ext in ("vector", "fts"):
                try:
                    be._load_ext(ext)
                except Exception as e:
                    self.fail(f"{ext} 번들 로드 실패: 엔진 ladybug "
                              f"{getattr(ladybug, '__version__', '?')} · 출처 {sources[ext]} · {e}")
            conn.execute("CREATE NODE TABLE Chunk(id INT64, embedding FLOAT[3], text STRING, PRIMARY KEY(id))")
            conn.execute("CREATE (:Chunk {id:1, embedding:[0.1,0.2,0.3], text:'hello world'})")
            conn.execute("CALL CREATE_VECTOR_INDEX('Chunk','chunk_vec','embedding')")
            conn.execute("CALL CREATE_FTS_INDEX('Chunk','chunk_ft',['text'])")
        finally:
            if old is None:
                os.environ.pop("VINC_LBUG_EXT_DIR", None)
            else:
                os.environ["VINC_LBUG_EXT_DIR"] = old
            if cache.exists():
                shutil.rmtree(cache)
            if moved.exists():
                shutil.move(str(moved), str(cache))


class EngineMismatch(Exception):
    pass


class BundleUnavailable(Exception):
    pass


def _platform_tag() -> str:
    machine = platform.machine().lower()
    if sys.platform.startswith("linux") and machine in ("x86_64", "amd64"):
        return "linux_amd64"
    if sys.platform == "win32" and machine in ("x86_64", "amd64"):
        return "win_amd64"
    if sys.platform == "darwin" and machine in ("arm64", "aarch64"):
        return "osx_arm64"
    return ""


def _pinned_hashes(version: str, plat: str, repo: Path = _REPO) -> dict[str, str]:
    path = repo / "packaging" / f"lbug-ext-{version}.sha256"
    if not plat or not path.is_file():
        return {}
    prefix, suffix = f"{plat}-lib", ".lbug_extension"
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith(prefix) and parts[1].endswith(suffix):
            out[parts[1][len(prefix):-len(suffix)]] = parts[0]
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_bundle(ladybug, cache: Path, bundle: Path, *, plat: str | None = None,
                 repo: Path = _REPO) -> dict[str, str]:
    import shutil
    version = str(getattr(ladybug, "__version__", ""))
    plat = _platform_tag() if plat is None else plat
    pins = _pinned_hashes(version, plat, repo)
    pin_name = f"packaging/lbug-ext-{version}.sha256"
    sources: dict[str, str] = {}
    for e in _NEED:
        want = pins.get(e, "")
        if plat == "linux_amd64":
            src = repo / "packaging" / "lbug_extensions" / f"lib{e}.lbug_extension"
            got = _sha256(src) if src.is_file() else "파일 없음"
            if not want or got != want:
                raise EngineMismatch(
                    f"판 불일치: 엔진 ladybug {version} ({plat}) 의 핀 {pin_name} 에 "
                    f"{e} 해시가 {want or '없다'}, 리포 번들 {src} 는 {got}. 엔진 핀과 "
                    f"확장 핀·번들은 같은 판으로 함께 올린다.")
        else:
            if not want:
                raise BundleUnavailable(
                    f"엔진 ladybug {version} ({plat or sys.platform}) 의 핀({pin_name})이 없다")
            cands = sorted(cache.glob(f"extension/*/{plat}/{e}/lib{e}.lbug_extension"))
            src = next((c for c in cands if _sha256(c) == want), None)
            if src is None:
                raise BundleUnavailable(
                    f"{e}: 핀 해시 {want[:12]} 와 같은 캐시 파일이 없다(후보 {len(cands)}개)")
        shutil.copy(src, bundle / f"lib{e}.lbug_extension")
        sources[e] = f"{src} sha256={want[:12]}"
    return sources


class SeedBundleTests(unittest.TestCase):

    class _Lb:
        __version__ = "0.21.2"

    def _repo(self, payload: bytes, pin: bytes | None) -> Path:
        repo = Path(tempfile.mkdtemp(prefix="g0repo_"))
        (repo / "packaging" / "lbug_extensions").mkdir(parents=True)
        lines = []
        for e in _NEED:
            data = payload + e.encode()
            (repo / "packaging" / "lbug_extensions" / f"lib{e}.lbug_extension").write_bytes(data)
            digest = hashlib.sha256(pin + e.encode() if pin is not None else data).hexdigest()
            lines.append(f"{digest}  linux_amd64-lib{e}.lbug_extension")
        (repo / "packaging" / "lbug-ext-0.21.2.sha256").write_text("\n".join(lines) + "\n",
                                                                     encoding="utf-8")
        return repo

    def test_linux_copies_the_pinned_repo_bundle(self):
        repo = self._repo(b"pinned-", None)
        bundle = Path(tempfile.mkdtemp())
        got = _seed_bundle(self._Lb, Path(tempfile.mkdtemp()), bundle,
                           plat="linux_amd64", repo=repo)
        self.assertEqual(sorted(got), sorted(_NEED))
        self.assertEqual((bundle / "libvector.lbug_extension").read_bytes(), b"pinned-vector")

    def test_linux_names_a_version_mismatch_instead_of_loading(self):
        repo = self._repo(b"rebuilt-", b"pinned-")
        with self.assertRaises(EngineMismatch) as ctx:
            _seed_bundle(self._Lb, Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()),
                         plat="linux_amd64", repo=repo)
        msg = str(ctx.exception)
        self.assertIn("판 불일치", msg)
        self.assertIn("ladybug 0.21.2", msg)
        self.assertIn("lbug-ext-0.21.2.sha256", msg)

    def test_linux_without_a_pin_for_the_engine_is_a_mismatch(self):
        repo = self._repo(b"pinned-", None)

        class _Newer:
            __version__ = "0.21.3"

        with self.assertRaises(EngineMismatch):
            _seed_bundle(_Newer, Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()),
                         plat="linux_amd64", repo=repo)

    def test_elsewhere_takes_only_cache_files_with_the_pinned_hash(self):
        repo = Path(tempfile.mkdtemp(prefix="g0repo_"))
        (repo / "packaging").mkdir()
        cache = Path(tempfile.mkdtemp(prefix="g0cache_"))
        lines = []
        for e in _NEED:
            good = cache / "extension" / "0.21.0" / "win_amd64" / e / f"lib{e}.lbug_extension"
            good.parent.mkdir(parents=True)
            good.write_bytes(b"pinned-" + e.encode())
            lines.append(f"{_sha256(good)}  win_amd64-lib{e}.lbug_extension")
        stray = cache / "extension" / "0.21.2" / "win_amd64" / "vector" / "libvector.lbug_extension"
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"rebuilt-vector")
        (repo / "packaging" / "lbug-ext-0.21.2.sha256").write_text("\n".join(lines) + "\n",
                                                                     encoding="utf-8")
        bundle = Path(tempfile.mkdtemp())
        _seed_bundle(self._Lb, cache, bundle, plat="win_amd64", repo=repo)
        self.assertEqual((bundle / "libvector.lbug_extension").read_bytes(), b"pinned-vector")

    def test_elsewhere_without_a_matching_file_skips(self):
        repo = self._repo(b"pinned-", None)
        with self.assertRaises(BundleUnavailable):
            _seed_bundle(self._Lb, Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()),
                         plat="osx_arm64", repo=repo)


if __name__ == "__main__":
    unittest.main()
