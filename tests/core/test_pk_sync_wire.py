# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _NAME = import_driver()

A_OWNER = "user:alice"
B_OWNER = "user:bob"


def _walk(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(k)
            yield from _walk(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _walk(v)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class SyncWireTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_EMBEDDING_MODEL": "local-en",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "a")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        self.a = self._store("a")
        self.b = self._store("b")

    def _store(self, tag):
        from store.config import load_config
        from store.backend import open_store
        os.environ["MEMORY_DATA_DIR"] = os.path.join(self._tmp, tag)
        cfg = load_config()
        st = open_store(cfg)
        st.provision(dim=cfg.embedding_dim)
        return st

    def tearDown(self):
        for st in (self.a, self.b):
            try:
                st.close()
            except Exception:      # noqa: BLE001 — 정리 실패가 테스트 결과를 가리지 않게
                pass
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _seed_a(self, owner=A_OWNER):
        from api import fragment as frag
        r = frag.merge_fragment({"owner": owner, "nodes": [
            {"id": "concept:relativity", "type": "concept", "title": "Relativity",
             "domain": "phys"},
            {"id": "concept:gravity", "type": "concept", "title": "Gravity",
             "domain": "phys"},
            {"id": "record:measured", "type": "record", "title": "Measured once",
             "domain": "phys"},
        ], "edges": [
            {"from": "concept:relativity", "to": "concept:gravity", "type": "relates_to"},
            {"from": "record:measured", "to": "concept:relativity", "type": "relates_to"},
        ]}, store=self.a)
        self.assertTrue(r["executed"], r)
        self.assertEqual(r["merged"]["nodes"]["created"], 3, r)
        return r

    def test_export_bundle_carries_no_separator(self):
        from api import sync
        self._seed_a()
        bundle = sync.export_delta(owner=A_OWNER, since=0, domains=["phys"],
                                   store=self.a)
        self.assertTrue(bundle["nodes"], bundle)
        leaked = [v for v in _walk(bundle) if pkns.SEP in v]
        self.assertEqual(leaked, [], f"물리 키가 와이어로 샜다: {leaked}")
        self.assertIn("concept:relativity", [n["id"] for n in bundle["nodes"]])

    def test_edge_tombstone_wire_columns_stay_logical(self):
        from api import query as q
        from api import sync
        self._seed_a()
        res = q.delete_edge("concept:relativity", "relates_to", "concept:gravity",
                            owner=A_OWNER, store=self.a)
        self.assertTrue(res["found"], res)
        bundle = sync.export_delta(owner=A_OWNER, since=0, domains=["phys"],
                                   store=self.a)
        ts = bundle["edge_tombstones"]
        self.assertEqual(len(ts), 1, bundle)
        self.assertEqual(ts[0]["src"], "concept:relativity")
        self.assertEqual(ts[0]["dst"], "concept:gravity")
        self.assertEqual([v for v in _walk(ts) if pkns.SEP in v], [])

    def test_delta_lands_under_the_receiver_own_key(self):
        from api import query as q
        from api import sync
        self._seed_a()
        bundle = sync.export_delta(owner=A_OWNER, since=0, domains=["phys"],
                                   store=self.a)
        out = sync.apply_delta(owner=B_OWNER, bundle=bundle, store=self.b)
        self.assertTrue(out["executed"], out)

        rows = self.b.run("MATCH (c:Concept) WHERE c.concept_id = $i "
                          "RETURN c.title AS t, c.owner_id AS o",
                          {"i": pkns.key(B_OWNER, "concept:relativity")})
        self.assertTrue(rows, "받은 노드가 B 의 키로 앉지 않았다")
        self.assertEqual(rows[0]["o"], B_OWNER)
        self.assertEqual(rows[0]["t"], "Relativity")
        if pkns.enabled():
            self.assertEqual(
                self.b.run("MATCH (c:Concept) WHERE c.concept_id = $i RETURN count(c) AS c",
                           {"i": pkns.key(A_OWNER, "concept:relativity")})[0]["c"], 0,
                "보낸 쪽의 물리 키가 받는 쪽에 그대로 앉았다")

        for store, owner in ((self.a, A_OWNER), (self.b, B_OWNER)):
            nb = q.neighbors("concept:relativity", owner=owner, store=store)
            self.assertTrue(nb["executed"], nb)
            self.assertIn("concept:gravity", {n["id"] for n in nb["neighbors"]},
                          f"{owner}: 이웃이 논리 id 로 안 나왔다")

    def test_two_owners_hold_the_same_slug_through_sync(self):
        from api import fragment as frag
        from api import sync
        self._seed_a()
        frag.merge_fragment({"owner": B_OWNER, "nodes": [
            {"id": "concept:relativity", "type": "concept", "title": "B 가 쓴 것",
             "domain": "phys"}]}, store=self.b)
        bundle = sync.export_delta(owner=A_OWNER, since=0, domains=["phys"],
                                   store=self.a)
        out = sync.apply_delta(owner=A_OWNER, bundle=bundle, store=self.b)
        self.assertTrue(out["executed"], out)
        rows = self.b.run("MATCH (c:Concept) WHERE c.title IS NOT NULL "
                          "RETURN c.concept_id AS id, c.owner_id AS o, c.title AS t")
        got = {(r["id"], r["o"]): r["t"] for r in rows}
        if pkns.enabled():
            self.assertEqual(got.get(("concept:relativity", A_OWNER)), "Relativity")
            self.assertEqual(got.get(("concept:relativity", B_OWNER)), "B 가 쓴 것",
                             "A 의 번들이 B 의 같은 슬러그를 덮었다")
        else:
            self.assertEqual(len([k for k in got if k[0] == "concept:relativity"]), 1)


if __name__ == "__main__":
    unittest.main()
