from __future__ import annotations

import pytest

from api import fragment, query as q, space_policy, type_axioms, type_cache, type_repair
from api import type_contract as tc
from store import pkns
from tests.core.test_space_shape_write import env, store  # noqa: F401
from tests.core.test_type_axioms import ENTITIES, OWNER, _policy, _seed, _warn, _write


@pytest.fixture
def seeded(store):  # noqa: F811
    _seed(store)
    _write(store, ENTITIES)
    return store


def _repairs(res, finding):
    return [r for r in res.get("repairs", []) if r["finding"] == finding]


def _clear():
    space_policy._CACHE.clear()
    type_cache.CACHE.clear()


def _no_ratify(rep):
    assert rep["action"] in type_repair.ACTIONS
    assert "ratif" not in rep["action"] or rep["action"] == "ratify_in_app"
    if "propose_type" in (rep["action"], rep.get("alt")):
        assert rep["then"] == "ratify_in_app"


class TestWritePath:
    def test_a_first_use_type_is_active_and_carries_no_ratify_repair(self, seeded):
        res = _write(seeded, [{"id": "person:ada", "type": "persn", "title": "Ada"}])
        assert not _warn(res, "unratified_type") and not _repairs(res, "unratified_type")
        for r in res.get("repairs", []):
            _no_ratify(r)
            assert tc.type_id("persn") not in r["ids"]

    def test_a_far_first_use_type_is_active_without_a_repair(self, seeded):
        res = _write(seeded, [{"id": "x:z", "type": "zzqqxx", "title": "Z"}])
        assert not [r for r in res.get("repairs", []) if tc.type_id("zzqqxx") in r["ids"]]

    def test_domain_and_range_add_the_type_and_that_clears_them(self, seeded):
        res = _write(seeded, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        dom = _repairs(res, type_axioms.DOMAIN)[0]
        rng = _repairs(res, type_axioms.RANGE)[0]
        assert (dom["action"], dom["ids"], dom["nearest"]) == ("add_type", ["person:kai"], ["org"])
        assert (rng["action"], rng["ids"], rng["nearest"]) == ("add_type", ["org:acme"], ["person"])
        assert dom["alt"] == "drop_edge" and dom["edge"] == ["person:kai", "org:acme"]
        _write(seeded, [{"id": "person:kai", "type": "person", "types": ["person", "org"], "title": "Kai"},
                        {"id": "org:acme", "type": "org", "types": ["org", "person"], "title": "Acme"}])
        _clear()
        again = _write(seeded, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        assert not _repairs(again, type_axioms.DOMAIN) and not _repairs(again, type_axioms.RANGE)

    def test_disjoint_entity_splits_and_retyping_clears_it(self, seeded):
        res = _write(seeded, [{"id": "x:robo", "type": "truck", "types": ["truck", "person"], "title": "Robo"}])
        rep = _repairs(res, type_axioms.DISJOINT)[0]
        assert (rep["action"], rep["ids"], rep["alt"]) == ("split_entity", ["x:robo"], "retype")
        assert sorted(rep["nearest"]) == ["agent", "asset"]
        again = _write(seeded, [{"id": "x:robo", "type": "truck", "types": ["truck"], "title": "Robo"}])
        assert not _repairs(again, type_axioms.DISJOINT)

    def test_refused_type_decision_says_ratify_in_app(self, seeded):
        res = _write(seeded, [{"id": "decision:type-gadget", "type": "decision", "title": "Gadget",
                               "props": {"decided_by": "owner", "source": "t", "why": "t"}}],
                     [{"from": "decision:type-gadget", "to": tc.type_id("gadget"), "type": "about"}])
        reps = [r for r in res.get("repairs", []) if "decision:type-gadget" in r["ids"]]
        assert reps
        for r in reps:
            _no_ratify(r)
            assert "ratify_in_app" in (r["action"], r.get("then"))

    def test_type_cycle_drops_the_edge(self, seeded):
        res = _write(seeded, [], [{"from": tc.type_id("agent"), "to": tc.type_id("agent"),
                                   "type": "inherits_from"}])
        rep = _repairs(res, "type_cycle")[0]
        assert rep["action"] == "drop_edge" and rep["ids"] == [tc.type_id("agent")] * 2

    def test_refuse_mode_still_writes_a_first_use_type(self, store):  # noqa: F811
        _seed(store, "refuse")
        res = _write(store, [{"id": "person:bo", "type": "persn", "title": "Bo"}])
        assert not _repairs(res, "unratified_type") and not res.get("skipped")

    def test_warning_text_is_unchanged(self, seeded):
        res = _write(seeded, [], [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        for w in _warn(res, type_axioms.DOMAIN):
            assert "repair" not in w

    def test_identical_relation_repairs_collapse_and_warnings_cap(self, seeded):
        n = type_repair.MAX_REPAIRS + 20
        nodes = ([{"id": f"person:p{i}", "type": "person", "title": f"P{i}"} for i in range(n)]
                 + [{"id": f"org:o{i}", "type": "org", "title": f"O{i}"} for i in range(n)])
        edges = [{"from": f"person:p{i}", "to": f"org:o{i}", "type": "employs"} for i in range(n)]
        res = _write(seeded, nodes, edges)
        dom = _repairs(res, type_axioms.DOMAIN)
        rng = _repairs(res, type_axioms.RANGE)
        assert len(dom) == 1 and len(rng) == 1
        assert dom[0]["ids"] == [f"person:p{i}" for i in range(n)]
        assert rng[0]["ids"] == [f"org:o{i}" for i in range(n)]
        assert "edge" not in dom[0] and "edge" not in rng[0]
        assert "repairs_truncated" not in res
        axiom_warnings = [w for w in res["warnings"]
                          if w.startswith((type_axioms.DOMAIN, type_axioms.RANGE))]
        assert len(axiom_warnings) == type_repair.MAX_REPAIRS
        assert any(w.startswith("type_warnings_truncated:") for w in res["warnings"])

    def test_distinct_repairs_and_warnings_cap_with_truncated_count(self):
        extra = 15
        total = type_repair.MAX_REPAIRS + extra
        reps = [type_repair.make(type_axioms.DOMAIN, "add_type", [f"x:n{i}"], nearest=["person"], relation=f"rel{i}")
                for i in range(total)]
        warns = [f"{type_axioms.DOMAIN}: rel{i}" for i in range(total)]
        kept, truncated, out = type_repair.cap(reps, warns)
        assert len(kept) == type_repair.MAX_REPAIRS and truncated == extra
        assert len([w for w in out if w.startswith(type_axioms.DOMAIN)]) == type_repair.MAX_REPAIRS
        assert any(w.startswith("type_warnings_truncated:") for w in out)


class TestDiagnose:
    def _edge(self, st, rel, a, b):
        a, b = pkns.compose(OWNER, a, normalize=False), pkns.compose(OWNER, b, normalize=False)
        st.run(f"MATCH (a:Concept {{concept_id: $a}}), (b:Concept {{concept_id: $b}}) CREATE (a)-[:{rel}]->(b)",
               {"a": a, "b": b})

    def _drop(self, st, rel, a, b):
        a, b = pkns.compose(OWNER, a, normalize=False), pkns.compose(OWNER, b, normalize=False)
        st.run(f"MATCH (a:Concept {{concept_id: $a}})-[r:{rel}]->(b:Concept {{concept_id: $b}}) DELETE r",
               {"a": a, "b": b})

    def test_every_row_carries_a_repair_and_applying_it_clears_the_row(self, store):  # noqa: F811
        _seed(store)
        _write(store, ENTITIES + [{"id": f"concept:c{i}", "type": "concept", "title": f"C{i}"} for i in range(4)])
        _write(store, [{"id": "x:robo", "type": "truck", "types": ["truck", "person"], "title": "Robo"}],
               [{"from": "person:kai", "to": "org:acme", "type": "employs"}])
        self._edge(store, "SUPERSEDES", "concept:c0", "concept:c0")
        self._edge(store, "SUPERSEDES", "concept:c1", "concept:c2")
        self._edge(store, "SUPERSEDES", "concept:c2", "concept:c1")
        self._edge(store, "RELATED_TO", "concept:c2", "concept:c3")
        self._edge(store, "RELATED_TO", "concept:c3", "concept:c2")
        _write(store, [{"id": "concept:d", "type": "concept", "title": "D", "domain": "x/p"}])
        store.run("MERGE (:Domain {name: $n})", {"n": "y"})
        store.run("MATCH (a:Domain {name: 'y'}), (b:Domain {name: 'x/p'}) CREATE (a)-[:PARENT_OF]->(b)", {})
        rows = q.axiom_diagnosis(owner=OWNER, store=store)["violations"]
        by = {v["axiom"]: v["repair"] for v in rows}
        assert set(by) == {"irreflexive", "asymmetric", "symmetric_stored_twice", "at_most_one_parent",
                           "domain", "range", "disjoint_types"}
        for rep in by.values():
            _no_ratify(rep)
            assert rep["ids"]
        assert by["irreflexive"]["edges"] == [["concept:c0", "concept:c0"]]
        assert by["at_most_one_parent"]["action"] == "drop_edge" and len(by["at_most_one_parent"]["edges"]) == 1
        for axiom in ("irreflexive", "asymmetric", "symmetric_stored_twice"):
            rep = by[axiom]
            for a, b in rep["edges"]:
                self._drop(store, rep["relation"], a, b)
        a, b = by["at_most_one_parent"]["edges"][0]
        store.run("MATCH (a:Domain {name: $a})-[r:PARENT_OF]->(b:Domain {name: $b}) DELETE r", {"a": a, "b": b})
        _write(store, [{"id": "person:kai", "type": "person", "types": ["person", "org"], "title": "Kai"},
                       {"id": "org:acme", "type": "org", "types": ["org", "person"], "title": "Acme"},
                       {"id": "x:robo", "type": "truck", "types": ["truck"], "title": "Robo"}])
        _clear()
        assert q.axiom_diagnosis(owner=OWNER, store=store)["violations"] == []
