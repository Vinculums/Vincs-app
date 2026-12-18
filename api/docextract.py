# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import sys
from typing import Any

from engines import domain_hierarchy
from engines.mentions_link import MAX_TITLE_TOKENS
from store import failure_codes as fc, identifiers as ididx, pkns
from store.querybase import mirror_id

from .node_schema import normalize_time


_SLUG_RE = re.compile(r"[^a-z0-9가-힣]+")


def _slug(s: str) -> str:
    return _SLUG_RE.sub("-", s.strip().lower()).strip("-")[:60]


_ATX_RE = re.compile(r"^(#{2,3})\s+(.+)$")
_UNDERLINE_RE = re.compile(r"^([=\-~^:'\"])\1{2,}$")
_FENCE_RE = re.compile(r"^(```|~~~)")
_LIST_RE = re.compile(r"^([-*+]\s|\d+[.)]\s)")
_MAX_HEADING_LEN = 120


def _headings(lines: list[str], *,
              atx: "re.Pattern[str]" = _ATX_RE) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    in_fence = False
    start = 0
    if lines and lines[0].strip() == "---":
        for j in range(1, len(lines)):
            if lines[j].strip() == "---":
                start = j + 1
                break
    for i in range(start, len(lines)):
        s = lines[i].strip()
        prev = lines[i - 1].strip() if i > start else ""
        if in_fence:
            if _FENCE_RE.match(s):
                in_fence = False
            continue
        if _FENCE_RE.match(s):
            if not (s[0] == "~" and _title_shaped(prev)):
                in_fence = True
                continue
        m = atx.match(s)
        if m:
            out.append((i, i + 1, m.group(2).strip().lstrip("*").strip()))
            continue
        if not _UNDERLINE_RE.match(s) or s[0] == "=" or not prev:
            continue
        if not _title_shaped(prev):
            continue
        out.append((i - 1, i + 1, prev.lstrip("*").strip()))
    return out


def _title_shaped(line: str) -> bool:
    return bool(line) and len(line) <= _MAX_HEADING_LEN and not line.startswith("#") \
        and "|" not in line and not _LIST_RE.match(line) \
        and not _UNDERLINE_RE.match(line) and not _FENCE_RE.match(line)


_HEAD_NUM_RE = re.compile(r"^\(?(?:\d+(?:\.\d+)+|\d+[.)]|[A-Za-z][.)])\s+")
_MD_LINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]|\[([^\]]+)\]\([^)]*\)")
_MD_EMPH_RE = re.compile(r"\*\*([^*]+)\*\*|`([^`]+)`|\*([^*]+)\*")
_MD_PREFIX_RE = re.compile(r"^[>\s]+")
_SENT_END_RE = re.compile(r"[.!?。？！][\"')\]]*$")
_ONE_LINER_MAX = 400


def _strip_md(s: str) -> str:
    s = _MD_LINK_RE.sub(lambda m: m.group(1) or m.group(2) or "", s)
    for _ in range(2):
        s = _MD_EMPH_RE.sub(lambda m: m.group(1) or m.group(2) or m.group(3) or "", s)
    return re.sub(r"\s+", " ", s).strip()


def _clean_heading(title: str) -> str:
    return _strip_md(_HEAD_NUM_RE.sub("", title.strip()))


_STRUCT_SLUGS = frozenset({
    "method", "methods", "provenance", "verdict", "overall-verdict", "summary",
    "overview", "introduction", "background", "conclusion", "results", "discussion",
    "notes", "caveats", "scope", "status", "references", "related-concepts",
    "appendix", "open-questions", "next-steps", "todo", "changelog", "history",
})
_CLAUSE_OPENERS = frozenset({
    "what", "how", "why", "when", "where", "whether", "if", "is", "are", "was",
    "were", "does", "do", "did", "can", "should", "it", "this", "that", "these",
})


def _concept_shaped(clean: str, slug: str) -> bool:
    words = clean.split()
    if not words or len(words) > MAX_TITLE_TOKENS:
        return False
    if slug in _STRUCT_SLUGS:
        return False
    return words[0].lower() not in _CLAUSE_OPENERS


