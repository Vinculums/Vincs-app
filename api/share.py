# -*- coding: utf-8 -*-
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timezone

from . import fragment as frag
from . import import_plan
from . import node_schema
from . import packfile
from .role_contract import HOST_ADMIN_FLAG
from . import query as q
from store import pkns, querybase, validity
from store.querybase import DOC_MIRROR_PREFIX, doc_id_of
from store.embedded_schema import _NODE_TABLES, _REL_TABLES
from . import docstore as ds

PACK_VERSION = 1


def _concepts_plan(*, owner: str, domain: str | None = None,
                   ids: list[str] | None = None) -> q.QueryPlan:
    where, params = ["c.owner_id = $owner"], {"owner": owner}
    if ids is not None:
        where.append("c.concept_id IN $ids")
        params["ids"] = pkns.keys(owner, ids)
    elif domain:
        where.append(q.domain_subtree_where(["c.domain"], [domain], params))
    cypher = (
        f"MATCH (c:Concept) WHERE {' AND '.join(where)} "
        "RETURN c.concept_id AS id, c.title AS title, c.domain AS domain, "
        "c.tags AS tags, c.topic AS topic, c.one_liner AS one_liner, c.props AS props, "
        "c.created AS created, "
        "c.content_time AS content_time, " + validity.expr("c", "from") + " AS valid_from, " + validity.expr("c", "until") + " AS valid_until"
    )
    return q.QueryPlan("share_concepts", cypher, params, note="share projection (no preference)")


def _episodes_plan(*, owner: str, domain: str | None = None,
                   ids: list[str] | None = None) -> q.QueryPlan:
    where = ["e.owner_id = $owner"]
    params: dict = {"owner": owner}
    if ids is not None:
        where.append("e.episode_id IN $ids")
        params["ids"] = pkns.keys(owner, ids)
    elif domain:
        where.append(q.domain_subtree_where(["e.domain"], [domain], params))
    cypher = (
        f"MATCH (e:Episode) WHERE {' AND '.join(where)} "
        "RETURN e.episode_id AS id, e.title AS title, e.domain AS domain, "
        "e.date AS date, e.summary AS summary, e.tags AS tags, e.props AS props"
    )
    return q.QueryPlan("share_episodes", cypher, params, note="share projection (no preference)")


def _content_plan(kind: str, *, owner: str, domain: str | None = None,
                  ids: list[str] | None = None) -> q.QueryPlan:
    label, pk = node_schema.NODE_MAP[kind]
    where, params = ["n.owner_id = $owner"], {"owner": owner}
    if ids is not None:
        where.append(f"n.{pk} IN $ids")
        params["ids"] = pkns.keys(owner, ids)
    elif domain:
        where.append(q.domain_subtree_where(["n.domain"], [domain], params))
    fields = ["title", "domain", "tags", "props", "created"]
    if kind == "record":
        fields += ["content_time", "valid_from", "valid_until"]
    extra = ", " + validity.decision_expr("n") if kind == "decision" else ""
    return q.QueryPlan(
        f"share_{kind}s", f"MATCH (n:{label}) WHERE {' AND '.join(where)} "
        f"RETURN n.{pk} AS id, " + ", ".join(validity.column("n", f) for f in fields) + extra,
        params, note="share projection (no preference)")


def _share_edges_plan(*, owner: str, ids: list[str]) -> q.QueryPlan:
    pairs = []
    for source in ("concept", "decision"):
        for target in ("concept", "decision"):
            for relation in node_schema.CC_EDGES.values():
                if relation not in ("RELATED_TO", "RETURNS_TO") or source == target == "concept":
                    pairs.append((source, target, relation))
    pairs += [(s, t, "ABOUT") for s in ("episode", "decision")
              for t in ("concept", "decision")]
    pairs += [("record", t, "ATTACHES_TO") for t in ("concept", "decision")]
    pairs += [(kind, kind, "SUPERSEDES") for kind in node_schema.SUPERSEDES_KINDS]
    arms = []
    for source, target, relation in pairs:
        sl, sp = node_schema.NODE_MAP[source]
        tl, tp = node_schema.NODE_MAP[target]
        role = "r.type" if relation == "ATTACHES_TO" else "''"
        arms.append(
            f"MATCH (a:{sl})-[r:{relation}]->(b:{tl}) "
            f"WHERE a.owner_id = $owner AND b.owner_id = $owner "
            f"AND a.{sp} IN $ids AND b.{tp} IN $ids "
            f"RETURN a.{sp} AS id, b.{tp} AS target, '{relation}' AS rel, "
            f"{role} AS role, r.evidence AS evidence, r.confidence AS confidence, "
            "r.created AS edge_created")
    return q.QueryPlan("share_edges", " UNION ALL ".join(arms),
                       {"owner": owner, "ids": pkns.keys(owner, ids)})


