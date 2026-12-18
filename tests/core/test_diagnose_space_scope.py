# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unittest

from api import query as q

MINE, THEIRS = "user:mine", "user:theirs"

_NODE = re.compile(r"MATCH \((\w):(\w+)\)")
_EDGE = re.compile(r"MATCH \(x:([\w:]+)\)-\[:(\w+)\]->\(y:([\w:]+)\)")


class _SpacesStore:

    def __init__(self, nodes, edges):
        self.nodes = nodes
        self.edges = edges

    def run(self, query, params=None):
        owner = (params or {}).get("o") or (params or {}).get("owner")
        m = _EDGE.search(query)
        if m:
            las, rel, lbs = m.group(1).split(":"), m.group(2), m.group(3).split(":")
            return [{"a": a, "b": b} for oa, a, r, ob, b in self.edges
                    if r == rel and self.nodes.get((oa, a)) in las
                    and self.nodes.get((ob, b)) in lbs
                    and (owner is None or (oa == owner and ob == owner))]
        m = _NODE.search(query)
        if m:
            label = m.group(2)
            rows = [{"id": i, "domain": ""} for (o, i), lbl in self.nodes.items()
                    if lbl == label and (owner is None or o == owner)]
            return rows
        return []

    def close(self):
        pass


def _store(mine_nodes, theirs_nodes, edges=()):
    nodes = {(MINE, i): "Concept" for i in mine_nodes}
    nodes.update({(THEIRS, i): "Concept" for i in theirs_nodes})
    return _SpacesStore(nodes, [(oa, a, "RELATED_TO", ob, b) for oa, a, ob, b in edges])


class SharedSlug(unittest.TestCase):
    def test_a_slug_in_two_spaces_is_my_orphan_once(self):
        st = _store({"concept:agent-steward"}, {"concept:agent-steward"})
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["orphans"], ["concept:agent-steward"])
        self.assertEqual(res["orphan_count"], 1)
        self.assertEqual(res["ambiguous"], [])

    def test_another_space_only_slug_never_enters(self):
        st = _store({"concept:mine"}, {"concept:theirs"})
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["orphans"], ["concept:mine"])

    def test_an_edge_across_spaces_is_not_projected(self):
        st = _store({"concept:a"}, {"concept:b"}, [(MINE, "concept:a", THEIRS, "concept:b")])
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["orphans"], ["concept:a"])

    def test_the_same_edge_in_both_spaces_counts_once(self):
        st = _store({"concept:a", "concept:b"}, {"concept:a", "concept:b"},
                    [(MINE, "concept:a", MINE, "concept:b"),
                     (THEIRS, "concept:a", THEIRS, "concept:b")])
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["component_count"], 1)
        self.assertEqual(res["components"][0]["size"], 2)
        self.assertEqual(res["orphans"], [])

    def test_a_clean_graph_carries_the_fields_anyway(self):
        st = _store({"concept:a", "concept:b"}, set(), [(MINE, "concept:a", MINE, "concept:b")])
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["ambiguous"], [])
        self.assertEqual(res["ambiguous_count"], 0)
        self.assertNotIn("ambiguous_note", res)


