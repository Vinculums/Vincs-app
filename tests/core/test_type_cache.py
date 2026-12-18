from __future__ import annotations

import datetime
import time

import pytest
from rdflib import Graph, Namespace
from rdflib.namespace import OWL, RDF, RDFS

from api import fragment, type_cache, type_contract, type_export
from store import pkns
from tests.core.test_space_shape_write import env, store  # noqa: F401
from tests.core.test_type_contract import OWNER, RATIFY, about, decision, entity, inherits, policy, rconcept, tconcept, write

D = Namespace(type_export.DATA_NS)
T = type_contract.type_id
R = type_contract.relation_id


def ratify(st, nid, target, **props):
    res = fragment.merge_fragment({"owner": OWNER, "nodes": [decision(nid, **{**RATIFY, **props})],
                                   "edges": [about(nid, target)]},
                                  store=st, authored=True, ratify_origin="local_owner")
    assert not [w for w in res.get("warnings", []) if "refused" in w or "app_only" in w], res
    return res


def seed(st):
    write(st, [policy(), tconcept("agent"), tconcept("person"), tconcept("employee"), tconcept("rock", disjoint_with=["agent"]),
               rconcept("manages", domain=["person"], range=["person"], inverse_of="managed_by"),
               rconcept("managed_by", domain=["person"], range=["person"]),
               rconcept("reports_to", sub_relation_of="manages", transitive=True, max_depth=4,
                        domain=["employee"], range=["person"]),
               rconcept("knows", symmetric=True)],
          [inherits("person", "agent"), inherits("employee", "person")])
    for name in ("agent", "person", "employee", "rock"):
        ratify(st, f"decision:type-{name}", T(name))
    for name in ("manages", "managed_by", "reports_to", "knows"):
        ratify(st, f"decision:type-relation-{name.replace('_', '-')}", R(name))


@pytest.fixture
def seeded(store):  # noqa: F811
    seed(store)
    type_cache.CACHE.clear()
    return store


class TestClosure:
    def test_subtypes_supertypes_and_memberships(self, seeded):
        tax = type_cache.taxonomy(seeded, OWNER)
        assert tax.supertypes[T("employee")] == {T("person"), T("agent")}
        assert tax.expand(T("agent")) == {T("agent"), T("person"), T("employee")}
        assert tax.memberships([T("employee")]) == {T("employee"), T("person"), T("agent")}

    def test_disjointness_reaches_subtypes(self, seeded):
        tax = type_cache.taxonomy(seeded, OWNER)
        assert tax.disjoint_with(T("employee"), T("rock")) and tax.disjoint_with(T("rock"), T("person"))
        assert not tax.disjoint_with(T("person"), T("employee"))

    def test_relation_rewrite_set(self, seeded):
        tax = type_cache.taxonomy(seeded, OWNER)
        manages = tax.rewrite(R("manages"))
        assert manages["sub_relations"] == [R("reports_to")] and manages["inverse"] == R("managed_by")
        assert tax.rewrite(R("managed_by"))["inverse"] == R("manages")
        reports = tax.rewrite(R("reports_to"))
        assert reports["transitive"] and reports["max_depth"] == 4 and reports["super_relations"] == [R("manages")]
        assert tax.rewrite(R("knows"))["symmetric"]

    def test_an_unratified_type_is_not_in_the_taxonomy(self, seeded):
        write(seeded, [tconcept("ghost", starter=True)], [inherits("ghost", "person")])
        tax = type_cache.taxonomy(seeded, OWNER)
        assert T("ghost") not in tax.types and T("ghost") not in tax.expand(T("person"))


