# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from collections import Counter

from store import pkns
from store.querybase import DOC_MIRROR_PREFIX, _props_to_obj, doc_id_of, is_conventions_chunk_id

_MAX_TERM = 200
_STRIP = "()[]{}<>,;:!?\"'‘’“”`*"

_KEY = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-[0-9]+")
_PR = re.compile(r"#[0-9]+")
_SNAKE = re.compile(
    r"(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z0-9]*_[A-Za-z0-9_]*[A-Za-z0-9]"
    r"|_+[A-Za-z0-9]+[A-Za-z0-9_]*"
)
_CAMEL = re.compile(r"[A-Za-z][A-Za-z0-9]*[a-z0-9][A-Z][A-Za-z0-9]*")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_PATH = re.compile(r"[\w.~-]+(?:/[\w.~-]+)+/?")
_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")

_FIND_KEY = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-[0-9]+)(?![A-Za-z0-9_])")
_FIND_PR = re.compile(r"(?<![A-Za-z0-9])(#[0-9]+)(?![0-9])")
_FIND_PATH = re.compile(r"(?<![\w.~/-])(?:[A-Za-z0-9_.-]+:)?([\w.~-]+(?:/[\w.~-]+)+/?)(?![\w.~/-])")
_FIND_DOTTED = re.compile(r"(?<![A-Za-z0-9_./-])([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+)(?![A-Za-z0-9_/-])")
_FIND_WORD = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]{2,})(?![A-Za-z0-9_])")
_DOC_ID_KEY = re.compile(r"(?<![A-Za-z0-9])([a-zA-Z]{2,8})-?([0-9]{1,5})(?![0-9])")
_HEADING_LINE = re.compile(r"^\s*#{1,6}\s+(.+?)\s*$")
_SKIP_KEY_PREFIX = frozenset({
    "v", "ver", "version", "utf", "iso", "sha", "md", "step", "part", "row",
    "cat", "tier", "phase", "day", "week", "month", "year", "http", "https",
    "fig", "table", "sec", "ch", "vol", "no", "id", "pr", "issue", "line",
    "col", "err", "code", "port", "ipv", "int", "float", "uint", "base",
})

_DIRECT_ID_RE = re.compile(
    r"\b(?:concept|record|decision|episode):[^\W_](?:[\w.-]*[^\W_])?"
)
_DIRECT_ID_ASCII_RE = re.compile(
    r"(?:concept|record|decision|episode):[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
)
_OPEN_ID_RE = re.compile(r"(?<![\w/.:-])([A-Za-z][\w-]*):[^\W_](?:[\w.-]*[^\W_])?")
_NOT_OPEN_PREFIX = frozenset({
    "concept", "record", "decision", "episode", "domain",
    "bridge", "http", "https", "ftp", "mailto", "file", "urn",
})
_DIRECT_ID_CAP = 3

FIELD_PRIORITY = {
    "doc_id": 6,
    "title": 5,
    "subject_path": 4,
    "heading": 3,
    "props": 2,
    "body": 1,
}


def looks_exact(tok: str) -> bool:
    if len(tok) < 3 or len(tok) > _MAX_TERM or not tok.isascii():
        return False
    if _KEY.fullmatch(tok) or _PR.fullmatch(tok):
        return True
    if "/" in tok:
        if ":" in tok and not tok.startswith(("http:", "https:", "ftp:", "mailto:", "file:", "urn:")):
            repo, _, bare = tok.partition(":")
            return bool(re.fullmatch(r"[A-Za-z0-9_.-]+", repo)) and "/" in bare and looks_exact(bare)
        return bool(_PATH.fullmatch(tok)) and (
            "_" in tok or tok.count("/") >= 2 or bool(_EXT.search(tok)))
    if _SNAKE.fullmatch(tok) or _CAMEL.fullmatch(tok):
        return True
    if _DOTTED.fullmatch(tok):
        return len(tok) >= 4 and any(len(p) > 1 for p in tok.split("."))
    return False


def _add_path_variants(raw_path: str, counts: Counter) -> None:
    p = raw_path.strip(_STRIP).rstrip(".")
    if not p:
        return
    if ":" in p and not p.startswith(("http:", "https:", "mailto:", "file:", "urn:")):
        repo, bare = p.split(":", 1)
        if repo and bare and "/" in bare:
            counts[f"{repo}:{bare}"[:_MAX_TERM]] += 1
            p = bare
    p_clean = p.rstrip("/")
    if looks_exact(p):
        counts[p[:_MAX_TERM]] += 1
    if p_clean != p and looks_exact(p_clean):
        counts[p_clean[:_MAX_TERM]] += 1
    parts = [seg for seg in p_clean.split("/") if seg]
    for i in range(1, len(parts)):
        sub = "/".join(parts[i:])
        if looks_exact(sub):
            counts[sub[:_MAX_TERM]] += 1
    for seg in parts:
        if looks_exact(seg):
            counts[seg[:_MAX_TERM]] += 1
        if "." in seg:
            stem = seg.rsplit(".", 1)[0]
            if looks_exact(stem):
                counts[stem[:_MAX_TERM]] += 1


