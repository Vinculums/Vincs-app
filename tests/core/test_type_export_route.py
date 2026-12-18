from __future__ import annotations

import pytest
from rdflib import Graph, Namespace
from rdflib.namespace import OWL, RDF, RDFS

from api import type_cache, type_contract, type_export
from api.server import VincApp
from tests.core.test_space_shape_write import app_for, env, store  # noqa: F401
from tests.core.test_type_cache import ratify, seed
from tests.core.test_type_contract import OWNER, entity, policy, tconcept, write, inherits
from vinc_mcp import proxy_ops

D = Namespace(type_export.DATA_NS)
T = type_contract.type_id
SH = Namespace("http://www.w3.org/ns/shacl#")

RL_OWL_TERMS = {OWL.Ontology, OWL.Class, OWL.ObjectProperty, OWL.disjointWith, OWL.inverseOf,
                OWL.TransitiveProperty, OWL.SymmetricProperty, OWL.AsymmetricProperty,
                OWL.IrreflexiveProperty, OWL.FunctionalProperty, OWL.InverseFunctionalProperty,
                OWL.AllDisjointClasses, OWL.members, OWL.propertyDisjointWith, OWL.equivalentClass,
                OWL.versionInfo, OWL.imports}


@pytest.fixture
def seeded(store):  # noqa: F811
    seed(store)
    write(store, [tconcept("draft", starter=True)], [])
    type_cache.CACHE.clear()
    return store


def get(st, **p):
    return VincApp.read_type_export(app_for(st), {"owner": OWNER, **p})


def _rl_violations(g: Graph) -> list:
    bad = []
    for s, p, o in g:
        for term in (p, o):
            if str(term).startswith(str(OWL)) and term not in RL_OWL_TERMS:
                bad.append(term)
        if p in (RDFS.subClassOf, RDFS.domain, RDFS.range) and not str(o).startswith(type_export.DATA_NS) \
                and o not in (OWL.Thing,) and not str(o).startswith("https://vincs.io/"):
            bad.append((p, o))
    return bad


class TestExportRoute:
    def test_owl_parses_in_the_data_namespace_and_stays_in_the_rl_profile(self, seeded):
        status, res = get(seeded, format="owl")
        assert status == 200 and res["prefix"] == "vinc-data" and res["namespace"] == type_export.DATA_NS
        g = Graph().parse(data=res["text"], format="turtle")
        assert (D.employee, RDFS.subClassOf, D.person) in g and (D.person, RDF.type, OWL.Class) in g
        assert not _rl_violations(g)
        assert not [t for t in g if any(str(x).startswith("https://vincs.io/schema") for x in t)]

    def test_shacl_parses(self, seeded):
        status, res = get(seeded, format="shacl")
        g = Graph().parse(data=res["text"], format="turtle")
        assert status == 200 and len(g) > 0
        assert dict(g.namespaces()).get(type_export.PREFIX) is not None

    def test_listing_marks_ratified_and_proposed(self, seeded):
        status, res = get(seeded)
        assert status == 200 and res["format"] == "json"
        by = {r["name"]: r for r in res["types"]}
        assert by["employee"]["status"] == "ratified" and by["employee"]["parents"] == ["person"]
        assert by["draft"]["status"] == "proposed" and "parents" not in by["draft"]
        rel = {r["name"]: r for r in res["relations"]}
        assert rel["manages"]["inverse"] == "managed_by" and rel["manages"]["domain"] == ["person"]

    def test_bad_format_and_bad_day_are_refused(self, seeded):
        assert get(seeded, format="rdfxml")[0] == 400
        for day in ("2026-13-40", "2026-01-01x", "2026-01-01T99", "2026-1-01", "20260101"):
            assert get(seeded, as_of=day)[0] == 400, day

    def test_another_owner_sees_nothing(self, seeded):
        status, res = VincApp.read_type_export(app_for(seeded), {"owner": "user:someone-else"})
        assert status == 200 and res["types"] == [] and res["relations"] == []


