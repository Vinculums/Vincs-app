# -*- coding: utf-8 -*-
from __future__ import annotations

from engines import domain_hierarchy
from store import entity_types, querybase, validity
from store import failure_codes as fc, pkns
from store.backend import flag, open_store, operation, rel_type, search as store_search
from store.config import load_config
from store.querybase import (
    _VALIDITY_EMPTY,
    DOC_MIRROR_PREFIX,
    _classify_chunk_error,
    _validity_cols,
    doc_id_of,
    holds_during,
    interval_of,
    mirror_id,
    row_interval,
)
from vinc_rag import excerpt as _excerpt
from vinc_rag import retrieval as _retrieval
from vinc_rag.retrieval import _FTS_REMNANT, _chunk_count

from .node_body import pick_body
from .neighbors import _domain_neighbors, _typed_neighbors_cypher
from .query_base import (
    _GRAPH_READ_PAIRS,
    _RECORD_RELS,
    _SEMANTIC_LABELS,
    _SEMANTIC_PK,
    _bridge_owner_pred,
    _props_to_obj,
    _seed_table,
    _stamp_validity,
    _store_scope,
    _topic_description_mirrors_by_domain,
    _track_cols,
    execute,
    node,
    node_plan,
)


def _drop_unstarted_episodes(result: dict, query: str, *, as_of, mode, historical) -> None:
    if mode == "current" or not (as_of or "").strip() or str(result.get("error") or "").startswith(
            ("invalid_", "stale_cursor")):
        return
    try:
        from store.search_temporal import mode_scope
        _, scope, info = mode_scope(mode, historical, as_of, query)
    except ValueError:
        return
    if scope is None:
        return
    kept, best = [], tuple(result.get("validity_best_dropped") or (0, 0))
    hidden = 0
    for hit in result.get("node_hits") or []:
        date = str((hit.get("temporal") or {}).get("content_time") or "")
        if (hit.get("kind") == "episode" or str(hit.get("id") or "").startswith("episode:")) \
                and date and not holds_during(date, "", scope):
            hidden += 1
            best = (max(best[0], int(hit.get("hit_tokens") or 0)),
                    max(best[1], int(hit.get("title_tokens") or 0)))
            continue
        kept.append(hit)
    if not hidden:
        return
    result["node_hits"] = kept
    result["validity_filtered"] = int(result.get("validity_filtered") or 0) + hidden
    result["validity_best_dropped"] = list(best)
    result.setdefault("validity_note",
                      f"hid nodes whose claim did not hold during {info['as_of']}; "
                      "drop as_of for today's view")
    if isinstance(result.get("node_window"), dict):
        result["node_window"]["returned"] = len(kept)


def _doc_cite_ids(store, owner: str | None, doc_ids) -> dict[str, str]:
    ids = {mirror_id(str(doc_id)) for doc_id in doc_ids if doc_id}
    if not ids or store is None:
        return {}
    where = "c.concept_id IN $ids"
    params = {"ids": pkns.keys(owner, sorted(ids))}
    if owner:
        where += " AND c.owner_id = $owner"
        params["owner"] = owner
    rows = store.run(f"MATCH (c:Concept) WHERE {where} "
                     "RETURN c.concept_id AS id", params) or []
    return {doc_id_of(nid): nid for row in rows
            if (nid := pkns.strip(str(row.get("id") or ""))) in ids}


def _cite_doc_rows(rows: list[dict], cites: dict[str, str]) -> list[dict]:
    return [{**row, "cite_id": cites.get(str(row.get("doc_id") or "")),
             **({"cite_unavailable": "document mirror missing or unreadable"}
                if str(row.get("doc_id") or "") not in cites else {})}
            for row in rows]


