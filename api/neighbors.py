# -*- coding: utf-8 -*-
from __future__ import annotations

from engines import domain_hierarchy
from store import failure_codes as fc, pkns, temporal_predicate
from store.backend import open_store
from store.config import load_config
from store.querybase import (
    dialect_plan,
    _VALIDITY_EMPTY,
    _interval_cols,
    _validity_cols,
    row_interval,
)

from .graph_read import seed_lookup_plan
from .query_base import (
    QueryPlan,
    _FRAGMENT_EDGE_TO_REL,
    _RECORD_RELS,
    _SEMANTIC_LABELS,
    _SEMANTIC_PK,
    _bridge_owner_pred,
    _seed_table,
    _store_scope,
    _track_cols,
    execute,
    near_nodes,
)


def neighbors_plan(node: str, *, owner: str | None = None, scope=None) -> QueryPlan:
    params: dict = {"node": pkns.key(owner, node)}
    s_label, s_pk = _seed_table(node)
    if s_label not in _SEMANTIC_LABELS:
        s_label, s_pk = "Concept", "concept_id"
    n_where, m_where = f"n.{s_pk} = $node", ""
    if owner:
        n_where += " AND n.owner_id = $owner"
        m_where = " AND m.owner_id = $owner"
        params["owner"] = owner
    params.update(temporal_predicate.params(scope) if scope else {})
    render = lambda rt: " UNION ALL ".join(  # noqa: E731
        f"MATCH {pat} WHERE {n_where}{m_where}{temporal_predicate.where('m', m_label, scope)} "
        f"RETURN {rt('r')} AS rel, '{d}' AS dir, m.{m_pk} AS id, m.title AS title, "
        "m.domain AS domain, "
        + (f"coalesce(m.one_liner, '') AS one_liner"
           if m_label == "Concept" else "'' AS one_liner")
        + ", " + _track_cols("m") + ", " + _interval_cols("m", m_label)
        for m_label, m_pk in _SEMANTIC_PK.items()
        for pat, d in ((f"(n:{s_label})-[r]->(m:{m_label})", "out"),
                       (f"(n:{s_label})<-[r]-(m:{m_label})", "in")))
    return dialect_plan("neighbors", render, params, note="single-hop observation (SoG)")


_TYPED_TARGETS: tuple[tuple[str, str], ...] = (
    ("Entity", "entity_id"),
    ("Concept", "concept_id"),
    ("Decision", "decision_id"),
)


def _typed_neighbors_cypher(owner: str | None) -> str:
    n_scope = " AND n.owner_id = $owner" if owner else ""
    m_scope = " AND m.owner_id = $owner" if owner else ""
    arms = []
    for m_label, m_pk in _TYPED_TARGETS:
        ol = "coalesce(m.one_liner, '')" if m_label == "Concept" else "''"
        for pat, d in ((f"(n:Entity)-[r:TYPED]->(m:{m_label})", "out"),
                       (f"(n:Entity)<-[r:TYPED]-(m:{m_label})", "in")):
            arms.append(
                f"MATCH {pat} WHERE n.entity_id = $node{n_scope}{m_scope} "
                f"RETURN 'TYPED' AS rel, r.type AS subtype, '{d}' AS dir, m.{m_pk} AS id, "
                f"m.title AS title, coalesce(m.domain, '') AS domain, {ol} AS one_liner, "
                "r.evidence AS ev, r.confidence AS conf, r.props AS raw_props, "
                + _track_cols("m") + ", " + _interval_cols("m", m_label))
    return " UNION ALL ".join(arms)


