# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import difflib
import json
import re
from dataclasses import dataclass, field

from store import entity_types, pkns
from store.schema_file import AxiomError, check_axioms

from . import edge_routing, node_schema, space_policy, space_shape, type_repair

TYPE_PREFIX = "concept:type."
RELATION_PREFIX = "concept:relation."
DECISION_PREFIX = "decision:type-"
RESERVED_TOKEN_PREFIXES = ("doc", "type", "relation")
BUILTIN_KINDS = tuple(node_schema.NODE_MAP)
AXIOM_KEYS = ("symmetric", "asymmetric", "irreflexive", "transitive", "at_most_one", "sub_relation_of")
NEAREST = 3
APP_ONLY = "type_ratification_app_only"
RATIFY_ORIGINS = ("app_session", "local_owner")
MIGRATED_WHY = "existing vocabulary on "


class _SystemMigration(str):
    pass


SYSTEM_MIGRATION = _SystemMigration("system_migration")


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", str(name).strip().lower()).strip("-")


def type_id(name: str) -> str:
    return TYPE_PREFIX + slug(name)


def relation_id(name: str) -> str:
    return RELATION_PREFIX + slug(name)


def is_type_id(nid: str) -> bool:
    return nid.startswith(TYPE_PREFIX) and len(nid) > len(TYPE_PREFIX)


def is_relation_id(nid: str) -> bool:
    return nid.startswith(RELATION_PREFIX) and len(nid) > len(RELATION_PREFIX)


def is_vocab_id(nid: str) -> bool:
    return is_type_id(nid) or is_relation_id(nid)


def is_type_decision(nid: str) -> bool:
    return nid.startswith(DECISION_PREFIX) and len(nid) > len(DECISION_PREFIX)


def reserved_token_prefix(prefix: str) -> bool:
    return str(prefix or "").strip().lower() in RESERVED_TOKEN_PREFIXES


def builtin_typo(raw) -> str:
    if not isinstance(raw, str) or raw in node_schema.NODE_MAP:
        return ""
    low = raw.strip().lower()
    for cand in (low, low[:-1] if low.endswith("s") else low):
        if cand in node_schema.NODE_MAP:
            return cand
    return ""


def _props(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw else {}
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _ended(until) -> bool:
    text = str(until or "").strip()
    return bool(text) and text[:10] <= datetime.date.today().isoformat()


def _day(value) -> str:
    return str(value or "").strip()[:10]


def valid_at(props: dict, day: str) -> bool:
    start, end = _day(props.get("valid_from")), _day(props.get("valid_until"))
    return (not start or start <= day) and (not end or day < end)


def _validity(props: dict, row: dict) -> dict:
    out = dict(props)
    for key, col in (("valid_from", "vf"), ("valid_until", "vu")):
        if not _day(out.get(key)) and row.get(col) is not None:
            out[key] = str(row.get(col))
    return out


def _in_force(props: dict) -> bool:
    return valid_at(props, datetime.date.today().isoformat())


def _id(raw) -> str:
    return pkns.strip(str(raw or ""))


@dataclass
class Vocab:
    props: dict = field(default_factory=dict)
    parents: dict = field(default_factory=dict)
    ratified: set = field(default_factory=set)
    decisions: dict = field(default_factory=dict)


def load(store, owner: str) -> Vocab:
    out = Vocab()
    for prefix in (TYPE_PREFIX, RELATION_PREFIX):
        rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id STARTS WITH $p "
                         "RETURN c.concept_id AS id, c.props AS p", {"o": owner, "p": pkns.key(owner, prefix)}) or []
        for r in rows:
            out.props[_id(r.get("id"))] = _props(r.get("p"))
    rows = store.run("MATCH (a:Concept)-[:INHERITS_FROM]->(b:Concept) WHERE a.owner_id = $o AND b.owner_id = $o "
                     "AND a.concept_id STARTS WITH $p AND b.concept_id STARTS WITH $p "
                     "RETURN a.concept_id AS a, b.concept_id AS b",
                     {"o": owner, "p": pkns.key(owner, TYPE_PREFIX)}) or []
    for r in rows:
        out.parents.setdefault(_id(r.get("a")), set()).add(_id(r.get("b")))
    rows = store.run("MATCH (d:Decision)-[:ABOUT]->(c:Concept) WHERE d.owner_id = $o AND c.owner_id = $o "
                     "AND d.decision_id STARTS WITH $d "
                     "RETURN d.decision_id AS d, c.concept_id AS c, d.props AS p, "
                     "d.valid_from_date AS vf, d.valid_until_date AS vu",
                     {"o": owner, "d": pkns.key(owner, DECISION_PREFIX)}) or []
    for r in rows:
        did, cid, props = _id(r.get("d")), _id(r.get("c")), _validity(_props(r.get("p")), r)
        out.decisions[did] = props
        if is_vocab_id(cid) and _in_force(props):
            out.ratified.add(cid)
    from . import type_activation
    for cid, props in type_activation.read(store, owner).items():
        if _in_force(props):
            out.ratified.add(cid)
    return out


