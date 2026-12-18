# -*- coding: utf-8 -*-
from __future__ import annotations

from store import pkns
from store.backend import open_store
from store.config import load_config
from store.querybase import QueryPlan, domain_subtree_where, execute
from vinc_rag import excerpt as _excerpt

from .graph_read import _ledger_ego_ids, ledger_link_plan, ledger_origin_plan
from .query_base import (
    BASIS_CONTENT,
    BASIS_RECORDED,
    _GRAPH_READ_PAIRS,
    _SEMANTIC_PK,
    _store_scope,
    normalize_domains,
)


_TREE_PK: dict[str, str] = {
    "Concept": "concept_id", "Decision": "decision_id",
    "Record": "record_id", "Episode": "episode_id",
}
_TREE_KIND_LABEL: dict[str, str] = {lbl.lower(): lbl for lbl in _TREE_PK}


_EDGE_CTX_TYPES = ("PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM",
                   "RELATED_TO", "ABOUT")


def edge_context(*, owner: str, src: str, dst: str, etype: str,
                 cfg=None, store=None) -> dict:
    cfg = cfg or load_config()
    base: dict = {"kind": "edge-context", "executed": False,
                  "src": {"id": src}, "dst": {"id": dst}, "type": etype}
    if etype not in _EDGE_CTX_TYPES:
        base["error"] = f"unsupported edge type: {etype}"
        return base
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            return base
        try:
            arrow = "-" if etype == "RELATED_TO" else "->"
            arms = []
            for (sl, sp, dl, dp), rels in _GRAPH_READ_PAIRS.items():
                if etype not in rels:
                    continue
                def detail(alias: str, label: str) -> str:
                    column = {"Concept": "one_liner", "Episode": "summary"}.get(label)
                    return f"{alias}.{column}" if column else "''"
                arms.append(
                    f"MATCH (a:{sl})-[r:{etype}]{arrow}(b:{dl}) "
                    f"WHERE a.{sp} = $s AND b.{dp} = $d "
                    "AND a.owner_id = $owner AND b.owner_id = $owner "
                    "RETURN r.evidence AS ev, r.confidence AS cf, "
                    f"a.title AS at, {detail('a', sl)} AS ad, "
                    f"b.title AS bt, {detail('b', dl)} AS bd, "
                    f"'{sl}' AS src_label, '{dl}' AS dst_label")
            rows = store.run(" UNION ALL ".join(arms),
                             {"s": pkns.key(owner, src), "d": pkns.key(owner, dst),
                              "owner": owner}) or []
            if not rows:
                base["note"] = "unknown edge (또는 소유 스코프 밖)"
                return base
            r = rows[0]
            def _mention_excerpt(cid: str, label: str, title: str, detail: str) -> dict | None:
                if label not in _SEMANTIC_PK:
                    return None
                m = store.run(
                    f"MATCH (ch:Chunk)-[m:MENTIONS]->(c:{label}) "
                    f"WHERE c.{_SEMANTIC_PK[label]} = $id AND c.owner_id = $owner "
                    "AND (ch.owner_id = $owner OR ch.owner_id = '') "
                    "RETURN ch.doc_id AS doc_id, ch.text AS text "
                    "ORDER BY CASE m.method WHEN 'title' THEN 0 WHEN 'stem' THEN 1 ELSE 2 END, "
                    "ch.doc_id, ch.chunk_index LIMIT 1",
                    {"id": pkns.key(owner, cid), "owner": owner}) or []
                if not m:
                    return None
                return {"doc_id": m[0].get("doc_id") or "",
                        "excerpt": _excerpt.excerpt(m[0].get("text") or "", title, detail)}
            base.update(
                executed=True,
                evidence=r.get("ev") or "",
                confidence=float(r.get("cf") or 0.0),
                src={"id": src, "title": r.get("at") or src, "one_liner": r.get("ad") or "",
                     "excerpt": _mention_excerpt(src, r["src_label"], r.get("at") or "",
                                                 r.get("ad") or "")},
                dst={"id": dst, "title": r.get("bt") or dst, "one_liner": r.get("bd") or "",
                     "excerpt": _mention_excerpt(dst, r["dst_label"], r.get("bt") or "",
                                                 r.get("bd") or "")})
            return base
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
            return base


