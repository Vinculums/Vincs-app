from __future__ import annotations

import re
import unittest

from rdflib import Graph, Namespace
from rdflib.collection import Collection
from rdflib.namespace import OWL, RDF, RDFS

from api.space_shape import ID_LIMIT, id_body, id_problems
from api import space_shape
from store import node_id, schema_file

V = Namespace(schema_file.ns)
SH = Namespace("http://www.w3.org/ns/shacl#")


def _items(g, head):
    return list(Collection(g, head))


class SchemaOwlShaclTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = schema_file.load()
        cls.owl = Graph().parse(schema_file.owl_file, format="turtle")
        cls.shapes = Graph().parse(schema_file.shacl_file, format="turtle")

    def test_files_are_fresh(self):
        self.assertEqual(schema_file.stale(), [])

    def test_stale_flags_an_old_owl_file(self):
        doc = schema_file.load()
        doc["edges"]["RETURNS_TO"]["to"] = "Record"
        stale = schema_file.stale(doc)
        self.assertIn(str(schema_file.owl_file), stale)
        self.assertIn(str(schema_file.shacl_file), stale)

    def test_kinds_are_disjoint_classes(self):
        heads = list(self.owl.subjects(RDF.type, OWL.AllDisjointClasses))
        self.assertEqual(len(heads), 1)
        members = _items(self.owl, self.owl.value(heads[0], OWL.members))
        self.assertEqual(members, [V[k] for k in self.doc["axioms"]["disjoint_node_kinds"]])

    def test_domain_and_range_are_named_classes(self):
        for r in self.doc["edges"]:
            p = V[r]
            self.assertIn((p, RDF.type, OWL.ObjectProperty), self.owl)
            ends = schema_file._edge_ends(self.doc, r)
            for pred, kinds in ((RDFS.domain, {a for a, _ in ends}), (RDFS.range, {b for _, b in ends})):
                cls = self.owl.value(p, pred)
                self.assertIsNotNone(cls, (r, pred))
                self.assertIsNone(self.owl.value(cls, OWL.unionOf))
                self.assertIsNone(self.owl.value(cls, OWL.equivalentClass))
                if len(kinds) == 1:
                    self.assertEqual(cls, V[next(iter(kinds))])
                else:
                    subs = set(self.owl.subjects(RDFS.subClassOf, cls))
                    self.assertEqual(subs, {V[k] for k in kinds}, r)
        self.assertEqual(list(self.owl.subject_objects(OWL.unionOf)), [])

    def test_typed_has_one_all_values_from_per_source(self):
        ends = schema_file._edge_ends(self.doc, "TYPED")
        found = {}
        for r in self.owl.subjects(OWL.onProperty, V.TYPED):
            src = self.owl.value(predicate=RDFS.subClassOf, object=r)
            filler = self.owl.value(r, OWL.allValuesFrom)
            kids = set(self.owl.subjects(RDFS.subClassOf, filler)) or {filler}
            found[src] = {k for k in kids if k in {V[b] for _, b in ends}}
        want = {}
        for a, b in ends:
            want.setdefault(V[a], set()).add(V[b])
        self.assertEqual(found, want)

    def test_edge_axioms_are_carried_over(self):
        kinds = {"symmetric": OWL.SymmetricProperty, "asymmetric": OWL.AsymmetricProperty,
                 "irreflexive": OWL.IrreflexiveProperty, "transitive": OWL.TransitiveProperty}
        for r, a in self.doc["axioms"]["relations"].items():
            for k, t in kinds.items():
                self.assertEqual((V[r], RDF.type, t) in self.owl, bool(a.get(k)), (r, k))
            self.assertEqual((V[r], RDF.type, OWL.InverseFunctionalProperty) in self.owl,
                             a.get("at_most_one") == "parent", r)
            sup = a.get("sub_relation_of")
            self.assertEqual(self.owl.value(V[r], RDFS.subPropertyOf), V[sup] if sup else None, r)

    def test_shacl_pairs_match_the_schema_file(self):
        for r in self.doc["edges"]:
            shape = V[f"{r}_shape"]
            self.assertEqual(self.shapes.value(shape, SH.targetSubjectsOf), V[r])
            pairs = set()
            for alt in _items(self.shapes, self.shapes.value(shape, SH["or"])):
                src = self.shapes.value(alt, SH["class"])
                prop = self.shapes.value(alt, SH.property)
                self.assertEqual(self.shapes.value(prop, SH.path), V[r])
                for t in _items(self.shapes, self.shapes.value(prop, SH["or"])):
                    pairs.add((str(src).removeprefix(schema_file.ns),
                               str(self.shapes.value(t, SH["class"])).removeprefix(schema_file.ns)))
            self.assertEqual(pairs, set(schema_file._edge_ends(self.doc, r)), r)

    def _s8_pattern(self):
        prop = self.shapes.value(V.S8_id_shape, SH.property)
        return str(self.shapes.value(prop, SH.pattern))

    def test_s8_shape_measures_the_id_without_its_kind_prefix(self):
        pattern = self._s8_pattern()
        for nid in ("decision:compress-the-store-layer-rebuild-to-one-week-and-ship-directly-to-production",
                    "decision:the-vinc-repository-stays-private-now-that-ci-runs-on-self-hosted-runners"):
            self.assertGreater(len(nid), ID_LIMIT)
            self.assertEqual(id_problems(nid), [])
            self.assertIsNotNone(re.search(pattern, nid), nid)

    def test_s8_rule_and_shape_share_one_definition(self):
        self.assertIs(space_shape.id_body, node_id.id_body)
        self.assertIs(space_shape.ID_LIMIT, node_id.ID_LIMIT)
        self.assertIn(f"{{0,{node_id.ID_LIMIT}}}", self._s8_pattern())

    def test_s8_shape_agrees_with_the_rule_on_length(self):
        pattern = self._s8_pattern()
        for nid in ("concept:" + "a" * ID_LIMIT, "concept:" + "a" * (ID_LIMIT + 1), "a" * ID_LIMIT,
                    "a" * (ID_LIMIT + 1), "concept:x:" + "a" * (ID_LIMIT - 2), "concept:x:" + "a" * ID_LIMIT):
            self.assertEqual(re.search(pattern, nid) is not None, len(id_body(nid)) <= ID_LIMIT, nid)


if __name__ == "__main__":
    unittest.main()
