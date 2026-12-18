# -*- coding: utf-8 -*-
from __future__ import annotations

import re

import json
import os

from store import hub_contract, read_projection, run_state as _run_state
from store.querybase import DOC_MIRROR_PREFIX, doc_id_of

from .bridge import Bridge
from . import events, guards


def _owner(args: dict, bridge: Bridge) -> str:
    return args.get("owner") or bridge.owner


def owner_scope(owner: str | None) -> str:
    owner = owner or ""
    if owner.startswith("community:"):
        return "community"
    if owner.startswith("team:"):
        return "team"
    return "personal" if owner.startswith("user:") else "unscoped"


_DEGRADED_ANSWER_NOTE = (
    "Meaning search did not run for this call (see vector_note), so these results come from keyword "
    "matching alone and can miss relevant items. Say so in your answer.")
_UNVERIFIED_ANSWER_NOTE = (
    "The integrity check failed: this text may be incomplete or out of order while still reading as "
    "normal prose. Say so if you answer from it.")


def _with_search_note(out):
    if (isinstance(out, dict) and out.get("vector_note") and not out.get("vector_rebuilding")
            and not out.get("encoder_runtime_warning")):
        return {**out, "answer_note": _DEGRADED_ANSWER_NOTE}
    return out


def _t_search(args, bridge):
    return _with_search_note(bridge.request("GET", "/search", params={
        "query": args["query"], "top_k": args.get("limit", 20),
        "cursor": args.get("cursor"), "detail": args.get("detail"),
        "historical": "true" if args.get("historical") else None,
        "as_of": args.get("as_of"), "known_at": args.get("known_at"),
        "mode": args.get("mode"), "kinds": _kinds_param(args),
        "owner": _owner(args, bridge), **_type_params(args)}))


def _kinds_param(args: dict) -> str | None:
    kinds = args.get("kinds")
    return ",".join(kinds) if isinstance(kinds, list) and kinds else None


def _time_params(args: dict) -> dict:
    return {k: args[k] for k in ("as_of", "known_at") if args.get(k)}


def _t_recall(args, bridge):
    return bridge.request("GET", "/recall", params={
        "owner": _owner(args, bridge), "domain": args.get("domain"),
        "tags": ",".join(args["tags"]) if args.get("tags") else None,
        "limit": args.get("limit", 50),
        "page": "true", "cursor": args.get("cursor"),
        **_time_params(args), "debug": "true" if args.get("debug") else None})


GRAPH_NODE_BUDGET = 120


def _t_graph(args, bridge):
    review = args.get("review_mirror", False)
    if type(review) is not bool:
        from .tools import InvalidArgument
        raise InvalidArgument("vinc_graph", "review_mirror", reason="must be a boolean",
                              text="review_mirror must be a boolean")
    seed = (args.get("seed_id") or "").strip()
    depth = args.get("depth")
    if not seed and args.get("url"):
        from . import viewurl
        got = viewurl.parse(str(args["url"]))
        if got["kind"] == "node":
            seed = got["seed"]
        elif got["kind"] == "ids" and got["ids"]:
            if review and len(got["ids"]) != 1:
                from .tools import InvalidArgument
                raise InvalidArgument("vinc_graph", "review_mirror",
                                      reason="requires one exact document mirror seed",
                                      text="review_mirror requires one exact document mirror seed")
            seed = got["ids"][0]
        elif got["kind"] == "doc":
            sp = viewurl.space_of(str(args["url"]))
            nxt = f"vinc_doc_get doc_id={got['doc']}"
            if sp and sp not in (viewurl.PERSONAL, viewurl.LOCAL):
                nxt += f" space={sp}"
            return {"kind": "graph", "executed": False, "seed": "",
                    "note": f"that url selects a doc, not one node: read it with {nxt}"}
        elif got["kind"] in ("domains", "all"):
            return {"kind": "graph", "executed": False, "seed": "",
                    "note": f"that url selects a {got['kind']}, not one node — "
                            f"vinc_graph needs a seed; use vinc_search or vinc_doc_get"}
        if depth is None and got["depth"]:
            depth = got["depth"]
        if not seed:
            return {"kind": "graph", "executed": False, "seed": "",
                    "note": "could not read a node out of that url"}
    if not seed:
        return {"kind": "graph", "executed": False, "seed": "",
                "note": "seed_id or url is required"}
    explicit = depth is not None
    if review and (not seed.startswith(DOC_MIRROR_PREFIX)
                   or not doc_id_of(seed) or "\x1f" in seed):
        from .tools import InvalidArgument
        raise InvalidArgument("vinc_graph", "review_mirror",
                              reason="requires one exact logical concept:doc.<doc_id> seed",
                              text="review_mirror requires one exact logical concept:doc.<doc_id> seed")
    want = depth if explicit else 2
    params = {"owner": _owner(args, bridge), "seed": seed, "depth": want}
    if review:
        params["review_mirror"] = True
    if args.get("select") in ("layers", "prize"):
        params["select"] = args["select"]
    try:
        if int(want) > 1:
            params["max_nodes"] = GRAPH_NODE_BUDGET
    except (TypeError, ValueError):
        pass
    params.update(_time_params(args))
    params.update(_type_params(args))
    detail = read_projection.detail_of(args.get("detail"))
    if detail == read_projection.SUMMARY:
        params["detail"] = detail
    out = read_projection.project("graph", detail, bridge.request("GET", "/graph", params=params))
    if (not (args.get("seed_id") or "").strip()) and args.get("url")             and isinstance(out, dict):
        out.setdefault("from_url", seed)
    if isinstance(out, dict) and isinstance(out.get("depth_budget"), dict):
        b = out["depth_budget"]
        why = ("depth was not given and this seed is a hub, so it got the lower default"
               if not explicit else "the requested depth was lowered")
        msg = (f"served depth {b.get('served_depth')} instead of "
               f"{b.get('requested_depth')}: depth {b.get('requested_depth')} reaches "
               f"{b.get('reach_at_requested')} concepts, over this tool's budget of "
               f"{b.get('max_nodes')}; {why}. Walk further with vinc_neighbors "
               f"node={seed}, or seed on one of the neighbours")
        out["depth_note"] = msg
    return out


