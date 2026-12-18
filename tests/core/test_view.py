# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import query as q            # noqa: E402
from api import fragment as frag      # noqa: E402


class _FakeStore:

    def __init__(self, responses: dict | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.responses = responses or {}

    def run(self, cypher: str, params: dict | None = None):
        self.calls.append((cypher, dict(params or {})))
        for key, rows in self.responses.items():
            if key in cypher:
                return rows
        return []

    def close(self):
        pass


class SubgraphPlanTests(unittest.TestCase):
    def test_seed_traversal_uses_shortest_reach_semantics(self):
        plan = q.subgraph_ids_plan("concept:fourier", depth=2)
        self.assertNotIn("*1..", plan.cypher)
        self.assertIn("* SHORTEST 1..2", plan.cypher)
        self.assertNotIn("TRAIL", plan.cypher)
        self.assertEqual(plan.params, {"seed": "concept:fourier"})

    def test_depth_clamped_1_to_4(self):
        self.assertIn(" 1..1]", q.subgraph_ids_plan("x", depth=0).cypher)
        self.assertIn(" 1..4]", q.subgraph_ids_plan("x", depth=9).cypher)

    def test_graph_without_db_returns_plan_only(self):
        res = q.graph(owner="user:t", seed="concept:x", store=None)
        if not res.get("executed"):
            self.assertEqual(res["nodes"], [])
            self.assertEqual(res["edges"], [])

    def test_graph_seed_prunes_ego_boundary(self):
        fake = _FakeStore({
            "DISTINCT m.concept_id": [{"id": "b"}],
            "RETURN c.concept_id AS id, c.title AS label": [
                {"id": "a", "label": "A", "domain": "math",
                 "rel": "RELATED_TO", "target": "b", "target_domain": "physics"},
                {"id": "b", "label": "B", "domain": "physics",
                 "rel": "RELATED_TO", "target": "z", "target_domain": "art"},
            ],
        })
        res = q.graph(owner="user:t", seed="a", depth=1, store=fake)
        self.assertTrue(res["executed"])
        ids = {n["id"] for n in res["nodes"]}
        self.assertEqual(ids, {"a", "b"})
        self.assertEqual(len(res["edges"]), 1)
        self.assertTrue(all("x" in n and "y" in n and "z" in n for n in res["nodes"]))

    def test_graph_seed_renders_bridge_glue(self):
        fake = _FakeStore({
            "DISTINCT m.concept_id": [{"id": "b"}],
            "RETURN c.concept_id AS id, c.title AS label": [
                {"id": "a", "label": "A", "domain": "math"},
                {"id": "b", "label": "B", "domain": "physics"},
            ],
            "MATCH (b:Bridge)-[r:CONNECTS]->(c:Concept)": [
                {"id": "bridge:x", "label": "X", "domain": "math", "domain2": "physics",
                 "kind": "bridge", "rel": "CONNECTS", "role": "math_input",
                 "target": "a", "target_domain": "math", "target_kind": "concept"},
                {"id": "bridge:x", "label": "X", "domain": "math", "domain2": "physics",
                 "kind": "bridge", "rel": "CONNECTS", "role": "physics_input",
                 "target": "b", "target_domain": "physics", "target_kind": "concept"},
            ],
        })
        res = q.graph(owner="user:t", seed="a", depth=2, store=fake)
        by_id = {n["id"]: n for n in res["nodes"]}
        self.assertIn("bridge:x", by_id)
        self.assertEqual(by_id["bridge:x"]["kind"], "bridge")
        self.assertEqual(by_id["bridge:x"].get("domain2"), "physics")
        arms = [e for e in res["edges"] if e["type"] == "CONNECTS"]
        self.assertEqual(len(arms), 2)
        self.assertEqual({e.get("role") for e in arms}, {"math_input", "physics_input"})
        self.assertEqual(by_id["a"]["degree"], 1)

    def test_entity_seed_uses_typed_traversal(self):
        fake = _FakeStore({
            "coalesce(m.entity_id": [{"id": "entity:e2"}],
            "OPTIONAL MATCH (e)-[r:TYPED]->(d:Entity)": [
                {"id": "entity:e1", "label": "E1", "domain": "", "kind": "entity",
                 "rel": "influences", "target": "entity:e2", "target_domain": "",
                 "target_label": "E2", "target_kind": "entity"},
            ],
        })
        res = q.graph(owner="user:t", seed="entity:e1", depth=2, store=fake)
        self.assertTrue(res["executed"])
        kinds = {n["id"]: n["kind"] for n in res["nodes"]}
        self.assertEqual(kinds, {"entity:e1": "entity", "entity:e2": "entity"})
        self.assertEqual(res["edges"][0]["type"], "influences")


class LayoutTests(unittest.TestCase):
    def _nodes(self):
        return [{"id": "a", "domain": "math", "degree": 2},
                {"id": "b", "domain": "math", "degree": 5},
                {"id": "c", "domain": "art", "degree": 0}]

    def test_deterministic(self):
        n1 = q.layout_positions(self._nodes(), [])
        n2 = q.layout_positions(self._nodes(), [])
        self.assertEqual([(n["x"], n["y"], n["z"]) for n in n1],
                         [(n["x"], n["y"], n["z"]) for n in n2])

    def test_domains_form_separate_clusters(self):
        nodes = q.layout_positions(self._nodes(), [])
        by_id = {n["id"]: n for n in nodes}
        math_center = (by_id["b"]["x"], by_id["b"]["y"])
        art_center = (by_id["c"]["x"], by_id["c"]["y"])
        self.assertNotEqual(math_center, art_center)


class ViewL0Tests(unittest.TestCase):
    def test_ties_plan_counts_cross_domain_pairs(self):
        plan = q.domain_ties_plan(owner="user:t")
        self.assertIn("a.domain <> b.domain", plan.cypher)
        self.assertIn("count(*)", plan.cypher)

    def test_bridge_ties_plan_scopes_owner_with_legacy_transition(self):
        plan = q.bridge_ties_plan(owner="user:t")
        self.assertIn("(b.owner_id = $owner OR b.owner_id = '')", plan.cypher)
        self.assertEqual(plan.params, {"owner": "user:t"})
        self.assertNotIn("$owner", q.bridge_ties_plan().cypher)

    def test_view_l0_combines_domains_and_ties(self):
        fake = _FakeStore({
            "count(*) AS episodes": [{"domain": "math", "episodes": 3}],
            "a.domain <> b.domain": [{"source": "math", "target": "art", "ties": 2}],
            "MATCH (b:Bridge)": [{"source": "math", "target": "physics", "ties": 5}],
        })
        res = q.view_l0(owner="user:t", store=fake)
        self.assertTrue(res["executed"])
        self.assertEqual(res["domains"][0]["domain"], "math")
        self.assertEqual(res["ties"],
                         [{"source": "math", "target": "physics", "ties": 5},
                          {"source": "math", "target": "art", "ties": 2}])


class FragmentMergeTests(unittest.TestCase):
    def test_merges_supported_nodes_and_edges(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [
                {"id": "concept:margiela", "type": "concept", "title": "Maison Margiela",
                 "domain": "fashion", "tags": ["deconstruction"], "props": {"note": "x"}},
                {"id": "concept:deconstruction", "type": "concept"},
                {"id": "record:r1", "type": "record", "title": "R1", "props": {"k": 1}},
            ],
            "edges": [
                {"from": "concept:margiela", "to": "concept:deconstruction", "type": "relates_to"},
                {"from": "concept:margiela", "to": "concept:deconstruction", "type": "inherits_from"},
                {"from": "record:r1", "to": "concept:margiela", "type": "relates_to"},
            ],
        }, store=fake)
        self.assertTrue(res["executed"])
        self.assertEqual(res["merged"]["nodes"]["created"], 3)
        self.assertEqual(res["merged"]["edges"]["created"], 3)
        self.assertEqual(res["warnings"], [])
        joined = "\n".join(c for c, _ in fake.calls)
        self.assertIn("MERGE (n:Concept {concept_id: $id})", joined)
        self.assertIn("MERGE (n:Record {record_id: $id})", joined)
        self.assertIn(":INHERITS_FROM", joined)
        self.assertIn(":ATTACHES_TO", joined)
        self.assertIn('"note": "x"', joined + str([p for _, p in fake.calls]))

    def test_open_types_route_to_entity_carrier(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "policy:p1", "type": "policy", "title": "P1"},
                      {"id": "policy:p2", "type": "policy", "title": "P2"}],
            "edges": [{"from": "policy:p1", "to": "policy:p2", "type": "blocks"}],
        }, store=fake)
        self.assertTrue(res["executed"])
        self.assertEqual(res["merged"]["nodes"]["created"], 2)
        self.assertEqual(res["merged"]["edges"]["created"], 1)
        self.assertEqual(res["warnings"], [])
        joined = "\n".join(c for c, _ in fake.calls)
        self.assertIn("MERGE (n:Entity {entity_id: $id})", joined)
        self.assertIn("MERGE (a)-[r:TYPED {type: $t}]->(b)", joined)

    def test_new_episode_without_title_is_left_blank_not_id(self):
        fake = _FakeStore()
        res = frag.merge_fragment({"nodes": [{"id": "episode:e1", "type": "episode"}]},
                                  store=fake)
        self.assertEqual(res["merged"]["nodes"]["created"], 1)
        self.assertFalse(res.get("partial"))
        self.assertTrue(any("no title" in w and "episode:e1" in w for w in res["warnings"]))
        merge_params = [p for c, p in fake.calls if c.startswith("MERGE (n:Episode")]
        self.assertTrue(merge_params)
        self.assertNotIn("title", merge_params[0], "title 이 조용히 id 가 되면 안 된다")

    def test_new_record_with_blank_title_is_left_empty_not_id(self):
        fake = _FakeStore()
        res = frag.merge_fragment(
            {"nodes": [{"id": "record:r1", "type": "record", "title": "   "}]}, store=fake)
        self.assertEqual(res["merged"]["nodes"]["created"], 1)
        self.assertTrue(any("title" in w and "record:r1" in w for w in res["warnings"]))
        merge_params = [p for c, p in fake.calls if c.startswith("MERGE (n:Record")]
        self.assertEqual(merge_params[0].get("title"), "")

    def test_new_concept_without_title_still_falls_back_to_id(self):
        fake = _FakeStore()
        res = frag.merge_fragment({"nodes": [{"id": "concept:c1", "type": "concept"}]},
                                  store=fake)
        self.assertEqual(res["warnings"], [])
        merge_params = [p for c, p in fake.calls if c.startswith("MERGE (n:Concept")]
        self.assertEqual(merge_params[0].get("title"), "concept:c1")

    def test_record_to_record_refusals_get_typed_disallowed_pair_code(self):
        for edge, needle in (
                ({"type": "prerequisite_of", "evidence": "x"}, "record→record"),
                ({"type": "relates_to"}, "between records expects")):
            fake = _FakeStore()
            res = frag.merge_fragment({
                "nodes": [{"id": "record:r1", "type": "record", "title": "R1"},
                          {"id": "record:r2", "type": "record", "title": "R2"}],
                "edges": [{"from": "record:r1", "to": "record:r2", **edge}],
            }, store=fake)
            self.assertEqual(res["merged"]["edges"]["created"], 0)
            [w] = res["warnings"]
            self.assertTrue(w.startswith(f"{frag._ERR_DISALLOWED_PAIR}:"), w)
            self.assertIn(needle, w)

    def test_connects_via_wrong_source_gets_typed_disallowed_pair_code(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "concept:b", "type": "concept", "title": "B"}],
            "edges": [{"from": "concept:a", "to": "concept:b", "type": "connects_via"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        [w] = res["warnings"]
        self.assertTrue(w.startswith(f"{frag._ERR_DISALLOWED_PAIR}:"), w)

    def test_entity_without_title_skips_with_warning(self):
        fake = _FakeStore()
        res = frag.merge_fragment({"nodes": [{"id": "x", "type": "policy"}]}, store=fake)
        self.assertEqual(res["merged"]["nodes"]["created"], 0)
        self.assertEqual(len(res["warnings"]), 1)
        self.assertTrue(res.get("partial"))

    def test_unsupported_pair_between_legacy_types_still_skips(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "episode:e1", "type": "episode", "title": "E"},
                      {"id": "record:r1", "type": "record", "title": "R"}],
            "edges": [{"from": "episode:e1", "to": "record:r1", "type": "blocks"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        self.assertEqual(len(res["warnings"]), 1)

    def test_edge_to_a_target_that_exists_in_the_store_resolves(self):
        fake = _FakeStore({"RETURN count(n) AS c": [{"c": 1}]})
        res = frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"}],
            "edges": [{"from": "concept:a", "to": "concept:exists-in-store",
                       "type": "relates_to"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 1)
        self.assertEqual(res["warnings"], [])

    def test_edge_to_a_target_that_is_nowhere_says_not_found(self):
        res = frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"}],
            "edges": [{"from": "concept:a", "to": "concept:nowhere",
                       "type": "relates_to"}],
        }, store=_FakeStore())
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        self.assertTrue(res.get("partial"))
        [w] = res["warnings"]
        self.assertIn("endpoint not found", w)
        self.assertIn("concept:nowhere", w, "어느 id 가 미해석인지 말해야 한다")
        self.assertNotIn("(id · type · title · domain)", w,
                         "걷어낸 '다시 선언하라' 처방이 되살아났다")
        self.assertNotIn("미지원", w, "미선언이 타입 불일치 문구로 뭉개졌다")

    def test_declared_but_skipped_endpoint_is_not_revived_from_the_store(self):
        fake = _FakeStore({"RETURN count(n) AS c": [{"c": 1}]})
        res = frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "theory:b", "type": "theory"}],
            "edges": [{"from": "concept:a", "to": "theory:b", "type": "relates_to"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        self.assertTrue(any("did not merge" in w for w in res["warnings"]),
                        res["warnings"])

    def test_declaring_the_target_still_works(self):
        res2 = frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "concept:exists-in-store", "type": "concept",
                       "title": "B", "domain": "d"}],
            "edges": [{"from": "concept:a", "to": "concept:exists-in-store",
                       "type": "relates_to"}],
        }, store=_FakeStore())
        self.assertEqual(res2["merged"]["edges"]["created"], 1)
        self.assertEqual(res2["warnings"], [])

    def test_declared_pair_mismatch_keeps_the_pair_message(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "episode:e1", "type": "episode", "title": "E"},
                      {"id": "record:r1", "type": "record", "title": "R"}],
            "edges": [{"from": "record:r1", "to": "episode:e1", "type": "relates_to"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        [w] = res["warnings"]
        self.assertIn("미지원", w)
        self.assertIn("record→episode", w)
        self.assertNotIn("not declared", w)
        self.assertTrue(w.startswith(f"{frag._ERR_DISALLOWED_PAIR}:"))

    def test_open_types_propose_without_themestore(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "policy:p1", "type": "policy", "title": "P1"},
                      {"id": "policy:p2", "type": "policy", "title": "P2"}],
            "edges": [{"from": "policy:p1", "to": "policy:p2", "type": "blocks"}],
        }, store=fake)
        self.assertEqual(res["proposed_types"],
                         [{"kind": "node", "name": "policy"},
                          {"kind": "edge", "name": "blocks"}])
        ent = [p for c, p in fake.calls if "MERGE (n:Entity" in c]
        self.assertTrue(ent and all(p.get("theme_id") == "" for p in ent))

    def test_no_proposed_types_field_without_open_types(self):
        fake = _FakeStore()
        res = frag.merge_fragment({"nodes": [{"id": "concept:a", "type": "concept"}]},
                                  store=fake)
        self.assertNotIn("proposed_types", res)

    def test_entity_sec3_skips_foreign_owned(self):
        fake = _FakeStore({"n.rev AS rev": [
            {"rev": 1, "type": "policy", "title": "P", "tags": [],
             "theme_id": "", "owner_id": "user:bob"}]})
        res = frag.merge_fragment({
            "nodes": [{"id": "policy:p1", "type": "policy", "title": "P"}],
            "owner": "user:alice"}, store=fake)
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 0})
        self.assertTrue(any("owned by another tenant" in w for w in res["warnings"]))

    def test_entity_rev_not_stamped_when_unchanged(self):
        cur = {"rev": 3, "type": "policy", "types": ["policy"], "title": "P1", "tags": [],
               "theme_id": "", "owner_id": ""}
        fake = _FakeStore({"n.rev AS rev": [cur]})
        frag.merge_fragment({"nodes": [{"id": "policy:p1", "type": "policy",
                                        "title": "P1"}]}, store=fake)
        merge_params = [p for c, p in fake.calls if c.startswith("MERGE (n:Entity")]
        self.assertTrue(merge_params)
        self.assertTrue(all("rev" not in p for p in merge_params))

    def test_about_edge_episode_to_concept(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "episode:e1", "type": "episode", "title": "E1"},
                      {"id": "concept:c1", "type": "concept", "title": "C1"}],
            "edges": [{"from": "episode:e1", "to": "concept:c1", "type": "about"}],
            "owner": "user:t",
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 1)
        about = [c for c, _ in fake.calls if "MERGE (a)-[r:ABOUT]->(b)" in c]
        self.assertEqual(len(about), 1)
        self.assertIn("a.owner_id = $owner", about[0])
        self.assertIn("b.owner_id = $owner", about[0])

    def test_about_wrong_pair_skips(self):
        fake = _FakeStore()
        res = frag.merge_fragment({
            "nodes": [{"id": "concept:c1", "type": "concept"},
                      {"id": "concept:c2", "type": "concept"}],
            "edges": [{"from": "concept:c1", "to": "concept:c2", "type": "about"}],
        }, store=fake)
        self.assertEqual(res["merged"]["edges"]["created"], 0)
        self.assertEqual(len(res["warnings"]), 1)
        self.assertTrue(res["warnings"][0].startswith(f"{frag._ERR_DISALLOWED_PAIR}:"))

    def test_connects_via_role_participates_in_merge(self):
        fake = _FakeStore()
        frag.merge_fragment({
            "nodes": [{"id": "bridge:b1", "type": "bridge", "title": "B"},
                      {"id": "concept:c1", "type": "concept", "title": "C"}],
            "edges": [{"from": "bridge:b1", "to": "concept:c1", "type": "connects_via",
                       "role": "math_input"}],
        }, store=fake)
        joined = "\n".join(c for c, _ in fake.calls)
        self.assertIn("MERGE (a)-[r:CONNECTS {role: $role}]->(b)", joined)
        fake2 = _FakeStore()
        frag.merge_fragment({
            "nodes": [{"id": "bridge:b1", "type": "bridge", "title": "B"},
                      {"id": "concept:c1", "type": "concept", "title": "C"}],
            "edges": [{"from": "bridge:b1", "to": "concept:c1", "type": "connects_via"}],
        }, store=fake2)
        self.assertIn("MERGE (a)-[r:CONNECTS]->(b)", "\n".join(c for c, _ in fake2.calls))

    def test_bridge_owner_stamped_and_edge_scoped(self):
        fake = _FakeStore()
        frag.merge_fragment({
            "nodes": [{"id": "bridge:b1", "type": "bridge", "title": "B"},
                      {"id": "concept:c1", "type": "concept", "title": "C"}],
            "edges": [{"from": "bridge:b1", "to": "concept:c1", "type": "connects_via"}],
            "owner": "user:t",
        }, store=fake)
        bridge_merge = [p for c, p in fake.calls if "MERGE (n:Bridge" in c]
        self.assertTrue(any(p.get("owner_id") == "user:t" for p in bridge_merge))
        cv = [c for c, _ in fake.calls if "MERGE (a)-[r:CONNECTS]->(b)" in c][0]
        self.assertIn("a.owner_id = $owner", cv)

    def test_bridge_sec3_skips_foreign_owned(self):
        fake = _FakeStore({"n.rev AS rev": [
            {"rev": 1, "title": "B", "status": "", "source_domain": "",
             "target_domain": "", "props": "", "owner_id": "user:bob"}]})
        res = frag.merge_fragment({
            "nodes": [{"id": "bridge:b1", "type": "bridge", "title": "B"}],
            "owner": "user:alice"}, store=fake)
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 0})
        self.assertTrue(any("owned by another tenant" in w for w in res["warnings"]))

    _STAMP = "SET n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq"

    def test_new_synced_edge_stamps_endpoints(self):
        fake = _FakeStore({
            "n.rev AS rev, n.title": [],
            "RETURN n.rev AS rev": [{"rev": 0}],
        })
        frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "concept:b", "type": "concept", "title": "B"}],
            "edges": [{"from": "concept:a", "to": "concept:b", "type": "relates_to"}],
        }, store=fake)
        stamps = [c for c, _ in fake.calls if c.startswith("MATCH (n:Concept)")
                  and self._STAMP in c]
        self.assertEqual(len(stamps), 2)
        self.assertTrue(any("_EdgeTombstone" in c and "DELETE" in c
                            for c, _ in fake.calls))

    def test_existing_edge_does_not_stamp(self):
        fake = _FakeStore({
            "n.rev AS rev, n.title": [],
            "-[:RELATED_TO]->": [{"c": 1}],
        })
        frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "concept:b", "type": "concept", "title": "B"}],
            "edges": [{"from": "concept:a", "to": "concept:b", "type": "relates_to"}],
        }, store=fake)
        self.assertFalse(any(self._STAMP in c for c, _ in fake.calls
                             if c.startswith("MATCH (n:")))

    def test_sync_apply_path_suppresses_edge_stamping(self):
        fake = _FakeStore({
            "n.rev AS rev, n.title": [],
            "RETURN n.rev AS rev": [{"rev": 0}],
        })
        frag.merge_fragment({
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A"},
                      {"id": "concept:b", "type": "concept", "title": "B"}],
            "edges": [{"from": "concept:a", "to": "concept:b", "type": "relates_to"}],
        }, store=fake, stamp_edges=False)
        self.assertFalse(any(self._STAMP in c for c, _ in fake.calls
                             if c.startswith("MATCH (n:")))


