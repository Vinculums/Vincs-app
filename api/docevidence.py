# -*- coding: utf-8 -*-
from __future__ import annotations

from typing import Any

from store import pkns
from store.backend import rel_type
from vinc_rag.retrieval import cursor_decode, cursor_encode, query_fingerprint


_EVIDENCE_MAX = 300


def _sentences(text: str) -> list[str]:
    import re as _re
    parts = _re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*|\n+", text or "")
    return [p.strip() for p in parts if p.strip()]


def backfill_evidence(store, *, owner: str, doc_id: str | None = None,
                      limit: int = 400, cursor: str | None = None) -> dict:
    out: dict[str, Any] = {"kind": "evidence.backfill", "executed": False,
                           "filled": 0, "scanned": 0, "has_more": False, "next_cursor": None}
    qh = query_fingerprint("evidence.backfill", owner, {"doc": doc_id or ""}, "")
    lim = max(1, int(limit))
    try:
        scope = ""
        params: dict[str, Any] = {"owner": owner}
        if doc_id:
            scope = (" AND EXISTS { MATCH (ch:Chunk)-[:MENTIONS]->(a) "
                     "WHERE ch.doc_id = $doc AND ch.owner_id = $owner } ")
            params["doc"] = pkns.key(owner, doc_id)
        if cursor:
            data = cursor_decode(cursor)
            after = data.get("after")
            if data.get("qh") != qh:
                raise ValueError("invalid_cursor: cursor was issued for a different owner or document")
            if not (isinstance(after, list) and len(after) == 3
                    and all(isinstance(x, str) for x in after)):
                raise ValueError("invalid_cursor: cursor has no edge position")
            scope += (" AND (a.concept_id > $a0 OR (a.concept_id = $a0 AND (b.concept_id > $b0 "
                      f"OR (b.concept_id = $b0 AND {rel_type(store, 'r')} > $r0)))) ")
            params.update(a0=pkns.key(owner, after[0]), b0=pkns.key(owner, after[1]),
                          r0=after[2])
        rows = store.run(
            "MATCH (a:Concept)-[r]->(b:Concept) "
            "WHERE a.owner_id = $owner AND b.owner_id = $owner "
            f"AND (r.evidence IS NULL OR r.evidence = ''){scope}"
            "RETURN a.concept_id AS aid, a.title AS at, "
            f"b.concept_id AS bid, b.title AS bt, {rel_type(store, 'r')} AS rel "
            f"ORDER BY aid, bid, rel LIMIT {lim + 1}", params) or []
    except Exception as exc:
        msg = str(exc) if str(exc).startswith("invalid_cursor") else f"{type(exc).__name__}: {exc}"
        out["error"] = out["note"] = msg
        return out
    rows, more = rows[:lim], len(rows) > lim
    out.update(executed=True, scanned=len(rows), has_more=more)
    if more:
        out["next_cursor"] = cursor_encode(
            {"v": 1, "qh": qh, "after": [rows[-1]["aid"], rows[-1]["bid"], rows[-1]["rel"]]})
    for row in rows:
        at, bt = (row.get("at") or "").strip(), (row.get("bt") or "").strip()
        if len(at) < 2 or len(bt) < 2 or at.lower() == bt.lower():
            continue
        ends = {"aid": pkns.key(owner, row["aid"]), "bid": pkns.key(owner, row["bid"])}
        try:
            chunks = store.run(
                "MATCH (ch:Chunk)-[:MENTIONS]->(a:Concept), (ch)-[:MENTIONS]->(b:Concept) "
                "WHERE a.concept_id = $aid AND b.concept_id = $bid "
                "AND (ch.owner_id = $owner OR ch.owner_id = '') "
                "RETURN ch.text AS text ORDER BY ch.chunk_id LIMIT 6",
                {**ends, "owner": owner}) or []
        except Exception:
            continue
        from engines.mentions_link import MAX_TITLE_TOKENS, tokens as _ml_tokens
        ta = set(_ml_tokens(at)[:MAX_TITLE_TOKENS])
        tb = set(_ml_tokens(bt)[:MAX_TITLE_TOKENS])
        relaxable = bool(ta) and bool(tb) and ta != tb
        found: tuple[str, float] | None = None
        for ch in chunks:
            for sent in _sentences(ch.get("text") or ""):
                low = sent.lower()
                ia, ib = low.find(at.lower()), low.find(bt.lower())
                if ia >= 0 and ib >= 0:
                    gap = abs(ia - ib)
                    conf = round(max(0.5, 0.9 - gap / 400.0), 3)
                    found = (" ".join(sent.split())[:_EVIDENCE_MAX], conf)
                    break
                if relaxable:
                    stoks = set(_ml_tokens(sent))
                    if ta <= stoks and tb <= stoks:
                        found = (" ".join(sent.split())[:_EVIDENCE_MAX], 0.4)
                        break
            if found:
                break
        if not found:
            continue
        try:
            store.run(
                f"MATCH (a:Concept)-[r:{row['rel']}]->(b:Concept) "
                "WHERE a.concept_id = $aid AND b.concept_id = $bid "
                "AND a.owner_id = $owner AND b.owner_id = $owner "
                "SET r.evidence = $ev, r.confidence = $cf",
                {**ends, "owner": owner, "ev": found[0], "cf": found[1]})
            out["filled"] += 1
        except Exception:
            continue
    return out
