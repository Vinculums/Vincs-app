# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from store import validity as _vy
from store import pkns
from store.backend import Seed
from store.querybase import dialect_plan, traversal_plan
from store.embedded_schema import wiki_pairs_open
from store.querybase import _VALIDITY_EMPTY, _validity_cols, domain_subtree_where

from .graph_layout import _domain_path, _shared_prefix, layout_positions
from .graph_rank import PRIZE_REACH_CAP, _prize_pick, attach_ppr
from .graph_entity_types import _attach_entity_types
from .query_base import (
    BASIS_CONTENT,
    BASIS_RECORDED,
    QueryPlan,
    _CONCEPT_READ_PATTERN,
    _GRAPH_READ_PAIRS,
    _RECORD_RELS,
    _SEMANTIC_PK,
    _WIKI_READ_PAIRS,
    _bridge_owner_pred,
    _props_to_obj,
    _seed_table,
    _topic_description_mirrors_by_domain,
    _track_cols,
    execute,
    near_nodes,
    normalize_domains,
)


def domains_plan(*, owner: str | None = None) -> QueryPlan:
    where = "WHERE e.owner_id = $owner AND e.domain IS NOT NULL" if owner else "WHERE e.domain IS NOT NULL"
    params: dict = {"owner": owner} if owner else {}
    cypher = (
        f"MATCH (e:Episode) {where} "
        "RETURN e.domain AS domain, count(*) AS episodes "
        "ORDER BY episodes DESC"
    )
    return QueryPlan("domains", cypher, params, note="open-domain discovery (data-driven, not a fixed list)")


def graph_plan(*, owner: str, domain: str | None = None,
               domains: list[str] | None = None) -> QueryPlan:
    where = ["c.owner_id = $owner"]
    params: dict = {"owner": owner}
    doms = normalize_domains(domain, domains)
    if doms:
        where.append(domain_subtree_where(["c.domain"], doms, params))
    clause = "WHERE " + " AND ".join(where)
    render = lambda rt: (  # noqa: E731
        f"MATCH (c:Concept) {clause} "
        f"OPTIONAL MATCH (c)-[r:{_CONCEPT_READ_PATTERN}]->(d:Concept) WHERE d.owner_id = $owner "
        "RETURN c.concept_id AS id, c.title AS label, c.domain AS domain, "
        "c.props AS props, c.tags AS tags, "
        "coalesce(c.created, c.updated_at, '') AS ts, "
        "coalesce(c.content_time, '') AS content_ts, "
        + rt("r") + " AS rel, r.evidence AS evidence, r.confidence AS confidence, "
        "r.created AS edge_created, "
        "d.concept_id AS target, d.domain AS target_domain, "
        "d.title AS target_label, d.props AS target_props, d.tags AS target_tags, "
        "coalesce(d.created, d.updated_at, '') AS target_ts, "
        "coalesce(d.content_time, '') AS target_content_ts, "
        "coalesce(c.one_liner, '') AS one_liner, "
        "coalesce(d.one_liner, '') AS target_one_liner, "
        + _vy.expr("c", "from", blank=True) + " AS valid_from, " + _vy.expr("c", "until", blank=True) + " AS valid_until, "
        + _vy.expr("d", "from", blank=True) + " AS target_valid_from, "
        + _vy.expr("d", "until", blank=True) + " AS target_valid_until, "
        + _track_cols("c") + ", " + _track_cols("d", "target_")
    )
    return dialect_plan("graph", render, params, note="learning knowledge-graph (concepts + relations)")


def shape_graph(rows: list[dict]) -> dict:
    nodes: dict[str, dict] = {}

    def _node(nid, label, dom, props=None, tags=None, kind=None, domain2=None, ts=None,
              content_ts=None, one_liner=None, rev=None, updated_at=None,
              valid_from=None, valid_until=None, _vf=None, _vu=None):
        if nid not in nodes:
            props_obj = (_vy.merge_props(props, _vf, _vu)
                         if kind == "decision" else _props_to_obj(props))
            nodes[nid] = {"id": nid, "label": label or nid, "domain": dom or "",
                          "kind": kind or "concept", "degree": 0,
                          "props": props_obj, "tags": list(tags or []),
                          "ts": ts or "", "content_ts": content_ts or "",
                          "one_liner": one_liner or "",
                          "rev": rev or 0, "updated_at": updated_at or "",
                          "valid_from": valid_from or "",
                          "valid_until": valid_until or ""}
            if domain2:
                nodes[nid]["domain2"] = domain2
        else:
            if ts and not nodes[nid]["ts"]:
                nodes[nid]["ts"] = ts
            if content_ts and not nodes[nid].get("content_ts"):
                nodes[nid]["content_ts"] = content_ts
            if one_liner and not nodes[nid].get("one_liner"):
                nodes[nid]["one_liner"] = one_liner
            if rev and not nodes[nid].get("rev"):
                nodes[nid]["rev"] = rev
            if updated_at and not nodes[nid].get("updated_at"):
                nodes[nid]["updated_at"] = updated_at
            if valid_from and not nodes[nid].get("valid_from"):
                nodes[nid]["valid_from"] = valid_from
            if valid_until and not nodes[nid].get("valid_until"):
                nodes[nid]["valid_until"] = valid_until
            if kind == "decision" and (_vf is not None or _vu is not None):
                nodes[nid]["props"] = _vy.merge_props(nodes[nid]["props"], _vf, _vu)
        return nodes[nid]

    edges: list[dict] = []
    for r in rows:
        nid = r.get("id")
        if not nid:
            continue
        _node(nid, r.get("label"), r.get("domain"), r.get("props"), r.get("tags"),
              r.get("kind"), r.get("domain2"), r.get("ts"), r.get("content_ts"),
              r.get("one_liner"), r.get("rev"), r.get("updated_at"),
              r.get("valid_from"), r.get("valid_until"),
              r.get("_vf"), r.get("_vu"))
        tgt = r.get("target")
        if tgt:
            _node(tgt, r.get("target_label"), r.get("target_domain"),
                  r.get("target_props"), r.get("target_tags"), r.get("target_kind"),
                  ts=r.get("target_ts"), content_ts=r.get("target_content_ts"),
                  one_liner=r.get("target_one_liner"), rev=r.get("target_rev"),
                  updated_at=r.get("target_updated_at"),
                  valid_from=r.get("target_valid_from"),
                  valid_until=r.get("target_valid_until"),
                  _vf=r.get("target__vf"), _vu=r.get("target__vu"))
            src_dom, tgt_dom = r.get("domain"), r.get("target_domain")
            cross = bool(src_dom and tgt_dom and src_dom != tgt_dom)
            edge = {"source": nid, "target": tgt,
                    "type": r.get("rel") or "RELATED_TO", "cross_domain": cross}
            if r.get("role"):
                edge["role"] = r["role"]
            if r.get("confidence") is not None:
                edge["confidence"] = float(r["confidence"])
            if r.get("evidence"):
                edge["evidence"] = r["evidence"]
            if r.get("edge_props"):
                ep = _props_to_obj(r["edge_props"])
                if ep:
                    edge["props"] = ep
            edges.append(edge)
            nodes[nid]["degree"] += 1
            nodes[tgt]["degree"] += 1
    return {"nodes": list(nodes.values()), "edges": edges}


def _derive_bridge_domains(shaped: dict) -> None:
    nodes = shaped.get("nodes") or []
    doms = {n.get("id"): n.get("domain") or "" for n in nodes}
    bridges = {n.get("id") for n in nodes if n.get("kind") == "bridge"}
    if not bridges:
        return
    ends: dict[str, list[str]] = {}
    for e in shaped.get("edges") or []:
        if (e.get("type") or "") != "CONNECTS":
            continue
        s, t = e.get("source"), e.get("target")
        if s in bridges and t in doms:
            ends.setdefault(s, []).append(t)
        if t in bridges and s in doms:
            ends.setdefault(t, []).append(s)
    for n in nodes:
        if n.get("id") in bridges:
            n["domain"] = "/".join(_shared_prefix(
                [_domain_path(doms.get(t, "")) for t in ends.get(n["id"], ())]))


