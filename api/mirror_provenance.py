from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256

from engines.mentions_link import MENTIONS_RULE, compute_links
from store import pkns
from store.envflag import truthy_strict
from store.querybase import DOC_MIRROR_PREFIX, doc_id_of

MAX_MIRRORS = 32
MAX_CHUNKS = 256


def graph_with_mirror_review(*, review_mirror=False, **kwargs):
    from api import query
    if isinstance(review_mirror, str):
        review_mirror = truthy_strict(review_mirror)
    if type(review_mirror) is not bool:
        raise ValueError("review_mirror must be a boolean")
    seed = kwargs.get("seed") or ""
    if review_mirror and (not isinstance(seed, str) or not seed.startswith(DOC_MIRROR_PREFIX)
                          or not doc_id_of(seed) or pkns.SEP in seed):
        raise ValueError("review_mirror requires one exact logical concept:doc.<doc_id> seed")
    if review_mirror and (kwargs.get("store") is None or not kwargs.get("owner")):
        raise ValueError("mirror review requires an existing reader and explicit owner")
    out = query.graph(**kwargs)
    if review_mirror and out.get("executed") and out.get("found"):
        review = review_mirrors(kwargs["store"], owner=kwargs["owner"],
                                isolated_mirror_ids=[seed])
        review["selection"] = "one explicitly selected document mirror"
        node = next((n for n in out.get("nodes", []) if n.get("id") == seed), {})
        review["selected_semantic_degree"] = node.get("degree")
        if node.get("degree") != 0:
            for finding in review["findings"]:
                if finding["classification"] == "normal_isolation":
                    finding["classification"] = "normal_source_provenance"
                    finding["reason"] = "verified source; no missing current-rule MENTIONS"
        out["mirror_review"] = review
    return out


def review_mirrors(store, *, owner: str, isolated_mirror_ids: list[str],
                   max_chunks: int = MAX_CHUNKS) -> dict:
    if not owner or not isinstance(owner, str):
        raise ValueError("explicit owner required")
    if not 1 <= max_chunks <= MAX_CHUNKS:
        raise ValueError("max_chunks must be between 1 and 256")
    if not 1 <= len(isolated_mirror_ids) <= MAX_MIRRORS:
        raise ValueError("select between 1 and 32 mirrors")
    if len(set(isolated_mirror_ids)) != len(isolated_mirror_ids):
        raise ValueError("duplicate mirror IDs")
    for mid in isolated_mirror_ids:
        if not isinstance(mid, str) or not mid.startswith(DOC_MIRROR_PREFIX) or pkns.SEP in mid:
            raise ValueError("logical concept:doc.<doc_id> IDs required")
        if not doc_id_of(mid):
            raise ValueError("empty source document ID")
    findings = [_review_one(store, owner, mid, max_chunks) for mid in isolated_mirror_ids]
    return {"kind": "mirror.provenance.review", "read_only": True,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "rule": MENTIONS_RULE, "selection": "caller-selected isolated mirrors",
            "semantic_connectivity": "not measured; no census or component inference",
            "extraction_span_evidence": "unavailable in current MENTIONS schema",
            "repair_authorized": False, "findings": findings}


def _review_one(store, owner, mid, cap):
    params = {"id": pkns.key(owner, mid), "owner": owner}
    mirror_query = ("MATCH (n:Concept) WHERE n.concept_id = $id AND n.owner_id = $owner "
                    "RETURN n.concept_id AS concept_id, n.title AS title, "
                    "n.stem AS stem, n.source_file AS source_file")
    mirrors = store.run(mirror_query, params) or []
    base = {"mirror_id": mid, "doc_id": doc_id_of(mid),
            "classification": "incomplete_or_unverified_evidence"}
    if not mirrors:
        return dict(base, reason="mirror unavailable in owner scope")
    doc_params = {"doc": pkns.key(owner, base["doc_id"]), "owner": owner}
    meta_query = ("MATCH (d:_DocMeta) WHERE d.doc_id = $doc AND d.owner_id = $owner "
                  "RETURN d.content_hash AS content_hash, d.chunk_count AS chunk_count, "
                  "d.updated_at AS updated_at")
    metas = store.run(meta_query, doc_params) or []
    if not metas:
        return dict(base, classification="missing_source_document",
                    reason="source document unavailable in owner scope; no cross-owner existence inference")
    meta = metas[0]
    base["source"] = dict(meta)
    chunks = store.run(
        "MATCH (c:Chunk) WHERE c.doc_id = $doc AND c.owner_id = $owner "
        "RETURN c.chunk_id AS chunk_id, c.chunk_index AS idx, c.char_start AS cs, "
        "c.char_end AS ce, c.text AS text, c.source_file AS source_file "
        "ORDER BY c.chunk_index LIMIT " + str(cap + 1), doc_params) or []
    base["observed_chunks"] = len(chunks)
    if len(chunks) > cap:
        return dict(base, reason="chunk bound exceeded; no partial-body conclusion")
    if meta["chunk_count"] is None or int(meta["chunk_count"]) != len(chunks):
        return dict(base, reason="chunk count mismatch or in-progress write")
    end, contiguous = 0, bool(chunks)
    for i, chunk in enumerate(chunks):
        start, stop = chunk.get("cs"), chunk.get("ce")
        if (chunk.get("idx") != i or start != end or stop is None
                or stop < (start if start is not None else 0)
                or start is None or stop - start != len(chunk.get("text") or "")):
            contiguous = False
        end = stop
    digest = sha256("".join(c.get("text") or "" for c in chunks).encode("utf-8")).hexdigest()
    base["observed_content_hash"] = digest
    if not contiguous or digest != meta.get("content_hash"):
        return dict(base, reason="body offsets or canonical SHA256 unverified")
    expected = compute_links(chunks, mirrors)
    actual = store.run(
        "MATCH (c:Chunk)-[r:MENTIONS]->(n:Concept) WHERE c.doc_id = $doc "
        "AND c.owner_id = $owner AND n.owner_id = $owner AND n.concept_id = $id "
        "RETURN c.chunk_id AS chunk_id, r.method AS method LIMIT " + str(cap + 1),
        {**doc_params, **params}) or []
    if ((store.run(meta_query, doc_params) or []) != metas
            or (store.run(mirror_query, params) or []) != mirrors):
        return dict(base, reason="source or mirror changed during review")
    if len(actual) > cap:
        return dict(base, reason="MENTIONS bound exceeded")
    actual_pairs = {(pkns.strip(r["chunk_id"]), r.get("method")) for r in actual}
    expected_pairs = {(pkns.strip(r["chunk_id"]), r["method"]) for r in expected}
    missing = [{"chunk_id": pkns.strip(r["chunk_id"]), "expected_method": r["method"]}
               for r in expected if (pkns.strip(r["chunk_id"]), r["method"]) not in actual_pairs]
    base.update(body_verified=True, expected_mentions=len(expected),
                observed_mentions=len(actual), missing_expected_mentions=missing)
    if missing:
        return dict(base, classification="missing_expected_mentions",
                    reason="current-rule pair/method mismatch; review evidence before repair")
    if actual_pairs - expected_pairs:
        return dict(base, reason="unexpected or stale MENTIONS needs source review; no deletion inferred")
    return dict(base, classification="normal_isolation",
                reason="verified source; no missing current-rule MENTIONS; semantic isolation alone is legitimate")