class DeleteEdgeTests(unittest.TestCase):

    def test_deletes_and_writes_tombstone(self):
        fake = _FakeStore({"MATCH (a:Concept)-[r:PREREQUISITE_OF]->(b:Concept)":
                           [{"c": 1}]})
        res = q.delete_edge("concept:a", "prerequisite_of", "concept:b",
                            owner="user:t", store=fake)
        self.assertTrue(res["executed"] and res["found"])
        self.assertEqual(res["deleted"]["edges"], 1)
        joined = "\n".join(c for c, _ in fake.calls)
        self.assertIn("-[r:PREREQUISITE_OF]->", joined)
        self.assertIn("a.owner_id = $owner", joined)
        self.assertIn("MERGE (t:_EdgeTombstone", joined)

    def test_related_to_deletes_both_directions(self):
        fake = _FakeStore({"RETURN count(r) AS c": [{"c": 1}]})
        res = q.delete_edge("concept:a", "relates_to", "concept:b", store=fake)
        self.assertEqual(res["deleted"]["edges"], 2)
        dels = [p for c, p in fake.calls if "DELETE r" in c]
        self.assertEqual({(p["s"], p["d"]) for p in dels},
                         {("concept:a", "concept:b"), ("concept:b", "concept:a")})

    def test_about_maps_episode_concept_labels(self):
        fake = _FakeStore({"RETURN count(r) AS c": [{"c": 1}]})
        q.delete_edge("episode:e1", "about", "concept:c1", store=fake)
        joined = "\n".join(c for c, _ in fake.calls)
        self.assertIn("MATCH (a:Episode)-[r:ABOUT]->(b:Concept)", joined)

    def test_unsupported_rel_refused_without_delete(self):
        fake = _FakeStore()
        res = q.delete_edge("bridge:b1", "connects_via", "concept:c1", store=fake)
        self.assertTrue(res["executed"])
        self.assertFalse(res["found"])
        self.assertIn("unsupported edge type", res["note"])
        self.assertFalse(any("DELETE" in c for c, _ in fake.calls))

    def test_missing_edge_found_false_no_tombstone(self):
        fake = _FakeStore({"RETURN count(r) AS c": [{"c": 0}]})
        res = q.delete_edge("concept:a", "derives_from", "concept:b", store=fake)
        self.assertTrue(res["executed"])
        self.assertFalse(res["found"])
        self.assertFalse(any("_EdgeTombstone" in c for c, _ in fake.calls))

    def test_no_store_degrades(self):
        res = frag.merge_fragment({"nodes": []}, store=None)
        self.assertFalse(res["executed"])

    _EXISTING = {"n.rev AS rev": [{"rev": 0, "title": "concept:a"}]}

    def test_matched_counted_on_existing_node(self):
        fake = _FakeStore(dict(self._EXISTING))
        res = frag.merge_fragment(
            {"nodes": [{"id": "concept:a", "type": "concept"}]}, store=fake)
        self.assertEqual(res["merged"]["nodes"], {"created": 0, "matched": 1})

    def test_reMERGE_without_owner_does_not_clobber_owner_id(self):
        fake = _FakeStore(dict(self._EXISTING))
        frag.merge_fragment({"nodes": [{"id": "concept:a", "type": "concept"}]}, store=fake)
        merge_params = [p for c, p in fake.calls
                        if c.startswith("MERGE") and "_SyncMeta" not in c]
        self.assertTrue(all("owner_id" not in p for p in merge_params))
        fake2 = _FakeStore({"n.rev AS rev": [{"rev": 0, "title": "concept:a",
                                              "owner_id": "user:t"}]})
        frag.merge_fragment({"nodes": [{"id": "concept:a", "type": "concept"}],
                             "owner": "user:t"}, store=fake2)
        merge_params2 = [p for c, p in fake2.calls
                         if c.startswith("MERGE") and "_SyncMeta" not in c]
        self.assertTrue(any(p.get("owner_id") == "user:t" for p in merge_params2))