_DEPTH_CAP = 64


def _domain_depths(concepts: dict[str, str],
                   edges: list[tuple[str, str]]) -> dict[str, int]:
    out: dict[str, int] = {}
    children: dict[str, list[str]] = {}
    indeg: dict[str, int] = {cid: 0 for cid in concepts}
    for shallow, deep in edges:
        if shallow not in concepts or deep not in concepts or shallow == deep:
            continue
        children.setdefault(shallow, []).append(deep)
        indeg[deep] = indeg.get(deep, 0) + 1
    frontier = sorted(cid for cid in concepts if indeg.get(cid, 0) == 0)
    depth = 0
    while frontier and depth < _DEPTH_CAP:
        nxt: set[str] = set()
        for cid in frontier:
            if cid in out:
                continue
            out[cid] = depth
            nxt.update(children.get(cid, ()))
        frontier = sorted(c for c in nxt if c not in out)
        depth += 1
    if len(out) < len(concepts):
        floor = min(max(out.values()) + 1 if out else 0, _DEPTH_CAP)
        for cid in sorted(concepts):
            out.setdefault(cid, floor)
    return out


def nav_tree(*, owner: str, nodes: bool = False, kind: str | None = None,
             domain: str | None = None, domains: list[str] | None = None,
             cfg=None, store=None) -> dict:
    from api import docstore as _ds

    cfg = cfg or load_config()
    base: dict = {"kind": "nav-tree", "executed": False, "domains": [], "unfiled": []}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            return base
        want = _TREE_KIND_LABEL.get((kind or "").strip().lower()) if kind else None
        if kind and not want:
            base["note"] = f"unknown kind: {kind}"
            return base
        scope = normalize_domains(domain, domains)
        dom_params: dict = {"owner": owner}
        dom_where = ""
        if scope:
            dom_where = " AND " + domain_subtree_where(["c.domain"], scope, dom_params)

        def _in_scope(dom: str) -> bool:
            return not scope or any(dom == d or dom.startswith(d.rstrip("/") + "/")
                                    for d in scope)
        try:
            title_col = ", c.title AS title" if nodes else ""
            pop = {want: _TREE_PK[want]} if want else dict(_SEMANTIC_PK)
            crows = store.run(
                " UNION ALL ".join(
                    f"MATCH (c:{lbl}) WHERE c.owner_id = $owner AND c.domain IS NOT NULL "
                    f"AND c.domain <> ''{dom_where} "
                    f"RETURN c.{pk} AS id, c.domain AS domain{title_col}, "
                    f"'{lbl.lower()}' AS kind"
                    for lbl, pk in pop.items()),
                dom_params) or []
            kind_counts: dict[str, int] = {}
            for lbl, pk in _TREE_PK.items():
                rows = store.run(
                    f"MATCH (c:{lbl}) WHERE c.owner_id = $owner AND c.domain IS NOT NULL "
                    f"AND c.domain <> ''{dom_where} RETURN count(c.{pk}) AS n",
                    dom_params) or []
                kind_counts[lbl.lower()] = int((rows[0] or {}).get("n") or 0) if rows else 0
            by_domain: dict[str, dict[str, str]] = {}
            cdom: dict[str, str] = {}
            cmeta: dict[str, tuple[str, str]] = {}
            for r in crows:
                cid, dom = r.get("id") or "", (r.get("domain") or "").strip()
                if not cid or not dom:
                    continue
                cdom[cid] = dom
                by_domain.setdefault(dom, {})[cid] = dom
                if nodes:
                    cmeta[cid] = (r.get("title") or "", r.get("kind") or "concept")

            erows = store.run(
                "MATCH (a:Concept)-[:PREREQUISITE_OF]->(b:Concept) "
                "WHERE a.owner_id = $owner AND b.owner_id = $owner "
                "RETURN a.concept_id AS shallow, b.concept_id AS deep "
                "UNION ALL "
                "MATCH (a:Concept)-[:DERIVES_FROM]->(b:Concept) "
                "WHERE a.owner_id = $owner AND b.owner_id = $owner "
                "RETURN b.concept_id AS shallow, a.concept_id AS deep",
                {"owner": owner}) or []
            edges_by_domain: dict[str, list[tuple[str, str]]] = {}
            for r in erows:
                s, d = r.get("shallow") or "", r.get("deep") or ""
                dom = cdom.get(s, "")
                if not s or not d or not dom or cdom.get(d) != dom:
                    continue
                edges_by_domain.setdefault(dom, []).append((s, d))

            depths: dict[str, int] = {}
            for dom, members in by_domain.items():
                depths.update(_domain_depths(members, edges_by_domain.get(dom, [])))

            docs = _ds.list_docs(store, owner=owner).get("docs", [])
            groups: dict[str, list[dict]] = {dom: [] for dom in by_domain}
            unfiled: list[dict] = []
            for d in docs:
                topic = d.get("topic") or ""
                node = d.get("primary_concept_id") or ""
                row = {"doc_id": d.get("doc_id") or "", "title": d.get("title") or "",
                       "updated_at": d.get("updated_at") or ""}
                if d.get("valid_until"):
                    row["valid_until"] = d["valid_until"]
                if not topic or not node:
                    if not scope:
                        unfiled.append(row)
                    continue
                if not _in_scope(topic):
                    continue
                groups.setdefault(topic, []).append(
                    {**row, "node_id": node, "node_title": d.get("primary_concept_title") or "",
                     "depth": int(depths.get(node, 0))})

            out = []
            for dom in sorted(groups):
                rows = sorted(groups[dom],
                              key=lambda r: (r["depth"], r["title"], r["doc_id"]))
                g = {"domain": dom, "concepts": len(by_domain.get(dom, {})),
                     "docs": rows}
                if want:
                    g["count"] = len(by_domain.get(dom, {}))
                if nodes:
                    g["nodes"] = sorted(
                        ({"id": cid, "title": cmeta.get(cid, ("", ""))[0],
                          "kind": cmeta.get(cid, ("", "concept"))[1],
                          "depth": int(depths.get(cid, 0))}
                         for cid in by_domain.get(dom, {})),
                        key=lambda r: (r["depth"], r["title"], r["id"]))
                out.append(g)
            out.sort(key=lambda g: (-len(g["docs"]), -g["concepts"], g["domain"]))
            counts = {"domains": len(out),
                      "docs": sum(len(g["docs"]) for g in out) if scope else len(docs),
                      "unfiled": len(unfiled), "kinds": kind_counts}
            if want:
                counts["kind"] = want.lower()
            if scope:
                counts["scope"] = list(scope)
            base.update(executed=True, domains=out, unfiled=unfiled, counts=counts)
            return base
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
            return base