def _share_reach_plan(*, owner: str, frontier: dict[str, set[str]]) -> q.QueryPlan:
    from store.embedded_schema import DOMAIN_RELS, _rel_pairs
    pairs = set()
    for relation, sources, targets, _ in _REL_TABLES:
        if relation in DOMAIN_RELS:
            continue
        for source, target in _rel_pairs(sources, targets):
            pairs.add((source, target, relation))
            pairs.add((target, source, relation))
    arms, params = [], {"owner": owner}
    for source, target, relation in sorted(pairs):
        if not frontier.get(source):
            continue
        sp, tp = _NODE_TABLES[source]["pk"], _NODE_TABLES[target]["pk"]
        param = f"ids_{source}"
        values = sorted(frontier[source])
        params[param] = values if source == "Domain" else pkns.keys(owner, values)
        where = [f"a.{sp} IN ${param}"]
        for alias, label in (("a", source), ("b", target)):
            if label == "Bridge":
                where.append(q._bridge_owner_pred(alias))
            elif label == "Chunk":
                where.append(f"({alias}.owner_id = $owner OR {alias}.owner_id = '')")
            elif any(col == "owner_id" for col, _ in _NODE_TABLES[label]["cols"]):
                where.append(f"{alias}.owner_id = $owner")
        arms.append(f"MATCH (a:{source})-[:{relation}]-(b:{target}) "
                    f"WHERE {' AND '.join(where)} RETURN '{target}' AS kind, b.{tp} AS id")
    if not arms:
        return q.QueryPlan("share_reach", "RETURN '' AS kind, '' AS id LIMIT 0", {})
    return q.QueryPlan("share_reach", " UNION ALL ".join(arms), params)


def _tag_filter(rows: list[dict], tags: list[str] | None) -> list[dict]:
    if not tags:
        return rows
    want = set(tags)
    return [r for r in rows if want & set(r.get("tags") or [])]


def _read_props(row: dict, warnings: list[str]) -> dict:
    raw = row.get("props")
    if not raw:
        return {}
    try:
        props = json.loads(raw)
    except (TypeError, ValueError):
        props = None
    if not isinstance(props, dict):
        warnings.append(f"stored props of {row['id']} are not a JSON object; "
                        "exported the node without them")
        return {}
    return props


def _docs_for_concepts(store, *, owner: str, concept_ids: list[str],
                       decision_ids: list[str] | None = None, cfg=None,
                       refs: dict[str, list[str]] | None = None,
                       include_all: bool = False) -> list[dict]:
    if not include_all and not concept_ids and not decision_ids:
        return []
    owns = store is None
    if owns:
        from store.backend import open_store
        from store.config import load_config
        store = open_store(cfg or load_config())
        if store is None:
            return []
    try:
        as_given = {pkns.key(owner, i): i for i in (*concept_ids, *(decision_ids or []))}
        by_doc: dict[str, set[str]] = {}
        if include_all:
            for doc in ds.list_docs(store, owner=owner, detail="summary")["docs"]:
                by_doc[doc["doc_id"]] = set()

        def _carried(rows_) -> None:
            for r in rows_ or []:
                did, node = r.get("doc_id"), r.get("node")
                if not did:
                    continue
                held = by_doc.setdefault(did, set())
                if node:
                    held.add(as_given.get(node) or node)

        rows = store.run(
            "MATCH (c:Chunk)-[:MENTIONS]->(co:Concept) "
            "WHERE co.concept_id IN $ids AND c.owner_id = $o "
            "RETURN DISTINCT c.doc_id AS doc_id, co.concept_id AS node",
            {"ids": pkns.keys(owner, list(concept_ids)), "o": owner})
        _carried(rows)
        if decision_ids:
            rows = store.run(
                "MATCH (c:Chunk)-[:MENTIONS]->(d:Decision) "
                "WHERE d.decision_id IN $ids AND d.owner_id = $o AND c.owner_id = $o "
                "RETURN DISTINCT c.doc_id AS doc_id, d.decision_id AS node",
                {"ids": pkns.keys(owner, decision_ids), "o": owner})
            _carried(rows)
        for cid in concept_ids:
            logical = pkns.strip(cid)
            if logical.startswith(DOC_MIRROR_PREFIX):
                did = doc_id_of(logical)
                if did:
                    by_doc.setdefault(did, set()).add(cid)
        docs: list[dict] = []
        day = querybase._today()
        for did in sorted(by_doc):
            got = ds.get_doc(store, did, owner=owner, now=day)
            if not got.get("executed"):
                if include_all:
                    raise ValueError("Could not read every document. Try sharing again.")
                continue
            if include_all and not got.get("verified"):
                raise ValueError("Could not verify every document. Try sharing again.")
            docs.append({
                "doc_id": did, "title": got.get("title") or "",
                "origin": got.get("origin") or "", "content_hash": got.get("content_hash"),
                "updated_at": got.get("updated_at") or "", "text": got.get("text") or "",
                "content_time": (ds._meta(store, did, owner=owner) or {}).get("content_time") or "",
            })
            if refs is not None:
                refs[did] = sorted(by_doc[did])
        return docs
    finally:
        if owns:
            store.close()


