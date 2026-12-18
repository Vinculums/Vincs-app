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
from api import space_policy  # noqa: E402

_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass

PERSON = {"decided_by": "owner", "source": "owner in chat, 2026-11-19: \"only people decide\"",
          "statement": "Decisions are made by people."}


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DecisionPersonSource(unittest.TestCase):
    OWNER = "team:01a1e451-e392-75d1-ba43-aa3cfaab39f3"
    OTHER = "team:00000000-0000-7000-8000-000000000000"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag._REPO_CACHE.clear()
        space_policy._CACHE.clear()

    def tearDown(self):
        frag._REPO_CACHE.clear()
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _policy(self, value, owner=None):
        return self._ingest({"nodes": [{"id": space_policy.POLICY_ID, "type": "concept",
                                        "title": "Space policy",
                                        "props": {space_policy.DECISIONS_NEED_PERSON_SOURCE: value,
                                                  "source": "owner, 2026-11-19"}}]}, owner=owner)

    def _on(self, owner=None):
        res = self._policy(True, owner=owner)
        self.assertNotIn("partial", res)

    def _ingest(self, fragment, owner=None):
        return frag.merge_fragment({"owner": owner or self.OWNER, **fragment},
                                   store=self.store, read_back=True, authored=True)

    def _stored(self, res):
        return {n["id"]: n for n in res.get("stored") or []}

    def _props(self, nid, owner=None):
        rows = self.store.run("MATCH (n:Decision) WHERE n.decision_id = $id RETURN n.props AS p",
                              {"id": frag._key(owner or self.OWNER, nid)})
        if not rows:
            return None
        raw = rows[0].get("p")
        return json.loads(raw) if isinstance(raw, str) and raw else (raw or {})

    def _rev(self, nid):
        rows = self.store.run("MATCH (n:Decision) WHERE n.decision_id = $id RETURN n.rev AS r",
                              {"id": frag._key(self.OWNER, nid)})
        return int(rows[0]["r"])

    def _refusals(self, res):
        return [w for w in res.get("warnings") or [] if "requires a person as the source" in w]

    def test_setting_is_off_by_default(self):
        self.assertEqual(space_policy.read(self.store, self.OWNER),
                         {space_policy.DECISIONS_NEED_PERSON_SOURCE: False,
                          space_policy.AUTO_R2_SOURCE_NAMES_DOC: False,
                          space_policy.AUTO_R3_ADDENDUM_UNTIED: False})

    def test_off_stores_a_decision_without_a_person_source(self):
        res = self._ingest({"nodes": [{"id": "decision:agent-pick", "type": "decision",
                                       "title": "agent pick", "props": {"decided_by": "agent-maker"}}]})
        self.assertIn("decision:agent-pick", self._stored(res))
        self.assertEqual(self._refusals(res), [])
        self.assertNotIn("partial", res)

    def test_on_stores_a_decision_with_a_person_source(self):
        self._on()
        res = self._ingest({"nodes": [{"id": "decision:people", "type": "decision",
                                       "title": "people decide", "props": PERSON}]})
        self.assertIn("decision:people", self._stored(res))
        self.assertEqual(self._refusals(res), [])
        self.assertNotIn("partial", res)
        self.assertEqual(self._props("decision:people")["decided_by"], "owner")

    def test_on_skips_a_decision_without_one_and_stores_the_rest(self):
        self._on()
        res = self._ingest({
            "nodes": [{"id": "decision:unsourced", "type": "decision", "title": "unsourced",
                       "props": {"statement": "x"}},
                      {"id": "concept:topic", "type": "concept", "title": "topic"},
                      {"id": "record:note", "type": "record", "title": "note"}],
            "edges": [{"from": "decision:unsourced", "to": "concept:topic", "type": "about"}]})
        self.assertIs(res.get("partial"), True, res)
        refusals = self._refusals(res)
        self.assertEqual(len(refusals), 1, res)
        self.assertIn("decision:unsourced", refusals[0])
        self.assertIn("props.decided_by", refusals[0])
        self.assertIn("props.source", refusals[0])
        self.assertIsNone(self._props("decision:unsourced"))
        stored = self._stored(res)
        self.assertNotIn("decision:unsourced", stored)
        self.assertIn("concept:topic", stored)
        self.assertIn("record:note", stored)

    def test_on_names_only_what_is_missing(self):
        self._on()
        res = self._ingest({"nodes": [{"id": "decision:by-agent", "type": "decision", "title": "t",
                                       "props": {"decided_by": "agent-curator",
                                                 "source": "run 42"}}]})
        refusals = self._refusals(res)
        self.assertEqual(len(refusals), 1, res)
        self.assertIn("props.decided_by", refusals[0])
        self.assertNotIn("props.source", refusals[0])
        res = self._ingest({"nodes": [{"id": "decision:no-quote", "type": "decision", "title": "t",
                                       "props": {"decided_by": "Mina Park"}}]})
        refusals = self._refusals(res)
        self.assertEqual(len(refusals), 1, res)
        self.assertIn("props.source", refusals[0])
        self.assertNotIn("props.decided_by", refusals[0])

    def test_on_leaves_other_kinds_alone(self):
        self._on()
        res = self._ingest({
            "nodes": [{"id": "concept:c", "type": "concept", "title": "c"},
                      {"id": "record:r", "type": "record", "title": "r"},
                      {"id": "episode:e", "type": "episode", "title": "e", "date": "2026-11-19"},
                      {"id": "widget:w", "type": "widget", "title": "w"}],
            "edges": [{"from": "concept:c", "to": "record:r", "type": "relates_to"}]})
        self.assertEqual(self._refusals(res), [])
        self.assertEqual({"concept:c", "record:r", "episode:e", "widget:w"},
                         set(self._stored(res)) & {"concept:c", "record:r", "episode:e", "widget:w"})

    def test_on_checks_an_update_to_an_existing_decision(self):
        self._on()
        self._ingest({"nodes": [{"id": "decision:kept", "type": "decision", "title": "kept",
                                 "props": PERSON}]})
        res = self._ingest({"nodes": [{"id": "decision:kept", "type": "decision", "title": "kept",
                                       "props": {"statement": "rewritten by an agent"}}]})
        self.assertIs(res.get("partial"), True, res)
        self.assertEqual(len(self._refusals(res)), 1, res)
        self.assertEqual(self._props("decision:kept")["decided_by"], "owner")
        res = self._ingest({"nodes": [{"id": "decision:kept", "type": "decision",
                                       "expected_rev": self._rev("decision:kept"),
                                       "props_patch": {"decided_by": "agent-curator"}}]})
        self.assertEqual(len(self._refusals(res)), 1, res)
        self.assertEqual(self._props("decision:kept")["decided_by"], "owner")
        res = self._ingest({"nodes": [{"id": "decision:kept", "type": "decision",
                                       "expected_rev": self._rev("decision:kept"),
                                       "props_patch": {"why": "the owner said so"}}]})
        self.assertEqual(self._refusals(res), [], res)
        self.assertEqual(self._props("decision:kept")["why"], "the owner said so")

    def test_on_checks_a_title_change_to_a_decision_stored_without_a_source(self):
        self._ingest({"nodes": [{"id": "decision:legacy", "type": "decision", "title": "legacy"}]})
        self._on()
        res = self._ingest({"nodes": [{"id": "decision:legacy", "type": "decision",
                                       "title": "legacy renamed"}]})
        self.assertEqual(len(self._refusals(res)), 1, res)
        self.assertIs(res.get("partial"), True, res)

    def test_setting_belongs_to_one_space(self):
        self._on()
        res = self._ingest({"nodes": [{"id": "decision:elsewhere", "type": "decision",
                                       "title": "elsewhere"}]}, owner=self.OTHER)
        self.assertEqual(self._refusals(res), [])
        self.assertIsNotNone(self._props("decision:elsewhere", owner=self.OTHER))

    def test_turning_it_off_again_restores_the_default(self):
        self._on()
        self._policy(False)
        res = self._ingest({"nodes": [{"id": "decision:after", "type": "decision", "title": "after"}]})
        self.assertEqual(self._refusals(res), [])

    def test_only_a_true_boolean_turns_it_on(self):
        self._policy("yes")
        res = self._ingest({"nodes": [{"id": "decision:loose", "type": "decision", "title": "loose"}]})
        self.assertEqual(self._refusals(res), [])

    def test_policy_and_decision_in_one_fragment_follow_the_policy_before_it(self):
        res = self._ingest({"nodes": [
            {"id": space_policy.POLICY_ID, "type": "concept", "title": "Space policy",
             "props": {space_policy.DECISIONS_NEED_PERSON_SOURCE: True}},
            {"id": "decision:same-call", "type": "decision", "title": "same call"}]})
        self.assertEqual(self._refusals(res), [])
        res = self._ingest({"nodes": [{"id": "decision:next-call", "type": "decision",
                                       "title": "next call"}]})
        self.assertEqual(len(self._refusals(res)), 1, res)

    def test_replication_route_is_not_gated(self):
        self._on()
        res = frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "decision:replicated", "type": "decision", "title": "replicated"}]},
            store=self.store)
        self.assertEqual(self._refusals(res), [])
        self.assertIsNotNone(self._props("decision:replicated"))


if __name__ == "__main__":
    unittest.main()
