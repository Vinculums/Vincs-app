# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import hashlib
import json
import re

from store import validity
from store import failure_codes as fc, hub_contract, pkns, run_state
from store.querybase import mirror_id

from . import query as q, readkit, role_contract

KINDS = hub_contract.EVENT_KINDS
RESERVED = hub_contract.EVENT_RESERVED
SUBSCRIPTION_PREFIX = "record:event-subscription-"
EVAL_CARD_PREFIX = "record:eval-card-"
RUN_PREFIX = "episode:run-"
DEFAULT_LIMIT = 100
MAX_LIMIT = 500
TITLE_CAP = readkit.TITLE_CAP

_CURSOR = re.compile(r"(\d{1,18})\.(\d{1,18})")
_NEEDS = {"role.reading_changed": {"docs"}, "run.citation_superseded": {"nodes", "docs"},
          "role.lesson_added": {"nodes"}, "run.waiting": {"nodes"}, "run.answered": {"nodes"},
          "run.person_required": {"nodes"}, "run.blocked": {"nodes"}, "decision.recorded": {"nodes"}}
_RUN_KINDS = {"run.waiting", "run.answered", "run.person_required", "run.blocked"}
_DECISION_KINDS = {"role.lesson_added", "run.citation_superseded", "decision.recorded"}
_DECISION_TO_ROLE = tuple(sorted(
    rel for rel, pairs in q.SYNC_EDGE_RELS.items()
    if ("Decision", "decision_id", "Concept", "concept_id") in pairs
    and rel not in ("SUPERSEDES", "ATTACHES_TO")))


def parse_cursor(value) -> tuple[int, int] | None:
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text == "0":
        return 0, 0
    found = _CURSOR.fullmatch(text)
    if not found:
        raise ValueError("invalid_cursor: expected the cursor a previous call returned, or 0")
    return int(found.group(1)), int(found.group(2))


def format_cursor(pos: tuple[int, int]) -> str:
    return f"{pos[0]}.{pos[1]}"


def parse_kinds(value) -> tuple[str, ...]:
    if value in (None, "", []):
        return KINDS
    items = value.split(",") if isinstance(value, str) else list(value)
    out = []
    for item in items:
        name = str(item).strip()
        if name not in KINDS:
            raise ValueError(f"invalid_kind: {name!r} is not one of {', '.join(KINDS)}")
        if name not in out:
            out.append(name)
    return tuple(out)


def clamp_limit(value) -> int:
    return readkit.clamp_limit(value, default=DEFAULT_LIMIT, maximum=MAX_LIMIT)


def role_id(value) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    return text if text.startswith("concept:") else "concept:" + text


def event_id(owner: str, name: str, *identity) -> str:
    raw = json.dumps([owner, name, *identity], ensure_ascii=False, separators=(",", ":"))
    return "evt_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


_props = readkit.props
_title = readkit.title
_run = readkit.run_plan
_StoreFailed = readkit.StoreFailed
_superseded_by = readkit.superseded_by


def head(store, owner: str) -> tuple[int, int]:
    keys = {f"seq:{owner}": 0, f"seq:doc:{owner}": 1}
    rows = _run(q.QueryPlan("events_head", "MATCH (m:_SyncMeta) WHERE m.key IN $keys "
                            "RETURN m.key AS k, m.value AS v", {"keys": list(keys)}), store)
    pos = [0, 0]
    for row in rows:
        try:
            pos[keys[row["k"]]] = int(row.get("v") or 0)
        except (KeyError, TypeError, ValueError):
            continue
    return pos[0], pos[1]


def _changed(store, label: str, columns: str, owner: str, since: int, limit: int,
             where: str = "", params: dict | None = None) -> list[dict]:
    var = "x"
    return _run(q.QueryPlan(
        f"events_{label}",
        f"MATCH ({var}:{label}) WHERE {var}.owner_id = $owner AND {var}.sync_seq > $since{where} "
        f"RETURN {columns}, {var}.sync_seq AS seq ORDER BY {var}.sync_seq LIMIT $n",
        {"owner": owner, "since": since, "n": limit + 1, **(params or {})}), store)