def starter_ids(store, owner: str | None, ids=None) -> set[str]:
    wanted = {i for i in (ids if ids is not None else ()) if is_vocab_id(i)}
    if ids is not None and not wanted:
        return set()
    out: set[str] = set()
    for prefix in (TYPE_PREFIX, RELATION_PREFIX):
        where = "AND c.owner_id = $o " if owner else ""
        rows = store.run("MATCH (c:Concept) WHERE (c.concept_id STARTS WITH $p OR c.concept_id CONTAINS $q) " + where
                         + "RETURN c.concept_id AS id, c.props AS p",
                         {"p": prefix, "q": pkns.SEP + prefix, **({"o": owner} if owner else {})}) or []
        for r in rows:
            nid = _id(r.get("id"))
            if (ids is None or nid in wanted) and _props(r.get("p")).get("starter") is True:
                out.add(nid)
    return out


def decision_open(store, owner: str, nid: str) -> bool:
    rows = store.run("MATCH (d:Decision) WHERE d.decision_id = $id AND d.owner_id = $o RETURN d.props AS p, "
                     "d.valid_from_date AS vf, d.valid_until_date AS vu",
                     {"id": pkns.key(owner, nid), "o": owner}) or []
    return bool(rows) and not _ended(_validity(_props(rows[0].get("p")), rows[0]).get("valid_until"))


def _names(props: dict, key: str) -> set[str]:
    raw = props.get(key)
    raw = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    return {v if is_type_id(v) else type_id(v) for v in raw if isinstance(v, str) and v.strip()}


def ancestors(parents: dict, nid: str) -> set[str]:
    seen: set[str] = set()
    todo = [nid]
    while todo:
        for p in parents.get(todo.pop(), ()):
            if p not in seen:
                seen.add(p)
                todo.append(p)
    return seen


def disjoint_clash(props: dict, parents: dict, nid: str) -> tuple[str, str] | None:
    line = [nid, *sorted(ancestors(parents, nid))]
    for a in line:
        for b in line:
            if a != b and (b in _names(props.get(a, {}), "disjoint_with")
                           or a in _names(props.get(b, {}), "disjoint_with")):
                return a, b
    return None


def _relation_name(nid: str) -> str:
    return nid[len(RELATION_PREFIX):]


def _axioms(props: dict) -> dict:
    out = {k: props[k] for k in AXIOM_KEYS if k in props and props[k] not in (None, False)}
    if "transitive" in out:
        out["transitive"] = True
    sup = out.get("sub_relation_of")
    if isinstance(sup, str):
        out["sub_relation_of"] = _relation_name(sup) if is_relation_id(sup) else slug(sup)
    elif "sub_relation_of" in out:
        out.pop("sub_relation_of")
    return out


