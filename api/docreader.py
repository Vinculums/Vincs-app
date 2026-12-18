# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from typing import Any

from engines.mentions_link import LINK_TARGETS, MAX_TITLE_TOKENS, tokens
from store import pkns
from store.chunking import _HEADING_RE

from .docextract import _headings


_HL_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]+")


def highlight_ranges(text: str, terms: set[str], *, max_ranges: int = 60) -> list[dict]:
    if not terms:
        return []
    out: list[dict] = []
    for m in _HL_TOKEN_RE.finditer(text or ""):
        if m.group(0).lower() in terms:
            out.append({"char_start": m.start(), "char_end": m.end()})
            if len(out) >= max_ranges:
                break
    return out


def _editor_offsets(text: str, offsets) -> dict[int, int]:
    n = len(text)
    want = sorted({int(i) for i in offsets})
    if "\r\n" not in text and len(text.encode("utf-16-le", "surrogatepass")) == 2 * n:
        return {i: max(0, min(i, n)) for i in want}
    out: dict[int, int] = {}
    prev = acc = 0
    for i in want:
        j = max(0, min(i, n))
        acc += (len(text[prev:j].encode("utf-16-le", "surrogatepass")) // 2
                - text.count("\r\n", prev, j + 1))
        out[i], prev = acc, j
    return out


def _concept_terms(title: str, stem: str) -> set[str]:
    terms = set(tokens(title)[:MAX_TITLE_TOKENS])
    s = (stem or "").lower().strip()
    if len(s) >= 2:
        terms.add(s)
    return terms


def doc_highlights(store, doc_id: str, concept_id: str, *,
                   owner: str | None = None) -> dict:
    from .docstore import get_doc
    base: dict[str, Any] = {"kind": "doc.highlights", "executed": False,
                            "doc_id": doc_id, "concept_id": concept_id, "ranges": []}
    got = get_doc(store, doc_id, owner=owner)
    if not got.get("executed"):
        base["error"] = got.get("error", "unreadable doc")
        return base
    where_owner = " AND c.owner_id = $owner" if owner else ""
    rows = store.run(
        f"MATCH (c:Concept) WHERE c.concept_id = $id{where_owner} "
        "RETURN c.title AS title, c.stem AS stem",
        {"id": pkns.key(owner, concept_id),
         **({"owner": owner} if owner else {})})
    if not rows:
        base["error"] = f"unknown concept: {concept_id}"
        return base
    terms = _concept_terms(rows[0].get("title") or "", rows[0].get("stem") or "")
    text = got.get("text") or ""
    hl = highlight_ranges(text, terms)
    at = _editor_offsets(text, [v for r in hl for v in r.values()])
    base.update(executed=True, method="tokens", terms=sorted(terms),
                ranges=[{k: at[v] for k, v in r.items()} for r in hl])
    return base


def _heading_level(line: str) -> int:
    m = _HEADING_RE.match(line.strip())
    return min(len(m.group(1)), 6) if m else 2


def doc_sections(text: str) -> list[dict]:
    lines = text.split("\n")
    starts: list[int] = []
    at = 0
    for ln in lines:
        starts.append(at)
        at += len(ln) + 1
    return [{"title": title, "level": _heading_level(lines[idx]),
             "char_start": starts[idx]}
            for idx, _body, title in _headings(lines, atx=_HEADING_RE) if title]


def doc_context(store, doc_id: str, *, owner: str | None = None) -> dict:
    from .docstore import get_doc
    base: dict[str, Any] = {"kind": "doc.context", "executed": False, "doc_id": doc_id,
                            "concepts": [], "sections": [], "chunks": []}
    got = get_doc(store, doc_id, owner=owner)
    if not got.get("executed"):
        base["error"] = got.get("error", "unreadable doc")
        return base
    text = got.get("text") or ""
    secs = doc_sections(text)
    at = _editor_offsets(text, [s["char_start"] for s in secs])
    base["sections"] = [{**s, "char_start": at[s["char_start"]]} for s in secs]
    eff_owner = owner or got.get("owner") or None
    dkey = pkns.key(eff_owner, doc_id)
    try:
        cwhere = "c.doc_id = $d" + (" AND c.owner_id = $o" if eff_owner else "")
        cparams: dict[str, Any] = {"d": dkey, **({"o": eff_owner} if eff_owner else {})}
        rows = store.run(
            f"MATCH (c:Chunk) WHERE {cwhere} "
            "RETURN c.chunk_index AS i, c.char_start AS s ORDER BY c.chunk_index",
            cparams) or []
        live = [(int(r.get("i") or 0), int(r.get("s") or 0)) for r in rows
                if int(r.get("s") or 0) >= 0]
        at = _editor_offsets(text, [s for _, s in live])
        base["chunks"] = [{"index": i, "char_start": at[s]} for i, s in live]
    except Exception:
        pass
    tally: dict[str, dict] = {}
    for label, pk, _ in LINK_TARGETS:
        where = "WHERE ch.doc_id = $d"
        params: dict[str, Any] = {"d": dkey}
        if eff_owner:
            where += " AND c.owner_id = $o AND ch.owner_id = $o"
            params["o"] = eff_owner
        try:
            rows = store.run(
                f"MATCH (ch:Chunk)-[:MENTIONS]->(c:{label}) {where} "
                f"RETURN c.{pk} AS id, c.title AS title, c.domain AS domain, count(*) AS n",
                params) or []
        except Exception:
            rows = []
        for r in rows:
            cid = r.get("id") or ""
            if not cid:
                continue
            e = tally.setdefault(cid, {"id": cid, "title": r.get("title") or "",
                                       "domain": (r.get("domain") or "").strip(), "count": 0})
            e["count"] += int(r.get("n") or 0)
    base["concepts"] = sorted(tally.values(), key=lambda c: (-c["count"], c["title"], c["id"]))
    base["executed"] = True
    return base