if __name__ == "__main__":
    unittest.main()


class CouplingTests(unittest.TestCase):

    def test_direct_plan_matches_both_directions(self):
        plan = q.direct_coupling_plan(owner="u", a="math", b="physics")
        self.assertIn("x.domain = $a AND y.domain = $b", plan.cypher)
        self.assertIn("x.domain = $b AND y.domain = $a", plan.cypher)

    def test_bridge_plan_traverses_connects_both_arms(self):
        plan = q.bridge_coupling_plan(a="math", b="physics")
        self.assertIn("<-[:CONNECTS]-(br:Bridge)-[:CONNECTS]->", plan.cypher)

    def test_bridge_plan_scopes_owner(self):
        plan = q.bridge_coupling_plan(a="math", b="physics", owner="u")
        self.assertIn("x.owner_id = $owner", plan.cypher)
        self.assertIn("y.owner_id = $owner", plan.cypher)
        self.assertIn("(br.owner_id = $owner OR br.owner_id = '')", plan.cypher)
        self.assertNotIn("$owner", q.bridge_coupling_plan(a="math", b="physics").cypher)

    def test_coupling_merges_and_prefers_direct(self):
        fake = _FakeStore({
            "label(r) AS rel": [
                {"a_id": "c1", "a_title": "C1", "a_domain": "math",
                 "b_id": "p1", "b_title": "P1", "rel": "RELATED_TO"}],
            "br.bridge_id AS via": [
                {"a_id": "c1", "a_title": "C1", "b_id": "p1", "b_title": "P1",
                 "via": "br-x", "via_title": "X"},
                {"a_id": "c2", "a_title": "C2", "b_id": "p2", "b_title": "P2",
                 "via": "br-y", "via_title": "Y"}],
        })
        res = q.coupling(owner="u", a="math", b="physics", store=fake)
        self.assertTrue(res["executed"])
        kinds = {(p["a_id"], p["b_id"]): p["kind"] for p in res["pairs"]}
        self.assertEqual(kinds[("c1", "p1")], "direct")
        self.assertEqual(kinds[("c2", "p2")], "bridge")
        self.assertEqual(len(res["pairs"]), 2)