def extract_identifiers(text: str, *, is_doc_id: bool = False,
                        is_subject_path: bool = False) -> dict[str, int]:
    if not text or not isinstance(text, str):
        return {}
    counts: Counter = Counter()
    if is_subject_path:
        for chunk in text.split():
            _add_path_variants(chunk, counts)
            for term, cnt in extract_identifiers(chunk).items():
                counts[term] = max(counts[term], cnt)
        return dict(counts)
    if is_doc_id:
        s = text.strip()
        if looks_exact(s):
            counts[s[:_MAX_TERM]] += 1
        for m in _DOC_ID_KEY.finditer(s):
            prefix, num = m.group(1), m.group(2)
            if prefix.lower() not in _SKIP_KEY_PREFIX:
                counts[f"{prefix.upper()}-{num}"] += 1
        for seg in re.split(r"[./:~-]+", s):
            if looks_exact(seg):
                counts[seg[:_MAX_TERM]] += 1
    for m in _FIND_KEY.finditer(text):
        tok = m.group(1)
        if len(tok) <= _MAX_TERM:
            counts[tok] += 1
    for m in _FIND_PR.finditer(text):
        tok = m.group(1)
        if len(tok) <= _MAX_TERM:
            counts[tok] += 1
    for m in _FIND_PATH.finditer(text):
        full = m.group(0)
        _add_path_variants(full, counts)
    for m in _FIND_DOTTED.finditer(text):
        tok = m.group(1).rstrip(".")
        if looks_exact(tok):
            counts[tok[:_MAX_TERM]] += 1
            for part in tok.split("."):
                if looks_exact(part):
                    counts[part[:_MAX_TERM]] += 1
    for m in _FIND_WORD.finditer(text):
        tok = m.group(1)
        if looks_exact(tok):
            counts[tok[:_MAX_TERM]] += 1
    for raw in text.split():
        tok = raw.strip(_STRIP).rstrip(".")
        if not tok:
            continue
        if ":" in tok and "/" in tok:
            _add_path_variants(tok, counts)
        elif looks_exact(tok) and tok not in counts:
            counts[tok[:_MAX_TERM]] += 1
    return dict(counts)


READY_KIND = "ready"
_ALL_OWNERS = "*"
_WRITE_BATCH = 500


def entry_id(owner_id: str, kind: str, target_id: str, field: str, term: str) -> str:
    return f"{owner_id}\t{kind}\t{target_id}\t{field}\t{term}"


def ready_entry_id(owner_id: str | None) -> str:
    return f"\t{READY_KIND}\t{owner_id or _ALL_OWNERS}"


def _write_entries(store, rows: list[dict]) -> int:
    for start in range(0, len(rows), _WRITE_BATCH):
        store.run(
            "UNWIND $rows AS r MERGE (i:_IdentifierIndex {entry_id: r.eid}) "
            "SET i.owner_id = r.o, i.term = r.term, i.kind = r.kind, "
            "i.target_id = r.tid, i.chunk_id = r.cid, i.field = r.field, i.count = r.cnt",
            {"rows": rows[start:start + _WRITE_BATCH]},
        )
    return len(rows)


write_entries = _write_entries


def mark_ready(store, owner_id: str | None = None) -> None:
    store.run(
        "MERGE (i:_IdentifierIndex {entry_id: $eid}) "
        "SET i.owner_id = $o, i.term = '', i.kind = $k, i.target_id = '', "
        "i.chunk_id = '', i.field = '', i.count = 0",
        {"eid": ready_entry_id(owner_id), "o": owner_id or "", "k": READY_KIND},
    )


def index_ready(store, owner_id: str | None) -> bool:
    ids = [ready_entry_id(None)] + ([ready_entry_id(owner_id)] if owner_id else [])
    rows = store.run(
        "MATCH (i:_IdentifierIndex) WHERE i.entry_id IN $ids RETURN i.entry_id AS id",
        {"ids": ids},
    ) or []
    return bool(rows)


def mark_ready_if_empty(store) -> bool:
    try:
        if index_ready(store, None):
            return False
        for label in ("Chunk", "_DocMeta", "Concept", "Record", "Decision", "Episode", "Entity"):
            if store.run(f"MATCH (n:{label}) RETURN 1 AS x LIMIT 1"):
                return False
        mark_ready(store, None)
    except Exception:
        return False
    return True


def reset_ready(store) -> None:
    if not hasattr(store, "run"):
        return
    store.run("MATCH (i:_IdentifierIndex) WHERE i.kind = $k DELETE i", {"k": READY_KIND})


def rekey_owner(store, old_owner: str, new_owner: str) -> int:
    rows = store.run(
        "MATCH (i:_IdentifierIndex) WHERE i.owner_id = $o AND i.kind <> $k "
        "RETURN i.entry_id AS eid, i.term AS term, i.kind AS kind, i.target_id AS tid, "
        "i.chunk_id AS cid, i.field AS field, i.count AS cnt",
        {"o": old_owner, "k": READY_KIND},
    ) or []
    if not rows:
        return 0
    moved = [{
        "eid": entry_id(new_owner, str(r.get("kind") or ""), str(r.get("tid") or ""),
                        str(r.get("field") or ""), str(r.get("term") or "")),
        "o": new_owner, "term": r.get("term") or "", "kind": r.get("kind") or "",
        "tid": r.get("tid") or "", "cid": r.get("cid") or "", "field": r.get("field") or "",
        "cnt": int(r.get("cnt") or 0),
    } for r in rows]
    _write_entries(store, moved)
    store.run("MATCH (i:_IdentifierIndex) WHERE i.owner_id = $o AND i.kind <> $k DELETE i",
              {"o": old_owner, "k": READY_KIND})
    return len(rows)