def _t_decide(args, bridge):
    return bridge.request("GET", "/decide", params={
        "topic": args["topic"], "depth": args.get("depth", 2),
        "owner": _owner(args, bridge)})


def _t_domains(args, bridge):
    detail = read_projection.detail_of(args.get("detail"))
    return read_projection.project("domains", detail, bridge.request("GET", "/domains", params={
        "owner": _owner(args, bridge),
        "detail": detail if detail == read_projection.SUMMARY else None,
        "debug": "true" if args.get("debug") else None}))


def _t_topic_nodes(args, bridge):
    params = {"owner": _owner(args, bridge)}
    if args.get("topic") not in (None, ""):
        params["topic"] = args["topic"]
    if args.get("unfiled"):
        params["unfiled"] = "true"
    if args.get("kind") is not None:
        params["kind"] = args["kind"]
    if args.get("exact"):
        params["exact"] = "true"
    if args.get("limit") is not None:
        params["limit"] = args["limit"]
    if args.get("offset") is not None:
        params["offset"] = args["offset"]
    if args.get("props"):
        params["props"] = "true"
    return bridge.request("GET", "/topic-nodes", params=params)


def _t_tokens_export(args, bridge):
    return bridge.request("GET", "/tokens/export", params={
        "topic": args["topic"],
        "owner": _owner(args, bridge),
    })


def _t_suggest(args, bridge):
    return bridge.request("GET", "/suggest-ties", params={
        "owner": _owner(args, bridge), "node": args["node"],
        "limit": args.get("limit", 5)})


def _t_neighbors(args, bridge):
    return bridge.request("GET", "/neighbors", params={
        "owner": _owner(args, bridge), "node": args["node"],
        "limit": args.get("limit", 50), **_time_params(args), **_type_params(args)})


def _type_params(args: dict) -> dict:
    out = {k: args[k] for k in ("entity_type", "rel_type") if args.get(k)}
    for k in ("infer", "include_inferred"):
        if k in args and args[k] is not None:
            out[k] = "true" if args[k] else "false"
    return out


def _t_edges(args, bridge):
    return bridge.request("GET", "/node-edges", params={
        "owner": _owner(args, bridge), "node": args.get("node"),
        "nodes": json.dumps(args["nodes"]) if "nodes" in args else None,
        "type": args.get("type"), "dir": args.get("dir", "both"),
        "limit": args.get("limit", 500),
        **({"offset": args["offset"]} if args.get("offset") is not None else {}),
        **_type_params(args),
        **({"as_of": args["as_of"]} if args.get("as_of") and _type_params(args) else {})})


def _t_path(args, bridge):
    return bridge.request("GET", "/path", params={
        "owner": _owner(args, bridge), "a": args["a"], "b": args["b"],
        "max_depth": args.get("max_depth", 6),
        "weight": args.get("weight", "hops"), **_time_params(args), **_type_params(args)})


