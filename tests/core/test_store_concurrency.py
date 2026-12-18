# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import statistics
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api.auth import SessionAuth  # noqa: E402
from api.server import VincApp  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class StoreConcurrencyTests(unittest.TestCase):
    def setUp(self):
        from store.config import load_config
        from store.backend import open_store
        self._tmp = tempfile.mkdtemp()
        self._saved = {k: os.environ.get(k) for k in
                       ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ["MEMORY_STORE_BACKEND"] = "embedded"
        os.environ.pop("MEMORY_DATA_DIR", None)
        self.store = open_store(load_config({"data_dir": os.path.join(self._tmp, "store")}))
        self.assertIsNotNone(self.store, "임베디드 스토어 open 실패")
        self.store.provision(dim=4)
        self.app = VincApp(store=self.store, auth=SessionAuth("t"))

    def tearDown(self):
        try:
            self.app.close()
        except Exception:
            pass
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _seed_chunks(self, n=120):
        for i in range(n):
            self.store.run(
                "MERGE (c:Chunk {chunk_id:$i}) SET c.text=$t, c.owner_id='u', c.doc_id='d'",
                {"i": f"ch{i}", "t": f"본문 {i} alpha beta"})

    def test_reader_close_actually_closes_the_driver_connection(self):
        rv = self.store.reader_view()
        conn = rv._conn
        self.assertTrue(hasattr(conn, "close"), "드라이버가 close() 를 제공하지 않는다")
        rv.run("MATCH (c:Chunk) RETURN count(c) AS n")
        rv.close()
        with self.assertRaises(Exception):
            conn.execute("MATCH (c:Chunk) RETURN count(c)")

    def test_close_is_idempotent(self):
        rv = self.store.reader_view()
        rv.close()
        rv.close()

    def test_lazy_index_build_runs_on_the_job_worker(self):
        self._seed_chunks()
        self.store.drop_search_indexes()
        seen = {}
        orig = self.store.ensure_search_indexes

        def spy(*a, **kw):
            seen["thread"] = threading.current_thread().name
            return orig(*a, **kw)

        self.store.ensure_search_indexes = spy
        try:
            rv = self.app._reader()
            rv.ensure_search_indexes(dim=4)
            rv.close()
        finally:
            self.store.ensure_search_indexes = orig
        self.assertEqual(seen.get("thread"), "vinc-job-worker",
                         "읽기 경로가 워커 밖에서 DDL 을 실행했다 — R4 위반")

    def test_writer_survives_a_concurrent_lazy_index_build(self):
        self._seed_chunks()
        self.store.drop_search_indexes()
        res = {}
        started = threading.Event()

        def reader_side():
            v = self.app._reader()
            started.set()
            try:
                v.ensure_search_indexes(dim=4)
                res["reader"] = "ok"
            except Exception as exc:
                res["reader"] = f"{type(exc).__name__}: {exc}"
            v.close()

        def writer_side():
            try:
                if not started.wait(5):
                    res["writer"] = "reader 가 시작 신호를 안 줬다"
                    return
                time.sleep(0.02)
                self.app.jobs.run_sync("probe.write", lambda: (
                    self.store.run("MERGE (c:Concept {concept_id:'concept:probe'}) "
                                   "SET c.owner_id='u'"), {"ok": 1})[1], timeout=60)
                res["writer"] = "ok"
            except BaseException as exc:   # noqa: BLE001 — 진단 목적
                res["writer"] = f"{type(exc).__name__}: {exc}"

        ts = [threading.Thread(target=reader_side), threading.Thread(target=writer_side)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=90)
        self.assertEqual(res.get("reader"), "ok", f"리더 빌드 실패: {res.get('reader')}")
        self.assertEqual(res.get("writer"), "ok",
                         f"지연 빌드 중 쓰기가 깨졌다(회귀): {res.get('writer')}")

    def test_graph_algo_is_reachable_from_the_read_path(self):
        rv = self.app._reader()
        self.assertTrue(hasattr(rv, "graph_algo"),
                        "리더 뷰에 graph_algo 가 없다 — 진단이 상시 강등된다")
        seen = {}
        orig = self.store.graph_algo

        def spy(*a, **kw):
            seen["thread"] = threading.current_thread().name
            return [{"id": "concept:x", "value": 0}]

        self.store.graph_algo = spy
        try:
            rows = rv.graph_algo("weakly_connected_components")
        finally:
            self.store.graph_algo = orig
            rv.close()
        self.assertEqual(seen.get("thread"), "vinc-job-worker",
                         "graph_algo 가 워커 밖에서 DDL 을 실행했다 — R4 위반")
        self.assertEqual(rows, [{"id": "concept:x", "value": 0}],
                         "잡 결과 포장을 풀지 않아 행 대신 다른 게 나왔다")

    def test_algo_failure_still_names_the_real_reason(self):
        import api.query as q

        class _Down:
            def run(self, *a, **kw):
                raise RuntimeError("no reachable store")

        rows, note = q._run_algo(_Down(), "weakly_connected_components")
        self.assertIsNone(rows)
        self.assertIn("no reachable store", note or "",
                      f"실패 사유가 그대로 전달되지 않았다: {note!r}")

    def test_reads_stay_responsive_while_writes_run(self):
        self._seed_chunks(40)
        stop = threading.Event()

        def busy_writer():
            i = 0
            while not stop.is_set():
                try:
                    self.app.jobs.run_sync("probe.busy", lambda i=i: (
                        self.store.run("MERGE (c:Concept {concept_id:$i}) SET c.owner_id='u'",
                                       {"i": f"concept:b{i}"}), {"ok": 1})[1], timeout=30)
                except Exception:
                    return
                i += 1

        bt = threading.Thread(target=busy_writer, daemon=True)
        bt.start()
        time.sleep(0.2)
        lat = []
        try:
            for _ in range(25):
                t0 = time.perf_counter()
                r = self.app._reader()
                r.run("MATCH (c:Concept) RETURN count(c) AS n")
                r.close()
                lat.append((time.perf_counter() - t0) * 1000)
        finally:
            stop.set()
            bt.join(timeout=5)
        self.assertLess(statistics.median(lat), 200.0,
                        f"쓰기 중 조회가 막힌다 — P2 게이트 위반(중앙 {statistics.median(lat):.1f}ms)")

    def test_search_does_not_reload_the_extension(self):
        self._seed_chunks(20)
        self.app.jobs.run_sync("idx", lambda: self.store.ensure_search_indexes(dim=4),
                               timeout=60)
        loads = []
        orig = self.store._load_ext

        def spy(ext, **kw):
            loads.append((ext, kw.get("reader", False)))
            return orig(ext, **kw)

        self.store._load_ext = spy
        try:
            rv = self.app._reader()
            rv.fulltext_search("alpha", 3)
            rv.close()
        finally:
            self.store._load_ext = orig
        self.assertTrue(loads, "검색이 _load_ext 를 아예 안 불렀다 — 테스트가 낡았다")
        self.assertTrue(all(is_reader for _e, is_reader in loads),
                        "검색이 writer 로 LOAD 를 보냈다 — R4 위반")
        self.assertIn("fts", self.store._exts, "부팅 선로드가 캐시를 안 채웠다")

    def test_search_survives_a_busy_writer(self):
        self._seed_chunks(40)
        self.app.jobs.run_sync("idx", lambda: self.store.ensure_search_indexes(dim=4),
                               timeout=60)
        stop = threading.Event()

        def busy_writer():
            i = 0
            while not stop.is_set():
                try:
                    self.app.jobs.run_sync("probe.busy", lambda i=i: (
                        self.store.run("MERGE (c:Concept {concept_id:$i}) SET c.owner_id='u'",
                                       {"i": f"concept:b{i}"}), {"ok": 1})[1], timeout=30)
                except Exception:
                    return
                i += 1

        bt = threading.Thread(target=busy_writer, daemon=True)
        bt.start()
        time.sleep(0.2)
        fails = []
        try:
            for _ in range(40):
                r = self.app._reader()
                try:
                    r.fulltext_search("alpha", 3)
                except Exception as exc:
                    fails.append(f"{type(exc).__name__}: {exc}")
                finally:
                    r.close()
        finally:
            stop.set()
            bt.join(timeout=5)
        self.assertEqual(fails, [], f"쓰기 중 검색이 실패했다({len(fails)}/40)")

    def test_transaction_conflict_is_not_reported_as_missing_extension(self):
        class _Conn:
            def execute(self, *_a, **_k):
                raise RuntimeError(
                    "Cannot start a new write transaction in the system. "
                    "Only one write transaction at a time is allowed")

        saved_conn, saved_exts = self.store._conn, set(self.store._exts)
        self.store._conn, self.store._exts = _Conn(), set()
        try:
            with self.assertRaises(RuntimeError) as ctx:
                self.store._load_ext("vector")
        finally:
            self.store._conn, self.store._exts = saved_conn, saved_exts
        msg = str(ctx.exception)
        self.assertIn("transaction", msg.lower())
        self.assertNotIn("번들", msg, "트랜잭션 충돌을 확장 부재로 오진했다")


class ExtLoadDiagnosisTests(unittest.TestCase):

    _REAL = ("IO exception: Failed to load library: "
             "C:\\Users\\u/.lbdb/extension/0.18.0/win_amd64/vector/libvector.lbug_extension "
             "which is needed by extension: vector.\n"
             "Error: 지정된 모듈을 찾을 수 없습니다.\r\n.")

    @staticmethod
    def _undecodable(text: str) -> UnicodeDecodeError:
        raw = text.encode("cp949")
        bad = raw.index(b"\xc1") if b"\xc1" in raw else 0
        return UnicodeDecodeError("utf-8", raw, bad, bad + 1, "invalid start byte")

    def _backend(self, exc: BaseException):
        from store.embedded_backend import EmbeddedBackend

        class _Conn:
            def execute(self, *_a, **_k):
                raise exc

        class _Cfg:
            data_dir = None

        return EmbeddedBackend(None, _Conn(), "ladybug", _Cfg())

    @staticmethod
    def _korean_windows():
        from unittest import mock
        return mock.patch("store.embedded_backend._ANSI_FALLBACKS", ("cp949",))

    def test_decoder_recovers_the_original_message(self):
        from store.embedded_backend import _driver_error_text
        with self._korean_windows():
            got = _driver_error_text(self._undecodable(self._REAL))
            self.assertIn("Failed to load library", got)
            self.assertIn("지정된 모듈을 찾을 수 없습니다", got)
            try:
                try:
                    raise self._undecodable(self._REAL)
                except UnicodeDecodeError as inner:
                    raise RuntimeError("query failed") from inner
            except RuntimeError as outer:
                self.assertIn("지정된 모듈을 찾을 수 없습니다", _driver_error_text(outer))

    def test_undecodable_load_failure_names_the_real_cause(self):
        be = self._backend(self._undecodable(self._REAL))
        with self._korean_windows():
            with self.assertRaises(RuntimeError) as ctx:
                be._load_ext("vector")
        msg = str(ctx.exception)
        self.assertIn("Failed to load library", msg,
                      f"드라이버가 버린 원문을 되살리지 못했다: {msg!r}")
        self.assertIn("지정된 모듈을 찾을 수 없습니다", msg)
        self.assertNotIn("codec can't decode", msg,
                         "코덱 사고 문구가 사유 자리를 차지했다")
        self.assertNotIn("번들 필요", msg,
                         "의존 라이브러리 미해결을 번들 누락으로 오진했다")
        self.assertIn("확장 미가용", msg)

    def test_windows_load_failure_names_openssl_and_the_remedy(self):
        from unittest import mock
        be = self._backend(self._undecodable(self._REAL))
        with mock.patch("store.embedded_backend.os.name", "nt"):
            with self.assertRaises(RuntimeError) as ctx:
                be._load_ext("vector")
        msg = str(ctx.exception)
        self.assertIn("libssl-3-x64.dll", msg, f"빠진 의존을 이름으로 말하지 않았다: {msg!r}")
        self.assertIn("libcrypto-3-x64.dll", msg)
        self.assertIn("PATH", msg, "처방이 없다 — 사유만으로는 다음 사람이 또 헤맨다")

        with mock.patch("store.embedded_backend.os.name", "posix"):
            with self.assertRaises(RuntimeError) as ctx:
                be._load_ext("vector")
        posix_msg = str(ctx.exception)
        self.assertNotIn("libssl-3-x64.dll", posix_msg,
                         "Windows 전용 처방이 다른 플랫폼에 새어 나갔다")
        self.assertIn("Failed to load library", posix_msg, "사유 자체는 남아야 한다")

    def test_transaction_conflict_survives_an_undecodable_message(self):
        be = self._backend(self._undecodable(
            "Cannot start a new write transaction in the system. "
            "Only one write transaction at a time is allowed. 작업을 완료할 수 없습니다."))
        with self.assertRaises(RuntimeError) as ctx:
            be._load_ext("vector")
        msg = str(ctx.exception)
        self.assertIn("transaction", msg.lower())
        self.assertNotIn("번들", msg, "트랜잭션 충돌을 확장 부재로 오진했다")

    def test_bundled_path_failure_is_not_buried_by_the_name_fallback(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "libvector.lbug_extension").write_bytes(b"stub")
        calls = []

        def execute(_self, cypher, *_a, **_k):
            calls.append(cypher)
            if len(calls) == 1:
                raise self._undecodable(self._REAL)
            raise RuntimeError(
                "Binder exception: Extension: vector is an official extension "
                "and has not been installed.")

        old = os.environ.get("VINC_LBUG_EXT_DIR")
        os.environ["VINC_LBUG_EXT_DIR"] = str(d)
        try:
            be = self._backend(RuntimeError("unused"))
            type(be._conn).execute = execute
            with self.assertRaises(RuntimeError) as ctx:
                be._load_ext("vector")
        finally:
            if old is None:
                os.environ.pop("VINC_LBUG_EXT_DIR", None)
            else:
                os.environ["VINC_LBUG_EXT_DIR"] = old
        self.assertEqual(len(calls), 2, "이름 기반 폴백까지 가지 않았다 — 테스트가 낡았다")
        msg = str(ctx.exception)
        self.assertIn("Failed to load library", msg, f"번들 경로 사유가 묻혔다: {msg!r}")
        self.assertIn("has not been installed", msg, "이름 기반 사유도 함께 있어야 한다")
        self.assertNotIn("번들 필요", msg,
                         "번들이 있는데도(그 실패를 본문에 싣고도) 번들을 요구했다")

    def test_genuine_absence_still_asks_for_the_bundle(self):
        be = self._backend(RuntimeError(
            "Binder exception: The extension vector is neither an official extension, "
            "nor does the extension path: 'vector' exist."))
        with self.assertRaises(RuntimeError) as ctx:
            be._load_ext("vector")
        msg = str(ctx.exception)
        self.assertIn("확장 미가용", msg)
        self.assertIn("번들 필요", msg)


if __name__ == "__main__":
    unittest.main()
