#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import re
import sys
import threading
from collections import OrderedDict
from pathlib import Path

if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store import pkns  # noqa: E402  (PK 네임스페이싱)
from store.backend import open_store  # noqa: E402
from store.config import load_config  # noqa: E402

_TOKEN_RE = re.compile(r"[0-9a-z가-힣]+")
MAX_TITLE_TOKENS = 6
_MAX_TITLE_TOKENS = MAX_TITLE_TOKENS
_TITLE_WINDOW = 12
MENTIONS_RULE = "4:lossy-title-phrase"
_RULE_KEY = "mentions_rule"
_MERGE_BATCH = 500

_SEP_RE = re.compile(r"[\s\-\u2010-\u2015\u2212]+")
_SEP_PAT = r"[\s\-\u2010-\u2015\u2212]+"
_EDGE_PUNCT = ",;:!?.()[]{}\"'\u201c\u201d\u2018\u2019\u00ab\u00bb"
_WORD_CHAR_RE = re.compile(r"[0-9a-z가-힣]")
_CLEAN_RE = re.compile(r"[0-9a-z가-힣]{2,}")
_MIN_PHRASE = 2
_PHRASE_MAX_TOKENS = 2
_QUOTE_FOLD = str.maketrans({"\u2019": "'", "\u2018": "'"})


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 2]


_tokens = tokens


def _title_phrase(title: str) -> tuple[bool, re.Pattern | None]:
    low = (title or "").lower().translate(_QUOTE_FOLD)
    pieces = [p.strip(_EDGE_PUNCT) for p in _SEP_RE.split(low)]
    pieces = [p for p in pieces if p]
    lossy = any(_WORD_CHAR_RE.search(p) and not _CLEAN_RE.fullmatch(p) for p in pieces)
    if not lossy or len(tokens(low)) > _PHRASE_MAX_TOKENS:
        return False, None
    if sum(len(p) for p in pieces) < _MIN_PHRASE:
        return True, None
    body = _SEP_PAT.join(re.escape(p) for p in pieces)
    return True, re.compile(r"(?<![0-9a-z가-힣])" + body + r"(?![0-9a-z])")


def _basename(path: str) -> str:
    return Path((path or "").replace("\\", "/")).name


def _within_window(positions: dict[str, list[int]], toks: set[str],
                   window: int = _TITLE_WINDOW) -> bool:
    if len(toks) <= 1:
        return True
    seq = sorted((p, t) for t in toks for p in positions.get(t, ()))
    need = len(toks)
    seen: dict[str, int] = {}
    left = 0
    for right_pos, right_tok in seq:
        seen[right_tok] = seen.get(right_tok, 0) + 1
        while len(seen) == need:
            left_pos, left_tok = seq[left]
            if right_pos - left_pos < window:
                return True
            seen[left_tok] -= 1
            if not seen[left_tok]:
                del seen[left_tok]
            left += 1
    return False


TOKEN_CACHE_MAX = 50_000


def _token_rule() -> tuple[str, str, int]:
    return (MENTIONS_RULE, _TOKEN_RE.pattern, _TITLE_WINDOW)


class _ChunkTokens:
    __slots__ = ("text", "positions", "tokset", "_low")

    def __init__(self, text: str):
        self.text = text
        positions: dict[str, list[int]] = {}
        for i, tok in enumerate(tokens(text)):
            positions.setdefault(tok, []).append(i)
        self.positions = positions
        self.tokset = frozenset(positions)
        self._low: str | None = None

    def low(self) -> str:
        if self._low is None:
            self._low = self.text.lower().translate(_QUOTE_FOLD)
        return self._low


class TokenCache:
    def __init__(self, limit: int = TOKEN_CACHE_MAX):
        self.limit = max(0, int(limit))
        self.rule = _token_rule()
        self._rows: OrderedDict[str, _ChunkTokens] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def __len__(self) -> int:
        return len(self._rows)

    def __contains__(self, chunk_id: str) -> bool:
        return chunk_id in self._rows

    def get(self, chunk_id: str, text: str) -> _ChunkTokens:
        rule = _token_rule()
        with self._lock:
            if self.rule != rule:
                self._rows.clear()
                self.rule = rule
            got = self._rows.get(chunk_id)
            if got is not None and got.text == text:
                self._rows.move_to_end(chunk_id)
                self.hits += 1
                return got
            self.misses += 1
        got = _ChunkTokens(text)
        if self.limit:
            with self._lock:
                if self.rule == rule:
                    self._rows[chunk_id] = got
                    self._rows.move_to_end(chunk_id)
                    while len(self._rows) > self.limit:
                        self._rows.popitem(last=False)
        return got

    def forget(self, chunk_ids) -> int:
        n = 0
        with self._lock:
            for cid in chunk_ids:
                if self._rows.pop(cid, None) is not None:
                    n += 1
        return n

    def forget_doc(self, doc_id: str) -> int:
        prefix = f"{doc_id}#"
        with self._lock:
            ids = [cid for cid in self._rows if cid.startswith(prefix)]
        return self.forget(ids)

    def clear(self) -> None:
        with self._lock:
            self._rows.clear()