def subgraph_ids_plan(seed: str, *, depth: int = 2, owner: str | None = None,
                      seed_label: str = "Concept") -> QueryPlan:
    depth = max(1, min(int(depth), 4))
    return traversal_plan("subgraph_ids", note=f"seed+depth reach set (depth={depth}, SHORTEST)",
                     traversal=("reach", (Seed(seed_label, seed), depth),
                                {"target_labels": ("Concept",), "owner": owner}))


def subgraph_hops_plan(seed: str, *, depth: int = 2, owner: str | None = None,
                       seed_label: str = "Concept") -> QueryPlan:
    depth = max(1, min(int(depth), 4))
    return traversal_plan("subgraph_hops", note=f"seed+depth reach set with hop counts (depth={depth})",
                     traversal=("reach", (Seed(seed_label, seed), depth),
                                {"target_labels": ("Concept",), "with_depth": True, "owner": owner}))


def record_subgraph_ids_plan(seed: str, *, depth: int = 2,
                             owner: str | None = None) -> QueryPlan:
    depth = max(1, min(int(depth), 4))
    return traversal_plan("record_subgraph_ids", note=f"record seed reach over record relations (depth={depth})",
                     traversal=("reach", (Seed("Record", seed), depth),
                                {"rels": _RECORD_RELS, "target_labels": ("Record",),
                                 "with_depth": True, "owner": owner}))


def record_relation_rows_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = "(a.record_id IN $ids OR b.record_id IN $ids)"
    if owner:
        where += " AND a.owner_id = $owner AND b.owner_id = $owner"
        params["owner"] = owner

    def cols(alias: str, prefix: str = "") -> str:
        nid = "target" if prefix else "id"
        return (
            f"{alias}.record_id AS {nid}, {alias}.title AS {prefix}label, "
            f"{alias}.domain AS {prefix}domain, {alias}.props AS {prefix}props, "
            f"coalesce({alias}.tags, []) AS {prefix}tags, 'record' AS {prefix}kind, "
            f"coalesce({alias}.created, {alias}.updated_at, '') AS {prefix}ts, "
            f"coalesce({alias}.content_time, '') AS {prefix}content_ts, '' AS {prefix}one_liner, "
            f"{_vy.cols(alias, prefix)}, "
            + _track_cols(alias, prefix))

    render = lambda rt: (  # noqa: E731
        f"MATCH (a:Record)-[r:{'|'.join(_RECORD_RELS)}]->(b:Record) WHERE {where} "
        "RETURN " + cols("a") + ", " + cols("b", "target_") + ", "
        + rt("r") + " AS rel, r.evidence AS evidence, r.confidence AS confidence"
    )
    return dialect_plan("record_relations_rows", render, params,
                     note="record-to-record relation rows for id set")


def decision_seed_rows_plan(seed: str, *, owner: str | None = None,
                            other: str = "Concept", outgoing: bool = True,
                            rels: str = "PREREQUISITE_OF|DERIVES_FROM|INHERITS_FROM"
                            ) -> QueryPlan:
    params: dict = {"seed": pkns.key(owner, seed)}
    s_where, o_where = "s.decision_id = $seed", ""
    if owner:
        s_where += " AND s.owner_id = $owner"
        o_where = " WHERE o.owner_id = $owner"
        params["owner"] = owner
    o_pk = _SEMANTIC_PK[other]
    o_kind = other.lower()
    o_ol = "coalesce(o.one_liner, '')" if other == "Concept" else "''"
    o_ct = "coalesce(o.content_time, '')" if other == "Concept" else "''"
    s_cols = ("s.decision_id AS {i}, s.title AS {p}label, s.domain AS {p}domain, "
              "s.props AS {p}props, coalesce(s.tags, []) AS {p}tags, "
              "'decision' AS {p}kind, coalesce(s.created, s.updated_at, '') AS {p}ts, "
              "'' AS {p}content_ts, '' AS {p}one_liner, "
              + _vy.decision_expr("s", "{p}") + ", ")
    o_dec = (_vy.decision_expr("o", "{p}") if other == "Decision"
             else "CAST(NULL AS STRING) AS {p}_vf, CAST(NULL AS STRING) AS {p}_vu")
    o_cols = (f"o.{o_pk} AS {{i}}, o.title AS {{p}}label, o.domain AS {{p}}domain, "
              "o.props AS {p}props, coalesce(o.tags, []) AS {p}tags, "
              f"'{o_kind}' AS {{p}}kind, coalesce(o.created, o.updated_at, '') AS {{p}}ts, "
              f"{o_ct} AS {{p}}content_ts, {o_ol} AS {{p}}one_liner, "
              f"{o_dec}, ")
    src, dst = (s_cols, o_cols) if outgoing else (o_cols, s_cols)
    src_a, dst_a = ("s", "o") if outgoing else ("o", "s")
    if outgoing:
        pattern = f"(s)-[r:{rels}]->(o:{other})"
    else:
        pattern = f"(o:{other})-[r:{rels}]->(s)"
    render = lambda rt: (  # noqa: E731
        f"MATCH (s:Decision) WHERE {s_where} "
        f"MATCH {pattern}{o_where} "
        "RETURN " + src.format(p="", i="id") + dst.format(p="target_", i="target")
        + rt("r") + " AS rel, r.evidence AS evidence, r.confidence AS confidence, "
        + _track_cols(src_a) + ", " + _track_cols(dst_a, "target_")
    )
    return dialect_plan("graph_decision_seed", render, params,
                     note=f"decision seed edges ({'out' if outgoing else 'in'} {other})")


def graph_rows_for_ids_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    c_where, d_where = "c.concept_id IN $ids", ""
    if owner:
        c_where += " AND c.owner_id = $owner"
        d_where = " WHERE d.owner_id = $owner"
        params["owner"] = owner
    render = lambda rt: (  # noqa: E731
        f"MATCH (c:Concept) WHERE {c_where} "
        f"OPTIONAL MATCH (c)-[r:{_CONCEPT_READ_PATTERN}]->(d:Concept){d_where} "
        "RETURN c.concept_id AS id, c.title AS label, c.domain AS domain, "
        "c.props AS props, c.tags AS tags, "
        "coalesce(c.created, c.updated_at, '') AS ts, "
        "coalesce(c.content_time, '') AS content_ts, "
        + rt("r") + " AS rel, r.evidence AS evidence, r.confidence AS confidence, "
        "r.created AS edge_created, r.origin AS origin, "
        "d.concept_id AS target, d.domain AS target_domain, "
        "d.title AS target_label, d.props AS target_props, d.tags AS target_tags, "
        "coalesce(d.created, d.updated_at, '') AS target_ts, "
        "coalesce(d.content_time, '') AS target_content_ts, "
        "coalesce(c.one_liner, '') AS one_liner, "
        "coalesce(d.one_liner, '') AS target_one_liner, "
        + _vy.expr("c", "from", blank=True) + " AS valid_from, " + _vy.expr("c", "until", blank=True) + " AS valid_until, "
        + _vy.expr("d", "from", blank=True) + " AS target_valid_from, "
        + _vy.expr("d", "until", blank=True) + " AS target_valid_until, "
        + _track_cols("c") + ", " + _track_cols("d", "target_")
    )
    return dialect_plan("graph", render, params, note="subgraph rows for id set")


