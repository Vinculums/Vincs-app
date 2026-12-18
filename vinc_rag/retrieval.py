# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
from vinc_rag.exact import exact_terms, occurrences
from store import validity as _vy
from store.config import load_config
from store.backend import Filter, flag, open_store, operation, search as store_search
from store import envflag, identifiers as ididx, pkns
from store import search_temporal as temporal
from store.adapter_common import EXACT_SCAN_CAP
from store.embedded_backend import node_vector_generation, vector_generation
from store.querybase import (
    DOC_MIRROR_PREFIX,
    QueryPlan,
    _VALIDITY_EMPTY,
    _classify_chunk_error,
    _props_to_obj,
    _validity_cols,
    doc_id_of,
    domain_subtree_where,
    execute,
    is_conventions_chunk_id,
    normalize_query_tokens,
    validity_state,
)


PREF_WEIGHTS = {"w_pin": 3.0, "w_freq": 1.0, "w_tag": 2.0, "freq_k": 5.0}


def score_preference(rows: list[dict], *, weights: dict | None = None,
                     tags: list[str] | None = None, limit: int = 10) -> list[dict]:
    w = {**PREF_WEIGHTS, **(weights or {})}
    tagset = set(tags or [])

    def _score(r: dict) -> float:
        pin = 1.0 if r.get("pinned") else 0.0
        ac = float(r.get("access_count") or 0)
        freq = ac / (ac + w["freq_k"]) if (ac + w["freq_k"]) else 0.0
        overlap = float(len(tagset & set(r.get("tags") or []))) if tagset else 0.0
        return w["w_pin"] * pin + w["w_freq"] * freq + w["w_tag"] * overlap

    scored = sorted(rows, key=_score, reverse=True)
    for r in scored:
        r["score"] = _score(r)
    return scored[:limit]


RECALL_ORDER = ("ORDER BY (CASE WHEN e.date IS NULL OR e.date = '' THEN 1 ELSE 0 END), "
                "e.date DESC, e.episode_id")


def recall_plan(query: str = "", *, owner: str | None = None, tenant: str | None = None,
                domain: str | None = None, workspace: str | None = None,
                tags: list[str] | None = None, rank: str = "recency", limit: int = 10,
                weights: dict | None = None, offset: int = 0) -> QueryPlan:
    where = []
    params: dict = {"limit": int(limit)}
    if owner:
        where.append("e.owner_id = $owner")
        params["owner"] = owner
    if domain:
        where.append(domain_subtree_where(["e.domain"], [domain], params))
    if tags and rank != "preference":
        ors = []
        for i, t in enumerate(dict.fromkeys(tags)):
            params[f"tag{i}"] = t
            ors.append(f"$tag{i} IN coalesce(e.tags, [])")
        where.append("(" + " OR ".join(ors) + ")")
    if tenant:
        where.append("e.tenant_id = $tenant")
        params["tenant"] = tenant
    if workspace:
        where.append("e.workspace = $workspace")
        params["workspace"] = workspace
    if query:
        where.append("(toLower(e.title) CONTAINS toLower($q) OR toLower(e.summary) CONTAINS toLower($q))")
        params["q"] = query
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    projection = ("e.episode_id AS id, e.title AS title, e.date AS date, "
                  "e.owner_id AS owner, e.domain AS domain, e.tenant_id AS tenant, "
                  "e.workspace AS workspace, e.summary AS summary, "
                  "coalesce(e.pinned, false) AS pinned, coalesce(e.tags, []) AS tags, "
                  "coalesce(e.access_count, 0) AS access_count, e.last_access AS last_access")

    if rank == "preference":
        params.pop("limit", None)
        cypher = (
            f"MATCH (e:Episode) {clause} "
            f"RETURN {projection} "
            f"{RECALL_ORDER}"
        )
        return QueryPlan("recall", cypher, params,
                         note="episodic recall (preference — scored in-process)")

    skip = ""
    if offset and int(offset) > 0:
        skip = "SKIP $skip "
        params["skip"] = int(offset)
    cypher = (
        f"MATCH (e:Episode) {clause} "
        f"RETURN {projection} "
        f"{RECALL_ORDER} {skip}LIMIT $limit"
    )
    return QueryPlan("recall", cypher, params, note="3-tier episodic memory (owner-scoped)")


def rrf_fuse(ranked_lists: list[list[dict]], *, k: int = 60,
             top_k: int | None = None, id_key: str = "id",
             weights: list[float] | None = None, tie_by_id: bool = False) -> list[dict]:
    if weights is not None and len(weights) != len(ranked_lists):
        raise ValueError("lists and weights differ in length")
    scores: dict = {}
    rows_by_id: dict = {}
    for arm, rows in enumerate(ranked_lists):
        w = 1.0 if weights is None else float(weights[arm])
        for rank, row in enumerate(rows):
            rid = row.get(id_key)
            if rid is None:
                continue
            scores[rid] = scores.get(rid, 0.0) + w / (k + rank + 1)
            rows_by_id.setdefault(rid, row)
    if tie_by_id:
        fused = sorted(rows_by_id.values(), key=lambda r: (-scores[r[id_key]], str(r[id_key])))
    else:
        fused = sorted(rows_by_id.values(), key=lambda r: scores[r[id_key]], reverse=True)
    for r in fused:
        r["rrf_score"] = scores[r[id_key]]
    return fused[:top_k] if top_k else fused


SEARCH_POOL_CAP = 200


CHUNK_RRF_K = 20


def query_fingerprint(query: str, owner: str | None, filters: dict | None,
                      detail: str, as_of: str | None = None, *, mode=None,
                      historical=False, known_at=None, kinds=None) -> str:
    basis = [query, owner or "", sorted((filters or {}).items()), detail]
    if as_of:
        basis.append("as_of:" + as_of.strip())
    if mode:
        basis.append("mode:" + mode)
        if mode == "current":
            basis.append("current_at:" + temporal.dt.datetime.now(temporal.dt.timezone.utc).date().isoformat())
    if historical:
        basis.append("historical:true")
    if known_at:
        basis.append("known_at:" + known_at.strip())
    if kinds:
        basis.append("kinds:" + ",".join(kinds))
    basis = json.dumps(basis, ensure_ascii=False)
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12]


