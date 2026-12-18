from __future__ import annotations

import hashlib

from api import docstore
from engines import domain_hierarchy
from store import pkns
from store.querybase import DOC_MIRROR_PREFIX

ORIGIN = "vinc:topic-description"
MAX_CHARS = 32768


def read(store, *, owner: str, domain: str) -> dict:
    base = {"executed": False, "status": "query_failed"}
    try:
        drows = store.run(
            "MATCH (d:_DocMeta) WHERE d.owner_id=$owner AND d.origin=$origin "
            "RETURN d.doc_id AS doc_id, d.chunk_count AS chunk_count",
            {"owner": owner, "origin": ORIGIN})
        if drows is None:
            return {**base, "error": "topic_description_inconsistent"}
        if not drows:
            return {"executed": True, "status": "ok", "exists": False,
                    "text": "", "content_hash": ""}
        by_mirror = {DOC_MIRROR_PREFIX + str(r["doc_id"]): r for r in drows if r.get("doc_id")}
        crows = store.run(
            "MATCH (c:Concept) WHERE c.owner_id=$owner AND c.domain=$domain "
            "AND c.concept_id IN $ids RETURN c.concept_id AS id LIMIT 2",
            {"owner": owner, "domain": domain, "ids": pkns.keys(owner, sorted(by_mirror))})
        if crows is None or len(crows) > 1:
            return {**base, "error": "topic_description_inconsistent"}
        if not crows:
            return {"executed": True, "status": "ok", "exists": False,
                    "text": "", "content_hash": ""}
        row = by_mirror[crows[0]["id"]]
        got = docstore.get_doc(store, row["doc_id"], owner=owner)
        empty_verified = (row["chunk_count"] == 0 and got.get("chunks") == 0
                          and got.get("text") == "" and got.get("content_hash")
                          == hashlib.sha256(b"").hexdigest())
        if not got.get("executed") or not (got.get("verified") or empty_verified):
            return {**base, "error": "topic_description_unverified"}
        return {"executed": True, "status": "ok", "exists": True,
                "doc_id": got["doc_id"], "text": got["text"],
                "content_hash": got["content_hash"]}
    except Exception:
        return {**base, "error": "topic_description_read_failed"}


def put(store, *, owner: str, node: str, text: str, expected_content_hash: str) -> dict:
    from api import query

    base = {"executed": False, "kind": "topic-description"}
    domain = domain_hierarchy.parse_id(node) if isinstance(node, str) else None
    if not domain or not isinstance(owner, str) or not owner:
        return {**base, "status": "unavailable"}
    if not isinstance(text, str) or len(text) > MAX_CHARS \
            or not isinstance(expected_content_hash, str):
        return {**base, "status": "invalid_request"}
    try:
        exact = query.node(node, owner=owner, store=store)
        if not exact.get("executed"):
            return {**base, "status": "query_failed"}
        if not exact.get("found"):
            return {**base, "status": "unavailable"}
        current = read(store, owner=owner, domain=domain)
        if not current["executed"]:
            return {**base, "status": "query_failed"}
        if current["content_hash"] != expected_content_hash:
            return {**base, "status": "conflict"}
        if current["text"] == text:
            return {**current, "kind": "topic-description"}
    except Exception:
        return {**base, "status": "query_failed"}
    try:
        origin_id = docstore.doc_id_for_origin(owner, ORIGIN + ":" + domain)
        result = docstore.put_doc(
            store, owner=owner, text=text, doc_id=current.get("doc_id") or origin_id,
            title=None if current["exists"] else "Topic description: " + domain,
            origin=ORIGIN, topic=domain, link=False)
        if result.get("executed"):
            saved = read(store, owner=owner, domain=domain)
            if saved.get("executed") and saved.get("text") == text:
                return {**saved, "kind": "topic-description"}
    except Exception:
        pass
    return {**base, "status": "unconfirmed", "write_may_have_applied": True}
