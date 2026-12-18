from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from api import fragment as frag
from api import query as q
from api.node_body import BODY_KEYS, REFERENCE_KEY_TAILS, pick_body

CASES = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "node_body_cases.json")
                   .read_text(encoding="utf-8"))


class NodeBodyRuleTests(unittest.TestCase):
    def test_named_keys_match_the_shared_fixture(self):
        self.assertEqual(list(BODY_KEYS), CASES["named_keys"])
        self.assertEqual(list(REFERENCE_KEY_TAILS), CASES["reference_key_tails"])

    def test_every_shared_case(self):
        for case in CASES["cases"]:
            with self.subTest(case["name"]):
                got = pick_body(case["props"], title=case["title"])
                self.assertEqual((got["text"], got["src"], got["key"]),
                                 (case["text"], case["src"], case["key"]))


class AttachedCardNoteTests(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:alpha-core", "type": "concept", "title": "alpha core",
             "domain": "eng", "one_liner": "The core of alpha."},
            {"id": "record:with-lesson", "type": "record", "title": "Lesson record",
             "props": {"sealed_sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822c",
                       "lesson": "Read the log before touching files."}},
            {"id": "record:only-hash", "type": "record",
             "title": "The hub store moved to the bigram index",
             "props": {"subject_path": "Vinc:api/query.py",
                       "encoder": "intfloat/multilingual-e5-base int8 onnx, batch 16"}},
        ], "edges": [
            {"from": "record:with-lesson", "to": "concept:alpha-core", "type": "relates_to",
             "evidence": "measured"},
            {"from": "record:only-hash", "to": "concept:alpha-core", "type": "relates_to",
             "evidence": "measured"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_attached_record_cards_carry_the_picked_body(self):
        ctx = q.node_context(owner=self.OWNER, node="concept:alpha-core", store=self.store)
        notes = {i["id"]: i["note"] for i in ctx["links"]["items"] if i["dir"] == "att"}
        self.assertEqual(notes, {
            "record:with-lesson": "Read the log before touching files.",
            "record:only-hash": "The hub store moved to the bigram index",
        })


if __name__ == "__main__":
    unittest.main()
