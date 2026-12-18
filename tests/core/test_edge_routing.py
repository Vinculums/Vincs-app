from __future__ import annotations

import itertools

import pytest

from api import edge_routing as er
from api import fragment, node_schema

LEGACY = ("record", "concept", "domain", "bridge", "episode", "decision")
OPEN = ("person", "place")
KINDS = LEGACY + OPEN + ("",)
SEM = ("concept", "decision")
PAGE = ("concept", "decision", "record", "episode")
LINEAGE = ("prerequisite_of", "derives_from", "inherits_from")
WIRE = ("relates_to", *LINEAGE, "returns_to", "about", "connects_via", "supersedes")
TYPES = WIRE + ("", "cites")


def _allowed(wiki: bool) -> dict[tuple[str, str, str], er.EdgeRoute]:
    table: dict[tuple[str, str, str], er.EdgeRoute] = {}
    for kind in ("record", "decision", "concept"):
        table["supersedes", kind, kind] = er.EdgeRoute("supersedes")
    for dst in SEM:
        table["connects_via", "bridge", dst] = er.EdgeRoute("connects")
    for src, dst in itertools.product(("episode", "decision"), PAGE if wiki else SEM):
        table["about", src, dst] = er.EdgeRoute("about")
    table["returns_to", "concept", "concept"] = er.EdgeRoute("semantic")
    table["relates_to", "concept", "concept"] = er.EdgeRoute("semantic")
    for etype in LINEAGE:
        for src, dst in itertools.product(SEM, SEM):
            table[etype, src, dst] = er.EdgeRoute("semantic")
    for etype in ("relates_to", *LINEAGE):
        for dst in SEM:
            table[etype, "record", dst] = er.EdgeRoute("record")
        if etype in ("relates_to", "derives_from"):
            table[etype, "record", "record"] = er.EdgeRoute("record_relation")
        if wiki:
            for src, dst in itertools.product(PAGE, PAGE):
                table[etype, src, dst] = er.EdgeRoute("semantic", True)
    for etype, src, dst in itertools.product(TYPES, OPEN, OPEN):
        table[etype, src, dst] = er.EdgeRoute("typed")
    for etype, src, dst in itertools.product(TYPES, OPEN, SEM):
        table[etype, src, dst] = er.EdgeRoute("typed")
    for etype, src, dst in itertools.product(TYPES, SEM, OPEN):
        table[etype, src, dst] = er.EdgeRoute("typed")
    return table


def _refusal(etype: str, src: str, dst: str) -> str:
    if etype not in WIRE:
        return "unsupported_type"
    if etype in ("returns_to", "connects_via", "supersedes", "about"):
        return {"returns_to": "returns_to_pair", "connects_via": "connects_pair",
                "supersedes": "supersedes_pair", "about": "about_pair"}[etype]
    if etype == "relates_to" and src in SEM and dst in SEM:
        return "relates_to_decision"
    return "disallowed_pair"


CASES = [(etype, src, dst, wiki)
         for wiki in (False, True)
         for etype, src, dst in itertools.product(TYPES, KINDS, KINDS)]


@pytest.mark.parametrize("etype,src,dst,wiki", CASES)
def test_every_pair_routes_or_refuses_as_the_table_says(etype, src, dst, wiki):
    want = _allowed(wiki).get((etype, src, dst)) or er.EdgeRefusal(_refusal(etype, src, dst))
    assert er.edge_route(src, dst, etype, wiki=wiki) == want


def test_the_wire_types_are_the_edge_types():
    assert set(WIRE) == er.EDGE_TYPES == set(fragment._EDGE_TYPES)


def test_the_table_reaches_every_route_and_every_refusal():
    seen = {er.edge_route(src, dst, etype, wiki=wiki) for etype, src, dst, wiki in CASES}
    assert {r.route for r in seen if isinstance(r, er.EdgeRoute)} == {
        "typed", "connects", "supersedes", "about", "semantic", "record", "record_relation"}
    refusals = {r.reason for r in seen if isinstance(r, er.EdgeRefusal)}
    assert refusals == {"unsupported_type", "returns_to_pair", "connects_pair", "supersedes_pair",
                        "about_pair", "relates_to_decision", "disallowed_pair"}
    assert refusals <= set(fragment._REFUSAL_WARNINGS)


def test_wiki_off_is_the_default():
    assert er.edge_route("record", "episode", "relates_to") == er.EdgeRefusal("disallowed_pair")
    assert er.edge_route("record", "episode", "relates_to", wiki=True) == er.EdgeRoute(
        "semantic", True)


def test_an_open_kind_is_a_nonempty_kind_without_a_table():
    assert [k for k in KINDS if er.is_open_kind(k)] == list(OPEN)


def test_one_open_end_is_not_enough_for_non_semantic_kinds():
    assert er.edge_route("person", "record", "relates_to") == er.EdgeRefusal("disallowed_pair")
    assert er.edge_route("record", "person", "cites") == er.EdgeRefusal("unsupported_type")
    assert er.edge_route("person", "concept", "relates_to") == er.EdgeRoute("typed")
    assert er.edge_route("concept", "person", "cites") == er.EdgeRoute("typed")
    assert er.edge_route("decision", "person", "decided_by") == er.EdgeRoute("typed")


def test_a_decision_about_an_entity_routes_to_typed_for_every_about_type():
    for etype in node_schema.EC_EDGES:
        for dst in OPEN:
            assert er.edge_route("decision", dst, etype) == er.EdgeRoute("typed")
            assert er.edge_route("decision", dst, etype, wiki=True) == er.EdgeRoute("typed")
    assert er.edge_route("decision", "person", "decided_by") == er.EdgeRoute("typed")
    assert er.edge_route("concept", "person", "about") == er.EdgeRoute("typed")
