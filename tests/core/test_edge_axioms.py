import copy
from pathlib import Path
import tempfile
import time
import unittest

from api import fragment, query
from store import pkns, schema_file
from store.backend import open_store
from store.config import load_config


class AxiomDeclarations(unittest.TestCase):
    def setUp(self):
        self.doc = schema_file.load()

    def test_declared_axioms(self):
        ax = self.doc["axioms"]
        self.assertEqual(set(ax["disjoint_node_kinds"]),
                         {"Concept", "Decision", "Record", "Episode", "Bridge", "Domain", "Entity"})
        r = ax["relations"]
        self.assertTrue(r["RELATED_TO"]["symmetric"])
        self.assertTrue(r["SUPERSEDES"]["asymmetric"] and r["SUPERSEDES"]["irreflexive"])
        for rel, anc in (("PARENT_OF", "DOMAIN_ANCESTOR_OF"), ("PATH_PARENT_OF", "PATH_ANCESTOR_OF")):
            self.assertTrue(r[rel]["irreflexive"])
            self.assertEqual(r[rel]["at_most_one"], "parent")
            self.assertEqual(r[rel]["sub_relation_of"], anc)
            self.assertTrue(r[anc]["transitive"] and r[anc]["derived"])
            self.assertNotIn(anc, self.doc["edges"])

    def test_axioms_are_metadata(self):
        self.assertEqual(self.doc["version"], 32)
        self.assertEqual(schema_file.stale(), [])

    def reject(self, mutate):
        doc = copy.deepcopy(self.doc)
        mutate(doc["axioms"]["relations"])
        with self.assertRaises(schema_file.AxiomError):
            schema_file.check_axioms(doc)

    def test_restriction_on_transitive_relation_is_rejected(self):
        for k, v in (("irreflexive", True), ("asymmetric", True), ("at_most_one", "parent")):
            self.reject(lambda r: r["DOMAIN_ANCESTOR_OF"].__setitem__(k, v))

    def test_restriction_on_relation_with_transitive_sub_relation_is_rejected(self):
        def mutate(r):
            r["TOP_OF"] = {"derived": True, "irreflexive": True}
            r["DOMAIN_ANCESTOR_OF"]["sub_relation_of"] = "TOP_OF"
        self.reject(mutate)

    def test_transitive_super_relation_keeps_sub_relation_simple(self):
        schema_file.check_axioms(self.doc)
        self.assertNotIn("PARENT_OF", schema_file.non_simple(self.doc["axioms"]["relations"]))

    def test_derived_relation_must_not_be_stored(self):
        self.reject(lambda r: r["SUPERSEDES"].__setitem__("derived", True))


class RuntimeDoesNotReadSchemaYaml(unittest.TestCase):
    ALLOWED = {"store/schema_file.py", "store/embedded_schema.py", "api/node_schema.py", "api/cli.py",
               "api/type_contract.py", "api/type_export.py"}

    def test_runtime_code_does_not_open_the_yaml(self):
        root = Path(schema_file.__file__).resolve().parent.parent
        bad = []
        for pkg in ("api", "store", "vinc_mcp", "vinc_rag", "engines"):
            self.assertTrue((root / pkg).is_dir(), pkg)
            for f in sorted((root / pkg).rglob("*.py")):
                rel = f.relative_to(root).as_posix()
                if rel in self.ALLOWED:
                    continue
                text = f.read_text(encoding="utf-8")
                if "schema_file" in text or "vinc.schema.yaml" in text:
                    bad.append(rel)
        self.assertEqual(bad, [])

    def test_generated_axioms_match_the_yaml(self):
        from api import node_schema_gen as gen
        doc = schema_file.load()
        self.assertEqual(gen.AXIOM_RELATIONS, doc["axioms"]["relations"])
        for rel, pairs in gen.AXIOM_EDGE_ENDS.items():
            for a, b in pairs:
                self.assertEqual(gen.AXIOM_LABELS[a][0], doc["labels"][a]["key"])
                self.assertEqual(gen.AXIOM_LABELS[b][1], "owner_id" in doc["labels"][b]["columns"])