def bridge_rows_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                     ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    where = [_bridge_owner_pred("b"), "c.owner_id = $owner"]
    params: dict = {"owner": owner}
    if doms:
        where.append(domain_subtree_where(
            ["b.source_domain", "b.target_domain"], doms, params))
    if ids:
        params["ids"] = pkns.keys(owner, ids)
    arms = []
    for t_label, t_pk in _SEMANTIC_PK.items():
        arm_where = list(where)
        if ids:
            arm_where.append(f"(c.{t_pk} IN $ids OR b.bridge_id IN $ids)")
        concept = t_label == "Concept"
        arms.append(
            f"MATCH (b:Bridge)-[r:CONNECTS]->(c:{t_label}) "
            f"WHERE {' AND '.join(arm_where)} "
            "RETURN b.bridge_id AS id, b.title AS label, b.source_domain AS domain, "
            "b.target_domain AS domain2, b.props AS props, 'bridge' AS kind, "
            "coalesce(b.created, b.updated_at, '') AS ts, "
            "'CONNECTS' AS rel, r.role AS role, "
            f"c.{t_pk} AS target, c.domain AS target_domain, c.title AS target_label, "
            f"c.props AS target_props, c.tags AS target_tags, '{t_label.lower()}' AS target_kind, "
            "coalesce(c.created, c.updated_at, '') AS target_ts, "
            + ("coalesce(c.content_time, '') AS target_content_ts, "
               "coalesce(c.one_liner, '') AS target_one_liner, " if concept else
               "'' AS target_content_ts, '' AS target_one_liner, ")
            + (_vy.decision_expr("c", "target_") if t_label == "Decision" else
               "CAST(NULL AS STRING) AS target__vf, CAST(NULL AS STRING) AS target__vu") + ", "
            + _track_cols("b") + ", " + _track_cols("c", "target_"))
    return QueryPlan("graph_axis_bridge", " UNION ALL ".join(arms), params,
                     note="bridge axis rows (F2)")


def episode_rows_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                      ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    where = ["e.owner_id = $owner", "c.owner_id = $owner"]
    params: dict = {"owner": owner}
    if doms:
        where.append(domain_subtree_where(["e.domain", "c.domain"], doms, params))
    if ids:
        where.append("(c.concept_id IN $ids OR e.episode_id IN $ids)")
        params["ids"] = pkns.keys(owner, ids)
    cypher = (
        "MATCH (e:Episode)-[r:ABOUT]->(c:Concept) "
        f"WHERE {' AND '.join(where)} "
        "RETURN e.episode_id AS id, e.title AS label, e.domain AS domain, "
        "e.props AS props, coalesce(e.tags, []) AS tags, 'episode' AS kind, "
        "coalesce(e.date, e.updated_at, '') AS ts, "
        "'ABOUT' AS rel, r.evidence AS evidence, r.confidence AS confidence, "
        "c.concept_id AS target, c.domain AS target_domain, c.title AS target_label, "
        "c.props AS target_props, c.tags AS target_tags, 'concept' AS target_kind, "
        "coalesce(c.created, c.updated_at, '') AS target_ts, "
        "coalesce(c.content_time, '') AS target_content_ts, "
        "coalesce(c.one_liner, '') AS target_one_liner, "
        + _track_cols("e") + ", " + _track_cols("c", "target_")
    )
    return QueryPlan("graph_axis_episode", cypher, params, note="episode axis rows (F2/F4)")


def record_rows_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                     ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    where = ["rc.owner_id = $owner", "c.owner_id = $owner"]
    params: dict = {"owner": owner}
    if doms:
        where.append(domain_subtree_where(["rc.domain", "c.domain"], doms, params))
    if ids:
        params["ids"] = pkns.keys(owner, ids)
    arms = []
    for t_label, t_pk in _SEMANTIC_PK.items():
        arm_where = list(where)
        if ids:
            arm_where.append(f"(c.{t_pk} IN $ids OR rc.record_id IN $ids)")
        concept = t_label == "Concept"
        arms.append(
            f"MATCH (rc:Record)-[r:ATTACHES_TO]->(c:{t_label}) "
            f"WHERE {' AND '.join(arm_where)} "
            "RETURN rc.record_id AS id, rc.title AS label, rc.domain AS domain, "
            "rc.props AS props, coalesce(rc.tags, []) AS tags, 'record' AS kind, "
            "coalesce(rc.created, rc.updated_at, '') AS ts, "
            "coalesce(rc.content_time, '') AS content_ts, "
            "'ATTACHES_TO' AS rel, r.type AS role, "
            "r.evidence AS evidence, r.confidence AS confidence, "
            f"c.{t_pk} AS target, c.domain AS target_domain, c.title AS target_label, "
            f"c.props AS target_props, c.tags AS target_tags, '{t_label.lower()}' AS target_kind, "
            "coalesce(c.created, c.updated_at, '') AS target_ts, "
            + ("coalesce(c.content_time, '') AS target_content_ts, "
               "coalesce(c.one_liner, '') AS target_one_liner, " if concept else
               "'' AS target_content_ts, '' AS target_one_liner, ")
            + (_vy.decision_expr("c", "target_") if t_label == "Decision" else
               "CAST(NULL AS STRING) AS target__vf, CAST(NULL AS STRING) AS target__vu") + ", "
            + _track_cols("rc") + ", " + _track_cols("c", "target_") + ", "
            + _validity_cols("rc"))
    return QueryPlan("graph_axis_record", " UNION ALL ".join(arms), params,
                     note="record axis rows (F2)")


def decision_rows_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                       ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    where = ["d.owner_id = $owner", "c.owner_id = $owner"]
    params: dict = {"owner": owner}
    if doms:
        where.append(domain_subtree_where(["d.domain", "c.domain"], doms, params))
    if ids:
        where.append("(c.concept_id IN $ids OR d.decision_id IN $ids)")
        params["ids"] = pkns.keys(owner, ids)
    cypher = (
        "MATCH (d:Decision)-[r:ABOUT]->(c:Concept) "
        f"WHERE {' AND '.join(where)} "
        "RETURN d.decision_id AS id, d.title AS label, d.domain AS domain, "
        "d.props AS props, " + _vy.decision_expr("d") + ", coalesce(d.tags, []) AS tags, 'decision' AS kind, "
        "coalesce(d.created, d.updated_at, '') AS ts, "
        "'ABOUT' AS rel, r.evidence AS evidence, r.confidence AS confidence, "
        "c.concept_id AS target, c.domain AS target_domain, c.title AS target_label, "
        "c.props AS target_props, c.tags AS target_tags, 'concept' AS target_kind, "
        "coalesce(c.created, c.updated_at, '') AS target_ts, "
        "coalesce(c.content_time, '') AS target_content_ts, "
        "coalesce(c.one_liner, '') AS target_one_liner, "
        + _track_cols("d") + ", " + _track_cols("c", "target_")
    )
    return QueryPlan("graph_axis_decision", cypher, params, note="decision axis rows (v12)")


