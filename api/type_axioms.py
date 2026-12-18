from __future__ import annotations

from dataclasses import dataclass, field

from store import entity_types, pkns

from . import node_schema, type_cache, type_repair
from . import type_contract as tc

DOMAIN = "relation_domain_mismatch"
RANGE = "relation_range_mismatch"
DISJOINT = "entity_disjoint_types"
DIAGNOSE_READS = 16
ENTITY_KEYS = {"Entity": "entity_id", "Concept": "concept_id", "Decision": "decision_id"}


def _name(nid: str, prefix: str) -> str:
    return nid[len(prefix):] if nid.startswith(prefix) else nid


def rules(tax) -> dict:
    out = {}
    for rid, rule in tax.relations.items():
        dom, rng = [], []
        for r in (rid, *rule.get("super_relations", [])):
            sub = tax.relations.get(r, {})
            if sub.get("domain"):
                dom.append(set(sub["domain"]))
            if sub.get("range"):
                rng.append(set(sub["range"]))
        if dom or rng:
            out[_name(rid, tc.RELATION_PREFIX)] = {"domain": dom, "range": rng}
    return out


def classes(tax, names) -> set:
    return tax.memberships({tc.type_id(n) for n in names if isinstance(n, str) and n.strip()})


def mismatches(tax, rule: dict, src, dst) -> list[tuple[str, list]]:
    out = []
    for side, names in (("domain", src), ("range", dst)):
        if names is None:
            continue
        have = classes(tax, names)
        for need in rule.get(side, []):
            if not have & need:
                out.append((side, sorted(_name(t, tc.TYPE_PREFIX) for t in need)))
    return out


def disjoint_pair(tax, names) -> tuple[str, str] | None:
    have = sorted(classes(tax, names))
    for i, a in enumerate(have):
        for b in have[i + 1:]:
            if tax.disjoint_with(a, b):
                return _name(a, tc.TYPE_PREFIX), _name(b, tc.TYPE_PREFIX)
    return None


def _types(row_type, row_types) -> list:
    return entity_types.members(row_types if isinstance(row_types, list) else [], str(row_type or ""))


def diagnose(store, owner: str, as_of: str | None = None) -> tuple[list[dict], str]:
    tax = type_cache.taxonomy(store, owner, as_of=as_of)
    found: list[dict] = []
    checks = rules(tax)
    if checks:
        from store.embedded_schema import _TYPED_PAIRS
        for a, b in _TYPED_PAIRS:
            ka, kb = ENTITY_KEYS[a], ENTITY_KEYS[b]
            ta = ", a.type AS at, a.types AS ats" if a == "Entity" else ""
            tb = ", b.type AS bt, b.types AS bts" if b == "Entity" else ""
            rows = store.run(f"MATCH (a:{a})-[r:TYPED]->(b:{b}) WHERE r.type IN $rels AND a.owner_id = $o "
                             f"RETURN a.{ka} AS x, b.{kb} AS y, r.type AS rel{ta}{tb}",
                             {"rels": sorted(checks), "o": owner}) or []
            for r in rows:
                src = _types(r.get("at"), r.get("ats")) if a == "Entity" else None
                dst = _types(r.get("bt"), r.get("bts")) if b == "Entity" else None
                for side, need in mismatches(tax, checks[r["rel"]], src, dst):
                    row = {"axiom": side, "relation": r["rel"], "expected": need,
                           "nodes": [pkns.strip(str(r["x"])), pkns.strip(str(r["y"]))]}
                    found.append({**row, "repair": type_repair.for_axiom_row(row)})
    if any(tax.disjoint.values()):
        rows = store.run("MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.entity_id AS x, e.type AS t, "
                         "e.types AS ts", {"o": owner}) or []
        for r in rows:
            pair = disjoint_pair(tax, _types(r.get("t"), r.get("ts")))
            if pair:
                row = {"axiom": "disjoint_types", "relation": "types", "expected": list(pair),
                       "nodes": [pkns.strip(str(r["x"]))]}
                found.append({**row, "repair": type_repair.for_axiom_row(row)})
    return found, tax.as_of