TOKEN_CACHE = TokenCache()


def compute_links(chunks: list[dict], concepts: list[dict],
                  cache: TokenCache | None = TOKEN_CACHE) -> list[dict]:
    prepped = []
    for c in concepts:
        cid = c.get("concept_id")
        if not cid:
            continue
        title_toks = tokens(c.get("title") or "")[:MAX_TITLE_TOKENS]
        guarded, phrase = _title_phrase(c.get("title") or "")
        prepped.append({
            "id": cid,
            "base": _basename(c.get("source_file") or ""),
            "title_toks": set(title_toks),
            "has_title": phrase is not None if guarded else bool(title_toks),
            "phrase": phrase,
            "stem": (c.get("stem") or "").lower().strip(),
        })
    out: list[dict] = []
    if not prepped:
        return out
    for ch in chunks:
        chid = ch.get("chunk_id")
        if not chid:
            continue
        ch_base = _basename(ch.get("source_file") or "")
        text = ch.get("text") or ""
        toks = cache.get(chid, text) if cache is not None else _ChunkTokens(text)
        positions = toks.positions
        ch_tokset = toks.tokset
        for c in prepped:
            method = None
            if (c["has_title"] and c["title_toks"] <= ch_tokset
                    and _within_window(positions, c["title_toks"])
                    and (c["phrase"] is None or c["phrase"].search(toks.low()))):
                method = "title"
            elif ch_base and c["base"] and ch_base == c["base"]:
                method = "source"
            elif c["stem"] and len(c["stem"]) >= 2 and c["stem"] in ch_tokset:
                method = "stem"
            if method:
                out.append({"chunk_id": chid, "concept_id": c["id"], "method": method})
    out.sort(key=lambda r: (r["chunk_id"], r["concept_id"]))
    return out


def _fetch_chunks(store, owner: str | None = None) -> list[dict]:
    where = "WHERE c.owner_id = $o " if owner else ""
    rows = store.run("MATCH (c:Chunk) " + where + "RETURN c.chunk_id AS chunk_id, "
                     "c.source_file AS source_file, c.text AS text",
                     {"o": owner} if owner else None)
    return rows or []


def backfill_chunk_owners(store) -> dict:
    try:
        store.run("MATCH (c:Chunk), (d:_DocMeta) WHERE c.owner_id = '' "
                  "AND d.doc_id = c.doc_id AND d.owner_id <> '' "
                  "SET c.owner_id = d.owner_id")
        rows = store.run("MATCH (c:Chunk) WHERE c.owner_id = '' RETURN count(c) AS n") or []
    except Exception:
        return {"filled": 0, "remaining": -1}
    return {"filled": 0, "remaining": int((rows[0].get("n") if rows else 0) or 0)}


def _chunk_owners(store) -> list[str]:
    rows = store.run("MATCH (c:Chunk) RETURN DISTINCT c.owner_id AS o") or []
    return sorted({(r.get("o") or "") for r in rows})


LINK_TARGETS: tuple[tuple[str, str, bool], ...] = (
    ("Concept", "concept_id", True),
    ("Decision", "decision_id", False),
)
_LINK_TARGETS = LINK_TARGETS


def fetch_concepts(store, owner: str | None) -> list[dict]:
    where = "WHERE c.owner_id = $owner " if owner else ""
    params = {"owner": owner} if owner else None
    rows: list[dict] = []
    for label, pk, has_stem in LINK_TARGETS:
        proj = f"c.{pk} AS concept_id, c.title AS title, "
        proj += ("c.stem AS stem, c.source_file AS source_file"
                 if has_stem else "'' AS stem, '' AS source_file")
        got = store.run(f"MATCH (c:{label}) " + where + "RETURN " + proj, params)
        for r in got or []:
            rows.append({**r, "label": label})
    return rows