class AxiomDiagnosis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = open_store(load_config({"data_dir": str(Path(self.tmp.name) / "db")}))
        self.assertIsNotNone(self.store)
        self.store.provision(dim=4)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.store.close)
        res = fragment.merge_fragment({"owner": "user:me", "nodes": [
            {"id": f"concept:c{i}", "type": "concept", "title": f"C{i}"} for i in range(4)]},
            store=self.store)
        self.assertTrue(res["executed"], res)

    def edge(self, rel, a, b, la="Concept", lb="Concept", key="concept_id"):
        if la == "Concept":
            a, b = pkns.compose("user:me", a, normalize=False), pkns.compose("user:me", b, normalize=False)
        self.store.run(f"MATCH (a:{la} {{{key}: $a}}), (b:{lb} {{{key}: $b}}) "
                       f"CREATE (a)-[:{rel}]->(b)", {"a": a, "b": b})

    def ids(self, *names):
        rows = self.store.run("MATCH (c:Concept) RETURN c.concept_id AS id", {})
        full = {r["id"].rsplit(":", 1)[-1]: r["id"] for r in rows}
        return [full[n] for n in names]

    def test_clean_store_has_no_violations(self):
        res = query.axiom_diagnosis(owner="user:me", store=self.store)
        self.assertTrue(res["executed"])
        self.assertEqual(res["violation_count"], 0)

    def test_each_violation_is_listed_with_ids_and_axiom(self):
        c0, c1, c2, c3 = self.ids("c0", "c1", "c2", "c3")
        self.edge("SUPERSEDES", c0, c0)
        self.edge("SUPERSEDES", c1, c2)
        self.edge("SUPERSEDES", c2, c1)
        self.edge("RELATED_TO", c2, c3)
        self.edge("RELATED_TO", c3, c2)
        self.assertTrue(fragment.merge_fragment({"owner": "user:me", "nodes": [
            {"id": "concept:d", "type": "concept", "title": "D", "domain": "x/p"}]},
            store=self.store)["executed"])
        self.store.run("MERGE (:Domain {name: $n})", {"n": "y"})
        self.edge("PARENT_OF", "y", "x/p", "Domain", "Domain", "name")
        before = self.store.run("MATCH ()-[e]->() RETURN count(e) AS n", {})[0]["n"]
        t0 = time.monotonic()
        res = query.axiom_diagnosis(owner="user:me", store=self.store)
        self.assertLess(time.monotonic() - t0, 30)
        got = {(v["relation"], v["axiom"]) for v in res["violations"]}
        self.assertEqual(got, {("SUPERSEDES", "irreflexive"), ("SUPERSEDES", "asymmetric"),
                               ("RELATED_TO", "symmetric_stored_twice"),
                               ("PARENT_OF", "at_most_one_parent")})
        self.assertEqual(res["violation_count"], 4)
        by = {(v["relation"], v["axiom"]): v["nodes"] for v in res["violations"]}
        self.assertEqual(sorted(by[("PARENT_OF", "at_most_one_parent")]), ["x", "x/p", "y"])
        self.assertEqual(len(by[("SUPERSEDES", "asymmetric")]), 2)
        self.assertIn("elapsed_ms", res)
        after = self.store.run("MATCH ()-[e]->() RETURN count(e) AS n", {})[0]["n"]
        self.assertEqual(before, after)

    def test_other_owner_is_not_reported(self):
        c0, = self.ids("c0")
        self.edge("SUPERSEDES", c0, c0)
        res = query.axiom_diagnosis(owner="user:other", store=self.store)
        self.assertEqual(res["violation_count"], 0)

    def two_parent_domain(self, owner, child):
        res = fragment.merge_fragment({"owner": owner, "nodes": [
            {"id": "concept:k", "type": "concept", "title": "K", "domain": child}]}, store=self.store)
        self.assertTrue(res["executed"], res)
        self.store.run("MERGE (:Domain {name: $n})", {"n": "other-b"})
        self.edge("PARENT_OF", "other-b", child, "Domain", "Domain", "name")

    def test_other_owner_domain_names_are_not_reported(self):
        self.two_parent_domain("user:b", "acme-secret/plan")
        self.assertNotIn("acme", repr(query.domains(owner="user:me", store=self.store)))
        mine = query.axiom_diagnosis(owner="user:me", store=self.store)
        self.assertEqual(mine["violation_count"], 0)
        self.assertNotIn("acme-secret", repr(mine))
        theirs = query.axiom_diagnosis(owner="user:b", store=self.store)
        self.assertEqual([{k: v for k, v in row.items() if k != "repair"} for row in theirs["violations"]],
                         [{"axiom": "at_most_one_parent", "relation": "PARENT_OF",
                           "nodes": ["acme-secret/plan", "acme-secret", "other-b"]}])

    def test_domain_reached_through_an_owned_descendant_is_reported(self):
        self.two_parent_domain("user:me", "mine/plan/deep")
        res = query.axiom_diagnosis(owner="user:me", store=self.store)
        self.assertEqual([v["nodes"][0] for v in res["violations"]], ["mine/plan/deep"])

    def test_runs_without_the_schema_yaml(self):
        from unittest import mock
        c0, = self.ids("c0")
        self.edge("SUPERSEDES", c0, c0)
        missing = Path(self.tmp.name) / "absent" / "vinc.schema.yaml"
        with mock.patch.object(schema_file, "PATH", missing), \
                mock.patch.object(schema_file.load, "__defaults__", (missing,)):
            with self.assertRaises(FileNotFoundError):
                schema_file.load()
            res = query.axiom_diagnosis(owner="user:me", store=self.store)
        self.assertTrue(res["executed"], res)
        self.assertEqual(res["counts"], {"SUPERSEDES.irreflexive": 1})

    def test_one_parent_rows_are_filtered_in_the_query(self):
        import inspect
        src = inspect.getsource(query.axiom_diagnosis)
        self.assertIn("WHERE k > 1", src)


    def test_a_decision_about_an_entity_is_stored_without_an_orphan_warning(self):
        res = fragment.merge_fragment({"owner": "user:me", "nodes": [
            {"id": "decision:pick-x", "type": "decision", "title": "Pick X",
             "statement": "We pick X.", "decided_by": "owner", "source": "test"},
            {"id": "person:ada", "type": "person", "title": "Ada"}],
            "edges": [{"from": "decision:pick-x", "to": "person:ada", "type": "about"}]},
            store=self.store)
        self.assertTrue(res["executed"], res)
        warn = [w for w in res.get("warnings", []) if "decision:pick-x" in w]
        self.assertEqual(warn, [])
        n = self.store.run("MATCH (:Decision)-[r:TYPED]->(:Entity) WHERE r.type = 'about' "
                           "RETURN count(r) AS n", {})
        self.assertEqual(n[0]["n"], 1)
        self.assertEqual(query.axiom_diagnosis(owner="user:me", store=self.store)[
            "decision_about_entity_typed"], 1)

    def test_stored_decision_about_entity_edges_are_counted_not_moved(self):
        res = fragment.merge_fragment({"owner": "user:me", "nodes": [
            {"id": "decision:pick-x", "type": "decision", "title": "Pick X",
             "statement": "We pick X.", "decided_by": "owner", "source": "test"},
            {"id": "person:ada", "type": "person", "title": "Ada"}],
            "edges": [{"from": "decision:pick-x", "to": "person:ada", "type": "decided_by"}]},
            store=self.store)
        self.assertTrue(res["executed"], res)
        self.assertEqual(query.axiom_diagnosis(owner="user:me", store=self.store)[
            "decision_about_entity_typed"], 0)
        self.store.run("MATCH (a:Decision)-[r:TYPED]->(b:Entity) "
                       "CREATE (a)-[:TYPED {type: 'about'}]->(b)", {})
        before = self.store.run("MATCH ()-[e]->() RETURN count(e) AS n", {})[0]["n"]
        self.assertEqual(query.axiom_diagnosis(owner="user:me", store=self.store)[
            "decision_about_entity_typed"], 1)
        self.assertEqual(query.axiom_diagnosis(owner="user:other", store=self.store)[
            "decision_about_entity_typed"], 0)
        after = self.store.run("MATCH ()-[e]->() RETURN count(e) AS n", {})[0]["n"]
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