class TestAsOfBoundary:
    def test_the_valid_from_day_is_inside_and_the_valid_until_day_is_outside(self, store):  # noqa: F811
        write(store, [policy(), tconcept("animal"), tconcept("pet"), tconcept("dog")], [inherits("dog", "pet")])
        ratify(store, "decision:type-animal", T("animal"), valid_from="2026-01-01")
        ratify(store, "decision:type-pet", T("pet"), valid_from="2026-01-01")
        ratify(store, "decision:type-dog", T("dog"), valid_from="2026-01-01", valid_until="2026-06-01",
               parents=["animal"])
        ratify(store, "decision:type-dog-v2", T("dog"), valid_from="2026-06-01", parents=["pet"])
        type_cache.CACHE.clear()

        def dog(day):
            res = get(store, as_of=day)[1]
            return res["as_of"], {r["name"]: r for r in res["types"]}["dog"]

        assert dog("2025-12-31") == ("2025-12-31", {"id": T("dog"), "name": "dog", "status": "proposed"})
        assert dog("2026-01-01")[1]["parents"] == ["animal"]
        assert dog("2026-05-31")[1]["parents"] == ["animal"]
        assert dog("2026-06-01")[1]["parents"] == ["pet"]
        owl_before = Graph().parse(data=get(store, format="owl", as_of="2026-05-31")[1]["text"], format="turtle")
        owl_on = Graph().parse(data=get(store, format="owl", as_of="2026-06-01")[1]["text"], format="turtle")
        assert (D.dog, RDFS.subClassOf, D.animal) in owl_before and (D.dog, RDFS.subClassOf, D.pet) not in owl_before
        assert (D.dog, RDFS.subClassOf, D.pet) in owl_on and (D.dog, RDFS.subClassOf, D.animal) not in owl_on


    def test_a_type_whose_decision_ended_is_listed_as_ended(self, store):  # noqa: F811
        write(store, [policy(), tconcept("cat"), tconcept("future")], [])
        ratify(store, "decision:type-cat", T("cat"), valid_from="2026-01-01", valid_until="2026-03-01")
        ratify(store, "decision:type-future", T("future"), valid_from="2027-01-01")
        type_cache.CACHE.clear()

        def status(day, name):
            return {r["name"]: r for r in get(store, as_of=day)[1]["types"]}[name]["status"]

        assert status("2025-12-31", "cat") == "proposed"
        assert status("2026-02-28", "cat") == "ratified"
        assert status("2026-03-01", "cat") == "ended"
        assert status("2026-12-05", "future") == "proposed"
        assert status("2027-01-01", "future") == "ratified"
        for fmt in ("owl", "shacl"):
            Graph().parse(data=get(store, format=fmt, as_of="2026-03-01")[1]["text"], format="turtle")


class TestSurfaces:
    def test_the_proxy_op_is_a_read_open_to_team_viewers(self):
        assert proxy_ops._PROXY_OPS["types-export"] == ("GET", "/types/export")
        assert "types-export" in proxy_ops.team_role_tiers()["viewer"]

    def test_the_mcp_tool_and_cli_reach_the_export_route(self):
        from vinc_mcp import tool_handlers
        from api import cli_parser, cli_tools

        class Bridge:
            owner = OWNER
            calls: list = []

            def request(self, method, path, params=None, body=None, **_):
                self.calls.append((method, path, params))
                return {"ok": True}

        b = Bridge()
        tool_handlers._t_conventions({"types": "owl", "as_of": "2026-06-01", "owner": OWNER}, b)
        tool_handlers._t_conventions({"types": "list", "owner": OWNER}, b)
        assert [(m, p, q["format"], q["as_of"]) for m, p, q in b.calls] == [
            ("GET", "/types/export", "owl", "2026-06-01"), ("GET", "/types/export", "json", None)]
        args = cli_parser.build_parser().parse_args(["conventions", "--types", "shacl", "--as-of", "2026-06-01"])
        name, data, _ = cli_tools.tool_request(args)
        assert name == "vinc_conventions" and data["types"] == "shacl" and data["as_of"] == "2026-06-01"
        for raw in ("2026-01-01x", "2026-01-01T99"):
            b.calls.clear()
            tool_handlers._t_conventions({"types": "list", "as_of": raw, "owner": OWNER}, b)
            assert b.calls[0][2]["as_of"] == raw
            args = cli_parser.build_parser().parse_args(["conventions", "--types", "list", "--as-of", raw])
            assert cli_tools.tool_request(args)[1]["as_of"] == raw