def _one_liner(lines: list[str], body: int, stop: int) -> str:
    buf = ""
    for ln in lines[body:stop]:
        s = _MD_PREFIX_RE.sub("", ln).strip()
        if s.startswith("#"):
            break
        if not s:
            if buf:
                break
            continue
        if buf and (_LIST_RE.match(s) or "|" in s or _UNDERLINE_RE.match(s)
                    or _FENCE_RE.match(s)):
            break
        buf = f"{buf} {s}" if buf else s
        if len(buf) >= _ONE_LINER_MAX or _SENT_END_RE.search(buf):
            break
    return _strip_md(buf)[:_ONE_LINER_MAX]


def extract_concepts(text: str, *, max_candidates: int = 24) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    lines = text.splitlines()
    heads = _headings(lines)
    for k, (_, body, title) in enumerate(heads):
        clean = _clean_heading(title)
        slug = _slug(clean)
        if not slug or slug in seen:
            continue
        if not _concept_shaped(clean, slug):
            continue
        stop = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        one_liner = _one_liner(lines, body, stop)
        if not one_liner:
            continue
        seen.add(slug)
        out.append({"title": clean, "one_liner": one_liner, "slug": slug})
        if len(out) >= max_candidates:
            break
    return out


_FM_DOMAIN_RE = re.compile(r"^domain:\s*['\"]?([^'\"\s]+)['\"]?\s*$", re.M)


def _front_domain(text: str) -> str:
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    if end < 0:
        return ""
    m = _FM_DOMAIN_RE.search(text[:end])
    return m.group(1).strip() if m else ""


def _doc_topic(store, doc_id: str, *, owner: str) -> str:
    try:
        arow = store.run(
            "MATCH (c:Concept) WHERE c.concept_id = $id AND c.owner_id = $o "
            "AND c.domain IS NOT NULL AND c.domain <> '' RETURN c.domain AS domain",
            {"id": pkns.key(owner, mirror_id(doc_id)), "o": owner}) or []
        if arow:
            return (arow[0].get("domain") or "").strip()
    except Exception:
        pass
    try:
        from store.adapter_common import owner_predicate
        rows = store.run(
            "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
            f"WHERE ch.doc_id = $d AND {owner_predicate('c')} "
            f"AND {owner_predicate('ch')} "
            "AND c.domain IS NOT NULL AND c.domain <> '' "
            "RETURN c.domain AS domain, count(*) AS n",
            {"d": pkns.key(owner, doc_id), "o": owner}) or []
    except Exception:
        return ""
    best = sorted(((r.get("domain") or "", int(r.get("n") or 0)) for r in rows),
                  key=lambda kv: (-kv[1], kv[0]))
    return best[0][0] if best else ""