def _t_merge_candidates(args, bridge):
    return bridge.request("GET", "/merge-candidates", params={
        "owner": _owner(args, bridge), "limit": args.get("limit", 20),
        "min_score": args.get("min_score", 0.6),
        "include_structural": "true" if args.get("include_structural") else None})


def _mutation_options(args):
    return {k: args[k] for k in ("operation_id", "preview_digest", "dry_run",
        "create_only", "expected_content_hash") if k in args}


def _t_operation_status(args, bridge):
    return bridge.request("GET", "/operation-status", params={
        "owner": _owner(args, bridge), "operation_id": args["operation_id"]})


def _t_events(args, bridge):
    kinds = args.get("kinds")
    out = bridge.request("GET", "/events", params={
        "owner": _owner(args, bridge), "since": args.get("since"), "role": args.get("role"),
        "kinds": ",".join(kinds) if isinstance(kinds, list) and kinds else None,
        "limit": args.get("limit")})
    return events.public(out)


def _t_runs(args, bridge):
    return bridge.request("GET", "/runs", params={
        "owner": _owner(args, bridge), "cited": args.get("cited"), "role": args.get("role"),
        "run": args.get("run"), "flagged": args.get("flagged"), "limit": args.get("limit")})


def _t_eval_cards(args, bridge):
    return bridge.request("GET", "/eval-cards", params={
        "owner": _owner(args, bridge), "role": args.get("role"), "limit": args.get("limit")})


def _t_run_start(args, bridge):
    from . import run_protocol
    return run_protocol.start(args, bridge, _owner(args, bridge))


def _t_run_submit(args, bridge):
    from . import run_protocol
    return run_protocol.submit(args, bridge, _owner(args, bridge))


def _t_merge_reject(args, bridge):
    return bridge.request("POST", "/merge-reject", body={
        "owner": _owner(args, bridge), "a": args["a"], "b": args["b"],
        "note": args.get("note") or "", "undo": bool(args.get("undo")), **_mutation_options(args)})


def _t_merge_rejections(args, bridge):
    return bridge.request("GET", "/merge-rejections", params={"owner": _owner(args, bridge)})


def _t_doc_extract(args, bridge):
    return bridge.request("POST", "/doc/extract", body={
        "owner": _owner(args, bridge), "id": args["doc_id"],
        "apply": bool(args.get("apply")), "candidates": args.get("candidates"), **_mutation_options(args)})


def _t_doc_extract_preview(args, bridge):
    return bridge.request("POST", "/doc/extract", body={
        "owner": _owner(args, bridge), "id": args["doc_id"], "apply": False,
        "candidates": args.get("candidates")})


def _t_doc_extract_apply(args, bridge):
    return _t_doc_extract({**args, "apply": True}, bridge)


def _t_diagnose(args, bridge):
    params = {"owner": _owner(args, bridge), "kind": args.get("kind", "components")}
    if args.get("member_limit") is not None:
        params["member_limit"] = args["member_limit"]
    if args.get("node"):
        params["node"] = args["node"]
    if args.get("cursor"):
        params["cursor"] = args["cursor"]
    return bridge.request("GET", "/diagnose", params=params)


def _t_type_reason_start(args, bridge):
    body = {"owner": _owner(args, bridge)}
    for key in ("max_nodes", "max_seconds"):
        if args.get(key) is not None:
            body[key] = args[key]
    return bridge.request("POST", "/types/reason", body=body)


DECIDE_PATHS_MAX = hub_contract.DECIDE_PATHS_MAX


def _t_decide_paths(args, bridge):
    params = {"owner": _owner(args, bridge),
              "paths": json.dumps(args["paths"], ensure_ascii=False)}
    if args.get("member_limit") is not None:
        params["member_limit"] = args["member_limit"]
    return bridge.request("GET", "/decide-paths", params=params)


def _t_ingest(args, bridge):
    blocked = guards.run_state_writes(args.get("nodes"))
    if blocked:
        from . import run_protocol
        return {"kind": "ingest", "executed": False, "error": "run_state_protected",
                "nodes": blocked,
                "note": ("Refused: a run record's " + ", ".join(run_protocol.STATE_KEYS)
                         + " belong to the run protocol, and props_patch cannot change its "
                         + " or ".join(_run_state.ROLE_KEYS) + ". Answer an ask-first run with "
                         "vinc_run_submit. Nothing was written.")}
    caller = args.get("_caller") if isinstance(args.get("_caller"), dict) else {}
    refused = guards.host_adapter_refusal(args.get("nodes"), _owner(args, bridge), caller.get("role"))
    if refused:
        return refused
    fragment = {"nodes": args.get("nodes") or [], "edges": args.get("edges") or [],
                "owner": _owner(args, bridge), **_mutation_options(args)}
    if caller.get("role") == "admin":
        fragment["_host_admin"] = True
    if "review_claims" in args:
        fragment["review_claims"] = args["review_claims"]
    if isinstance(args.get("_entitlements"), dict):
        fragment["_entitlements"] = args["_entitlements"]
    return bridge.request("POST", "/ingest/fragment", body=fragment)