class CountingStore:
    def __init__(self, inner):
        self.inner, self.calls = inner, []

    def run(self, q, params=None):
        self.calls.append(q)
        return self.inner.run(q, params)

    def __getattr__(self, name):
        return getattr(self.inner, name)


class TestListingFields:
    def test_ratified_types_carry_disjoint_entities_and_decisions(self, seeded):
        write(seeded, [entity("entity:alice", "person", types=["person", "employee"]),
                       entity("entity:bob", "person", types=["person", "Person"]),
                       entity("entity:old", "person", types=["person"], valid_until="2026-01-01"),
                       entity("entity:boulder", "rock")])
        ratify(seeded, "decision:type-person-again", T("person"), valid_from="2026-12-04")
        ratify(seeded, "decision:type-person-ended", T("person"), valid_from="2026-01-01", valid_until="2026-12-04")
        type_cache.CACHE.clear()
        by = {r["name"]: r for r in get(seeded, as_of="2026-12-05")[1]["types"]}
        assert by["rock"]["disjoint"] == [T("agent")] and by["agent"]["disjoint"] == [T("rock")]
        assert by["person"]["disjoint"] == []
        assert (by["person"]["entities"], by["employee"]["entities"], by["rock"]["entities"]) == (2, 1, 1)
        assert by["agent"]["entities"] == 0
        assert (by["person"]["decisions"], by["employee"]["decisions"]) == (2, 1)
        assert not {"disjoint", "entities", "decisions"} & set(by["draft"])
        earlier = {r["name"]: r for r in get(seeded, as_of="2026-12-03")[1]["types"]}
        assert earlier["person"]["decisions"] == 2

    def test_the_old_day_counts_entities_that_held_then(self, seeded):
        write(seeded, [entity("entity:old", "person", types=["person"], valid_until="2026-12-04")])
        type_cache.CACHE.clear()
        count = {r["name"]: r.get("entities") for r in get(seeded, as_of="2026-12-03")[1]["types"]}
        later = {r["name"]: r.get("entities") for r in get(seeded, as_of="2026-12-05")[1]["types"]}
        assert count["person"] == 1 and later["person"] == 0

    def test_the_read_budget_does_not_grow_with_types(self, seeded):
        def reads(st):
            type_cache.CACHE.clear()
            counted = CountingStore(st)
            assert get(counted)[0] == 200
            return len(counted.calls), sum("Entity" in q for q in counted.calls)

        base, entity_reads = reads(seeded)
        write(seeded, [tconcept(f"extra{i}") for i in range(6)])
        for i in range(6):
            ratify(seeded, f"decision:type-extra{i}", T(f"extra{i}"))
        write(seeded, [entity(f"entity:e{i}", "person", types=[f"extra{i}"]) for i in range(6)])
        assert reads(seeded) == (base, entity_reads) and entity_reads == 1

    def test_another_owner_counts_nothing_of_ours(self, seeded):
        write(seeded, [entity("entity:alice", "person", types=["person"])])
        seed_other = VincApp.read_type_export(app_for(seeded), {"owner": "user:someone-else"})[1]
        assert seed_other["types"] == []
        assert type_export.entity_counts(seeded, "user:someone-else", "2026-12-05") == {}
        assert type_export.entity_counts(seeded, OWNER, "2026-12-05") == {T("person"): 1}