def delete_target_identifiers(store, owner_id: str, target_id: str, *,
                              kind: str | None = None) -> None:
    if not owner_id or not target_id:
        return
    where = "i.owner_id = $o AND i.target_id = $tid"
    params = {"o": owner_id, "tid": target_id}
    if kind:
        where += " AND i.kind = $k"
        params["k"] = kind
    store.run(f"MATCH (i:_IdentifierIndex) WHERE {where} DELETE i", params)


def build_doc_entries(owner_id: str, doc_id: str, title: str,
                      chunks: list[dict]) -> list[dict]:
    if not owner_id or not doc_id or is_conventions_chunk_id(f"{doc_id}#00000"):
        return []
    first_chunk = (chunks[0].get("chunk_id") or f"{doc_id}#00000") if chunks else f"{doc_id}#00000"
    rows: list[dict] = []
    for term, cnt in extract_identifiers(doc_id, is_doc_id=True).items():
        rows.append({
            "eid": entry_id(owner_id, "doc", doc_id, "doc_id", term),
            "o": owner_id, "term": term, "kind": "doc",
            "tid": doc_id, "cid": first_chunk, "field": "doc_id", "cnt": int(cnt),
        })
    for term, cnt in extract_identifiers(title or "", is_doc_id=True).items():
        rows.append({
            "eid": entry_id(owner_id, "doc", doc_id, "title", term),
            "o": owner_id, "term": term, "kind": "doc",
            "tid": doc_id, "cid": first_chunk, "field": "title", "cnt": int(cnt),
        })
    heading_totals: Counter = Counter()
    heading_best: dict[str, tuple[int, str]] = {}
    body_totals: Counter = Counter()
    body_best: dict[str, tuple[int, str]] = {}
    for idx, ch in enumerate(chunks):
        cid = ch.get("chunk_id") or f"{doc_id}#{int(ch.get('index', idx)):05d}"
        sec = str(ch.get("section_title") or "")
        text = str(ch.get("text") or "")
        h_lines = [sec] if sec else []
        for line in text.splitlines():
            m = _HEADING_LINE.match(line)
            if m:
                h_lines.append(m.group(1))
        h_counts = extract_identifiers("\n".join(h_lines))
        for term, cnt in h_counts.items():
            heading_totals[term] += cnt
            prev = heading_best.get(term)
            if prev is None or cnt > prev[0]:
                heading_best[term] = (cnt, cid)
        b_counts = extract_identifiers(text)
        for term, cnt in b_counts.items():
            body_totals[term] += cnt
            prev = body_best.get(term)
            if prev is None or cnt > prev[0]:
                body_best[term] = (cnt, cid)
    for term, cnt in heading_totals.items():
        rows.append({
            "eid": entry_id(owner_id, "doc", doc_id, "heading", term),
            "o": owner_id, "term": term, "kind": "doc",
            "tid": doc_id, "cid": heading_best[term][1], "field": "heading", "cnt": int(cnt),
        })
    for term, cnt in body_totals.items():
        rows.append({
            "eid": entry_id(owner_id, "doc", doc_id, "body", term),
            "o": owner_id, "term": term, "kind": "doc",
            "tid": doc_id, "cid": body_best[term][1], "field": "body", "cnt": int(cnt),
        })
    return rows


def sync_doc_identifiers(store, owner_id: str, doc_id: str, title: str,
                         chunks: list[dict]) -> int:
    if not owner_id or not doc_id or is_conventions_chunk_id(f"{doc_id}#00000"):
        return 0
    delete_target_identifiers(store, owner_id, doc_id, kind="doc")
    return _write_entries(store, build_doc_entries(owner_id, doc_id, title, chunks))


def _collect_strings(val, out: list[str]) -> None:
    if isinstance(val, str):
        if val:
            out.append(val)
    elif isinstance(val, list):
        for item in val:
            _collect_strings(item, out)
    elif isinstance(val, dict):
        for k, v in val.items():
            if k != "subject_path":
                _collect_strings(v, out)


def node_indexable(owner_id: str, kind: str, node_id: str) -> bool:
    return bool(owner_id and node_id and kind != "domain" and not node_id.startswith(DOC_MIRROR_PREFIX))


def build_node_entries(owner_id: str, kind: str, node_id: str, *,
                       title: str = "", props=None,
                       one_liner: str = "", summary: str = "") -> list[dict]:
    if not node_indexable(owner_id, kind, node_id):
        return []
    rows: list[dict] = []
    for term, cnt in extract_identifiers(title or "", is_doc_id=True).items():
        rows.append({
            "eid": entry_id(owner_id, kind, node_id, "title", term),
            "o": owner_id, "term": term, "kind": kind,
            "tid": node_id, "cid": "", "field": "title", "cnt": int(cnt),
        })
    p_obj = _props_to_obj(props) if props else {}
    sp = p_obj.get("subject_path") if isinstance(p_obj, dict) else None
    if sp:
        sp_vals = sp if isinstance(sp, list) else [sp]
        sp_counts: Counter = Counter()
        for v in sp_vals:
            if isinstance(v, str):
                for term, cnt in extract_identifiers(v, is_subject_path=True).items():
                    sp_counts[term] += cnt
        for term, cnt in sp_counts.items():
            rows.append({
                "eid": entry_id(owner_id, kind, node_id, "subject_path", term),
                "o": owner_id, "term": term, "kind": kind,
                "tid": node_id, "cid": "", "field": "subject_path", "cnt": int(cnt),
            })
    other_strs: list[str] = []
    if one_liner:
        other_strs.append(str(one_liner))
    if summary:
        other_strs.append(str(summary))
    if isinstance(p_obj, dict):
        _collect_strings(p_obj, other_strs)
    if other_strs:
        for term, cnt in extract_identifiers("\n".join(other_strs)).items():
            rows.append({
                "eid": entry_id(owner_id, kind, node_id, "props", term),
                "o": owner_id, "term": term, "kind": kind,
                "tid": node_id, "cid": "", "field": "props", "cnt": int(cnt),
            })
    return rows


