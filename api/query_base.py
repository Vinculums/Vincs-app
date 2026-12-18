# -*- coding: utf-8 -*-
from __future__ import annotations

from contextlib import contextmanager

from store import pkns
from store.config import load_config
from store.querybase import (
    DOC_MIRROR_PREFIX,
    QueryPlan,
    _props_to_obj,
    doc_id_of,
    domains as _domain_rows,
    execute,
    interval_value,
    mirror_id,
    validity_state,
)
from vinc_rag.retrieval import _node_fallback_search

from .node_schema import (
    CC_EDGES,
    EC_EDGES,
    NODE_MAP,
    OWNER_SCOPED_LABELS,
    SUPERSEDES_EDGE,
    SUPERSEDES_REL,
)


_SEMANTIC_PK: dict[str, str] = {"Concept": "concept_id", "Decision": "decision_id"}
_SEMANTIC_LABELS = frozenset(_SEMANTIC_PK)

_SEED_TABLES: dict[str, tuple[str, str]] = {
    **{prefix: table for prefix, table in NODE_MAP.items() if prefix != "domain"},
    "entity": ("Entity", "entity_id"),
}

_OWNER_SCOPED_LABELS = OWNER_SCOPED_LABELS

_CC_RELS = tuple(CC_EDGES.values())

_FRAGMENT_EDGE_TO_REL = {**CC_EDGES, **EC_EDGES, SUPERSEDES_EDGE: SUPERSEDES_REL}

def _derive_sync_edge_rels(*, wiki: bool = False) -> dict[str, tuple[tuple[str, str, str, str], ...]]:
    from store import embedded_schema as _es
    pks = {lbl: spec["pk"] for lbl, spec in _es.node_table_specs().items()}
    out: dict[str, list[tuple[str, str, str, str]]] = {}
    for spec in _es.rel_table_specs():
        rel, src, dst = spec["label"], spec["from"], spec["to"]
        if rel not in _SYNCED_EDGE_RELS or src not in pks or dst not in pks:
            continue
        if not wiki and _es.wiki_only_pair(rel, src, dst):
            continue
        out.setdefault(rel, []).append((src, pks[src], dst, pks[dst]))
    return {k: tuple(v) for k, v in out.items()}


_SYNCED_EDGE_RELS = _CC_RELS + ("ABOUT", "ATTACHES_TO", "SUPERSEDES")
SYNC_EDGE_RELS: dict[str, tuple[tuple[str, str, str, str], ...]] = _derive_sync_edge_rels()
WIKI_EDGE_RELS: dict[str, tuple[tuple[str, str, str, str], ...]] = _derive_sync_edge_rels(wiki=True)


_RECORD_RELS = ("RELATED_TO", "DERIVES_FROM", "SUPERSEDES")


def _graph_read_pairs() -> dict[tuple[str, str, str, str], tuple[str, ...]]:
    groups: dict[tuple[str, str, str, str], list[str]] = {}
    for rel in _CC_RELS + ("ABOUT", "SUPERSEDES"):
        for pair in SYNC_EDGE_RELS[rel]:
            if ((pair[0] in _SEMANTIC_LABELS and pair[2] in _SEMANTIC_LABELS)
                    or rel == "ABOUT"
                    or (rel in _RECORD_RELS and pair[0] == pair[2] == "Record")):
                groups.setdefault(pair, []).append(rel)
    return {pair: tuple(rels) for pair, rels in groups.items()}


_GRAPH_READ_PAIRS = _graph_read_pairs()


def _wiki_read_pairs() -> dict[tuple[str, str, str, str], tuple[str, ...]]:
    groups: dict[tuple[str, str, str, str], list[str]] = {}
    for rel in ("RELATED_TO", "PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM", "ABOUT"):
        for pair in WIKI_EDGE_RELS[rel]:
            if pair not in SYNC_EDGE_RELS[rel]:
                groups.setdefault(pair, []).append(rel)
    return {pair: tuple(rels) for pair, rels in groups.items()}


_WIKI_READ_PAIRS = _wiki_read_pairs()
_CONCEPT_READ_PATTERN = "|".join(_GRAPH_READ_PAIRS[("Concept", "concept_id", "Concept", "concept_id")])

