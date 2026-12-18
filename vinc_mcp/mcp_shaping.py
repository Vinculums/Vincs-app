# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import json
from typing import Any, Callable


def _cursor_encode(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _shrink_search_result(out: dict, budget: int) -> dict | None:
    if not isinstance(out, dict):
        return None
    rows = out.get("rows")
    page = out.get("page")
    if not isinstance(rows, list) or not rows or not isinstance(page, dict):
        return None
    if not page.get("fingerprint"):
        return None
    dropped: list = []
    while rows and len(json.dumps(out, ensure_ascii=False)) > budget:
        dropped.insert(0, rows.pop())
    if not rows:
        return None
    if dropped:
        next_off = int(page.get("offset") or 0) + len(rows)
        row_offsets = page.get("row_offsets")
        if isinstance(row_offsets, dict):
            next_off = int(row_offsets.get(str(dropped[0].get("id") or ""), next_off))
        out["has_more"] = True
        out["next_cursor"] = _cursor_encode(
            {"v": 1, "off": next_off,
             "qh": page.get("fingerprint"),
             "eid": str(dropped[0].get("id") or ""),
             "tc": out.get("total_count"), "arms": out.get("arms")})
        out["note"] = ((str(out.get("note")) + "; ") if out.get("note") else "") + \
            "page shrunk to fit the result size limit; continue with next_cursor"
    return out


def _shrink_material_lists(block: dict, over: Callable[[], bool]) -> tuple[int, int]:
    dropped_ex = dropped_ln = 0
    ex = block.get("excerpts")
    links = block.get("links")
    items = links.get("items") if isinstance(links, dict) else None
    if isinstance(ex, list):
        while ex and over():
            ex.pop()
            dropped_ex += 1
    if isinstance(items, list):
        while items and over():
            items.pop()
            dropped_ln += 1
    return dropped_ex, dropped_ln


def _shrink_brief_result(out: dict, budget: int) -> dict | None:
    if not isinstance(out, dict):
        return None

    def _size() -> int:
        return len(json.dumps(out, ensure_ascii=False))

    def _over() -> bool:
        return _size() > budget

    dropped_ex = dropped_ln = 0
    if isinstance(out.get("candidate_material"), dict):
        dropped_ex += _shrink_material_lists(out["candidate_material"], _over)[0]
    ex = out.get("excerpts")
    while isinstance(ex, list) and ex and _over():
        ex.pop()
        dropped_ex += 1
    dropped_sec = 0
    if _over() and isinstance(out.get("section"), dict):
        out.pop("section")
        dropped_sec = 1
    dropped_q = 0
    if _over() and out.get("quotes"):
        out.pop("quotes")
        dropped_q += 1
    cands = out.get("candidates")
    if isinstance(cands, list):
        for c in reversed(cands):
            if _over() and isinstance(c, dict) and c.get("quotes"):
                c.pop("quotes")
                dropped_q += 1
    de, dl = _shrink_material_lists(out, _over)
    dropped_ex += de
    dropped_ln += dl
    if _size() > budget:
        return None
    if dropped_ex or dropped_ln or dropped_sec or dropped_q:
        out["shrunk"] = {"excerpts_dropped": dropped_ex, "links_dropped": dropped_ln}
        if dropped_sec:
            out["shrunk"]["section_dropped"] = True
        if dropped_q:
            out["shrunk"]["quotes_dropped"] = dropped_q
        note = ("shrunk to fit the result size limit: dropped %d excerpt(s)%s then %d "
                "link(s); `grounds` still lists every id"
                % (dropped_ex, ", the section" if dropped_sec else "", dropped_ln))
        out["note"] = ((str(out.get("note")) + "; ") if out.get("note") else "") + note
    return out


def _shrink_graph_result(out: dict, budget: int) -> dict | None:
    if not isinstance(out, dict) or not isinstance(out.get("nodes"), list):
        return None

    def _j(v) -> int:
        return len(json.dumps(v, ensure_ascii=False))

    cur = _j(out)
    seed = out.get("seed")
    nodes = out["nodes"]
    edges = out.get("edges") if isinstance(out.get("edges"), list) else None

    ring0: set = set()
    for e in edges or []:
        if isinstance(e, dict) and seed in (e.get("source"), e.get("target")):
            ring0.add(e.get("target") if e.get("source") == seed else e.get("source"))
    ring0.discard(seed)
    all_ids = {n.get("id") for n in nodes if isinstance(n, dict)}
    ring0 &= all_ids
    far0 = all_ids - ring0 - {seed}

    dropped = {"neighbour_props": 0, "neighbour_one_liners": 0, "edge_evidence": 0}
    for key, empty, counter in (("props", {}, "neighbour_props"),
                                ("one_liner", "", "neighbour_one_liners")):
        for n in nodes:
            if cur <= budget:
                break
            if isinstance(n, dict) and n.get("id") != seed and n.get(key):
                cur += _j(empty) - _j(n[key])
                n[key] = empty
                dropped[counter] += 1
    if edges is not None:
        for e in edges:
            if cur <= budget:
                break
            if isinstance(e, dict) and e.get("evidence"):
                cur += _j("") - _j(e["evidence"])
                e["evidence"] = ""
                dropped["edge_evidence"] += 1
    dropped["far_edges"] = dropped["far_nodes"] = 0
    if edges is not None and seed and cur > budget:
        near = [e for e in edges
                if isinstance(e, dict) and seed in (e.get("source"), e.get("target"))]
        dropped["far_edges"] = len(edges) - len(near)
        edges[:] = near
        cur = _j(out)
        if cur > budget:
            keep = {seed} | ring0
            before = len(nodes)
            nodes[:] = [n for n in nodes if isinstance(n, dict) and n.get("id") in keep]
            dropped["far_nodes"] = before - len(nodes)
            cur = _j(out)
    dropped["ring_slimmed"] = dropped["ring_dropped"] = 0
    if seed and cur > budget:
        for i, n in enumerate(nodes):
            if isinstance(n, dict) and n.get("id") != seed:
                nodes[i] = {"id": n.get("id"), "label": n.get("label"),
                            "kind": n.get("kind"), "_deg": n.get("degree") or 0}
                dropped["ring_slimmed"] += 1
        if edges is not None:
            edges[:] = [{"source": e.get("source"), "target": e.get("target"),
                         "type": e.get("type")} for e in edges if isinstance(e, dict)]
        head = [n for n in nodes if n.get("id") == seed]
        rest = sorted((n for n in nodes if n.get("id") != seed),
                      key=lambda n: (-int(n.get("_deg") or 0), str(n.get("id"))))
        for n in rest:
            n.pop("_deg", None)
        nodes[:] = head + rest
        cur = _j(out)
        if cur > budget:
            by_node: dict = {}
            for e in edges or []:
                other = e["target"] if e.get("source") == seed else e.get("source")
                by_node.setdefault(other, []).append(e)
            gone: set = set()
            while cur > budget and len(nodes) > 1 and nodes[-1].get("id") != seed:
                n = nodes.pop()
                gone.add(n.get("id"))
                cur -= _j(n) + 2
                for e in by_node.get(n.get("id"), []):
                    cur -= _j(e) + 2
                dropped["ring_dropped"] += 1
            if edges is not None and gone:
                edges[:] = [e for e in edges
                            if e.get("source") not in gone and e.get("target") not in gone]
            cur = _j(out)
            while cur > budget and len(nodes) > 1:
                n = nodes.pop()
                if edges is not None:
                    edges[:] = [e for e in edges if n.get("id") not in
                                (e.get("source"), e.get("target"))]
                dropped["ring_dropped"] += 1
                cur = _j(out)
    if _j(out) > budget:
        return None
    if any(dropped.values()):
        final = {n.get("id") for n in nodes if isinstance(n, dict)}
        ring_kept, far_kept = len(ring0 & final), len(far0 & final)
        dropped.update(ring_total=len(ring0), ring_kept=ring_kept,
                       far_total=len(far0), far_kept=far_kept)
        out["shrunk"] = dropped
        parts = [f"kept the seed whole, {ring_kept} of {len(ring0)} direct neighbour(s) "
                 f"and {far_kept} of {len(far0)} node(s) beyond them",
                 f"emptied props on {dropped['neighbour_props']} node(s), one_liner on "
                 f"{dropped['neighbour_one_liners']}, evidence on "
                 f"{dropped['edge_evidence']} edge(s)",
                 f"dropped {dropped['far_edges']} edge(s) and {dropped['far_nodes']} "
                 f"node(s) not touching the seed"]
        if dropped["ring_slimmed"]:
            parts.append("direct neighbours are reduced to id, label and kind")
        if dropped["ring_dropped"]:
            out["ring_truncated"] = dropped["ring_dropped"]
            parts.append(f"{dropped['ring_dropped']} direct neighbour(s) left out "
                         f"(the least connected); read the whole ring with "
                         f"vinc_neighbors node={seed} limit=500")
        note = ("shrunk to fit the result size limit: " + "; ".join(parts)
                + "; anything dropped comes back by reading that node's own id")
        out["note"] = ((str(out.get("note")) + "; ") if out.get("note") else "") + note
    return out


SHRINKERS = {"vinc_search": _shrink_search_result,
             "vinc_brief": _shrink_brief_result,
             "vinc_graph": _shrink_graph_result}


LEAN_TOOLS = ("vinc_search", "vinc_brief", "vinc_node", "vinc_neighbors")
LEAN_DROP: dict[str, dict[str, tuple[str, ...]]] = {
    "vinc_search": {
        "": ("node_rescore", "validity_best_dropped", "validity_best_dropped_distance"),
        "rows": ("rrf_score", "arms"),
        "node_hits": ("matched_in", "hit_tokens", "title_tokens", "token_total", "arms",
                      "distance", "prod_rank", "colbert", "sem_lead", "sem_decisive"),
    },
    "vinc_brief": {
        "": ("resolution", "validity_best_dropped"),
        "candidates": ("matched_in", "hit_tokens", "title_tokens"),
    },
}
OMITTED_NOTE = ("Omitted: empty, default, derived, duplicate, diagnostic keys, fixed notes, page, "
                "created_at. No validity: unknown if interval_invalid or no valid_from/until, else "
                "current. raw:true has all.")
OMITTED_BRIEF_CUT_NOTE = ("Omitted: empty, default, derived, duplicate, diagnostic keys, fixed notes, page, "
                          "created_at. No validity: unknown if interval_invalid or no valid_from/until, else "
                          "current. …=cut title. raw:true has all.")
OMITTED_SEARCH_NOTE = ("Omitted: empty, default, derived, duplicate, diagnostic, created_at. …=cut title. "
                       "No cite_id: id. No validity: unknown if interval_invalid or no valid_from/until, "
                       "else current. raw:true=all")
OMITTED_NODE_NOTE = "Unset, internal, repeated keys omitted; raw:true gives all."
HIDDEN_NOTE = "hid nodes whose claim is no longer current; pass historical=true to include them"
OMITTED_KINDS: tuple[tuple[str, str, str, str], ...] = (
    ("vinc_search", "", "node_rescore", "diagnostic"),
    ("vinc_search", "", "validity_best_dropped", "diagnostic"),
    ("vinc_search", "", "validity_best_dropped_distance", "diagnostic"),
    ("vinc_search", "", "node_window", "diagnostic"),
    ("vinc_search", "", "node_semantic", "diagnostic"),
    ("vinc_search", "", "validity_note", "default"),
    ("vinc_search", "", "page", "diagnostic"),
    ("vinc_search", "", "total_count_capped", "default"),
    ("vinc_search", "/rows[]", "rrf_score", "diagnostic"),
    ("vinc_search", "/rows[]", "arms", "diagnostic"),
    ("vinc_search", "/rows[]", "doc_title", "duplicate"),
    ("vinc_search", "/node_hits[]", "cite_id", "derived"),
    ("vinc_search", "/node_hits[]", "matched_in", "diagnostic"),
    ("vinc_search", "/node_hits[]", "hit_tokens", "diagnostic"),
    ("vinc_search", "/node_hits[]", "title_tokens", "diagnostic"),
    ("vinc_search", "/node_hits[]", "token_total", "diagnostic"),
    ("vinc_search", "/node_hits[]", "arms", "diagnostic"),
    ("vinc_search", "/node_hits[]", "distance", "diagnostic"),
    ("vinc_search", "/node_hits[]", "prod_rank", "diagnostic"),
    ("vinc_search", "/node_hits[]", "colbert", "diagnostic"),
    ("vinc_search", "/node_hits[]", "sem_lead", "diagnostic"),
    ("vinc_search", "/node_hits[]", "sem_decisive", "diagnostic"),
    ("vinc_brief", "", "resolution", "diagnostic"),
    ("vinc_brief", "", "validity_best_dropped", "diagnostic"),
    ("vinc_brief", "", "validity_note", "fixed notes"),
    ("vinc_brief", "", "cite_grounds", "duplicate"),
    ("vinc_brief", "/candidates[]", "matched_in", "diagnostic"),
    ("vinc_brief", "/candidates[]", "hit_tokens", "diagnostic"),
    ("vinc_brief", "/candidates[]", "title_tokens", "diagnostic"),
    ("vinc_brief", "*links", "executed", "default"),
    ("vinc_brief", "*links", "offset", "default"),
    ("vinc_brief", "*links", "truncated", "default"),
    ("vinc_brief", "*links/items[]", "evidence", "default"),
    ("vinc_brief", "*quotes[]", "widened", "default"),
    ("vinc_brief", "/candidate_material", "one_liner", "duplicate"),
    ("vinc_brief", "/candidate_material", "body_cite", "derived"),
    ("vinc_node", "/node", "sync_seq", "internal"),
    ("vinc_node", "/node", "owner_id", "internal"),
    ("vinc_node", "/node", "tenant_id", "internal"),
    ("vinc_node", "/node/temporal", "created_at", "repeated"),
    ("vinc_node", "/node/temporal", "updated_at", "repeated"),
    ("vinc_node", "/node/temporal", "valid_from", "repeated"),
    ("vinc_node", "/node/temporal", "valid_until", "repeated"),
    ("vinc_node", "/node/temporal", "content_time", "repeated"),
    ("vinc_node", "/node/temporal", "superseded_by", "repeated"),
    ("vinc_node", "/node/temporal", "interval_known", "repeated"),
    ("vinc_node", "/node/temporal", "validity", "unset"),
    ("vinc_node", "/node/temporal", "claim_status", "unset"),
    ("vinc_node", "/node/temporal", "claim_assessment_scope", "unset"),
    ("vinc_node", "/node/temporal", "interval_invalid", "unset"),
    ("vinc_neighbors", "/neighbors[]", "rev", "internal"),
    ("vinc_neighbors", "/neighbors[]", "domain", "repeated"),
    ("*", "*/temporal", "created_at", "created_at"),
    ("*", "*/temporal", "claim_assessment_scope", "default"),
    ("*", "*/temporal", "interval_invalid", "default"),
    ("*", "*/temporal", "claim_status", "default"),
    ("*", "*/temporal", "validity", "derived"),
    ("*", "*/temporal", "interval_known", "derived"),
    ("vinc_brief", "*", "created_at", "created_at"),
    ("vinc_brief", "*", "updated_at", "duplicate"),
    ("vinc_brief", "*", "content_time", "duplicate"),
    ("vinc_brief", "*", "valid_from", "duplicate"),
    ("vinc_brief", "*", "valid_until", "duplicate"),
    ("vinc_brief", "*", "superseded_by", "duplicate"),
    ("vinc_brief", "*", "validity", "derived"),
)
_TEMPORAL_FLAT = ("created_at", "updated_at", "content_time", "valid_from", "valid_until",
                  "superseded_by", "validity")
_TEMPORAL_VALUES = ("content_time", "valid_from", "valid_until", "superseded_by")
_TEMPORAL_LISTS = ("supersession", "supersedes", "conflicts")
_CLAIM_NOT_ASSESSED = ("unscoped", "unassessed")
_NODE_DROP = ("sync_seq", "owner_id", "tenant_id")


def _temporal_validity(t: dict) -> str:
    if t.get("interval_invalid"):
        return "unknown"
    return "current" if (t.get("valid_from") or t.get("valid_until")) else "unknown"


def temporal_expand(t: dict, *, claim_status: str = "unscoped") -> dict:
    out = {k: t.get(k) for k in _TEMPORAL_VALUES}
    out.update({k: list(t.get(k) or []) for k in _TEMPORAL_LISTS})
    out["interval_invalid"] = bool(t.get("interval_invalid"))
    out["holds_in_scope"] = t.get("holds_in_scope")
    out["validity"] = t.get("validity") or _temporal_validity(t)
    out["interval_known"] = bool(t.get("valid_from") or t.get("valid_until")) \
        and not out["interval_invalid"]
    out["claim_status"] = t.get("claim_status") or claim_status
    return out


def _slim_temporal(t: dict) -> dict:
    out = {}
    for k, v in t.items():
        if k in ("created_at", "claim_assessment_scope"):
            continue
        if k in _TEMPORAL_VALUES and v in (None, ""):
            continue
        if k in _TEMPORAL_LISTS and v == []:
            continue
        if (k == "interval_invalid" and v is False) or (k == "holds_in_scope" and v is None):
            continue
        if k == "validity" and v == _temporal_validity(t):
            continue
        if k == "interval_known" and v == (bool(t.get("valid_from") or t.get("valid_until"))
                                           and not t.get("interval_invalid")):
            continue
        if k == "claim_status" and v in _CLAIM_NOT_ASSESSED:
            continue
        if k == "updated_at" and not v:
            continue
        out[k] = v
    return out


def _lean_temporal(row: dict, *, flat: bool) -> None:
    t = row.get("temporal")
    if not isinstance(t, dict):
        return
    if flat:
        for k in _TEMPORAL_FLAT:
            if k in row and k in t and (row[k] or None) == (t[k] or None):
                if not (k == "validity" and "claim_validity" in row):
                    row.pop(k)
    slim = _slim_temporal(t)
    if slim:
        row["temporal"] = slim
    else:
        row.pop("temporal")


def _lean_node(node: dict) -> None:
    t = node.get("temporal")
    if isinstance(t, dict):
        kept = _slim_temporal(t)
        slim = {k: v for k, v in t.items()
                if k in kept or (k == "validity" and v not in (None, "unknown"))}
        for k in [k for k, v in slim.items() if k in _TEMPORAL_VALUES + ("updated_at",)
                  and (node.get(k) or None) == v]:
            slim.pop(k)
        if slim:
            node["temporal"] = slim
        else:
            node.pop("temporal")
    for k in _NODE_DROP:
        node.pop(k, None)
    for k in [k for k, v in node.items() if k != "props" and (v is None or v in ("", [], {}))]:
        node.pop(k)


def _node_arm_healthy(out: dict) -> bool:
    ns, nw = out.get("node_semantic"), out.get("node_window")
    if not isinstance(ns, dict) or ns.get("state") != "complete" or ns.get("error") \
            or ns.get("stale_candidates") or ns.get("missing_candidates") or out.get("node_error"):
        return False
    return nw is None or (isinstance(nw, dict) and not nw.get("lexical_candidates_capped"))


def _lean_links(links: Any) -> None:
    if not isinstance(links, dict):
        return
    for it in links.get("items") or []:
        if isinstance(it, dict):
            for k in [k for k, v in it.items() if v is None or v is False or v == ""]:
                it.pop(k)
    if links.get("executed") is True:
        links.pop("executed")
    if links.get("truncated") is False:
        links.pop("truncated")
    if type(links.get("offset")) is int and links["offset"] == 0:
        links.pop("offset")


TITLE_MAX = 120
_ELLIPSIS = "\u2026"
CUT_TITLE_NOTE = "…=cut title; vinc_node or raw:true has it whole"


def _glued(ch: str) -> bool:
    import unicodedata
    return (unicodedata.combining(ch) != 0 or unicodedata.category(ch) in ("Mn", "Mc", "Me")
            or ch == "\u200d" or "\ufe00" <= ch <= "\ufe0f"
            or "\U0001f3fb" <= ch <= "\U0001f3ff" or "\U000e0020" <= ch <= "\U000e007f"
            or "\udc00" <= ch <= "\udfff" or "\u1160" <= ch <= "\u11ff" or "\ud7b0" <= ch <= "\ud7ff")


def _regional(ch: str) -> bool:
    return "\U0001f1e6" <= ch <= "\U0001f1ff"


def _whole_end(text: str, end: int) -> int:
    while 0 < end < len(text):
        if _glued(text[end]) or text[end - 1] == "\u200d" or "\ud800" <= text[end - 1] <= "\udbff":
            end -= 1
            continue
        if _regional(text[end]) and _regional(text[end - 1]):
            run = 0
            while run < end and _regional(text[end - 1 - run]):
                run += 1
            if run % 2:
                end -= 1
                continue
        break
    return end


def cut_title(text: Any, limit: int = TITLE_MAX) -> Any:
    if not isinstance(text, str) or len(text) <= limit:
        return text
    room = limit - len(_ELLIPSIS)
    end = room
    if not text[room].isspace():
        space = max(text.rfind(" ", 0, room), text.rfind("\t", 0, room), text.rfind("\n", 0, room))
        if space > room // 2:
            end = space
    head = text[:_whole_end(text, end)].rstrip(" \t\n,;:")
    if not any(ch.isalnum() for ch in head):
        head = text[:_whole_end(text, room) or room]
    return head + _ELLIPSIS


def _cut_key(rows: Any, key: str) -> bool:
    cut = False
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and isinstance(row.get(key), str) and len(row[key]) > TITLE_MAX:
            row[key] = cut_title(row[key])
            cut = True
    return cut


def _lean_titles(name: str, out: dict) -> None:
    if name == "vinc_neighbors":
        if _cut_key(out.get("neighbors"), "title"):
            out["omitted"] = CUT_TITLE_NOTE
        return
    if name == "vinc_search":
        seen: set = set()
        for row in out.get("rows") or []:
            if not isinstance(row, dict) or "doc_title" not in row or not row.get("doc_id"):
                continue
            if row["doc_id"] in seen:
                row.pop("doc_title")
            else:
                seen.add(row["doc_id"])
        _cut_key(out.get("rows"), "doc_title")
        _cut_key(out.get("node_hits"), "title")
        for hit in out.get("node_hits") or []:
            if isinstance(hit, dict) and hit.get("cite_id") and hit["cite_id"] == hit.get("id"):
                hit.pop("cite_id")


def _lean_brief_quotes_and_titles(out: dict) -> bool:
    quotes = [q for q in out.get("quotes") or [] if isinstance(q, dict)] \
        if isinstance(out.get("quotes"), list) else []
    for cand in out.get("candidates") or []:
        if isinstance(cand, dict) and isinstance(cand.get("quotes"), list):
            quotes += [q for q in cand["quotes"] if isinstance(q, dict)]
    for q in quotes:
        if q.get("widened") is False:
            q.pop("widened")
    cut = _cut_key(quotes, "source")
    material = out.get("candidate_material")
    for block in [out] + ([material] if isinstance(material, dict) else []):
        cut = _cut_key(block.get("excerpts"), "doc_title") or cut
        if isinstance(block.get("links"), dict):
            cut = _cut_key(block["links"].get("items"), "title") or cut
    return cut


def _lean_material_body(material: dict) -> None:
    excerpts = material.get("excerpts")
    if material.get("body_src") != "doc" or not isinstance(excerpts, list):
        return
    first = next((e for e in excerpts if isinstance(e, dict) and str(e.get("excerpt") or "").strip()), None)
    one = material.get("one_liner")
    if first is None or not isinstance(one, str) or one != first.get("excerpt"):
        return
    material.pop("one_liner")
    where = str(first.get("doc_title") or first.get("doc_id") or "")
    sec = str(first.get("section") or "")
    if where and material.get("body_cite") == ((where + " · " + sec) if sec else where):
        material.pop("body_cite")


def _walk_dicts(node: Any, fn: Callable[[dict], None]) -> None:
    if isinstance(node, dict):
        fn(node)
        for k, v in node.items():
            if k != "props":
                _walk_dicts(v, fn)
    elif isinstance(node, list):
        for v in node:
            _walk_dicts(v, fn)


def _is_raw(args: Any) -> bool:
    raw = args.get("raw") if isinstance(args, dict) else None
    return raw is True or raw == "true"


def lean_project(name: str, args: dict, out: Any) -> Any:
    if name not in LEAN_TOOLS or not isinstance(out, dict) or _is_raw(args):
        return None
    import copy
    out = copy.deepcopy(out)
    if name == "vinc_neighbors":
        listed = out.get("node") if isinstance(out.get("node"), str) else ""
        dom = listed[len("domain:"):] if listed.startswith("domain:") else None
        for row in [out] + [r for r in out.get("neighbors") or [] if isinstance(r, dict)]:
            for k in [k for k, v in row.items() if v is None or v == ""]:
                row.pop(k)
            if row is not out:
                row.pop("rev", None)
                if dom is not None and row.get("domain") == dom:
                    row.pop("domain")
        _lean_titles(name, out)
        return out
    if name == "vinc_node":
        if isinstance(out.get("node"), dict):
            _lean_node(out["node"])
        return out
    for where, keys in LEAN_DROP[name].items():
        rows = [out] if where == "" else [r for r in out.get(where) or [] if isinstance(r, dict)]
        for row in rows:
            for k in keys:
                row.pop(k, None)
    if out.get("validity_note") == HIDDEN_NOTE:
        out.pop("validity_note")
    if name == "vinc_search":
        if out.get("total_count_capped") is False:
            out.pop("total_count_capped")
        if _node_arm_healthy(out):
            out.pop("node_window", None)
            out.pop("node_semantic", None)
    else:
        _lean_links(out.get("links"))
        if isinstance(out.get("candidate_material"), dict):
            _lean_links(out["candidate_material"].get("links"))
        if "cite_grounds" in out and out.get("cite_grounds") == out.get("grounds"):
            out.pop("cite_grounds")
        if _lean_brief_quotes_and_titles(out):
            out["omitted"] = OMITTED_BRIEF_CUT_NOTE
    if name == "vinc_search":
        _lean_titles(name, out)
    flat = name == "vinc_brief"
    _walk_dicts(out, lambda d: _lean_temporal(d, flat=flat))
    return out


def lean_finish(name: str, projected: dict, original: Any) -> dict:
    projected.pop("page", None)
    if name == "vinc_brief" and isinstance(projected.get("candidate_material"), dict):
        _lean_material_body(projected["candidate_material"])
    if name != "vinc_neighbors" and projected != original:
        cut = name == "vinc_brief" and projected.pop("omitted", None) == OMITTED_BRIEF_CUT_NOTE
        projected["omitted"] = OMITTED_BRIEF_CUT_NOTE if cut else {
            "vinc_node": OMITTED_NODE_NOTE, "vinc_search": OMITTED_SEARCH_NOTE}.get(name, OMITTED_NOTE)
    return projected


def lean_result(name: str, args: dict, out: Any) -> Any:
    projected = lean_project(name, args, out)
    if projected is None:
        return out
    return lean_finish(name, projected, out)