def sync_node_identifiers(store, owner_id: str, kind: str, node_id: str, *,
                          title: str = "", props=None,
                          one_liner: str = "", summary: str = "") -> int:
    if not node_indexable(owner_id, kind, node_id):
        return 0
    delete_target_identifiers(store, owner_id, node_id, kind=kind)
    return _write_entries(store, build_node_entries(owner_id, kind, node_id, title=title, props=props,
                                                    one_liner=one_liner, summary=summary))


_SYNC_TARGETS = 5000


def sync_target_entries(store, owner_id: str, kind: str, targets: dict[str, list[dict]]) -> int:
    ids = list(targets)
    written = 0
    for start in range(0, len(ids), _SYNC_TARGETS):
        chunk = ids[start:start + _SYNC_TARGETS]
        rows = store.run(
            "MATCH (i:_IdentifierIndex) WHERE i.owner_id = $o AND i.kind = $k AND i.target_id IN $t "
            "RETURN i.entry_id AS eid, i.term AS term, i.target_id AS tid, i.chunk_id AS cid, "
            "i.field AS field, i.count AS cnt", {"o": owner_id, "k": kind, "t": chunk}) or []
        held = {r["eid"]: (r["term"], r["tid"], r["cid"] or "", r["field"], r["cnt"]) for r in rows}
        wanted = {row["eid"]: row for nid in chunk for row in targets[nid]}
        stale = [eid for eid in held if eid not in wanted]
        for at in range(0, len(stale), _WRITE_BATCH):
            store.run("UNWIND $e AS e MATCH (i:_IdentifierIndex {entry_id: e}) DELETE i",
                      {"e": stale[at:at + _WRITE_BATCH]})
        changed = [row for eid, row in wanted.items()
                   if held.get(eid) != (row["term"], row["tid"], row["cid"] or "", row["field"], row["cnt"])]
        written += _write_entries(store, changed)
    return written


def query_direct_node_ids(query: str, cap: int = _DIRECT_ID_CAP) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    mentions = 0
    for m in _DIRECT_ID_RE.findall(query or ""):
        a = _DIRECT_ID_ASCII_RE.match(m)
        new = [c for c in dict.fromkeys((m, a.group(0) if a else ""))
               if c and c not in seen]
        if not new:
            continue
        if mentions >= cap:
            break
        mentions += 1
        seen.update(new)
        out.extend(new)
    for m in _OPEN_ID_RE.finditer(query or ""):
        if m.group(1).lower() not in _NOT_OPEN_PREFIX:
            cand = m.group(0)
            a_open = re.match(r"[A-Za-z][\w-]*:[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", cand)
            for c in dict.fromkeys((cand, a_open.group(0) if a_open else "")):
                if c and c not in seen:
                    seen.add(c)
                    out.append(c)
    return out


def read_direct_nodes(store, query: str, *, owner: str | None = None,
                      kinds: tuple[str, ...] | None = None) -> list[dict]:
    cands = query_direct_node_ids(query)
    if not cands or not hasattr(store, "run"):
        return []
    table_map = {
        "concept": ("Concept", "concept_id"),
        "record": ("Record", "record_id"),
        "decision": ("Decision", "decision_id"),
        "episode": ("Episode", "episode_id"),
    }
    found: dict[str, dict] = {}
    for cid in cands:
        prefix = cid.split(":", 1)[0].lower() if ":" in cid else ""
        if prefix in table_map:
            kind = prefix
            label, pk = table_map[prefix]
        else:
            kind = "entity"
            label, pk = ("Entity", "entity_id")
        if kinds and kind not in kinds:
            continue
        where = f"n.{pk} = $id" + (" AND n.owner_id = $o" if owner else "")
        params = {"id": pkns.key(owner, cid)}
        if owner:
            params["o"] = owner
        try:
            rows = store.run(
                f"MATCH (n:{label}) WHERE {where} "
                f"RETURN n.{pk} AS id, n.title AS title, n.domain AS domain",
                params,
            ) or []
        except Exception:
            rows = []
        if rows:
            r = rows[0]
            lid = pkns.strip(str(r.get("id") or cid))
            found[cid] = {
                "id": lid,
                "title": str(r.get("title") or lid),
                "kind": kind,
                "domain": str(r.get("domain") or ""),
                "matched_in": "id",
                "hit_tokens": 1,
                "title_tokens": 0,
                "token_total": 1,
            }
    return [found[c] for c in cands if c in found]