def docs_in_range(*, owner: str, start: str, end: str, domain: str | None = None,
                  limit: int = 200, basis: str = BASIS_RECORDED,
                  cfg=None, store=None) -> dict:
    cfg = cfg or load_config()
    on_content = basis == BASIS_CONTENT
    base: dict = {"kind": "docs-in-range", "executed": False,
                  "start": start, "end": end, "items": [],
                  "basis": BASIS_CONTENT if on_content else "authored-or-updated"}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            return base
        try:
            lim = max(1, min(int(limit), 1000))
            dclause = " AND e.domain = $domain" if domain else ""
            cclause = " AND c.domain = $domain" if domain else ""
            params = {"owner": owner, "s": start, "e": end}
            if domain:
                params["domain"] = domain
            rclause = " AND rc.domain = $domain" if domain else ""
            if on_content:
                cypher = (
                    "MATCH (c:Concept) WHERE c.owner_id = $owner "
                    "AND coalesce(c.content_time, '') >= $s "
                    f"AND coalesce(c.content_time, '') < $e{cclause} "
                    "RETURN c.concept_id AS id, 'concept' AS kind, c.title AS title, "
                    "coalesce(c.content_time, '') AS ts, c.domain AS domain "
                    "UNION ALL "
                    "MATCH (rc:Record) WHERE rc.owner_id = $owner "
                    "AND coalesce(rc.content_time, '') >= $s "
                    f"AND coalesce(rc.content_time, '') < $e{rclause} "
                    "RETURN rc.record_id AS id, 'record' AS kind, rc.title AS title, "
                    "coalesce(rc.content_time, '') AS ts, rc.domain AS domain")
            else:
                cypher = (
                    "MATCH (e:Episode) WHERE e.owner_id = $owner "
                    "AND coalesce(e.date, e.updated_at, '') >= $s "
                    f"AND coalesce(e.date, e.updated_at, '') < $e{dclause} "
                    "RETURN e.episode_id AS id, 'episode' AS kind, e.title AS title, "
                    "coalesce(e.date, e.updated_at, '') AS ts, e.domain AS domain "
                    "UNION ALL "
                    "MATCH (c:Concept) WHERE c.owner_id = $owner "
                    "AND coalesce(c.created, c.updated_at, '') >= $s "
                    f"AND coalesce(c.created, c.updated_at, '') < $e{cclause} "
                    "RETURN c.concept_id AS id, 'concept' AS kind, c.title AS title, "
                    "coalesce(c.created, c.updated_at, '') AS ts, c.domain AS domain")
            rows = store.run(cypher, params) or []
            rows.sort(key=lambda r: (r.get("ts") or "", r.get("id") or ""))
            items = [{"id": r["id"], "kind": r.get("kind") or "", "title": r.get("title") or r["id"],
                      "ts": r.get("ts") or "", "domain": r.get("domain") or ""}
                     for r in rows[:lim]]
            base.update(executed=True, items=items, total=len(items),
                        truncated=len(rows) > lim)
            return base
        except Exception as exc:
            base["error"] = base["note"] = f"{type(exc).__name__}: {exc}"
            return base