def decision_relation_rows_plan(*, owner: str, domain: str | None = None,
                                domains: list[str] | None = None,
                                ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    params: dict = {"owner": owner}
    pairs: dict[tuple, list[str]] = {}
    for pair, rels in _GRAPH_READ_PAIRS.items():
        sl, _sp, dl, _dp = pair
        if (sl, dl) == ("Concept", "Concept"):
            continue
        selected = [rel for rel in rels if not (rel == "ABOUT" and dl == "Concept")]
        if selected:
            pairs[pair] = selected
    if wiki_pairs_open(owner):
        for pair, rels in _WIKI_READ_PAIRS.items():
            pairs.setdefault(pair, []).extend(rels)
    if ids is not None:
        params["ids"] = pkns.keys(owner, ids)

    def cols(alias: str, label: str, pk: str, prefix: str = "") -> str:
        nid = "target" if prefix else "id"
        time_col = "date" if label == "Episode" else "created"
        ol = f"coalesce({alias}.one_liner, '')" if label == "Concept" else "''"
        ct = (f"coalesce({alias}.content_time, '')" if label in ("Concept", "Record")
              else "''")
        vf, vu = ((_vy.expr(alias, "from", blank=True), _vy.expr(alias, "until", blank=True))
                  if label in ("Record", "Concept") else ("''", "''"))
        dec = (_vy.decision_expr(alias, prefix) if label == "Decision"
               else f"CAST(NULL AS STRING) AS {prefix}_vf, CAST(NULL AS STRING) AS {prefix}_vu")
        return (
            f"{alias}.{pk} AS {nid}, {alias}.title AS {prefix}label, "
            f"{alias}.domain AS {prefix}domain, {alias}.props AS {prefix}props, "
            f"coalesce({alias}.tags, []) AS {prefix}tags, '{label.lower()}' AS {prefix}kind, "
            f"coalesce({alias}.{time_col}, {alias}.updated_at, '') AS {prefix}ts, "
            f"{ct} AS {prefix}content_ts, {ol} AS {prefix}one_liner, "
            f"{vf} AS {prefix}valid_from, {vu} AS {prefix}valid_until, {dec}, "
            + _track_cols(alias, prefix)
        )

    arms = []
    for (sl, sp, dl, dp), rels in pairs.items():
        where = ["a.owner_id = $owner", "b.owner_id = $owner"]
        if ids is not None:
            where.append(f"(a.{sp} IN $ids OR b.{dp} IN $ids)")
        elif doms:
            where.append(domain_subtree_where(["a.domain", "b.domain"], doms, params))
        arms.append(
            f"MATCH (a:{sl})-[r:{'|'.join(rels)}]->(b:{dl}) "
            f"WHERE {' AND '.join(where)} RETURN "
            + cols("a", sl, sp) + ", " + cols("b", dl, dp, "target_") + ", "
            "{rel} AS rel, r.evidence AS evidence, r.confidence AS confidence"
        )
    joined = " UNION ALL ".join(arms)
    return dialect_plan("graph_decision_relations", lambda rt: joined.replace("{rel}", rt("r")), params,
                     note="decision relations outside the existing attachment axes")


def typed_relation_rows_plan(*, owner: str, domain: str | None = None,
                             domains: list[str] | None = None,
                             ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    params: dict = {"owner": owner}
    if ids is not None:
        params["ids"] = pkns.keys(owner, ids)
    pairs = (
        ("Entity", "entity_id", "Entity", "entity_id"),
        ("Entity", "entity_id", "Concept", "concept_id"),
        ("Concept", "concept_id", "Entity", "entity_id"),
        ("Entity", "entity_id", "Decision", "decision_id"),
        ("Decision", "decision_id", "Entity", "entity_id"),
    )

    def cols(alias: str, label: str, pk: str, prefix: str = "") -> str:
        nid = "target" if prefix else "id"
        ts_expr = (f"coalesce({alias}.updated_at, '')" if label == "Entity"
                   else f"coalesce({alias}.created, {alias}.updated_at, '')")
        ol = f"coalesce({alias}.one_liner, '')" if label == "Concept" else "''"
        ct = f"coalesce({alias}.content_time, '')" if label == "Concept" else "''"
        vf, vu = ((_vy.expr(alias, "from", blank=True), _vy.expr(alias, "until", blank=True))
                  if label == "Concept" else ("''", "''"))
        dec = (_vy.decision_expr(alias, prefix) if label == "Decision"
               else f"CAST(NULL AS STRING) AS {prefix}_vf, CAST(NULL AS STRING) AS {prefix}_vu")
        return (
            f"{alias}.{pk} AS {nid}, {alias}.title AS {prefix}label, "
            f"coalesce({alias}.domain, '') AS {prefix}domain, {alias}.props AS {prefix}props, "
            f"coalesce({alias}.tags, []) AS {prefix}tags, '{label.lower()}' AS {prefix}kind, "
            f"{ts_expr} AS {prefix}ts, {ct} AS {prefix}content_ts, {ol} AS {prefix}one_liner, "
            f"{vf} AS {prefix}valid_from, {vu} AS {prefix}valid_until, {dec}, "
            + _track_cols(alias, prefix)
        )

    arms = []
    for sl, sp, dl, dp in pairs:
        where = ["a.owner_id = $owner", "b.owner_id = $owner"]
        if ids is not None:
            where.append(f"(a.{sp} IN $ids OR b.{dp} IN $ids)")
        elif doms:
            where.append(domain_subtree_where(["a.domain", "b.domain"], doms, params))
        arms.append(
            f"MATCH (a:{sl})-[r:TYPED]->(b:{dl}) "
            f"WHERE {' AND '.join(where)} RETURN "
            + cols("a", sl, sp) + ", " + cols("b", dl, dp, "target_") + ", "
            "r.type AS rel, r.evidence AS evidence, r.confidence AS confidence, "
            "r.props AS edge_props"
        )
    return QueryPlan("graph_typed_relations", " UNION ALL ".join(arms), params,
                     note="TYPED relations across Entity, Concept and Decision (v26)")


_GRAPH_AXIS_PLANS = (bridge_rows_plan, episode_rows_plan, record_rows_plan,
                     decision_rows_plan)
_GRAPH_READ_PLANS = _GRAPH_AXIS_PLANS + (decision_relation_rows_plan, typed_relation_rows_plan)


def entity_subgraph_ids_plan(seed: str, *, depth: int = 2,
                             owner: str | None = None) -> QueryPlan:
    depth = max(1, min(int(depth), 4))
    return traversal_plan("entity_subgraph_ids", note=f"entity seed traversal (depth={depth})",
                     traversal=("reach", (Seed("Entity", seed), depth),
                                {"target_labels": ("Entity", "Concept", "Decision"),
                                 "semantics": "trail", "include_seed": True, "owner": owner}))


def entity_rows_for_ids_plan(ids: list[str], *, owner: str | None = None) -> QueryPlan:
    params: dict = {"ids": pkns.keys(owner, ids)}
    e_where, d_where = "e.entity_id IN $ids", ""
    if owner:
        e_where += " AND e.owner_id = $owner"
        d_where = " WHERE d.owner_id = $owner"
        params["owner"] = owner
    cypher = (
        f"MATCH (e:Entity) WHERE {e_where} "
        f"OPTIONAL MATCH (e)-[r:TYPED]->(d:Entity){d_where} "
        "RETURN e.entity_id AS id, e.title AS label, coalesce(e.domain, '') AS domain, "
        "e.props AS props, coalesce(e.tags, []) AS tags, 'entity' AS kind, "
        "coalesce(e.updated_at, '') AS ts, "
        "r.type AS rel, r.evidence AS evidence, r.confidence AS confidence, r.props AS edge_props, "
        "d.entity_id AS target, coalesce(d.domain, '') AS target_domain, "
        "d.title AS target_label, d.props AS target_props, coalesce(d.tags, []) AS target_tags, "
        "'entity' AS target_kind, "
        + _track_cols("e") + ", " + _track_cols("d", "target_")
    )
    return QueryPlan("entity_graph", cypher, params, note="entity rows for id set (TYPED)")


_SEED_FIELDS: dict[str, dict[str, str]] = {
    "Concept": {"domain": "n.domain", "tags": "n.tags", "props": "n.props",
                "ts": "coalesce(n.created, n.updated_at, '')",
                "content_ts": "coalesce(n.content_time, '')"},
    "Record": {"domain": "n.domain", "tags": "n.tags", "props": "n.props",
               "ts": "coalesce(n.created, n.updated_at, '')",
               "content_ts": "coalesce(n.content_time, '')"},
    "Decision": {"domain": "n.domain", "tags": "n.tags", "props": "n.props",
                 "ts": "coalesce(n.created, n.updated_at, '')",
                 "_vf": _vy.expr("n", "from"), "_vu": _vy.expr("n", "until")},
    "Episode": {"domain": "n.domain", "tags": "n.tags", "props": "n.props",
                "ts": "coalesce(n.date, n.updated_at, '')"},
    "Bridge": {"props": "n.props", "ts": "coalesce(n.created, n.updated_at, '')"},
    "Entity": {"domain": "n.domain", "tags": "n.tags", "props": "n.props",
               "ts": "coalesce(n.updated_at, '')"},
}


def seed_lookup_plan(seed: str, *, owner: str | None = None) -> QueryPlan:
    label, pk = _seed_table(seed)
    params: dict = {"seed": pkns.key(owner, seed)}
    where = f"n.{pk} = $seed"
    if owner:
        where += (f" AND {_bridge_owner_pred('n')}" if label == "Bridge"
                  else " AND n.owner_id = $owner")
        params["owner"] = owner
    extra = _SEED_FIELDS.get(label, {})
    cols = ", ".join([f"n.{pk} AS id", "n.title AS title"]
                     + [f"{expr} AS {alias}" for alias, expr in extra.items()])
    cypher = f"MATCH (n:{label}) WHERE {where} RETURN {cols}"
    return QueryPlan("seed_lookup", cypher, params, note=f"seed existence probe ({label})")


def _apply_basis(shaped: dict, basis: str) -> str:
    if basis != BASIS_CONTENT:
        return BASIS_RECORDED
    for n in shaped.get("nodes", []):
        n["ts"] = n.get("content_ts") or ""
    return BASIS_CONTENT


def _order_graph_result(shaped: dict) -> None:
    shaped["nodes"].sort(key=lambda n: n["id"])
    shaped["edges"].sort(key=lambda e: (
        e["source"], e["target"], e["type"],
        json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",", ":"))))


