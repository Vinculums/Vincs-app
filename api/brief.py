# -*- coding: utf-8 -*-
from __future__ import annotations

import math
import re
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

from store import envflag, pkns, querybase
from store.backend import open_store
from store.config import load_config
from store.querybase import (
    DOC_MIRROR_PREFIX,
    doc_id_of,
    holds_during,
    mirror_id,
    time_scope,
    validity_state,
)
from vinc_rag import excerpt as _excerpt
from vinc_rag import retrieval as _retrieval
from vinc_rag.retrieval import UNSTAMPED_RUNTIME_NOTE

from .node_body import BODY_KEYS, pick_body, prop_body
from .node_read import node_context, search
from .query_base import _seed_table


_BRIEF_TOP_K = 10
_BRIEF_RESOLVE_N = 5

_V3_MU = [0.4890195805011388, 0.02600471254428717, 0.2799710249909453, 4.690329590727997, 0.22764569427916043,
          0.7576964867801521, 0.4469395146685983, 0.04225958312205718, 0.4878007591914889, 0.32560666425208257,
          1.932633103947845, 1.4154291923216227, 0.3487029348902844, 0.9974646867077146]
_V3_SD = [0.05659572299459152, 0.02600220280012217, 0.44898468910915157, 4.776808934344869, 0.30744768971516356,
          1.2894831272731022, 2.7083567306240948, 0.05636093631911328, 0.15418905886504955, 0.468601072751569,
          2.5222996592202773, 1.6853656409255495, 0.4304271895055913, 0.050288026202780646]
_V3_W = [0.4862374491844391, 1.062161570947516, -0.12316389848275623, -0.37911250114801065, 0.25814693177986686,
         -0.38898580913481623, 0.027189152410250123, 0.8091480763571104, -0.5459152296028742, 0.2354164923841601,
         -0.1228823968080043, 0.35268237679848913, 0.09248826361012848, 0.1539361828003368, -0.02308750100000047]
_V3_T = 0.5397
_BRIEF_CANDIDATES = 5
_BRIEF_BODY_KEYS = BODY_KEYS
_BRIEF_FALLTHROUGH = 3


_BRIEF_ID_RE = re.compile(
    r"\b(?:concept|record|decision|episode):[^\W_](?:[\w.-]*[^\W_])?")
