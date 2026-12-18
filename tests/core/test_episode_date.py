# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import (import_driver,  # noqa: E402
                                    backfill_episode_time_fields)

_DRIVER, _NAME = import_driver()


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class EpisodeDateE2E(unittest.TestCase):

    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {
            "MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
        }.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _pk(self, nid: str) -> str:
        return pkns.key(self.OWNER, nid)

    def _row(self, eid: str) -> dict:
        rows = self.store.run(
            "MATCH (e:Episode) WHERE e.episode_id = $id "
            "RETURN e.date AS date, e.summary AS summary, e.props AS props, "
            "e.rev AS rev, e.updated_at AS updated_at, e.sync_seq AS sync_seq",
            {"id": self._pk(eid)})
        self.assertTrue(rows, f"{eid} 가 없다")
        return rows[0]

    def _ingest(self, node: dict) -> dict:
        return frag.merge_fragment({"owner": self.OWNER, "nodes": [node]},
                                   store=self.store)

    def _seed_legacy(self, eid: str, props: dict, **cols) -> None:
        sets = ["e.props = $props", "e.title = $title", "e.owner_id = $owner"]
        params = {"id": self._pk(eid), "props": json.dumps(props, ensure_ascii=False),
                  "title": eid, "owner": self.OWNER}
        for c, v in cols.items():
            sets.append(f"e.{c} = ${c}")
            params[c] = v
        self.store.run(
            f"MERGE (e:Episode {{episode_id: $id}}) SET {', '.join(sets)}", params)

    def test_props_의_date_가_열로_승격된다(self):
        self._ingest({"id": "episode:p1", "type": "episode", "title": "t",
                      "props": {"date": "2026-08-07", "note": "n"}})
        row = self._row("episode:p1")
        self.assertEqual(row["date"], "2026-08-07")
        self.assertEqual(json.loads(row["props"]), {"date": "2026-08-07", "note": "n"})

    def test_props_의_summary_도_열로_승격된다(self):
        self._ingest({"id": "episode:p2", "type": "episode", "title": "t",
                      "props": {"summary": "한 문단 요약"}})
        self.assertEqual(self._row("episode:p2")["summary"], "한 문단 요약")

    def test_top_level_이_props_보다_이긴다(self):
        self._ingest({"id": "episode:p3", "type": "episode", "title": "t",
                      "date": "2026-01-01", "summary": "top",
                      "props": {"date": "1999-12-31", "summary": "props"}})
        row = self._row("episode:p3")
        self.assertEqual(row["date"], "2026-01-01")
        self.assertEqual(row["summary"], "top")

    def test_날짜가_아닌_props_값은_승격하지_않는다(self):
        self._ingest({"id": "episode:p4", "type": "episode", "title": "t",
                      "props": {"date": {"y": 2026}, "summary": ["a"]}})
        row = self._row("episode:p4")
        self.assertFalse(row["date"], row["date"])
        self.assertFalse(row["summary"], row["summary"])

    def test_props_에_date_가_없으면_아무것도_지어내지_않는다(self):
        self._ingest({"id": "episode:p5", "type": "episode", "title": "t",
                      "props": {"note": "날짜 없음"}})
        self.assertFalse(self._row("episode:p5")["date"])

    def test_공백뿐인_props_date_는_승격하지_않는다(self):
        self._ingest({"id": "episode:p6", "type": "episode", "title": "t",
                      "props": {"date": "   "}})
        self.assertFalse(self._row("episode:p6")["date"])

    def test_승격된_date_는_recall_정렬에_실제로_실린다(self):
        from api import query as q
        for eid, d in (("episode:s-old", "2026-01-01"), ("episode:s-new", "2026-08-07")):
            self._ingest({"id": eid, "type": "episode", "title": eid,
                          "domain": "d", "props": {"date": d}})
        rows = q.recall(owner=self.OWNER, store=self.store, limit=10)["rows"]
        self.assertEqual([r["id"] for r in rows][:2],
                         ["episode:s-new", "episode:s-old"])
        self.assertEqual(rows[0]["date"], "2026-08-07")

    def test_백필이_props_만_가진_기존_행을_고친다(self):
        self._seed_legacy("episode:L1", {"date": "2026-08-07", "summary": "s"})
        self.assertEqual(backfill_episode_time_fields(self.store), 1)
        row = self._row("episode:L1")
        self.assertEqual(row["date"], "2026-08-07")
        self.assertEqual(row["summary"], "s")

    def test_백필은_멱등이다(self):
        self._seed_legacy("episode:L2", {"date": "2026-08-07"})
        self.assertEqual(backfill_episode_time_fields(self.store), 1)
        first = self._row("episode:L2")
        self.assertEqual(backfill_episode_time_fields(self.store), 0)
        self.assertEqual(self._row("episode:L2")["date"], first["date"])

    def test_백필이_이미_있는_날짜를_덮지_않는다(self):
        self._seed_legacy("episode:L3", {"date": "1999-01-01"}, date="2026-08-07")
        self.assertEqual(backfill_episode_time_fields(self.store), 0)
        self.assertEqual(self._row("episode:L3")["date"], "2026-08-07")

    def test_백필이_없는_날짜를_지어내지_않는다(self):
        self._seed_legacy("episode:L4", {"note": "날짜 없음"})
        self._seed_legacy("episode:L5", {"date": 20260807})
        self.assertEqual(backfill_episode_time_fields(self.store), 0)
        self.assertFalse(self._row("episode:L4")["date"])
        self.assertFalse(self._row("episode:L5")["date"])

    def test_깨진_props_JSON_이_백필을_죽이지_않는다(self):
        self.store.run("MERGE (e:Episode {episode_id: $id}) "
                       "SET e.props = '{not json', e.title = 't', "
                       "e.owner_id = $owner",
                       {"id": self._pk("episode:L6"), "owner": self.OWNER})
        self._seed_legacy("episode:L7", {"date": "2026-08-07"})
        self.assertEqual(backfill_episode_time_fields(self.store), 1)
        self.assertEqual(self._row("episode:L7")["date"], "2026-08-07")

    def test_백필이_동기화_스탬프를_건드리지_않는다(self):
        self._seed_legacy("episode:L8", {"date": "2026-08-07"},
                          rev=3, updated_at="2026-08-01T00:00:00.000Z", sync_seq=7)
        before = self._row("episode:L8")
        self.assertEqual(backfill_episode_time_fields(self.store), 1)
        after = self._row("episode:L8")
        self.assertEqual(after["date"], "2026-08-07")
        for col in ("rev", "updated_at", "sync_seq"):
            self.assertEqual(after[col], before[col], col)

    def test_구버전_스토어를_열면_마이그레이션이_백필을_돌린다(self):
        self.store.run("MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = '8'")
        self._seed_legacy("episode:L9", {"date": "2026-08-07"})
        res = self.store.migrate(dim=4)
        self.assertEqual(res["migrated_from"], 8)
        self.assertEqual(res["episode_time_backfilled"], 1)
        self.assertEqual(self._row("episode:L9")["date"], "2026-08-07")

    def test_최신_버전_스토어는_백필을_다시_돌리지_않는다(self):
        self._seed_legacy("episode:L10", {"date": "2026-08-07"})
        res = self.store.migrate(dim=4)
        self.assertEqual(res["episode_time_backfilled"], 0)
        self.assertFalse(self._row("episode:L10")["date"])


class FragmentSchemaContractTests(unittest.TestCase):

    def test_vinc_ingest_노드_스키마가_date_와_summary_를_선언한다(self):
        from vinc_mcp.tools import _FRAGMENT_SCHEMA
        props = _FRAGMENT_SCHEMA["properties"]["nodes"]["items"]["properties"]
        for key in ("date", "summary"):
            self.assertIn(key, props, key)
            self.assertTrue(props[key].get("description"), key)


if __name__ == "__main__":
    unittest.main()