class PinnedHubTests(unittest.TestCase):
    def test_pinned_outranks_degree_inside_its_branch(self):
        import math
        nodes = [{"id": "a", "domain": "math", "degree": 9},
                 {"id": "p", "domain": "math", "degree": 1, "pinned": True}]
        out = {n["id"]: n for n in q.layout_positions(nodes, [])}
        rp = math.dist((0, 0, 0), (out["p"]["x"], out["p"]["y"], out["p"]["z"]))
        ra = math.dist((0, 0, 0), (out["a"]["x"], out["a"]["y"], out["a"]["z"]))
        self.assertLess(rp, ra)


class SuggestTiesTests(unittest.TestCase):

    def test_orphan_gets_tag_and_domain_candidates(self):
        fake = _FakeStore({
            "AS tags ORDER BY id": [
                {"id": "a", "title": "A", "domain": "math", "tags": ["fft", "waves"]},
                {"id": "b", "title": "B", "domain": "math", "tags": ["fft"]},
                {"id": "c", "title": "C", "domain": "art", "tags": ["waves"]},
                {"id": "d", "title": "D", "domain": "art", "tags": []},
                {"id": "e", "title": "E", "domain": "math", "tags": []},
            ],
            "RETURN c.concept_id AS id, c.title AS label": [
                {"id": "a", "target": None},
                {"id": "b", "target": "e"},
            ],
        })
        res = q.suggest_ties(owner="user:t", node="a", store=fake)
        self.assertTrue(res["executed"])
        self.assertEqual([s["id"] for s in res["suggestions"]], ["b", "c", "e"])
        b, c, e = res["suggestions"]
        self.assertEqual(b["shared_tags"], ["fft"])
        self.assertGreater(b["score"], c["score"])
        self.assertGreater(c["score"], e["score"])
        self.assertEqual(b["reason"], "shared_tags")
        self.assertEqual(e["reason"], "same_domain")
        self.assertEqual(e["shared_tags"], [])
        self.assertEqual(b["signals"]["domain"], 1.0)
        self.assertEqual(e["signals"]["tags"], 0.0)
        self.assertIn("common neighbors", res["formula"])

    def test_already_linked_excluded(self):
        fake = _FakeStore({
            "AS tags ORDER BY id": [
                {"id": "a", "title": "A", "domain": "math", "tags": ["x"]},
                {"id": "b", "title": "B", "domain": "math", "tags": ["x"]},
            ],
            "RETURN c.concept_id AS id, c.title AS label": [
                {"id": "b", "target": "a"},
            ],
        })
        res = q.suggest_ties(owner="user:t", node="a", store=fake)
        self.assertEqual(res["suggestions"], [])

    def test_unknown_node_is_empty_not_error(self):
        fake = _FakeStore({"AS tags ORDER BY id": []})
        res = q.suggest_ties(owner="user:t", node="ghost", store=fake)
        self.assertTrue(res["executed"])
        self.assertEqual(res["suggestions"], [])

    def test_bridge_mediated_neighbor_excluded(self):
        fake = _FakeStore({
            "AS tags ORDER BY id": [
                {"id": "a", "title": "A", "domain": "math", "tags": ["x"]},
                {"id": "b", "title": "B", "domain": "math", "tags": ["x"]},
            ],
            "DISTINCT y.concept_id AS id": [{"id": "b"}],
        })
        res = q.suggest_ties(owner="user:t", node="a", store=fake)
        self.assertEqual(res["suggestions"], [])


