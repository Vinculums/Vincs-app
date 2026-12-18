# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.config import StoreConfig, load_config                # noqa: E402
from store.embedded_backend import _driver_kwargs, import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()


class DriverKwargs(unittest.TestCase):

    def test_threshold_is_passed_in_bytes(self):
        cfg = StoreConfig(checkpoint_threshold_mb=4)
        self.assertEqual(_driver_kwargs(cfg)["checkpoint_threshold"], 4 * 1024 * 1024)

    def test_zero_leaves_the_driver_default_alone(self):
        cfg = StoreConfig(checkpoint_threshold_mb=0)
        self.assertNotIn("checkpoint_threshold", _driver_kwargs(cfg),
                         "0 이면 인자를 넣지 않아야 한다 — 드라이버 기본값 유지")

    def test_default_config_lowers_the_threshold(self):
        self.assertGreater(StoreConfig.checkpoint_threshold_mb, 0)
        self.assertLess(StoreConfig.checkpoint_threshold_mb, 16,
                        "기본 임계값이 16MB 이상이면 사고 당시와 같은 손실 창이다")

    def test_env_override(self):
        old = os.environ.get("VINC_CHECKPOINT_THRESHOLD_MB")
        os.environ["VINC_CHECKPOINT_THRESHOLD_MB"] = "1"
        try:
            self.assertEqual(load_config().checkpoint_threshold_mb, 1)
        finally:
            if old is None:
                os.environ.pop("VINC_CHECKPOINT_THRESHOLD_MB", None)
            else:
                os.environ["VINC_CHECKPOINT_THRESHOLD_MB"] = old


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버 미설치")
class ThresholdBoundsTheWal(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
                     "MEMORY_EMBEDDING_MODEL": "local-en",
                     "VINC_CHECKPOINT_THRESHOLD_MB": "1"}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _wal_size(self, data_dir: str) -> int:
        wal = Path(data_dir + ".wal")
        return wal.stat().st_size if wal.exists() else 0

    def test_wal_stays_bounded_without_any_explicit_checkpoint(self):
        from store.backend import open_store
        cfg = load_config()
        self.assertEqual(cfg.checkpoint_threshold_mb, 1)
        store = open_store(cfg)
        store.provision(dim=cfg.embedding_dim)
        data_dir = cfg.data_dir

        peak = 0
        with store.session() as s:
            for i in range(4000):
                s.run("MERGE (c:Concept {concept_id:$id}) SET c.owner_id='u', "
                      "c.title=$t, c.domain='x'", id=f"n{i}", t="x" * 200)
                if i % 250 == 0:
                    peak = max(peak, self._wal_size(data_dir))
        peak = max(peak, self._wal_size(data_dir))
        store.close()

        self.assertGreater(peak, 0, "쓰기 뒤에는 WAL 이 있어야 한다 "
                                    "(없다면 이 엔진은 WAL 을 안 쓰고 이 사고도 불가능하다)")
        self.assertLess(peak, 4 * 1024 * 1024,
                        f"WAL 최고치가 {peak}B — 임계값 1MB 를 주고도 자유롭게 자랐다. "
                        f"그러면 자동 체크포인트가 안 돌고 있고 사고가 재현된다")