ROWS_FIELDS = ("format", "text", "map", "delimiter", "on_bad_row", "create_only", "review_claims",
               "dry_run", "operation_id")


def _t_ingest_rows(args, bridge):
    body = {k: args[k] for k in ROWS_FIELDS if k in args}
    body["owner"] = _owner(args, bridge)
    if isinstance(args.get("_entitlements"), dict):
        body["_entitlements"] = args["_entitlements"]
    return bridge.request("POST", "/ingest/rows", body=body)


TOKENS_FIELDS = ("files", "entry", "topic", "prefix", "update", "retire_missing", "dry_run", "operation_id")


def _t_tokens_import(args, bridge):
    body = {k: args[k] for k in TOKENS_FIELDS if k in args}
    body["owner"] = _owner(args, bridge)
    if isinstance(args.get("_entitlements"), dict):
        body["_entitlements"] = args["_entitlements"]
    return bridge.request("POST", "/ingest/tokens", body=body)


def _t_delete(args, bridge):
    body = {"node": args["node_id"], "owner": _owner(args, bridge), **_mutation_options(args)}
    if "dry_run" in args:
        body["dry_run"] = args["dry_run"]
    if args.get("stray_type") is not None:
        body["stray_type"] = args["stray_type"]
    return bridge.request("POST", "/delete", body=body)


def _t_merge(args, bridge):
    return bridge.request("POST", "/merge-nodes",
                          body={"keep": args["keep_id"], "drop": args["drop_id"],
                                "owner": _owner(args, bridge), **_mutation_options(args)})


def _t_delete_edge(args, bridge):
    body = {"from": args["from_id"], "to": args["to_id"],
            "type": args["type"], "owner": _owner(args, bridge), **_mutation_options(args)}
    if args.get("subtype"):
        body["subtype"] = args["subtype"]
    return bridge.request("POST", "/delete-edge", body=body)


_CHUNK_SUFFIX = re.compile(r"#\d{5}\Z")


def _doc_missing(out) -> bool:
    return not isinstance(out, dict) or bool(out.get("error")) or out.get("executed", True) is False


SEEN_MAX = 200
SEEN_ID_MAX = 1024
SEEN_TOOLS = ("vinc_node", "vinc_doc_get")


def _was_seen(args: dict, *ids) -> bool:
    seen = args.get("seen")
    if not isinstance(seen, list) or not seen:
        return False
    listed = {i for i in seen if isinstance(i, str)}
    return any(isinstance(i, str) and i in listed for i in ids)


def _reference_line(*parts) -> str:
    return " | ".join(" ".join(str(p).split()) for p in parts if p is not None and str(p).strip())


def _t_doc_get(args, bridge):
    doc_id, owner = args["doc_id"], _owner(args, bridge)
    whole = _CHUNK_SUFFIX.sub("", doc_id) if isinstance(doc_id, str) else doc_id
    out = bridge.request("GET", "/doc", params={"id": whole, "owner": owner})
    read_as = whole
    if whole != doc_id and _doc_missing(out):
        out = bridge.request("GET", "/doc", params={"id": doc_id, "owner": owner})
        read_as = doc_id
    if isinstance(out, dict) and out.get("executed", True) and out.get("verified") is False:
        out = {**out, "answer_note": _UNVERIFIED_ANSWER_NOTE}
    elif (_was_seen(args, doc_id, read_as) and not _doc_missing(out) and out.get("verified") is True):
        found = out.get("doc_id") or doc_id
        hashed = out.get("content_hash")
        return {"kind": "doc.get", "executed": True, "doc_id": found, "seen": True,
                "reference": _reference_line(found, out.get("title"),
                                             f"content_hash {hashed}" if hashed else None)}
    return out


def _t_doc_list(args, bridge):
    return bridge.request("GET", "/docs", params={
        "owner": _owner(args, bridge),
        "limit": args.get("limit", 30),
        "cursor": args.get("cursor"),
        "detail": args.get("detail", "summary")})