def relation_problems(props: dict) -> list[str]:
    out = []
    transitive = props.get("transitive")
    if transitive not in (None, False):
        depth = props.get("max_depth")
        if type(depth) is not int or depth < 1:
            out.append("a transitive relation needs props.max_depth, a whole number of hops of at least 1")
    return out


def relation_axiom_error(relations: dict[str, dict]) -> str:
    rels = {_relation_name(nid): _axioms(p) for nid, p in relations.items()}
    for name, ax in rels.items():
        sup = ax.get("sub_relation_of")
        if sup is not None and sup not in rels:
            rels[name] = {k: v for k, v in ax.items() if k != "sub_relation_of"}
    try:
        check_axioms({"labels": {}, "edges": {r: r for r in rels}, "axioms": {"relations": rels}})
    except AxiomError as exc:
        return str(exc)
    return ""


def nearest(name: str, known: list[str]) -> list[str]:
    return difflib.get_close_matches(slug(name), known, n=NEAREST, cutoff=0.5)


def open_relation(e) -> str:
    et = _etype(e) if isinstance(e, dict) else ""
    return et if et and et not in edge_routing.EDGE_TYPES else ""


def standing(store, owner: str, name: str, *, relation: bool = False) -> dict:
    vocab = load(store, owner)
    ratified = vocab.ratified
    synonyms = {slug(s): k for k in ratified for s in (vocab.props.get(k, {}).get("synonyms") or [])
                if isinstance(s, str)}
    prefix = RELATION_PREFIX if relation else TYPE_PREFIX
    vid = prefix + slug(name)
    known = sorted(k[len(prefix):] for k in ratified if k.startswith(prefix) and len(k) > len(prefix))
    ok = vid in ratified or synonyms.get(slug(name)) in ratified
    return {"ratified": ok, "level": space_policy.type_checks(store, owner),
            "nearest": [] if ok else [k for k in nearest(name, known) if k != slug(name)]}


@dataclass
class Screen:
    nodes: list
    edges: list
    warnings: list
    refused: int = 0
    unratified: list = field(default_factory=list)
    repairs: list = field(default_factory=list)


def _drop(ids: set[str], edges: list) -> list:
    return [e for e in edges if not (isinstance(e, dict) and (str(e.get("from") or "").strip() in ids
                                                               or str(e.get("to") or "").strip() in ids))]


def _etype(e: dict) -> str:
    return str(e.get("type") or "").strip()


def _is_entity_endpoint(nid: str, by_id: dict, store, owner: str) -> bool:
    if not nid:
        return False
    node = by_id.get(nid)
    if isinstance(node, dict):
        ntype = str(node.get("type") or "").strip()
        if ntype:
            return edge_routing.is_open_kind(ntype)
    if ":" in nid:
        pfx = nid.split(":", 1)[0].strip().lower()
        return bool(pfx) and pfx not in node_schema.NODE_MAP
    if store is not None and owner:
        try:
            rows = store.run("MATCH (e:Entity) WHERE e.owner_id = $o AND e.entity_id = $id RETURN 1 AS ok LIMIT 1",
                             {"o": owner, "id": pkns.key(owner, nid)}) or []
            return bool(rows)
        except Exception:  # noqa: BLE001
            return False
    return False