class LayoutPresetTests(unittest.TestCase):

    def _graph(self):
        nodes = [{"id": "hub", "domain": "math", "degree": 3},
                 {"id": "a", "domain": "math", "degree": 2},
                 {"id": "b", "domain": "phys", "degree": 2},
                 {"id": "lone", "domain": "math", "degree": 0}]
        edges = [{"source": "hub", "target": "a", "type": "PREREQUISITE_OF"},
                 {"source": "a", "target": "b", "type": "RELATED_TO"},
                 {"source": "hub", "target": "b", "type": "RELATED_TO"}]
        return nodes, edges

    def _run(self, layout):
        import copy
        nodes, edges = self._graph()
        return {n["id"]: n for n in
                q.layout_positions(copy.deepcopy(nodes), edges, layout)}

    def test_only_two_presets(self):
        self.assertEqual(tuple(q.LAYOUTS), ("hub", "rank"))

    def test_all_presets_deterministic(self):
        for layout in q.LAYOUTS:
            p1, p2 = self._run(layout), self._run(layout)
            self.assertEqual([(p1[k]["x"], p1[k]["y"], p1[k]["z"]) for k in sorted(p1)],
                             [(p2[k]["x"], p2[k]["y"], p2[k]["z"]) for k in sorted(p2)],
                             layout)

    def test_retired_names_fold_to_hub(self):
        want = [(n["x"], n["y"], n["z"]) for n in self._run("hub").values()]
        for old in ("radial", "circle", "tree", "organic", "dendro", "shell", "??"):
            self.assertEqual([(n["x"], n["y"], n["z"]) for n in self._run(old).values()],
                             want, old)

    def test_hub_keeps_centrality_inside_each_branch(self):
        import math
        pos = self._run("hub")
        r = {k: math.dist((0, 0, 0), (v["x"], v["y"], v["z"])) for k, v in pos.items()}
        self.assertLess(r["hub"], r["a"])
        self.assertLess(r["a"], r["lone"])

    def test_hub_separates_domains_into_directions(self):
        import math
        pos = self._run("hub")
        def unit(n):
            v = (n["x"], n["y"], n["z"])
            L = math.dist((0, 0, 0), v) or 1.0
            return [t / L for t in v]
        same = sum(x * y for x, y in zip(unit(pos["hub"]), unit(pos["a"])))
        cross = sum(x * y for x, y in zip(unit(pos["hub"]), unit(pos["b"])))
        self.assertGreater(same, cross)

    def test_hub_reads_domain_as_a_path(self):
        import copy, math
        nodes = [{"id": f"{d}{i}", "domain": d, "degree": 1}
                 for d in ("vinc/a", "vinc/b") for i in range(3)]
        out = {n["id"]: n for n in q.layout_positions(copy.deepcopy(nodes), [], "hub")}
        def unit(n):
            v = (n["x"], n["y"], n["z"])
            L = math.dist((0, 0, 0), v) or 1.0
            return [t / L for t in v]
        within = sum(x * y for x, y in zip(unit(out["vinc/a0"]), unit(out["vinc/a1"])))
        across = sum(x * y for x, y in zip(unit(out["vinc/a0"]), unit(out["vinc/b0"])))
        self.assertGreater(within, across)

    def test_a_new_node_leaves_the_other_branches_where_they_were(self):
        import copy
        nodes = [{"id": f"n{i}", "domain": f"vinc/d{i % 7}", "degree": i % 4}
                 for i in range(140)]
        before = {n["id"]: (n["x"], n["y"], n["z"])
                  for n in q.layout_positions(copy.deepcopy(nodes), [], "hub")}
        grown = nodes + [{"id": f"new{i}", "domain": "vinc/d0", "degree": 1}
                         for i in range(20)]
        after = {n["id"]: (n["x"], n["y"], n["z"])
                 for n in q.layout_positions(copy.deepcopy(grown), [], "hub")}
        moved = [k for k, v in before.items() if after[k] != v]
        self.assertTrue(all(k.startswith("n") and int(k[1:]) % 7 == 0 for k in moved),
                        f"다른 가지가 움직였다: {sorted(moved)[:10]}")

    def test_planar_coords_are_separate_and_never_collide(self):
        import copy
        nodes = [{"id": f"n{i}", "domain": f"vinc/d{i % 7}", "degree": i % 4}
                 for i in range(140)]
        out = q.layout_positions(copy.deepcopy(nodes), [], "hub")
        planar = {(n["x2"], n["y2"]) for n in out}
        self.assertEqual(len(planar), len(out))
        self.assertTrue(all("x2" in n and "y2" in n for n in out))

    def test_planar_dedupe_survives_exact_collision(self):
        import copy
        nodes = [{"id": f"n{i}", "domain": "vinc/one", "degree": 1} for i in range(40)]
        out = q.layout_positions(copy.deepcopy(nodes), [], "hub")
        self.assertEqual(len({(n["x2"], n["y2"]) for n in out}), 40)

    def test_rank_orders_by_direction(self):
        pos = self._run("rank")
        self.assertLess(pos["hub"]["x"], pos["a"]["x"])
        self.assertTrue(all(v["x2"] == v["x"] and v["y2"] == v["y"]
                            for v in pos.values()))

    def test_rank_slabs_domains_on_z_only(self):
        pos = self._run("rank")
        self.assertNotEqual(pos["b"]["z"], pos["a"]["z"])
        self.assertEqual(pos["a"]["z"], pos["hub"]["z"])
        self.assertEqual(pos["b"]["x2"], pos["b"]["x"])

    def test_rank_single_domain_stays_flat(self):
        import copy
        nodes = [{"id": i, "domain": "d", "degree": 1} for i in ("a", "b", "c")]
        out = q.layout_positions(copy.deepcopy(nodes), [], "rank")
        self.assertTrue(all(n["z"] == 0.0 for n in out))

    def test_rank_puts_most_connected_on_top(self):
        import copy
        nodes = [{"id": "big", "domain": "d", "degree": 9},
                 {"id": "mid", "domain": "d", "degree": 4},
                 {"id": "small", "domain": "d", "degree": 1}]
        pos = {n["id"]: n for n in q.layout_positions(copy.deepcopy(nodes), [], "rank")}
        self.assertGreater(pos["big"]["y"], pos["mid"]["y"])
        self.assertGreater(pos["mid"]["y"], pos["small"]["y"])

    def test_rank_reverses_derives_from(self):
        import copy
        nodes = [{"id": "orig", "domain": "d", "degree": 1},
                 {"id": "derived", "domain": "d", "degree": 1}]
        edges = [{"source": "derived", "target": "orig", "type": "DERIVES_FROM"}]
        pos = {n["id"]: n for n in q.layout_positions(copy.deepcopy(nodes), edges, "rank")}
        self.assertLess(pos["orig"]["x"], pos["derived"]["x"])