def _t_doc_put(args, bridge):
    return bridge.request("POST", "/doc/put", body={
        "owner": _owner(args, bridge), "text": args["text"],
        "id": args.get("doc_id"), "title": args.get("title"),
        "origin": args.get("origin"), "topic": args.get("topic"), **_mutation_options(args),
        **{k: args[k] for k in ("content_time", "valid_from", "valid_until", "superseded_by")
           if k in args}})


def _t_conventions(args, bridge):
    if args.get("types"):
        fmt = "json" if args["types"] == "list" else args["types"]
        return bridge.request("GET", "/types/export", params={
            "owner": _owner(args, bridge), "format": fmt, "as_of": args.get("as_of")})
    return bridge.request("GET", "/conventions", params={
        "owner": _owner(args, bridge), "lang": args.get("lang"), "topic": args.get("topic")})


_SITUATION_KEYS = ("counts", "documents", "top_domains", "role_topics", "graph_md", "first_actions",
                   "starters", "guide", "offer", "types", "entity_types")


def _space_label(owner: str, scope: str, entitlement, principal=None) -> str:
    if scope == "team":
        member = principal[5:] if isinstance(principal, str) and principal.startswith("user:") else ""
        name = ""
        if member:
            try:
                rows = entitlement.list_spaces(member) or []
            except Exception:
                rows = []
            name = next((r.get("name") or "" for r in rows if r.get("id") == owner[5:]), "")
        return "the team graph " + name if name else "a team graph"
    if scope == "community":
        return "a community graph"
    return "the local graph on this computer"


def _read_only_situation(sit: dict) -> dict:
    patched = dict(sit)
    patched.pop("guide", None)
    top = sit.get("top_domains") or []
    counts = sit.get("counts") or {}
    starters = sit.get("starters") or {}
    starter_count = len(starters.get("ids") or [])
    has_own = bool(
        sit.get("documents")
        or top
        or counts.get("concepts", 0) > starter_count
        or any(v for k, v in counts.items() if k != "concepts")
    )
    if has_own:
        topic = top[0]["domain"] if top else ""
        ask = (f"Ask about what is here, for example the topic {topic}, with vinc_brief."
               if topic else "Ask about what is here with vinc_brief or vinc_search.")
        second = ("This connection is read-only: use vinc_brief, vinc_search, or vinc_conventions "
                  "to explore; connect with OAuth or a full-access key on vincs.io/account to write.")
        patched["first_actions"] = [ask, second]
    else:
        patched["first_actions"] = [
            "This connection is read-only, so writes are refused: connect with OAuth or a full-access "
            "key on vincs.io/account to save your first note, decision, or document.",
            "Read vinc_conventions to see this graph's rules and structure, then ask with vinc_brief "
            "or vinc_search once content is saved.",
        ]
    return patched


def _t_whoami(args, bridge):
    owner = _owner(args, bridge)
    scope = owner_scope(owner)
    out = {"owner": owner, "scope": scope,
           "how": "pass space:'<id>' to any tool to act in that space; omit it for "
                  "your personal graph. Call this graph by its label when you talk to the "
                  "person; owner is an internal id."}
    from . import entitlement
    try:
        sit = bridge.request("GET", "/situation", params={"owner": owner})
    except Exception:
        sit = None
    if isinstance(sit, dict) and sit.get("executed"):
        out["situation"] = {k: sit[k] for k in _SITUATION_KEYS if k in sit}
        out["situation_source"] = "graph"
    else:
        out["situation_source"] = "unavailable"
    if args.get("types_review") is True:
        try:
            got = bridge.request("GET", "/types/review", params={"owner": owner})
        except Exception:
            got = None
        out["types_review"] = ({"count": got.get("count", 0), "rows": got.get("rows") or []}
                               if isinstance(got, dict) and got.get("executed") else {"source": "unavailable"})
    caller = args.get("_caller") if isinstance(args.get("_caller"), dict) else None
    from . import access
    got = access.describe(caller, owner)
    if got is not None:
        out["access"] = got
        if not got.get("can_write") and isinstance(out.get("situation"), dict):
            out["situation"] = _read_only_situation(out["situation"])
    if scope != "personal":
        if caller and caller.get("role"):
            out["role"] = caller["role"]
        out["label"] = _space_label(owner, scope, entitlement, args.get("_principal"))
        out["spaces_source"] = "not_applicable"
        return out
    out["label"] = "your personal graph"
    rows = entitlement.list_spaces(owner.split(":", 1)[1])
    out["spaces"] = [{"id": "personal", "name": "Personal", "role": "admin"}] + (rows or [])
    out["spaces_source"] = "account" if rows is not None else "unavailable"
    joined = entitlement.list_communities(owner.split(":", 1)[1])
    out["communities"] = joined or []
    out["communities_source"] = "account" if joined is not None else "unavailable"
    return out