def _page_end(sources: list[list[dict]], top: int, limit: int) -> tuple[int, bool]:
    end, more = top, False
    for rows in sources:
        if len(rows) > limit:
            more = True
            end = min(end, int(rows[limit - 1]["seq"]))
    return end, more


def _roles(store, owner: str) -> dict[str, dict]:
    rows = _run(q.QueryPlan(
        "events_roles", "MATCH (n:Concept) WHERE n.owner_id = $owner AND "
        "n.concept_id STARTS WITH $prefix RETURN n.concept_id AS id, n.domain AS domain, "
        "n.props AS props, " + validity.expr("n", "until") + " AS valid_until",
        {"owner": owner, "prefix": pkns.key(owner, role_contract.ID_PREFIX)}), store)
    out = {}
    day = role_contract.today()
    for row in rows:
        nid = pkns.strip(row["id"])
        props = _props(row.get("props"))
        if role_contract.is_role(nid, row.get("domain"), props, valid_until=row.get("valid_until"), day=day):
            reads = props.get("reads")
            out[nid] = {"reads": [r for r in reads if isinstance(r, str)]
                        if isinstance(reads, list) else []}
    return out


def _attached(store, owner: str, label: str, pk: str, rels: str, ids: list[str]) -> list[tuple]:
    if not ids:
        return []
    rows = _run(q.QueryPlan(
        f"events_attached_{label}",
        f"MATCH (a:{label})-[r:{rels}]->(b:Concept) WHERE a.{pk} IN $ids "
        "AND a.owner_id = $owner AND b.owner_id = $owner AND b.concept_id STARTS WITH $prefix "
        f"RETURN a.{pk} AS id, b.concept_id AS role",
        {"ids": pkns.keys(owner, ids), "owner": owner,
         "prefix": pkns.key(owner, role_contract.ID_PREFIX)}), store)
    return [(pkns.strip(r["id"]), pkns.strip(r["role"])) for r in rows]


def _runs(store, owner: str) -> list[tuple[str, dict]]:
    rows = _run(q.QueryPlan(
        "events_runs", "MATCH (e:Episode) WHERE e.owner_id = $owner AND "
        "e.episode_id STARTS WITH $prefix RETURN e.episode_id AS id, e.props AS props",
        {"owner": owner, "prefix": pkns.key(owner, RUN_PREFIX)}), store)
    return [(pkns.strip(r["id"]), run_state.readable(r.get("props"))) for r in rows]


def scan(store, *, owner: str, since: tuple[int, int] | None, limit: int = DEFAULT_LIMIT,
         role: str | None = None, kinds: tuple[str, ...] = KINDS) -> dict:
    base = {"kind": "events", "executed": False}
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    try:
        return _scan(store, owner=owner, since=since, limit=limit, role=role_id(role),
                     kinds=kinds or KINDS)
    except _StoreFailed as exc:
        return {**base, "error": str(exc)}