_fetch_concepts = fetch_concepts


def merge_links(store, links: list[dict], concepts: list[dict],
                owner: str | None = None) -> int:
    label_of = {c["concept_id"]: (c.get("label") or "Concept") for c in concepts}
    pk_of = {lbl: pk for lbl, pk, _ in LINK_TARGETS}
    groups: dict[tuple[str, str], list[dict]] = {}
    for lk in links:
        lbl = label_of.get(lk["concept_id"], "Concept")
        groups.setdefault((lbl, lk["method"]), []).append(
            {"c": pkns.key(owner, lk["chunk_id"]), "k": pkns.key(owner, lk["concept_id"])})
    n = 0
    from store.embedded_schema import body_mentions_ready
    body_schema = body_mentions_ready(store)
    method_set = ("CASE WHEN m.method = 'body' THEN m.method ELSE $method END"
                  if body_schema else "$method")
    for (lbl, method), rows in sorted(groups.items()):
        for at in range(0, len(rows), _MERGE_BATCH):
            part = rows[at:at + _MERGE_BATCH]
            store.run(
                f"UNWIND $rows AS row MATCH (ch:Chunk), (co:{lbl}) WHERE ch.chunk_id = row.c "
                f"AND co.{pk_of[lbl]} = row.k "
                f"MERGE (ch)-[m:MENTIONS]->(co) SET m.method = {method_set}",
                {"rows": part, "method": method})
            n += len(part)
    return n


def link_mentions(store, *, owner: str | None = None, dry_run: bool = False,
                  scope_chunks: bool = False) -> dict:
    chunks = _fetch_chunks(store, owner if scope_chunks else None)
    concepts = fetch_concepts(store, owner)
    links = compute_links(chunks, concepts)
    by_method: dict[str, int] = {}
    for lk in links:
        by_method[lk["method"]] = by_method.get(lk["method"], 0) + 1
    if not dry_run:
        merge_links(store, links, concepts, owner)
    return {"chunks": len(chunks), "concepts": len(concepts),
            "links": len(links), "by_method": by_method}


def relink_all(store, owner: str | None = None) -> dict:
    where = "WHERE c.owner_id = $o " if owner else ""
    from store.embedded_schema import body_mentions_ready
    if body_mentions_ready(store):
        where = (where + "AND " if where else "WHERE ") + "(m.method IS NULL OR m.method <> 'body') "
    store.run("MATCH (c:Chunk)-[m:MENTIONS]->() " + where + "DELETE m",
              {"o": owner} if owner else None)
    stats = link_mentions(store, owner=owner, scope_chunks=bool(owner))
    stats["owner"] = owner or ""
    return stats


def ensure_rule(store) -> dict:
    out: dict = {"kind": "mentions.rule", "executed": False, "rule": MENTIONS_RULE}
    rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                     {"k": _RULE_KEY}) or []
    stored = (rows[0].get("v") or "") if rows else ""
    out["previous"] = stored
    if stored == MENTIONS_RULE:
        out.update(executed=True, changed=False)
        return out
    TOKEN_CACHE.clear()
    back = backfill_chunk_owners(store)
    owners = _chunk_owners(store)
    per: dict[str, int] = {}
    skipped = 0
    for o in owners:
        if o == "" and len(owners) > 1:
            skipped += 1
            continue
        per[o or "(local)"] = int(relink_all(store, owner=o or None).get("links") or 0)
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = $v",
              {"k": _RULE_KEY, "v": MENTIONS_RULE})
    out.update(executed=True, changed=True, owners=per, skipped_ownerless=skipped,
               ownerless_remaining=back.get("remaining", -1))
    return out


def link_fields(store, owner: str, ids: list[str]) -> dict[str, tuple]:
    out: dict[str, tuple] = {}
    if not ids:
        return out
    for label, pk, has_stem in LINK_TARGETS:
        proj = "c.stem AS stem, c.source_file AS source_file" if has_stem else \
            "'' AS stem, '' AS source_file"
        rows = store.run(
            f"MATCH (c:{label}) WHERE c.owner_id = $o AND c.{pk} IN $keys "
            f"RETURN c.{pk} AS id, c.title AS title, " + proj,
            {"o": owner, "keys": [pkns.key(owner, i) for i in ids]}) or []
        for r in rows:
            out[pkns.strip(r["id"])] = (label, r.get("title") or "", r.get("stem") or "",
                                        r.get("source_file") or "")
    return out