_DIRECTED_RELS = frozenset({"PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM"})
_REVERSED_RELS = ("DERIVES_FROM", "INHERITS_FROM")


def normalize_domains(domain: str | None = None,
                      domains: list[str] | None = None) -> list[str]:
    raw = list(domains or ([] if domain is None else [domain]))
    out: list[str] = []
    for d in raw:
        d = (d or "").strip()
        if d and d not in out:
            out.append(d)
    return out


def _track_cols(alias: str, prefix: str = "") -> str:
    return (f"coalesce({alias}.rev, 0) AS {prefix}rev, "
            f"coalesce({alias}.updated_at, '') AS {prefix}updated_at")


def _stamp_validity(base: dict, valid_from, valid_until, *, now: str | None = None) -> None:
    base["valid_from"] = interval_value(valid_from, stamps=True)
    base["valid_until"] = interval_value(valid_until, stamps=True)
    base["validity"] = validity_state(base["valid_from"], base["valid_until"], now=now)
    props = base.get("props") if isinstance(base.get("props"), dict) else {}
    base["superseded_by"] = str(props.get("superseded_by") or "")


def _bridge_owner_pred(alias: str) -> str:
    return f"({alias}.owner_id = $owner OR {alias}.owner_id = '')"


def _edge_cost(edge: dict) -> float:
    try:
        c = float(edge.get("confidence") or 0.0)
    except (TypeError, ValueError):
        c = 0.0
    return 1.0 - min(1.0, max(0.0, c))


BASIS_RECORDED = "recorded"
BASIS_CONTENT = "content"


@contextmanager
def _store_scope(store, cfg, opener):
    owns = store is None
    if owns:
        store = opener(cfg or load_config())
    try:
        yield store
    finally:
        if owns and store is not None:
            store.close()


def _seed_table(seed: str) -> tuple[str, str]:
    prefix = seed.split(":", 1)[0] if ":" in seed else ""
    if not prefix:
        return ("Concept", "concept_id")
    return _SEED_TABLES.get(prefix, ("Entity", "entity_id"))


def _stored_column(col: str, pk: str, alias: str = "n", prefix: str = "", *, blank: bool = False) -> str:
    from store import validity
    name = prefix + ("id" if col == pk else col)
    if blank and col in ("valid_from", "valid_until"):
        return f"{validity.expr(alias, col[6:], blank=True)} AS {name}"
    return validity.column(alias, col, name)


def node_plan(node_id: str, *, owner: str) -> QueryPlan:
    from store.embedded_schema import node_table_specs

    if node_id.startswith("domain:"):
        name = node_id[len("domain:"):]
        branches = [
            f"MATCH (n:{label}) WHERE n.owner_id = $owner "
            "AND (n.domain = $name OR n.domain STARTS WITH $prefix) "
            "RETURN $name AS name"
            for label in ("Concept", "Record", "Episode", "Decision", "Entity")
        ]
        return QueryPlan("node", " UNION ALL ".join(branches),
                         {"owner": owner, "name": name, "prefix": name + "/"})
    label, pk = _seed_table(node_id)
    columns = node_table_specs()[label]["cols"]
    names = [col for col in columns if not col.endswith(("_prec", "_ts"))]
    if label != "Decision" and "valid_from_date" in columns:
        names += [col for col in ("valid_from", "valid_until") if col not in names]
    fields = ", ".join(_stored_column(col, pk, blank=label == "Concept") for col in names)
    if label == "Decision":
        from store import validity
        fields += ", " + validity.decision_expr("n")
    if node_id.startswith(DOC_MIRROR_PREFIX):
        from store.search_temporal import FIELDS
        dates = ", ".join(_stored_column(key, "", "d", "_doc_") for key in FIELDS)
        return QueryPlan("node", f"MATCH (n:{label}) WHERE n.{pk} = $node "
                         "AND n.owner_id = $owner OPTIONAL MATCH (d:_DocMeta) "
                         "WHERE d.doc_id = $doc AND d.owner_id = $owner "
                         f"RETURN {fields}, d.doc_id AS _doc_id, {dates}",
                         {"node": pkns.key(owner, node_id), "owner": owner,
                          "doc": pkns.key(owner, doc_id_of(node_id))})
    return QueryPlan("node", f"MATCH (n:{label}) WHERE n.{pk} = $node "
                     f"AND n.owner_id = $owner RETURN {fields}",
                     {"node": pkns.key(owner, node_id), "owner": owner})


