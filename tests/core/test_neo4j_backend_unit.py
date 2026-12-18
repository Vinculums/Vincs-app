# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store import neo4j_backend as N  # noqa: E402


class TranslateTests(unittest.TestCase):
    def test_타입_붙은_NULL_은_NULL_이다(self):
        self.assertEqual(N.to_neo4j_cypher("RETURN CAST(NULL AS DOUBLE) AS conf, CAST( NULL AS STRING ) AS ev"),
                         "RETURN NULL AS conf, NULL AS ev")

    def test_props_키_지우기는_지우지_않은_식이_된다(self):
        q = ("WHERE regexp_replace(lower(coalesce(c.props,'')), $props_key, ' ', 'g') CONTAINS $q0 "
             "OR lower(coalesce(c.title,'')) CONTAINS $q0")
        self.assertEqual(N.to_neo4j_cypher(q),
                         "WHERE lower(coalesce(c.props,'')) CONTAINS $q0 "
                         "OR lower(coalesce(c.title,'')) CONTAINS $q0")

    def test_multi_label_endpoint_becomes_a_label_union(self):
        q = ("MATCH (x:Concept:Decision)-[:RELATED_TO]->(y:Record:Episode:Concept) "
             "WHERE x.owner_id = $o RETURN coalesce(x.concept_id, x.decision_id) AS a")
        self.assertEqual(N.to_neo4j_cypher(q),
                         "MATCH (x:Concept|Decision)-[:RELATED_TO]->(y:Record|Episode|Concept) "
                         "WHERE x.owner_id = $o RETURN coalesce(x.concept_id, x.decision_id) AS a")

    def test_diagnose_projection_queries_reach_neo4j_as_label_unions(self):
        from api import diagnose
        seen = []

        class _Capture:
            def run(self, query, params=None):
                seen.append(query)
                return []

        diagnose._algo_graph(_Capture(), "user:u", diagnose.ALGO_REL_TABLES)
        edge = [N.to_neo4j_cypher(q) for q in seen if "]->" in q]
        self.assertEqual(len(edge), len(diagnose.ALGO_REL_TABLES))
        for q in edge:
            self.assertNotRegex(q, r"\(\w+:\w+:\w+")
        self.assertTrue(any("(x:Concept|Decision|Record|Episode)" in q for q in edge), edge)

    def test_single_label_and_property_maps_are_left_alone(self):
        q = "MATCH (n:Concept {concept_id: $id})-[:ABOUT]->(m:Record) RETURN n"
        self.assertEqual(N.to_neo4j_cypher(q), q)

    def test_match_node_patterns_without_a_variable_or_with_a_property_map_become_unions(self):
        cases = [
            ("MATCH (:Concept:Decision)-[:ABOUT]->(y) RETURN y",
             "MATCH (:Concept|Decision)-[:ABOUT]->(y) RETURN y"),
            ("MATCH (x:Concept:Decision {owner_id: $o}) RETURN x",
             "MATCH (x:Concept|Decision {owner_id: $o}) RETURN x"),
            ("MATCH (x:Concept:Decision{owner_id: $o})<-[:R]-(:Record:Episode {k: 1}) RETURN x",
             "MATCH (x:Concept|Decision{owner_id: $o})<-[:R]-(:Record|Episode {k: 1}) RETURN x"),
            ("MATCH (x : Concept : Decision WHERE x.rev > 1) RETURN x",
             "MATCH (x : Concept | Decision WHERE x.rev > 1) RETURN x"),
            ("OPTIONAL MATCH (x:`My Label`:Decision) RETURN x",
             "OPTIONAL MATCH (x:`My Label`|Decision) RETURN x"),
            ("match (x:Concept:Decision)\n  -[:RELATED_TO]->\n  (y:Record:Episode)\nRETURN x",
             "match (x:Concept|Decision)\n  -[:RELATED_TO]->\n  (y:Record|Episode)\nRETURN x"),
            ("MATCH p = shortestPath((a:Concept:Decision)-[*..3]-(b:Record)) RETURN p",
             "MATCH p = shortestPath((a:Concept|Decision)-[*..3]-(b:Record)) RETURN p"),
            ("MATCH (n:Concept) WHERE EXISTS { MATCH (n)-[:ABOUT]->(:Record:Episode) } RETURN n",
             "MATCH (n:Concept) WHERE EXISTS { MATCH (n)-[:ABOUT]->(:Record|Episode) } RETURN n"),
        ]
        for q, want in cases:
            with self.subTest(q=q):
                self.assertEqual(N.to_neo4j_cypher(q), want)

    def test_literals_comments_and_writing_clauses_are_left_alone(self):
        cases = [
            "MATCH (n:Concept) WHERE n.title = '(x:A:B)' RETURN n",
            'MATCH (n:Concept) WHERE n.title CONTAINS "(:A:B {k: 1})" RETURN n',
            "MATCH (n:Concept) WHERE n.title = 'it\\'s (x:A:B)' RETURN n",
            "MATCH (n:Concept) // (x:A:B)\nRETURN n",
            "MATCH (n:Concept) /* (x:A:B) */ RETURN n",
            "MATCH (a:Concept) CREATE (n:A:B) RETURN n",
            "MATCH (a:Concept) MERGE (n:A:B) RETURN n",
            "MATCH (a:Concept) MERGE (n:A:B {k: 1}) ON MATCH SET n.x = 1 ON CREATE SET n.y = 2",
            "MERGE (n:A:B) ON MATCH SET n.x = 1 WITH n MERGE (m:C:D) RETURN m",
            "MATCH (n:Concept) SET n:A:B REMOVE n:C:D RETURN n",
            "MATCH (n:Concept) WHERE n:A:B OR (n:C:D) RETURN n",
            "MATCH (n:Concept)-[r:ABOUT|MENTIONS]->(m:Record) RETURN n {.title, .rev, k: m.k}",
            "MATCH (n:Concept) RETURN n.match AS m, $match AS p, {match: 1} AS q",
            "RETURN '(x:A:B)' AS s",
        ]
        for q in cases:
            with self.subTest(q=q):
                self.assertEqual(N.to_neo4j_cypher(q), q)

    def test_queries_the_code_base_sends_are_pinned(self):
        table = [
            ("MATCH (x:Concept:Decision:Record:Episode)-[:RELATED_TO]->(y:Concept:Decision) "
             "WHERE x.owner_id = $owner AND y.owner_id = $owner "
             "RETURN coalesce(x.concept_id, x.decision_id) AS s",
             "MATCH (x:Concept|Decision|Record|Episode)-[:RELATED_TO]->(y:Concept|Decision) "
             "WHERE x.owner_id = $owner AND y.owner_id = $owner "
             "RETURN coalesce(x.concept_id, x.decision_id) AS s"),
            (N._LEASE_ACQUIRE, N._LEASE_ACQUIRE),
            (N._LEASE_RELEASE, N._LEASE_RELEASE),
            ("MATCH (ch:Chunk)-[m:MENTIONS]->(c:Concept) WHERE c.concept_id IN $ids RETURN ch",
             "MATCH (ch:Chunk)-[m:MENTIONS]->(c:Concept) WHERE c.concept_id IN $ids RETURN ch"),
            ("MATCH (r:Record)-[:ATTACHES_TO]->(n:Decision) WHERE n.decision_id = $id RETURN r",
             "MATCH (r:Record)-[:ATTACHES_TO]->(n:Decision) WHERE n.decision_id = $id RETURN r"),
        ]
        for q, want in table:
            with self.subTest(q=q):
                self.assertEqual(N.to_neo4j_cypher(q), want)

    def test_다른_문장은_그대로다(self):
        q = "MATCH (n:Concept) WHERE n.concept_id STARTS WITH $p RETURN CAST(n.rev AS STRING) AS r"
        self.assertEqual(N.to_neo4j_cypher(q), q)

    def test_node_fallback_entity_tags_cast_translates_for_neo4j(self):
        from vinc_rag import retrieval as R

        seen = []

        class _Capture:
            def run(self, query, params=None):
                seen.append(query)
                return []

        R._node_fallback_search(_Capture(), "core-team", owner="user:u")
        self.assertTrue(seen)
        neo = N.to_neo4j_cypher(seen[0])
        self.assertNotIn("CAST(", neo)
        self.assertNotIn("regexp_replace(", neo)
        self.assertIn("reduce(", neo)
        self.assertIn(
            "lower(reduce(_s = '', _t IN coalesce(en.tags, []) | _s + ' ' + coalesce(toString(_t), ''))) CONTAINS $q0",
            neo,
        )


class LuceneTests(unittest.TestCase):
    def test_특수_문자는_낱말로_찾는다(self):
        self.assertEqual(N.lucene_terms("c++ a:b (x)"), r"c\+\+ a\:b \(x\)")

    def test_빈_질의는_빈_문자열이다(self):
        self.assertEqual(N.lucene_terms("   "), "")


class VersionTests(unittest.TestCase):
    def test_하한_비교(self):
        self.assertGreaterEqual(N._version_tuple("2026.01.4"), N.VERSION_FLOOR)
        self.assertLess(N._version_tuple("5.26.0"), N.VERSION_FLOOR)
        self.assertEqual(N._version_tuple("garbage"), (0, 0))


if __name__ == "__main__":
    unittest.main()