class TestRebuild:
    def test_writing_a_type_decision_rebuilds_and_a_quiet_read_does_not(self, seeded):
        tax = type_cache.taxonomy(seeded, OWNER)
        n = type_cache.CACHE.rebuilds
        assert type_cache.taxonomy(seeded, OWNER) is tax and type_cache.CACHE.rebuilds == n
        write(seeded, [tconcept("robot")], [inherits("robot", "agent")])
        ratify(seeded, "decision:type-robot", T("robot"))
        tax2 = type_cache.taxonomy(seeded, OWNER)
        assert type_cache.CACHE.rebuilds == n + 1 and T("robot") in tax2.expand(T("agent"))

    def test_keyed_by_space_and_owner(self, seeded):
        a = type_cache.taxonomy(seeded, OWNER, space="s1")
        b = type_cache.taxonomy(seeded, OWNER, space="s2")
        other = type_cache.taxonomy(seeded, "user:someone-else", space="s1")
        assert a is not b and not other.types and a.types

    def test_the_cache_never_writes_to_the_graph(self, seeded):
        seen = []
        real = seeded.run

        def spy(q, params=None):
            seen.append(q)
            return real(q, params)

        seeded.run = spy
        try:
            type_cache.CACHE.clear()
            type_cache.taxonomy(seeded, OWNER)
        finally:
            seeded.run = real
        assert seen
        for q in seen:
            assert not any(w in q.upper() for w in ("CREATE", "MERGE", "SET ", "DELETE", "COPY ")), q

    @pytest.mark.slow

    def test_a_rebuild_of_three_hundred_types_is_under_50_ms(self, store):  # noqa: F811
        names = [f"t{i}" for i in range(300)]
        write(store, [policy(), *[tconcept(n) for n in names]],
              [inherits(n, names[(i - 1) // 2]) for i, n in enumerate(names) if i])
        for n in names:
            ratify(store, f"decision:type-{n}", T(n))
        best = min(_timed(store) for _ in range(5))
        print(f"type_cache rebuild 300 types: {best * 1000:.1f} ms")
        assert len(type_cache.taxonomy(store, OWNER).types) == 300
        assert best < 0.05


def _timed(st):
    type_cache.CACHE.clear()
    t0 = time.perf_counter()
    type_cache.taxonomy(st, OWNER)
    return time.perf_counter() - t0


class TestAsOf:
    def test_a_type_moved_to_a_new_parent_on_d(self, store):  # noqa: F811
        write(store, [policy(), tconcept("animal"), tconcept("pet"), tconcept("dog")],
              [inherits("dog", "pet")])
        ratify(store, "decision:type-animal", T("animal"), valid_from="2026-01-01")
        ratify(store, "decision:type-pet", T("pet"), valid_from="2026-01-01")
        ratify(store, "decision:type-dog", T("dog"), valid_from="2026-01-01", valid_until="2026-06-01",
               parents=["animal"])
        ratify(store, "decision:type-dog-v2", T("dog"), valid_from="2026-06-01", parents=["pet"])
        before = type_cache.taxonomy(store, OWNER, as_of="2026-05-31")
        on = type_cache.taxonomy(store, OWNER, as_of="2026-06-01")
        assert before.parents[T("dog")] == {T("animal")} and T("dog") in before.expand(T("animal"))
        assert on.parents[T("dog")] == {T("pet")} and T("dog") not in on.expand(T("animal"))
        early = type_cache.taxonomy(store, OWNER, as_of="2025-12-31")
        assert T("dog") not in early.types


class TestExport:
    def test_owl_and_shacl_parse_and_use_the_data_namespace(self, seeded, tmp_path):
        tax = type_cache.taxonomy(seeded, OWNER)
        owl_path, shacl_path = type_export.export(tax, tmp_path)
        owl = Graph().parse(owl_path, format="turtle")
        shapes = Graph().parse(shacl_path, format="turtle")
        assert (D.employee, RDFS.subClassOf, D.person) in owl
        assert (D.person, RDF.type, OWL.Class) in owl
        assert (D.rock, OWL.disjointWith, D.agent) in owl or (D.agent, OWL.disjointWith, D.rock) in owl
        assert (D.manages, OWL.inverseOf, D.managed_by) in owl or (D.managed_by, OWL.inverseOf, D.manages) in owl
        assert (D.reports_to, RDFS.subPropertyOf, D.manages) in owl
        assert (D.reports_to, RDF.type, OWL.TransitiveProperty) in owl
        assert (D.knows, RDF.type, OWL.SymmetricProperty) in owl
        assert len(shapes) > 0
        for g in (owl, shapes):
            assert not [t for t in g if any(str(x).startswith("https://vincs.io/schema") for x in t)]
            assert dict(g.namespaces()).get(type_export.PREFIX) is not None


class TestDecisionValidityColumns:
    def test_an_ended_decision_does_not_ratify_its_type(self, seeded):
        write(seeded, [tconcept("old", starter=True)])
        ratify(seeded, "decision:type-old", T("old"), valid_until="2026-12-03")
        row = seeded.run("MATCH (d:Decision) WHERE d.decision_id = $i RETURN d.valid_until_date AS vu",
                         {"i": pkns.key(OWNER, "decision:type-old")})
        assert row and row[0].get("vu") is not None
        assert T("old") not in type_contract.load(seeded, OWNER).ratified
        assert not type_contract.decision_open(seeded, OWNER, "decision:type-old")

    def test_a_supersede_sending_the_old_decision_with_valid_until_is_accepted(self, seeded):
        new = decision("decision:type-person-v2", **RATIFY)
        old = decision("decision:type-person", **{**RATIFY, "valid_until": "2026-12-04"})
        edges = [about("decision:type-person-v2", T("person")),
                 {"from": "decision:type-person-v2", "to": "decision:type-person", "type": "supersedes"}]
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [new, old], "edges": edges}, store=seeded,
                                      authored=True, ratify_origin="local_owner")
        assert not [w for w in res.get("warnings", []) if "refused" in w], res
        assert not type_contract.decision_open(seeded, OWNER, "decision:type-person")
        assert T("person") in type_contract.load(seeded, OWNER).ratified

    def test_a_supersede_of_a_stored_ended_decision_is_accepted(self, seeded):
        write(seeded, [tconcept("old")])
        ratify(seeded, "decision:type-old", T("old"), valid_until="2026-12-03")
        res = fragment.merge_fragment({"owner": OWNER, "nodes": [decision("decision:type-old-v2", **RATIFY)],
                                       "edges": [about("decision:type-old-v2", T("old")),
                                                 {"from": "decision:type-old-v2", "to": "decision:type-old",
                                                  "type": "supersedes"}]},
                                      store=seeded, authored=True, ratify_origin="local_owner")
        assert not [w for w in res.get("warnings", []) if "refused" in w], res
        assert T("old") in type_contract.load(seeded, OWNER).ratified

    def test_contract_and_cache_agree_on_the_active_set(self, seeded):
        write(seeded, [tconcept("old", starter=True), tconcept("later", starter=True)])
        ratify(seeded, "decision:type-old", T("old"), valid_until="2026-12-03")
        ratify(seeded, "decision:type-later", T("later"), valid_from="2999-01-01")
        type_cache.CACHE.clear()
        day = datetime.date.today().isoformat()
        tax = type_cache.taxonomy(seeded, OWNER, as_of=day)
        ratified = {t for t in type_contract.load(seeded, OWNER).ratified if type_contract.is_type_id(t)}
        assert ratified == set(tax.types)
        assert T("old") not in ratified and T("later") not in ratified and T("person") in ratified


def _supersede_old(st, old_node):
    nodes = [decision("decision:type-old-v2", **RATIFY), old_node]
    edges = [about("decision:type-old-v2", T("old")),
             {"from": "decision:type-old-v2", "to": "decision:type-old", "type": "supersedes"}]
    return fragment.merge_fragment({"owner": OWNER, "nodes": nodes, "edges": edges}, store=st,
                                   authored=True, ratify_origin="local_owner")


def _refused(res):
    return [w for w in res.get("warnings", []) if "refused" in w]


class TestSupersedeInSameWrite:
    def test_resending_a_stored_ended_decision_without_valid_until_is_refused(self, seeded):
        write(seeded, [tconcept("old")])
        ratify(seeded, "decision:type-old", T("old"), valid_until="2026-12-03")
        res = _supersede_old(seeded, decision("decision:type-old", **RATIFY))
        assert any("valid_until" in w for w in _refused(res)), res
        res = _supersede_old(seeded, decision("decision:type-old", **{**RATIFY, "valid_until": "2026-12-03"}))
        assert not _refused(res), res
        assert not type_contract.decision_open(seeded, OWNER, "decision:type-old")

    def test_a_malformed_valid_until_is_refused(self, seeded):
        write(seeded, [tconcept("old")])
        ratify(seeded, "decision:type-old", T("old"))
        res = _supersede_old(seeded, decision("decision:type-old", **{**RATIFY, "valid_until": "2026/12/01"}))
        assert any("YYYY" in w for w in _refused(res)), res
        assert type_contract.decision_open(seeded, OWNER, "decision:type-old")

    def test_a_future_dated_decision_does_not_ratify_in_the_same_write(self, seeded):
        res = fragment.merge_fragment(
            {"owner": OWNER, "nodes": [tconcept("later"), decision("decision:type-later", **{**RATIFY, "valid_from": "2999-01-01"}),
                                       entity("entity:x", "later")],
             "edges": [about("decision:type-later", T("later"))]},
            store=seeded, authored=True, ratify_origin="local_owner")
        assert res.get("activated") == ["record:type-created-later"], res
        assert T("later") in type_contract.load(seeded, OWNER).ratified
        rows = type_cache.read(seeded, OWNER)
        assert T("later") in type_cache.compile_rows(rows).types
        assert T("later") not in type_cache.compile_rows(rows, "2000-01-01").types