def resolve_nodes_to_docs(store, node_rows: list[dict], *,
                          owner: str | None = None) -> dict[str, tuple[int, int, str]]:
    if not node_rows or not hasattr(store, "run"):
        return {}
    doc_info: dict[str, tuple[int, int, str]] = {}

    def _record_doc(did: str, tier: int, fprio: int, term: str) -> None:
        if not did or is_conventions_chunk_id(f"{did}#00000"):
            return
        cur = doc_info.get(did)
        if cur is None or (tier, fprio) > (cur[0], cur[1]):
            doc_info[did] = (tier, fprio, term)

    by_kind: dict[str, list[str]] = {}
    node_meta: dict[str, list[tuple[int, str]]] = {}
    for r in node_rows:
        nid = str(r.get("target_id") or r.get("id") or "")
        k = str(r.get("kind") or "")
        field = str(r.get("field") or "title")
        term = str(r.get("term") or nid)
        fprio = FIELD_PRIORITY.get(field, 2)
        if not nid:
            continue
        if nid.startswith(DOC_MIRROR_PREFIX):
            _record_doc(doc_id_of(nid), 2, fprio, term)
            continue
        by_kind.setdefault(k, []).append(nid)
        node_meta.setdefault(nid, []).append((fprio, term))

    label_pk = {
        "concept": ("Concept", "concept_id"),
        "record": ("Record", "record_id"),
        "decision": ("Decision", "decision_id"),
        "episode": ("Episode", "episode_id"),
        "entity": ("Entity", "entity_id"),
        "bridge": ("Bridge", "bridge_id"),
    }
    own_n = " AND n.owner_id = $o" if owner else ""
    own_c = " AND c.owner_id = $o" if owner else ""
    for k, nids in by_kind.items():
        if k not in label_pk:
            continue
        label, pk = label_pk[k]
        p_ids = pkns.keys(owner, list(dict.fromkeys(nids)))
        params = {"ids": p_ids, **({"o": owner} if owner else {})}
        if k != "episode":
            try:
                prows = store.run(
                    f"MATCH (n:{label}) WHERE n.{pk} IN $ids{own_n} "
                    f"RETURN n.{pk} AS id, n.props AS props",
                    params,
                ) or []
            except Exception:
                prows = []
            for pr in prows:
                lid = pkns.strip(str(pr.get("id") or ""))
                pobj = _props_to_obj(pr.get("props"))
                did = str(pobj.get("doc_id") or "").strip() if isinstance(pobj, dict) else ""
                if did:
                    for fprio, term in node_meta.get(lid, [(2, lid)]):
                        tier = 2 if fprio >= FIELD_PRIORITY["subject_path"] else 1
                        _record_doc(did, tier, fprio, term)
        if k in ("decision", "episode"):
            try:
                erows = store.run(
                    f"MATCH (n:{label})-[:ABOUT]->(c:Concept) "
                    f"WHERE n.{pk} IN $ids{own_n}{own_c} "
                    f"RETURN n.{pk} AS id, c.concept_id AS cid",
                    params,
                ) or []
            except Exception:
                erows = []
            for er in erows:
                lid = pkns.strip(str(er.get("id") or ""))
                cid = pkns.strip(str(er.get("cid") or ""))
                if cid.startswith(DOC_MIRROR_PREFIX):
                    for fprio, term in node_meta.get(lid, [(2, lid)]):
                        _record_doc(doc_id_of(cid), 2, fprio, term)
        if k == "record":
            try:
                erows = store.run(
                    f"MATCH (n:Record)-[:ATTACHES_TO]->(c:Concept) "
                    f"WHERE n.record_id IN $ids{own_n}{own_c} "
                    f"RETURN n.record_id AS id, c.concept_id AS cid",
                    params,
                ) or []
            except Exception:
                erows = []
            for er in erows:
                lid = pkns.strip(str(er.get("id") or ""))
                cid = pkns.strip(str(er.get("cid") or ""))
                if cid.startswith(DOC_MIRROR_PREFIX):
                    for fprio, term in node_meta.get(lid, [(2, lid)]):
                        _record_doc(doc_id_of(cid), 2, fprio, term)
        if k in ("concept", "decision"):
            from .adapter_common import owner_predicate
            own_ch = f" AND {owner_predicate('ch')}" if owner else ""
            try:
                mrows = store.run(
                    f"MATCH (ch:Chunk)-[:MENTIONS]->(n:{label}) "
                    f"WHERE n.{pk} IN $ids{own_n}{own_ch} "
                    f"RETURN n.{pk} AS id, ch.doc_id AS doc_id",
                    params,
                ) or []
            except Exception:
                mrows = []
            for mr in mrows:
                lid = pkns.strip(str(mr.get("id") or ""))
                did = str(mr.get("doc_id") or "")
                if did:
                    for fprio, term in node_meta.get(lid, [(2, lid)]):
                        _record_doc(did, 1, fprio, term)
    return doc_info


def lookup_identifier_index(store, terms: list[str], *, owner: str | None = None,
                            doc_id_filter: str | None = None, conn=None) -> tuple[bool, list[dict]]:
    if not terms or not hasattr(store, "run"):
        return False, []
    if not index_ready(store, owner):
        return False, []
    where = ["i.term IN $terms"]
    params: dict = {"terms": list(terms)}
    if owner:
        where.append("i.owner_id = $o")
        params["o"] = owner
    rows = store.run(
        "MATCH (i:_IdentifierIndex) WHERE " + " AND ".join(where) +
        " RETURN i.term AS term, i.kind AS kind, i.target_id AS target_id, "
        "i.chunk_id AS chunk_id, i.field AS field, i.count AS count",
        params,
    ) or []
    if doc_id_filter:
        rows = [r for r in rows if r.get("kind") != "doc" or r.get("target_id") == doc_id_filter]
    return True, rows