def _share_node_cap() -> int:
    try:
        return int(os.environ.get("VINC_SHARE_MAX_NODES", "2000"))
    except ValueError:
        return 2000


def build_share_pack(*, owner: str, domain: str | None = None,
                     tags: list[str] | None = None, seed: str | None = None,
                     ids: list[str] | None = None,
                     depth: int = 2, include_records: bool = True,
                     generated_at: str | None = None, max_nodes: int | None = None,
                     cfg=None, store=None, doc_refs: bool = False) -> dict:
    if ids is not None:
        c_res = q.execute(_concepts_plan(owner=owner, ids=sorted(ids)), cfg, store=store)
    elif seed:
        reached = {label: {seed} for label in ("Concept", "Episode", "Record", "Decision")}
        frontier = reached
        for _ in range(max(1, min(int(depth), 4))):
            ids_res = q.execute(_share_reach_plan(owner=owner, frontier=frontier),
                                cfg, store=store)
            if not ids_res.get("executed"):
                return {"executed": False, "note": ids_res.get("note", "no reachable store")}
            frontier = {}
            for row in ids_res.get("rows", []):
                label, nid = row["kind"], row["id"]
                if nid not in reached.setdefault(label, set()):
                    frontier.setdefault(label, set()).add(nid)
                    reached[label].add(nid)
            if not frontier:
                break
        ids = sorted({nid for label in ("Concept", "Episode", "Record", "Decision")
                      for nid in reached.get(label, set())})
        c_res = q.execute(_concepts_plan(owner=owner, ids=ids), cfg, store=store)
    else:
        c_res = q.execute(_concepts_plan(owner=owner, domain=domain), cfg, store=store)
    if not c_res.get("executed"):
        return {"executed": False, "note": c_res.get("note", "no reachable store")}
    concepts = _tag_filter(c_res.get("rows", []), tags)
    concept_ids = {c["id"] for c in concepts}
    warnings: list[str] = []
    selected = {}
    for kind in ("decision", "record", "episode"):
        if not include_records:
            selected[kind] = []
            continue
        plan = (_episodes_plan(owner=owner, domain=domain, ids=ids) if kind == "episode"
                else _content_plan(kind, owner=owner, domain=domain, ids=ids))
        result = q.execute(plan, cfg, store=store)
        if not result.get("executed"):
            return {"executed": False, "note": result.get("note", "no reachable store")}
        selected[kind] = _tag_filter(result.get("rows", []), tags)
    id_set = concept_ids | {r["id"] for rows in selected.values() for r in rows}

    cap = _share_node_cap() if max_nodes is None else max_nodes
    if cap > 0 and len(id_set) > cap:
        return {"executed": False, "note": "share_too_large",
                "node_count": len(id_set), "limit": cap}

    edges: list[dict] = []
    if id_set:
        e_res = q.execute(_share_edges_plan(ids=sorted(id_set), owner=owner),
                          cfg, store=store)
        if not e_res.get("executed"):
            return {"executed": False, "note": e_res.get("note", "no reachable store")}
        seen = set()
        for r in e_res.get("rows", []):
            relation = r.get("rel") or ""
            ftype = (r.get("role") if relation == "ATTACHES_TO" else
                     "about" if relation == "ABOUT" else
                     "supersedes" if relation == "SUPERSEDES" else
                     node_schema.REL_TO_FRAGMENT.get(relation))
            tgt = r.get("target")
            if not tgt or tgt not in id_set or r["id"] not in id_set:
                continue
            if relation == "SUPERSEDES" and not str(r.get("evidence") or "").strip():
                warnings.append(f"{relation} {r['id']} -> {tgt} has no evidence; "
                                "left out of the pack")
                continue
            if (not ftype or (relation == "ATTACHES_TO" and ftype not in node_schema.CC_EDGES)):
                warnings.append(f"{relation} {r['id']} -> {tgt} has no exportable "
                                f"type ({ftype!r}); left out of the pack")
                continue
            key = (r["id"], ftype, tgt)
            if key in seen:
                continue
            seen.add(key)
            e = {"from": r["id"], "to": tgt, "type": ftype}
            if r.get("edge_created"):
                e["created"] = r["edge_created"]
            authored = relation in ("RETURNS_TO", "SUPERSEDES")
            for field in ("evidence", "confidence"):
                if r.get(field) or (authored and r.get(field) is not None):
                    e[field] = r[field]
            edges.append(e)

    nodes: list[dict] = []
    for c in concepts:
        n = {"id": c["id"], "type": "concept", "title": c.get("title") or c["id"],
             "domain": c.get("domain") or "", "tags": c.get("tags") or []}
        if c.get("created"):
            n["created"] = c["created"]
        for field in ("content_time", "valid_from", "valid_until"):
            if c.get(field):
                n[field] = c[field]
        props = {}
        if c.get("topic"):
            props["topic"] = c["topic"]
        if c.get("one_liner"):
            props["one_liner"] = c["one_liner"]
        props.update(_read_props(c, warnings))
        if props:
            n["props"] = props
        nodes.append(n)
    for kind, rows in selected.items():
        for row in rows:
            node = {"id": row["id"], "type": kind, "title": row.get("title") or "",
                    "domain": row.get("domain") or "", "tags": row.get("tags") or []}
            for field in ("created", "content_time", "valid_from", "valid_until", "date", "summary"):
                if row.get(field):
                    node[field] = row[field]
            props = _read_props(row, warnings)
            if kind == "decision":
                props = validity.merge_props(props, row.get("_vf"), row.get("_vu"))
            if props or kind == "decision":
                node["props"] = props or {}
            nodes.append(node)

    refs: dict[str, list[str]] | None = {} if doc_refs else None
    try:
        documents = _docs_for_concepts(
            store, owner=owner, concept_ids=sorted(concept_ids),
            decision_ids=sorted(r["id"] for r in selected["decision"]), cfg=cfg, refs=refs,
            include_all=ids is None and not (seed or domain or tags) and include_records)
    except ValueError as exc:
        return {"executed": False, "note": str(exc)}

    created = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pack = {
        "vinc_pack": PACK_VERSION,
        "kind": "share",
        "manifest": {
            "created": created,
            "scope": {"domain": domain, "tags": tags or [],
                      "seed": seed, "depth": depth if seed else None,
                      "ids": len(ids) if ids is not None else None},
            "counts": {"concepts": len(concepts),
                       "records": len(selected["episode"]) + len(selected["record"]),
                       "decisions": len(selected["decision"]),
                       "edges": len(edges), "documents": len(documents)},
            "note": "Preference signals are not included — they stay with the origin account.",
        },
        "fragment": {"nodes": nodes, "edges": edges},
        "executed": True,
    }
    if warnings:
        pack["manifest"]["warnings"] = warnings
    if documents:
        pack["documents"] = documents
        if refs is not None:
            pack["doc_refs"] = refs
    return pack