def _scan(store, *, owner, since, limit, role, kinds) -> dict:
    top = head(store, owner)
    out = {"kind": "events", "executed": True, "events": [], "has_more": False,
           "truncated": False, "head": format_cursor(top)}
    if since is None:
        return {**out, "cursor": format_cursor(top)}
    if since[0] > top[0] or since[1] > top[1]:
        return {**out, "cursor": format_cursor(top), "truncated": True}
    need = set().union(*(_NEEDS[k] for k in kinds))
    recs = decs = docs = tombs = runs = []
    if _RUN_KINDS & set(kinds):
        runs = _changed(store, "Episode", "x.episode_id AS id, x.title AS title, x.props AS props, "
                        "x.updated_at AS ts", owner, since[0], limit,
                        " AND x.episode_id STARTS WITH $run_prefix",
                        {"run_prefix": pkns.key(owner, RUN_PREFIX)})
    if {"role.lesson_added", "run.citation_superseded"} & set(kinds):
        recs = _changed(store, "Record", "x.record_id AS id, x.title AS title, x.props AS props, "
                        + validity.expr("x", "until") + " AS valid_until, x.updated_at AS ts", owner, since[0], limit)
    if _DECISION_KINDS & set(kinds):
        decs = _changed(store, "Decision", "x.decision_id AS id, x.title AS title, "
                        "x.props AS props, " + validity.expr("x", "from") + " AS valid_from, "
                        + validity.expr("x", "until") + " AS valid_until, "
                        "x.created AS created, x.updated_at AS ts", owner,
                        since[0], limit)
    if "docs" in need:
        docs = _changed(store, "_DocMeta", "x.doc_id AS id, x.title AS title, "
                        "x.content_hash AS hash, " + validity.expr("x", "until") + " AS valid_until, "
                        "x.superseded_by AS superseded_by, x.updated_at AS ts",
                        owner, since[1], limit)
        tombs = _changed(store, "_DocTombstone", "x.doc_id AS id, x.deleted_at AS ts",
                         owner, since[1], limit)
    n_end, n_more = _page_end([recs, decs, runs], top[0], limit) if "nodes" in need else (
        top[0], False)
    d_end, d_more = _page_end([docs, tombs], top[1], limit) if "docs" in need else (top[1], False)
    recs = [r for r in recs if int(r["seq"]) <= n_end]
    decs = [r for r in decs if int(r["seq"]) <= n_end]
    runs = [r for r in runs if int(r["seq"]) <= n_end]
    docs = [r for r in docs if int(r["seq"]) <= d_end]
    tombs = [r for r in tombs if int(r["seq"]) <= d_end]
    for rows in (recs, decs):
        for r in rows:
            r["id"] = pkns.strip(r["id"])
    found: dict[str, dict] = {}

    def emit(name, identity, data, row, counter):
        if role and data.get("role") != role:
            return
        eid = event_id(owner, name, *identity)
        found.setdefault(eid, {"eventId": eid, "name": name,
                               "timestamp": str(row.get("ts") or "") or _now(), "data": data,
                               "_pos": [counter, int(row["seq"])]})

    roles = _roles(store, owner) if (docs or tombs or recs or decs) and (
        "role.reading_changed" in kinds or "role.lesson_added" in kinds) else {}
    if "role.reading_changed" in kinds and roles:
        readers: dict[str, list[str]] = {}
        for rid, info in roles.items():
            for doc in info["reads"]:
                readers.setdefault(doc, []).append(rid)
        for r in docs:
            vu, sb = str(r.get("valid_until") or ""), str(r.get("superseded_by") or "")
            change = "retired" if (vu or sb) else "updated"
            for rid in sorted(readers.get(r["id"], ())):
                emit("role.reading_changed", (rid, r["id"], change, r.get("hash") or "", vu, sb),
                     {"role": rid, "doc_id": r["id"], "title": _title(r.get("title")),
                      "change": change, "content_hash": r.get("hash") or "",
                      "valid_until": vu, "superseded_by": sb}, r, "d")
        for r in tombs:
            for rid in sorted(readers.get(r["id"], ())):
                emit("role.reading_changed", (rid, r["id"], "deleted", str(r.get("ts") or "")),
                     {"role": rid, "doc_id": r["id"], "title": "", "change": "deleted",
                      "content_hash": "", "valid_until": "", "superseded_by": ""}, r, "d")
    if "role.lesson_added" in kinds and roles:
        lessons = [r for r in recs
                   if not r["id"].startswith((SUBSCRIPTION_PREFIX, EVAL_CARD_PREFIX))]
        by_id = {r["id"]: r for r in lessons} | {r["id"]: r for r in decs}
        pairs = (_attached(store, owner, "Record", "record_id", "ATTACHES_TO",
                           [r["id"] for r in lessons])
                 + _attached(store, owner, "Decision", "decision_id", "|".join(_DECISION_TO_ROLE),
                             [r["id"] for r in decs]))
        for lid, rid in sorted(set(pairs)):
            if rid not in roles or lid not in by_id:
                continue
            kind = "record" if lid.startswith("record:") else "decision"
            emit("role.lesson_added", (rid, lid),
                 {"role": rid, "lesson": lid, "lesson_kind": kind,
                  "title": _title(by_id[lid].get("title"))}, by_id[lid], "n")
    if "run.citation_superseded" in kinds:
        _citations(store, owner, recs, decs, docs, emit)
    if "run.waiting" in kinds:
        _waiting(runs, owner, emit)
    if "run.answered" in kinds:
        _answered(runs, owner, emit)
    if "run.person_required" in kinds:
        _person_required(runs, emit)
    if "run.blocked" in kinds:
        _blocked(runs, emit)
    if "decision.recorded" in kinds:
        _decisions(store, owner, decs, emit)
    events = sorted(found.values(), key=lambda e: (e["timestamp"], e["_pos"][0], e["_pos"][1],
                                                   e["eventId"]))
    return {**out, "events": events, "cursor": format_cursor((n_end, d_end)),
            "has_more": n_more or d_more}