def cursor_encode(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def cursor_decode(s: str) -> dict:
    try:
        pad = "=" * (-len(s) % 4)
        data = json.loads(base64.urlsafe_b64decode((s + pad).encode("ascii")))
    except Exception:
        raise ValueError("invalid_cursor: not a vinc search cursor") from None
    if not isinstance(data, dict) or data.get("v") != 1:
        raise ValueError("invalid_cursor: unknown cursor version")
    return data


SNIPPET_CHARS = 240


def _snippet_start(flat: str, query_tokens: set[str] | None) -> int:
    if not query_tokens or len(flat) <= SNIPPET_CHARS:
        return 0
    from store.lexical import find_tokens
    hits = find_tokens(flat, query_tokens)
    if not hits:
        return 0
    best_n, best_start = 0, 0
    counts: dict[str, int] = {}
    j = 0
    for i, (start, _) in enumerate(hits):
        while j < len(hits) and hits[j][0] + len(hits[j][1]) <= start + SNIPPET_CHARS:
            counts[hits[j][1]] = counts.get(hits[j][1], 0) + 1
            j += 1
        n = sum(1 for c in counts.values() if c)
        if n > best_n:
            best_n, best_start = n, start
        tok = hits[i][1]
        if counts.get(tok):
            counts[tok] -= 1
    head_n = len({tok for pos, tok in hits if pos + len(tok) <= SNIPPET_CHARS})
    if best_n == 0 or best_start == 0 or head_n >= best_n:
        return 0
    sp = flat.rfind(" ", max(0, best_start - 20), best_start)
    start = sp + 1 if sp >= 0 else best_start
    return max(0, min(start, len(flat) - SNIPPET_CHARS))


def _summary_row(r: dict, query_tokens: set[str] | None = None) -> dict:
    flat = " ".join(str(r.get("text") or "").split())
    out = {k: v for k, v in r.items() if k != "text"}
    start = _snippet_start(flat, query_tokens)
    out["snippet"] = ("…" if start else "") + flat[start:start + SNIPPET_CHARS]
    out["truncated"] = len(flat) > SNIPPET_CHARS
    rid = str(r.get("id") or "")
    out["doc_id"] = rid.rsplit("#", 1)[0] if "#" in rid else ""
    return out


def _attach_doc_titles(store, rows: list[dict], *, owner: str | None = None,
                       include_titles: bool = True) -> dict:
    ids = sorted({r.get("doc_id") for r in rows if r.get("doc_id")})
    if not ids:
        return {}
    if owner:
        head = "MATCH (d:_DocMeta) WHERE d.doc_id IN $ids AND d.owner_id = $owner "
        params: dict = {"ids": pkns.keys(owner, ids), "owner": owner}
    elif pkns.enabled():
        head = ("UNWIND $ids AS lid MATCH (d:_DocMeta) "
                "WHERE d.doc_id = lid OR d.doc_id = coalesce(d.owner_id, '') + $sep + lid ")
        params = {"ids": ids, "sep": pkns.SEP}
    else:
        head = "MATCH (d:_DocMeta) WHERE d.doc_id IN $ids "
        params = {"ids": ids}
    got = store.run(head
                    + "RETURN d.doc_id AS id, d.title AS t, "
                    + _vy.expr("d", "from") + " AS vf, " + _vy.expr("d", "until") + " AS vu, "
                    "d.created_at AS created_at, d.updated_at AS updated_at, "
                    "d.content_time AS content_time, d.superseded_by AS superseded_by", params) or []
    meta = {str(g.get("id") or ""): g for g in got}
    for r in rows:
        g = meta.get(r.get("doc_id"), {})
        temporal.stamp(r, {**g, "valid_from": g.get("vf"), "valid_until": g.get("vu")})
    if include_titles:
        titles = {str(g.get("id") or ""): str(g.get("t") or "") for g in got}
        for r in rows:
            t = titles.get(r.get("doc_id") or "")
            if t:
                r["doc_title"] = t
    return {str(g.get("id") or ""): (str(g.get("vf") or ""), str(g.get("vu") or ""))
            for g in got}


_VALIDITY_KEYS = ("validity_filtered", "doc_validity_filtered", "validity_best_dropped",
                  "validity_note", "validity_best_dropped_distance")


class Validity:
    __slots__ = ("_vals", "_dirty")

    def __init__(self, seed: dict | None = None) -> None:
        self._vals: dict = {k: seed[k] for k in _VALIDITY_KEYS if k in seed} if seed else {}
        self._dirty: dict = {}

    def get(self, key: str):
        return self._vals.get(key)

    def set(self, key: str, value) -> None:
        self._vals[key] = value
        self._dirty[key] = None

    def add(self, key: str, n: int) -> None:
        self.set(key, int(self._vals.get(key) or 0) + n)

    def default(self, key: str, value) -> None:
        if key not in self._vals:
            self.set(key, value)

    def flush(self, dest) -> None:
        for key in self._dirty:
            dest[key] = self._vals[key]
        self._dirty.clear()


def _drop_retired_doc_rows(rows: list[dict], validity: dict, *, historical: bool, scope,
                           acc: Validity) -> list[dict]:
    if (historical and scope is None) or not validity:
        return rows
    res = temporal.filter_doc_rows(
        None, rows, mode=None, historical=historical, scope=scope,
        doc_id_fn=_row_doc_id, doc_validity=validity)
    hidden = res["dropped_validity_rows"]
    if hidden:
        acc.add("validity_filtered", hidden)
        acc.set("doc_validity_filtered", hidden)
        acc.default("validity_note", "hid chunks of documents whose validity ended; "
                                     "pass historical=true to include them")
    return res["rows"]


def recall(query: str = "", *, owner: str | None = None, tenant: str | None = None,
           domain: str | None = None, workspace: str | None = None,
           tags: list[str] | None = None, rank: str = "recency", limit: int = 10,
           weights: dict | None = None, cfg=None, store=None,
           debug: bool = False, page: bool = False, cursor: str | None = None) -> dict:
    if not (page or cursor):
        res = execute(
            recall_plan(query, owner=owner, tenant=tenant, domain=domain,
                        workspace=workspace, tags=tags, rank=rank, limit=limit, weights=weights),
            cfg, store=store, debug=debug,
        )
        if rank == "preference" and res.get("executed"):
            res["rows"] = score_preference(res["rows"], weights=weights, tags=tags, limit=limit)
        return res

    limit = max(1, int(limit))
    qh = _recall_fingerprint(query, owner, domain=domain, tenant=tenant,
                             workspace=workspace, tags=tags, rank=rank)
    off, want_eid = 0, None
    if cursor:
        try:
            c = cursor_decode(cursor)
            if c.get("qh") != qh:
                raise ValueError(
                    "invalid_cursor: cursor was issued for a different recall query/scope")
            off = int(c.get("off") or 0)
            if off < 0:
                raise ValueError("invalid_cursor: negative offset")
            want_eid = c.get("eid")
        except (TypeError, ValueError) as exc:
            msg = str(exc) if str(exc).startswith("invalid_cursor") else f"invalid_cursor: {exc}"
            return _recall_refusal(msg)
    if rank == "preference":
        plan = recall_plan(query, owner=owner, tenant=tenant, domain=domain,
                           workspace=workspace, tags=tags, rank=rank, weights=weights)
    else:
        plan = recall_plan(query, owner=owner, tenant=tenant, domain=domain,
                           workspace=workspace, tags=tags, rank=rank,
                           limit=limit + 1, offset=off)
    res = execute(plan, cfg, store=store, debug=debug)
    res.setdefault("has_more", False)
    res.setdefault("next_cursor", None)
    if not res.get("executed"):
        return res
    rows = res["rows"]
    if rank == "preference":
        rows = score_preference(rows, weights=weights, tags=tags,
                                limit=off + limit + 1)[off:]
    if want_eid is not None and (not rows or rows[0].get("id") != want_eid):
        return _recall_refusal("stale_cursor: the timeline changed since this cursor was "
                               "issued; start again without a cursor")
    has_more = len(rows) > limit
    res["rows"] = rows[:limit]
    res["has_more"] = has_more
    if has_more:
        res["next_cursor"] = cursor_encode(
            {"v": 1, "off": off + limit, "qh": qh, "eid": rows[limit].get("id")})
    return res


def _recall_fingerprint(query: str, owner: str | None, *, domain, tenant, workspace,
                        tags, rank) -> str:
    filters = {"domain": domain or "", "tenant": tenant or "", "workspace": workspace or "",
               "tags": ",".join(sorted(set(tags or []))), "rank": rank or "recency"}
    return query_fingerprint(query or "", owner, filters, "recall")


def _recall_refusal(msg: str) -> dict:
    return {"kind": "recall", "executed": False, "rows": [], "has_more": False,
            "next_cursor": None, "error": msg, "note": msg}


def _row_validity(r: dict) -> tuple[str, str]:
    vf, vu = str(r.get("valid_from") or ""), str(r.get("valid_until") or "")
    if (vf or vu) or r.get("kind") != "decision":
        return vf, vu
    p = _props_to_obj(r.get("props_raw"))
    return str(p.get("valid_from") or ""), str(p.get("valid_until") or "")


def _visible(valid_from, valid_until, *, historical: bool,
             scope: tuple[str, str] | None) -> bool:
    return temporal.interval_visible(valid_from, valid_until, historical=historical, scope=scope)


def _chunk_count(store) -> int:
    try:
        r = store.run("MATCH (c:Chunk) RETURN count(c) AS c")
        return int(r[0].get("c")) if r else 0
    except Exception:
        return 0


class _UnscopedChunkSearch(RuntimeError):
    pass


_ARM_LABEL = {"keyword": "fts", "semantic": "vector", "exact": "exact"}




_VECTOR_WIDTH_MISMATCH = ("query vector width does not match the stored vectors, so the "
                          "semantic arm was skipped: full-text results only")


UNSTAMPED_RUNTIME_NOTE = "stored vectors have unknown encoder runtime; re-embed to verify compatibility"




_FTS_REMNANT = ("full-text index unavailable: the store holds a remnant index that blocks "
                "the rebuild until the sidecar restarts; document search is down")


EXACT_PIN_DOCS = 5


def _fetch_chunks_by_ids(store, chunk_ids: list[str], filters: dict | None) -> dict[str, dict]:
    if not chunk_ids or not hasattr(store, "run"):
        return {}
    from store.adapter_common import owner_predicate
    where = ["c.chunk_id IN $ids"]
    owner = (filters or {}).get("owner_id")
    params: dict = {"ids": pkns.keys(owner, list(dict.fromkeys(chunk_ids)))}
    if owner:
        where.append(owner_predicate("c"))
        params["o"] = owner
    layer = (filters or {}).get("layer")
    if layer:
        where.append("c.layer = $lyr")
        params["lyr"] = layer
    doc_id = (filters or {}).get("doc_id")
    if doc_id:
        where.append("c.doc_id = $did")
        params["did"] = pkns.key(owner, doc_id)
    rows = store.run(
        "MATCH (c:Chunk) WHERE " + " AND ".join(where) +
        " RETURN c.chunk_id AS id, c.doc_id AS doc_id, c.text AS text, "
        "c.source_file AS source_file, c.section_title AS section_title, c.layer AS layer",
        params,
    ) or []
    return {str(r.get("id") or ""): dict(r) for r in rows if r.get("id")}


def _filter_exact_dnodes(store, dnodes: list[dict], *, owner: str | None, mode: str | None,
                         historical: bool, known_at: str | None, _until, _scope) -> list[dict]:
    if not dnodes or not hasattr(store, "run"):
        return dnodes
    if _scope is not None or not historical:
        try:
            dvf = _validity_for_ids(store, [h["id"] for h in dnodes], owner=owner)
        except Exception as exc:
            if not _predates_column(exc):
                raise
            dvf = {}
        dnodes, _ = temporal.filter_node_hits(
            store, dnodes, owner=owner, mode=mode, historical=historical,
            scope=_scope, validity_map=dvf)
    if dnodes and mode == "current":
        temporal.finish_nodes(store, dnodes, owner=owner, scope=_scope, current=True,
                              known_at=known_at, stats={}, window=0)
        for h in dnodes:
            h.pop("temporal", None)
    elif dnodes and known_at:
        dnodes = _known_at_nodes(store, dnodes, owner=owner, until=_until, stats={})
    return dnodes


def _filter_exact_temporal(store, rows: list[dict], *, owner: str | None, mode: str | None,
                           historical: bool, known_at: str | None, _until, _scope
                           ) -> tuple[list[dict], set[str], set[str]]:
    if not rows or not hasattr(store, "run"):
        return rows, set(), set()
    doc_validity = None
    if mode != "current" and (_scope is not None or not historical):
        stubs = [{"doc_id": did} for did in sorted({_row_doc_id(r) for r in rows if _row_doc_id(r)})]
        try:
            doc_validity = _attach_doc_titles(store, stubs, owner=owner, include_titles=False)
        except Exception as exc:
            if not _predates_column(exc):
                raise
            doc_validity = {}
    res = temporal.filter_doc_rows(
        store, rows, owner=owner, mode=mode, historical=historical, scope=_scope,
        known_at=known_at, known_until=_until, doc_id_fn=_row_doc_id,
        doc_validity=doc_validity, keep_temporal=False)
    return res["rows"], res["dropped_validity_ids"], res["dropped_known_ids"]


def _exact_arm(store, query, filters, stats: dict, *, historical: bool = False,
               mode: str | None = None, known_at: str | None = None,
               _until=None, _scope=None, _other_doc_ids: set[str] | None = None,
               _validity: Validity | None = None) -> list[dict]:
    terms = exact_terms(query)
    direct_ids = ididx.query_direct_node_ids(query)
    if not terms and not direct_ids:
        return []
    scan = operation(store, "exact_search")
    if scan is None and not direct_ids:
        return []
    if terms:
        stats["terms"] = list(terms)
    owner = (filters or {}).get("owner_id")
    doc_filter = (filters or {}).get("doc_id")
    out_by_cid: dict[str, dict] = {}
    capped = False

    try:
        if terms and scan is not None:
            raw = list(scan(terms, EXACT_SCAN_CAP, filters) or [])
            capped = len(raw) >= EXACT_SCAN_CAP
            for r in raw:
                cid = str(r.get("id") or "")
                if not cid or is_conventions_chunk_id(cid):
                    continue
                if "exact_hits" in r:
                    out_by_cid[cid] = dict(r)
                else:
                    text = str(r.get("text") or "")
                    hits = sum(1 for t in terms if occurrences(t, text))
                    if hits:
                        out_by_cid[cid] = {
                            **r, "exact_hits": hits, "_about_tier": 0, "_field_prio": 1,
                        }
        if direct_ids:
            dnodes = _filter_exact_dnodes(
                store, ididx.read_direct_nodes(store, query, owner=owner),
                owner=owner, mode=mode, historical=historical, known_at=known_at,
                _until=_until, _scope=_scope,
            )
            if dnodes:
                if "terms" not in stats:
                    stats["terms"] = [dn["id"] for dn in dnodes[:3]]
                node_rows = [{
                    "term": dn["id"], "kind": dn["kind"], "target_id": dn["id"],
                    "chunk_id": "", "field": "title", "count": 1,
                } for dn in dnodes]
                tied = ididx.resolve_nodes_to_docs(store, node_rows, owner=owner)
                want_cids = [f"{did}#00000" for did in tied if not doc_filter or did == doc_filter]
                fetched = _fetch_chunks_by_ids(store, want_cids, filters)
                for did, (tier, fprio, _term) in tied.items():
                    if doc_filter and did != doc_filter:
                        continue
                    cid = f"{did}#00000"
                    ch = fetched.get(cid)
                    if ch is None:
                        continue
                    cur = out_by_cid.get(cid)
                    if cur is None or (tier, fprio) > (int(cur.get("_about_tier") or 0), int(cur.get("_field_prio") or 0)):
                        out_by_cid[cid] = {
                            **ch, "exact_hits": max(1, int((cur or {}).get("exact_hits") or 1)),
                            "_about_tier": tier, "_field_prio": fprio,
                        }
    except Exception as exc:
        from store import arm_errors
        stats["error"] = f"{type(exc).__name__}: {exc}"
        stats["error_kind"] = arm_errors.error_kind(exc)
        return []

    out, dropped_validity, dropped_known = _filter_exact_temporal(
        store, list(out_by_cid.values()), owner=owner, mode=mode, historical=historical,
        known_at=known_at, _until=_until, _scope=_scope,
    )
    extra_val = len([d for d in dropped_validity if d and d not in (_other_doc_ids or set())])
    extra_known = len([d for d in dropped_known if d and d not in (_other_doc_ids or set())])
    if extra_val:
        stats["_validity_hidden"] = extra_val
    if extra_known:
        stats["_known_hidden"] = extra_known
    if _validity is not None and extra_val:
        _validity.add("validity_filtered", extra_val)
        _validity.add("doc_validity_filtered", extra_val)
        _validity.default("validity_note", "hid chunks of documents whose validity ended; "
                                            "pass historical=true to include them")
    if "terms" in stats:
        stats["capped"] = capped
        stats["docs"] = len({_row_doc_id(r) for r in out})
        stats["index"] = bool(terms) and any(ididx.looks_exact(t) for t in terms) and _index_ready(store, owner)
    return out


def _index_ready(store, owner) -> bool:
    try:
        return ididx.index_ready(store, owner)
    except Exception:
        return False


def _exact_order(arms: list[list[dict]], ex: list[dict], stats: dict) -> list[dict] | None:
    best: dict = {}
    for a in arms:
        for rank, r in enumerate(a):
            rid = r.get("id")
            best[rid] = min(best.get(rid, rank), rank)
    about_ex = [r for r in ex if int(r.get("_about_tier") or 0) > 0]
    about_docs = {_row_doc_id(r) for r in about_ex}
    if about_ex and len(about_docs) <= EXACT_PIN_DOCS:
        stats["pinned"] = True
        mention_ex = [r for r in ex if int(r.get("_about_tier") or 0) == 0]
        ordered_about = sorted(
            about_ex,
            key=lambda r: (
                -int(r.get("_about_tier") or 0),
                -int(r.get("_field_prio") or 0),
                -int(r.get("exact_hits") or 0),
                best.get(r.get("id"), SEARCH_POOL_CAP),
                str(r.get("id") or ""),
            ),
        )
        ordered_mention = sorted(
            mention_ex,
            key=lambda r: (
                best.get(r.get("id"), SEARCH_POOL_CAP),
                -int(r.get("exact_hits") or 0),
                str(r.get("id") or ""),
            ),
        )
        return ordered_about + ordered_mention
    pinned = (bool(ex) and not stats.get("capped")
              and int(stats.get("docs") or 0) <= EXACT_PIN_DOCS)
    stats["pinned"] = pinned
    if not pinned:
        return None
    return sorted(ex, key=lambda r: (best.get(r.get("id"), SEARCH_POOL_CAP),
                                     -int(r.get("exact_hits") or 0), str(r.get("id") or "")))


def _lead_exact(fused: list[dict], ex: list[dict]) -> list[dict]:
    by_id = {r.get("id"): r for r in fused}
    about_docs = {_row_doc_id(r) for r in ex if int(r.get("_about_tier") or 0) > 0}
    total_docs = len({_row_doc_id(r) for r in ex})
    lead: list[dict] = []
    seen_docs: set[str] = set()
    for r in ex:
        d = _row_doc_id(r)
        if about_docs and total_docs > EXACT_PIN_DOCS and int(r.get("_about_tier") or 0) == 0:
            continue
        if d not in seen_docs and r.get("id") in by_id:
            seen_docs.add(d)
            lead.append(by_id[r.get("id")])
    top = float(fused[0].get("rrf_score") or 0.0) if fused else 0.0
    for i, r in enumerate(lead):
        r["rrf_score"] = top + 1.0 / (CHUNK_RRF_K + i + 1)
    lead_ids = {id(r) for r in lead}
    return lead + [r for r in fused if id(r) not in lead_ids]


def _chunk_arms(store, query, query_embedding, top_k,
                filters, *, exact_stats: dict | None = None,
                historical: bool = False, mode: str | None = None,
                known_at: str | None = None, _until=None, _scope=None,
                _validity: Validity | None = None
                ) -> tuple[list[dict], str, list[str], bool, bool]:
    kw = store_search(store, "chunk_fulltext", query, top_k, filters)
    arms = [kw]
    arm_names = ["keyword"]
    vnote = ""
    if query_embedding is not None:
        try:
            arms.append(store_search(store, "chunk_vector", query_embedding, top_k, filters))
            arm_names.append("semantic")
        except Exception as exc:
            from store import arm_errors
            if isinstance(exc, arm_errors.VectorWidthMismatch):
                vnote = f"{_VECTOR_WIDTH_MISMATCH} ({exc})"
                if exact_stats is not None:
                    exact_stats["_vector_error"] = ("vector_width_mismatch", str(exc))
            else:
                vnote = f"vector arm failed: {type(exc).__name__}: {exc}"
                if exact_stats is not None:
                    exact_stats["_vector_error"] = (arm_errors.error_kind(exc), f"{type(exc).__name__}: {exc}")
    membership: dict = {}
    for name, rows_ in zip(arm_names, arms):
        for r in rows_:
            membership.setdefault(r.get("id"), []).append(name)
    capped = any(len(a) >= top_k for a in arms)
    for a in arms:
        a[:] = [r for r in a if not is_conventions_chunk_id(r.get("id"))]
    gated = _keyword_gate(query, arms)
    if gated:
        arms[0] = []
        membership = {}
        for name, rows_ in zip(arm_names, arms):
            for r in rows_:
                membership.setdefault(r.get("id"), []).append(name)
    stats = exact_stats if exact_stats is not None else {}
    other_doc_ids = {_row_doc_id(r) for a in arms for r in a if _row_doc_id(r)}
    ex = _exact_arm(store, query, filters, stats, historical=historical, mode=mode,
                    known_at=known_at, _until=_until, _scope=_scope,
                    _other_doc_ids=other_doc_ids, _validity=_validity)
    lead = _exact_order(arms, ex, stats) if "terms" in stats else None
    if ex:
        arm_names = arm_names + ["exact"]
        for r in ex:
            membership.setdefault(r.get("id"), []).append("exact")
    if lead:
        arms = arms + [lead]
    rows = (rrf_fuse(arms, k=CHUNK_RRF_K) if len(arms) > 1 else list(arms[0]))
    if lead:
        rows = _lead_exact(rows, lead)
    rows = rows[:top_k]
    for r in rows:
        r.pop("lex", None)
        r.pop("exact_hits", None)
        r.pop("_about_tier", None)
        r.pop("_field_prio", None)
        r["arms"] = membership.get(r.get("id"), [])
    return rows, vnote, arm_names, capped, gated


KEYWORD_GATE = 0.5
GATE_TOP = 20


def _keyword_gate(query: str, arms: list[list[dict]]) -> bool:
    if len(arms) < 2 or not arms[1] or not arms[0]:
        return False
    head = arms[0][:GATE_TOP]
    if not all("lex" in r for r in head):
        return False
    from store.lexical import coverage, lex_tokens
    qt = lex_tokens(query)
    if not qt:
        return False
    best = max(coverage(qt, r.get("lex") or "") for r in head)
    return best < KEYWORD_GATE




_FIELD_RANK = {"title": 0, "one_liner": 1, "tags": 2, "props": 3, "id": 4}


_ID_PREFIX_TOKENS = frozenset(("concept", "episode", "record", "bridge", "entity",
                               "decision"))


NODE_SCAN_CAP = 2000


SEARCH_KINDS = ("concept", "record", "decision", "episode", "entity")


def parse_kinds(kinds) -> tuple[str, ...] | None:
    if isinstance(kinds, str):
        kinds = kinds.split(",")
    got = {str(k).strip().lower() for k in (kinds or ()) if str(k).strip()}
    bad = sorted(got - set(SEARCH_KINDS))
    if bad:
        raise ValueError(f"unknown kind {', '.join(bad)}; use {', '.join(SEARCH_KINDS)}")
    return tuple(k for k in SEARCH_KINDS if k in got) or None


_PROPS_KEY_PATTERN = r'"(?:[^"\\]|\\.)*"\s*:'
_PROPS_KEY = re.compile(_PROPS_KEY_PATTERN)


def _props_values_text(raw) -> str:
    if isinstance(raw, dict):
        raw = json.dumps(raw, ensure_ascii=False, sort_keys=True)
    text = str(raw or "").lower()
    return _PROPS_KEY.sub(" ", text) if ":" in text else text


def _predates_column(exc: Exception) -> bool:
    return "cannot find property" in str(exc).lower()


def _mirror_validity(store, ids, *, owner: str | None = None) -> dict:
    docs = {}
    for nid in ids:
        nid = pkns.strip(str(nid or ""))
        if nid.startswith(DOC_MIRROR_PREFIX) and len(nid) > len(DOC_MIRROR_PREFIX):
            docs[nid] = doc_id_of(nid)
    if not docs:
        return {}
    try:
        meta = temporal.doc_sources(store, docs.values(), owner=owner)
    except Exception as exc:
        if _predates_column(exc):
            return {}
        raise
    return {nid: (str(meta[d].get("valid_from") or ""), str(meta[d].get("valid_until") or ""))
            for nid, d in docs.items() if d in meta}


def _current_visible(valid_from, valid_until) -> bool:
    return temporal.interval_visible(valid_from, valid_until, mode="current")


def _row_doc_id(r: dict) -> str:
    rid = str(r.get("id") or "")
    return str(r.get("doc_id") or (rid.rsplit("#", 1)[0] if "#" in rid else ""))


def _known_at_nodes(store, hits: list[dict], *, owner: str | None, until,
                    stats: dict) -> list[dict]:
    kept, _ = temporal.filter_node_hits(store, hits, owner=owner, known_until=until, stats=stats)
    return kept


def _known_at_pool(store, pool: list[dict], *, owner: str | None, until) -> tuple[list[dict], int]:
    res = temporal.filter_doc_rows(
        store, pool, owner=owner, mode=None, historical=True, scope=None,
        known_until=until, doc_id_fn=_row_doc_id)
    return res["rows"], res["dropped_known_rows"]


def _id_token(t: str) -> bool:
    return len(t) > 1 and t not in _ID_PREFIX_TOKENS


def _node_fallback_search(store, query: str, *, limit: int = 20,
                          owner: str | None = None, historical: bool = False,
                          stats: dict | None = None,
                          scope: tuple[str, str] | None = None,
                          doc_intervals: bool = False,
                          kinds: tuple[str, ...] | None = None) -> list[dict]:
    toks = normalize_query_tokens(query)
    if not toks:
        return []
    params: dict = {f"q{i}": t for i, t in enumerate(toks)}
    params["props_key"] = _PROPS_KEY_PATTERN
    idx = range(len(toks))
    own_c = own_r = own_d = own_e = own_en = ""
    if owner:
        own_c, own_r = " AND c.owner_id = $owner", " AND r.owner_id = $owner"
        own_d, own_e = " AND d.owner_id = $owner", " AND e.owner_id = $owner"
        own_en = " AND en.owner_id = $owner"
        params["owner"] = owner

    own_low = (owner or "").lower() if pkns.enabled() else ""
    id_idx = [i for i in idx
              if _id_token(toks[i]) and not (own_low and toks[i] in own_low)]

    def _field(f: str) -> str:
        if f.endswith(".props"):
            return f"regexp_replace(lower(coalesce({f},'')), $props_key, ' ', 'g')"
        if f.endswith(".tags"):
            return f"lower(CAST(coalesce({f}, []) AS STRING))"
        return f"lower(coalesce({f},''))"

    def _any(fields: tuple[str, ...]) -> str:
        parts = [f"{_field(f)} CONTAINS $q{i}"
                 for f in fields
                 for i in (id_idx if f.endswith("_id") else idx)]
        return "(" + " OR ".join(parts) + ")" if parts else "(1 = 0)"

    c_fields = ("c.title", "c.one_liner", "c.props", "c.concept_id")
    r_fields = ("r.title", "r.props", "r.record_id")
    d_fields = ("d.title", "d.props", "d.decision_id")
    e_fields = ("e.title", "e.episode_id")
    en_fields = ("en.title", "en.tags", "en.props", "en.entity_id")
    branches = {
        "concept": (
            f"MATCH (c:Concept) WHERE {_any(c_fields)}{own_c} "
            "RETURN c.concept_id AS id, c.title AS title, 'concept' AS kind, "
            "c.domain AS domain, c.one_liner AS one_liner, c.props AS props_raw, "
            f"coalesce(c.tags, []) AS tags, {_validity_cols('c')} "),
        "record": (
            f"MATCH (r:Record) WHERE {_any(r_fields)}{own_r} "
            "RETURN r.record_id AS id, r.title AS title, 'record' AS kind, "
            "r.domain AS domain, '' AS one_liner, r.props AS props_raw, "
            f"coalesce(r.tags, []) AS tags, {_validity_cols('r')} "),
        "decision": (
            f"MATCH (d:Decision) WHERE {_any(d_fields)}{own_d} "
            "RETURN d.decision_id AS id, d.title AS title, 'decision' AS kind, "
            "d.domain AS domain, '' AS one_liner, d.props AS props_raw, "
            f"coalesce(d.tags, []) AS tags, {_validity_cols('d')} "),
        "episode": (
            f"MATCH (e:Episode) WHERE {_any(e_fields)}{own_e} "
            "RETURN e.episode_id AS id, e.title AS title, 'episode' AS kind, "
            "e.domain AS domain, '' AS one_liner, '' AS props_raw, "
            f"coalesce(e.tags, []) AS tags, {_VALIDITY_EMPTY} "),
        "entity": (
            f"MATCH (en:Entity) WHERE {_any(en_fields)}{own_en} "
            "RETURN en.entity_id AS id, en.title AS title, 'entity' AS kind, "
            "coalesce(en.domain, '') AS domain, '' AS one_liner, "
            "en.props AS props_raw, "
            f"coalesce(en.tags, []) AS tags, {_validity_cols('en')}"),
    }
    cypher = "UNION ALL ".join(q for k, q in branches.items() if not kinds or k in kinds)
    rows = store.run(cypher, params)
    mirror_iv = (_mirror_validity(store, [r.get("id") for r in rows], owner=owner)
                 if doc_intervals and (scope is not None or not historical) else {})
    scored: list[dict] = []
    dropped: set = set()
    best_dropped = (0, 0)
    for r in rows:
        props = _props_values_text(r.get("props_raw"))
        if scope is not None or not historical:
            if not temporal.interval_visible(*(mirror_iv.get(r.get("id")) or _row_validity(r)),
                                             historical=historical, scope=scope):
                dropped.add(r.get("id"))
                _dt_ = sum(1 for t in toks if t in str(r.get("title") or "").lower())
                _dh_ = sum(1 for t in toks
                           if t in str(r.get("title") or "").lower()
                           or t in str(r.get("one_liner") or "").lower()
                           or t in props)
                best_dropped = (max(best_dropped[0], _dh_), max(best_dropped[1], _dt_))
                continue
        title = str(r.get("title") or "").lower()
        one = str(r.get("one_liner") or "").lower()
        tags_text = (" ".join(str(t) for t in (r.get("tags") or [])).lower()
                     if r.get("kind") == "entity" else "")
        nid = str(r.get("id") or "").lower()
        n_title = sum(1 for t in toks if t in title)
        n_one = sum(1 for t in toks if t in one)
        n_tags = sum(1 for t in toks if t in tags_text) if tags_text else 0
        n_props = sum(1 for t in toks if t in props)
        hit = sum(1 for t in toks
                  if t in title or t in one or (tags_text and t in tags_text)
                  or t in props or (_id_token(t) and t in nid))
        if not hit:
            continue
        where = ("title" if n_title else "one_liner" if n_one
                 else "tags" if n_tags else "props" if n_props else "id")
        scored.append({"id": r.get("id"), "title": r.get("title"), "kind": r.get("kind"),
                       "domain": r.get("domain") or "", "matched_in": where,
                       "hit_tokens": hit, "title_tokens": n_title,
                       "token_total": len(toks)})
    if stats is not None:
        stats["candidate_count"] = len(scored)
        stats["candidate_count_capped"] = len(scored) > NODE_SCAN_CAP
        stats["dropped_ids"] = dropped
        stats["dropped_not_current"] = len(dropped)
        stats["best_dropped_score"] = best_dropped
    from heapq import nsmallest
    return nsmallest(min(NODE_SCAN_CAP, max(1, int(limit))), scored,
                     key=lambda r: (-r["hit_tokens"], -r["title_tokens"],
                                    _FIELD_RANK.get(r["matched_in"], 9), str(r["id"])))


def _graph_arm_search(store, chunk_ids: list[str], *, owner: str | None = None,
                      limit: int = 20) -> list[dict]:
    if not chunk_ids:
        return []
    if owner:
        params: dict = {"ids": pkns.keys(owner, list(chunk_ids)), "owner": owner}
        head = (
            "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
            "WHERE ch.chunk_id IN $ids AND ch.owner_id = $owner AND c.owner_id = $owner "
        )
        own_nb = " AND nb.owner_id = $owner"
    elif pkns.enabled():
        params = {"ids": list(chunk_ids), "sep": pkns.SEP}
        head = (
            "UNWIND $ids AS lid MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
            "WHERE ch.chunk_id = lid OR ch.chunk_id = coalesce(ch.owner_id, '') + $sep + lid "
        )
        own_nb = ""
    else:
        params = {"ids": list(chunk_ids)}
        head = "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) WHERE ch.chunk_id IN $ids "
        own_nb = ""
    cypher = (
        head +
        "OPTIONAL MATCH (c)-[r]-(nb:Concept) "
        f"WHERE nb.concept_id <> c.concept_id{own_nb} "
        "RETURN ch.chunk_id AS chunk_id, c.concept_id AS id, c.title AS title, "
        "c.domain AS domain, nb.concept_id AS nb_id, nb.title AS nb_title, "
        "nb.domain AS nb_domain"
    )
    rows = store.run(cypher, params)
    rank = {cid: i for i, cid in enumerate(chunk_ids)}
    direct: dict[str, dict] = {}
    neigh: dict[str, dict] = {}
    for r in rows:
        cid = r.get("id")
        if not cid:
            continue
        cr = rank.get(r.get("chunk_id"), 10 ** 9)
        cur = direct.get(cid)
        if cur is None or cr < cur["_r"]:
            direct[cid] = {"id": cid, "title": r.get("title"),
                           "domain": r.get("domain"), "_r": cr}
        nb = r.get("nb_id")
        if nb and nb != cid:
            cur = neigh.get(nb)
            if cur is None or cr < cur["_r"]:
                neigh[nb] = {"id": nb, "title": r.get("nb_title"),
                             "domain": r.get("nb_domain"), "_r": cr}
    for cid in direct:
        neigh.pop(cid, None)
    ordered = (sorted(direct.values(), key=lambda x: (x["_r"], x["id"]))
               + sorted(neigh.values(), key=lambda x: (x["_r"], x["id"])))
    out = [{"id": x["id"], "title": x.get("title") or x["id"], "kind": "concept",
            "domain": x.get("domain") or "", "matched_in": "graph",
            "hit_tokens": 0, "title_tokens": 0}
           for x in ordered]
    return out[:max(1, int(limit))]


def _domains_for_ids(store, ids: list[str], *, owner: str | None = None,
                     failures: list | None = None) -> dict:
    if not ids:
        return {}
    out: dict[str, str] = {}
    for label, pk in (("Concept", "concept_id"), ("Record", "record_id"),
                      ("Decision", "decision_id"), ("Episode", "episode_id"),
                      ("Entity", "entity_id")):
        where = f"WHERE n.{pk} IN $ids"
        params: dict = {"ids": pkns.keys(owner, list(ids))}
        if owner:
            where += " AND n.owner_id = $o"
            params["o"] = owner
        try:
            rows = store.run(f"MATCH (n:{label}) {where} "
                             f"RETURN n.{pk} AS id, n.domain AS domain", params) or []
        except Exception:
            if failures is not None:
                failures.append(label)
            continue
        for r in rows:
            if r.get("id"):
                out[r["id"]] = r.get("domain") or ""
    return out


def _validity_for_ids(store, ids: list[str], *, owner: str | None = None) -> dict:
    if not ids:
        return {}
    out: dict[str, tuple[str, str]] = {}
    params: dict = {"ids": pkns.keys(owner, list(ids))}
    own = ""
    if owner:
        own = " AND n.owner_id = $o"
        params["o"] = owner
    for r in store.run("MATCH (n:Record) WHERE n.record_id IN $ids" + own
                       + " RETURN n.record_id AS id, " + _validity_cols("n"), params) or []:
        if r.get("id"):
            out[r["id"]] = (r.get("valid_from") or "", r.get("valid_until") or "")
    for r in store.run("MATCH (n:Concept) WHERE n.concept_id IN $ids" + own
                       + " RETURN n.concept_id AS id, " + _validity_cols("n"), params) or []:
        if r.get("id") and (r.get("valid_from") or r.get("valid_until")):
            out[r["id"]] = (r.get("valid_from") or "", r.get("valid_until") or "")
    for r in store.run("MATCH (n:Decision) WHERE n.decision_id IN $ids" + own
                       + " RETURN n.decision_id AS id, " + _validity_cols("n"), params) or []:
        if r.get("id"):
            out[r["id"]] = (r.get("valid_from") or "", r.get("valid_until") or "")
    out.update(_mirror_validity(store, ids, owner=owner))
    return out


_SEM_GAP = 0.010


def _fuse_node_hits(title_hits: list[dict], graph_hits: list[dict], *,
                    top_k: int, vec_hits: list[dict] | None = None) -> list[dict]:
    membership: dict = {}
    arms_in = [("title", title_hits), ("graph", graph_hits),
               ("semantic", vec_hits or [])]
    for name, rows_ in arms_in:
        for r in rows_:
            membership.setdefault(r.get("id"), set()).add(name)
    lists = [rows_ for _, rows_ in arms_in if rows_]
    if len(lists) < 2:
        out = lists[0] if lists else []
        for r in out:
            r.pop("_direct_id", None)
            r["arms"] = sorted(membership.get(r.get("id"), []))
        return out
    by_graph = {r.get("id"): r for r in graph_hits}
    sem = [by_graph.get(r.get("id"), r) for r in (vec_hits or [])]
    fused = rrf_fuse([rows_ for rows_ in (title_hits, sem, graph_hits) if rows_], top_k=top_k)
    direct = [r for r in title_hits if r.get("_direct_id")]
    if direct:
        by_f = {r.get("id"): r for r in fused}
        lead = [by_f.get(r.get("id"), r) for r in direct]
        lead_ids = {r.get("id") for r in lead}
        fused = (lead + [r for r in fused if r.get("id") not in lead_ids])[:top_k]
    for r in fused:
        r.pop("_direct_id", None)
        r["arms"] = sorted(membership.get(r.get("id"), []))
    return fused


_RUNTIME_STAMP_OWNERS = 256


def _stored_runtimes(store, owner: str | None) -> frozenset[str]:
    gen = vector_generation()
    cache = getattr(getattr(store, "_b", store), "runtime_stamps", None)
    key = owner or ""
    hit = cache.get(key) if isinstance(cache, dict) else None
    if hit is not None and hit[0] == gen:
        return hit[1]
    stored: set[str] = set()
    for table in ("ChunkVec", "NodeVec"):
        where = " WHERE v.owner_id = $owner" if owner else ""
        rows = store.run(
            f"MATCH (v:{table}){where} RETURN DISTINCT v.encoder_runtime AS runtime",
            {"owner": owner} if owner else {}) or []
        stored.update(str(row.get("runtime") or "") for row in rows)
    stamps = frozenset(stored)
    if isinstance(cache, dict):
        if len(cache) >= _RUNTIME_STAMP_OWNERS:
            cache.clear()
        cache[key] = (gen, stamps)
    return stamps


def _encoder_runtime_warning(store, owner: str | None, runtime: str) -> str:
    try:
        stored = _stored_runtimes(store, owner)
    except Exception as exc:
        return f"encoder runtime check failed: {type(exc).__name__}"
    if not stored:
        return ""
    known = stored - {""}
    if known - {runtime}:
        return ("query/stored encoder runtime mismatch: "
                f"query={runtime}; stored={','.join(sorted(known))}"
                + ("; some stored vectors are unknown" if "" in stored else ""))
    if "" in stored:
        return UNSTAMPED_RUNTIME_NOTE
    return ""


def _mirror_models(store, owner: str | None) -> frozenset[str]:
    gen = node_vector_generation()
    cache = getattr(getattr(store, "_b", store), "mirror_models", None)
    key = owner or ""
    hit = cache.get(key) if isinstance(cache, dict) else None
    if hit is not None and hit[0] == gen:
        return hit[1]
    where = " WHERE v.owner_id = $owner" if owner else ""
    rows = store.run(f"MATCH (v:NodeVec){where} RETURN DISTINCT v.model AS model",
                     {"owner": owner} if owner else {}) or []
    models = frozenset(str(row.get("model") or "") for row in rows)
    if isinstance(cache, dict):
        if len(cache) >= _RUNTIME_STAMP_OWNERS:
            cache.clear()
        cache[key] = (gen, models)
    return models


def _node_model_mismatch(store, owner: str | None, query_model: str | None) -> dict | None:
    if not query_model:
        return None
    try:
        models = _mirror_models(store, owner)
    except Exception:
        raise RuntimeError("node_vector_model_unavailable") from None
    other = sorted(models - {"", query_model})
    if not other:
        return None
    return {"query_model": query_model, "mirror_models": other}


def _title_arm(store, query, *, continuation, owner, mode, historical, known_at,
               _wide, _nk, _kw, _scope, _until, _vstats, _vnote,
               _validity, _degraded: list[dict] | None = None,
               _logged: set[tuple[str, str]] | None = None) -> tuple[list[dict], dict]:
    patch: dict = {}
    title_hits: list[dict] = []
    try:
        if not continuation:
            direct_hits = ididx.read_direct_nodes(store, query, owner=owner, **_kw)
            if direct_hits and (_scope is not None or not historical):
                _dvf = _validity_for_ids(store, [h["id"] for h in direct_hits], owner=owner)
                direct_hits, _ = temporal.filter_node_hits(
                    store, direct_hits, owner=owner, mode=mode,
                    historical=historical, scope=_scope, validity_map=_dvf)
            title_hits = _node_fallback_search(store, query, limit=NODE_SCAN_CAP if _wide else _nk, owner=owner,
                                               historical=True if mode == "current" else historical, stats=_vstats,
                                               scope=None if mode == "current" else _scope,
                                               doc_intervals=True, **_kw)
            if direct_hits:
                seen_d = {h["id"] for h in direct_hits}
                by_t = {h.get("id"): h for h in title_hits}
                merged_direct = []
                for dh in direct_hits:
                    th = by_t.get(dh["id"])
                    merged_direct.append({**dh, **th, "_direct_id": True} if th else {**dh, "_direct_id": True})
                title_hits = merged_direct + [h for h in title_hits if h.get("id") not in seen_d]
            if mode == "current":
                temporal.finish_nodes(store, title_hits, owner=owner, scope=_scope, current=True, known_at=known_at, stats=_vstats,
                                      window=0)
                if _vstats.get("current_hidden"):
                    _validity.set("validity_filtered", len(_vstats["current_hidden"]))
                    _validity.flush(patch)
                if known_at:
                    patch["known_at_filtered"] = len(_vstats.get("known_hidden", ()))
                    patch["known_at_unknown"] = len(_vstats.get("known_unknown", ()))
            elif known_at:
                title_hits = _known_at_nodes(store, title_hits, owner=owner, until=_until,
                                             stats=_vstats)[:_nk]
    except Exception as exc:
        title_hits = []
        patch["node_error"] = f"{type(exc).__name__}: {exc}"
        if _degraded is not None:
            from store import arm_errors
            arm_errors.record_degraded(
                _degraded, arm="title", error=arm_errors.error_kind(exc),
                detail=f"{type(exc).__name__}: {exc}", owner=owner, logged=_logged)
    if _vstats.get("dropped_not_current"):
        _validity.set("validity_filtered", _vstats["dropped_not_current"] + len(_vstats.get("current_hidden", ())))
        _validity.set("validity_best_dropped", list(_vstats.get("best_dropped_score") or (0, 0)))
        _validity.set("validity_note", _vnote)
        _validity.flush(patch)
    patch["node_hits"] = title_hits
    return title_hits, patch


def _chunk_stage(store, query, query_embedding, *, filters, owner, kinds, top_k, cfg,
                 _vstats, known_at, mode, _until, _scope,
                 _validity, historical: bool = False,
                 _degraded: list[dict] | None = None,
                 _logged: set[tuple[str, str]] | None = None) -> tuple[list[dict], bool, int, dict]:
    patch: dict = {}
    chunk_filters = dict(filters or {})
    patch["node_window"] = {"pagination": "first_page_only", "total_count_scope": "chunks",
                            "limit": max(1, int(top_k)),
                            "lexical_candidates": _vstats.get("candidate_count"),
                            "lexical_candidates_capped": bool(_vstats.get("candidate_count_capped")),
                            "candidate_limit": NODE_SCAN_CAP}
    if kinds:
        patch["node_window"]["kinds"] = list(kinds)
    scoped_ok = True
    if owner:
        chunk_filters["owner_id"] = owner
        scoped_ok = bool(flag(store, "scoped_chunk_search"))
    pool: list[dict] = []
    vnote = ""
    ran: list[str] = []
    arm_capped = False
    kw_gated = False
    exact_stats: dict = {}
    try:
        if not scoped_ok:
            raise _UnscopedChunkSearch(
                "owner scope requested but this store does not support "
                "owner-filtered chunk search")
        pool, vnote, ran, arm_capped, kw_gated = _chunk_arms(
            store, query, query_embedding, SEARCH_POOL_CAP, chunk_filters or None,
            exact_stats=exact_stats, historical=historical, mode=mode,
            known_at=known_at, _until=_until, _scope=_scope, _validity=_validity)
        patch["executed"] = True
    except _UnscopedChunkSearch as exc:
        patch["error"] = f"owner_scope_unsupported: {exc}"
        patch["note"] = patch["error"]
    except Exception as exc:
        if _classify_chunk_error(exc) != "index_missing":
            patch["error"] = f"{_classify_chunk_error(exc)}: {type(exc).__name__}: {exc}"
            patch["note"] = patch["error"]
        else:
            n = _chunk_count(store)
            builder = operation(store, "ensure_search_indexes")
            if n == 0:
                patch["executed"] = True
                patch["note"] = "no chunks indexed — node_hits only"
            elif flag(store, "fts_index_remnant"):
                patch["error"] = patch["note"] = f"fts_index_remnant: {_FTS_REMNANT}"
            elif builder is None:
                patch["error"] = f"index_missing: {type(exc).__name__}: {exc}"
                patch["note"] = patch["error"]
            else:
                try:
                    builder(dim=None)
                    exact_stats.clear()
                    pool, vnote, ran, arm_capped, kw_gated = _chunk_arms(
                        store, query, query_embedding, SEARCH_POOL_CAP,
                        chunk_filters or None, exact_stats=exact_stats,
                        historical=historical, mode=mode, known_at=known_at,
                        _until=_until, _scope=_scope, _validity=_validity)
                    patch["executed"] = True
                    patch["note"] = "search index built on demand"
                except Exception as exc2:
                    patch["error"] = (f"index_build_failed: "
                                      f"{type(exc2).__name__}: {exc2}")
                    patch["note"] = patch["error"]
    patch["arms"] = "+".join(_ARM_LABEL[a] for a in ran) or "none"
    exact_public = {k: exact_stats[k] for k in ("terms", "docs", "pinned", "capped", "index", "error")
                    if k in exact_stats}
    if exact_public:
        patch["exact"] = exact_public
    if kw_gated:
        patch["keyword_gated"] = True
    if query_embedding is not None and "semantic" not in ran and patch.get("error"):
        patch.setdefault("vector_note", patch["error"])
    if vnote:
        patch["vector_note"] = vnote
    if _degraded is not None:
        from store import arm_errors
        if patch.get("error"):
            err_kind = str(patch["error"]).split(":", 1)[0].strip() or "keyword_arm_failed"
            arm_errors.record_degraded(
                _degraded, arm="keyword", error=err_kind, detail=str(patch["error"]),
                owner=owner, logged=_logged)
        if "_vector_error" in exact_stats:
            vk, vd = exact_stats["_vector_error"]
            arm_errors.record_degraded(
                _degraded, arm="vector", error=vk, detail=vd, owner=owner, logged=_logged)
        if "error" in exact_stats:
            arm_errors.record_degraded(
                _degraded, arm="exact",
                error=exact_stats.get("error_kind") or "exact_arm_failed",
                detail=str(exact_stats["error"]), owner=owner, logged=_logged)

    pool.sort(key=lambda r: (-(float(r.get("rrf_score") or r.get("score") or 0.0)),
                             str(r.get("id") or "")))
    _withheld = False
    _chunk_known_hidden = int(exact_stats.get("_known_hidden") or 0)
    if known_at and mode != "current" and pool:
        try:
            pool, _pool_known = _known_at_pool(store, pool, owner=owner, until=_until)
            _chunk_known_hidden += _pool_known
        except Exception as exc:
            pool, _withheld, _chunk_known_hidden = [], True, 0
            patch["partial"] = True
            patch["temporal_error"] = f"{type(exc).__name__}: {exc}"
    if mode == "current":
        try:
            _exact_val = int(exact_stats.get("_validity_hidden") or 0)

            def _on_cut(n: int) -> None:
                _validity.add("validity_filtered", n)
                _validity.set("doc_validity_filtered", _exact_val + n)
                _validity.flush(patch)

            filtered = temporal.filter_doc_rows(
                store, pool, owner=owner, mode="current", historical=False,
                scope=_scope, known_at=known_at, doc_id_fn=_row_doc_id,
                keep_temporal=True, on_validity_cut=_on_cut)
            pool = filtered["rows"]
            _lin_drop = filtered["dropped_lineage_rows"]
            _validity.add("validity_filtered", _lin_drop)
            _validity.add("doc_validity_filtered", _lin_drop)
            _validity.flush(patch)
            _chunk_known_hidden += filtered["dropped_known_rows"]
        except Exception as exc:
            pool, _withheld = [], True
            patch["partial"] = True
            patch["temporal_error"] = f"{type(exc).__name__}: {exc}"
        temporal.current_order(pool)
        patch["_current_doc_temporal"] = {r["doc_id"]: r["temporal"] for r in pool}
    patch["total_count"] = len(pool)
    if arm_capped or len(pool) >= SEARCH_POOL_CAP:
        patch["total_count_capped"] = True
    return pool, _withheld, _chunk_known_hidden, patch


def _paginate(store, query, pool, *, cursor, off, want_eid, want_arms, qh, top_k, detail,
              owner, mode, historical, _scope, _withheld, base,
              _validity) -> tuple[bool, dict]:
    patch: dict = {}
    stubs: dict[str, dict] = {}
    for r in pool:
        stubs.setdefault(_row_doc_id(r), {"doc_id": _row_doc_id(r)})
    meta_error = None
    try:
        validity = _attach_doc_titles(store, list(stubs.values()), owner=owner,
                                      include_titles=detail != "full")
    except Exception as exc:
        meta_error, validity = exc, {}
    pre_total = len(pool)
    if meta_error is None:
        pool = _drop_retired_doc_rows(
            pool, validity, historical=True if mode == "current" else historical,
            scope=None if mode == "current" else _scope, acc=_validity)
    total = len(pool)
    if total != pre_total:
        patch["total_count"] = total
    if cursor and not base.get("error") and not _withheld and (
            off >= len(pool)
            or (want_arms is not None and want_arms != base["arms"])
            or (want_eid is not None
                and str(pool[off].get("id") or "") != str(want_eid))):
        patch["note"] = patch["error"] = (
            "stale_cursor: results changed since this cursor was issued; "
            "restart from the first page")
        patch["executed"] = False
        return True, patch
    page = pool[off:off + max(1, int(top_k))]
    next_off = off + len(page)
    patch["has_more"] = next_off < len(pool)
    if patch["has_more"]:
        patch["next_cursor"] = cursor_encode(
            {"v": 1, "off": next_off, "qh": qh,
             "eid": str(pool[next_off].get("id") or ""), "tc": total,
             "arms": base["arms"]})
    if detail == "full":
        patch["rows"] = [dict(r) for r in page]
        for r in patch["rows"]:
            rid = str(r.get("id") or "")
            r["doc_id"] = rid.rsplit("#", 1)[0] if "#" in rid else ""
    else:
        from store.lexical import lex_tokens
        qtok = lex_tokens(query)
        patch["rows"] = [_summary_row(r, qtok) for r in page]
    if meta_error is None:
        for r in patch["rows"]:
            stub = stubs.get(_row_doc_id(r)) or {}
            if "temporal" in stub:
                r["temporal"] = copy.deepcopy(stub["temporal"])
                for key in temporal.FLAT:
                    if key in stub:
                        r.setdefault(key, copy.deepcopy(stub[key]))
            if stub.get("doc_title"):
                r["doc_title"] = stub["doc_title"]
        _validity.flush(patch)
    else:
        exc = meta_error
        patch["partial"] = True
        patch["temporal_error"] = f"{type(exc).__name__}: {exc}"
        if (mode != "current" and (_scope is not None or not historical)
                and not _predates_column(exc)):
            patch["rows"] = []
            patch["total_count"] = 0
            patch["has_more"] = False
            patch.pop("next_cursor", None)
    patch["page"] = {"offset": off, "limit": max(1, int(top_k)), "fingerprint": qh}
    return False, patch


def _node_semantic_arm(store, query_embedding, *, continuation, owner, query_model,
                       _wide, _nk, _kw, _scope, historical, mode, known_at, _until,
                       _vstats, base, _degraded: list[dict] | None = None,
                       _logged: set[tuple[str, str]] | None = None) -> tuple[list[dict], tuple | None, str | None, dict]:
    patch: dict = {}
    vec_hits: list[dict] = []
    _sem_decisive: str | None = None
    _sem_lead: tuple | None = None
    if query_embedding is not None and not continuation:
        patch["node_semantic"] = {"state": "complete", "freshness": "not_checked",
                                  "refresh": "release_boundary", "scope": "returned_candidates"}
        try:
            _mismatch = _node_model_mismatch(store, owner, query_model)
            if _mismatch:
                patch["node_semantic"].update(
                    state="model_mismatch",
                    reason="node mirror holds vectors from another model; "
                           "the node meaning arm is off until the mirror is rebuilt",
                    **_mismatch)
            _fetch_wide = _wide or _scope is not None or not historical
            _raw = [] if _mismatch else store_search(
                store, "node_vector", query_embedding, max(SEARCH_POOL_CAP, _nk) if _fetch_wide else _nk,
                Filter.of(owner_id=owner, kind=_kw.get("kinds"))) or []
            validator = getattr(store, "validate_node_vector_hits", None)
            if callable(validator) and not _mismatch:
                _raw, state = validator(_raw, owner=owner)
                patch["node_semantic"].update(state)
                if state.get("stale_candidates") or state.get("missing_candidates"):
                    patch["node_semantic"]["state"] = "partial"
            if not _mismatch and not _raw and not any(
                    patch["node_semantic"].get(k) for k in ("stale_candidates", "missing_candidates")):
                counter = getattr(store, "node_vector_count", None)
                if callable(counter):
                    count = counter(owner=owner)
                    patch["node_semantic"].update(stored_vectors=count,
                        stored_vectors_scope="owner" if owner else "local_unscoped")
                    if count == 0:
                        patch["node_semantic"].update(state="empty_mirror", freshness="not_checked")
            if (_scope is not None or not historical) and _raw:
                _vf = _validity_for_ids(
                    store, [h.get("id") for h in _raw if h.get("id")], owner=owner)
                _raw, _ = temporal.filter_node_hits(
                    store, _raw, owner=owner, mode=mode, historical=historical,
                    scope=_scope, validity_map=_vf, stats=_vstats, track_distance=True)
            if known_at and mode != "current":
                _raw = _known_at_nodes(store, _raw, owner=owner, until=_until,
                                       stats=_vstats)
            if mode != "current":
                _raw = _raw[:_nk]
            vec_hits = [{"id": h.get("id"),
                         "title": h.get("title") or h.get("text") or "",
                         "kind": h.get("kind") or "",
                         "matched_in": "semantic", "hit_tokens": 0,
                         "title_tokens": 0, "token_total": 0,
                         "distance": h.get("distance")}
                        for h in _raw]
            _dom_fail: list[str] = []
            _doms = _domains_for_ids(
                store, [h["id"] for h in vec_hits if h.get("id")], owner=owner,
                failures=_dom_fail)
            for _h in vec_hits:
                if _h.get("id") in _doms:
                    _h["domain"] = _doms[_h["id"]]
            if _dom_fail:
                patch["node_domain_error"] = "domain lookup failed: " + ", ".join(_dom_fail)
            if len(_raw) > 1:
                try:
                    _gap = float(_raw[1]["distance"]) - float(_raw[0]["distance"])
                    _sem_lead = (_raw[0].get("id"), round(_gap, 6))
                    if _gap >= _SEM_GAP:
                        _sem_decisive = _raw[0].get("id")
                except (TypeError, ValueError, KeyError):
                    pass
        except Exception as exc:
            from store import arm_errors
            if "node_error" not in base:
                patch["node_error"] = f"{type(exc).__name__}: {exc}"
            if isinstance(exc, arm_errors.VectorWidthMismatch):
                code = "vector_width_mismatch"
            else:
                code = str(exc) if str(exc) in ("node_vector_extension_unavailable",
                    "node_vector_query_failed", "node_vector_validation_failed",
                    "node_vector_status_unavailable",
                    "node_vector_model_unavailable") else "node_semantic_failed"
            patch["node_semantic"].update(state="degraded", error=code)
            if _degraded is not None:
                arm_errors.record_degraded(
                    _degraded, arm="vector", error=code,
                    detail=f"{type(exc).__name__}: {exc}", owner=owner, logged=_logged)
    return vec_hits, _sem_lead, _sem_decisive, patch


def _drop_invalid_graph_hits(store, graph_hits, base, patch, *, owner, historical, _scope,
                             _vstats, _vnote) -> list[dict]:
    if not graph_hits:
        return graph_hits
    iv = _validity_for_ids(store, [h.get("id") for h in graph_hits if h.get("id")], owner=owner)
    keep, fresh = temporal.filter_node_hits(
        store, graph_hits, owner=owner, historical=historical, scope=_scope,
        validity_map=iv, stats=_vstats)
    if fresh:
        acc = Validity(base)
        acc.add("validity_filtered", fresh)
        acc.default("validity_note", _vnote)
        acc.flush(patch)
    return keep


def _fuse_graph_arm(store, base, title_hits, vec_hits, *, owner, kinds, known_at, mode, _nk,
                    _until, _vstats, _chunk_known_hidden, _sem_lead, _sem_decisive,
                    historical=False, _scope=None, _vnote="",
                    _degraded: list[dict] | None = None,
                    _logged: set[tuple[str, str]] | None = None) -> dict:
    patch: dict = {}
    try:
        chunk_ids = [r.get("id") for r in base.get("rows", []) if r.get("id")]
        need_filter = mode == "current" or bool(known_at) or _scope is not None or not historical
        if kinds and "concept" not in kinds:
            graph_hits = []
        else:
            graph_hits = _graph_arm_search(
                store, chunk_ids, owner=owner,
                limit=NODE_SCAN_CAP if need_filter else _nk)
            if known_at and mode != "current":
                graph_hits = _known_at_nodes(
                    store, graph_hits, owner=owner, until=_until, stats=_vstats)
                patch["known_at_filtered"] = _chunk_known_hidden + len(_vstats.get("known_hidden", ()))
            if mode != "current" and (_scope is not None or not historical):
                graph_hits = _drop_invalid_graph_hits(
                    store, graph_hits, base, patch, owner=owner, historical=historical,
                    _scope=_scope, _vstats=_vstats, _vnote=_vnote)
            if mode != "current":
                graph_hits = graph_hits[:_nk]
        patch["node_hits"] = _fuse_node_hits(title_hits, graph_hits, top_k=NODE_SCAN_CAP if mode == "current" else _nk,
                                             vec_hits=vec_hits)
        _dist = {h["id"]: h.get("distance") for h in vec_hits if h.get("id")}
        for _r in patch["node_hits"]:
            _rid = _r.get("id")
            if _rid in _dist:
                _r["distance"] = _dist[_rid]
            if _sem_lead and _rid == _sem_lead[0]:
                _r["sem_lead"] = _sem_lead[1]
            if _sem_decisive and _rid == _sem_decisive:
                _r["sem_decisive"] = True
    except Exception as exc:
        if "node_error" not in base:
            patch["node_error"] = f"{type(exc).__name__}: {exc}"
        if _degraded is not None:
            from store import arm_errors
            arm_errors.record_degraded(
                _degraded, arm="graph", error=arm_errors.error_kind(exc),
                detail=f"{type(exc).__name__}: {exc}", owner=owner, logged=_logged)
        patch["node_hits"] = _fuse_node_hits(title_hits, [], top_k=NODE_SCAN_CAP if mode == "current" else _nk,
                                             vec_hits=vec_hits)
    return patch


def _search(query: str, *, query_embedding: list[float] | None = None,
           top_k: int = 5, filters: dict | None = None, owner: str | None = None,
           cursor: str | None = None, detail: str = "summary",
           historical: bool = False, as_of: str | None = None,
           mode: str | None = None, known_at: str | None = None,
           query_runtime: str | None = None,
           query_model: str | None = None,
           node_k: int | None = None,
           kinds=None,
           cfg=None, store=None,
           _mode_scope: tuple) -> dict:
    cfg = cfg or load_config()
    top_k = max(1, int(top_k))
    detail = "full" if (detail or "").strip().lower() == "full" else "summary"
    base = {"kind": "search", "executed": False, "rows": [], "node_hits": [],
            "arms": "none",
            "total_count": 0, "has_more": False, "next_cursor": None}
    try:
        kinds = parse_kinds(kinds)
    except ValueError as exc:
        base["note"] = base["error"] = f"invalid_kinds: {exc}"
        return base
    _kw = {"kinds": kinds} if kinds else {}
    qh = query_fingerprint(query, owner, filters, detail, as_of, mode=mode,
                            historical=historical, known_at=known_at, kinds=kinds)
    historical, _scope, _scope_info = _mode_scope
    if mode:
        base["mode"] = mode
        base["claim_assessment_scope"] = "retrieved_candidates"
    if known_at and not temporal.time_scope(known_at):
        base["error"] = f"invalid_time_scope: invalid known_at {known_at!r}"
        return base
    off, want_eid, want_arms = 0, None, None
    if cursor:
        try:
            c = cursor_decode(cursor)
            if c.get("qh") != qh:
                raise ValueError(
                    "invalid_cursor: cursor was issued for a different query/scope")
            off = max(0, int(c.get("off") or 0))
            want_eid = c.get("eid")
            want_arms = c.get("arms")
        except (TypeError, ValueError) as exc:
            base["note"] = base["error"] = str(exc)
            return base
    owns = store is None
    if owns:
        store = open_store(cfg)
    if store is None:
        base["note"] = base["error"] = "no reachable store"
        return base
    continuation = bool(cursor)
    try:
        _vstats: dict = {}
        _validity = Validity()
        _degraded: list[dict] = []
        _logged: set[tuple[str, str]] = set()
        if _scope_info:
            base["time_scope"] = _scope_info
        _vnote = (f"hid nodes whose claim did not hold during {_scope_info['as_of']}; "
                  "drop as_of for today's view"
                  if _scope is not None else
                  "hid nodes whose claim is no longer current; "
                  "pass historical=true to include them")
        _wide = mode == "current" or bool(known_at)
        _nk = max(top_k, node_k or 0)
        _until = temporal.instant(temporal.time_scope(known_at)[1]) if known_at else None
        title_hits, _title_patch = _title_arm(
            store, query, continuation=continuation, owner=owner, mode=mode,
            historical=historical, known_at=known_at, _wide=_wide, _nk=_nk, _kw=_kw,
            _scope=_scope, _until=_until, _vstats=_vstats, _vnote=_vnote, _validity=_validity,
            _degraded=_degraded, _logged=_logged)
        base.update(_title_patch)

        pool, _withheld, _chunk_known_hidden, _chunk_patch = _chunk_stage(
            store, query, query_embedding, filters=filters, owner=owner, kinds=kinds,
            top_k=top_k, cfg=cfg, _vstats=_vstats, known_at=known_at, mode=mode,
            _until=_until, _scope=_scope, _validity=_validity, historical=historical,
            _degraded=_degraded, _logged=_logged)
        base.update(_chunk_patch)
        _stale, _page_patch = _paginate(
            store, query, pool, cursor=cursor, off=off, want_eid=want_eid,
            want_arms=want_arms, qh=qh, top_k=top_k, detail=detail, owner=owner, mode=mode,
            historical=historical, _scope=_scope, _withheld=_withheld, base=base,
            _validity=_validity)
        base.update(_page_patch)
        if _stale:
            if _degraded:
                base["degraded_arms"] = _degraded
            return base

        vec_hits, _sem_lead, _sem_decisive, _sem_patch = _node_semantic_arm(
            store, query_embedding, continuation=continuation, owner=owner,
            query_model=query_model, _wide=_wide, _nk=_nk, _kw=_kw, _scope=_scope,
            historical=historical, mode=mode, known_at=known_at, _until=_until,
            _vstats=_vstats, base=base, _degraded=_degraded, _logged=_logged)
        base.update(_sem_patch)
        if _vstats.get("dropped_not_current"):
            _validity.set("validity_filtered", (_vstats["dropped_not_current"]
                                                + int(_validity.get("doc_validity_filtered") or 0)
                                                + len(_vstats.get("current_hidden", ()))))
            _validity.default("validity_best_dropped",
                              list(_vstats.get("best_dropped_score") or (0, 0)))
            _validity.default("validity_note", _vnote)
        if "best_dropped_distance" in _vstats:
            _validity.set("validity_best_dropped_distance", round(_vstats["best_dropped_distance"], 6))
        _validity.flush(base)

        if query_embedding is not None and query_runtime is not None:
            runtime_note = _encoder_runtime_warning(store, owner, query_runtime)
            if runtime_note:
                old_note = base.get("vector_note")
                base["vector_note"] = (f"{old_note}; {runtime_note}" if old_note
                                       else runtime_note)
                base["encoder_runtime_warning"] = True

        if known_at:
            base["known_at_filtered"] = _chunk_known_hidden + len(_vstats.get("known_hidden", ()))
        if continuation:
            base["node_hits"] = []
            base["node_hits_omitted"] = "first_page_only"
            if _degraded:
                base["degraded_arms"] = _degraded
            return base
        _graph_patch = _fuse_graph_arm(
            store, base, title_hits, vec_hits, owner=owner, kinds=kinds, known_at=known_at,
            mode=mode, _nk=_nk, _until=_until, _vstats=_vstats,
            _chunk_known_hidden=_chunk_known_hidden, _sem_lead=_sem_lead,
            _sem_decisive=_sem_decisive, historical=historical, _scope=_scope, _vnote=_vnote,
            _degraded=_degraded, _logged=_logged)
        base.update(_graph_patch)
        if _degraded:
            base["degraded_arms"] = _degraded
    finally:
        if owns:
            store.close()
    return base


def _temporal_failed(res: dict, exc: Exception) -> str:
    res["partial"] = True
    res["temporal_error"] = f"{type(exc).__name__}: {exc}"
    return res["temporal_error"]


def _finish_search_temporal(res: dict, store, query: str, *, mode, known_at, kwargs: dict,
                            doc_states: dict, _mode_scope: tuple) -> None:
    owner = kwargs.get("owner")
    _, scope, _ = _mode_scope
    stats: dict = {}
    _validity = Validity(res)
    hits = res.get("node_hits") or []
    try:
        window = max(int(kwargs.get("top_k") or 5), int(kwargs.get("node_k") or 0))
        temporal.finish_nodes(store, hits, owner=owner, scope=scope, current=mode == "current",
                              known_at=known_at, stats=stats, window=window)
        res["node_hits"] = hits
        if mode == "current":
            res["_old_ends"] = stats.get("old_ends") or set()
        hidden = len(stats.get("current_hidden", ()))
        if hidden:
            _validity.add("validity_filtered", hidden)
            _validity.flush(res)
    except Exception as exc:
        err = _temporal_failed(res, exc)
        if mode == "current" or known_at:
            res["node_hits"] = []
            res.setdefault("node_error", f"temporal_unavailable: {err}")
    rows = res.get("rows") or []
    for row in (res.get("node_hits") or []) + rows:
        if "temporal" not in row:
            temporal.stamp(row, {})
    try:
        if mode == "current":
            for row in rows:
                if row.get("doc_id") in doc_states:
                    row["temporal"] = dict(doc_states[row["doc_id"]])
        else:
            temporal.finish_docs(store, rows, owner=owner, scope=scope, known_at=known_at)
    except Exception as exc:
        _temporal_failed(res, exc)
    if known_at:
        until = temporal.instant(temporal.time_scope(known_at)[1])
        hidden = int(res.get("known_at_filtered") or 0) + len(stats.get("known_hidden", ()))
        unknown = set(stats.get("known_unknown", ()))
        before = list(res.get("rows") or [])
        for key in ("rows", "node_hits"):
            kept = []
            for row in res.get(key) or []:
                st_k = temporal.known_at_state(row["temporal"]["created_at"], until)
                if st_k is None:
                    unknown.add(row.get("doc_id") or row.get("id"))
                if st_k is False:
                    hidden += 1
                else:
                    kept.append(row)
            res[key] = kept
        dropped_rows = len(before) - len(res["rows"])
        if dropped_rows > 0:
            res["total_count"] = max(len(res["rows"]), int(res.get("total_count") or 0) - dropped_rows)
            if not res.get("has_more"):
                res["total_count"] = int((res.get("page") or {}).get("offset") or 0) + len(res["rows"])
        page = res.get("page")
        if isinstance(page, dict) and res["rows"] and len(res["rows"]) < len(before):
            off = int(page.get("offset") or 0)
            pos = page.get("row_offsets") or {str(r.get("id") or ""): off + i
                                              for i, r in enumerate(before)}
            page["row_offsets"] = {str(r.get("id") or ""): pos[str(r.get("id") or "")]
                                   for r in res["rows"] if str(r.get("id") or "") in pos}
        res["known_at_filtered"], res["known_at_unknown"] = hidden, len(unknown)
        res.setdefault("time_scope", {})["known_at"] = {"value": known_at,
            "from": temporal.time_scope(known_at)[0], "until": temporal.time_scope(known_at)[1]}
    if _validity.get("validity_filtered"):
        _validity.default("validity_note", "some claims are outside the selected time scope; use historical mode to include them")
        _validity.flush(res)


def _colbert_rescore_on() -> bool:
    from vinc_rag.colbert import rescore_on
    return rescore_on()


COLBERT_RESCORE_N = 20


def _colbert_rescore(store, hits: list[dict], query_colbert: str, owner: str | None):
    from vinc_rag import colbert as cb_mod
    cb = cb_mod.cached()
    head = hits[:COLBERT_RESCORE_N]
    if cb is None:
        return hits, {"state": "skipped", "reason": "colbert not configured"}
    if not head or not owner:
        return hits, {"state": "skipped", "reason": "no candidates" if not head else "no owner scope"}
    vids = [f"{owner}#{h.get('id')}" for h in head]
    got = {r["v"]: r for r in (store.run(
        "MATCH (n:NodeVec) WHERE n.vec_id IN $v RETURN n.vec_id AS v, n.colbert AS c, "
        "n.colbert_books AS b", {"v": vids}) or [])}
    missing = [v for v in vids if not (got.get(v) or {}).get("c") or got[v].get("b") != cb.id]
    if missing:
        return hits, {"state": "skipped", "reason": "tokens missing", "missing": len(missing)}
    q = cb_mod.unpack_query(query_colbert)
    for rank, (h, v) in enumerate(zip(head, vids), start=1):
        h["prod_rank"] = rank
        h["colbert"] = cb_mod.maxsim(q, cb.decode(cb_mod.unpack_codes(got[v]["c"])))
    order = sorted(range(len(head)), key=lambda i: -head[i]["colbert"])
    return [head[i] for i in order] + hits[COLBERT_RESCORE_N:], {"state": "applied", "n": len(head)}


def _demote_after_rescore(hits: list[dict], old_ends) -> None:
    hits[:COLBERT_RESCORE_N] = sorted(hits[:COLBERT_RESCORE_N], key=lambda h: h.get("id") in old_ends)


def search(query: str, *, mode: str | None = None, known_at: str | None = None, **kwargs) -> dict:
    try:
        mode_scope = temporal.mode_scope(mode, kwargs.get("historical", False), kwargs.get("as_of"), query)
        if known_at and not temporal.time_scope(known_at):
            raise ValueError("invalid known_at")
    except ValueError as exc:
        prefix = "invalid_time_scope" if "known_at" in str(exc) else "invalid_temporal_mode" if mode else "invalid_as_of"
        return {"kind": "search", "executed": False, "rows": [], "node_hits": [], "arms": "none", "total_count": 0, "has_more": False, "next_cursor": None, "error": f"{prefix}: {exc}"}
    kwargs["top_k"] = max(1, int(kwargs.get("top_k", 5)))
    query_colbert = kwargs.pop("query_colbert", None)
    rescore = bool(query_colbert) and _colbert_rescore_on()
    if rescore:
        kwargs["node_k"] = COLBERT_RESCORE_N
    store = kwargs.get("store")
    owns = store is None
    if owns:
        store = open_store(kwargs.get("cfg") or load_config())
    if store is None:
        return _search(query, mode=mode, known_at=known_at, _mode_scope=mode_scope, **kwargs)
    try:
        res = _search(query, mode=mode, known_at=known_at, _mode_scope=mode_scope, **{**kwargs, "store": store})
        doc_states = res.pop("_current_doc_temporal", {})
        if not res.get("error", "").startswith(("invalid_", "stale_cursor")):
            try:
                _finish_search_temporal(res, store, query, mode=mode, known_at=known_at,
                                        kwargs=kwargs, doc_states=doc_states, _mode_scope=mode_scope)
            except Exception as exc:
                err = _temporal_failed(res, exc)
                if mode == "current" or known_at:
                    res["node_hits"] = []
                    res.setdefault("node_error", f"temporal_unavailable: {err}")
                for row in (res.get("node_hits") or []) + (res.get("rows") or []):
                    if "temporal" not in row:
                        temporal.stamp(row, {})
        if rescore and not res.get("error"):
            try:
                res["node_hits"], res["node_rescore"] = _colbert_rescore(
                    store, res.get("node_hits") or [], query_colbert, kwargs.get("owner"))
            except Exception as exc:
                res["node_rescore"] = {"state": "error", "reason": f"{type(exc).__name__}: {exc}"}
        old_ends = res.pop("_old_ends", None) or set()
        if mode == "current" and (res.get("node_rescore") or {}).get("state") == "applied":
            _demote_after_rescore(res["node_hits"], old_ends)
        if mode == "current" or rescore:
            res["node_hits"] = (res.get("node_hits") or [])[:kwargs["top_k"]]
        if "node_window" in res:
            res["node_window"]["returned"] = len(res.get("node_hits") or [])
        return res
    finally:
        if owns:
            store.close()