def _dogfood_graph():
    doms = ("design", "engineering", "infra", "governance",
            "security", "product", "ai")
    nodes: list[dict] = []
    edges: list[dict] = []
    for d in doms:
        ids = [f"concept:{d}-{i}" for i in range(8)]
        nodes += [{"id": i, "domain": f"vinc/{d}", "kind": "concept", "degree": 0}
                  for i in ids]
        edges += [{"source": ids[0], "target": t, "type": "RELATED_TO"}
                  for t in ids[1:4]]
        edges.append({"source": ids[4], "target": ids[5], "type": "RELATED_TO"})
    for k, (a, b) in enumerate(zip(doms, doms[1:] + doms[:1])):
        bid = f"bridge:b{k}"
        nodes.append({"id": bid, "domain": "", "kind": "bridge", "degree": 0})
        edges += [{"source": bid, "target": f"concept:{a}-0", "type": "CONNECTS"},
                  {"source": bid, "target": f"concept:{b}-1", "type": "CONNECTS"}]
    for k in range(2):
        bid = f"bridge:same{k}"
        nodes.append({"id": bid, "domain": "", "kind": "bridge", "degree": 0})
        edges += [{"source": bid, "target": "concept:design-2", "type": "CONNECTS"},
                  {"source": bid, "target": "concept:security-2", "type": "CONNECTS"}]
    nodes.append({"id": "bridge:orphan", "domain": "", "kind": "bridge", "degree": 0})
    nodes += [{"id": f"concept:quiet-{i}", "domain": "vinc/quiet",
               "kind": "concept", "degree": 0} for i in range(6)]
    deg: dict[str, int] = {}
    for e in edges:
        deg[e["source"]] = deg.get(e["source"], 0) + 1
        deg[e["target"]] = deg.get(e["target"], 0) + 1
    for n in nodes:
        n["degree"] = deg.get(n["id"], 0)
    return nodes, edges