def _t_doc_delete(args, bridge):
    return bridge.request("POST", "/doc/delete", body={
        "id": args["doc_id"], "owner": _owner(args, bridge), **_mutation_options(args)})


def _t_node(args, bridge):
    out = bridge.request("GET", "/node", params={
        "owner": _owner(args, bridge), "node_id": args["node_id"]})
    if (_was_seen(args, args["node_id"]) and isinstance(out, dict) and out.get("executed")
            and out.get("found") and isinstance(out.get("node"), dict)):
        node = out["node"]
        rev = node.get("rev")
        return {"kind": "node", "executed": True, "found": True, "seen": True,
                "reference": _reference_line(node.get("id") or args["node_id"],
                                             node.get("title") or node.get("name"),
                                             None if rev is None else f"rev {rev}")}
    return out


def _t_role(args, bridge):
    from .roles import contract
    if args.get("rules") is True:
        role = args.get("role")
        return bridge.request("GET", "/roles/rules", params={
            "owner": _owner(args, bridge), **({"role": role.strip()} if isinstance(role, str) and role.strip() else {}),
            **({"host": args["host"]} if isinstance(args.get("host"), str) and args["host"] else {})})
    return contract(args.get("role"), bridge, forced_owner=_owner(args, bridge),
                    limit=args.get("limit"), offset=args.get("offset", 0),
                    expected_hash=args.get("expected_hash"), expected_rev=args.get("expected_rev"),
                    compact=args.get("compact") is True)


_PART_FIELDS = {"procedure": ("id", "title", "domain", "one_liner", "props", "policies", "decisions"),
                "policy": ("id", "title", "domain", "props", "governs")}


def _part(kind, args, bridge):
    from store import canon
    item = args.get(kind)
    params = {"owner": _owner(args, bridge),
              **({kind: item.strip()} if isinstance(item, str) and item.strip() else {}),
              **({"limit": args["limit"]} if args.get("limit") is not None else {}),
              **({"offset": args["offset"]} if args.get("offset") else {})}
    got = bridge.request("GET", "/procedures" if kind == "procedure" else "/policies", params=params)
    if kind not in params or not got.get("executed") or not got.get("found"):
        return got
    node = got.get("node") or {}
    out = {"kind": kind, "executed": True, "found": True, **{k: node.get(k) for k in ("id", "title", "domain")}}
    if kind == "procedure":
        out.update(one_liner=node.get("one_liner") or "", props=node.get("props") or {},
                   policies=got.get("policies") or [], decisions=got.get("decisions") or [])
    else:
        out.update(props=node.get("props") or {}, governs=got.get("governs") or [])
    out.update(rev=node.get("rev"), hash=canon.digest({k: out.get(k) for k in _PART_FIELDS[kind]}))
    return out


def _t_procedure(args, bridge):
    return _part("procedure", args, bridge)


def _t_policy(args, bridge):
    return _part("policy", args, bridge)


def _t_role_export(args, bridge):
    role, fmt = args.get("role"), args.get("format") or "skill"
    if not isinstance(role, str) or not role.strip():
        return {"kind": "role_export", "executed": False, "error": "role_required",
                "note": "Name the role to export."}
    from .roles import ROLE_EXPORT_FORMATS
    if fmt not in ROLE_EXPORT_FORMATS:
        return {"kind": "role_export", "executed": False, "error": "invalid_export_format",
                "note": "format must be one of " + ", ".join(ROLE_EXPORT_FORMATS)}
    params = {"owner": _owner(args, bridge), "format": fmt,
              **({"roles": role.strip()} if fmt in ("grokbot", "agents-md-router") and "," in role else {"role": role.strip()})}
    if args.get("vinc_servers"):
        from .capability_maps import vinc_servers
        if vinc_servers(args["vinc_servers"]) is None:
            return {"kind": "role_export", "executed": False, "error": "invalid_vinc_servers",
                    "note": ("vinc_servers must be at most 32 server names of letters, digits, dot, "
                             "dash and underscore, comma separated")}
        params["vinc_servers"] = args["vinc_servers"]
    return bridge.request("GET", "/roles/export", params=params)