TOPIC_MEMBERS_LIMIT = 120


def _seed_topic_members(seed: str, nodes: list, max_nodes, owner: str, cfg, store) -> dict | None:
    if len(nodes) != 1 or nodes[0].get("id") != seed:
        return None
    topic = str(nodes[0].get("domain") or "").strip()
    if not topic:
        return None
    limit = max(1, min(int(max_nodes or TOPIC_MEMBERS_LIMIT), TOPIC_MEMBERS_LIMIT))
    got = topic_nodes(topic, owner=owner, limit=limit, cfg=cfg, store=store)
    if not got.get("executed") or got.get("error"):
        return None
    rows = [{"id": r["id"], "kind": r["kind"], "title": r["title"], "domain": r["domain"]}
            for r in got.get("rows", [])]
    if not [r for r in rows if r["id"] != seed]:
        return None
    return {"topic": got.get("topic") or topic, "rows": rows, "total": got.get("total", len(rows)),
            "truncated": bool(got.get("truncated")),
            "note": (f"the seed has no graph neighbours; these are the members of its topic "
                     f"{topic} as vinc_topic_nodes lists them, not graph nodes or edges")}


def graph(*, owner: str, domain: str | None = None, seed: str | None = None,
          depth: int = 2, layout: str = "radial", basis: str = BASIS_RECORDED,
          domains: list[str] | None = None, cone: float = 1.0,
          max_nodes: int | None = None, select: str = "layers",
          cfg=None, store=None, entity_type=None, rel_type=None, infer=None, include_inferred=None, as_of=None) -> dict:
    from . import type_reads
    if type_reads.asked(entity_type, rel_type, infer, include_inferred):
        return type_reads.dispatch(graph, locals(), (), lambda st, spec, res: type_reads.graph_apply(st, owner, seed or "", res, spec), drop_as_of=True)
    if as_of not in (None, ""):
        raise ValueError("as_of on graph requires a type parameter (entity_type, rel_type, infer, or include_inferred)")
    if seed:
        seed_label = _seed_table(seed)[0]
        entity_seed = seed_label == "Entity"
        decision_seed = seed_label == "Decision"
        record_seed = seed_label == "Record"
        budget: dict | None = None
        if record_seed:
            ids_res = execute(record_subgraph_ids_plan(seed, depth=depth, owner=owner),
                              cfg, store=store)
        elif entity_seed:
            ids_res = execute(entity_subgraph_ids_plan(seed, depth=depth, owner=owner),
                              cfg, store=store)
        elif max_nodes and int(depth) > 1:
            ids_res = execute(subgraph_hops_plan(
                seed, depth=depth, owner=owner,
                seed_label="Decision" if decision_seed else "Concept"), cfg, store=store)
        elif decision_seed:
            ids_res = execute(subgraph_ids_plan(seed, depth=depth, owner=owner,
                                                seed_label="Decision"), cfg, store=store)
        else:
            ids_res = execute(subgraph_ids_plan(seed, depth=depth, owner=owner),
                              cfg, store=store)
        if not ids_res.get("executed"):
            return {"kind": "graph", "executed": False, "seed": seed, "depth": depth,
                    "nodes": [], "edges": [], "note": ids_res.get("note", "")}
        reach_rows = [r for r in ids_res.get("rows", []) if r.get("id")]
        selection: dict | None = None
        prized = False
        if (select == "prize" and max_nodes and int(depth) > 1 and not entity_seed
                and len(reach_rows) > int(max_nodes)):
            picked: list[str] | None = None
            if decision_seed or record_seed:
                why = "prize selection ranks from concept seeds only"
            elif len(reach_rows) > PRIZE_REACH_CAP:
                why = (f"reach {len(reach_rows)} is over the prize-selection cap of "
                       f"{PRIZE_REACH_CAP}")
            else:
                picked, why = _prize_pick(seed, reach_rows, int(max_nodes), owner=owner,
                                          cfg=cfg, store=store)
            if picked:
                keep_ids = set(picked)
                selection = {"method": "prize", "max_nodes": int(max_nodes),
                             "reach": len(reach_rows), "kept": len(keep_ids - {seed}),
                             "note": why}
                reach_rows = [r for r in reach_rows if r["id"] in keep_ids]
                prized = True
            else:
                selection = {"method": "layers", "requested": "prize",
                             "note": f"{why}, so depth was cut by layer"}
        if max_nodes and int(depth) > 1 and not entity_seed and not prized:
            want = max(1, min(int(depth), 4))
            hops = {r["id"]: int(r.get("hops") or 1) for r in reach_rows}
            served = 1
            for k in range(1, want + 1):
                if sum(1 for h in hops.values() if h <= k) <= int(max_nodes):
                    served = k
                else:
                    break
            if served < want:
                budget = {"requested_depth": want, "served_depth": served,
                          "reach_at_requested": len(hops),
                          "reach_served": sum(1 for h in hops.values() if h <= served),
                          "max_nodes": int(max_nodes)}
                reach_rows = [r for r in reach_rows if hops[r["id"]] <= served]
                depth = served
        ids = sorted({seed, *(r["id"] for r in reach_rows)})
        res = execute(
            entity_rows_for_ids_plan(ids, owner=owner) if entity_seed
            else graph_rows_for_ids_plan(ids, owner=owner), cfg, store=store)
        rows = list(res.get("rows", []))
        keep = set(ids)
        if entity_seed:
            ax = execute(typed_relation_rows_plan(owner=owner, ids=ids), cfg, store=store)
            if ax.get("executed"):
                seen_pairs = {(r.get("id"), r.get("rel"), r.get("target")) for r in rows if r.get("target")}
                for r in ax.get("rows", []):
                    key = (r.get("id"), r.get("rel"), r.get("target"))
                    if key not in seen_pairs:
                        seen_pairs.add(key)
                        rows.append(r)
        else:
            for plan_fn in _GRAPH_READ_PLANS:
                ax = execute(plan_fn(owner=owner, ids=ids), cfg, store=store)
                if not ax.get("executed"):
                    continue
                ax_rows = ax.get("rows", [])
                rows += ax_rows
                for r in ax_rows:
                    if r.get("id"):
                        keep.add(r["id"])
                    if r.get("target"):
                        keep.add(r["target"])
        shaped = shape_graph(rows)
        shaped["edges"] = [e for e in shaped["edges"] if e["target"] in keep and e["source"] in keep]
        shaped["nodes"] = [n for n in shaped["nodes"] if n["id"] in keep]
        executed = res.get("executed", False)
        found = True
        if not shaped["nodes"]:
            seed_res = execute(seed_lookup_plan(seed, owner=owner), cfg, store=store)
            if not seed_res.get("executed"):
                return {"kind": "graph", "executed": False, "seed": seed, "depth": depth,
                        "nodes": [], "edges": [], "note": seed_res.get("note", "")}
            seed_row = next((r for r in seed_res.get("rows", []) if r.get("id") == seed), None)
            found = seed_row is not None
            if found:
                kind = seed.split(":", 1)[0] if ":" in seed else "concept"
                shaped["nodes"] = [{"id": seed, "label": seed_row.get("title") or seed,
                                    "domain": seed_row.get("domain") or "",
                                    "kind": kind, "degree": 0,
                                    "props": _props_to_obj(seed_row.get("props")),
                                    "tags": list(seed_row.get("tags") or []),
                                    "ts": seed_row.get("ts") or "",
                                    "content_ts": seed_row.get("content_ts") or ""}]
        _attach_entity_types(shaped, owner, cfg, store,
                             frozenset((seed,)) if entity_seed else frozenset())
        attach_ppr(shaped, [seed], recent=select == "prize")
        _derive_bridge_domains(shaped)
        _mark_topic_descriptions(shaped, owner, cfg, store)
        shaped["nodes"] = layout_positions(shaped["nodes"], shaped["edges"], layout,
                                           cone=cone)
        used = _apply_basis(shaped, basis)
        _order_graph_result(shaped)
        if not found:
            cands = near_nodes(store, seed, owner=owner)
            return {"kind": "graph", "executed": executed, "seed": seed, "depth": depth,
                    "found": False, "basis": used,
                    "error": f"unknown seed_id: {seed}",
                    "hint": ("seed_id is an exact, type-prefixed node id "
                             "(e.g. `concept:view`). "
                             + ("Did you mean: " + ", ".join(c["id"] for c in cands)
                                + "? " if cands else "")
                             + "Use vinc_search to find the id first."),
                    **({"candidates": cands} if cands else {}), **shaped}
        members = (_seed_topic_members(seed, shaped["nodes"], max_nodes, owner, cfg, store)
                   if not (entity_seed or decision_seed or record_seed) else None)
        return {"kind": "graph", "executed": executed, "seed": seed, "depth": depth,
                "found": found, "basis": used,
                **({"topic_members": members} if members else {}),
                **({"depth_budget": budget} if budget else {}),
                **({"selection": selection} if selection else {}), **shaped}
    doms = normalize_domains(domain, domains)
    res = execute(graph_plan(owner=owner, domains=doms), cfg, store=store)
    rows = list(res.get("rows", []))
    for plan_fn in _GRAPH_READ_PLANS:
        ax = execute(plan_fn(owner=owner, domains=doms), cfg, store=store)
        if ax.get("executed"):
            rows += ax.get("rows", [])
    shaped = shape_graph(rows)
    _attach_entity_types(shaped, owner, cfg, store)
    _derive_bridge_domains(shaped)
    _mark_topic_descriptions(shaped, owner, cfg, store)
    shaped["nodes"] = layout_positions(shaped["nodes"], shaped["edges"], layout,
                                       topic_marks=True, cone=cone)
    used = _apply_basis(shaped, basis)
    _order_graph_result(shaped)
    return {"kind": "graph", "executed": res.get("executed", False),
            "basis": used, **shaped}