def ledger(*, owner: str, domain: str | None = None, seed: str | None = None,
           depth: int = 2, by: str = "domain",
           domains: list[str] | None = None, cfg=None, store=None) -> dict:
    by_id, scope, degraded = _ledger_classify(
        owner=owner, domain=domain, domains=domains, seed=seed, depth=depth,
        cfg=cfg, store=store)
    if degraded is not None:
        return degraded
    if not by_id:
        plan = QueryPlan("ledger", "", {"owner": owner, "seed": seed or ""},
                         note="empty ego (no concept members)")
        return {"plan": plan.to_dict(), "executed": True, "rows": [],
                "scope": scope, "population": 0}

    if by == "concept":
        return _ledger_by_concept(by_id, owner=owner, scope=scope, cfg=cfg, store=store)
    agg: dict[str, dict] = {}
    for b in by_id.values():
        dom = b["domain"]
        if not dom:
            continue
        a = agg.setdefault(dom, {"domain": dom, "concepts": 0, "episodic": 0,
                                 "record": 0, "unsourced": 0, "connected": 0,
                                 "gateway": 0, "orphan": 0})
        a["concepts"] += 1
        if b["episodic"]:
            a["episodic"] += 1
        elif b["record"]:
            a["record"] += 1
        else:
            a["unsourced"] += 1
        if b["degree"] == 0:
            a["orphan"] += 1
        if b["gateway"]:
            a["gateway"] += 1
        if b["degree"] > 0 and not b["gateway"]:
            a["connected"] += 1
    rows = sorted(agg.values(), key=lambda r: (-r["concepts"], r["domain"]))
    return {"executed": True, "rows": rows, "scope": scope,
            "population": sum(r["concepts"] for r in rows)}


def _ledger_by_concept(by_id: dict, *, owner: str, scope: str, cfg, store) -> dict:
    ids = [cid for cid, b in by_id.items() if b.get("domain")]
    if not ids:
        return {"executed": True, "rows": [], "scope": scope, "population": 0,
                "by": "concept"}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            return {"executed": False, "rows": [], "scope": scope, "population": 0,
                    "by": "concept", "note": "no reachable store"}
        got = store.run(
            "MATCH (c:Concept) WHERE c.concept_id IN $ids AND c.owner_id = $owner "
            "RETURN c.concept_id AS id, c.title AS title",
            {"ids": pkns.keys(owner, ids), "owner": owner}) or []
        title = {r["id"]: (r.get("title") or r["id"]) for r in got}
    rows = []
    for cid in ids:
        b = by_id[cid]
        row = {"domain": cid, "label": title.get(cid, cid), "topic": b["domain"],
               "concepts": 1}
        for mark in _LEDGER_MARKS:
            row[mark] = 1 if _concept_in_mark(b, mark) else 0
        rows.append(row)
    rows.sort(key=lambda r: (str(r["label"]).lower(), str(r["domain"])))
    return {"executed": True, "rows": rows, "scope": scope,
            "population": len(rows), "by": "concept"}


