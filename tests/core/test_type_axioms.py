from __future__ import annotations

import json

import pytest

from api import fragment, neighbors, query as q, space_policy, type_axioms, type_cache
from api import type_contract as tc
from tests.core.test_space_shape_write import env, store  # noqa: F401

OWNER = "user:me"
TYPES = {"agent": ("", {}), "person": ("agent", {}), "org": ("agent", {}),
         "asset": ("", {"disjoint_with": ["agent"]}), "vehicle": ("asset", {}), "truck": ("vehicle", {})}
RELS = {"employs": {"domain": ["org"], "range": ["person"]},
        "drives": {"domain": ["person"], "range": ["vehicle"]},
        "drives_daily": {"sub_relation_of": "drives"},
        "knows": {}}


def _write(st, nodes, edges=(), **kw):
    kw.setdefault("authored", True)
    return fragment.merge_fragment({"owner": OWNER, "nodes": list(nodes), "edges": list(edges)}, store=st, **kw)


def _policy(level):
    return {"id": space_policy.POLICY_ID, "type": "concept", "title": "Space policy",
            "props": {"source": "owner", "deciders": ["owner"], "type_checks": level}}


def _ratify(st, nid, target, props):
    res = _write(st, [{"id": nid, "type": "decision", "title": "Type decision",
                       "props": {"decided_by": "owner", "source": "test", "why": "test",
                                 "valid_from": "2026-06-01", **props}}],
                 [{"from": nid, "to": target, "type": "about"}], ratify_origin="local_owner")
    assert not [w for w in res.get("warnings", []) if "refused" in str(w)], res


def _seed(st, level="warn"):
    nodes = [_policy(level)]
    nodes += [{"id": tc.type_id(n), "type": "concept", "title": n, "props": {"definition": n, **extra}}
              for n, (_, extra) in TYPES.items()]
    nodes += [{"id": tc.relation_id(n), "type": "concept", "title": n, "props": dict(p)} for n, p in RELS.items()]
    _write(st, nodes)
    for n, (parent, _) in TYPES.items():
        _ratify(st, f"decision:type-{n}", tc.type_id(n), {"parents": [parent] if parent else []})
    for n in RELS:
        _ratify(st, f"decision:type-relation-{tc.slug(n)}", tc.relation_id(n), {})
    space_policy._CACHE.clear()
    type_cache.CACHE.clear()


ENTITIES = [{"id": "org:acme", "type": "org", "title": "Acme"},
            {"id": "person:kai", "type": "person", "title": "Kai"},
            {"id": "asset:tr-1", "type": "truck", "title": "Truck one"},
            {"id": "asset:box", "type": "asset", "title": "Box"}]


@pytest.fixture
def seeded(store):  # noqa: F811
    _seed(store)
    _write(store, ENTITIES)
    return store


def _warn(res, code):
    return [w for w in res.get("warnings", []) if str(w).startswith(code)]


def _edge_ids(st, node):
    res = neighbors.neighbors(node, owner=OWNER, store=st)
    return sorted(r["id"] for r in res["neighbors"])


class TestWrite:
    def test_a_fitting_edge_has_no_warning_and_subtypes_count(self, seeded):
        res = _write(seeded, [], [{"from": "org:acme", "to": "person:kai", "type": "employs"},
                                  {"from": "person:kai", "to": "asset:tr-1", "type": "drives"}])
        assert not _warn(res, type_axioms.DOMAIN) and not _warn(res, type_axioms.RANGE)

    def test_warn_keeps_the_edge_and_names_domain_and_range(self, seeded):
        res = _write(seeded, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        assert len(_warn(res, type_axioms.DOMAIN)) == 1 and len(_warn(res, type_axioms.RANGE)) == 1
        assert "org:acme" in _edge_ids(seeded, "person:kai")

    def test_super_relation_domain_applies_to_a_sub_relation(self, seeded):
        res = _write(seeded, [], [{"from": "person:kai", "to": "asset:box", "type": "drives_daily"}])
        assert _warn(res, type_axioms.RANGE) and not _warn(res, type_axioms.DOMAIN)

    def test_refuse_drops_only_the_violating_edge(self, store):  # noqa: F811
        _seed(store, "refuse")
        _write(store, ENTITIES)
        res = _write(store, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"},
                                 {"from": "org:acme", "to": "person:kai", "type": "employs"},
                                 {"from": "person:kai", "to": "org:acme", "type": "knows"}])
        assert all("Refused by this space's type_checks: refuse" in w for w in _warn(res, type_axioms.DOMAIN))
        rows = store.run("MATCH (a:Entity)-[r:TYPED]->(b:Entity) WHERE a.owner_id = $o "
                         "RETURN a.entity_id AS a, r.type AS t", {"o": OWNER})
        assert sorted((tc._id(r["a"]), r["t"]) for r in rows) == [("org:acme", "employs"), ("person:kai", "knows")]

    def test_entity_in_two_disjoint_classes_warns_then_refuses(self, store):  # noqa: F811
        _seed(store, "warn")
        res = _write(store, [{"id": "x:robo", "type": "truck", "types": ["truck", "person"], "title": "Robo"}])
        assert _warn(res, type_axioms.DISJOINT)
        assert "asset" in _warn(res, type_axioms.DISJOINT)[0] and "agent" in _warn(res, type_axioms.DISJOINT)[0]
        _write(store, [_policy("refuse")])
        space_policy._CACHE.clear()
        res = _write(store, [{"id": "x:robo2", "type": "truck", "types": ["truck", "org"], "title": "Robo two"}])
        assert _warn(res, type_axioms.DISJOINT)
        assert not store.run("MATCH (e:Entity) WHERE e.title = 'Robo two' RETURN e.entity_id AS x")

    def test_unauthored_write_keeps_the_data_and_warns(self, store):  # noqa: F811
        _seed(store, "refuse")
        _write(store, ENTITIES)
        res = _write(store, [{"id": "x:robo", "type": "truck", "types": ["truck", "person"], "title": "Robo"}],
                     [{"from": "person:kai", "to": "org:acme", "type": "employs"}], authored=False)
        assert _warn(res, type_axioms.DISJOINT) and _warn(res, type_axioms.DOMAIN)
        assert "Refused" not in json.dumps(_warn(res, type_axioms.DOMAIN))
        assert "org:acme" in _edge_ids(store, "person:kai")
        assert store.run("MATCH (e:Entity) WHERE e.title = 'Robo' RETURN e.entity_id AS x")