def link_nodes(store, *, owner: str, ids: list[str]) -> int:
    fields = link_fields(store, owner, ids)
    if not fields:
        return 0
    pk_of = {lbl: pk for lbl, pk, _ in LINK_TARGETS}
    by_label: dict[str, list[str]] = {}
    for nid, got in fields.items():
        by_label.setdefault(got[0], []).append(pkns.key(owner, nid))
    for label, keys in by_label.items():
        store.run(f"MATCH (:Chunk)-[m:MENTIONS]->(co:{label}) WHERE co.{pk_of[label]} IN $keys "
                  "AND (m.method IS NULL OR m.method <> 'body') DELETE m", {"keys": keys})
    concepts = [{"concept_id": nid, "title": title, "stem": stem, "source_file": src,
                 "label": label} for nid, (label, title, stem, src) in sorted(fields.items())]
    links = compute_links(_fetch_chunks(store, owner), concepts)
    return merge_links(store, links, concepts, owner)


LATE_SCAN_LIMIT = 500


def title_needles(title: str) -> list[str]:
    toks = tokens(title or "")[:MAX_TITLE_TOKENS]
    guarded, phrase = _title_phrase(title or "")
    if guarded and phrase is None:
        return []
    if toks:
        return sorted(set(toks))
    if not guarded:
        return []
    low = (title or "").lower()
    pieces = [p.strip(_EDGE_PUNCT) for p in _SEP_RE.split(low)]
    return sorted({p for p in pieces if p and _WORD_CHAR_RE.search(p)})


def _title_candidates(store, owner: str, needles: list[str], *, skip_doc: str | None,
                      limit: int) -> list[dict]:
    conds = ["c.owner_id = $o"]
    params: dict = {"o": owner, "lim": limit}
    if skip_doc:
        conds.append("c.doc_id <> $d")
        params["d"] = pkns.key(owner, skip_doc)
    for i, needle in enumerate(needles):
        conds.append(f"lower(c.text) CONTAINS $n{i}")
        params[f"n{i}"] = needle
    return store.run("MATCH (c:Chunk) WHERE " + " AND ".join(conds) + " RETURN c.chunk_id AS "
                     "chunk_id, c.source_file AS source_file, c.text AS text "
                     "ORDER BY c.chunk_id LIMIT $lim", params) or []


def link_titles(store, *, owner: str, ids: list[str], skip_doc: str | None = None,
                replace: bool = False) -> dict:
    stats = {"nodes": 0, "scanned": 0, "links": 0, "capped": 0}
    fields = link_fields(store, owner, ids)
    pk_of = {lbl: pk for lbl, pk, _ in LINK_TARGETS}
    limit = int(LATE_SCAN_LIMIT)
    for nid, (label, title, stem, src) in sorted(fields.items()):
        stats["nodes"] += 1
        if replace:
            keep = "AND (m.method IS NULL OR m.method <> 'body') "
            if skip_doc:
                keep += "AND ch.doc_id <> $d "
            store.run(f"MATCH (ch:Chunk)-[m:MENTIONS]->(co:{label}) "
                      f"WHERE co.{pk_of[label]} = $k " + keep + "DELETE m",
                      {"k": pkns.key(owner, nid),
                       **({"d": pkns.key(owner, skip_doc)} if skip_doc else {})})
        needles = title_needles(title)
        if not needles:
            continue
        rows = _title_candidates(store, owner, needles, skip_doc=skip_doc, limit=limit + 1)
        if len(rows) > limit:
            stats["capped"] += 1
            rows = rows[:limit]
        stats["scanned"] += len(rows)
        concept = [{"concept_id": nid, "title": title, "stem": stem, "source_file": src,
                    "label": label}]
        stats["links"] += merge_links(store, compute_links(rows, concept), concept, owner)
    return stats


_LATE_KEY = "mentions_late_nodes"
_LATE_MARK = "1"