def semantic_typed_neighbors_plan(node: str, *, owner: str | None = None) -> QueryPlan:
    s_label, s_pk = _seed_table(node)
    if s_label not in _SEMANTIC_LABELS:
        s_label, s_pk = "Concept", "concept_id"
    params: dict = {"node": pkns.key(owner, node)}
    n_scope = " AND n.owner_id = $owner" if owner else ""
    m_scope = " AND m.owner_id = $owner" if owner else ""
    if owner:
        params["owner"] = owner
    arms = [
        f"MATCH {pat} WHERE n.{s_pk} = $node{n_scope}{m_scope} "
        f"RETURN 'TYPED' AS rel, r.type AS subtype, '{d}' AS dir, m.entity_id AS id, "
        "m.title AS title, coalesce(m.domain, '') AS domain, '' AS one_liner, "
        "r.evidence AS ev, r.confidence AS conf, r.props AS raw_props, "
        + _track_cols("m")
        for pat, d in ((f"(n:{s_label})-[r:TYPED]->(m:Entity)", "out"),
                       (f"(n:{s_label})<-[r:TYPED]-(m:Entity)", "in"))
    ]
    return QueryPlan("semantic_typed_neighbors", " UNION ALL ".join(arms), params,
                     note="semantic TYPED neighbours (v26)")


def entity_neighbors_plan(node: str, *, owner: str | None = None) -> QueryPlan:
    params: dict = {"node": pkns.key(owner, node)}
    if owner:
        params["owner"] = owner
    return QueryPlan("entity_neighbors", _typed_neighbors_cypher(owner), params,
                     note="entity TYPED neighbours (F12)")


_ATTACH_AXIS: dict[str, tuple[str, str, str]] = {
    "Record": ("record_id", "ATTACHES_TO", "domain"),
    "Episode": ("episode_id", "ABOUT", "domain"),
    "Bridge": ("bridge_id", "CONNECTS", "source_domain"),
}


def node_attachments_plan(node: str, *, owner: str | None = None, scope=None) -> QueryPlan:
    params: dict = {"node": pkns.key(owner, node)}
    s_label, _s_pk = _seed_table(node)
    if owner:
        params["owner"] = owner
    if s_label in _ATTACH_AXIS:
        return QueryPlan("node_attachments", _attach_reverse_cypher(s_label, owner),
                         params, note="attachment axis, reverse (F14)")
    c_label, c_pk = (s_label, _s_pk) if s_label in _SEMANTIC_LABELS else ("Concept", "concept_id")
    c_scope = " AND c.owner_id = $owner" if owner else ""
    params.update(temporal_predicate.params(scope) if scope else {})
    parts = []
    for label, (pk, rel, dom) in _ATTACH_AXIS.items():
        a_scope = ""
        if owner:
            a_scope = (f" AND {_bridge_owner_pred('a')}" if label == "Bridge"
                       else " AND a.owner_id = $owner")
        parts.append(f"MATCH (a:{label})-[:{rel}]->(c:{c_label}) "
                     f"WHERE c.{c_pk} = $node{c_scope}{a_scope}"
                     f"{temporal_predicate.where('a', label, scope)} "
                     f"RETURN '{rel}' AS rel, 'in' AS dir, a.{pk} AS id, a.title AS title, "
                     f"a.{dom} AS domain, " + _track_cols("a") + ", "
                     + (_validity_cols("a") if label == "Record" else _VALIDITY_EMPTY))
    return QueryPlan("node_attachments", " UNION ALL ".join(parts), params,
                     note="record/episode/bridge attachments (F14)")


def record_relations_plan(node: str, *, owner: str | None = None) -> QueryPlan:
    params: dict = {"node": pkns.key(owner, node)}
    scope = ""
    if owner:
        params["owner"] = owner
        scope = " AND a.owner_id = $owner AND m.owner_id = $owner"
    rels = "|".join(_RECORD_RELS)
    render = lambda rt: " UNION ALL ".join(  # noqa: E731
            f"MATCH {pat} WHERE a.record_id = $node{scope} "
            f"RETURN {rt('r')} AS rel, '{d}' AS dir, m.record_id AS id, m.title AS title, "
            "m.domain AS domain, '' AS one_liner, " + _track_cols("m") + ", "
            + _validity_cols("m")
            for pat, d in ((f"(a:Record)-[r:{rels}]->(m:Record)", "out"),
                           (f"(m:Record)-[r:{rels}]->(a:Record)", "in")))
    return dialect_plan("record_relations", render, params,
                     note="record-to-record relations")


