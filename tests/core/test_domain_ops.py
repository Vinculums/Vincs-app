# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag   # noqa: E402
from api import query as q         # noqa: E402
from store import pkns            # noqa: E402
from store.embedded_backend import import_driver   # noqa: E402

_DRIVER, _ = import_driver()
A, B = "user:alice", "user:bob"


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DomainRenameE2E(unittest.TestCase):
    def setUp(self):
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config(
            {"data_dir": os.path.join(tempfile.mkdtemp(), "db")}))
        self.store.provision(dim=4)
        self.addCleanup(self.store.close)
        for owner, pre in ((A, "a"), (B, "b")):
            frag.merge_fragment({"owner": owner, "edges": [], "nodes": [
                {"id": f"concept:{pre}1", "type": "concept", "title": "C1", "domain": "physics"},
                {"id": f"concept:{pre}2", "type": "concept", "title": "C2", "domain": "physics"},
                {"id": f"episode:{pre}e", "type": "episode", "title": "E", "domain": "physics"},
            ]}, store=self.store)

    def _domains(self, owner):
        return {r["domain"]: r["total"]
                for r in q.domains(owner=owner, store=self.store).get("rows", [])}

    def test_rename_is_owner_scoped(self):
        out = q.rename_domain(owner=A, old="physics", new="astrophysics", store=self.store)
        self.assertTrue(out["executed"])
        self.assertEqual(out["moved"], 3)
        self.assertEqual(self._domains(A), {"astrophysics": 3})
        self.assertEqual(self._domains(B), {"physics": 3})

    def test_empty_new_unassigns_but_keeps_nodes(self):
        q.rename_domain(owner=A, old="physics", new="", store=self.store)
        doms = self._domains(A)
        self.assertEqual(set(doms), {"(none)"})
        self.assertEqual(doms["(none)"], 3)
        rows = self.store.run(
            "MATCH (c:Concept) WHERE c.owner_id = $o RETURN count(c) AS n", {"o": A})
        self.assertEqual(int(rows[0]["n"]), 2)

    def test_stamps_revision_for_sync(self):
        before = self.store.run(
            "MATCH (c:Concept) WHERE c.concept_id = $i RETURN c.rev AS rev",
            {"i": pkns.key(A, "concept:a1")})[0]["rev"]
        q.rename_domain(owner=A, old="physics", new="astro", store=self.store)
        row = self.store.run(
            "MATCH (c:Concept) WHERE c.concept_id = $i "
            "RETURN c.rev AS rev, c.updated_at AS ua, c.sync_seq AS seq",
            {"i": pkns.key(A, "concept:a1")})[0]
        self.assertGreater(int(row["rev"]), int(before or 0))
        self.assertTrue(row["ua"])
        self.assertGreater(int(row["seq"] or 0), 0)

    def test_global_domain_nodes_are_never_removed_or_renamed(self):
        names = lambda: {r["n"] for r in                       # noqa: E731
                         self.store.run("MATCH (d:Domain) RETURN d.name AS n")}
        before = names()
        q.rename_domain(owner=A, old="physics", new="astro", store=self.store)
        after = names()
        self.assertTrue(before <= after,
                        f"공유 좌표가 사라졌다: {sorted(before - after)}")
        self.assertEqual({"physics": 3}, self._domains(B))

    def test_noop_and_missing_domain_are_safe(self):
        same = q.rename_domain(owner=A, old="physics", new="physics", store=self.store)
        self.assertTrue(same["executed"])
        self.assertEqual(same["moved"], 0)
        missing = q.rename_domain(owner=A, old="nope", new="x", store=self.store)
        self.assertTrue(missing["executed"])
        self.assertEqual(missing["moved"], 0)
        self.assertEqual(self._domains(A), {"physics": 3})


if __name__ == "__main__":
    unittest.main()