def ensure_late_links(store) -> dict:
    out: dict = {"kind": "mentions.late", "executed": False}
    rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k RETURN m.value AS v",
                     {"k": _LATE_KEY}) or []
    if rows and (rows[0].get("v") or "") == _LATE_MARK:
        out.update(executed=True, changed=False)
        return out
    owners = [o for o in _chunk_owners(store) if o]
    per: dict[str, int] = {}
    if len(owners) > 1:
        for o in owners:
            ids: list[str] = []
            for label, pk, _ in LINK_TARGETS:
                every = store.run(f"MATCH (c:{label}) WHERE c.owner_id = $o RETURN c.{pk} AS id",
                                  {"o": o}) or []
                linked = store.run(
                    f"MATCH (:Chunk)-[:MENTIONS]->(c:{label}) WHERE c.owner_id = $o "
                    f"RETURN DISTINCT c.{pk} AS id", {"o": o}) or []
                seen = {r["id"] for r in linked}
                ids += [pkns.strip(r["id"]) for r in every if r["id"] not in seen]
            if ids:
                per[o] = link_nodes(store, owner=o, ids=ids)
    store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = $v",
              {"k": _LATE_KEY, "v": _LATE_MARK})
    out.update(executed=True, changed=True, owners=per, skipped_single_owner=len(owners) <= 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Chunk↔Concept :MENTIONS 결정론 링커(E-G1)")
    ap.add_argument("--owner", default=None, help="Concept 소유자 스코프(호스티드)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reset", action="store_true",
                    help="기존 :MENTIONS 를 지우고 현재 규칙으로 다시 만든다")
    args = ap.parse_args()
    store = open_store(load_config())
    if store is None:
        print("[ERROR] 스토어 연결 실패.", file=sys.stderr)
        sys.exit(1)
    try:
        if args.reset and not args.dry_run:
            stats = relink_all(store, owner=args.owner)
        else:
            stats = link_mentions(store, owner=args.owner, dry_run=args.dry_run)
    finally:
        store.close()
    tag = "[DRY-RUN] " if args.dry_run else ""
    print(f"{tag}Chunk {stats['chunks']} · Concept {stats['concepts']} → "
          f":MENTIONS {stats['links']}개 {stats['by_method']}")


if __name__ == "__main__":
    main()


def merge_body_links(store, *, owner: str, doc_id: str, chunks: list[dict],
                     candidates: list[dict]) -> int:
    import json
    grouped = {}
    for candidate in candidates:
        for chunk in chunks:
            spans = [s for s in candidate["spans"]
                     if s["char_start"] < chunk["char_end"] and s["char_end"] > chunk["char_start"]]
            if not spans:
                continue
            key = (chunk["chunk_id"], candidate["concept_id"])
            grouped.setdefault(key, []).append({
                "candidate_id": candidate["candidate_id"], "spans": spans,
                "extractor": candidate["extractor"], "label": candidate["label"],
                "approved": True, "offset_unit": "unicode_codepoint",
                "verification": "source-span-only"})
    for (chunk_id, concept_id), proofs in grouped.items():
        existing = store.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(co:Concept) WHERE ch.chunk_id=$chunk "
            "AND ch.doc_id=$doc AND ch.owner_id=$owner AND co.concept_id=$concept "
            "AND co.owner_id=$owner AND m.method='body' AND m.source_hash=$hash "
            "RETURN m.body_provenance AS proof",
            {"chunk": pkns.key(owner, chunk_id), "doc": pkns.key(owner, doc_id), "owner": owner,
             "concept": pkns.key(owner, concept_id), "hash": candidates[0]["source_hash"]}) or []
        if existing:
            prior = json.loads(existing[0]["proof"])
            combined = {p["candidate_id"]: p for p in prior}
            combined.update({p["candidate_id"]: p for p in proofs})
            proofs = [combined[k] for k in sorted(combined)]
        spans = [s for proof in proofs for s in proof["spans"]]
        store.run(
            "MATCH (ch:Chunk), (co:Concept) WHERE ch.chunk_id=$chunk AND ch.doc_id=$doc "
            "AND ch.owner_id=$owner AND co.concept_id=$concept AND co.owner_id=$owner "
            "MERGE (ch)-[m:MENTIONS]->(co) SET m.method='body', m.char_start=$cs, "
            "m.char_end=$ce, m.source_hash=$hash, m.body_provenance=$proof",
            {"chunk": pkns.key(owner, chunk_id), "doc": pkns.key(owner, doc_id), "owner": owner,
             "concept": pkns.key(owner, concept_id),
             "cs": min(s["char_start"] for s in spans),
             "ce": max(s["char_end"] for s in spans),
             "hash": candidates[0]["source_hash"],
             "proof": json.dumps(proofs, ensure_ascii=False, sort_keys=True)})
    return len(grouped)