class TestDiagnose:
    def test_reports_domain_range_and_disjoint(self, seeded):
        _write(seeded, [{"id": "x:robo", "type": "truck", "types": ["truck", "person"], "title": "Robo"}],
               [{"from": "person:kai", "to": "org:acme", "type": "employs"},
                {"from": "org:acme", "to": "person:kai", "type": "employs"}])
        res = q.axiom_diagnosis(owner=OWNER, store=seeded)
        got = sorted((v["axiom"], v["relation"], tuple(v["nodes"])) for v in res["violations"])
        assert got == [("disjoint_types", "types", ("x:robo",)),
                       ("domain", "employs", ("person:kai", "org:acme")),
                       ("range", "employs", ("person:kai", "org:acme"))]
        assert res["counts"]["employs.domain"] == 1

    def test_as_of_before_the_taxonomy_reports_nothing(self, seeded):
        _write(seeded, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        assert q.axiom_diagnosis(owner=OWNER, store=seeded)["counts"].get("employs.domain") == 1
        old = q.axiom_diagnosis(owner=OWNER, store=seeded, as_of="2026-01-01")
        assert old["types_as_of"] == "2026-01-01" and "employs.domain" not in old["counts"]

    def test_diagnose_reads_within_a_fixed_budget(self, seeded):
        _write(seeded, [{"id": f"person:p{i}", "type": "person", "title": f"P{i}"} for i in range(30)],
               [{"from": f"person:p{i}", "to": "org:acme", "type": "employs"} for i in range(30)])
        calls = []
        real = seeded.run

        def run(query, params=None, *a, **kw):
            calls.append(query)
            return real(query, params, *a, **kw)
        type_cache.CACHE.clear()
        seeded.run = run
        try:
            found, _ = type_axioms.diagnose(seeded, OWNER)
        finally:
            seeded.run = real
        assert len([v for v in found if v["axiom"] == "domain"]) == 30
        assert len(calls) <= type_axioms.DIAGNOSE_READS, calls

    def test_write_check_reads_once_beyond_the_cached_taxonomy(self, seeded):
        type_cache.taxonomy(seeded, OWNER)
        calls = []
        real = seeded.run

        def run(query, params=None, *a, **kw):
            calls.append(query)
            return real(query, params, *a, **kw)
        seeded.run = run
        try:
            type_axioms.check(seeded, [], [{"from": f"person:kai", "to": f"org:acme", "type": "employs"}] * 20,
                              owner=OWNER, refuse=False)
        finally:
            seeded.run = real
        assert len([c for c in calls if "MATCH (m:Entity)" in c]) == 1 and len(calls) <= 6, calls

    def test_plain_writes_read_nothing_for_axioms(self, seeded):
        calls = []
        seeded_run = seeded.run
        seeded.run = lambda *a, **kw: calls.append(a) or seeded_run(*a, **kw)
        try:
            type_axioms.check(seeded, [{"id": "concept:x", "type": "concept", "title": "x"}],
                              [{"from": "concept:x", "to": "concept:y", "type": "relates_to"}],
                              owner=OWNER, refuse=True)
        finally:
            seeded.run = seeded_run
        assert calls == []


class TestNoMembership:
    def test_no_read_infers_a_type_from_domain_or_range(self, seeded):
        _write(seeded, [{"id": "thing:a", "type": "gadget", "title": "A"},
                        {"id": "thing:b", "type": "gadget", "title": "B"}],
               [{"from": "thing:a", "to": "thing:b", "type": "employs"}])
        for etype in ("org", "person", "agent"):
            for node in ("thing:a", "thing:b"):
                res = neighbors.neighbors(node, owner=OWNER, store=seeded, entity_type=etype, infer=True)
                assert res["neighbors"] == [], (etype, node)
                res = neighbors.neighbors(node, owner=OWNER, store=seeded, entity_type=etype,
                                          rel_type="employs", infer=True)
                assert res["neighbors"] == [], (etype, node)
        rows = seeded.run("MATCH (e:Entity) WHERE e.title IN ['A', 'B'] RETURN e.types AS ts")
        assert all(list(r["ts"]) == ["gadget"] for r in rows)
        found, _ = type_axioms.diagnose(seeded, OWNER)
        assert {v["axiom"] for v in found if v["nodes"] == ["thing:a", "thing:b"]} == {"domain", "range"}