def graph_preview(*, owner, domains=None, layout="hub", cone=1.0, basis="recorded", cfg=None, store=None):
    where, params = ["c.owner_id = $owner"], {"owner": owner}
    doms = normalize_domains(None, domains)
    if doms:
        where.append(domain_subtree_where(["c.domain"], doms, params))
    rows = execute(QueryPlan("graph_preview_nodes",
        "MATCH (c:Concept) WHERE " + " AND ".join(where) +
        " RETURN c.concept_id AS id, c.title AS label, c.domain AS domain, "
        "coalesce(c.created, c.updated_at, '') AS ts, "
        "coalesce(c.content_time, '') AS content_ts ORDER BY c.concept_id LIMIT 128",
        params), cfg, store=store)
    if not rows.get("executed"):
        return {"executed": False}
    nodes = list(rows.get("rows", []))
    if not nodes:
        return {"executed": True, "nodes": [], "edges": []}
    ids = pkns.keys(owner, [n["id"] for n in nodes])
    edges = execute(dialect_plan("graph_preview_edges", lambda rt: (
        "MATCH (c:Concept)-[r]->(d:Concept) WHERE c.owner_id = $owner AND d.owner_id = $owner "
        "AND c.concept_id IN $ids AND d.concept_id IN $ids "
        f"RETURN c.concept_id AS id, d.concept_id AS target, {rt('r')} AS rel "
        f"ORDER BY c.concept_id, d.concept_id, {rt('r')} LIMIT 512"),
        {"owner": owner, "ids": ids}), cfg, store=store)
    if not edges.get("executed"):
        return {"executed": False}
    shaped = shape_graph(nodes + list(edges.get("rows", [])))
    shaped["nodes"] = layout_positions(shaped["nodes"], shaped["edges"], layout,
                                       topic_marks=False, cone=cone)
    used = _apply_basis(shaped, basis)
    _order_graph_result(shaped)
    return {"kind": "graph_preview", "executed": True, "partial": True, "basis": used, **shaped}


def domain_ties_plan(*, owner: str) -> QueryPlan:
    cypher = (
        "MATCH (a:Concept)-[r]->(b:Concept) "
        "WHERE a.owner_id = $owner AND b.owner_id = $owner AND a.domain <> b.domain "
        "RETURN a.domain AS source, b.domain AS target, count(*) AS ties "
        "ORDER BY ties DESC"
    )
    return QueryPlan("domain_ties", cypher, {"owner": owner}, note="cross-domain tie matrix (L0)")


def bridge_ties_plan(*, owner: str | None = None) -> QueryPlan:
    where = "b.source_domain IS NOT NULL AND b.target_domain IS NOT NULL"
    params: dict = {}
    if owner:
        where += f" AND {_bridge_owner_pred('b')}"
        params["owner"] = owner
    cypher = (
        "MATCH (b:Bridge) "
        f"WHERE {where} "
        "RETURN b.source_domain AS source, b.target_domain AS target, count(*) AS ties "
        "ORDER BY ties DESC"
    )
    return QueryPlan("bridge_ties", cypher, params, note="bridge tie matrix (L0)")


def direct_coupling_plan(*, owner: str, a: str, b: str) -> QueryPlan:
    render = lambda rt: (  # noqa: E731
        "MATCH (x:Concept)-[r]->(y:Concept) "
        "WHERE x.owner_id = $owner AND y.owner_id = $owner "
        "AND ((x.domain = $a AND y.domain = $b) OR (x.domain = $b AND y.domain = $a)) "
        "RETURN x.concept_id AS a_id, x.title AS a_title, x.domain AS a_domain, "
        f"y.concept_id AS b_id, y.title AS b_title, {rt('r')} AS rel"
    )
    return dialect_plan("coupling_direct", render, {"owner": owner, "a": a, "b": b},
                     note="concept-level direct cross-domain edges")


def bridge_coupling_plan(*, a: str, b: str, owner: str | None = None) -> QueryPlan:
    where = "x.domain = $a AND y.domain = $b"
    params: dict = {"a": a, "b": b}
    if owner:
        where += (" AND x.owner_id = $owner AND y.owner_id = $owner "
                  f"AND {_bridge_owner_pred('br')}")
        params["owner"] = owner
    cypher = (
        "MATCH (x:Concept)<-[:CONNECTS]-(br:Bridge)-[:CONNECTS]->(y:Concept) "
        f"WHERE {where} "
        "RETURN x.concept_id AS a_id, x.title AS a_title, "
        "y.concept_id AS b_id, y.title AS b_title, "
        "br.bridge_id AS via, br.title AS via_title"
    )
    return QueryPlan("coupling_bridge", cypher, params,
                     note="bridge-mediated concept pairs")


def coupling(*, owner: str, a: str, b: str, cfg=None, store=None) -> dict:
    d = execute(direct_coupling_plan(owner=owner, a=a, b=b), cfg, store=store)
    br = execute(bridge_coupling_plan(a=a, b=b, owner=owner), cfg, store=store)
    pairs: dict[tuple[str, str], dict] = {}
    for r in d.get("rows", []):
        left_first = r.get("a_domain") == a
        ai, at = (r["a_id"], r["a_title"]) if left_first else (r["b_id"], r["b_title"])
        bi, bt = (r["b_id"], r["b_title"]) if left_first else (r["a_id"], r["a_title"])
        pairs[(ai, bi)] = {"a_id": ai, "a_title": at or ai, "b_id": bi,
                           "b_title": bt or bi, "kind": "direct", "rel": r.get("rel")}
    for r in br.get("rows", []):
        key = (r["a_id"], r["b_id"])
        if key not in pairs:
            pairs[key] = {"a_id": r["a_id"], "a_title": r.get("a_title") or r["a_id"],
                          "b_id": r["b_id"], "b_title": r.get("b_title") or r["b_id"],
                          "kind": "bridge", "via": r.get("via"),
                          "via_title": r.get("via_title")}
    out = sorted(pairs.values(), key=lambda p: (p["kind"] != "direct", p["a_title"]))
    return {"executed": bool(d.get("executed") or br.get("executed")),
            "a": a, "b": b, "pairs": out}