def _citations(store, owner, recs, decs, docs, emit) -> None:
    retired: dict[str, tuple[dict, str, str, str]] = {}
    sup_r = _superseded_by(store, owner, "Record", "record_id", [r["id"] for r in recs])
    for r in recs:
        props = _props(r.get("props"))
        vu = str(r.get("valid_until") or "")
        sb = str(props.get("superseded_by") or sup_r.get(r["id"]) or "")
        if vu or sb:
            retired[r["id"]] = (r, vu, sb, "n")
    sup_d = _superseded_by(store, owner, "Decision", "decision_id", [r["id"] for r in decs])
    for r in decs:
        props = _props(r.get("props"))
        vu = str(r.get("valid_until") or "")
        sb = str(props.get("superseded_by") or sup_d.get(r["id"]) or "")
        if vu or sb:
            retired[r["id"]] = (r, vu, sb, "n")
    for r in docs:
        vu, sb = str(r.get("valid_until") or ""), str(r.get("superseded_by") or "")
        if vu or sb:
            for alias in (mirror_id(r["id"]), "doc:" + r["id"]):
                retired[alias] = (r, vu, sb, "d")
    if not retired:
        return
    for run_id, props in _runs(store, owner):
        cited = props.get("cited_ids")
        if not isinstance(cited, list):
            continue
        run_role = role_id(props.get("role")) or ""
        for claim in dict.fromkeys(c for c in cited if isinstance(c, str)):
            hit = retired.get(claim)
            if hit is None:
                continue
            row, vu, sb, counter = hit
            emit("run.citation_superseded", (run_id, claim, vu, sb),
                 {"run": run_id, "role": run_role, "claim": claim,
                  "valid_until": vu, "superseded_by": sb}, row, counter)


def _waiting(runs: list[dict], owner: str, emit) -> None:
    from vinc_mcp import run_protocol as rp

    for row in runs:
        props = run_state.readable(row.get("props"))
        pending = props.get("pending") if isinstance(props.get("pending"), dict) else {}
        at, role = str(pending.get("asked_at") or ""), role_id(props.get("role"))
        if props.get("state") != "waiting" or not at or run_state.person_wait(props):
            continue
        run_id, ask = pkns.strip(row["id"]), props["asks"]
        title = _title(row.get("title") if role else rp._title({**props, "run_id": ""}, run_id))
        emit("run.waiting", (run_id, ask, at),
             {"run": run_id, "role": role or "", "space": owner, "title": title,
              "ask": ask, "asked_at": at, "expires_at": str(pending.get("expires_at") or "")},
             {**row, "ts": at}, "n")


