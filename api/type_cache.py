from __future__ import annotations

import datetime
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from store import pkns

from . import type_activation
from . import type_contract as tc

LIMIT = 64


@dataclass
class Rows:
    concepts: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    created: dict = field(default_factory=dict)


@dataclass
class Taxonomy:
    as_of: str
    types: frozenset
    parents: dict
    supertypes: dict
    subtypes: dict
    disjoint: dict
    relations: dict
    definitions: dict

    def memberships(self, asserted) -> set:
        out = set()
        for t in asserted:
            if t in self.types:
                out.add(t)
                out |= self.supertypes.get(t, set())
        return out

    def expand(self, t: str) -> set:
        return {t, *self.subtypes.get(t, set())} if t in self.types else set()

    def rewrite(self, rel: str) -> dict:
        return self.relations.get(rel, {})

    def disjoint_with(self, a: str, b: str) -> bool:
        return b in self.disjoint.get(a, set())


_day = tc._day
valid_at = tc.valid_at
_validity = tc._validity


def read(store, owner: str) -> Rows:
    out = Rows()
    for prefix in (tc.TYPE_PREFIX, tc.RELATION_PREFIX):
        rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id STARTS WITH $p "
                         "RETURN c.concept_id AS id, c.props AS p", {"o": owner, "p": pkns.key(owner, prefix)}) or []
        for r in rows:
            out.concepts[tc._id(r.get("id"))] = tc._props(r.get("p"))
    rows = store.run("MATCH (a:Concept)-[:INHERITS_FROM]->(b:Concept) WHERE a.owner_id = $o AND b.owner_id = $o "
                     "AND a.concept_id STARTS WITH $p AND b.concept_id STARTS WITH $p "
                     "RETURN a.concept_id AS a, b.concept_id AS b",
                     {"o": owner, "p": pkns.key(owner, tc.TYPE_PREFIX)}) or []
    out.edges = [(tc._id(r.get("a")), tc._id(r.get("b"))) for r in rows]
    rows = store.run("MATCH (d:Decision)-[:ABOUT]->(c:Concept) WHERE d.owner_id = $o AND c.owner_id = $o "
                     "AND d.decision_id STARTS WITH $d "
                     "RETURN d.decision_id AS d, c.concept_id AS c, d.props AS p, "
                     "d.valid_from_date AS vf, d.valid_until_date AS vu",
                     {"o": owner, "d": pkns.key(owner, tc.DECISION_PREFIX)}) or []
    out.decisions = [(tc._id(r.get("d")), tc._id(r.get("c")), _validity(tc._props(r.get("p")), r)) for r in rows]
    out.created = type_activation.read(store, owner)
    return out


def stamp(store, owner: str) -> tuple:
    parts = []
    for label, key, prefix in (("Decision", "decision_id", tc.DECISION_PREFIX),
                               ("Concept", "concept_id", tc.TYPE_PREFIX),
                               ("Concept", "concept_id", tc.RELATION_PREFIX)):
        rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.{key} STARTS WITH $p "
                         "RETURN count(n) AS n, max(n.updated_at) AS u, sum(n.rev) AS r",
                         {"o": owner, "p": pkns.key(owner, prefix)}) or [{}]
        parts.append((rows[0].get("n"), rows[0].get("u"), rows[0].get("r")))
    rows = store.run("MATCH (a:Concept)-[e:INHERITS_FROM]->(b:Concept) WHERE a.owner_id = $o "
                     "AND a.concept_id STARTS WITH $p RETURN count(e) AS n",
                     {"o": owner, "p": pkns.key(owner, tc.TYPE_PREFIX)}) or [{}]
    parts.append(rows[0].get("n"))
    parts.append(type_activation.stamp(store, owner))
    return tuple(parts)


def _closure(graph: dict, nid: str) -> set:
    return tc.ancestors(graph, nid)


def _parent_names(props: dict) -> set | None:
    if "parents" not in props:
        return None
    return tc._names(props, "parents")