def exact_search_chunks(store, terms, top_k, filters=None) -> list[dict]:
    if not terms:
        return []
    owner = (filters or {}).get("owner_id")
    doc_filter = (filters or {}).get("doc_id")
    id_terms = [t for t in terms if looks_exact(t)]
    phrase_terms = [t for t in terms if not looks_exact(t)]
    out_by_cid: dict[str, dict] = {}
    idx_used = False
    idx_rows: list[dict] = []
    if id_terms:
        lookup_terms: list[str] = []
        for t in id_terms:
            lookup_terms.append(t)
            if ":" in t and "/" in t and not t.startswith(("http:", "https:", "ftp:", "mailto:", "file:", "urn:")):
                repo_p, _, bare_p = t.partition(":")
                lookup_terms.append(f"{repo_p.lower()}:{bare_p}")
                lookup_terms.append(bare_p)
        lookup_terms = list(dict.fromkeys(lookup_terms))
        idx_used, idx_rows = lookup_identifier_index(
            store, lookup_terms, owner=owner, doc_id_filter=doc_filter)
    if idx_used and idx_rows:
        doc_hits: dict[str, dict] = {}
        node_rows: list[dict] = []
        for r in idx_rows:
            if r.get("kind") == "doc":
                did = str(r.get("target_id") or "")
                if not did or is_conventions_chunk_id(f"{did}#00000"):
                    continue
                field = str(r.get("field") or "body")
                fprio = FIELD_PRIORITY.get(field, 1)
                tier = 2 if field in ("doc_id", "title", "heading") else 0
                cid = str(r.get("chunk_id") or f"{did}#00000")
                info = doc_hits.setdefault(did, {
                    "tier": tier, "fprio": fprio, "terms": set(),
                    "cid": cid, "best_fprio": fprio,
                })
                info["terms"].add(str(r.get("term") or ""))
                if (tier, fprio) > (info["tier"], info["fprio"]):
                    info["tier"] = tier
                    info["fprio"] = fprio
                if fprio >= info["best_fprio"]:
                    info["best_fprio"] = fprio
                    info["cid"] = cid
            else:
                node_rows.append(r)

        if node_rows:
            tied = resolve_nodes_to_docs(store, node_rows, owner=owner)
            for did, (tier, fprio, term) in tied.items():
                if doc_filter and did != doc_filter:
                    continue
                cid = f"{did}#00000"
                info = doc_hits.setdefault(did, {
                    "tier": tier, "fprio": fprio, "terms": set(),
                    "cid": cid, "best_fprio": fprio,
                })
                info["terms"].add(term)
                if (tier, fprio) > (info["tier"], info["fprio"]):
                    info["tier"] = tier
                    info["fprio"] = fprio

        want_cids = list({info["cid"] for info in doc_hits.values()} | {f"{did}#00000" for did in doc_hits})
        fetched: dict[str, dict] = {}
        if want_cids:
            from .adapter_common import owner_predicate
            where = ["c.chunk_id IN $ids"]
            params: dict = {"ids": pkns.keys(owner, want_cids)}
            if owner:
                where.append(owner_predicate("c"))
                params["o"] = owner
            layer = (filters or {}).get("layer")
            if layer:
                where.append("c.layer = $lyr")
                params["lyr"] = layer
            if doc_filter:
                where.append("c.doc_id = $did")
                params["did"] = pkns.key(owner, doc_filter)
            crows = store.run(
                "MATCH (c:Chunk) WHERE " + " AND ".join(where) +
                " RETURN c.chunk_id AS id, c.doc_id AS doc_id, c.text AS text",
                params,
            ) or []
            fetched = {str(cr.get("id") or ""): dict(cr) for cr in crows if cr.get("id")}
        for did, info in doc_hits.items():
            cid = info["cid"]
            ch = fetched.get(cid) or fetched.get(f"{did}#00000")
            if ch is None:
                continue
            out_by_cid[ch["id"]] = {
                **ch,
                "exact_hits": len(info["terms"]),
                "_about_tier": info["tier"],
                "_field_prio": info["fprio"],
            }

    scan_terms = list(phrase_terms) + ([] if idx_used else list(id_terms))
    if scan_terms:
        from .adapter_common import exact_clause, filter_clause
        params = {"k": int(top_k)}
        where_c = "WHERE " + exact_clause("c", scan_terms, params) + " "
        scope = filter_clause("c", filters, params, keyword="AND")
        raw = store.run(
            f"MATCH (c:Chunk) {where_c}{scope}"
            "RETURN c.chunk_id AS id, c.text AS text ORDER BY c.chunk_id LIMIT $k",
            params,
        ) or []
        for r in raw:
            cid = str(r.get("id") or "")
            if cid and cid not in out_by_cid:
                out_by_cid[cid] = dict(r)
    ordered = sorted(
        out_by_cid.values(),
        key=lambda r: (
            -int(r.get("_about_tier") or 0),
            -int(r.get("_field_prio") or 0),
            -int(r.get("exact_hits") or 0),
            str(r.get("id") or ""),
        ),
    )
    return ordered[:int(top_k)]