def concept_domains_plan(*, owner: str) -> QueryPlan:
    cypher = (
        "MATCH (c:Concept) WHERE c.owner_id = $owner AND c.domain IS NOT NULL "
        "RETURN c.domain AS domain, count(*) AS records ORDER BY records DESC"
    )
    return QueryPlan("concept_domains", cypher, {"owner": owner}, note="concept counts per domain (L0)")


def view_l0(*, owner: str, cfg=None, store=None) -> dict:
    d = execute(domains_plan(owner=owner), cfg, store=store)
    c = execute(concept_domains_plan(owner=owner), cfg, store=store)
    counts: dict[str, int] = {}
    for row in d.get("rows", []):
        counts[row["domain"]] = counts.get(row["domain"], 0) + int(row.get("episodes") or 0)
    for row in c.get("rows", []):
        counts[row["domain"]] = counts.get(row["domain"], 0) + int(row.get("records") or 0)
    domains = [{"domain": k, "episodes": v} for k, v in
               sorted(counts.items(), key=lambda kv: -kv[1])]
    t = execute(domain_ties_plan(owner=owner), cfg, store=store)
    b = execute(bridge_ties_plan(owner=owner), cfg, store=store)
    merged: dict[tuple[str, str], int] = {}
    for row in [*t.get("rows", []), *b.get("rows", [])]:
        key = (row.get("source") or "", row.get("target") or "")
        if key[0] and key[1]:
            merged[key] = merged.get(key, 0) + int(row.get("ties") or 0)
    ties = [{"source": s, "target": tg, "ties": n}
            for (s, tg), n in sorted(merged.items(), key=lambda kv: -kv[1])]
    return {"executed": bool(d.get("executed") or c.get("executed")),
            "domains": domains, "ties": ties}


def ledger_origin_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                       ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    params: dict = {"owner": owner}
    and_scope = ""
    if doms:
        and_scope = " AND " + domain_subtree_where(["c.domain"], doms, params)
    if ids:
        and_scope = " AND c.concept_id IN $ids"
        params["ids"] = pkns.keys(owner, ids)
    cypher = (
        f"MATCH (c:Concept) WHERE c.owner_id = $owner{and_scope} "
        "RETURN c.concept_id AS id, c.domain AS domain, "
        "coalesce(c.created, c.updated_at, '') AS ts, 'all' AS mark "
        "UNION ALL "
        "MATCH (e:Episode)-[:ABOUT]->(c:Concept) "
        f"WHERE e.owner_id = $owner AND c.owner_id = $owner{and_scope} "
        "RETURN c.concept_id AS id, c.domain AS domain, '' AS ts, 'episodic' AS mark "
        "UNION ALL "
        "MATCH (rc:Record)-[:ATTACHES_TO]->(c:Concept) "
        f"WHERE rc.owner_id = $owner AND c.owner_id = $owner{and_scope} "
        "RETURN c.concept_id AS id, c.domain AS domain, '' AS ts, 'record' AS mark "
        "UNION ALL "
        "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
        f"WHERE ch.owner_id = $owner AND c.owner_id = $owner{and_scope} "
        "RETURN c.concept_id AS id, c.domain AS domain, '' AS ts, 'record' AS mark"
    )
    return QueryPlan("ledger", cypher, params, note="ledger origin axis (concept × source)")


def ledger_link_plan(*, owner: str, domain: str | None = None, domains: list[str] | None = None,
                     ids: list[str] | None = None) -> QueryPlan:
    doms = normalize_domains(domain, domains)
    assert not (doms and ids), "domain and ids are mutually exclusive"
    params: dict = {"owner": owner}
    and_scope = ""
    if doms:
        and_scope = " AND " + domain_subtree_where(["c.domain"], doms, params)
    if ids:
        and_scope = " AND c.concept_id IN $ids"
        params["ids"] = pkns.keys(owner, ids)
    cypher = (
        "MATCH (c:Concept)-[r]-(o:Concept) "
        "WHERE c.owner_id = $owner AND o.owner_id = $owner "
        f"AND o.concept_id <> c.concept_id{and_scope} "
        "RETURN c.concept_id AS id, c.domain AS domain, o.domain AS other, 'cc' AS mark "
        "UNION ALL "
        "MATCH (b:Bridge)-[:CONNECTS]->(c:Concept) "
        f"WHERE {_bridge_owner_pred('b')} AND c.owner_id = $owner{and_scope} "
        "RETURN c.concept_id AS id, b.source_domain AS domain, "
        "b.target_domain AS other, 'bridge' AS mark"
    )
    return QueryPlan("ledger", cypher, params, note="ledger link axis (concept × coupling)")


def _ledger_ego_ids(seed: str, *, owner: str, depth: int = 2,
                    cfg=None, store=None) -> dict:
    kind = _seed_table(seed)[0]
    if kind == "Entity":
        return {"executed": True, "ids": []}
    res = execute(subgraph_ids_plan(seed, depth=depth, owner=owner), cfg, store=store)
    if not res.get("executed"):
        return res
    if kind == "Concept":
        return {"executed": True,
                "ids": sorted({seed, *(r["id"] for r in res.get("rows", []) if r.get("id"))})}
    members: set[str] = set()
    for plan_fn in _GRAPH_AXIS_PLANS:
        ax = execute(plan_fn(owner=owner, ids=[seed]), cfg, store=store)
        if not ax.get("executed"):
            continue
        members.update(r["target"] for r in ax.get("rows", [])
                       if r.get("target") and r.get("target_kind", "concept") == "concept")
    return {"executed": True, "ids": sorted(members)}


def _mark_topic_descriptions(shaped: dict, owner: str, cfg=None, store=None) -> None:
    if not shaped.get("nodes") or not owner:
        return
    ids = _topic_description_mirrors_by_domain(owner, cfg, store)
    if not ids:
        return
    for n in shaped["nodes"]:
        if n.get("id") in ids:
            n["topic_description"] = True


def _topic_node_tables() -> dict[str, tuple[str, str]]:
    return {
        "concept": ("Concept", "concept_id"),
        "episode": ("Episode", "episode_id"),
        "record": ("Record", "record_id"),
        "decision": ("Decision", "decision_id"),
        "entity": ("Entity", "entity_id"),
    }


def _normalize_topic_arg(topic: str) -> str:
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("invalid_topic: topic must be a non-empty string")
    if pkns.has_sep(topic):
        raise ValueError("invalid_topic: topic cannot contain physical key separator")
    norm = "/".join(p.strip() for p in topic.split("/") if p.strip())
    if not norm:
        raise ValueError("invalid_topic: topic must be a non-empty string")
    if norm == "(none)":
        raise ValueError("invalid_topic: '(none)' is a display label for untagged nodes, not a topic path; use unfiled for those nodes")
    return norm


def _normalize_topic_kind(kind: str | None) -> str | None:
    if kind is None:
        return None
    if not isinstance(kind, str):
        raise ValueError("invalid_kind: kind must be a string")
    norm = kind.strip().lower()
    tables = _topic_node_tables()
    if norm not in tables:
        allowed = ", ".join(tables)
        raise ValueError(f"invalid_kind: unsupported kind {kind!r}; expected one of {allowed}")
    return norm


def _topic_nodes_where(norm_topic: str, *, exact: bool, owner: str | None, unfiled: bool,
                       params: dict) -> str:
    if unfiled:
        dom_clause = "(n.domain IS NULL OR n.domain = '')"
    elif exact:
        params["dom0"] = norm_topic
        dom_clause = "n.domain = $dom0"
    else:
        dom_clause = domain_subtree_where(["n.domain"], [norm_topic], params)
    where = [dom_clause]
    if owner:
        params["owner"] = owner
        where.append("n.owner_id = $owner")
    return " AND ".join(where)