@dataclass
class Result:
    nodes: list
    edges: list
    warnings: list = field(default_factory=list)
    refused: int = 0
    repairs: list = field(default_factory=list)


def _id(x) -> str:
    return str(x or "").strip()


def _open(n) -> bool:
    t = _id(n.get("type")) if isinstance(n, dict) else ""
    return bool(t) and t not in node_schema.NODE_MAP


def check(store, nodes: list, edges: list, *, owner: str, refuse: bool) -> Result:
    out = Result(nodes, edges)
    opens = [n for n in nodes if _open(n)]
    typed = [e for e in edges if tc.open_relation(e)]
    if not owner or not (opens or typed):
        return out
    tax = type_cache.taxonomy(store, owner)
    checks = rules(tax)
    disjoint = any(tax.disjoint.values())
    if not disjoint and not (checks and typed):
        return out
    sent = {_id(n.get("id")): n for n in opens}
    names: dict = {}
    need = set()
    for nid, n in sent.items():
        if isinstance(n.get("types"), list):
            names[nid] = entity_types.members(n["types"], _id(n.get("type")))
        else:
            need.add(nid)
    if checks:
        for e in typed:
            if tc.open_relation(e) in checks:
                need |= {_id(e.get("from")), _id(e.get("to"))} - set(names)
    stored = {}
    if need:
        rows = store.run("MATCH (m:Entity) WHERE m.entity_id IN $ids AND m.owner_id = $o "
                         "RETURN m.entity_id AS id, m.type AS t, m.types AS ts",
                         {"ids": [pkns.key(owner, i) for i in sorted(need)], "o": owner}) or []
        stored = {pkns.strip(str(r["id"])): _types(r.get("t"), r.get("ts")) for r in rows}
    for nid in need & set(sent):
        names[nid] = entity_types.members(stored.get(nid, []), _id(sent[nid].get("type")))
    for nid in set(stored) - set(names):
        names[nid] = stored[nid]
    tail = " Refused by this space's type_checks: refuse. Nothing was written for this {}." if refuse else ""
    gone: set[str] = set()
    if disjoint:
        for nid in sorted(sent):
            pair = disjoint_pair(tax, names.get(nid, []))
            if pair:
                out.warnings.append(f"{DISJOINT}: {nid} would be typed into {pair[0]} and {pair[1]}, which are "
                                    "disjoint classes (ancestors included)." + tail.format("node"))
                out.repairs.append(type_repair.make("entity_disjoint_types", "split_entity", [nid],
                                                    nearest=list(pair), alt="retype"))
                if refuse:
                    gone.add(nid)
    if gone:
        out.refused += len(gone)
        out.nodes = [n for n in nodes if _id(n.get("id") if isinstance(n, dict) else "") not in gone]
        edges = [e for e in edges if not (isinstance(e, dict) and (_id(e.get("from")) in gone
                                                                   or _id(e.get("to")) in gone))]
    kept = []
    for e in edges:
        rel = tc.open_relation(e)
        rule = checks.get(rel) if rel else None
        if rule:
            a, b = _id(e.get("from")), _id(e.get("to"))
            bad = mismatches(tax, rule, names.get(a), names.get(b))
            for side, want in bad:
                code, end = (DOMAIN, a) if side == "domain" else (RANGE, b)
                out.warnings.append(f"{code}: {rel} {a}→{b}: {end} has none of the types {', '.join(want)} "
                                    f"that the relation's {side} requires (subtypes count)." + tail.format("edge"))
                out.repairs.append(type_repair.make(code, "add_type", [end], nearest=want, relation=rel,
                                                    alt="drop_edge", edge=[a, b]))
            if bad and refuse:
                out.refused += 1
                continue
        kept.append(e)
    out.edges = kept
    return out