def screen(store, nodes: list, edges: list, *, owner: str, host_admin: bool, origin: str = "") -> Screen:
    warnings: list[str] = []
    out = Screen(nodes, edges, warnings)
    kept: list = []
    gone: set[str] = set()
    for n in nodes:
        raw = n.get("type") if isinstance(n, dict) else None
        kind = builtin_typo(raw)
        if kind:
            nid = str(n.get("id") or "").strip()
            warnings.append(f"builtin_kind_typo: {nid} has type {raw!r}, which is not a type name but the built-in "
                            f"kind {kind!r} misspelt; send type {kind!r}. Nothing was written for this node.")
            out.repairs.append(type_repair.make("builtin_kind_typo", "retype", [nid], nearest=[kind]))
            gone.add(nid)
            out.refused += 1
            continue
        kept.append(n)
    nodes = kept
    edges = _drop(gone, edges)
    if not isinstance(origin, _SystemMigration) and origin not in RATIFY_ORIGINS:
        nodes, held = hold_synonyms(store, owner, nodes)
        if held:
            warnings.append(synonyms_refused(held))
            out.repairs.append(type_repair.make("type_synonyms_refused", "ratify_in_app", sorted(held)))
    vocab_touch = any(is_vocab_id(str(n.get("id") or "").strip()) or is_type_decision(str(n.get("id") or "").strip())
                      for n in nodes) or any(_etype(e) == "inherits_from"
                                             or is_type_decision(str(e.get("from") or "").strip())
                                             or is_type_id(str(e.get("from") or "").strip())
                                             or is_type_id(str(e.get("to") or "").strip())
                                             for e in edges if isinstance(e, dict))
    opens = [n for n in nodes if (n.get("type") or "").strip() and (n.get("type") or "").strip() not in node_schema.NODE_MAP]
    typed = [e for e in edges if open_relation(e)]
    if not (vocab_touch or opens or typed):
        out.nodes, out.edges = nodes, edges
        return out
    vocab = load(store, owner)
    level = space_policy.type_checks(store, owner)
    lint, deciders = space_policy.shape(store, owner)
    props = dict(vocab.props)
    parents = {k: set(v) for k, v in vocab.parents.items()}
    ratified = set(vocab.ratified)
    for n in nodes:
        nid = str(n.get("id") or "").strip()
        if is_vocab_id(nid) and isinstance(n.get("props"), dict):
            props[nid] = {**props.get(nid, {}), **n["props"]}
    by_id = {str(n.get("id") or "").strip(): n for n in nodes}
    refused_ids: set[str] = set()
    for n in nodes:
        nid = str(n.get("id") or "").strip()
        if not is_type_decision(nid):
            continue
        reason = _decision_refusal(store, n, edges, by_id, owner=owner, host_admin=host_admin, deciders=deciders,
                                   origin=origin)
        if reason.startswith(APP_ONLY):
            warnings.append(f"{APP_ONLY}: {nid}: {reason[len(APP_ONLY):].strip()}")
            out.repairs.append(type_repair.make(APP_ONLY, "ratify_in_app", [nid]))
            refused_ids.add(nid)
        elif reason:
            warnings.append(f"type_decision_refused: {nid}: {reason} Nothing was written for this node; write the "
                            "proposal as a Record and let a decider of this space decide it.")
            out.repairs.append(type_repair.make("type_decision_refused", "propose_type", [nid]))
            refused_ids.add(nid)
    for e in edges:
        if not (isinstance(e, dict) and _etype(e) == "supersedes"):
            continue
        src, dst = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
        if src in refused_ids and dst in by_id and dst not in refused_ids and dst.startswith("decision:"):
            warnings.append(f"type_decision_refused: {dst}: re-sent in the same write as {src}, whose supersede was "
                            "refused; the old decision is dropped with it so its stored end date and props stay "
                            "as they were. Nothing was written for this node.")
            out.repairs.append(type_repair.make("type_decision_refused", "ratify_in_app", [dst, src]))
            refused_ids.add(dst)
    kept_edges = []
    for e in edges:
        src = str(e.get("from") or "").strip() if isinstance(e, dict) else ""
        if is_type_decision(src) and src not in by_id and src not in refused_ids:
            warnings.append(f"type_ratification_refused: {_etype(e)} {src}→{str(e.get('to') or '').strip()}: an "
                            "edge from a type decision is written only together with that decision, so the "
                            "decision is checked in the same write. Nothing was written for this edge.")
            out.repairs.append(type_repair.make("type_ratification_refused", "ratify_in_app", [src]))
            out.refused += 1
            continue
        kept_edges.append(e)
    edges = kept_edges
    for e in edges:
        if isinstance(e, dict) and _etype(e) == "about" and str(e.get("from") or "").strip() not in refused_ids:
            src, dst = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
            if is_type_decision(src) and is_vocab_id(dst) and src in by_id \
                    and _in_force(_props(by_id[src].get("props"))):
                ratified.add(dst)
    kept_edges = []
    for e in edges:
        if isinstance(e, dict):
            a, b = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
            et = _etype(e)
            if is_type_id(a) != is_type_id(b):
                type_node, other = (a, b) if is_type_id(a) else (b, a)
                if _is_entity_endpoint(other, by_id, store, owner):
                    cls_name = type_node[len(TYPE_PREFIX):]
                    warnings.append(
                        f"entity_type_edge_refused: {et} {a}→{b}: class membership lives only in the Entity's "
                        f"types list, not as an edge to {type_node}; add {cls_name!r} to {other}'s types list "
                        "instead. Nothing was written for this edge."
                    )
                    out.repairs.append(type_repair.make(
                        "entity_type_edge_refused", "add_type", [other],
                        nearest=[cls_name], relation=et, alt="drop_edge", edge=[a, b],
                    ))
                    out.refused += 1
                    continue
        if isinstance(e, dict) and _etype(e) == "inherits_from":
            a, b = str(e.get("from") or "").strip(), str(e.get("to") or "").strip()
            if is_type_id(a) != is_type_id(b):
                warnings.append(f"type_hierarchy_refused: inherits_from {a}→{b}: a type inherits only from another "
                                "type Concept (concept:type.*). Nothing was written for this edge.")
                out.repairs.append(type_repair.make("type_hierarchy_refused", "drop_edge", [a, b],
                                                    relation="inherits_from"))
                out.refused += 1
                continue
            if is_type_id(a):
                if a == b or a in ancestors(parents, b):
                    warnings.append(f"type_cycle: inherits_from {a}→{b} would make {a} its own ancestor. "
                                    "Nothing was written for this edge.")
                    out.repairs.append(type_repair.make("type_cycle", "drop_edge", [a, b], relation="inherits_from"))
                    out.refused += 1
                    continue
                parents.setdefault(a, set()).add(b)
                clash = disjoint_clash(props, parents, a)
                if clash:
                    parents[a].discard(b)
                    warnings.append(f"type_disjoint_ancestor: inherits_from {a}→{b} would give {a} the ancestors "
                                    f"{clash[0]} and {clash[1]}, which are disjoint. Nothing was written for this edge.")
                    out.repairs.append(type_repair.make("type_disjoint_ancestor", "drop_edge", [a, b],
                                                        relation="inherits_from"))
                    out.refused += 1
                    continue
        kept_edges.append(e)
    edges = kept_edges
    for n in nodes:
        nid = str(n.get("id") or "").strip()
        if is_type_id(nid) and nid not in refused_ids:
            clash = disjoint_clash(props, parents, nid)
            if clash:
                warnings.append(f"type_disjoint_ancestor: {nid}: disjoint_with would make {clash[0]} and {clash[1]} "
                                "disjoint while one inherits from the other. Nothing was written for this node.")
                out.repairs.append(type_repair.make("type_disjoint_ancestor", "ratify_in_app", [nid, *clash]))
                refused_ids.add(nid)
    relations = {k: v for k, v in props.items() if is_relation_id(k)}
    for n in nodes:
        nid = str(n.get("id") or "").strip()
        if not is_relation_id(nid) or nid in refused_ids:
            continue
        problems = relation_problems(relations.get(nid, {}))
        stored_only = {k: v for k, v in vocab.props.items() if is_relation_id(k)}
        error = relation_axiom_error({**stored_only, nid: relations.get(nid, {})})
        if error:
            problems.append(error + " (OWL 2: irreflexive, asymmetric and at_most_one need a simple relation)")
        if problems:
            warnings.append(f"relation_axiom_refused: {nid}: {'; '.join(problems)}. Nothing was written for this node.")
            out.repairs.append(type_repair.make("relation_axiom_refused", "propose_type", [nid]))
            refused_ids.add(nid)
    out.refused += len(refused_ids)
    nodes = [n for n in nodes if str(n.get("id") or "").strip() not in refused_ids]
    edges = _drop(refused_ids, edges)
    synonyms = {slug(s): k for k in ratified for s in (props.get(k, {}).get("synonyms") or [])
                if isinstance(s, str)}

    def new(name: str, vid: str) -> None:
        if vid not in ratified and synonyms.get(slug(name)) not in ratified and name not in out.unratified:
            out.unratified.append(name)

    for n in nodes:
        ntype = (n.get("type") or "").strip()
        if ntype and ntype not in node_schema.NODE_MAP:
            for t in entity_types.members(n.get("types") if isinstance(n.get("types"), list) else [], ntype):
                new(t, type_id(t))
    for e in edges:
        et = open_relation(e)
        if et:
            new(et, relation_id(et))
    out.nodes, out.edges = nodes, edges
    return out