def backfill_identifiers(store, *, owner: str | None = None, apply: bool = False) -> dict:
    where_d = "WHERE d.owner_id = $o " if owner else ""
    params = {"o": owner} if owner else {}
    docs = store.run(
        f"MATCH (d:_DocMeta) {where_d}"
        "RETURN d.doc_id AS doc_id, d.owner_id AS owner_id, d.title AS title",
        params,
    ) or []
    valid_docs = [
        (str(d.get("doc_id") or ""), str(d.get("owner_id") or ""), str(d.get("title") or ""))
        for d in docs
        if d.get("doc_id") and d.get("owner_id") and not is_conventions_chunk_id(f"{d.get('doc_id')}#00000")
    ]
    from .adapter_common import owner_predicate
    c_where = f"WHERE {owner_predicate('c')} " if owner else ""
    all_crows = store.run(
        f"MATCH (c:Chunk) {c_where}"
        "RETURN c.doc_id AS doc_id, c.owner_id AS owner_id, c.chunk_id AS chunk_id, "
        "c.chunk_index AS idx, c.section_title AS section_title, c.text AS text",
        params,
    ) or []
    by_doc: dict[tuple[str, str], list[dict]] = {}
    for cr in all_crows:
        cr["index"] = cr.get("idx", 0)
        by_doc.setdefault((str(cr.get("owner_id") or ""), str(cr.get("doc_id") or "")), []).append(cr)
    doc_count = 0
    entry_count = 0
    planned: list[dict] = []
    for did, own, title in valid_docs:
        crows = list(by_doc.get((own, did), []))
        crows.sort(key=lambda r: int(r.get("idx") or 0))
        entries = build_doc_entries(own, did, title, crows)
        doc_count += 1
        entry_count += len(entries)
        if apply:
            planned.extend(entries)

    node_tables = (
        ("Concept", "concept_id", "concept", "n.one_liner AS one_liner, '' AS summary, n.props AS props"),
        ("Record", "record_id", "record", "'' AS one_liner, '' AS summary, n.props AS props"),
        ("Decision", "decision_id", "decision", "'' AS one_liner, '' AS summary, n.props AS props"),
        ("Episode", "episode_id", "episode", "'' AS one_liner, n.summary AS summary, n.props AS props"),
        ("Entity", "entity_id", "entity", "'' AS one_liner, '' AS summary, n.props AS props"),
        ("Bridge", "bridge_id", "bridge", "'' AS one_liner, '' AS summary, n.props AS props"),
    )
    node_count = 0
    for label, pk, kind, extra in node_tables:
        where_n = "WHERE n.owner_id = $o " if owner else ""
        nrows = store.run(
            f"MATCH (n:{label}) {where_n}"
            f"RETURN n.{pk} AS id, n.owner_id AS owner_id, n.title AS title, {extra}",
            params,
        ) or []
        for r in nrows:
            nid = pkns.strip(str(r.get("id") or ""))
            own = str(r.get("owner_id") or "")
            if not nid or not own or nid.startswith(DOC_MIRROR_PREFIX):
                continue
            entries = build_node_entries(
                own, kind, nid,
                title=str(r.get("title") or ""),
                props=r.get("props"),
                one_liner=str(r.get("one_liner") or ""),
                summary=str(r.get("summary") or ""),
            )
            node_count += 1
            entry_count += len(entries)
            if apply:
                planned.extend(entries)

    if apply:
        if owner:
            store.run("MATCH (i:_IdentifierIndex) WHERE i.owner_id = $o DELETE i",
                      {"o": owner})
        else:
            store.run("MATCH (i:_IdentifierIndex) DELETE i")
        _write_entries(store, planned)
        mark_ready(store, owner)

    return {
        "kind": "migrate-identifiers",
        "executed": True,
        "applied": bool(apply),
        "docs": doc_count,
        "nodes": node_count,
        "entries": entry_count,
    }


def _identifier_node_specs() -> dict[str, tuple[str, str]]:
    return {
        "Concept": ("concept", "concept_id"),
        "Record": ("record", "record_id"),
        "Decision": ("decision", "decision_id"),
        "Episode": ("episode", "episode_id"),
        "Entity": ("entity", "entity_id"),
        "Bridge": ("bridge", "bridge_id"),
    }


def sync_snapshot_diff(store, before: dict, after: dict) -> None:
    if not hasattr(store, "run"):
        return
    if hasattr(store, "table_names") and "_IdentifierIndex" not in (store.table_names() or ()):
        return

    def _chunk_map(snap: dict) -> dict[tuple[str, str], list[dict]]:
        out: dict[tuple[str, str], list[dict]] = {}
        for r in (snap.get("nodes") or {}).get("Chunk") or []:
            own = str(r.get("owner_id") or "")
            did = pkns.strip(str(r.get("doc_id") or ""))
            if not own or not did:
                continue
            item = dict(r)
            item["chunk_id"] = pkns.strip(str(r.get("chunk_id") or ""))
            item["index"] = r.get("chunk_index", r.get("index", 0))
            out.setdefault((own, did), []).append(item)
        for rows in out.values():
            rows.sort(key=lambda c: int(c.get("index") or 0))
        return out

    b_meta = {
        (str(r.get("owner_id") or ""), pkns.strip(str(r.get("doc_id") or ""))): r
        for r in (before.get("meta") or {}).get("_DocMeta") or []
    }
    a_meta = {
        (str(r.get("owner_id") or ""), pkns.strip(str(r.get("doc_id") or ""))): r
        for r in (after.get("meta") or {}).get("_DocMeta") or []
    }
    b_chunks = _chunk_map(before)
    a_chunks = _chunk_map(after)
    for own, did in set(b_meta) | set(a_meta) | set(b_chunks) | set(a_chunks):
        if not own or not did:
            continue
        if b_meta.get((own, did)) == a_meta.get((own, did)) and b_chunks.get((own, did)) == a_chunks.get((own, did)):
            continue
        if (own, did) in a_meta:
            sync_doc_identifiers(store, own, did, str(a_meta[(own, did)].get("title") or ""), a_chunks.get((own, did)) or [])
        else:
            delete_target_identifiers(store, own, did, kind="doc")

    for label, (kind, pk) in _identifier_node_specs().items():
        b_rows = {
            (str(r.get("owner_id") or ""), pkns.strip(str(r.get(pk) or ""))): r
            for r in (before.get("nodes") or {}).get(label) or []
        }
        a_rows = {
            (str(r.get("owner_id") or ""), pkns.strip(str(r.get(pk) or ""))): r
            for r in (after.get("nodes") or {}).get(label) or []
        }
        for own, nid in set(b_rows) | set(a_rows):
            if not own or not nid or b_rows.get((own, nid)) == a_rows.get((own, nid)):
                continue
            if (own, nid) in a_rows:
                row = a_rows[(own, nid)]
                sync_node_identifiers(
                    store, own, kind, nid,
                    title=str(row.get("title") or ""),
                    props=row.get("props"),
                    one_liner=str(row.get("one_liner") or ""),
                    summary=str(row.get("summary") or ""),
                )
            else:
                delete_target_identifiers(store, own, nid, kind=kind)