def _answered(runs: list[dict], owner: str, emit) -> None:
    for row in runs:
        props = run_state.readable(row.get("props"))
        answer, at = props.get("answer"), str(props.get("answered_at") or "")
        role = role_id(props.get("role"))
        if answer not in ("approve", "decline", "reply") or not at or not role:
            continue
        run_id = pkns.strip(row["id"])
        actions = list(props.get("answered_actions") or [])
        emit("run.answered", (run_id, at, answer),
             {"run": run_id, "role": role, "answer": answer, "answered_at": at,
              "actions": actions, "via": str(props.get("answer_via") or "agent"),
              "space": owner, "title": _title(row.get("title"))}, {**row, "ts": at}, "n")


def _person_required(runs: list[dict], emit) -> None:
    for row in runs:
        props = run_state.readable(row.get("props"))
        rows = props.get("person_required")
        if props.get("state") != "done" or not isinstance(rows, list) or not rows:
            continue
        actions = [str(r.get("action") or r.get("check") or "") for r in rows if isinstance(r, dict)]
        at = str(props.get("ended_at") or row.get("ts") or "")
        run_id = pkns.strip(row["id"])
        emit("run.person_required", (run_id, "person_required"),
             {"run": run_id, "role": role_id(props.get("role")) or "",
              "title": _title(row.get("title")), "actions": [a for a in dict.fromkeys(actions) if a],
              "ended_at": at}, {**row, "ts": at or row.get("ts")}, "n")


def _blocked(runs: list[dict], emit) -> None:
    for row in runs:
        props = run_state.readable(row.get("props"))
        gate = props.get("gate_results") if isinstance(props.get("gate_results"), dict) else {}
        checks = [c for c in gate.get("failed_checks") or [] if isinstance(c, str)] \
            if gate.get("verdict") == "block" else []
        reason = str(props.get("end_reason") or "")
        if props.get("outcome") == "blocked" and reason.startswith("budget_"):
            checks = [reason]
        at = str(props.get("blocked_at") or "")
        if not checks or not at:
            continue
        run_id = pkns.strip(row["id"])
        emit("run.blocked", (run_id, "blocked"),
             {"run": run_id, "role": role_id(props.get("role")) or "",
              "title": _title(row.get("title")), "checks": list(dict.fromkeys(checks)),
              "ended": props.get("state") == "done", "at": at}, row, "n")


def _about(store, owner: str, ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not ids:
        return out
    for label, pk in (("Concept", "concept_id"), ("Decision", "decision_id")):
        rows = _run(q.QueryPlan(
            f"events_about_{label}",
            f"MATCH (a:Decision)-[:ABOUT]->(b:{label}) WHERE a.decision_id IN $ids "
            f"AND a.owner_id = $owner AND b.owner_id = $owner "
            f"RETURN a.decision_id AS id, b.{pk} AS target",
            {"ids": pkns.keys(owner, ids), "owner": owner}), store)
        for r in rows:
            out.setdefault(pkns.strip(r["id"]), []).append(pkns.strip(r["target"]))
    return out


def _decisions(store, owner: str, decs: list[dict], emit) -> None:
    live = []
    for r in decs:
        props = _props(r.get("props"))
        if r["id"].startswith("decision:") and not r.get("valid_until") \
                and not props.get("superseded_by"):
            live.append((r, props))
    about = _about(store, owner, [r["id"] for r, _ in live])
    for r, props in live:
        emit("decision.recorded", (r["id"],),
             {"decision": r["id"], "title": _title(r.get("title")),
              "about": sorted(set(about.get(r["id"], ()))),
              "is_policy": r["id"].startswith("decision:policy-"),
              "valid_from": str(r.get("valid_from") or ""),
              "created": str(r.get("created") or "")}, r, "n")


def public(result: dict) -> dict:
    if not isinstance(result, dict) or not isinstance(result.get("events"), list):
        return result
    return {**result, "events": [{k: v for k, v in e.items() if k != "_pos"}
                                 for e in result["events"]]}
