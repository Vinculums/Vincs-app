from __future__ import annotations

from typing import Any

from store import pkns
from store.querybase import DOC_MIRROR_PREFIX, mirror_id

WIKI_DOMAIN = "commons/wiki"
PAGE_ORIGIN = "community-page:"
NODE_LABELS = (("concept", "Concept", "concept_id"), ("record", "Record", "record_id"),
               ("decision", "Decision", "decision_id"), ("episode", "Episode", "episode_id"))
VEC_TABLES = ("ChunkVec", "NodeVec")


def is_wiki_domain(domain) -> bool:
    d = str(domain or "")
    return d == WIKI_DOMAIN or d.startswith(WIKI_DOMAIN + "/")


def _wiki_nodes(store, owner: str) -> list[str]:
    out: list[str] = []
    for _prefix, label, pk in NODE_LABELS:
        rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN n.{pk} AS id, n.domain AS d",
                         {"o": owner}) or []
        out.extend(pkns.strip(r["id"]) for r in rows if r.get("id") and is_wiki_domain(r.get("d")))
    return sorted(set(out))


def plan(store, owner: str) -> dict[str, Any]:
    if not owner:
        raise ValueError("community purge needs an explicit owner")
    nodes = _wiki_nodes(store, owner)
    wiki_mirrors = {n for n in nodes if n.startswith(DOC_MIRROR_PREFIX)}
    rows = store.run("MATCH (d:_DocMeta) WHERE d.owner_id = $o RETURN d.doc_id AS id, d.origin AS origin",
                     {"o": owner}) or []
    docs = sorted({pkns.strip(r["id"]) for r in rows if r.get("id") and (
        str(r.get("origin") or "").startswith(PAGE_ORIGIN)
        or mirror_id(pkns.strip(r["id"])) in wiki_mirrors)})
    return {"owner": owner, "docs": docs, "nodes": nodes}


def residue(store, owner: str, docs: list[str], nodes: list[str]) -> dict[str, int]:
    dkeys = [pkns.key(owner, d) for d in docs]
    nkeys = [pkns.key(owner, n) for n in nodes]
    p = {"o": owner, "d": dkeys}

    def count(q, params):
        got = store.run(q, params) or []
        return int(got[0].get("c") or 0) if got else 0
    out = {
        "docs": count("MATCH (d:_DocMeta) WHERE d.owner_id = $o AND d.doc_id IN $d RETURN count(d) AS c", p),
        "chunks": count("MATCH (c:Chunk) WHERE c.owner_id = $o AND c.doc_id IN $d RETURN count(c) AS c", p),
        "chunk_vecs": count("MATCH (v:ChunkVec) WHERE v.owner_id = $o AND v.doc_id IN $d "
                            "RETURN count(v) AS c", p),
        "node_vecs": count("MATCH (v:NodeVec) WHERE v.owner_id = $o AND v.node_id IN $n RETURN count(v) AS c",
                           {"o": owner, "n": list(nodes)}),
        "nodes": 0,
    }
    for _prefix, label, pk in NODE_LABELS:
        out["nodes"] += count(f"MATCH (n:{label}) WHERE n.owner_id = $o AND n.{pk} IN $n RETURN count(n) AS c",
                              {"o": owner, "n": nkeys})
    out["wiki_nodes_left"] = len(_wiki_nodes(store, owner))
    return out


def _sweep(store, owner: str, docs: list[str], nodes: list[str]) -> None:
    from store.embedded_backend import vector_write_owners
    dkeys = [pkns.key(owner, d) for d in docs]
    with vector_write_owners([owner]):
        if dkeys:
            store.run("MATCH (v:ChunkVec) WHERE v.owner_id = $o AND v.doc_id IN $d DETACH DELETE v",
                      {"o": owner, "d": dkeys})
            store.run("MATCH (c:Chunk) WHERE c.owner_id = $o AND c.doc_id IN $d DETACH DELETE c",
                      {"o": owner, "d": dkeys})
        if nodes:
            store.run("MATCH (v:NodeVec) WHERE v.owner_id = $o AND v.node_id IN $n DELETE v",
                      {"o": owner, "n": list(nodes)})


def invalidate_vectors(store, owner: str) -> None:
    from store.embedded_backend import _bump_matrix_generation
    _bump_matrix_generation(VEC_TABLES, frozenset({owner}))
    cache = getattr(store, "_vec_cache", None)
    if cache is not None:
        for table in VEC_TABLES:
            cache.invalidate(table, owner, all_owners=False)


def purge(store, owner: str, *, apply: bool = False) -> dict[str, Any]:
    from . import docstore, graph_edit
    p = plan(store, owner)
    docs, nodes = p["docs"], p["nodes"]
    out: dict[str, Any] = {"kind": "community.wiki_purge", "owner": owner, "dry_run": not apply,
                           "planned": {"docs": len(docs), "nodes": len(nodes)},
                           "sample": {"docs": docs[:5], "nodes": nodes[:5]}}
    if not apply:
        out["residue"] = residue(store, owner, docs, nodes)
        return out
    failures: list[dict] = []
    deleted = {"docs": 0, "chunks": 0, "nodes": 0}
    for d in docs:
        got = docstore.delete_doc(store, d, owner=owner)
        if got.get("error"):
            failures.append({"doc": d, "error": got["error"]})
        elif got.get("deleted_meta"):
            deleted["docs"] += 1
            deleted["chunks"] += int(got.get("deleted_chunks") or 0)
    for n in nodes:
        got = graph_edit.delete_node(n, owner=owner, store=store)
        if got.get("error"):
            failures.append({"node": n, "error": got["error"]})
        elif got.get("found"):
            deleted["nodes"] += 1
    _sweep(store, owner, docs, nodes)
    invalidate_vectors(store, owner)
    out["deleted"] = deleted
    out["failures"] = failures[:50]
    out["failure_count"] = len(failures)
    out["residue"] = residue(store, owner, docs, nodes)
    out["clean"] = not failures and not any(out["residue"].values())
    return out