def sync_conversion_manifest(store, manifest_path, *, source: str, target: str) -> None:
    if not hasattr(store, "run"):
        return
    if hasattr(store, "table_names") and "_IdentifierIndex" not in (store.table_names() or ()):
        return
    from .topic_batch_manifest import instructions

    nspecs = _identifier_node_specs()
    doc_ids: set[str] = set()
    node_ids: dict[str, set[str]] = {lbl: set() for lbl in nspecs}
    for _, item in instructions(manifest_path):
        if item.get("kind") != "node":
            continue
        label = item.get("label")
        old_l = pkns.strip(str(item.get("old") or ""))
        new_l = pkns.strip(str(item.get("new") or ""))
        if label == "_DocMeta":
            for v in (old_l, new_l):
                if v:
                    doc_ids.add(v)
        elif label == "Chunk":
            for v in (old_l, new_l):
                if "#" in v:
                    doc_ids.add(v.rsplit("#", 1)[0])
        elif label in nspecs:
            for v in (old_l, new_l):
                if v:
                    node_ids[label].add(v)

    if doc_ids:
        dlist = sorted(doc_ids)
        src_docs = set()
        if source:
            rows = store.run(
                "MATCH (d:_DocMeta) WHERE d.doc_id IN $ids AND d.owner_id = $o RETURN d.doc_id AS doc_id",
                {"ids": pkns.keys(source, dlist), "o": source}, raw=True,
            ) or []
            src_docs = {pkns.strip(str(r.get("doc_id") or "")) for r in rows}
            for did in dlist:
                if did not in src_docs:
                    delete_target_identifiers(store, source, did, kind="doc")
        if target:
            t_meta = store.run(
                "MATCH (d:_DocMeta) WHERE d.doc_id IN $ids AND d.owner_id = $o RETURN d.doc_id AS doc_id, d.title AS title",
                {"ids": pkns.keys(target, dlist), "o": target}, raw=True,
            ) or []
            t_crows = store.run(
                "MATCH (c:Chunk) WHERE c.doc_id IN $ids AND c.owner_id = $o "
                "RETURN c.doc_id AS doc_id, c.chunk_id AS chunk_id, c.chunk_index AS idx, "
                "c.section_title AS section_title, c.text AS text",
                {"ids": pkns.keys(target, dlist), "o": target}, raw=True,
            ) or []
            by_doc: dict[str, list[dict]] = {}
            for cr in t_crows:
                did = pkns.strip(str(cr.get("doc_id") or ""))
                c_item = dict(cr)
                c_item["chunk_id"] = pkns.strip(str(cr.get("chunk_id") or ""))
                c_item["index"] = cr.get("idx", 0)
                by_doc.setdefault(did, []).append(c_item)
            for dr in t_meta:
                did = pkns.strip(str(dr.get("doc_id") or ""))
                if not did:
                    continue
                crows = by_doc.get(did, [])
                crows.sort(key=lambda r: int(r.get("index") or 0))
                sync_doc_identifiers(store, target, did, str(dr.get("title") or ""), crows)

    for label, ids in node_ids.items():
        if not ids:
            continue
        kind, pk = nspecs[label]
        extra = (
            "n.one_liner AS one_liner, '' AS summary, n.props AS props" if label == "Concept"
            else "'' AS one_liner, n.summary AS summary, n.props AS props" if label == "Episode"
            else "'' AS one_liner, '' AS summary, n.props AS props"
        )
        lids = sorted(ids)
        if source:
            s_keys = [pkns.key(source, x) for x in lids]
            s_rows = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} IN $ids AND n.owner_id = $o RETURN n.{pk} AS id",
                {"ids": s_keys, "o": source}, raw=True,
            ) or []
            still = {pkns.strip(str(r.get("id") or "")) for r in s_rows}
            for nid in lids:
                if nid not in still:
                    delete_target_identifiers(store, source, nid, kind=kind)
        if target:
            t_keys = [pkns.key(target, x) for x in lids]
            t_rows = store.run(
                f"MATCH (n:{label}) WHERE n.{pk} IN $ids AND n.owner_id = $o "
                f"RETURN n.{pk} AS id, n.title AS title, {extra}",
                {"ids": t_keys, "o": target}, raw=True,
            ) or []
            for r in t_rows:
                nid = pkns.strip(str(r.get("id") or ""))
                if nid:
                    sync_node_identifiers(
                        store, target, kind, nid,
                        title=str(r.get("title") or ""),
                        props=r.get("props"),
                        one_liner=str(r.get("one_liner") or ""),
                        summary=str(r.get("summary") or ""),
                    )