def _resolved_cited_sources(bridge, owner: str | None, output: str) -> tuple[str, ...]:
    from .role_output_gate import _ID, sources_line
    ids = list(dict.fromkeys(
        i for i in _ID.findall(output) + (sources_line(output) or [])
        if i.startswith(("record:", "episode:"))
    ))
    if not ids or not owner:
        return ()
    missing: set[str] = set()
    for start in range(0, len(ids), 100):
        got = bridge.request("GET", "/node-edges", params={
            "owner": owner, "nodes": json.dumps(ids[start:start + 100]), "limit": 1})
        if not isinstance(got, dict) or not got.get("executed") or not isinstance(got.get("missing_nodes"), list):
            return ()
        missing.update(m for m in got["missing_nodes"] if isinstance(m, str))
    return tuple(i for i in ids if i not in missing)


def role_check(role, output, bridge, *, owner=None, person_only_requests=None, self_authored=False):
    from .roles import contract
    from .role_output_gate import OutputGate
    if not isinstance(role, str) or not role.strip():
        return {"kind": "role_check", "executed": False, "error": "role_required",
                "note": "Name the role whose contract the output is checked against."}
    if not isinstance(output, str) or not output.strip() or len(output) > 131072:
        return {"kind": "role_check", "executed": False, "error": "output_required",
                "note": "Pass the final output as one non-empty string of at most 131072 characters."}
    got = contract(role.strip(), bridge, forced_owner=owner, capped=False)
    if not got.get("executed") or not got.get("found"):
        return {**got, "kind": "role_check"}
    resolved = _resolved_cited_sources(bridge, owner or getattr(bridge, "owner", None), output)
    requests = person_only_requests or []
    result = OutputGate(got["props"], self_authored=bool(self_authored)).evaluate(
        output, person_only_requests=requests if isinstance(requests, list) else [None],
        resolved_sources=resolved)
    warnings = []
    if not got.get("is_starter") and got.get("has_decision") is False:
        warnings.append("role has no rationale Decision (add a decision: node with an about edge explaining why this role is separate)")
    return {"kind": "role_check", "executed": True, "found": True, "role": got["id"],
            **({"resolved_from": got["resolved_from"]} if got.get("resolved_from") else {}),
            **result.as_dict(),
            **({"warnings": warnings} if warnings else {}),
            "note": ("pass releases this output only; it grants no tool, merge, deploy or publish "
                     "permission. A claim that something ran blocks here, because evidence must "
                     "come from the host, not from the caller. The role's never prose still binds "
                     "the operator beyond these structured checks.")}


def _t_role_check(args, bridge):
    return role_check(args.get("role"), args.get("output"), bridge, owner=args.get("owner") or getattr(bridge, "owner", None),
                      person_only_requests=args.get("person_only_requests"),
                      self_authored=args.get("self_authored"))


def _t_brief(args, bridge):
    out = bridge.request("GET", "/brief", params={
        "owner": _owner(args, bridge), "query": args["query"],
        "max_excerpts": args.get("max_excerpts", 3),
        "historical": "true" if args.get("historical") else None,
        "as_of": args.get("as_of"), "known_at": args.get("known_at"), "mode": args.get("mode"),
        "kinds": _kinds_param(args), **_type_params(args)})
    from .roles import is_role_id
    if is_role_id(args["query"].strip()) and out.get("executed"):
        role = _t_role({**args, "role": args["query"].strip()}, bridge)
        if role.get("error") == "role_contract_too_large" and role.get("compact") is False:
            role = _t_role({**args, "role": args["query"].strip(), "compact": True}, bridge)
        if role.get("found") or not role.get("executed"):
            out = {**out, "role": role}
    return _with_search_note(out)


_CITE_ORIGIN = (os.environ.get("VINC_CITE_ORIGIN") or "https://vincs.io").rstrip("/")


def _cite_origin() -> str:
    from . import selfhost
    if os.environ.get("VINC_CITE_ORIGIN") or not selfhost.enabled():
        return _CITE_ORIGIN
    return selfhost.public_url() or ""
_NODE_PREFIXES = ("concept:", "record:", "decision:", "episode:", "domain:", "bridge:")


def _cite_url(kind: str, ident: str, owner: str = "") -> str:
    owner = str(owner or "")
    space = (owner[len("team:"):] if owner.startswith("team:") else
             owner if owner.startswith("community:") else "personal")
    where = "doc" if kind == "doc" else "trace"
    origin = _cite_origin()
    return f"{origin}/app/?space={space}#view/{where}/{ident}" if origin else ""