class TopicDescriptionsAreNotOrphans(unittest.TestCase):

    def _run_in_mode(self, flag: str):
        from unittest.mock import patch

        from api import docstore, fragment, topic_description
        from test_decision_type import _fresh_store, _restore

        with patch.dict("os.environ", {"VINC_PK_NAMESPACED": flag}):
            store, keep = _fresh_store()
            try:
                for owner, nodes, edges in (
                        (MINE, [{"id": "concept:a", "type": "concept", "title": "A",
                                 "domain": "project"},
                                {"id": "concept:b", "type": "concept", "title": "B",
                                 "domain": "project"},
                                {"id": "concept:lone", "type": "concept", "title": "Lone",
                                 "domain": "project"}],
                         [{"from": "concept:a", "to": "concept:b", "type": "relates_to"}]),
                        (THEIRS, [{"id": "concept:other", "type": "concept",
                                   "title": "Other", "domain": "other"}], [])):
                    res = fragment.merge_fragment(
                        {"owner": owner, "nodes": nodes, "edges": edges}, store=store)
                    self.assertFalse(res.get("warnings"), res)
                mine = topic_description.put(store, owner=MINE, node="domain:project",
                                             text="What this project covers.",
                                             expected_content_hash="")
                theirs = topic_description.put(store, owner=THEIRS, node="domain:other",
                                               text="Their topic.", expected_content_hash="")
                self.assertTrue(mine["executed"] and theirs["executed"], (mine, theirs))
                plain = docstore.put_doc(store, owner=MINE, text="A loose note.",
                                         title="Loose note", origin="notes/loose.md",
                                         topic="project", link=False)
                self.assertTrue(plain["executed"], plain)
                return (q.component_diagnosis(owner=MINE, store=store),
                        "concept:doc." + mine["doc_id"], "concept:doc." + plain["doc_id"])
            finally:
                store.close()
                _restore(keep)

    def _check(self, flag: str):
        res, described, plain = self._run_in_mode(flag)
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["topic_descriptions_excluded"], 1, res)
        self.assertNotIn(described, res["orphans"])
        self.assertFalse(any(described in c["members"] for c in res["components"]))
        self.assertEqual(res["orphans"], sorted(["concept:lone", plain]))
        self.assertEqual(res["component_count"], 3)
        self.assertEqual(res["ambiguous"], [])

    def test_left_out_with_owner_prefixed_keys(self):
        self._check("on")

    def test_left_out_without_owner_prefixed_keys(self):
        self._check("")

    def test_a_graph_without_descriptions_reports_zero(self):
        st = _store({"concept:a"}, set())
        res = q.component_diagnosis(owner=MINE, store=st)
        self.assertEqual(res["topic_descriptions_excluded"], 0)
        self.assertEqual(res["orphans"], ["concept:a"])


class Communities(unittest.TestCase):

    def test_a_shared_slug_does_not_inflate_a_community(self):
        st = _store({"concept:x", "concept:a", "concept:b"}, {"concept:x", "concept:y"},
                    [(MINE, "concept:a", MINE, "concept:b"),
                     (MINE, "concept:b", MINE, "concept:x"),
                     (THEIRS, "concept:x", THEIRS, "concept:y")])
        res = q.communities(owner=MINE, store=st)
        self.assertEqual(res["community_count"], 1)
        self.assertEqual(res["communities"][0]["members"],
                         ["concept:a", "concept:b", "concept:x"])
        self.assertEqual(res["ambiguous"], [])

    def test_context_answers_for_a_shared_slug_from_my_space(self):
        st = _store({"concept:x", "concept:a"}, {"concept:x", "concept:y"},
                    [(MINE, "concept:x", MINE, "concept:a"),
                     (THEIRS, "concept:x", THEIRS, "concept:y")])
        res = q.community_context(node="concept:x", owner=MINE, store=st)
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["size"], 2)
        ids = {m["id"] for m in res["members"]} | {r["id"] for r in res["representatives"]}
        self.assertNotIn("concept:y", ids)

    def test_both_answers_carry_the_same_quality(self):
        st = _store({"concept:a", "concept:b", "concept:c"}, set(),
                    [(MINE, "concept:a", MINE, "concept:b"),
                     (MINE, "concept:b", MINE, "concept:c")])
        listed = q.communities(owner=MINE, store=st)["communities"][0]["quality"]
        ctx = q.community_context(node="concept:a", owner=MINE, store=st)
        self.assertEqual(ctx["quality"], listed)
        self.assertTrue(listed["connected"])
        self.assertEqual(listed["internal_edges"], 2)
        self.assertNotIn("size", listed)

    def test_context_says_so_for_an_isolated_seed(self):
        st = _store({"concept:alone"}, set())
        res = q.community_context(node="concept:alone", owner=MINE, store=st)
        self.assertFalse(res["executed"])
        self.assertIn("isolated", res["note"])


class VersionsMoveTogether(unittest.TestCase):
    def test_the_backfill_version_reaches_the_target(self):
        from store import embedded_schema as es
        self.assertEqual(es.DOMAIN_HIERARCHY_VERSION, 19)
        self.assertLessEqual(es.DOMAIN_HIERARCHY_VERSION, es.SCHEMA_VERSION,
                             "계층 백필 버전이 목표 스키마보다 앞설 수 없다")


if __name__ == "__main__":
    unittest.main()
