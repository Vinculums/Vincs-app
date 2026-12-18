# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import activate as act  # noqa: E402

ROWS = [
    {"id": "2026-06-01-s1", "title": "Billing 정책 결정", "date": "2026-06-01",
     "owner": "user:weg1456", "summary": "토큰 마진 플랜 확정", "pinned": True,
     "tags": ["billing", "kr"], "score": 5.0},
    {"id": "2026-05-20-s2", "title": "Login 흐름", "date": "2026-05-20",
     "owner": "user:weg1456", "summary": "OAuth 도입", "pinned": False, "tags": []},
]


class PackJsonTests(unittest.TestCase):
    def test_json_shape(self):
        pack = act.build_context_pack(ROWS, owner="user:weg1456", query="billing",
                                      generated_at="2026-06-30T00:00:00")
        d = pack.to_json()
        self.assertEqual(d["kind"], "weg-9000-memory/context-pack")
        self.assertEqual(d["owner"], "user:weg1456")
        self.assertEqual(d["episode_count"], 2)
        self.assertEqual(d["episodes"][0]["title"], "Billing 정책 결정")

    def test_preference_signals_survive_lossless(self):
        rows = [{"id": "e1", "title": "T", "pinned": True, "tags": ["keep"],
                 "access_count": 7, "last_access": "2026-07-04T10:00"}]
        ep = act.build_context_pack(rows, owner="u").to_json()["episodes"][0]
        for k, v in {"pinned": True, "tags": ["keep"], "access_count": 7,
                     "last_access": "2026-07-04T10:00"}.items():
            self.assertEqual(ep[k], v)

    def test_default_export_omits_learner_section(self):
        import inspect
        self.assertIs(inspect.signature(act.activate).parameters["include_model"].default, False)


class PackMarkdownTests(unittest.TestCase):
    def test_markdown_has_title_pin_tags(self):
        md = act.build_context_pack(ROWS, owner="user:weg1456").to_markdown()
        self.assertIn("# Memory Context Pack — user:weg1456", md)
        self.assertIn("## Billing 정책 결정 📌", md)
        self.assertIn("tags: billing, kr", md)
        self.assertIn("토큰 마진 플랜 확정", md)
        self.assertNotIn("📌\n- date: 2026-05-20", md)

    def test_markdown_empty(self):
        md = act.build_context_pack([], owner="u1").to_markdown()
        self.assertIn("_(no episodes in scope)_", md)


class McpManifestTests(unittest.TestCase):
    def test_manifest_resource_uris(self):
        man = act.build_context_pack(ROWS, owner="user:weg1456").to_mcp_manifest()
        self.assertEqual(man["schemaVersion"], act.MCP_SCHEMA_VERSION)
        self.assertEqual(man["resources"][0]["uri"], "memory://user:weg1456/2026-06-01-s1")
        self.assertEqual(man["resources"][0]["mimeType"], "text/markdown")
        self.assertEqual(man["pack"]["uri"], "memory://user:weg1456/_pack")


class WriteTests(unittest.TestCase):
    def test_write_pack_creates_three_files(self):
        pack = act.build_context_pack(ROWS, owner="user:weg1456",
                                      generated_at="2026-06-30T00:00:00")
        with tempfile.TemporaryDirectory() as tmp:
            paths = act.write_pack(pack, tmp)
            for key in ("markdown", "json", "mcp"):
                self.assertTrue(Path(paths[key]).is_file())
            data = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
            self.assertEqual(data["episode_count"], 2)


class PackVocabularyTests(unittest.TestCase):

    def test_no_theme_means_no_theme_block(self):
        d = act.build_context_pack(ROWS, owner="u").to_json()
        self.assertNotIn("theme", d)

    def test_theme_block_carries_authored_vocabulary(self):
        vocab = [{"name": "해체주의", "kind": "node", "status": "authored"}]
        d = act.build_context_pack(ROWS, owner="u", theme_id="fashion",
                                   vocabulary=vocab).to_json()
        self.assertEqual(d["theme"]["theme_id"], "fashion")
        self.assertEqual([t["name"] for t in d["theme"]["vocabulary"]], ["해체주의"])

    def test_activate_filters_proposed_out_of_pack(self):
        from store.backend import open_store
        from store.config import load_config
        from api import type_vocab
        with tempfile.TemporaryDirectory() as tmp:
            st = open_store(load_config({"data_dir": str(Path(tmp) / "db")}))
            st.provision(dim=4)
            try:
                type_vocab._write(st, "u", [
                    {"id": "concept:space-policy", "type": "concept", "title": "Space policy",
                     "props": {"source": "owner", "deciders": ["owner"]}},
                ], [])
                type_vocab._write(st, "u", [
                    type_vocab.proposal_node("draft", "node", status=type_vocab.STATUS_PROPOSED,
                                             provenance="user", day="2026-12-01"),
                    {"id": "concept:type.deconstruct", "type": "concept", "title": "deconstruct",
                     "props": {"name": "deconstruct", "definition": "deconstruct", "scope": "theme",
                               "provenance": "user", "source": "test"}},
                    {"id": "decision:type-deconstruct", "type": "decision", "title": "Ratify type deconstruct",
                     "props": {"decided_by": "owner", "why": "test", "source": "owner, 2026-12-01",
                               "valid_from": "2026-12-01"}},
                ], [{"from": "decision:type-deconstruct", "to": "concept:type.deconstruct", "type": "about"}],
                                  origin="local_owner")
                res = act.activate(owner="u", theme_id="fashion", store=st)
            finally:
                st.close()
        vocab = res["pack"]["json"]["theme"]["vocabulary"]
        names = {t["name"] for t in vocab}
        self.assertEqual(names, {"deconstruct"})
        self.assertNotIn("draft", names)


class ActivateEntryTests(unittest.TestCase):
    def test_activate_without_db_returns_inline_pack(self):
        res = act.activate(owner="user:weg1456")
        self.assertEqual(res["owner"], "user:weg1456")
        self.assertFalse(res["executed"])
        self.assertEqual(res["episode_count"], 0)
        self.assertIn("markdown", res["pack"])
        self.assertIn("mcp", res["pack"])
        self.assertIn("json", res["pack"])
        self.assertNotIn("out", res)


if __name__ == "__main__":
    unittest.main()