def synonyms_refused(ids: list) -> str:
    return (f"type_synonyms_refused: synonyms on {', '.join(sorted(ids)[:5])} were not changed: a synonym makes a "
            "name count as ratified, so only a person in the Vinc app sets it (rename or merge), not an agent, an "
            "API key, an import, a pack, a template or an untrusted sync.")


def _synonym_set(value) -> list:
    return sorted(x for x in value if isinstance(x, str)) if isinstance(value, list) else []


def hold_synonyms(store, owner: str, nodes: list) -> tuple[list, list]:
    wanted = [n for n in nodes if isinstance(n, dict) and isinstance(n.get("props"), dict)
              and "synonyms" in n["props"] and is_vocab_id(str(n.get("id") or "").strip())]
    if not wanted:
        return nodes, []
    stored: dict = {}
    if store is not None and owner:
        try:
            rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id IN $ids "
                             "RETURN c.concept_id AS id, c.props AS p",
                             {"o": owner, "ids": [pkns.key(owner, str(n["id"]).strip()) for n in wanted]}) or []
        except Exception:  # noqa: BLE001
            rows = []
        stored = {_id(r.get("id")): _props(r.get("p")) for r in rows}
    held: list = []
    out = []
    for n in nodes:
        if not any(n is w for w in wanted):
            out.append(n)
            continue
        nid = str(n["id"]).strip()
        old = stored.get(nid, {})
        props = {k: v for k, v in n["props"].items() if k != "synonyms"}
        if "synonyms" in old:
            props["synonyms"] = old["synonyms"]
        if _synonym_set(n["props"].get("synonyms")) != _synonym_set(old.get("synonyms")):
            held.append(nid)
        out.append({**n, "props": props})
    return out, held


