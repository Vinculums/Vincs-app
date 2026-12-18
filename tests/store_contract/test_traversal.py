from __future__ import annotations

import pytest

from store import pkns
from store.backend import Seed

S = Seed("Concept", "s")
DEPTH1 = {"a", "y", "z", "h"}
DEPTH2 = DEPTH1 | {"b", "c", "x1", "x2", "x3"}


def ids(rows):
    return {r["id"] for r in rows}


def test_reach_by_depth_excludes_the_seed_and_other_owners(store, requires):
    requires("reach")
    assert ids(store.reach(S, 1, target_labels=("Concept",), owner="u")) == DEPTH1
    assert ids(store.reach(S, 2, target_labels=("Concept",), owner="u")) == DEPTH2
    assert ids(store.reach(S, 4, target_labels=("Concept",), owner="u")) == DEPTH2


def test_reach_without_owner_crosses_owners(store, requires):
    requires("reach")
    if pkns.enabled():
        return
    assert "vs" in ids(store.reach(S, 1, target_labels=("Concept",)))


def test_reach_with_depth_gives_the_bfs_layer(store, requires):
    requires("reach")
    rows = store.reach(S, 3, target_labels=("Concept",), with_depth=True, owner="u")
    hops = {r["id"]: r["hops"] for r in rows}
    assert hops == {**{k: 1 for k in DEPTH1}, **{k: 2 for k in DEPTH2 - DEPTH1}}


def test_trail_returns_to_the_seed_only_when_asked(store, requires):
    requires("reach")
    trail = ids(store.reach(S, 4, target_labels=("Concept",), semantics="trail",
                            include_seed=True, owner="u"))
    assert "s" in trail
    assert trail - {"s"} == DEPTH2
    assert "s" not in ids(store.reach(S, 4, target_labels=("Concept",), owner="u"))


def test_reach_with_typed_rels_and_several_labels(store, requires):
    requires("reach")
    assert ids(store.reach(S, 2, rels=("PREREQUISITE_OF",), target_labels=("Concept",),
                           owner="u")) == set()
    assert ids(store.reach(S, 1, target_labels=("Concept", "Entity", "Decision"),
                           owner="u")) == DEPTH1


def test_neighbors_is_one_hop(store, requires):
    requires("neighbors")
    assert ids(store.neighbors(S, target_labels=("Concept",), owner="u")) == DEPTH1


def test_path_returns_every_shortest_path_with_ties(store, requires):
    requires("path")
    rows = store.path(S, Seed("Concept", "c"), rels=("RELATED_TO",), max_depth=6, owner="u")
    seqs = sorted(tuple(n["concept_id"] for n in r["ns"]) for r in rows)
    assert seqs == [("s", "y", "c"), ("s", "z", "c")]
    assert {r["len"] for r in rows} == {2}


def test_path_beyond_depth_is_empty(store, requires):
    requires("path")
    assert store.path(S, Seed("Concept", "x1"), rels=("RELATED_TO",), max_depth=1,
                      owner="u") == []


def test_reach_plans_run_through_the_traversal_family(store, requires, monkeypatch):
    requires("reach", "path")
    from api import graph_read, paths
    from store.querybase import execute
    seen = []
    real = type(store).reach_query
    monkeypatch.setattr(type(store), "reach_query",
                        lambda self, *a, **k: seen.append(a) or real(self, *a, **k))
    plan = graph_read.subgraph_ids_plan("s", depth=2, owner="u")
    assert ids(execute(plan, store=store)["rows"]) == DEPTH2
    _op, args, kw = plan.traversal
    assert ids(store.run(*store.reach_query(*args, **kw))) == DEPTH2
    assert seen
    rows = execute(paths.shortest_path_plan("s", "c", owner="u"), store=store)["rows"]
    assert {r["len"] for r in rows} == {2}


def test_a_plan_rendered_for_embedded_runs_raw(store, request):
    if store.contract_engine != "embedded":
        request.applymarker(pytest.mark.xfail(
            strict=True, reason="plan.cypher holds the embedded traversal dialect; other engines "
                                "take traversal plans through reach_query"))
    from api import graph_read
    plan = graph_read.subgraph_ids_plan("s", depth=2, owner="u")
    assert ids(store.run(plan.cypher, plan.params)) == DEPTH2


B = Seed("Entity", "bldg")


def test_reach_follows_only_the_named_edge_type_in_the_asked_direction(store, requires):
    requires("reach")
    rows = store.reach(B, 6, rels=("TYPED",), target_labels=("Entity",), edge_types=("located_in",),
                       direction="in", with_depth=True, owner="u")
    assert {r["id"]: r["hops"] for r in rows} == {"floor": 1, "room": 2, "desk": 3, "lamp": 4}
    assert ids(store.reach(B, 6, rels=("TYPED",), target_labels=("Entity",),
                           edge_types=("located_in",), direction="out", owner="u")) == set()


def test_reach_depth_bounds_the_typed_recursion(store, requires):
    requires("reach")
    assert ids(store.reach(B, 2, rels=("TYPED",), target_labels=("Entity",), edge_types=("located_in",),
                           direction="in", owner="u")) == {"floor", "room"}


def test_reach_type_predicate_filters_targets_not_the_walk(store, requires):
    requires("reach")
    rows = store.reach(B, 6, rels=("TYPED",), target_labels=("Entity",), edge_types=("located_in",),
                       target_types=("desk", "lamp"), direction="in", with_depth=True, owner="u")
    assert {r["id"]: r["hops"] for r in rows} == {"desk": 3, "lamp": 4}


def test_reach_with_several_edge_types_uses_the_shortest_path(store, requires):
    requires("reach")
    rows = store.reach(B, 6, rels=("TYPED",), target_labels=("Entity",), edge_types=("located_in", "near"),
                       target_types=("lamp",), direction="in", with_depth=True, owner="u")
    assert {r["id"]: r["hops"] for r in rows} == {"lamp": 2}


def test_reach_refuses_an_unsafe_type_name(store, requires):
    requires("reach")
    with pytest.raises(ValueError):
        store.reach(B, 2, rels=("TYPED",), target_labels=("Entity",), edge_types=("x') OR true //",),
                    owner="u")