_BRIEF_ID_ASCII_RE = re.compile(
    r"(?:concept|record|decision|episode):[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_BRIEF_OPEN_ID_RE = re.compile(r"(?<![\w/.:-])([A-Za-z][\w-]*):[^\W_](?:[\w.-]*[^\W_])?")
_BRIEF_NOT_OPEN = frozenset(("concept", "record", "decision", "episode", "domain",
                             "bridge", "http", "https", "ftp", "mailto", "file", "urn"))


def _brief_query_ids(query: str, cap: int = _BRIEF_FALLTHROUGH) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    mentions = 0
    for m in _BRIEF_ID_RE.findall(query or ""):
        a = _BRIEF_ID_ASCII_RE.match(m)
        new = [c for c in dict.fromkeys((m, a.group(0) if a else ""))
               if c and c not in seen]
        if not new:
            continue
        if mentions >= cap:
            break
        mentions += 1
        seen.update(new)
        out.extend(new)
    return out


def _append_partial(target: dict, *, arm: str, exc: BaseException | None = None, owner: str,
                    logged: set[tuple[str, str]] | None = None,
                    error: str = "", detail: str = "") -> None:
    from store import arm_errors
    kind = error or (arm_errors.error_kind(exc) if exc is not None else "store_error")
    text = detail or (f"{type(exc).__name__}: {exc}" if exc is not None else kind)
    target["partial"] = True
    prev = str(target.get("partial_note") or "").strip()
    note = f"{arm} failed ({kind}: {exc})" if exc is not None else f"{arm} failed ({text})"
    parts = [p for p in prev.split("; ") if p] if prev else []
    if note not in parts:
        parts.append(note)
    target["partial_note"] = "; ".join(parts)
    entries = target.setdefault("degraded_arms", [])
    arm_errors.record_degraded(entries, arm=arm, error=kind, detail=text,
                               owner=owner, logged=logged)


def _brief_entity_ids(store, query: str, *, owner: str,
                      cap: int = _BRIEF_FALLTHROUGH,
                      errors: list[BaseException] | None = None) -> list[str]:
    cands = []
    for m in _BRIEF_OPEN_ID_RE.finditer(query or ""):
        if m.group(1).lower() not in _BRIEF_NOT_OPEN and m.group(0) not in cands:
            cands.append(m.group(0))
        if len(cands) >= cap:
            break
    if not cands:
        return []
    try:
        rows = store.run("MATCH (n:Entity) WHERE n.entity_id IN $ids AND n.owner_id = $owner "
                         "RETURN n.entity_id AS id",
                         {"ids": pkns.keys(owner, cands), "owner": owner}) or []
    except Exception as exc:
        if errors is not None:
            errors.append(exc)
        return []
    found = {pkns.strip(str(r.get("id") or "")) for r in rows}
    return [c for c in cands if c in found]


def brief_reads_by_id(query: str) -> bool:
    return bool(_brief_query_ids(query))


def _brief_material(base: dict, cand: dict, ctx: dict) -> dict:
    nid = str(cand.get("id") or "")
    base["node"] = {"id": nid, "cite_id": nid,
                    "title": ctx.get("title") or cand.get("title") or nid,
                    "domain": cand.get("domain") or ctx.get("domain") or "",
                    "kind": ctx.get("node_kind") or cand.get("kind") or "",
                    "valid_from": ctx.get("valid_from") or "",
                    "valid_until": ctx.get("valid_until") or "",
                    "validity": ctx.get("validity") or "current",
                    "superseded_by": ctx.get("superseded_by") or ""}
    from store.search_temporal import authorship, stamp
    stamp(base["node"], ctx)
    if "temporal" in ctx:
        base["node"]["temporal"] = cand.get("temporal") or ctx["temporal"]
    base["node"]["validity_basis"] = "legacy_visibility"
    base["node"]["claim_validity"] = base["node"]["temporal"]["validity"]
    for key in ("created_at", "updated_at", "content_time", "temporal_error"):
        if key in ctx:
            base["node"][key] = ctx[key]
    base["node"].update(authorship(ctx.get("props")) or authorship(cand))
    claim = base["node"]["claim_validity"]
    if claim in ("historical", "future"):
        _sb = base["node"]["superseded_by"] or str(
            (base["node"].get("temporal") or {}).get("superseded_by") or "")
        base.setdefault("validity_note",
                        f"this claim is {claim}, not current"
                        + (f"; superseded by {_sb}" if _sb else ""))
    body = _brief_body(ctx)
    base["one_liner"] = body["text"]
    base["body_src"] = body["src"]
    base["body_cite"] = body["cite"]
    base["excerpts"] = list(ctx.get("excerpts") or [])
    links = ctx.get("links") if isinstance(ctx.get("links"), dict) else {}
    items = list(links.get("items") or [])
    items = [{**item, "cite_id": item.get("id") or None} for item in items]
    items.sort(key=lambda it: (it.get("confidence") is None,
                               -float(it.get("confidence") or 0.0),
                               0 if it.get("evidence") else 1))
    base["links"] = {**links, "items": items}
    base["grounds"] = _brief_grounds(nid, base["excerpts"], items)
    base["cite_grounds"] = sorted({nid} | {
        row["cite_id"] for row in base["excerpts"] + items if row.get("cite_id")})
    if ctx.get("citation_error"):
        base["citation_error"] = ctx["citation_error"]
    why = []
    if ctx.get("error"):
        why.append(f"reading around the node failed: {ctx['error']}; "
                   "excerpts and links may be missing")
    if ctx.get("excerpt_error"):
        why.append(f"excerpts could not be searched: {ctx['excerpt_error']}")
    if links.get("executed") is False:
        why.append("links could not be read, so an empty list does not mean "
                   "the node has no relations")
    if why:
        base["partial"] = True
        prev = str(base.get("partial_note") or "").strip()
        parts = [p for p in prev.split("; ") if p] if prev else []
        for item in why:
            if item not in parts:
                parts.append(item)
        base["partial_note"] = "; ".join(parts)
    return base


def _brief_int(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _brief_norm(s) -> str:
    return str(s or "").strip().lower()


_STRICT_MARGIN = 2


_SEM_PROMOTE = 0.10

_SEM_PROMOTE_XLANG = 0.06

_HANGUL = re.compile("[가-힣]")


def retrieval_switches() -> dict:
    from vinc_rag import colbert as _colbert
    return {"VINC_NODE_COLBERT": "on" if _colbert.rescore_on() else "off",
            "VINC_BRIEF_RULE": _brief_rule()}


def _brief_token_decisive(top: dict, second: dict) -> bool:
    margin = _STRICT_MARGIN
    return _brief_int(top.get("hit_tokens")) > 0 and (
        _brief_int(top.get("hit_tokens")) - _brief_int(second.get("hit_tokens")) >= margin
        or _brief_int(top.get("title_tokens"))
        - _brief_int(second.get("title_tokens")) >= margin)


def _brief_hidden_ties(query: str, top: dict, hidden) -> bool:
    h_hit = _brief_int(hidden[0]) if len(hidden) > 0 else 0
    h_title = _brief_int(hidden[1]) if len(hidden) > 1 else 0
    if _brief_norm(top.get("title")) == _brief_norm(query):
        return (h_hit >= _brief_int(top.get("hit_tokens"))
                and h_title >= _brief_int(top.get("title_tokens")))
    return not _brief_token_decisive(top, {"hit_tokens": h_hit, "title_tokens": h_title})


def _brief_semantic_tie_clear(picked: list[dict], res: dict) -> bool:
    if len(picked) < 2 or _brief_token_decisive(picked[0], picked[1]):
        return False
    top = picked[0]
    try:
        top_d = float(top.get("distance"))
    except (TypeError, ValueError):
        return False
    dropped = res.get("validity_best_dropped_distance")
    if dropped is None:
        return True
    try:
        return float(dropped) - top_d >= _SEM_PROMOTE
    except (TypeError, ValueError):
        return False


_RANK_FN: ContextVar[Callable[[list[dict]], list[dict]] | None] = ContextVar("brief_rank_fn", default=None)


class RankOverride:
    def __init__(self, rank_fn: Callable[[list[dict]], list[dict]]):
        self.rank_fn = rank_fn
        self._token = None

    def __enter__(self):
        self._token = _RANK_FN.set(self.rank_fn)
        return self

    def __exit__(self, *exc):
        _RANK_FN.reset(self._token)
        return False


def brief_knobs() -> dict:
    return {"strict": True, "strict_margin": _STRICT_MARGIN,
            "sem_promote": True, "rule": _brief_rule()}


def _brief_rank(rows: list[dict]) -> list[dict]:
    override = _RANK_FN.get()
    if override is not None:
        return list(override(rows))
    return sorted(rows, key=lambda h: (
        -1 if h.get("sem_decisive") else 0,
        -len(h.get("arms") or []),
        -_brief_int(h.get("hit_tokens")),
        -_brief_int(h.get("title_tokens"))))


def _brief_rule() -> str:
    return envflag.one_of("VINC_BRIEF_RULE", tuple(_BRIEF_RULES), "production")


def _brief_learned_features(query: str, hits: list[dict]) -> list[float] | None:
    if not hits or "colbert" not in hits[0]:
        return None
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0  # noqa: E731
    h1, h2 = hits[0], (hits[1] if len(hits) > 1 else {})
    s1, s2 = num(h1.get("colbert")), (num(h2.get("colbert")) if h2 else 0.0)
    rank = int(h1.get("prod_rank") or 21)
    return [s1, s1 - s2, float(rank == 1), float(rank),
            num(h1.get("hit_tokens")) / max(num(h1.get("token_total")), 1.0),
            num(h1.get("title_tokens")), num(h1.get("hit_tokens")) - num(h2.get("hit_tokens")),
            num(h1.get("sem_lead")), num(h1.get("distance")) if h1.get("distance") is not None else 1.0,
            float(bool(_HANGUL.search(query or "")))]


def _brief_v3_prod_head(hits: list[dict]) -> list[dict]:
    return sorted(hits, key=lambda h: h.get("prod_rank") or 99)[:_BRIEF_RESOLVE_N]


def _brief_v3_features(query: str, hits: list[dict], res: dict) -> list[float] | None:
    a = _brief_learned_features(query, hits)
    if a is None:
        return None
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
    pick = hits[0]
    hb = res.get("validity_best_dropped") or [0, 0]
    d, hd = num(pick.get("distance")), num(res.get("validity_best_dropped_distance"))
    return a + [_brief_int(hb[0] if hb else 0) - _brief_int(pick.get("hit_tokens")),
                _brief_int(hb[1] if len(hb) > 1 else 0) - _brief_int(pick.get("title_tokens")),
                (hd - d) if (d is not None and hd is not None) else 1.0,
                float(bool(res.get("validity_filtered")))]


def _brief_v3_p(x: list[float]) -> float:
    z = sum(((xi - m) / sd) * w for xi, m, sd, w in zip(x, _V3_MU, _V3_SD, _V3_W)) + _V3_W[-1]
    return 1.0 / (1.0 + math.exp(-z))


def _brief_resolve_v3(query: str, hits: list[dict], res: dict) -> tuple[str, list[dict], float | None]:
    x = _brief_v3_features(query, hits, res)
    if x is None:
        return "choose", list(hits), None
    norm = lambda t: " ".join((t or "").strip().lower().split())  # noqa: E731
    named = [h for h in hits if norm(h.get("title")) == norm(query)]
    p = _brief_v3_p(x)
    if len(named) == 1:
        return "resolved", named, p
    return ("resolved", [hits[0]], p) if p >= _V3_T else ("choose", list(hits), p)


def _brief_list_rank(rows: list[dict]) -> list[dict]:
    def dist(h):
        d = h.get("distance")
        return d if isinstance(d, (int, float)) and not isinstance(d, bool) else float("inf")

    return sorted(rows, key=lambda h: (-1 if h.get("sem_decisive") else 0, dist(h)))


def _brief_mirror_text(store, owner, hit: dict) -> str | None:
    from . import node_mirror
    rows = store.run("MATCH (n:NodeVec) WHERE n.vec_id = $v RETURN n.text AS t LIMIT 1",
                     {"v": node_mirror.vec_id(owner or "", str(hit.get("id") or ""))}) or []
    return (rows[0].get("t") or None) if rows else None


def _brief_xlang_lead(query: str, top: dict, mirror_text=None) -> bool:
    asked_korean = bool(_HANGUL.search(query or ""))
    if not asked_korean:
        return True
    text = None
    if mirror_text is not None:
        try:
            text = mirror_text(top)
        except Exception:
            text = None
    return asked_korean != bool(_HANGUL.search(text or str(top.get("title") or "")))


def _brief_resolve(query: str, hits: list[dict],
                   mirror_text=None) -> tuple[str, list[dict]]:
    rows = [h for h in hits if isinstance(h, dict) and h.get("id")]
    if not rows:
        return "none", []
    q = _brief_norm(query)
    named = [h for h in rows if _brief_norm(h.get("title")) == q]
    if len(named) == 1:
        return "resolved", named
    if named:
        return "choose", _brief_rank(named)[:_brief_expose_n()]
    if len(rows) == 1:
        return ("resolved" if _brief_int(rows[0].get("hit_tokens")) > 0
                else "choose"), rows
    ranked = _brief_rank(rows)
    top, second = ranked[0], ranked[1]
    decisive = _brief_token_decisive(top, second)
    lead = top.get("sem_lead")
    promoted = (not decisive
                and isinstance(lead, (int, float)) and lead >= _SEM_PROMOTE)
    if (not decisive and not promoted
            and isinstance(lead, (int, float)) and lead >= _SEM_PROMOTE_XLANG
            and _brief_xlang_lead(query, top, mirror_text)):
        promoted = True
    return (("resolved", ranked) if decisive or promoted
            else ("choose", ranked[:_brief_expose_n()]))


@dataclass(frozen=True)
class _BriefRule:
    uses_colbert: bool
    needs_rescore: bool
    abstain_hits: Callable[[list[dict]], list[dict]]
    resolve: Callable[[str, dict, Callable | None], tuple[str, list[dict], dict | None]]
    tie_guard: bool
    list_rank: Callable[[list[dict]], list[dict]]


def _brief_resolve_by_production(query: str, res: dict, mirror_text) -> tuple[str, list[dict], dict | None]:
    status, picked = _brief_resolve(query, res.get("node_hits") or [], mirror_text=mirror_text)
    return status, picked, None


def _brief_resolve_by_v3(query: str, res: dict, mirror_text) -> tuple[str, list[dict], dict | None]:
    status, picked, p = _brief_resolve_v3(query, res.get("node_hits") or [], res)
    return status, picked, {"rule": "v3", "p": None if p is None else round(p, 4)}


_BRIEF_RULES = {
    "production": _BriefRule(
        uses_colbert=False, needs_rescore=False,
        abstain_hits=lambda full: full[:_BRIEF_RESOLVE_N],
        resolve=_brief_resolve_by_production, tie_guard=True, list_rank=_brief_list_rank),
    "v3": _BriefRule(
        uses_colbert=True, needs_rescore=True,
        abstain_hits=_brief_v3_prod_head,
        resolve=_brief_resolve_by_v3, tie_guard=False, list_rank=list),
}


def _brief_rule_in_force(configured: str, rescored: bool) -> str:
    if _BRIEF_RULES[configured].needs_rescore and not rescored:
        return "production"
    return configured


def _brief_body(ctx: dict) -> dict:
    ol = str(ctx.get("one_liner") or "").strip()
    if ol:
        return {"text": ol, "src": "one_liner", "cite": ""}
    _key, text = prop_body(ctx.get("props"))
    if text:
        return {"text": text, "src": "props", "cite": ""}
    for e in ctx.get("excerpts") or []:
        text = str(e.get("excerpt") or "").strip()
        if text:
            where = str(e.get("doc_title") or e.get("doc_id") or "")
            sec = str(e.get("section") or "")
            return {"text": text, "src": "doc",
                    "cite": (where + " · " + sec) if sec else where}
    body = pick_body({}, title=ctx.get("title"))
    return {"text": body["text"], "src": body["src"], "cite": ""}


def _brief_grounds(node_id: str, excerpts: list[dict], items: list[dict]) -> list[str]:
    out = {node_id} if node_id else set()
    out |= {str(e.get("doc_id") or "") for e in excerpts}
    out |= {str(i.get("id") or "") for i in items}
    return sorted(x for x in out if x)


def _brief_pick_chunk(store, chunks: list[dict], *, query: str, query_embedding,
                      top_id: str = "", owner: str | None = None) -> tuple[int, str]:
    ids = [str(c["cid"]) for c in chunks]
    if query_embedding is not None:
        dist = store.chunk_vector_distances(pkns.keys(owner, ids), query_embedding)
        if dist:
            return (min((i for i, cid in enumerate(ids) if cid in dist),
                        key=lambda i: (dist[ids[i]], i)), "vector")
    if top_id and top_id in ids:
        return ids.index(top_id), "rank"
    from store.lexical import find_tokens, lex_tokens
    toks = lex_tokens(query)
    return (max(range(len(chunks)), key=lambda i: (
        len({t for _, t in find_tokens(str(chunks[i].get("text") or ""), toks)}), -i)), "lexical")


def _brief_section(store, *, owner: str, query: str, rows: list[dict],
                   query_embedding, nodes: list[str],
                   errors: list[BaseException] | None = None) -> dict | None:
    top = next((r for r in rows if isinstance(r, dict) and r.get("doc_id")), None)
    if top is None:
        return None
    doc_id = str(top["doc_id"])
    mirror = mirror_id(doc_id)
    if mirror not in nodes:
        return None
    try:
        from store.adapter_common import owner_predicate
        chunks = store.run(
            f"MATCH (c:Chunk) WHERE c.doc_id = $d AND {owner_predicate('c')} "
            "RETURN c.chunk_id AS cid, c.section_title AS sec, c.text AS text "
            "ORDER BY c.chunk_index", {"d": pkns.key(owner, doc_id), "o": owner}) or []
        if not chunks:
            return None
        ids = [str(c["cid"]) for c in chunks]
        at, basis = _brief_pick_chunk(store, chunks, query=query, query_embedding=query_embedding,
                                      top_id=str(top.get("id") or ""), owner=owner)
        lo, hi, text, cut = _excerpt.section_span(chunks, at)
    except Exception as exc:
        if errors is not None:
            errors.append(exc)
        return None
    return {"node_id": mirror, "cite_id": mirror, "doc_id": doc_id,
            "section": str(chunks[at].get("sec") or ""), "chunk_ids": ids[lo:hi + 1],
            "text": text, "truncated": cut, "basis": basis}


def _brief_attach_section(base: dict, store, *, owner: str, query: str, res: dict,
                          query_embedding, nodes: list[str]) -> None:
    errs: list[BaseException] = []
    sec = _brief_section(store, owner=owner, query=query, rows=res.get("rows") or [],
                         query_embedding=query_embedding, nodes=nodes, errors=errs)
    if errs:
        _append_partial(base, arm="section", exc=errs[0], owner=owner)
    if sec is None:
        return
    base["section"] = sec
    for key in ("grounds", "cite_grounds"):
        if key in base and sec["node_id"] not in base[key]:
            base[key] = sorted(set(base[key]) | {sec["node_id"]})


_BRIEF_QUOTES_N = 2
_BRIEF_QUOTE_POOL = 6


def _brief_quote_pool(store, chunks: list[dict], *, owner: str, mode, historical: bool,
                      as_of_scope, known_scope, now: str | None = None) -> list[dict]:
    from store import search_temporal as temporal
    day = now or querybase._today()
    rows = [dict(c) for c in chunks]
    docs = temporal.doc_sources(store, [r.get("doc_id") for r in rows], owner=owner)
    for row in rows:
        temporal.stamp(row, docs.get(row.get("doc_id"), {}), now=day)
    temporal.finish_docs(store, rows, owner=owner, now=day)
    return [r for r in rows
            if temporal.row_visible(r, mode=mode, historical=historical,
                                    scope=as_of_scope, now=day)
            and (known_scope is None or temporal.known_at_state(
                (r.get("temporal") or r).get("created_at"), known_scope) is not False)]


def _brief_node_quotes(store, *, owner: str, node_id: str, query: str,
                       query_embedding, mode=None, historical: bool = False,
                       as_of_scope=None, known_scope=None, now: str | None = None,
                       errors: list[BaseException] | None = None) -> list[dict]:
    try:
        from store.adapter_common import owner_predicate
        if node_id.startswith(DOC_MIRROR_PREFIX):
            chunks = store.run(
                f"MATCH (c:Chunk) WHERE c.doc_id = $d AND {owner_predicate('c')} "
                "RETURN c.chunk_id AS cid, c.doc_id AS doc_id, c.section_title AS sec, "
                "c.text AS text ORDER BY c.chunk_index",
                {"d": pkns.key(owner, doc_id_of(node_id)), "o": owner}) or []
        elif node_id.startswith("concept:"):
            label, pk = _seed_table(node_id)
            if label != "Concept":
                return []
            pool = store.run(
                f"MATCH (ch:Chunk)-[m:MENTIONS]->(c:{label}) "
                f"WHERE c.{pk} = $id AND {owner_predicate('c')} "
                f"AND {owner_predicate('ch')} "
                "RETURN ch.chunk_id AS cid, ch.doc_id AS doc_id "
                "ORDER BY CASE m.method WHEN 'title' THEN 0 WHEN 'stem' THEN 1 ELSE 2 END, "
                "ch.doc_id, ch.chunk_index",
                {"id": pkns.key(owner, node_id), "o": owner}) or []
            pool = _brief_quote_pool(store, pool, owner=owner, mode=mode, historical=historical,
                                     as_of_scope=as_of_scope,
                                     known_scope=known_scope, now=now)[:_BRIEF_QUOTE_POOL]
            if not pool:
                return []
            want = [str(c.get("cid") or "") for c in pool]
            got = {str(r.get("cid") or ""): r for r in store.run(
                "MATCH (ch:Chunk) WHERE ch.chunk_id IN $ids "
                f"AND {owner_predicate('ch')} "
                "RETURN ch.chunk_id AS cid, ch.doc_id AS doc_id, ch.section_title AS sec, "
                "ch.text AS text", {"ids": pkns.keys(owner, want), "o": owner}) or []}
            chunks = [got[c] for c in want if c in got]
        else:
            return []
        if node_id.startswith(DOC_MIRROR_PREFIX):
            chunks = _brief_quote_pool(store, chunks, owner=owner, mode=mode,
                                       historical=historical, as_of_scope=as_of_scope,
                                       known_scope=known_scope, now=now)
        if not chunks:
            return []
        at, _ = _brief_pick_chunk(store, chunks, query=query, query_embedding=query_embedding,
                                  owner=owner)
        pick = chunks[at]
        units = _excerpt.quote_units(str(pick.get("text") or ""), query, n=_BRIEF_QUOTES_N)
        if not units:
            return []
        doc_id = str(pick.get("doc_id") or "")
        title = ""
        for r in store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d "
                           f"AND {owner_predicate('d')} RETURN d.title AS t",
                           {"d": pkns.key(owner, doc_id), "o": owner}) or []:
            title = str(r.get("t") or "")
            break
        return [{"doc_id": doc_id, "source": title or doc_id,
                 "section": str(pick.get("sec") or ""), **u} for u in units]
    except Exception as exc:
        if errors is not None:
            errors.append(exc)
        return []


def _brief_expose_n() -> int:
    return envflag.positive_int("VINC_BRIEF_EXPOSE", _BRIEF_CANDIDATES)


def _brief_candidate_rows(picked: list[dict]) -> list[dict]:
    return [{
        "id": h.get("id") or "",
        "cite_id": h.get("id") or None,
        "title": h.get("title") or (h.get("id") or ""),
        "domain": h.get("domain") or "", "kind": h.get("kind") or "",
        "matched_in": h.get("matched_in") or "",
        "hit_tokens": _brief_int(h.get("hit_tokens")),
        "title_tokens": _brief_int(h.get("title_tokens")),
        **{k: h[k] for k in ("temporal", "created_at", "updated_at", "content_time",
                             "valid_from", "valid_until", "validity", "superseded_by") if k in h},
    } for h in picked]


_BRIEF_CHOOSE_EXCERPTS = 2


def _brief_candidate_material(store, cand: dict, *, max_excerpts: int, owner: str, mode,
                              historical: bool, as_of_scope, known_scope,
                              now: str | None = None) -> dict | None:
    cid = str(cand.get("id") or "")
    if not cid:
        return None
    day = now or querybase._today()
    got = node_context(owner=owner, node=cid, limit=max(1, int(max_excerpts)),
                       store=store, now=day)
    if not got.get("executed"):
        return None
    ctx, note = _brief_scope_material({**got, "links": {}}, store, {}, owner=owner, mode=mode,
                                      historical=historical, as_of_scope=as_of_scope,
                                      known_scope=known_scope, now=day)
    ctx["excerpts"] = list(ctx.get("excerpts") or [])[:min(_BRIEF_CHOOSE_EXCERPTS,
                                                          max(0, int(max_excerpts)))]
    body = _brief_body(ctx)
    out = {"candidate": cid, "cite_id": cid, "one_liner": body["text"],
           "body_src": body["src"], "body_cite": body["cite"], "excerpts": ctx["excerpts"]}
    if note:
        out["validity_note"] = note
    why = [f"reading around the node failed: {got['error']}" if got.get("error") else "",
           f"excerpts could not be searched: {got['excerpt_error']}"
           if got.get("excerpt_error") else ""]
    if any(why):
        out["partial"] = True
        out["partial_note"] = "; ".join(w for w in why if w)
    return out


_BRIEF_SEMANTIC_NONE_DISTANCE = 0.42970955319294174


def _brief_semantic_none(res: dict) -> bool:
    hits = res.get("node_hits") or []
    if not hits or any(res.get(k) for k in (
            "error", "node_error", "vector_rebuilding")):
        return False
    note = str(res.get("vector_note") or "")
    if note.replace(UNSTAMPED_RUNTIME_NOTE, "").strip("; "):
        return False
    if res.get("encoder_runtime_warning") and note != UNSTAMPED_RUNTIME_NOTE:
        return False
    if any(type(h.get("hit_tokens")) is not int or h["hit_tokens"] != 0
           for h in hits):
        return False
    if any(set(h.get("arms") or []) != {"semantic"} for h in hits):
        return False
    distances = [h.get("distance") for h in hits]
    if any(type(d) not in (int, float) or not math.isfinite(d)
           or not 0.0 <= d <= 2.0 for d in distances):
        return False
    return min(distances) > _BRIEF_SEMANTIC_NONE_DISTANCE


def _brief_current_uncertain(store, *, owner: str, answer: dict, hits: list[dict]) -> bool:
    from store import search_temporal as temporal

    def shaky(h: dict) -> bool:
        t = h.get("temporal") or {}
        return (t.get("validity") == "unknown"
                or t.get("claim_status") in ("conflict", "cycle", "unknown"))

    if shaky(answer):
        return True
    rest = [h for h in hits if isinstance(h, dict) and h.get("id")
            and h.get("id") != answer.get("id")]
    if not rest:
        return False
    try:
        sources = temporal.node_sources(store, [answer.get("id")] + [h["id"] for h in rest],
                                        owner=owner)
    except Exception:
        return True
    key = temporal.claim_key(sources.get(answer.get("id"), {}))
    if key is None:
        return False
    return any(shaky(h) for h in rest
               if temporal.claim_key(sources.get(h["id"], {})) == key)


def _brief_holds(ctx: dict, scope) -> bool:
    from store.search_temporal import overlaps_scope
    t = ctx.get("temporal") or ctx
    if (ctx.get("node_kind") or ctx.get("kind")) == "episode":
        return holds_during(t.get("content_time") or "", "", scope)
    return overlaps_scope(t.get("valid_from"), t.get("valid_until"), scope)


def _brief_known(row: dict, known_scope) -> bool | None:
    from store import search_temporal as temporal
    return temporal.known_at_state((row.get("temporal") or row).get("created_at"), known_scope)


def _brief_excerpt_kept(row: dict, *, mode, historical: bool, as_of_scope,
                        now: str | None = None) -> bool:
    from store import search_temporal as temporal
    return temporal.row_visible(row, mode=mode, historical=historical,
                                scope=as_of_scope, now=now)


def _brief_scope_material(ctx: dict, store, base: dict, *, owner: str, mode,
                          historical: bool, as_of_scope, known_scope,
                          now: str | None = None,
                          known_tracker: dict | None = None) -> tuple[dict, str]:
    ctx = dict(ctx)
    day = now or querybase._today()
    hidden_validity = hidden_known = 0
    unknown: set[str] = set()
    kept = []
    for row in ctx.get("excerpts") or []:
        if not _brief_excerpt_kept(row, mode=mode, historical=historical,
                                   as_of_scope=as_of_scope, now=day):
            hidden_validity += 1
            continue
        if known_scope is not None:
            known = _brief_known(row, known_scope)
            if known is None:
                unknown.add("doc:" + str(row.get("doc_id") or ""))
            elif not known:
                hidden_known += 1
                continue
        kept.append(row)
    ctx["excerpts"] = kept
    links = ctx.get("links")
    if (isinstance(links, dict) and links.get("items")
            and (as_of_scope is not None or known_scope is not None)):
        from . import temporal_read
        gate = temporal_read.Gate(store, [i.get("id") for i in links["items"]], owner=owner,
                                  as_of_scope=as_of_scope, known_scope=known_scope)
        links = dict(links)
        items = []
        for item in links["items"]:
            if gate.keep(item.get("id")):
                items.append(item)
                continue
            d = item.get("dir")
            if d == "att":
                links["attached"] = int(links.get("attached") or 0) - 1
            elif d in ("out", "in"):
                links[d] = int(links.get(d) or 0) - 1
                links["degree"] = int(links.get("degree") or 0) - 1
            links["total"] = int(links.get("total") or 0) - 1
        links["items"] = items
        ctx["links"] = links
        hidden_validity += gate.hidden_validity
        hidden_known += gate.hidden_known
        unknown |= gate.unknown_known
        if known_tracker is not None:
            known_tracker["hidden"].update(gate.hidden_known_ids)
    if known_tracker is not None:
        known_tracker["unknown"].update(unknown)
    note = ""
    if hidden_validity:
        base["validity_filtered"] = int(base.get("validity_filtered") or 0) + hidden_validity
        note = ("hid excerpts or relations outside the requested time scope"
                if as_of_scope is not None or mode == "current" else
                "hid excerpts of documents whose validity ended; "
                "pass historical=true to include them")
    if known_scope is not None:
        base["known_at_filtered"] = int(base.get("known_at_filtered") or 0) + hidden_known
        base["known_at_unknown"] = int(base.get("known_at_unknown") or 0) + len(unknown)
    return ctx, note


def _brief_answer(base: dict, cand: dict, ctx: dict, store, *, owner: str, mode,
                  historical: bool, as_of_scope, known_scope,
                  now: str | None = None) -> dict:
    raw = ctx
    day = now or querybase._today()
    tracker = {"hidden": set(), "unknown": set()}
    ctx, note = _brief_scope_material(ctx, store, base, owner=owner, mode=mode,
                                      historical=historical, as_of_scope=as_of_scope,
                                      known_scope=known_scope, now=day,
                                      known_tracker=tracker)
    out = _brief_material(base, cand, ctx)
    if note:
        out.setdefault("validity_note", note)
    if ctx.get("node_kind") == "entity":
        seen = ctx if (as_of_scope is not None or known_scope is not None) else raw
        extra_hidden: set[str] = set()
        extra_unknown: set[str] = set()
        tc_errs: list[tuple[str, str]] = []
        try:
            block = _brief_type_context(
                store, owner=owner, ctx=seen, as_of_scope=as_of_scope,
                known_scope=known_scope, known_hidden=extra_hidden,
                known_unknown=extra_unknown, now=day, errors=tc_errs)
            if block is not None:
                out["type_context"] = block
            if tc_errs:
                tc_logged: set[tuple[str, str]] = set()
                for ek, ed in tc_errs:
                    _append_partial(out, arm="type_context", owner=owner,
                                    error=ek, detail=ed, logged=tc_logged)
        except Exception as exc:
            _append_partial(out, arm="type_context", exc=exc, owner=owner)
        try:
            force = _brief_decisions_in_force(
                store, owner=owner, ctx=seen, as_of_scope=as_of_scope,
                known_scope=known_scope, known_hidden=extra_hidden,
                known_unknown=extra_unknown, entity=str(cand.get("id") or ""))
            if force is not None:
                out["decisions_in_force"] = force
        except Exception as exc:
            _append_partial(out, arm="decisions_in_force", exc=exc, owner=owner)
        if known_scope is not None:
            new_hidden = extra_hidden - tracker["hidden"]
            new_unknown = extra_unknown - tracker["unknown"]
            if new_hidden:
                out["known_at_filtered"] = int(out.get("known_at_filtered") or 0) + len(new_hidden)
            if new_unknown:
                out["known_at_unknown"] = int(out.get("known_at_unknown") or 0) + len(new_unknown)
    return out


def _brief_link_order(it: dict) -> tuple:
    return (it.get("confidence") is None, -float(it.get("confidence") or 0.0),
            0 if it.get("evidence") else 1)


_BRIEF_TYPE_CONCEPTS = 20
_BRIEF_TYPE_DECISION_READS = 40


def _brief_decision_holds(temporal: dict, as_of_scope) -> bool:
    from store import search_temporal
    return search_temporal.decision_in_force(temporal, as_of_scope=as_of_scope)


def _brief_type_context(store, *, owner: str, ctx: dict, as_of_scope=None,
                        known_scope=None, known_hidden: set[str] | None = None,
                        known_unknown: set[str] | None = None,
                        now: str | None = None,
                        errors: list[tuple[str, str]] | None = None) -> dict | None:
    got = ctx
    if not got.get("executed") or got.get("node_kind") != "entity":
        return None
    from store import search_temporal
    day = now or querybase._today()
    links = got.get("links") if isinstance(got.get("links"), dict) else {}
    typed = []
    for it in links.get("items") or []:
        if it.get("type") != "TYPED":
            continue
        typed.append({"id": it.get("id") or "", "cite_id": it.get("id") or None,
                      "title": it.get("title") or it.get("id") or "",
                      "kind": _seed_table(str(it.get("id") or ""))[0].lower(),
                      "type": it.get("subtype") or "", "dir": it.get("dir") or "",
                      "evidence": bool(it.get("evidence")),
                      "evidence_text": it.get("evidence_text") or "",
                      "confidence": it.get("confidence")})
    concepts = [t["id"] for t in typed if t["dir"] == "out" and t["kind"] == "concept"]
    from store import entity_types as _et
    from . import type_contract as _tc
    prop_concepts = [_tc.type_id(tname) for tname in _et.members(got.get("types"), got.get("entity_type") or "")]
    entity_type = got.get("entity_type") or ctx.get("entity_type") or ""
    if known_scope is not None and prop_concepts:
        from . import temporal_read
        tgate = temporal_read.Gate(store, prop_concepts, owner=owner,
                                   as_of_scope=as_of_scope, known_scope=known_scope)
        kept_props = [cid for cid in prop_concepts if tgate.keep(cid)]
        if known_hidden is not None:
            known_hidden.update(tgate.hidden_known_ids)
        if known_unknown is not None:
            known_unknown.update(tgate.unknown_known)
        if entity_type and _tc.type_id(entity_type) in tgate.hidden_known_ids:
            entity_type = ""
        prop_concepts = kept_props
    concepts.extend(prop_concepts)
    concepts = list(dict.fromkeys(concepts))[:_BRIEF_TYPE_CONCEPTS]
    seen: set[str] = set()
    found: list[dict] = []
    partial = links.get("executed") is False
    for cid in concepts:
        cctx = node_context(owner=owner, node=cid, limit=1, with_evidence=True,
                            store=store, now=day)
        clinks = cctx.get("links") if isinstance(cctx.get("links"), dict) else {}
        if not cctx.get("executed") or clinks.get("executed") is False:
            partial = True
            err_text = str(cctx.get("error") or clinks.get("error") or "")
            if errors is not None and (err_text or cctx.get("status") == "query_failed"
                                       or clinks.get("executed") is False):
                ek = err_text.split(":", 1)[0].strip() if ":" in err_text else (cctx.get("status") or "store_error")
                errors.append((ek, err_text or str(cctx.get("note") or f"failed reading {cid}")))
            continue
        for it in clinks.get("items") or []:
            did = str(it.get("id") or "")
            if (it.get("type") != "ABOUT" or it.get("dir") != "in" or did in seen
                    or _seed_table(did)[0] != "Decision"):
                continue
            if len(seen) >= _BRIEF_TYPE_DECISION_READS:
                partial = True
                break
            seen.add(did)
            dctx = node_context(owner=owner, node=did, limit=1, store=store, now=day)
            temporal = dctx.get("temporal") or {}
            if not dctx.get("executed"):
                if dctx.get("error") or dctx.get("status") == "query_failed":
                    partial = True
                    if errors is not None:
                        err_text = str(dctx.get("error") or dctx.get("note") or f"failed reading {did}")
                        ek = err_text.split(":", 1)[0].strip() if ":" in err_text else "query_failed"
                        errors.append((ek, err_text))
                continue
            if not _brief_decision_holds(temporal, as_of_scope):
                continue
            if known_scope is not None:
                kst = search_temporal.known_at_state(temporal.get("created_at"), known_scope)
                if kst is None:
                    if known_unknown is not None:
                        known_unknown.add(did)
                elif not kst:
                    if known_hidden is not None:
                        known_hidden.add(did)
                    continue
            found.append({"id": did, "cite_id": did,
                          "title": dctx.get("title") or it.get("title") or did,
                          "about": cid, "evidence": bool(it.get("evidence")),
                          "evidence_text": it.get("evidence_text") or "",
                          "confidence": it.get("confidence"),
                          "valid_from": dctx.get("valid_from") or "",
                          "validity": temporal.get("validity") or ""})
    found.sort(key=_brief_link_order)
    out = {"entity_type": entity_type,
           "typed": typed, "decisions": found[:5],
           "decisions_total": len(found)}
    if partial:
        out["partial"] = True
    return out


_BRIEF_FORCE_TYPES = 60
_BRIEF_FORCE_ROWS = 200


def _brief_force_text(props: dict, title: str) -> str:
    raw = props.get("statement") or title or ""
    return " ".join(str(raw).lower().split())


def _brief_force_rule(props: dict) -> str:
    raw = props.get("rule")
    return raw.strip().lower() if isinstance(raw, str) else ""


def _brief_force_same_rule(a: dict, b: dict) -> bool:
    return bool(a["rule"]) and a["rule"] == b["rule"] and bool(set(a["subjects"]) & set(b["subjects"]))


def _brief_force_rows(store, owner: str, reach: list[str], entity: str) -> tuple[list[dict], dict, bool]:
    from . import type_contract as tc
    cols = ("d.decision_id AS d, d.title AS t, d.props AS p, "
            "d.valid_from_date AS vf, d.valid_until_date AS vu, d.created AS created")
    n = _BRIEF_FORCE_ROWS + 1
    rows = (store.run("MATCH (d:Decision)-[:ABOUT]->(c:Concept) WHERE d.owner_id = $o AND c.owner_id = $o "
                      f"AND c.concept_id IN $ids RETURN c.concept_id AS c, {cols} LIMIT $n",
                      {"o": owner, "ids": pkns.keys(owner, list(reach)), "n": n}) or []) if reach else []
    own = (store.run("MATCH (d:Decision)-[r:TYPED]->(e:Entity) WHERE d.owner_id = $o AND e.owner_id = $o "
                     f"AND e.entity_id = $e AND r.type = 'about' RETURN {cols} LIMIT $n",
                     {"o": owner, "e": pkns.key(owner, entity), "n": n}) or []) if entity else []
    partial = len(rows) > _BRIEF_FORCE_ROWS or len(own) > _BRIEF_FORCE_ROWS
    rows = [{**r, "c": entity, "own": True} for r in own[:_BRIEF_FORCE_ROWS]] + rows[:_BRIEF_FORCE_ROWS]
    rows = [r for r in rows if not tc.is_type_decision(tc._id(r.get("d")))]
    ids = sorted({tc._id(r.get("d")) for r in rows})
    targets: dict = {}
    if ids:
        for r in store.run("MATCH (d:Decision)-[:ABOUT]->(s:Concept) WHERE d.owner_id = $o AND s.owner_id = $o "
                           "AND d.decision_id IN $ids RETURN d.decision_id AS d, s.concept_id AS s",
                           {"o": owner, "ids": pkns.keys(owner, ids)}) or []:
            targets.setdefault(tc._id(r.get("d")), set()).add(tc._id(r.get("s")))
    return rows, targets, partial


def _brief_decisions_in_force(store, *, owner: str, ctx: dict, as_of_scope=None,
                              known_scope=None, known_hidden: set[str] | None = None,
                              known_unknown: set[str] | None = None,
                              entity: str = "") -> dict | None:
    if not ctx.get("executed") or ctx.get("node_kind") != "entity":
        return None
    from store import search_temporal
    from . import type_cache
    from . import type_contract as tc
    links = ctx.get("links") if isinstance(ctx.get("links"), dict) else {}
    asserted = {str(it.get("id") or "") for it in links.get("items") or []
                if it.get("type") == "TYPED" and it.get("dir") == "out"
                and tc.is_type_id(str(it.get("id") or ""))}
    prop_asserted: set[str] = set()
    for raw in ctx.get("types") or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        cleaned = raw.strip()
        tid = cleaned if tc.is_type_id(cleaned) else tc.type_id(cleaned)
        if tc.is_type_id(tid):
            prop_asserted.add(tid)
    if known_scope is not None and prop_asserted:
        from . import temporal_read
        tgate = temporal_read.Gate(store, sorted(prop_asserted), owner=owner,
                                   as_of_scope=as_of_scope, known_scope=known_scope)
        prop_asserted = {tid for tid in prop_asserted if tgate.keep(tid)}
        if known_hidden is not None:
            known_hidden.update(tgate.hidden_known_ids)
        if known_unknown is not None:
            known_unknown.update(tgate.unknown_known)
    asserted = sorted(asserted | prop_asserted)
    if not asserted and not entity:
        return None
    day = str(as_of_scope[0])[:10] if as_of_scope is not None else None
    tax = type_cache.taxonomy(store, owner, as_of=day)
    types = [t for t in asserted if t in tax.types]
    up = tax.supertypes
    reach = sorted(set(types).union(*(up.get(t, set()) for t in types)))
    if known_scope is not None and reach:
        from . import temporal_read
        rgate = temporal_read.Gate(store, reach, owner=owner,
                                   as_of_scope=as_of_scope, known_scope=known_scope)
        kept = {tid for tid in reach if rgate.keep(tid)}
        types = [t for t in types if t in kept]
        filtered_parents = {t: set(tax.parents.get(t, ())) & kept for t in kept}
        up = {t: tc.ancestors(filtered_parents, t) for t in kept}
        reach = sorted(set(types).union(*(up.get(t, set()) for t in types)))
        if known_hidden is not None:
            known_hidden.update(rgate.hidden_known_ids)
        if known_unknown is not None:
            known_unknown.update(rgate.unknown_known)
    partial = len(reach) > _BRIEF_FORCE_TYPES
    reach = reach[:_BRIEF_FORCE_TYPES]
    rows, targets, cut = _brief_force_rows(store, owner, reach, entity)
    if not types and not rows:
        return None
    partial = partial or cut
    found: dict = {}
    for r in rows:
        did, via, own = tc._id(r.get("d")), tc._id(r.get("c")), bool(r.get("own"))
        props = tc._validity(tc._props(r.get("p")), r)
        if not search_temporal.interval_visible(
                props.get("valid_from") or None, props.get("valid_until") or None,
                mode="current" if as_of_scope is None else None,
                scope=as_of_scope):
            continue
        if props.get("superseded_by"):
            continue
        if known_scope is not None:
            kst = search_temporal.known_at_state(r.get("created"), known_scope)
            if kst is None:
                if known_unknown is not None:
                    known_unknown.add(did)
            elif not kst:
                if known_hidden is not None:
                    known_hidden.add(did)
                continue
        prev = found.get(did)
        if prev is not None and (prev["_own"] or prev["via"] not in up.get(via, set())):
            continue
        subjects = sorted(s for s in targets.get(did, set()) if not tc.is_type_id(s))
        found[did] = {"id": did, "cite_id": did, "title": r.get("t") or did, "via": via,
                      "inherited": not own and via not in types, "subjects": subjects,
                      "valid_from": props.get("valid_from") or "", "valid_until": props.get("valid_until") or "",
                      "rule": _brief_force_rule(props), "_own": own,
                      "_text": _brief_force_text(props, r.get("t") or "")}
    def beats(o: dict, d: dict) -> bool:
        if not _brief_force_same_rule(o, d):
            return False
        if o["_own"] or d["_own"]:
            return o["_own"] and not d["_own"]
        return d["via"] in up.get(o["via"], set())

    items = sorted(found.values(), key=lambda d: (not d["_own"], d["inherited"], d["via"], d["id"]))
    overridden: list[dict] = []
    winners = []
    for d in items:
        by = sorted(o["id"] for o in items if o is not d and beats(o, d))
        if by:
            overridden.append({"id": d["id"], "title": d["title"], "via": d["via"], "rule": d["rule"], "by": by})
        else:
            winners.append(d)
    conflicts: list[dict] = []
    possible: list[dict] = []
    clashed: set = set()
    for i, a in enumerate(winners):
        for b in winners[i + 1:]:
            shared = sorted(set(a["subjects"]) & set(b["subjects"]))
            if not shared or a["_text"] == b["_text"]:
                continue
            sides = [{"id": x["id"], "via": x["via"], "rule": x["rule"]} for x in (a, b)]
            if not _brief_force_same_rule(a, b):
                possible.append({"subjects": shared, "sides": sides})
                continue
            clashed |= {a["id"], b["id"]}
            reason = ("same_entity" if a["_own"] and b["_own"] else
                      "same_type" if a["via"] == b["via"] else "incomparable_types")
            conflicts.append({"subjects": shared, "rule": a["rule"], "reason": reason,
                              "sides": [{k: v for k, v in x.items() if not k.startswith("_")} for x in (a, b)]})
    out = {"as_of": tax.as_of, "types": types,
           "decisions": [{k: v for k, v in d.items() if not k.startswith("_")}
                         for d in winners if d["id"] not in clashed],
           "conflicts": conflicts, "overridden": overridden, "possible_conflicts": possible}
    if partial:
        out["partial"] = True
    return out


def _brief_by_id(query: str, base: dict, store, *, owner: str, kinds, mode, direct_scope, direct_scope_info,
                 known_scope, known_at, max_excerpts: int, rule: dict) -> dict | None:
    unread_ids: list[dict] = []
    out_of_scope_ids: list[str] = []
    known_out: list[str] = []
    entity_id_errs: list[BaseException] = []
    qids = _brief_query_ids(query) or _brief_entity_ids(
        store, query, owner=owner, errors=entity_id_errs)
    if entity_id_errs:
        _append_partial(base, arm="entity_id_lookup", exc=entity_id_errs[0], owner=owner)
    if kinds and qids:
        kept = [i for i in qids if _seed_table(i)[0].lower() in kinds]
        if not kept:
            base["executed"] = True
            base["kinds_filtered"] = len(qids)
            base["note"] = "the referenced node is not of the requested kinds"
            return base
        qids = kept
    for qid in qids:
        got = node_context(owner=owner, node=qid, limit=max_excerpts,
                           with_evidence=True, store=store, now=rule.get("now"))
        if got.get("executed"):
            if mode == "current" and got.get("temporal", {}).get("validity") in ("future", "historical"):
                out_of_scope_ids.append(qid)
                continue
            if mode != "current" and direct_scope is not None and not _brief_holds(
                    got, direct_scope):
                out_of_scope_ids.append(qid)
                continue
            if known_scope is not None:
                known = _brief_known(got, known_scope)
                if known is False:
                    known_out.append(qid)
                    continue
                if known is None:
                    base["known_at_unknown"] = int(base.get("known_at_unknown") or 0) + 1
            base["executed"] = True
            base["status"] = "resolved"
            if mode == "current" and (got.get("temporal", {}).get("validity") == "unknown" or got.get("temporal", {}).get("claim_status") in ("conflict", "cycle", "superseded", "unknown")):
                base["status"] = "choose"
                base["candidates"] = _brief_candidate_rows([{"id": qid, "kind": got.get("node_kind"), "title": got.get("title"), "temporal": got.get("temporal")}])
                base["validity_note"] = "the current claim is uncertain; no current state was chosen"
                return base
            base["resolved_via"] = "id"
            if unread_ids:
                base["fell_through"] = list(unread_ids)
            if known_scope is not None:
                base.setdefault("known_at_filtered", 0)
            return _brief_answer(base, {"id": qid}, got, store, **rule)
        unread_ids.append({"id": qid,
                           "note": got.get("note") or ("node not found: " + qid)})
    if unread_ids:
        base["executed"] = True
        base["unreadable"] = list(unread_ids)
        base["note"] = unread_ids[0]["note"]
        return base
    if out_of_scope_ids or known_out:
        base["executed"] = True
        if out_of_scope_ids:
            base["validity_filtered"] = len(out_of_scope_ids)
            base["validity_note"] = (
                "the referenced node is not current" if mode == "current" else
                f"the referenced node did not hold during {direct_scope_info['as_of']}")
        if known_out:
            base["known_at_filtered"] = len(known_out)
            base["known_at_node_note"] = (
                f"the referenced node was recorded after {known_at.strip()}; "
                "the graph did not hold it then")
        return base
    return None


def _brief_rank_path(query: str, base: dict, store, *, owner: str, query_embedding, historical: bool, as_of,
                     mode, known_at, known_scope, query_runtime, query_model, query_colbert, kinds):
    configured = _brief_rule()
    res = search(query, query_embedding=query_embedding, top_k=_BRIEF_TOP_K,
                 owner=owner, store=store, historical=historical,
                 as_of=as_of, mode=mode, known_at=known_at,
                 query_runtime=query_runtime, query_model=query_model,
                 query_colbert=query_colbert if _BRIEF_RULES[configured].uses_colbert else None,
                 **({"kinds": kinds} if kinds else {}))
    base["executed"] = bool(res.get("executed") or res.get("node_hits"))
    for k in ("note", "node_error",
              "arms", "vector_note", "vector_rebuilding", "time_scope",
              "encoder_runtime_warning",
              "validity_filtered", "validity_note", "validity_best_dropped",
              "temporal_error", "partial", "mode", "claim_assessment_scope"):
        if res.get(k):
            base[k] = res[k]
    if res.get("degraded_arms"):
        from store import arm_errors
        arm_errors.attach_degraded(base, res["degraded_arms"])
    if (res.get("node_semantic") or {}).get("state") == "model_mismatch":
        base["node_semantic"] = res["node_semantic"]
    if known_scope is not None:
        base["known_at_filtered"] = int(res.get("known_at_filtered") or 0)
        base["known_at_unknown"] = int(res.get("known_at_unknown") or 0)
    if mode == "current" and base.get("validity_note"):
        base["validity_note"] = ("hid claims that are not current; "
                                 "use mode=historical to include them")
    if res.get("error"):
        base["search_error"] = res["error"]
        if not res.get("node_hits"):
            return base, None
    pool = [h for h in res.get("node_hits") or [] if isinstance(h, dict) and h.get("id")]
    full = res.get("node_hits") or []
    res = {**res, "node_hits": full[:_BRIEF_RESOLVE_N]}
    rescored = (res.get("node_rescore") or {}).get("state") == "applied" and bool(full)
    in_force_name = _brief_rule_in_force(configured, rescored)
    in_force = _BRIEF_RULES[in_force_name]
    if in_force_name != configured:
        _rs = res.get("node_rescore") or {}
        base["resolution"] = {"rule": in_force_name, "configured": configured,
                              "rescore": _rs.get("state") or "missing"}
        if _rs.get("reason"):
            base["resolution"]["reason"] = _rs["reason"]
    if _brief_semantic_none({**res, "node_hits": in_force.abstain_hits(full)}):
        base["note"] = "no sufficiently close semantic candidate"
        return base, None
    status, picked, resolution = in_force.resolve(
        query, res, lambda h: _brief_mirror_text(store, owner, h))
    if resolution is not None:
        base["resolution"] = resolution
    if mode == "current" and picked and _brief_current_uncertain(
            store, owner=owner, answer=picked[0], hits=res.get("node_hits") or []):
        status = "choose"
        base["validity_note"] = "current claim evidence is conflicting or unknown; no current state was chosen"
    if status == "resolved" and picked and base.get("validity_filtered") and in_force.tie_guard:
        _bd = tuple(base.get("validity_best_dropped") or (0, 0))
        if (_brief_hidden_ties(query, picked[0], _bd)
                and not _brief_semantic_tie_clear(picked, res)):
            status = "choose"
            _ts = base.get("time_scope") or {}
            if mode == "current":
                base["validity_note"] = (
                    "a claim that is not current tied with the leading candidate, "
                    "so this was not resolved; use mode=historical to see it")
            elif _ts.get("from"):
                base["validity_note"] = (
                    "a claim that did not hold during {} tied with the leading candidate, "
                    "so this was not resolved; drop as_of to see it".format(_ts["as_of"]))
            else:
                base["validity_note"] = (
                    "a claim that is no longer current tied with the leading candidate, "
                    "so this was not resolved; pass historical=true to see it")
    base["status"] = status
    return None, (status, picked, pool, res, in_force)


def _brief_finish_choose(base: dict, store, *, owner: str, query: str, query_embedding, res: dict, pool: list,
                         in_force: _BriefRule, max_excerpts: int, rule: dict) -> dict:
    picked = in_force.list_rank(pool)
    base["candidates"] = _brief_candidate_rows(picked[:_brief_expose_n()])
    quote_logged: set[tuple[str, str]] = set()
    for _c in base["candidates"]:
        _qerrs: list[BaseException] = []
        _q = _brief_node_quotes(store, node_id=str(_c.get("id") or ""),
                                query=query, query_embedding=query_embedding,
                                errors=_qerrs, **rule)
        if _qerrs:
            _append_partial(base, arm="quotes", exc=_qerrs[0], owner=owner, logged=quote_logged)
        if _q:
            _c["quotes"] = _q
    _brief_attach_section(base, store, owner=owner, query=query, res=res,
                          query_embedding=query_embedding,
                          nodes=[str(c.get("id") or "") for c in base["candidates"]])
    if base["candidates"]:
        _mat = _brief_candidate_material(store, base["candidates"][0],
                                         max_excerpts=max_excerpts, **rule)
        if _mat is not None:
            base["candidate_material"] = _mat
    return base


def _brief_finish_resolved(base: dict, picked: list, store, *, owner: str, query: str, query_embedding,
                           res: dict, max_excerpts: int, rule: dict) -> dict:
    hit = ctx = None
    unread: list[dict] = []
    for cand in picked[:_BRIEF_FALLTHROUGH]:
        cid = str(cand.get("id") or "")
        if not cid:
            continue
        got = node_context(owner=owner, node=cid, limit=max_excerpts,
                           with_evidence=True, store=store, now=rule.get("now"))
        if got.get("executed"):
            hit, ctx = cand, got
            break
        unread.append({"id": cid,
                       "note": got.get("note") or ("node not found: " + cid)})
    if ctx is None:
        base["status"] = "none"
        base["note"] = (unread[0]["note"] if unread
                        else "node not found: " + str(picked[0].get("id") or ""))
        if unread:
            base["unreadable"] = unread
        return base
    if unread:
        base["fell_through"] = unread
    out = _brief_answer(base, hit, ctx, store, **rule)
    _qerrs: list[BaseException] = []
    _q = _brief_node_quotes(store, node_id=str(hit.get("id") or ""),
                            query=query, query_embedding=query_embedding,
                            errors=_qerrs, **rule)
    if _qerrs:
        _append_partial(out, arm="quotes", exc=_qerrs[0], owner=owner)
    if _q:
        out["quotes"] = _q
    _brief_attach_section(out, store, owner=owner, query=query, res=res,
                          query_embedding=query_embedding,
                          nodes=[str(hit.get("id") or "")])
    return out


def brief(query: str, *, owner: str, query_embedding: list[float] | None = None,
          max_excerpts: int = 3, historical: bool = False, as_of: str | None = None,
          mode: str | None = None, known_at: str | None = None,
          cfg=None, store=None,
          query_runtime: str | None = None, query_model: str | None = None,
          query_colbert: str | None = None, kinds=None,
          entity_type=None, rel_type=None, infer=None, include_inferred=None) -> dict:
    from . import type_reads
    if type_reads.asked(entity_type, rel_type, infer, include_inferred):
        return type_reads.dispatch(brief, locals(), ("query",), lambda st, spec, res: type_reads.brief_apply(st, owner, res, spec))
    cfg = cfg or load_config()
    base: dict = {"kind": "brief", "executed": False, "query": query,
                  "status": "none", "candidates": [], "grounds": []}
    try:
        kinds = _retrieval.parse_kinds(kinds)
    except ValueError as exc:
        base["note"] = base["error"] = f"invalid_kinds: {exc}"
        return base
    try:
        from store.search_temporal import mode_scope
        historical, direct_scope, direct_scope_info = mode_scope(mode, historical, as_of, query)
    except ValueError as exc:
        base["note"] = base["error"] = f"invalid_temporal_mode: {exc}" if mode else f"invalid_as_of: {exc}"
        return base
    known_scope = time_scope(known_at) if (known_at or "").strip() else None
    if (known_at or "").strip() and known_scope is None:
        base["note"] = base["error"] = f"invalid_time_scope: invalid known_at {known_at!r}"
        return base
    if direct_scope_info is not None:
        base["time_scope"] = direct_scope_info
    if known_scope is not None:
        base["time_scope"] = {**(base.get("time_scope") or {}), "known_at": {
            "value": known_at.strip(), "from": known_scope[0], "until": known_scope[1]}}
    as_of_scope = direct_scope if mode != "current" else None
    rule = {"owner": owner, "mode": mode, "historical": historical,
            "as_of_scope": as_of_scope, "known_scope": known_scope,
            "now": querybase._today()}
    owns = store is None
    if owns:
        store = open_store(cfg)
    if store is None:
        base["note"] = "no reachable store"
        return base
    try:
        out = _brief_by_id(query, base, store, owner=owner, kinds=kinds, mode=mode, direct_scope=direct_scope,
                           direct_scope_info=direct_scope_info, known_scope=known_scope, known_at=known_at,
                           max_excerpts=max_excerpts, rule=rule)
        if out is not None:
            return out
        out, resolved = _brief_rank_path(
            query, base, store, owner=owner, query_embedding=query_embedding, historical=historical, as_of=as_of,
            mode=mode, known_at=known_at, known_scope=known_scope, query_runtime=query_runtime,
            query_model=query_model, query_colbert=query_colbert, kinds=kinds)
        if out is not None:
            return out
        status, picked, pool, res, in_force = resolved
        if status == "choose":
            return _brief_finish_choose(base, store, owner=owner, query=query, query_embedding=query_embedding,
                                        res=res, pool=pool, in_force=in_force, max_excerpts=max_excerpts,
                                        rule=rule)
        if status == "none":
            return base
        return _brief_finish_resolved(base, picked, store, owner=owner, query=query,
                                      query_embedding=query_embedding, res=res, max_excerpts=max_excerpts,
                                      rule=rule)
    finally:
        if owns:
            store.close()