def search(query: str, *, query_embedding: list[float] | None = None,
           top_k: int = 5, filters: dict | None = None, owner: str | None = None,
           cursor: str | None = None, detail: str = "summary",
           historical: bool = False, as_of: str | None = None,
           mode: str | None = None, known_at: str | None = None,
           query_runtime: str | None = None, query_model: str | None = None,
           query_colbert: str | None = None, kinds=None,
           cfg=None, store=None, entity_type=None, rel_type=None, infer=None, include_inferred=None) -> dict:
    from . import type_reads
    if type_reads.asked(entity_type, rel_type, infer, include_inferred):
        return type_reads.dispatch(search, locals(), ("query",), lambda st, spec, res: type_reads.hits_apply(st, owner, res, spec))
    result = _retrieval.search(
        query, query_embedding=query_embedding, top_k=top_k, filters=filters,
        owner=owner, cursor=cursor, detail=detail, historical=historical,
        as_of=as_of, mode=mode, known_at=known_at, query_runtime=query_runtime,
        query_model=query_model, query_colbert=query_colbert, cfg=cfg, store=store,
        **({"kinds": kinds} if kinds else {}))
    result["node_hits"] = [{**hit, "cite_id": hit.get("id") or None}
                           for hit in result.get("node_hits") or []]
    _drop_unstarted_episodes(result, query, as_of=as_of, mode=mode, historical=historical)
    rows = result.get("rows") or []
    if not rows:
        return result
    owns = store is None
    try:
        if owns:
            store = open_store(cfg or load_config())
        cites = _doc_cite_ids(store, owner, [row.get("doc_id") for row in rows])
        result["rows"] = _cite_doc_rows(rows, cites)
    except Exception as exc:
        result["rows"] = _cite_doc_rows(rows, {})
        result["citation_error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if owns and store is not None:
            try:
                store.close()
            except Exception as exc:
                result.setdefault("citation_error", f"{type(exc).__name__}: {exc}")
    return result


_NODE_SOURCES_CAP = 50


def node_context(**kwargs) -> dict:
    from store import search_temporal as temporal
    store = kwargs.get("store")
    with _store_scope(store, kwargs.get("cfg"), open_store) as store:
        if store is None:
            return _node_context(**kwargs)
        res = _node_context(**{**kwargs, "store": store})
        if res.get("executed") and res.get("node_kind") != "domain":
            try:
                owner, nid = kwargs.get("owner"), kwargs["node"]
                source = temporal.node_sources(store, [nid], owner=owner).get(nid, res)
                temporal.stamp(res, source)
                candidates = [{"id": nid, "kind": source.get("kind", res.get("node_kind"))}]
                temporal.finish_nodes(store, candidates, owner=owner)
                res["temporal"] = candidates[0]["temporal"]
                excerpts = res.get("excerpts") or []
                docs = temporal.doc_sources(store, [r.get("doc_id") for r in excerpts], owner=owner)
                for row in excerpts:
                    temporal.stamp(row, docs.get(row.get("doc_id"), {}))
                temporal.finish_docs(store, excerpts, owner=owner)
                items = (res.get("links") or {}).get("items") or []
                temporal.finish_nodes(store, items, owner=owner)
                for item in items:
                    if str(item.get("id") or "").startswith("decision:"):
                        item["valid_from"], item["valid_until"] = interval_of(item.get("temporal"))
            except Exception as exc:
                temporal.stamp(res, res)
                res["partial"] = True
                res["temporal_error"] = f"{type(exc).__name__}: {exc}"
            res["validity_basis"] = "legacy_visibility"
            res["claim_validity"] = res["temporal"]["validity"]
        return res


def _node_context(*, owner: str, node: str, limit: int = 4,
                 with_evidence: bool = False, links_offset: int = 0,
                 sources_offset: int = 0, cfg=None, store=None,
                 now: str | None = None) -> dict:
    cfg = cfg or load_config()
    base: dict = {"kind": "node-context", "executed": False, "node": node,
                  "one_liner": "", "domain": "", "props": {}, "excerpts": [],
                  "arm": "none",
                  "sources": {"total": 0, **_window([], sources_offset, _NODE_SOURCES_CAP)},
                  "rev": 0, "updated_at": "",
                  "valid_from": "", "valid_until": "", "validity": "",
                  "superseded_by": ""}
    with _store_scope(store, cfg, open_store) as store:
        if store is None:
            base["note"] = "no reachable store"
            base[fc.KEY] = fc.NO_REACHABLE_STORE
            return base
        try:
            day = now or querybase._today()
            lim = max(1, min(int(limit), 12))
            if node.startswith(domain_hierarchy.ID_PREFIX):
                return _domain_context(store, node, owner=owner, offset=links_offset, cfg=cfg)
            if _seed_table(node)[0] == "Entity":
                return _entity_context(store, node, base, owner=owner,
                                       with_evidence=with_evidence, offset=links_offset, now=day)
            if _seed_table(node)[0] not in (*_SEMANTIC_LABELS, "Record", "Episode"):
                exact = execute(node_plan(node, owner=owner), cfg, store=store)
                if not exact.get("executed"):
                    return {**base, "status": "query_failed", "error": exact.get("error") or exact.get("note")}
                found = bool(exact.get("rows"))
                return {**base, "status": "unsupported_kind" if found else "unavailable",
                        "found": found, "note": "node context unavailable for this kind"}
            meta_label, meta_pk = _seed_table(node)
            if meta_label not in _SEMANTIC_LABELS:
                meta_label, meta_pk = "Concept", "concept_id"
            ol_expr = "c.one_liner" if meta_label == "Concept" else "''"
            vf_expr, vu_expr = validity.expr("c", "from"), validity.expr("c", "until")
            rows = store.run(
                f"MATCH (c:{meta_label}) WHERE c.{meta_pk} = $id AND c.owner_id = $owner "
                f"RETURN c.title AS title, {ol_expr} AS ol, c.props AS props, "
                f"{vf_expr} AS vf, {vu_expr} AS vu, "
                "c.domain AS domain, "
                + _track_cols("c"),
                {"id": pkns.key(owner, node), "owner": owner})
            if rows:
                props_obj = (validity.merge_props(rows[0].get("props"), rows[0].get("vf"), rows[0].get("vu"))
                             if meta_label == "Decision" else _props_to_obj(rows[0].get("props")))
                base.update(executed=True,
                            node_kind="decision" if meta_label == "Decision" else "concept",
                            title=rows[0].get("title") or node,
                            domain=rows[0].get("domain") or "",
                            one_liner=rows[0].get("ol") or "",
                            rev=rows[0].get("rev") or 0,
                            updated_at=rows[0].get("updated_at") or "",
                            props=props_obj)
                _stamp_validity(base, rows[0].get("vf"), rows[0].get("vu"), now=day)
                if meta_label == "Concept" and node.startswith(DOC_MIRROR_PREFIX):
                    try:
                        dm = store.run(
                            "MATCH (d:_DocMeta) WHERE d.doc_id = $doc AND d.owner_id = $owner "
                            "RETURN " + validity.expr("d", "from") + " AS vf, " + validity.expr("d", "until") + " AS vu, d.superseded_by AS sb",
                            {"doc": pkns.key(owner, doc_id_of(node)), "owner": owner}) or []
                    except Exception as exc:
                        dm = []
                        base["doc_validity_error"] = f"{type(exc).__name__}: {exc}"
                    if dm:
                        _stamp_validity(base, dm[0].get("vf"), dm[0].get("vu"), now=day)
                        base["superseded_by"] = str(dm[0].get("sb") or "")
            else:
                ep = store.run(
                    "MATCH (e:Episode) WHERE e.episode_id = $id AND e.owner_id = $owner "
                    "RETURN e.title AS title, e.summary AS s, e.domain AS domain, "
                    "e.props AS props, "
                    + _track_cols("e"),
                    {"id": pkns.key(owner, node), "owner": owner})
                if not ep:
                    if _seed_table(node)[0] == "Record":
                        rc = store.run(
                            "MATCH (r:Record) WHERE r.record_id = $id "
                            "AND r.owner_id = $owner "
                            "RETURN r.title AS title, r.props AS props, "
                            "r.domain AS domain, "
                            + _track_cols("r") + ", " + _validity_cols("r"),
                            {"id": pkns.key(owner, node), "owner": owner})
                        if rc:
                            base.update(executed=True, node_kind="record",
                                        title=rc[0].get("title") or node,
                                        domain=rc[0].get("domain") or "",
                                        rev=rc[0].get("rev") or 0,
                                        updated_at=rc[0].get("updated_at") or "",
                                        props=_props_to_obj(rc[0].get("props")))
                            _stamp_validity(base, rc[0].get("valid_from"),
                                            rc[0].get("valid_until"), now=day)
                            base["links"] = _node_links(store, node, owner=owner,
                                                        with_evidence=with_evidence,
                                                        offset=links_offset)
                            return base
                    base["status"] = "unavailable"
                    base["found"] = False
                    base["note"] = f"unknown node: {node}"
                    return base
                base.update(executed=True, node_kind="episode",
                            title=ep[0].get("title") or node,
                            domain=ep[0].get("domain") or "",
                            one_liner=ep[0].get("s") or "",
                            rev=ep[0].get("rev") or 0,
                            updated_at=ep[0].get("updated_at") or "",
                            props=_props_to_obj(ep[0].get("props")))
                _stamp_validity(base, "", "", now=day)
                base["arm"] = "none"
                base["excerpts"] = []
                base["links"] = _episode_links(store, node, owner=owner,
                                               with_evidence=with_evidence,
                                               offset=links_offset)
                return base
            from store.adapter_common import owner_predicate
            ment = store.run(
                f"MATCH (ch:Chunk)-[m:MENTIONS]->(c:{meta_label}) "
                f"WHERE c.{meta_pk} = $id AND {owner_predicate('c', 'owner')} "
                f"AND {owner_predicate('ch', 'owner')} "
                "RETURN ch.chunk_id AS cid, ch.doc_id AS doc_id, "
                "ch.section_title AS section, ch.text AS text, m.method AS method "
                "ORDER BY CASE m.method WHEN 'title' THEN 0 WHEN 'stem' THEN 1 ELSE 2 END, "
                f"ch.doc_id, ch.chunk_index LIMIT {lim}",
                {"id": pkns.key(owner, node), "owner": owner}) or []
            arm = "mentions" if ment else "none"
            if not ment and base["title"]:
                ids, fts_error = _owner_fts_ids(store, base["title"], lim, owner=owner)
                if fts_error:
                    base["excerpt_error"] = fts_error
                if ids:
                    ment = store.run(
                        "MATCH (ch:Chunk) WHERE ch.chunk_id IN $ids "
                        f"AND {owner_predicate('ch', 'owner')} "
                        "RETURN ch.chunk_id AS cid, ch.doc_id AS doc_id, "
                        "ch.section_title AS section, ch.text AS text, "
                        "'fts' AS method", {"ids": pkns.keys(owner, ids), "owner": owner}) or []
                    ment = _excerpt.by_rank(ment, ids)
                    arm = "fts" if ment else "none"
            srows = store.run(
                f"MATCH (ch:Chunk)-[:MENTIONS]->(c:{meta_label}) "
                f"WHERE c.{meta_pk} = $id AND {owner_predicate('c', 'owner')} "
                f"AND {owner_predicate('ch', 'owner')} "
                "RETURN ch.doc_id AS doc_id, count(ch.chunk_id) AS n",
                {"id": pkns.key(owner, node), "owner": owner}) or []
            doc_ids = sorted({r["doc_id"] for r in ment if r.get("doc_id")})
            all_ids = sorted({str(r.get("doc_id") or "") for r in srows
                              if r.get("doc_id")} | set(doc_ids))
            titles: dict[str, str] = {}
            if all_ids:
                for r in store.run(
                        "MATCH (d:_DocMeta) WHERE d.doc_id IN $ids "
                        f"AND {owner_predicate('d', 'owner')} "
                        "RETURN d.doc_id AS id, d.title AS t",
                        {"ids": pkns.keys(owner, all_ids), "owner": owner}) or []:
                    titles[r["id"]] = r.get("t") or ""
            _src = sorted(({"doc_id": str(r.get("doc_id") or ""),
                            "title": titles.get(str(r.get("doc_id") or ""), "")
                            or str(r.get("doc_id") or ""),
                            "mentions": int(r.get("n") or 0)} for r in srows
                           if r.get("doc_id")),
                          key=lambda s: (s["title"], s["doc_id"]))
            base["sources"] = {"total": len(_src),
                               **_window(_src, sources_offset, _NODE_SOURCES_CAP)}
            base["excerpts"] = [{
                "doc_id": r.get("doc_id") or "",
                "doc_title": titles.get(r.get("doc_id") or "", "") or (r.get("doc_id") or ""),
                "section": r.get("section") or "",
                "excerpt": _excerpt.excerpt(r.get("text") or "", base["title"],
                                            base.get("one_liner") or ""),
                "method": r.get("method") or "",
            } for r in ment]
            try:
                cites = _doc_cite_ids(store, owner, all_ids)
            except Exception as exc:
                cites = {}
                base["citation_error"] = f"{type(exc).__name__}: {exc}"
            base["excerpts"] = _cite_doc_rows(base["excerpts"], cites)
            base["sources"]["items"] = _cite_doc_rows(base["sources"]["items"], cites)
            base["arm"] = arm
            base["links"] = _node_links(store, node, owner=owner,
                                        with_evidence=with_evidence,
                                        offset=links_offset)
            return base
        except Exception as exc:
            base["status"] = "query_failed"
            base["note"] = base["error"] = f"{type(exc).__name__}: {exc}"
            return base


_NODE_LINKS_CAP = 24


def _domain_context(store, node_id: str, *, owner: str, offset: int, cfg=None) -> dict:
    base = {"kind": "node-context", "executed": False, "node": node_id,
            "node_kind": "domain"}
    domain = domain_hierarchy.parse_id(node_id)
    if not domain or not owner:
        return {**base, "status": "unavailable", "found": False}
    exact = node(domain_hierarchy.make_id(domain), owner=owner, cfg=cfg, store=store)
    if not exact.get("executed"):
        return {**base, "status": "query_failed", "error": exact.get("error") or exact.get("note")}
    if not exact.get("found"):
        return {**base, "status": "unavailable", "found": False}
    ring = _domain_neighbors(node_id, owner=owner, limit=None, cfg=cfg, store=store)
    if not ring.get("executed") or ring.get("error"):
        return {**base, "status": "query_failed", "error": ring.get("error") or ring.get("note")}
    mirrors = _topic_description_mirrors_by_domain(owner, cfg, store) or {}
    rows = [r for r in ring["neighbors"] if not (r["rel"] == "IN_DOMAIN" and r["id"] in mirrors)]
    children = [r for r in rows if r["rel"] == "PARENT_OF"]
    members = [r for r in rows if r["rel"] == "IN_DOMAIN"]
    counts = store.run(domain_hierarchy.scoped_counts_cypher(),
                       {"owner": owner, "domain": domain, "prefix": domain + "/"}) or []
    direct = sum(int(r.get("total") or 0) for r in counts if r.get("domain") == domain) \
        - sum(1 for d in mirrors.values() if d == domain)
    subtree = sum(int(r.get("total") or 0) for r in counts) \
        - sum(1 for d in mirrors.values() if d == domain or d.startswith(domain + "/"))
    expected_children = {domain + "/" + r["domain"][len(domain) + 1:].split("/")[0]
                         for r in counts if r.get("domain", "").startswith(domain + "/")}
    parent_path = domain.rpartition("/")[0]
    parent = ({"id": domain_hierarchy.make_id(parent_path), "title": parent_path,
               "domain": parent_path} if parent_path else None)
    topic = {"path": domain, "parent": parent,
             "child_topics": len(children), "direct_nodes": len(members),
             "subtree_nodes": subtree, "descendant_nodes": subtree - direct,
             "structure": {"total": len(rows), **_window(rows, offset)}}
    from api import topic_description
    topic["description"] = topic_description.read(store, owner=owner, domain=domain)
    if direct != len(members) or expected_children != {r["title"] for r in children}:
        topic["consistency"] = {"status": "membership_drift", "column_direct_nodes": direct,
                                "column_child_topics": len(expected_children)}
    return {**base, "executed": True, "found": True, "status": "ok",
            "title": domain.split("/")[-1], "domain": domain, "topic": topic}


def _window(items: list[dict], offset: int, cap: int = _NODE_LINKS_CAP) -> dict:
    off = max(0, int(offset or 0))
    page = items[off:off + cap]
    more = len(items) > off + len(page)
    out: dict = {"items": page, "truncated": more, "offset": off}
    if more:
        out["next_offset"] = off + len(page)
    return out


def _owner_fts_ids(store, text: str, limit: int, *, owner: str | None
                   ) -> tuple[list[str], str]:
    filters = {"owner_id": owner} if owner else None
    if owner and not flag(store, "scoped_chunk_search"):
        return [], ("owner_scope_unsupported: this store cannot filter full-text "
                    "search by owner")
    try:
        hits = store_search(store, "chunk_fulltext", text, limit, filters) or []
    except Exception as exc:
        kind = _classify_chunk_error(exc)
        if kind != "index_missing":
            return [], f"{kind}: {type(exc).__name__}: {exc}"
        if flag(store, "fts_index_remnant"):
            return [], f"fts_index_remnant: {_FTS_REMNANT}"
        builder = operation(store, "ensure_search_indexes")
        if builder is None:
            return [], f"index_missing: {type(exc).__name__}: {exc}"
        if _chunk_count(store) == 0:
            return [], ""
        try:
            builder(dim=None)
            hits = store_search(store, "chunk_fulltext", text, limit, filters) or []
        except Exception as exc2:
            return [], f"index_build_failed: {type(exc2).__name__}: {exc2}"
    return [h.get("id") for h in hits if h.get("id")], ""


def _entity_links(store, node: str, *, owner: str, with_evidence: bool = False,
                  offset: int = 0) -> dict:
    empty = {"degree": 0, "out": 0, "in": 0, "attached": 0, "total": 0, "items": [],
             "truncated": False, "executed": False}
    try:
        rows = store.run(_typed_neighbors_cypher(owner), {"node": pkns.key(owner, node),
                                                          "owner": owner}) or []
    except Exception:
        return empty
    order = {"out": 0, "in": 1}
    items = []
    for r in sorted(rows, key=lambda r: (order.get(r.get("dir") or "", 9),
                                         str(r.get("subtype") or ""),
                                         str(r.get("title") or ""),
                                         str(r.get("id") or ""))):
        eprops = _props_to_obj(r.get("raw_props")) if r.get("raw_props") else {}
        valid_from, valid_until = row_interval(r)
        item = {
            "id": r.get("id") or "", "title": r.get("title") or (r.get("id") or ""),
            "domain": r.get("domain") or "", "type": "TYPED", "subtype": r.get("subtype") or "",
            "dir": r.get("dir") or "",
            "evidence": bool((r.get("ev") or "").strip()),
            "confidence": _conf(r.get("conf")), "note": "",
            "valid_from": valid_from, "valid_until": valid_until,
            **({"props": eprops} if eprops else {}),
            **({"evidence_text": (r.get("ev") or "").strip()} if with_evidence else {}),
        }
        items.append(item)
    out_n = sum(1 for i in items if i["dir"] == "out")
    return {"degree": len(items), "out": out_n, "in": len(items) - out_n, "attached": 0,
            "total": len(items), "executed": True, **_window(items, offset)}


def _entity_context(store, node: str, base: dict, *, owner: str,
                    with_evidence: bool = False, offset: int = 0,
                    now: str | None = None) -> dict:
    rows = store.run(
        "MATCH (n:Entity) WHERE n.entity_id = $id AND n.owner_id = $owner "
        "RETURN n.title AS title, n.type AS type, n.types AS types, n.domain AS domain, n.props AS props, "
        "coalesce(n.tags, []) AS tags, coalesce(n.created, '') AS created, "
        "coalesce(n.content_time, '') AS content_time, "
        + validity.expr("n", "from") + " AS vf, " + validity.expr("n", "until") + " AS vu, "
        + _track_cols("n"), {"id": pkns.key(owner, node), "owner": owner}) or []
    if not rows:
        return {**base, "status": "unavailable", "found": False,
                "note": f"unknown node: {node}"}
    out = {**base, "executed": True, "node_kind": "entity",
           "title": rows[0].get("title") or node, "entity_type": rows[0].get("type") or "",
           "types": entity_types.members(rows[0].get("types"), rows[0].get("type")),
           "created": rows[0].get("created") or "", "content_time": rows[0].get("content_time") or "",
           "domain": rows[0].get("domain") or "",
           "props": _props_to_obj(rows[0].get("props")),
           "tags": list(rows[0].get("tags") or []),
           "rev": rows[0].get("rev") or 0, "updated_at": rows[0].get("updated_at") or ""}
    _stamp_validity(out, rows[0].get("vf") or "", rows[0].get("vu") or "", now=now)
    out["links"] = _entity_links(store, node, owner=owner, with_evidence=with_evidence,
                                 offset=offset)
    return out


def _conf(value) -> float | None:
    return None if value is None else float(value)


def _record_links(store, node: str, *, owner: str,
                  with_evidence: bool = False, offset: int = 0) -> dict:
    empty = {"degree": 0, "out": 0, "in": 0, "attached": 0, "total": 0, "items": [],
             "truncated": False, "executed": False}
    seed = "rc.record_id = $id AND rc.owner_id = $owner AND o.owner_id = $owner "
    params = {"id": pkns.key(owner, node), "owner": owner}
    try:
        rows = store.run(" UNION ALL ".join(
            f"MATCH (rc:Record)-[r:ATTACHES_TO]->(o:{ol}) WHERE {seed}"
            f"RETURN o.{opk} AS id, o.title AS title, o.domain AS domain, "
            "'ATTACHES_TO' AS type, 'out' AS dir, "
            "r.evidence AS ev, r.confidence AS conf, " + _VALIDITY_EMPTY
            for ol, opk in _SEMANTIC_PK.items()), params) or []
    except Exception:
        return empty
    sup_failed = False
    rels = "|".join(_RECORD_RELS)
    rt = rel_type(store, "r")
    try:
        rows += store.run(" UNION ALL ".join(
            f"MATCH {pat} WHERE {seed}"
            "RETURN o.record_id AS id, o.title AS title, o.domain AS domain, "
            f"{rt} AS type, '{d}' AS dir, "
            "r.evidence AS ev, r.confidence AS conf, " + _validity_cols("o")
            for pat, d in ((f"(rc:Record)-[r:{rels}]->(o:Record)", "out"),
                           (f"(o:Record)-[r:{rels}]->(rc:Record)", "in"))), params) or []
    except Exception:
        sup_failed = True
    order = {"out": 0, "in": 1}
    items = [{
        "id": r.get("id") or "", "title": r.get("title") or (r.get("id") or ""),
        "domain": r.get("domain") or "", "type": r.get("type") or "",
        "dir": r.get("dir") or "",
        "evidence": bool((r.get("ev") or "").strip()),
        "confidence": _conf(r.get("conf")), "note": "",
        **dict(zip(("valid_from", "valid_until"), row_interval(r))),
        **({"evidence_text": (r.get("ev") or "").strip()} if with_evidence else {}),
    } for r in sorted(rows, key=lambda r: (order.get(r.get("dir") or "", 9),
                                           str(r.get("type") or ""),
                                           str(r.get("title") or ""),
                                           str(r.get("id") or "")))]
    out_n = sum(1 for i in items if i["dir"] == "out")
    return {"degree": len(items), "out": out_n, "in": len(items) - out_n, "attached": 0,
            "total": len(items), "executed": True,
            **({"supersession_unavailable": True} if sup_failed else {}),
            **_window(items, offset)}


def _episode_links(store, node: str, *, owner: str,
                   with_evidence: bool = False, offset: int = 0) -> dict:
    empty = {"degree": 0, "out": 0, "in": 0, "attached": 0, "total": 0, "items": [],
             "truncated": False, "executed": False}
    try:
        rows = store.run(" UNION ALL ".join(
            f"MATCH (e:Episode)-[r:ABOUT]->(o:{ol}) "
            "WHERE e.episode_id = $id AND e.owner_id = $owner "
            "AND o.owner_id = $owner "
            f"RETURN o.{opk} AS id, o.title AS title, o.domain AS domain, "
            "r.evidence AS ev, r.confidence AS conf "
            for ol, opk in _SEMANTIC_PK.items()),
            {"id": pkns.key(owner, node), "owner": owner}) or []
    except Exception:
        return empty
    items = [{
        "id": r.get("id") or "", "title": r.get("title") or (r.get("id") or ""),
        "domain": r.get("domain") or "", "type": "ABOUT", "dir": "out",
        "evidence": bool((r.get("ev") or "").strip()),
        "confidence": _conf(r.get("conf")), "note": "",
        "valid_from": "", "valid_until": "",
        **({"evidence_text": (r.get("ev") or "").strip()} if with_evidence else {}),
    } for r in sorted(rows, key=lambda r: (str(r.get("title") or ""),
                                           str(r.get("id") or "")))]
    return {"degree": len(items), "out": len(items), "in": 0, "attached": 0,
            "total": len(items), "executed": True, **_window(items, offset)}


def _node_links(store, node: str, *, owner: str,
                with_evidence: bool = False, offset: int = 0) -> dict:
    empty = {"degree": 0, "out": 0, "in": 0, "attached": 0, "total": 0, "items": [],
             "truncated": False, "executed": False}
    _sl, _spk = _seed_table(node)
    if _sl == "Record":
        return _record_links(store, node, owner=owner, with_evidence=with_evidence,
                             offset=offset)
    if _sl not in _SEMANTIC_LABELS:
        _sl, _spk = "Concept", "concept_id"
    rows: list[dict] = []
    rt = rel_type(store, "r")
    try:
        arms = []
        for (sl, sp, dl, dp), rels in _GRAPH_READ_PAIRS.items():
            if sl not in _SEMANTIC_LABELS or dl not in _SEMANTIC_LABELS:
                continue
            for outgoing in (True, False):
                if (sl if outgoing else dl) != _sl:
                    continue
                ol, opk = (dl, dp) if outgoing else (sl, sp)
                pattern = (f"(c:{_sl})-[r:{'|'.join(rels)}]->(o:{ol})" if outgoing
                           else f"(o:{ol})-[r:{'|'.join(rels)}]->(c:{_sl})")
                arms.append(
                    f"MATCH {pattern} "
                    f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND o.owner_id = $owner "
                    f"RETURN o.{opk} AS id, o.title AS title, o.domain AS domain, "
                    f"{rt} AS type, '{'out' if outgoing else 'in'}' AS dir, "
                    "r.evidence AS ev, r.confidence AS conf")
        cc = " UNION ALL ".join(arms)
        rows = store.run(cc, {"id": pkns.key(owner, node), "owner": owner}) or []
    except Exception:
        return empty
    try:
        typed_arms = [
            f"MATCH (c:{_sl})-[r:TYPED]->(o:Entity) "
            f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND o.owner_id = $owner "
            "RETURN o.entity_id AS id, o.title AS title, o.domain AS domain, "
            "'TYPED' AS type, r.type AS subtype, 'out' AS dir, "
            "r.evidence AS ev, r.confidence AS conf, r.props AS edge_props",
            f"MATCH (o:Entity)-[r:TYPED]->(c:{_sl}) "
            f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND o.owner_id = $owner "
            "RETURN o.entity_id AS id, o.title AS title, o.domain AS domain, "
            "'TYPED' AS type, r.type AS subtype, 'in' AS dir, "
            "r.evidence AS ev, r.confidence AS conf, r.props AS edge_props",
        ]
        rows += store.run(" UNION ALL ".join(typed_arms),
                          {"id": pkns.key(owner, node), "owner": owner}) or []
    except Exception:
        pass

    attached: list[dict] = []
    try:
        attached = store.run(
            f"MATCH (b:Bridge)-[:CONNECTS]->(c:{_sl}) "
            f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND {_bridge_owner_pred('b')} "
            "RETURN b.bridge_id AS id, b.title AS title, b.source_domain AS domain, "
            "'CONNECTS' AS type, 'att' AS dir, '' AS ev, CAST(NULL AS DOUBLE) AS conf, "
            "'' AS raw_props, "
            + _VALIDITY_EMPTY + " "
            "UNION ALL "
            f"MATCH (e:Episode)-[r:ABOUT]->(c:{_sl}) "
            f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND e.owner_id = $owner "
            "RETURN e.episode_id AS id, e.title AS title, e.domain AS domain, "
            "'ABOUT' AS type, 'att' AS dir, r.evidence AS ev, r.confidence AS conf, "
            "'' AS raw_props, " + _VALIDITY_EMPTY + " "
            "UNION ALL "
            f"MATCH (rc:Record)-[r2:ATTACHES_TO]->(c:{_sl}) "
            f"WHERE c.{_spk} = $id AND c.owner_id = $owner AND rc.owner_id = $owner "
            "RETURN rc.record_id AS id, rc.title AS title, rc.domain AS domain, "
            "'ATTACHES_TO' AS type, 'att' AS dir, r2.evidence AS ev, "
            "r2.confidence AS conf, rc.props AS raw_props, " + _validity_cols("rc"),
            {"id": pkns.key(owner, node), "owner": owner}) or []
    except Exception:
        attached = []
    out_n = sum(1 for r in rows if r.get("dir") == "out")
    in_n = len(rows) - out_n
    items = []
    order = {"out": 0, "in": 1, "att": 2}
    for r in sorted(rows + attached,
                    key=lambda r: (order.get(r.get("dir") or "", 9),
                                   str(r.get("type") or ""), str(r.get("title") or ""),
                                   str(r.get("id") or ""))):
        props = _props_to_obj(r.get("raw_props")) if r.get("raw_props") else {}
        eprops = _props_to_obj(r.get("edge_props")) if r.get("edge_props") else {}
        item = {
            "id": r.get("id") or "", "title": r.get("title") or (r.get("id") or ""),
            "domain": r.get("domain") or "", "type": r.get("type") or "",
            "dir": r.get("dir") or "",
            "evidence": bool((r.get("ev") or "").strip()),
            "confidence": _conf(r.get("conf")),
            "note": (pick_body(props, title=r.get("title"))["text"]
                     if r.get("type") == "ATTACHES_TO" else ""),
            **dict(zip(("valid_from", "valid_until"), row_interval(r))),
            **({"subtype": r["subtype"]} if r.get("subtype") else {}),
            **({"props": eprops} if eprops else {}),
        }
        if with_evidence:
            item["evidence_text"] = (r.get("ev") or "").strip()
        items.append(item)
    return {"degree": len(rows), "out": out_n, "in": in_n, "attached": len(attached),
            "total": len(rows) + len(attached), "executed": True,
            **_window(items, offset)}