class BridgeDomainTests(unittest.TestCase):

    def _derived(self, ends):
        nodes = [{"id": "bridge:x", "domain": "declared/never/trusted",
                  "kind": "bridge", "degree": 0}]
        edges = []
        for i, d in enumerate(ends):
            nodes.append({"id": f"c{i}", "domain": d, "kind": "concept", "degree": 0})
            edges.append({"source": "bridge:x", "target": f"c{i}", "type": "CONNECTS"})
        shaped = {"nodes": nodes, "edges": edges}
        q._derive_bridge_domains(shaped)
        return {n["id"]: n for n in shaped["nodes"]}["bridge:x"]["domain"]

    def test_deepest_common_ancestor_of_two_branches(self):
        self.assertEqual(self._derived(["vinc/security", "vinc/engineering"]), "vinc")

    def test_siblings_keep_the_shared_parent(self):
        self.assertEqual(self._derived(["vinc/design/a", "vinc/design/b"]), "vinc/design")

    def test_single_endpoint_is_its_own_ancestor(self):
        self.assertEqual(self._derived(["vinc/design/tokens"]), "vinc/design/tokens")

    def test_unfiled_endpoint_does_not_drag_the_answer_to_the_root(self):
        self.assertEqual(self._derived(["vinc/design/a", ""]), "vinc/design/a")

    def test_no_connects_stays_unfiled(self):
        self.assertEqual(self._derived([]), "")

    def test_graph_response_derives_the_domain(self):
        fake = _FakeStore({
            "DISTINCT m.concept_id": [{"id": "b"}],
            "RETURN c.concept_id AS id, c.title AS label": [
                {"id": "a", "label": "A", "domain": "vinc/security"},
                {"id": "b", "label": "B", "domain": "vinc/engineering"},
            ],
            "MATCH (b:Bridge)-[r:CONNECTS]->(c:Concept)": [
                {"id": "bridge:x", "label": "X", "domain": "", "domain2": "",
                 "kind": "bridge", "rel": "CONNECTS",
                 "target": "a", "target_domain": "vinc/security",
                 "target_kind": "concept"},
                {"id": "bridge:x", "label": "X", "domain": "", "domain2": "",
                 "kind": "bridge", "rel": "CONNECTS",
                 "target": "b", "target_domain": "vinc/engineering",
                 "target_kind": "concept"},
            ],
        })
        res = q.graph(owner="user:t", seed="a", depth=2, store=fake)
        by_id = {n["id"]: n for n in res["nodes"]}
        self.assertEqual(by_id["bridge:x"]["domain"], "vinc")

    def test_every_dogfood_bridge_but_the_orphan_is_filed(self):
        nodes, edges = _dogfood_graph()
        shaped = {"nodes": nodes, "edges": edges}
        q._derive_bridge_domains(shaped)
        got = {n["id"]: n["domain"] for n in shaped["nodes"] if n["kind"] == "bridge"}
        self.assertEqual(got.pop("bridge:orphan"), "")
        self.assertTrue(all(v == "vinc" for v in got.values()), got)