def _attach_reverse_cypher(s_label: str, owner: str | None) -> str:
    s_pk, rel, _dom = _ATTACH_AXIS[s_label]
    s_scope = ""
    if owner:
        s_scope = (f" AND {_bridge_owner_pred('a')}" if s_label == "Bridge"
                   else " AND a.owner_id = $owner")
    m_scope = " AND m.owner_id = $owner" if owner else ""
    return " UNION ALL ".join(
        f"MATCH (a:{s_label})-[:{rel}]->(m:{m_label}) "
        f"WHERE a.{s_pk} = $node{s_scope}{m_scope} "
        f"RETURN '{rel}' AS rel, 'out' AS dir, m.{m_pk} AS id, m.title AS title, "
        "m.domain AS domain, "
        + ("coalesce(m.one_liner, '') AS one_liner"
           if m_label == "Concept" else "'' AS one_liner")
        + ", " + _track_cols("m") + ", " + _interval_cols("m", m_label)
        for m_label, m_pk in _SEMANTIC_PK.items())


def _domain_neighbors(node: str, *, owner: str | None, limit: int | None,
                      cfg=None, store=None) -> dict:
    domain = domain_hierarchy.parse_id(node)
    base = {"kind": "neighbors", "executed": False, "node": node,
            "neighbors": [], "by_rel": {}, "count": 0}
    if not owner:
        base.update(executed=True, found=False,
                    error="owner required — 도메인 좌표는 무소유 공유 구조라 "
                          "스코프 없이 펼치면 남의 하위 도메인이 노출된다")
        return base
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = base["error"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        params = {"domain": domain, "owner": owner}
        members = store.run(domain_hierarchy.members_cypher(), params) or []
        kids = store.run(domain_hierarchy.child_domains_cypher(), params) or []
        rows = [{"rel": "PARENT_OF", "dir": "out", "id": domain_hierarchy.make_id(c),
                 "title": c, "domain": domain}
                for c in sorted({r["child"] for r in kids if r.get("child")})]
        rows += [{"rel": "IN_DOMAIN", "dir": "in", "id": r.get("id"),
                  "title": r.get("title") or r.get("id"),
                  "domain": r.get("domain") or ""}
                 for r in members if r.get("id")]
        rows.sort(key=lambda r: (str(r["rel"]), str(r["id"])))
        by_rel: dict[str, int] = {}
        for r in rows:
            by_rel[r["rel"]] = by_rel.get(r["rel"], 0) + 1
        out = {"kind": "neighbors", "executed": True, "found": bool(rows),
               "node": node, "neighbors": rows if limit is None else rows[:max(1, int(limit))],
               "by_rel": by_rel, "count": len(rows)}
        if not rows:
            out["hint"] = (f"No nodes of yours are under {domain!r}. Domains come "
                           "from the `domain` field on your nodes — set it (e.g. "
                           f"'{domain}/subtopic') and the hierarchy follows.")
        return out


def neighbors(node: str, *, owner: str | None = None, limit: int = 50,
              cfg=None, store=None, as_of_scope=None, entity_type=None, rel_type=None,
              infer=None, include_inferred=None, as_of=None) -> dict:
    from . import type_reads
    if type_reads.asked(entity_type, rel_type, infer, include_inferred):
        cfg = cfg or load_config()
        with _store_scope(store, cfg, open_store) as st:
            res = neighbors(node, owner=owner, limit=None, cfg=cfg, store=st, as_of_scope=as_of_scope)
            if st is None or not res.get("executed") or domain_hierarchy.parse_id(node):
                return res
            spec = type_reads.Spec(st, owner, entity_type=entity_type, rel_type=rel_type, infer=infer,
                                   include_inferred=include_inferred, as_of=as_of)
            rows = type_reads.apply(st, owner, node, res.get("neighbors") or [], spec)
        by_rel: dict[str, int] = {}
        for r in rows:
            by_rel[r.get("rel")] = by_rel.get(r.get("rel"), 0) + 1
        lim = max(1, int(limit))
        out = {**res, "neighbors": rows[:lim], "by_rel": by_rel, "count": len(rows),
               "neighbors_truncated": len(rows) > lim, "expanded": spec.expanded()}
        if spec.warnings:
            out["warnings"] = spec.warnings
        return out
    if domain_hierarchy.parse_id(node):
        return _domain_neighbors(node, owner=owner, limit=limit, cfg=cfg, store=store)
    entity_seed = _seed_table(node)[0] == "Entity"
    res = execute(entity_neighbors_plan(node, owner=owner) if entity_seed
                  else neighbors_plan(node, owner=owner, scope=as_of_scope), cfg, store=store)
    if not res.get("executed"):
        return {"kind": "neighbors", "executed": False, "node": node,
                "neighbors": [], "by_rel": {}, "count": 0, "note": res.get("note", "")}
    rows = list(res.get("rows", []))
    if not entity_seed:
        att = execute(node_attachments_plan(node, owner=owner, scope=as_of_scope), cfg,
                      store=store)
        rows += list(att.get("rows", [])) if att.get("executed") else []
        if _seed_table(node)[0] in _SEMANTIC_LABELS:
            typ = execute(semantic_typed_neighbors_plan(node, owner=owner), cfg, store=store)
            if typ.get("executed"):
                rows += list(typ.get("rows", []))
    if node.startswith("record:"):
        sup = execute(record_relations_plan(node, owner=owner), cfg, store=store)
        if sup.get("executed"):
            rows += list(sup.get("rows", []))
    seen: dict = {}
    out: list[dict] = []
    by_rel: dict[str, int] = {}
    for r in sorted(rows, key=lambda r: (str(r.get("rel")), str(r.get("id")),
                                         str(r.get("subtype") or ""), str(r.get("dir") or ""))):
        key = (r.get("rel"), r.get("id"), r.get("subtype") or "")
        if not r.get("id"):
            continue
        if key in seen:
            row = seen[key]
            if r.get("dir") and row.get("dir") != r.get("dir"):
                row["dir"] = "both"
            continue
        valid_from, valid_until = row_interval(r)
        row = {"rel": r.get("rel"), "dir": r.get("dir") or "", "id": r.get("id"),
               "title": r.get("title") or r.get("id"), "domain": r.get("domain") or "",
               "one_liner": r.get("one_liner") or "",
               "rev": r.get("rev") or 0,
               "updated_at": r.get("updated_at") or "",
               "valid_from": valid_from,
               "valid_until": valid_until,
               **({"subtype": r["subtype"]} if r.get("subtype") else {})}
        seen[key] = row
        out.append(row)
        by_rel[r.get("rel")] = by_rel.get(r.get("rel"), 0) + 1
    if not out:
        probe = execute(seed_lookup_plan(node, owner=owner), cfg, store=store)
        if probe.get("executed"):
            exact = any(r.get("id") == node for r in probe.get("rows", []))
            cands = [] if exact else near_nodes(store, node, owner=owner)
        else:
            return {"kind": "neighbors", "executed": False, "node": node,
                    "neighbors": [], "by_rel": {}, "count": 0,
                    "note": probe.get("note") or "existence lookup unavailable"}
        return {"kind": "neighbors", "executed": True, "found": exact, "node": node,
                "neighbors": [], "by_rel": {}, "count": 0,
                "error": None if exact else f"unknown node: {node}",
                "hint": ("This node exists but has no relations yet — "
                         "vinc_suggest_ties proposes candidates, vinc_ingest adds edges."
                         if exact else
                         "Node ids are exact and type-prefixed (e.g. `concept:view`). "
                         + ("Did you mean: " + ", ".join(c["id"] for c in cands) + "? "
                            if cands else "")
                         + "Use vinc_search to find the id first."),
                **({"candidates": cands} if cands and not exact else {})}
    _lim = len(out) or 1 if limit is None else max(1, int(limit))
    return {"kind": "neighbors", "executed": True, "found": True, "node": node,
            "neighbors": out[:_lim], "by_rel": by_rel, "count": len(out),
            "neighbors_truncated": len(out) > _lim}


def _row_to_edge(r: dict, props_to_obj) -> dict:
    parsed_props = props_to_obj(r.get("raw_props")) if r.get("raw_props") else {}
    return {
        "from": "domain:" + r["source"] if r["source_label"] == "Domain" else pkns.strip(r["source"]),
        "to": "domain:" + r["target"] if r["target_label"] == "Domain" else pkns.strip(r["target"]),
        "type": r["type"],
        "evidence": r["evidence"],
        "confidence": r["confidence"],
        **({"subtype": r["subtype"]} if r["subtype"] else {}),
        **({"role": r["role"]} if r["role"] else {}),
        **({"created": r["created"]} if r["created"] else {}),
        **({"origin": r["origin"]} if r.get("origin") else {}),
        **({"props": parsed_props} if parsed_props else {}),
        "derived": r["type"] in ("IN_DOMAIN", "PARENT_OF", "MENTIONS"),
    }


def _space_typed_edges(owner: str, *, rel_type: str, entity_type=None, infer=None,
                       include_inferred=None, as_of=None, limit: int = 500, offset: int = 0,
                       cfg=None, store=None) -> dict:
    from store.embedded_schema import node_table_specs, rel_table_specs
    from . import type_reads
    from .belief_contract import annotate
    from .query_base import _props_to_obj

    base = {"kind": "edges", "executed": False, "edges": [], "count": 0}
    specs = node_table_specs()
    typed_rels = [rel for rel in rel_table_specs() if rel["label"] == "TYPED"]
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as st:
        if st is None:
            return {**base, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}
        spec = type_reads.Spec(st, owner, entity_type=entity_type, rel_type=rel_type,
                               infer=infer, include_inferred=include_inferred, as_of=as_of)
        names = sorted({spec.rel_type, *spec.sub_rels, *([spec.inverse] if spec.inverse else [])})
        arms = [
            f"MATCH (a:{rel['from']})-[r:TYPED]->(b:{rel['to']}) "
            f"WHERE a.owner_id = $owner AND b.owner_id = $owner AND r.type IN $rel_names "
            f"RETURN a.{specs[rel['from']]['pk']} AS source, b.{specs[rel['to']]['pk']} AS target, "
            f"'{rel['from']}' AS source_label, '{rel['to']}' AS target_label, 'TYPED' AS type, "
            f"r.evidence AS evidence, r.confidence AS confidence, r.type AS subtype, "
            f"r.created AS created, CAST(NULL AS STRING) AS role, "
            f"r.origin AS origin, r.props AS raw_props"
            for rel in typed_rels
        ]
        res = (execute(QueryPlan("edges", " UNION ALL ".join(arms),
                                 {"owner": owner, "rel_names": names}), cfg, store=st)
               if arms and names else {"executed": True, "rows": []})
        if not res["executed"]:
            return {**base, "error": res.get("error"), "note": res.get("note", "")}
        edges = [_row_to_edge(r, _props_to_obj) for r in res["rows"]]
        edges = type_reads.edges_apply(st, owner, [], edges, spec)
        total = len(edges)
        page = edges[offset:offset + limit]
        has_more = offset + len(page) < total
        annotate(page, store=st, owner=owner)
    out = {
        **base,
        "executed": True,
        "rel_type": spec.rel_type,
        "edges": page,
        "count": total,
        "offset": offset,
        "has_more": has_more,
        "next_offset": offset + len(page) if has_more else None,
        "edges_truncated": has_more,
        "expanded": spec.expanded(),
    }
    if spec.warnings:
        out["warnings"] = spec.warnings
    return out


def node_edges(node: str | None = None, *, nodes: list[str] | None = None,
               owner: str | None = None, type: str | None = None,
               dir: str = "both", limit: int = 500, offset: int = 0, cfg=None, store=None,
               entity_type=None, rel_type=None, infer=None, include_inferred=None,
               as_of=None) -> dict:
    from . import type_reads
    bad = (dir not in ("out", "in", "both") or isinstance(limit, bool)
           or not isinstance(limit, int) or not 1 <= limit <= 5000
           or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0)
    if (not bad and node is None and nodes is None and owner
            and isinstance(rel_type, str) and rel_type.strip() and "\x1f" not in rel_type
            and (type is None or (isinstance(type, str) and type.strip()))):
        return _space_typed_edges(
            owner, rel_type=rel_type, entity_type=entity_type, infer=infer,
            include_inferred=include_inferred, as_of=as_of, limit=limit, offset=offset,
            cfg=cfg, store=store)
    if not bad and type_reads.asked(entity_type, rel_type, infer, include_inferred):
        cfg = cfg or load_config()
        with _store_scope(store, cfg, open_store) as st:
            res = node_edges(node, nodes=nodes, owner=owner, type=type, dir="both", limit=5000,
                             cfg=cfg, store=st)
            if st is None or not res.get("executed"):
                return res
            spec = type_reads.Spec(st, owner, entity_type=entity_type, rel_type=rel_type, infer=infer,
                                   include_inferred=include_inferred, as_of=as_of)
            ids = res.get("nodes") or []
            edges = type_reads.edges_apply(st, owner, ids, res.get("edges") or [], spec)
        if dir == "out":
            edges = [e for e in edges if e["from"] in ids]
        elif dir == "in":
            edges = [e for e in edges if e["to"] in ids]
        page = edges[offset:offset + limit]
        has_more = offset + len(page) < len(edges)
        out = {**res, "edges": page, "count": len(edges),
               "edges_truncated": has_more, "expanded": spec.expanded(),
               **({"offset": offset, "has_more": has_more,
                   "next_offset": offset + len(page) if has_more else None} if offset else {})}
        if spec.warnings:
            out["warnings"] = spec.warnings
        return out
    from store.embedded_schema import node_table_specs, rel_table_specs

    base = {"kind": "edges", "executed": False, "edges": [], "count": 0}
    ids = [node] if node is not None else nodes
    if (not owner or (node is not None and nodes is not None)
            or not isinstance(ids, list) or not 1 <= len(ids) <= 100
            or any(not isinstance(n, str) or not n.strip() or "\x1f" in n for n in ids)
            or dir not in ("out", "in", "both")
            or isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 5000
            or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0
            or (type is not None and (not isinstance(type, str) or not type.strip()))):
        return {**base, "error": "invalid argument: provide owner, either node, 1..100 nodes, "
                "or rel_type, dir out/in/both, limit 1..5000, and offset >= 0",
                fc.KEY: fc.INVALID_EDGES_QUERY}
    ids = list(dict.fromkeys(ids))
    rel_name = (_FRAGMENT_EDGE_TO_REL.get(type.strip().lower(), type.strip().upper())
                if type else None)
    specs, rels = node_table_specs(), rel_table_specs()
    grouped: dict[str, list[str]] = {}
    for nid in ids:
        domain = domain_hierarchy.parse_id(nid)
        label, _ = ("Domain", "name") if domain else _seed_table(nid)
        grouped.setdefault(label, []).append(domain if domain else pkns.key(owner, nid))
    params = {"owner": owner, **{label: values for label, values in grouped.items()}}
    cfg = cfg or load_config()
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            return {**base, "note": "no reachable store", fc.KEY: fc.NO_REACHABLE_STORE}

        def read(cypher, args):
            return execute(QueryPlan("edges", cypher, args), cfg, store=store)

        visible: set[str] = set()
        if "Domain" in grouped:
            arms = [f"MATCH (n:{r['from']})-[:{r['label']}]->(d:Domain) "
                    "WHERE n.owner_id = $owner RETURN d.name AS domain"
                    for r in rels if r["to"] == "Domain"
                    and "owner_id" in specs[r["from"]]["cols"]]
            res = read(" UNION ALL ".join(arms), {"owner": owner})
            if not res["executed"]:
                return {**base, "error": res.get("error"), "note": res.get("note", "")}
            for row in res["rows"]:
                parts = str(row["domain"]).split("/")
                visible.update("/".join(parts[:i]) for i in range(1, len(parts) + 1))
        params["visible"] = sorted(visible)
        probes = []
        for label in grouped:
            pk = specs[label]["pk"]
            scope = "n.name IN $visible" if label == "Domain" else "n.owner_id = $owner"
            probes.append(f"MATCH (n:{label}) WHERE n.{pk} IN ${label} AND {scope} "
                          f"RETURN n.{pk} AS id, '{label}' AS label")
        res = read(" UNION ALL ".join(probes), params)
        if not res["executed"]:
            return {**base, "error": res.get("error"), "note": res.get("note", "")}
        found = {"domain:" + r["id"] if r["label"] == "Domain" else pkns.strip(r["id"])
                 for r in res["rows"]}
        missing = [nid for nid in ids if nid not in found]
        arms = []
        for rel in rels:
            src, dst, label = rel["from"], rel["to"], rel["label"]
            if type and rel_name != label and "type" not in rel["props"]:
                continue
            incident = []
            if dir in ("out", "both") and src in grouped:
                incident.append(f"a.{specs[src]['pk']} IN ${src}")
            if dir in ("in", "both") and dst in grouped:
                incident.append(f"b.{specs[dst]['pk']} IN ${dst}")
            if not incident:
                continue
            guards = ["(" + " OR ".join(incident) + ")"]
            for alias, endpoint in (("a", src), ("b", dst)):
                if "owner_id" in specs[endpoint]["cols"]:
                    guards.append(f"{alias}.owner_id = $owner")
                elif endpoint == "Domain" and src == dst == "Domain":
                    guards.append(f"{alias}.name IN $visible")
            if type and rel_name != label:
                guards.append("r.type = $type")
                params["type"] = type
            evidence = "r.evidence" if "evidence" in rel["props"] else "CAST(NULL AS STRING)"
            confidence = "r.confidence" if "confidence" in rel["props"] else "CAST(NULL AS DOUBLE)"
            subtype = "r.type" if "type" in rel["props"] else "CAST(NULL AS STRING)"
            created = "r.created" if "created" in rel["props"] else "CAST(NULL AS STRING)"
            role = "r.role" if "role" in rel["props"] else "CAST(NULL AS STRING)"
            origin = "r.origin" if "origin" in rel["props"] else "CAST(NULL AS STRING)"
            eprops = "r.props" if "props" in rel["props"] else "CAST(NULL AS STRING)"
            arms.append(f"MATCH (a:{src})-[r:{label}]->(b:{dst}) WHERE "
                        + " AND ".join(guards)
                        + f" RETURN a.{specs[src]['pk']} AS source, b.{specs[dst]['pk']} AS target, "
                        f"'{src}' AS source_label, '{dst}' AS target_label, '{label}' AS type, "
                        f"{evidence} AS evidence, {confidence} AS confidence, {subtype} AS subtype, "
                        f"{created} AS created, {role} AS role, {origin} AS origin, {eprops} AS raw_props")
        res = read(" UNION ALL ".join(arms), params) if arms else {"executed": True, "rows": []}
        if not res["executed"]:
            return {**base, "error": res.get("error"), "note": res.get("note", "")}
        from .query_base import _props_to_obj
        edges = [_row_to_edge(r, _props_to_obj) for r in res["rows"]]
        edges.sort(key=lambda e: (e["from"], e["to"], e["type"],
                                  str(e.get("subtype", "")), str(e["evidence"]),
                                  str(e["confidence"])))
        page = edges[offset:offset + limit]
        has_more = offset + len(page) < len(edges)
        from .belief_contract import annotate
        annotate(page, store=store, owner=owner)
        return {**base, "executed": True, "nodes": ids, "missing_nodes": missing,
                **({"node": node, "found": node in found} if node is not None else {}),
                "edges": page, "count": len(edges),
                "edges_truncated": has_more,
                **({"offset": offset, "has_more": has_more,
                    "next_offset": offset + len(page) if has_more else None} if offset else {})}