def _ledger_classify(*, owner: str, domain: str | None, seed: str | None,
                     depth: int, cfg, store, domains: list[str] | None = None):
    scope = "domain" if domain else "all"
    ids: list[str] | None = None
    if seed:
        ego = _ledger_ego_ids(seed, owner=owner, depth=depth, cfg=cfg, store=store)
        if not ego.get("executed"):
            return None, scope, ego
        scope, ids, domain = "seed", ego["ids"], None
        if not ids:
            return {}, "seed", None
    o = execute(ledger_origin_plan(owner=owner, domains=normalize_domains(domain, domains),
                                   ids=ids), cfg, store=store)
    if not o.get("executed"):
        return None, scope, o
    lk = execute(ledger_link_plan(owner=owner, domains=normalize_domains(domain, domains),
                                  ids=ids), cfg, store=store)
    if not lk.get("executed"):
        return None, scope, lk
    by_id: dict[str, dict] = {}
    for row in o.get("rows", []):
        nid = row.get("id")
        if not nid:
            continue
        b = by_id.setdefault(nid, {"domain": "", "ts": "", "episodic": False,
                                   "record": False, "degree": 0, "gateway": False})
        mark = row.get("mark")
        if mark == "all":
            b["domain"] = row.get("domain") or ""
            b["ts"] = row.get("ts") or ""
        elif mark == "episodic":
            b["episodic"] = True
        elif mark == "record":
            b["record"] = True
    for row in lk.get("rows", []):
        b = by_id.get(row.get("id"))
        if b is None:
            continue
        b["degree"] += 1
        src, other = row.get("domain") or "", row.get("other") or ""
        if src and other and src != other:
            b["gateway"] = True
    return by_id, scope, None


_LEDGER_MARKS = ("episodic", "record", "unsourced", "connected", "gateway", "orphan")


def _concept_in_mark(b: dict, mark: str) -> bool:
    if mark == "episodic":
        return b["episodic"]
    if mark == "record":
        return b["record"] and not b["episodic"]
    if mark == "unsourced":
        return not b["episodic"] and not b["record"]
    if mark == "orphan":
        return b["degree"] == 0
    if mark == "gateway":
        return b["gateway"]
    if mark == "connected":
        return b["degree"] > 0 and not b["gateway"]
    return False


def ledger_drilldown(*, owner: str, domain: str = "", mark: str, seed: str | None = None,
                     depth: int = 2, subtree: bool = False, cfg=None, store=None) -> dict:
    cfg = cfg or load_config()
    base: dict = {"kind": "ledger-drilldown", "executed": False,
                  "domain": domain, "mark": mark, "items": []}
    if mark not in _LEDGER_MARKS:
        base["error"] = f"unknown mark: {mark}"
        return base
    by_id, _scope, degraded = _ledger_classify(
        owner=owner, domain=(domain or None) if not seed else None, seed=seed, depth=depth,
        cfg=cfg, store=store)
    if degraded is not None:
        degraded.setdefault("kind", "ledger-drilldown")
        return degraded
    prefix = domain.rstrip("/") + "/" if domain else ""
    ids = [cid for cid, b in (by_id or {}).items()
           if (not domain or b["domain"] == domain or (subtree and b["domain"].startswith(prefix)))
           and _concept_in_mark(b, mark)]
    if not ids:
        base["executed"] = True
        base["total"] = 0
        return base
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            return base
        rows = store.run(
            "MATCH (c:Concept) WHERE c.concept_id IN $ids AND c.owner_id = $owner "
            "RETURN c.concept_id AS id, c.title AS title, c.one_liner AS ol",
            {"ids": pkns.keys(owner, ids), "owner": owner}) or []
        title = {r["id"]: {"concept_id": r["id"], "title": r.get("title") or r["id"],
                           "one_liner": r.get("ol") or "",
                           "domain": (by_id or {}).get(r["id"], {}).get("domain", "")} for r in rows}
        items = [title.get(cid, {"concept_id": cid, "title": cid, "one_liner": "",
                                 "domain": (by_id or {}).get(cid, {}).get("domain", "")})
                 for cid in sorted(ids)]
        base.update(executed=True, items=items, total=len(items))
        return base