class BridgeSeatTests(unittest.TestCase):

    def _hub(self, nodes, edges):
        import copy
        shaped = {"nodes": copy.deepcopy(nodes), "edges": edges}
        q._derive_bridge_domains(shaped)
        return {n["id"]: n for n in
                q.layout_positions(shaped["nodes"], edges, "hub", topic_marks=True)}

    def test_bridge_points_between_the_branches_it_connects(self):
        import math
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        b = pos["bridge:b0"]
        v = (b["x"], b["y"], b["z"])
        da = pos["domain:vinc/design"]
        de = pos["domain:vinc/engineering"]
        def unit(p):
            L = math.dist((0, 0, 0), p) or 1.0
            return [c / L for c in p]
        ua, ue, ub = (unit((n["x"], n["y"], n["z"])) for n in (da, de, b))
        cos_a = sum(x * y for x, y in zip(ub, ua))
        cos_e = sum(x * y for x, y in zip(ub, ue))
        self.assertAlmostEqual(cos_a, cos_e, places=5)
        self.assertGreater(cos_a, sum(x * y for x, y in zip(ua, ue)))

    def test_bridge_radius_is_the_mean_branch_shell(self):
        import math
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        def radius(nid):
            return math.dist((0, 0, 0), tuple(pos[nid][k] for k in "xyz"))
        shell = radius("domain:vinc/design")
        self.assertAlmostEqual(radius("bridge:b0"), shell, places=5)
        self.assertAlmostEqual(radius("bridge:same0"), radius("bridge:same1"), places=5)
        self.assertGreater(radius("bridge:same0"), shell)
        self.assertLess(radius("bridge:same0"), shell + q._R_LEAF)

    def test_bridges_on_the_same_branch_pair_are_spread_apart(self):
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        a, b = pos["bridge:same0"], pos["bridge:same1"]
        self.assertNotEqual((a["x"], a["y"], a["z"]), (b["x"], b["y"], b["z"]))
        self.assertNotEqual((a["x2"], a["y2"]), (b["x2"], b["y2"]))

    def test_no_two_bridges_share_a_coordinate(self):
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        br = [n for n in pos.values() if n.get("kind") == "bridge"]
        self.assertEqual(len({(n["x"], n["y"], n["z"]) for n in br}), len(br))
        self.assertEqual(len({(n["x2"], n["y2"]) for n in br}), len(br))

    def test_bridges_no_longer_share_one_clump(self):
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        dirs = {(n["x"], n["y"], n["z"]) for n in pos.values()
                if n.get("kind") == "bridge" and n["id"] != "bridge:orphan"}
        self.assertGreaterEqual(len(dirs), 8)

    def test_layout_stays_deterministic_and_pure(self):
        nodes, edges = _dogfood_graph()
        one, two = self._hub(nodes, edges), self._hub(nodes, edges)
        self.assertEqual([(k, one[k]["x"], one[k]["y"], one[k]["z"], one[k]["x2"])
                          for k in sorted(one)],
                         [(k, two[k]["x"], two[k]["y"], two[k]["z"], two[k]["x2"])
                          for k in sorted(two)])

    def test_a_bridge_with_no_connects_is_not_seated(self):
        nodes, edges = _dogfood_graph()
        pos = self._hub(nodes, edges)
        self.assertEqual(pos["bridge:orphan"]["domain"], "")

    def test_rank_files_bridges_by_the_derived_domain_only(self):
        import copy
        nodes, edges = _dogfood_graph()
        shaped = {"nodes": copy.deepcopy(nodes), "edges": edges}
        q._derive_bridge_domains(shaped)
        pos = {n["id"]: n for n in
               q.layout_positions(shaped["nodes"], edges, "rank")}
        band = {n["z"] for n in pos.values() if n.get("kind") == "bridge"
                and n["id"] != "bridge:orphan"}
        self.assertEqual(len(band), 1)

    def test_hub_without_edges_is_unchanged(self):
        import copy
        nodes = [{"id": f"c{i}", "domain": f"vinc/d{i % 3}", "degree": i % 4}
                 for i in range(20)]
        a = q.layout_positions(copy.deepcopy(nodes), [], "hub")
        b = q.layout_positions(copy.deepcopy(nodes), None, "hub")
        self.assertEqual([(n["x"], n["y"], n["z"]) for n in a],
                         [(n["x"], n["y"], n["z"]) for n in b])


class ClusterNeighbourSeatTests(unittest.TestCase):

    def _items(self, n):
        return [{"id": f"c{i}", "degree": n - i} for i in range(n)]

    def test_no_internal_edges_change_nothing(self):
        import math
        items = self._items(11)
        outside = {f"c{i}": {"elsewhere"} for i in range(11)}
        self.assertEqual(q._cluster(items, 1.0, math),
                         q._cluster(items, 1.0, math, adj=outside))

    def test_slot_geometry_is_untouched(self):
        import math
        items = self._items(11)
        adj = {"c0": {"c9"}, "c9": {"c0"}, "c1": {"c8"}, "c8": {"c1"}}
        plain = sorted(q._cluster(items, 1.0, math))
        aware = sorted(q._cluster(items, 1.0, math, adj=adj))
        self.assertEqual(plain, aware)

    def test_linked_members_drift_together(self):
        import math
        items = self._items(11)
        far = {"c0": {"c9"}, "c9": {"c0"}}
        def gap(spots):
            a, b = spots[0], spots[9]
            return math.dist(a, b)
        self.assertLess(gap(q._cluster(items, 1.0, math, adj=far)),
                        gap(q._cluster(items, 1.0, math)))

    def test_ring_membership_and_radii_survive(self):
        import math
        items = self._items(14)
        adj = {"c0": {"c13"}, "c13": {"c0"}}
        plain = q._cluster(items, 1.0, math)
        aware = q._cluster(items, 1.0, math, adj=adj)
        self.assertEqual([round(math.dist((0, 0), p), 9) for p in plain],
                         [round(math.dist((0, 0), p), 9) for p in aware])

    def test_dogfood_cluster_without_internal_edges_is_a_snapshot(self):
        import copy
        nodes, edges = _dogfood_graph()
        quiet = [n["id"] for n in nodes if n["domain"] == "vinc/quiet"]
        aware = {n["id"]: n for n in
                 q.layout_positions(copy.deepcopy(nodes), edges, "hub", topic_marks=True)}
        blind = self._blind_hub(nodes, edges)
        for nid in quiet:
            self.assertEqual((aware[nid]["x"], aware[nid]["y"], aware[nid]["z"]),
                             (blind[nid]["x"], blind[nid]["y"], blind[nid]["z"]), nid)
            self.assertEqual((aware[nid]["x2"], aware[nid]["y2"]),
                             (blind[nid]["x2"], blind[nid]["y2"]), nid)

    def _blind_hub(self, nodes, edges):
        import copy, math
        ns = copy.deepcopy(nodes)
        connects: dict[str, set] = {}
        for e in edges:
            if e["type"] == "CONNECTS":
                connects.setdefault(e["source"], set()).add(e["target"])
                connects.setdefault(e["target"], set()).add(e["source"])
        q._global_hub(ns, math, 2.399963229728653, True, q._CONE0, connects=connects)
        q._dedupe_planar(ns)
        return {n["id"]: n for n in ns}

    def test_dogfood_linked_leaves_only_swap_planar_slots(self):
        import copy
        nodes, edges = _dogfood_graph()
        aware = {n["id"]: n for n in
                 q.layout_positions(copy.deepcopy(nodes), edges, "hub", topic_marks=True)}
        blind = self._blind_hub(nodes, edges)
        linked = [n["id"] for n in nodes if n["domain"] == "vinc/design"]
        self.assertEqual([tuple(aware[i][k] for k in "xyz") for i in linked],
                         [tuple(blind[i][k] for k in "xyz") for i in linked])
        planar = [(aware[i]["x2"], aware[i]["y2"]) for i in linked]
        was = [(blind[i]["x2"], blind[i]["y2"]) for i in linked]
        self.assertNotEqual(planar, was)
        self.assertEqual(sorted(planar), sorted(was))

    def test_still_deterministic(self):
        import copy
        nodes, edges = _dogfood_graph()
        def run():
            return [(n["id"], n["x"], n["y"], n["z"], n["x2"], n["y2"]) for n in
                    q.layout_positions(copy.deepcopy(nodes), edges, "hub",
                                       topic_marks=True)]
        self.assertEqual(run(), run())