def _apply_community_source(node, community_source: dict):
    if not isinstance(node, dict):
        return node
    raw_id = node.get("id")
    nid = raw_id.strip() if isinstance(raw_id, str) else ""
    if not nid.startswith("concept:agent-"):
        return node
    props = copy.deepcopy(node["props"]) if isinstance(node.get("props"), dict) else {}
    props["status"] = "proposed"
    props["active"] = False
    props["community_source"] = copy.deepcopy(community_source)
    return {**node, "id": nid, "props": props}


def import_share_pack(pack: dict, *, owner: str, cfg=None, store=None,
                      max_domains: int | None = None, mode: str = "replace",
                      replace_ids: list[str] | None = None, landed: bool = False,
                      community_source: dict | None = None) -> dict:
    from vinc_mcp import agent_export_contract
    marked_agent = isinstance(pack, dict) and pack.get("kind") == agent_export_contract.AGENT_PACK_KIND
    if marked_agent and (type(pack.get("vinc_pack")) is not int
                         or pack["vinc_pack"] != agent_export_contract.AGENT_PACK_VERSION):
        return {"executed": False, "error": "unsupported_community_agent_pack_version"}
    if not isinstance(pack, dict) or (not marked_agent and pack.get("vinc_pack") != PACK_VERSION):
        return {"executed": False,
                "error": f"unsupported pack version: {(pack.get('vinc_pack') if isinstance(pack, dict) else None)!r} "
                         f"(expected {PACK_VERSION})"}
    fragment = {k: v for k, v in (pack.get("fragment") or {}).items() if k != HOST_ADMIN_FLAG}
    if isinstance(fragment.get("nodes"), list):
        fragment["nodes"] = [frag.snapshot_node(n) if isinstance(n, dict) else n for n in fragment["nodes"]]
        if isinstance(community_source, dict):
            fragment["nodes"] = [_apply_community_source(n, community_source) for n in fragment["nodes"]]
    documents = pack.get("documents") or []
    owns = store is None
    if owns:
        from store.backend import open_store
        from store.config import load_config
        store = open_store(cfg or load_config())
    if store is None:
        return {"executed": False, "error": "no reachable store"}
    try:
        if marked_agent:
            from . import community_agents
            return community_agents.import_file(pack, owner=owner, store=store, max_domains=max_domains)
        if mode not in import_plan.MODES:
            return {"executed": False, "error": "invalid_import_mode"}
        planned = None
        if landed or mode != import_plan.REPLACE or replace_ids is not None:
            planned = import_plan.classify(store, fragment, owner=owner, documents=documents)
        merge_input = {**fragment, "owner": owner}
        if planned is not None:
            nodes, edges = import_plan.select(planned, mode=mode, replace_ids=replace_ids)
            merge_input = {**merge_input, "nodes": nodes, "edges": edges}
        from . import dtcg_mirror
        refused = dtcg_mirror.refusal(store, merge_input.get("nodes"), owner or frag.DEFAULT_OWNER,
                                      owner_explicit=bool(owner))
        if refused:
            return refused
        from . import type_review
        manifest = pack.get("manifest") if isinstance(pack.get("manifest"), dict) else {}
        res = frag.merge_fragment(merge_input, store=store, max_domains=max_domains,
                                  arrival=type_review.arrival("pack", manifest.get("pack_id") or manifest.get("id") or ""))
        if res.get("error") == "domain_limit_reached":
            return res
        dcounts = {"created": 0, "replaced": 0, "skipped": 0}
        if documents:
            dapplied = dskipped = 0
            for d in documents:
                r = ds.put_doc(store, owner=owner, text=d.get("text") or "",
                               doc_id=None, title=d.get("title") or "",
                               origin=d.get("origin") or "",
                               content_time=d.get("content_time") or None,
                               create_only=mode == import_plan.ADD_NEW)
                if (r.get("executed") and r.get("skipped")) or r.get("error") == "write_conflict":
                    dskipped += 1
                elif r.get("executed"):
                    dapplied += 1
                    dcounts["created" if r.get("created") else "replaced"] += 1
            dcounts["skipped"] = len(documents) - dapplied
            res["documents"] = {"applied": dapplied, "skipped": dskipped,
                                 "total": len(documents)}
        if planned is not None and res.get("executed") is True and not res.get("error"):
            res["import_mode"] = mode
            res["landed"] = import_plan.landed(planned, mode=mode, replace_ids=replace_ids,
                                               documents=dcounts)
    finally:
        if owns:
            store.close()
    res["manifest"] = pack.get("manifest")
    return res


def scan_inbox(path: str, *, owner: str, store) -> dict:
    from pathlib import Path as _P
    root = _P(path)
    results, errors = [], []
    if not root.is_dir():
        return {"executed": False, "error": f"inbox not a directory: {path}"}
    for f in sorted(root.glob("*")):
        if f.suffix.lower() not in (".json", ".vincpack") or f.name.endswith(".done"):
            continue
        try:
            pack = packfile.read_file(f)
            res = import_share_pack(pack, owner=owner, store=store,
                                    mode=import_plan.DEFAULT_PACK_MODE)
            if res.get("executed"):
                f.rename(f.with_name(f.name + ".done"))
                if res.get("kind") == "community-agent-import":
                    results.append({"file": f.name, **{key: res[key] for key in (
                        "kind", "node_id", "owner", "rev", "status", "source_hash", "version", "mode",
                        "operation_id", "receipt", "replayed") if key in res}})
                else:
                    results.append({"file": f.name, "merged": res["merged"]})
            else:
                errors.append({"file": f.name, "error": res.get("error", "?")})
        except (ValueError, OSError) as exc:
            errors.append({"file": f.name, "error": f"{type(exc).__name__}: {exc}"})
    return {"executed": True, "imported": results, "errors": errors}