def node(node_id: str, *, owner: str, cfg=None, store=None) -> dict:
    result = execute(node_plan(node_id, owner=owner), cfg, store=store)
    rows = result.pop("rows", [])
    if not result.get("executed"):
        return result
    result["found"] = bool(rows)
    result["node"] = None
    if rows:
        stored = dict(rows[0])
        doc_meta = None
        if "_doc_id" in stored:
            from store.search_temporal import FIELDS
            present = stored.pop("_doc_id") is not None
            values = {key: stored.pop("_doc_" + key, None) for key in FIELDS}
            if present:
                doc_meta = values
        if node_id.startswith("domain:"):
            stored = {"id": node_id, "kind": "domain", "name": stored["name"]}
        else:
            stored["kind"] = stored.get("type") or _seed_table(node_id)[0].lower()
        vf = stored.pop("_vf", None)
        vu = stored.pop("_vu", None)
        if "props" in stored:
            from store import validity
            stored["props"] = (validity.merge_props(stored["props"], vf, vu)
                               if stored.get("kind") == "decision" else _props_to_obj(stored["props"]))
        from store.search_temporal import metadata
        if stored.get("kind") != "domain":
            stored["temporal"] = metadata(doc_meta if doc_meta is not None else stored)
            stored["temporal"]["claim_status"] = "unassessed"
            stored["temporal"]["claim_assessment_scope"] = "stored_fields"
        result["node"] = stored
    return result


def _topic_description_mirrors_by_domain(owner: str | None, cfg=None, store=None) -> dict[str, str] | None:
    if not owner:
        return {}
    from api import topic_description
    res = execute(QueryPlan("topic_description_mirrors",
        "MATCH (d:_DocMeta) WHERE d.origin = $origin AND d.owner_id = $owner "
        "RETURN d.doc_id AS doc_id", {"origin": topic_description.ORIGIN, "owner": owner},
        note="topic description mirrors"), cfg, store=store)
    if not res.get("executed"):
        return None
    ids = [mirror_id(str(r["doc_id"])) for r in res.get("rows", []) if r.get("doc_id")]
    if not ids:
        return {}
    got = execute(QueryPlan("topic_description_mirror_domains",
        "MATCH (c:Concept) WHERE c.owner_id = $owner AND c.concept_id IN $ids "
        "RETURN c.concept_id AS id, c.domain AS domain",
        {"owner": owner, "ids": pkns.keys(owner, ids)}, note="topic description mirror topics"),
        cfg, store=store)
    if not got.get("executed"):
        return None
    return {pkns.strip(str(r["id"])): str(r.get("domain") or "") for r in got.get("rows", []) if r.get("id")}


def domains(*, owner: str | None = None, cfg=None, store=None, debug: bool = False) -> dict:
    res = _domain_rows(owner=owner, cfg=cfg, store=store, debug=debug)
    if not res.get("executed") or not owner:
        return res
    mirrors = _topic_description_mirrors_by_domain(owner, cfg, store)
    if not mirrors:
        return res
    per: dict[str, int] = {}
    for d in mirrors.values():
        per[d or "(none)"] = per.get(d or "(none)", 0) + 1
    rows = []
    for r in res.get("rows", []):
        n = min(per.get(r["domain"], 0), r["concepts"])
        rows.append({**r, "concepts": r["concepts"] - n, "total": r["total"] - n,
                     "topic_descriptions": n} if n else r)
    rows.sort(key=lambda r: (-r["total"], r["domain"]))
    return {**res, "rows": rows}


def near_nodes(store, needle: str, *, owner: str | None = None,
               limit: int = 3) -> list[dict]:
    probe = needle.split(":", 1)[1] if ":" in needle else needle
    if not probe.strip():
        return []
    try:
        rows = _node_fallback_search(store, probe, limit=max(1, limit), owner=owner,
                                     doc_intervals=True)
    except Exception:                                             # noqa: BLE001
        return []
    return [{"id": r.get("id"), "title": r.get("title") or "",
             "domain": r.get("domain") or ""} for r in rows[:limit]]