def guard_unauthored(nodes: list, edges: list, *, trusted_sender: bool, store=None, owner: str = "") -> Screen:
    out = Screen(list(nodes), list(edges), [])
    if trusted_sender:
        return out
    gone = {str(n.get("id") or "").strip() for n in nodes
            if isinstance(n, dict) and is_type_decision(str(n.get("id") or "").strip())}
    out.nodes = [n for n in nodes if not (isinstance(n, dict) and str(n.get("id") or "").strip() in gone)]
    out.edges = [e for e in edges
                 if not (isinstance(e, dict) and is_type_decision(str(e.get("from") or "").strip()))]
    out.nodes, held = hold_synonyms(store, owner, out.nodes)
    if held:
        out.warnings.append(synonyms_refused(held))
        out.repairs.append(type_repair.make("type_synonyms_refused", "ratify_in_app", sorted(held)))
    dropped = len(nodes) - len(out.nodes) + len(edges) - len(out.edges)
    if dropped:
        out.refused = dropped
        out.warnings.append(f"type_decision_refused: {dropped} type decision node(s) or edge(s) from them were "
                            "not written: a type decision comes only from a checked write by a space decider, not "
                            "from an import, a pack, a template or an untrusted sync. New types in the write are "
                            "still active on first use.")
        gone = sorted({str(n.get("id") or "") for n in nodes} - {str(n.get("id") or "") for n in out.nodes})
        out.repairs.append(type_repair.make("type_decision_refused", "ratify_in_app", gone))
    return out