def extract_doc(store, doc_id: str, *, owner: str, apply: bool = False,
                candidates: list[dict] | None = None,
                approved_candidate_ids: list[str] | None = None) -> dict:
    from .docstore import (_link_domain, _meta, _node_stamp, _relink_mentions,
                           backfill_evidence, get_doc)
    base: dict[str, Any] = {"kind": "doc.extract", "executed": False, "doc_id": doc_id}
    meta = _meta(store, doc_id, owner=owner)
    if meta is None or meta.get("owner_id") != owner:
        base["error"] = "unknown doc_id"
        base[fc.KEY] = fc.DOCUMENT_NOT_FOUND
        return base
    got = get_doc(store, doc_id, owner=owner)
    if not got.get("executed"):
        base["error"] = got.get("error", "unreadable doc")
        return base
    text = got.get("text") or ""
    body_mode = approved_candidate_ids is not None or (
        isinstance(candidates, list) and any(isinstance(c, dict) and c.get("source") == "body"
                                            for c in candidates))
    if body_mode:
        return _extract_body_doc(store, doc_id, owner=owner, apply=apply,
                                 candidates=candidates, approved_ids=approved_candidate_ids)
    if candidates is None:
        cands = extract_concepts(text)
    else:
        cands = []
        for c in candidates:
            title = str(c.get("title") or "").strip()
            slug = _slug(title)
            if title and slug:
                cands.append({"title": title,
                              "one_liner": str(c.get("one_liner") or "")[:400],
                              "slug": slug})
    base.update(executed=True, candidates=cands)
    dom = _front_domain(text) or _doc_topic(store, doc_id, owner=owner)
    if not apply:
        base["domain"] = dom
        return base
    if not dom:
        base["executed"] = False
        base["error"] = (
            "no topic to inherit — the document has no front-matter `domain:` line "
            "and no derived topic yet. Give it one first (add `domain:` to its front "
            "matter, or mention a topic-carrying concept in the body and re-put), "
            "then apply again.")
        return base
    base["domain"] = dom
    ndom = domain_hierarchy.normalize(dom)
    created = matched = 0
    created_ids: list[str] = []
    ctime = normalize_time(meta.get("content_time"))
    for c in cands:
        cid = f"concept:{c['slug']}"
        key = pkns.compose(owner, cid, normalize=False) if owner else cid
        exists = store.run(
            "MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.owner_id AS o, "
            "n.content_time AS ct, n.domain AS dom, n.rev AS rev", {"id": key})
        if exists:
            if exists[0].get("o") not in (owner, "", None):
                continue
            matched += 1
            fill_ct = bool(ctime) and not (exists[0].get("ct") or "")
            fill_dom = not (exists[0].get("dom") or "")
            if fill_ct or fill_dom:
                st = _node_stamp(store, owner, int(exists[0].get("rev") or 0))
                sets = ["n.updated_at = $ua", "n.rev = $rev", "n.sync_seq = $seq"]
                prm = {"id": key, "ua": st["updated_at"],
                       "rev": st["rev"], "seq": st["sync_seq"]}
                if fill_ct:
                    sets.append("n.content_time = $ct"); prm["ct"] = ctime
                if fill_dom:
                    sets.append("n.domain = $dom"); prm["dom"] = ndom
                store.run("MATCH (n:Concept) WHERE n.concept_id = $id SET "
                          + ", ".join(sets), prm)
                if fill_dom:
                    _link_domain(store, key, ndom)
            continue
        st = _node_stamp(store, owner)
        store.run(
            "MERGE (n:Concept {concept_id: $id}) SET n.title = $t, n.one_liner = $ol, "
            "n.owner_id = $owner, n.status = 'proposed', n.domain = $dom, "
            "n.stem = $slug, n.source_file = $origin, n.created = $now, "
            "n.content_time = $ct, n.updated_at = $ua, n.rev = $rev, n.sync_seq = $seq",
            {"id": key, "t": c["title"], "ol": c["one_liner"], "owner": owner,
             "dom": ndom, "slug": c["slug"], "origin": meta.get("origin") or "",
             "now": st["updated_at"], "ct": ctime,
             "ua": st["updated_at"], "rev": st["rev"], "seq": st["sync_seq"]})
        _link_domain(store, key, ndom)
        ididx.sync_node_identifiers(store, owner, "concept", cid,
                                    title=c["title"], one_liner=c["one_liner"])
        created += 1
        created_ids.append(cid)
    linked = _relink_mentions(store, doc_id, owner=owner,
                              origin=meta.get("origin") or "")
    _link_earlier(store, doc_id, owner=owner, ids=created_ids)
    ev = backfill_evidence(store, owner=owner, doc_id=doc_id)
    base.update(applied={"created": created, "matched": matched, "created_ids": created_ids},
                mentions=linked, evidence=ev)
    return base


def _link_earlier(store, doc_id: str, *, owner: str, ids: list[str]) -> None:
    if not ids:
        return
    try:
        from engines.mentions_link import link_titles
        link_titles(store, owner=owner, ids=ids, skip_doc=doc_id)
    except Exception as exc:
        print(f"[docextract] earlier mentions not linked ({doc_id}): {exc}", file=sys.stderr)