def _topic_nodes_exclude(kind: str, pk: str, exclude: list[str] | None, owner: str | None,
                         params: dict) -> str:
    if kind != "concept" or not exclude:
        return ""
    params["exclude"] = pkns.keys(owner, sorted(exclude))
    return f" AND NOT n.{pk} IN $exclude"


def topic_nodes_count_plan(topic: str | None, *, kind: str | None = None, exact: bool = False,
                           owner: str | None = None, unfiled: bool = False,
                           exclude: list[str] | None = None) -> QueryPlan:
    norm_topic = "" if unfiled else _normalize_topic_arg(topic)
    norm_kind = _normalize_topic_kind(kind)
    tables = _topic_node_tables()
    selected = ((norm_kind, *tables[norm_kind]),) if norm_kind else tuple(
        (k, lbl, pk) for k, (lbl, pk) in tables.items()
    )
    params: dict = {}
    clause = _topic_nodes_where(norm_topic, exact=exact, owner=owner, unfiled=unfiled, params=params)
    branches = [
        f"MATCH (n:{label}) WHERE {clause}{_topic_nodes_exclude(k, pk, exclude, owner, params)} "
        f"RETURN '{k}' AS kind, count(n) AS n"
        for k, label, pk in selected
    ]
    return QueryPlan("topic_nodes_count", " UNION ALL ".join(branches), params,
                     note="member count per kind under a topic path")


def topic_nodes_plan(topic: str | None, *, kind: str | None = None, exact: bool = False,
                     owner: str | None = None, unfiled: bool = False,
                     exclude: list[str] | None = None, skip: int | None = None,
                     limit: int | None = None) -> QueryPlan:
    norm_topic = "" if unfiled else _normalize_topic_arg(topic)
    norm_kind = _normalize_topic_kind(kind)
    tables = _topic_node_tables()
    selected = ((norm_kind, *tables[norm_kind]),) if norm_kind else tuple(
        (k, lbl, pk) for k, (lbl, pk) in tables.items()
    )
    paged = skip is not None or limit is not None
    if paged and len(selected) != 1:
        raise ValueError("invalid_kind: a paged topic_nodes_plan reads one kind")
    params: dict = {}
    clause = _topic_nodes_where(norm_topic, exact=exact, owner=owner, unfiled=unfiled, params=params)
    page = ""
    if paged:
        page = " ORDER BY title, id"
        if skip:
            page += f" SKIP {int(skip)}"
        if limit is not None:
            page += f" LIMIT {int(limit)}"
    branches = [
        f"MATCH (n:{label}) WHERE {clause}{_topic_nodes_exclude(k, pk, exclude, owner, params)} "
        f"RETURN n.{pk} AS id, '{k}' AS kind, coalesce(n.title, '') AS title, n.domain AS domain{page}"
        for k, label, pk in selected
    ]
    return QueryPlan("topic_nodes", " UNION ALL ".join(branches), params,
                     note="nodes with no topic" if unfiled else "nodes under a topic path")


def topic_nodes_props_plan(kind: str, ids: list[str], *, owner: str | None = None) -> QueryPlan:
    label, pk = _topic_node_tables()[kind]
    params: dict = {"ids": pkns.keys(owner, ids)}
    where = [f"n.{pk} IN $ids"]
    if owner:
        params["owner"] = owner
        where.append("n.owner_id = $owner")
    one_liner = "coalesce(n.one_liner, '')" if kind == "concept" else "''"
    validity = _validity_cols("n") if kind in ("concept", "record") else _VALIDITY_EMPTY
    extra = ", " + _vy.decision_expr("n") if kind == "decision" else ""
    return QueryPlan(
        "topic_nodes_props",
        f"MATCH (n:{label}) WHERE {' AND '.join(where)} "
        f"RETURN n.{pk} AS id, n.props AS props, {one_liner} AS one_liner, {validity}{extra}",
        params, note="props of one page of topic nodes")


def _topic_nodes_failed(base: dict, norm_topic: str, offset: int, res: dict) -> dict:
    out = {**base, "topic": norm_topic, "offset": offset}
    if res.get("error"):
        out["error"] = res["error"]
    if res.get("note"):
        out["note"] = res["note"]
    return out


def topic_nodes(topic: str | None, *, kind: str | None = None, exact: bool = False,
                owner: str | None = None, limit: int = 100, offset: int = 0,
                props: bool = False, unfiled: bool = False, cfg=None, store=None) -> dict:
    base = {
        "kind": "topic_nodes",
        "executed": False,
        "topic": topic.strip() if isinstance(topic, str) else "",
        "exact": bool(exact),
        "rows": [],
        "total": 0,
        "offset": 0,
        "truncated": False,
        "next_offset": None,
        **({"unfiled": True} if unfiled else {}),
    }
    try:
        if unfiled and isinstance(topic, str) and topic.strip():
            raise ValueError("invalid_topic: pass either a topic or unfiled, not both")
        norm_topic = "" if unfiled else _normalize_topic_arg(topic)
        norm_kind = _normalize_topic_kind(kind)
    except ValueError as exc:
        return {**base, "error": str(exc)}
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        return {**base, "topic": norm_topic, "error": "invalid_limit: expected an integer between 1 and 1000"}
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        return {**base, "topic": norm_topic, "error": "invalid_offset: expected a non-negative integer"}
    mirrors: list[str] = []
    if owner and not unfiled and (norm_kind is None or norm_kind == "concept"):
        found_mirrors = _topic_description_mirrors_by_domain(owner, cfg, store)
        if found_mirrors:
            mirrors = sorted(found_mirrors)
    shape = {"exact": bool(exact), "owner": owner, "unfiled": unfiled, "exclude": mirrors}
    res = execute(topic_nodes_count_plan(norm_topic, kind=norm_kind, **shape), cfg, store=store)
    if not res.get("executed"):
        return _topic_nodes_failed(base, norm_topic, offset, res)
    counts = {str(r.get("kind") or ""): int(r.get("n") or 0) for r in res.get("rows", [])}
    total = sum(counts.values())
    page: list[dict] = []
    start = 0
    for k in sorted(counts):
        n = counts[k]
        lo = max(offset - start, 0)
        want = limit - len(page)
        start += n
        if want <= 0 or lo >= n:
            continue
        got = execute(topic_nodes_plan(norm_topic, kind=k, skip=lo, limit=want, **shape), cfg, store=store)
        if not got.get("executed"):
            return _topic_nodes_failed(base, norm_topic, offset, got)
        for r in got.get("rows", []):
            nid = pkns.strip(str(r.get("id") or ""))
            page.append({
                "id": nid,
                "kind": str(r.get("kind") or ""),
                "title": str(r.get("title") or ""),
                "domain": str(r.get("domain") or ""),
            })
    if props:
        ids_by_kind: dict[str, list[str]] = {}
        for row in page:
            ids_by_kind.setdefault(row["kind"], []).append(row["id"])
        found: dict[tuple[str, str], dict] = {}
        for page_kind, page_ids in ids_by_kind.items():
            got = execute(topic_nodes_props_plan(page_kind, page_ids, owner=owner), cfg, store=store)
            if not got.get("executed"):
                return _topic_nodes_failed(base, norm_topic, offset, got)
            for r in got.get("rows", []):
                found[(page_kind, pkns.strip(str(r.get("id") or "")))] = r
        for row in page:
            hit = found.get((row["kind"], row["id"]), {})
            row["props"] = (_vy.merge_props(hit.get("props"), hit.get("_vf"), hit.get("_vu"))
                            if row["kind"] == "decision" else _props_to_obj(hit.get("props")))
            row["one_liner"] = str(hit.get("one_liner") or "")
            row["valid_from"] = str(hit.get("valid_from") or "")
            row["valid_until"] = str(hit.get("valid_until") or "")
    truncated = offset + len(page) < total
    next_offset = offset + len(page) if truncated else None
    return {
        "kind": "topic_nodes",
        "executed": True,
        "topic": norm_topic,
        "exact": bool(exact),
        "rows": page,
        "total": total,
        "offset": offset,
        "truncated": truncated,
        "next_offset": next_offset,
        **({"unfiled": True} if unfiled else {}),
    }