def compile_rows(rows: Rows, as_of: str | None = None) -> Taxonomy:
    day = _day(as_of) or datetime.date.today().isoformat()
    live: dict = {}
    for _, target, props in rows.decisions:
        if tc.is_vocab_id(target) and valid_at(props, day):
            live.setdefault(target, []).append(props)
    for target, props in rows.created.items():
        if valid_at(props, day):
            live.setdefault(target, []).append({k: v for k, v in props.items() if k != "parents"})
    types = frozenset(t for t in live if tc.is_type_id(t) and t in rows.concepts)
    rels = {r for r in live if tc.is_relation_id(r) and r in rows.concepts}
    edge_parents: dict = {}
    for a, b in rows.edges:
        edge_parents.setdefault(a, set()).add(b)
    parents: dict = {}
    for t in types:
        declared = [p for p in (_parent_names(d) for d in live[t]) if p is not None]
        chosen = set().union(*declared) if declared else edge_parents.get(t, set())
        parents[t] = {p for p in chosen if p in types and p != t}
    supertypes = {t: _closure(parents, t) for t in types}
    subtypes: dict = {t: set() for t in types}
    for t, ups in supertypes.items():
        for u in ups:
            subtypes[u].add(t)
    disjoint: dict = {t: set() for t in types}
    for a in types:
        for b in tc._names(rows.concepts.get(a, {}), "disjoint_with"):
            if b not in types:
                continue
            for x in {a, *subtypes[a]}:
                for y in {b, *subtypes[b]}:
                    disjoint[x].add(y)
                    disjoint[y].add(x)
    relations = _relations(rows, rels, types)
    definitions = {t: rows.concepts.get(t, {}) for t in (*types, *rels)}
    return Taxonomy(day, types, parents, supertypes, subtypes, disjoint, relations, definitions)


def _relation_ref(value) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    return value if tc.is_relation_id(value) else tc.relation_id(value)


def _relations(rows: Rows, rels: set, types: frozenset) -> dict:
    sup = {r: _relation_ref(rows.concepts[r].get("sub_relation_of")) for r in rels}
    sup = {r: s for r, s in sup.items() if s in rels and s != r}
    up = {r: {s} for r, s in sup.items()}
    out = {}
    for r in sorted(rels):
        p = rows.concepts[r]
        inverse = _relation_ref(p.get("inverse_of"))
        if inverse not in rels:
            inverse = next((o for o in sorted(rels) if _relation_ref(rows.concepts[o].get("inverse_of")) == r), "")
        transitive = p.get("transitive") not in (None, False)
        depth = p.get("max_depth") if transitive and type(p.get("max_depth")) is int else None
        out[r] = {"sub_relations": sorted(x for x in rels if r in _closure(up, x)),
                  "super_relations": sorted(_closure(up, r)),
                  "inverse": inverse or None,
                  "symmetric": p.get("symmetric") is True,
                  "transitive": transitive,
                  "max_depth": depth,
                  "domain": sorted(t for t in tc._names(p, "domain") if t in types),
                  "range": sorted(t for t in tc._names(p, "range") if t in types)}
    return out


class Cache:
    def __init__(self, limit: int = LIMIT):
        self._lock = threading.Lock()
        self._items: OrderedDict = OrderedDict()
        self._limit = limit
        self.rebuilds = 0

    def get(self, store, owner: str, *, space: str = "", as_of: str | None = None) -> Taxonomy:
        day = _day(as_of) or datetime.date.today().isoformat()
        key = (space or str(getattr(store, "space_id", "") or ""), owner, day)
        current = stamp(store, owner)
        with self._lock:
            hit = self._items.get(key)
            if hit is not None and hit[0] == current:
                self._items.move_to_end(key)
                return hit[1]
        tax = compile_rows(read(store, owner), day)
        with self._lock:
            self.rebuilds += 1
            self._items[key] = (current, tax)
            self._items.move_to_end(key)
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
        return tax

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


CACHE = Cache()


def taxonomy(store, owner: str, *, space: str = "", as_of: str | None = None) -> Taxonomy:
    return CACHE.get(store, owner, space=space, as_of=as_of)
