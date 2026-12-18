from __future__ import annotations

from typing import NamedTuple

from . import node_schema

SEMANTIC_KINDS = ("concept", "decision")
PAGE_KINDS = ("concept", "decision", "record", "episode")
WIKI_EDGES = ("relates_to", "prerequisite_of", "derives_from", "inherits_from")
RECORD_SELF_EDGES = ("relates_to", "derives_from")
CONNECTS_EDGE = "connects_via"
RETURNS_TO_EDGE = "returns_to"
EDGE_TYPES = frozenset(node_schema.CC_EDGES) | frozenset(node_schema.EC_EDGES) | {
    CONNECTS_EDGE, node_schema.SUPERSEDES_EDGE}

TYPED, CONNECTS, SUPERSEDES, ABOUT, SEMANTIC, RECORD, RECORD_RELATION = (
    "typed", "connects", "supersedes", "about", "semantic", "record", "record_relation")


class EdgeRoute(NamedTuple):
    route: str
    wiki: bool = False


class EdgeRefusal(NamedTuple):
    reason: str


def is_open_kind(kind: str) -> bool:
    return bool(kind) and kind not in node_schema.NODE_MAP


def edge_route(src_kind: str, dst_kind: str, edge_type: str, *,
               wiki: bool = False) -> EdgeRoute | EdgeRefusal:
    st, dt, etype = src_kind, dst_kind, edge_type
    if (is_open_kind(st) and (is_open_kind(dt) or dt in SEMANTIC_KINDS)) or (
            st in SEMANTIC_KINDS and is_open_kind(dt)):
        return EdgeRoute(TYPED)
    if etype not in EDGE_TYPES:
        return EdgeRefusal("unsupported_type")
    if etype == RETURNS_TO_EDGE and (st != "concept" or dt != "concept"):
        return EdgeRefusal("returns_to_pair")
    if etype == CONNECTS_EDGE:
        if st != "bridge" or dt not in SEMANTIC_KINDS:
            return EdgeRefusal("connects_pair")
        return EdgeRoute(CONNECTS)
    if etype == node_schema.SUPERSEDES_EDGE:
        if st != dt or st not in node_schema.SUPERSEDES_KINDS:
            return EdgeRefusal("supersedes_pair")
        return EdgeRoute(SUPERSEDES)
    if etype in node_schema.EC_EDGES:
        if st not in ("episode", "decision") or dt not in (PAGE_KINDS if wiki else SEMANTIC_KINDS):
            return EdgeRefusal("about_pair")
        return EdgeRoute(ABOUT)
    wiki_pair = etype in WIKI_EDGES and st in PAGE_KINDS and dt in PAGE_KINDS and wiki
    if wiki_pair or (st in SEMANTIC_KINDS and dt in SEMANTIC_KINDS):
        if etype == "relates_to" and "decision" in (st, dt) and not wiki_pair:
            return EdgeRefusal("relates_to_decision")
        return EdgeRoute(SEMANTIC, wiki_pair)
    if st == dt == "record" and etype in RECORD_SELF_EDGES:
        return EdgeRoute(RECORD_RELATION)
    if st == "record" and dt in SEMANTIC_KINDS:
        return EdgeRoute(RECORD)
    return EdgeRefusal("disallowed_pair")