def _t_host_search(args, bridge):
    fetchable = ("concept:", "record:", "decision:", "episode:")
    limit = int(args.get("limit", 20))
    raw = _t_search({"query": args["query"], "limit": limit,
                     "owner": args.get("owner"),
                     **{k: args[k] for k in ("mode", "historical", "as_of", "known_at") if k in args}}, bridge)
    from .toolcall import partial_search
    failed = not isinstance(raw, dict) or raw.get("error") or raw.get("executed") is False
    kept = partial_search(raw) if failed else raw
    if kept is None:
        raise RuntimeError("search_unavailable")
    seen: set[str] = set()
    docs: list[dict] = []
    for row in raw.get("rows") or []:
        if not isinstance(row, dict):
            continue
        doc_id = str(row.get("doc_id") or "").strip()
        if not doc_id or doc_id in seen:
            continue
        seen.add(doc_id)
        title = str(row.get("doc_title") or "").strip()[:160] or doc_id
        docs.append({"id": f"doc:{doc_id}", "title": title,
                     "url": _cite_url("doc", doc_id, args.get("owner"))})
    nodes: list[dict] = []
    for hit in raw.get("node_hits") or []:
        if not isinstance(hit, dict):
            continue
        nid = str(hit.get("id") or "").strip()
        if not nid.startswith(fetchable) or nid in seen:
            continue
        seen.add(nid)
        title = str(hit.get("title") or nid).strip() or nid
        nodes.append({"id": nid, "title": title,
                      "url": _cite_url("node", nid, args.get("owner"))})
    results: list[dict] = []
    for i in range(max(len(docs), len(nodes))):
        results += docs[i:i + 1] + nodes[i:i + 1]
    out = {"results": results[:limit]}
    if failed or raw.get("node_error") or raw.get("vector_note") or raw.get("partial") or \
            (raw.get("node_semantic") or {}).get("state") in ("partial", "empty_mirror",
                                                              "model_mismatch"):
        out["diagnostics"] = {k: raw[k] for k in ("arms", "node_semantic", "node_window",
                              "vector_rebuilding", "encoder_runtime_warning") if k in raw}
        if failed:
            out["diagnostics"]["search_error"] = kept["search_error"]
        if raw.get("node_error"):
            out["diagnostics"]["node_search_degraded"] = True
        if raw.get("vector_note"):
            out["diagnostics"]["chunk_semantic_diagnostic"] = True
    if raw.get("answer_note"):
        out["answer_note"] = raw["answer_note"]
    return out


class NotFound(Exception):
    pass


def _fetch_doc_or_fail(ident: str, raw) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    err = raw.get("error")
    if err or not raw.get("executed", True):
        hint = str(raw.get("hint") or "").strip()
        raise NotFound(f"{err or 'unknown doc_id'}: {ident}"
                       + (f". {hint}" if hint else ""))
    return raw


def _t_host_fetch(args, bridge):
    ident = str(args.get("id") or "").strip()
    if ident.startswith("doc:"):
        doc_id = ident[4:]
        raw = _fetch_doc_or_fail(ident, _t_doc_get(
            {"doc_id": doc_id, "owner": args.get("owner")}, bridge))
        title = str(raw.get("title") or doc_id)
        return {"id": ident, "title": title, "text": str(raw.get("text") or ""),
                "url": _cite_url("doc", doc_id, args.get("owner")),
                "metadata": {"kind": "document", "verified": raw.get("verified")}}
    if ident.startswith(_NODE_PREFIXES):
        raw = _t_brief({"query": ident, "owner": args.get("owner")}, bridge)
        if not isinstance(raw, dict):
            raw = {}
        node = raw.get("node") if isinstance(raw.get("node"), dict) else {}
        if raw.get("status") != "resolved" or node.get("id") != ident:
            raise NotFound(f"node not found: {ident}")
        title = str(node.get("title") or ident)
        parts = [str(raw.get("one_liner") or "").strip()]
        for ex in raw.get("excerpts") or []:
            if isinstance(ex, dict) and ex.get("excerpt"):
                parts.append(str(ex["excerpt"]))
        return {"id": ident, "title": title, "text": "\n\n".join(p for p in parts if p),
                "url": _cite_url("node", ident, args.get("owner")),
                "metadata": {"kind": node.get("kind") or "node",
                             "status": raw.get("status")}}
    raw = _fetch_doc_or_fail(ident, _t_doc_get(
        {"doc_id": ident, "owner": args.get("owner")}, bridge))
    title = str(raw.get("title") or ident)
    return {"id": ident, "title": title, "text": str(raw.get("text") or ""),
            "url": _cite_url("doc", ident, args.get("owner")),
            "metadata": {"kind": "document", "verified": raw.get("verified")}}