def _extract_body_doc(store, doc_id: str, *, owner: str, apply: bool,
                      candidates, approved_ids) -> dict:
    from engines.body_candidates import prepare_candidates
    from engines.mentions_link import merge_body_links
    from store.embedded_backend import DDL_GUARD, EmbeddedBackend
    from store.embedded_schema import body_mentions_ready
    from .docstore import _node_stamp, get_doc

    base = {"kind": "doc.extract", "executed": False, "doc_id": doc_id,
            "source": "body", "model_quality": "not_run"}
    if apply and not isinstance(store, EmbeddedBackend):
        return {**base, "error": "body apply requires the embedded writer"}
    with DDL_GUARD.exclusive():
        if apply and not body_mentions_ready(store):
            return {**base, "error": "body mentions schema is not enabled"}
        transaction = False
        try:
            from .operation_receipts import in_transaction
            if apply and not in_transaction.get():
                store.run("BEGIN TRANSACTION")
                transaction = True
            got = get_doc(store, doc_id, owner=owner)
            if not got.get("executed") or not got.get("verified"):
                raise ValueError("body candidates require a verified canonical document")
            prepared = prepare_candidates(got["text"], doc_id, candidates)
            for c in prepared:
                c["slug"] = _slug(c["title"])
                if not c["slug"]:
                    raise ValueError("body candidate title has no concept slug")
            dom = _front_domain(got["text"]) or _doc_topic(store, doc_id, owner=owner)
            base.update(candidates=prepared, domain=dom, source_hash=got["content_hash"])
            if not apply:
                base["executed"] = True
                return base
            if (not isinstance(approved_ids, list) or not approved_ids
                    or any(not isinstance(i, str) for i in approved_ids)
                    or len(set(approved_ids)) != len(approved_ids)):
                raise ValueError("body apply requires explicit selected candidate ids")
            known = {c["candidate_id"]: c for c in prepared}
            if any(i not in known for i in approved_ids):
                raise ValueError("approved candidate id is not in the source-verified candidates")
            chosen = [dict(known[i]) for i in approved_ids]
            if not dom:
                raise ValueError("no topic to inherit: give the document a topic first")
            ndom = domain_hierarchy.normalize(dom)
            created = matched = 0
            created_ids: list[str] = []
            for c in chosen:
                cid = f"concept:{c['slug']}"
                key = pkns.key(owner, cid)
                existing = store.run("MATCH (n:Concept) WHERE n.concept_id=$id "
                                     "RETURN n.owner_id AS owner", {"id": key}) or []
                if existing:
                    if existing[0].get("owner") != owner:
                        raise ValueError("body candidate concept is unavailable")
                    matched += 1
                else:
                    stamp = _node_stamp(store, owner)
                    store.run(
                        "CREATE (n:Concept {concept_id:$id, title:$title, one_liner:$ol, "
                        "owner_id:$owner, status:'proposed', domain:$domain, stem:$slug, "
                        "source_file:$origin, created:$created, updated_at:$updated, "
                        "rev:$rev, sync_seq:$seq, content_time:$ct})",
                        {"id": key, "title": c["title"], "ol": c["one_liner"], "owner": owner,
                         "domain": ndom, "slug": c["slug"], "origin": got["origin"],
                         "created": stamp["updated_at"], "updated": stamp["updated_at"],
                         "rev": stamp["rev"], "seq": stamp["sync_seq"],
                         "ct": normalize_time(got.get("content_time"))})
                    domain_hierarchy.link_node(store, "Concept", key, ndom)
                    ididx.sync_node_identifiers(store, owner, "concept", cid,
                                                title=c["title"], one_liner=c["one_liner"])
                    created += 1
                    created_ids.append(cid)
                c["concept_id"] = cid
                c["approved"] = True
            chunks = store.run("MATCH (ch:Chunk) WHERE ch.doc_id=$doc AND ch.owner_id=$owner "
                               "RETURN ch.chunk_id AS chunk_id, ch.char_start AS char_start, "
                               "ch.char_end AS char_end",
                               {"doc": pkns.key(owner, doc_id), "owner": owner}) or []
            linked = merge_body_links(store, owner=owner, doc_id=doc_id, chunks=chunks,
                                      candidates=chosen)
            if not linked:
                raise ValueError("body candidates have no owner-scoped source chunks")
            if transaction:
                store.run("COMMIT")
            transaction = False
            base.update(executed=True,
                        applied={"created": created, "matched": matched,
                                 "created_ids": created_ids},
                        approved_candidate_ids=approved_ids, mentions=linked)
            return base
        except Exception as exc:
            if transaction:
                try:
                    store.run("ROLLBACK")
                except Exception:
                    pass
            base["error"] = str(exc) if isinstance(exc, ValueError) else "body candidate apply failed"
            return base