_DEVICE_SIDECAR = [False]


def mark_device_sidecar(on: bool) -> None:
    _DEVICE_SIDECAR[0] = bool(on)


def device_owner_mode() -> bool:
    from vinc_mcp import selfhost
    from store import qplan
    if selfhost.enabled():
        return True
    return _DEVICE_SIDECAR[0] and not qplan._hub()


def missing_origin() -> str:
    return "local_owner" if device_owner_mode() else "missing"


def migration_refusal(props: dict) -> str:
    why = props.get("why")
    if props.get("migrated") is True and props.get("decided_by") == "owner" \
            and isinstance(why, str) and why.startswith(MIGRATED_WHY) and len(why) > len(MIGRATED_WHY):
        return ""
    return (f"{APP_ONLY} the system migration writes only migrated decisions (migrated:true, decided_by owner, "
            f"why {MIGRATED_WHY!r} and a date). Nothing was written for this node.")


def may_ratify(props: dict, *, owner: str, host_admin: bool, deciders, origin: str = "") -> str:
    if isinstance(origin, _SystemMigration):
        return migration_refusal(props)
    if origin not in RATIFY_ORIGINS:
        return (f"{APP_ONLY} a type is ratified only by a person in the Vinc app (Ratify on the type), not by an "
                "agent, an MCP tool or an API key. Write the proposal as a Record instead. Nothing was written "
                "for this node.")
    if str(owner or "").startswith("team:") and not host_admin:
        return "only a space admin may write a type decision, and this write does not come from one."
    who = props.get("decided_by")
    named = who.strip() if isinstance(who, str) else ""
    if space_policy.not_a_person(named):
        return "props.decided_by must name the person who ratified it, not an agent."
    allowed = {d.strip().casefold() for d in deciders if isinstance(d, str) and d.strip()}
    if not allowed:
        return (f"{space_policy.POLICY_ID} lists no deciders, so nobody can ratify a type; "
                "add props.deciders to the space policy first.")
    if not space_shape.is_decider(named, allowed):
        return f"props.decided_by {named[:40]!r} is not one of this space's deciders ({', '.join(sorted(allowed))})."
    why = props.get("why")
    if not (isinstance(why, str) and why.strip()):
        return "props.why is missing."
    return ""


def _decision_refusal(store, node: dict, edges: list, by_id: dict, *, owner: str, host_admin: bool,
                      deciders, origin: str = "") -> str:
    props = node.get("props") if isinstance(node.get("props"), dict) else {}
    reason = may_ratify(props, owner=owner, host_admin=host_admin, deciders=deciders, origin=origin)
    if reason:
        return reason
    nid = str(node.get("id") or "").strip()
    for e in edges:
        if not isinstance(e, dict) or _etype(e) != node_schema.SUPERSEDES_EDGE \
                or str(e.get("from") or "").strip() != nid:
            continue
        old = str(e.get("to") or "").strip()
        sent = by_id.get(old)
        until = _props(sent.get("props")).get("valid_until") if sent is not None else None
        if until is not None and str(until).strip():
            if node_schema.normalize_time(str(until)):
                continue
            return (f"it supersedes {old}, whose props.valid_until {str(until)[:40]!r} is not YYYY[-MM[-DD]]; "
                    "send a valid date.")
        if sent is None and not decision_open(store, owner, old):
            continue
        return f"it supersedes {old}, which has no props.valid_until; send {old} with valid_until in the same write."
    return ""

