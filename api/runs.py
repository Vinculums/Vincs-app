# -*- coding: utf-8 -*-
from __future__ import annotations

from store import validity
from store import failure_codes as fc, pkns, run_state
from store.querybase import DOC_MIRROR_PREFIX

from . import events, query as q, readkit

DEFAULT_LIMIT = 50
MAX_LIMIT = 200
_DOC_ALIASES = ("doc:", DOC_MIRROR_PREFIX)


def clamp_limit(value) -> int:
    return readkit.clamp_limit(value, default=DEFAULT_LIMIT, maximum=MAX_LIMIT)


def parse_cited(value) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    if ":" not in text:
        raise ValueError("invalid_cited: expected a graph id with a type prefix, "
                         "such as record:x, decision:x or doc:x")
    return text


def _aliases(claim: str) -> tuple[str, ...]:
    for prefix in _DOC_ALIASES:
        if claim.startswith(prefix):
            doc = claim[len(prefix):]
            return tuple(p + doc for p in _DOC_ALIASES)
    return (claim,)


def _doc_id(claim: str) -> str | None:
    for prefix in _DOC_ALIASES:
        if claim.startswith(prefix):
            return claim[len(prefix):]
    return None


def claim_status(store, owner: str, claim: str) -> dict:
    out = {"id": claim, "found": False, "retired": False, "valid_until": "", "superseded_by": ""}
    doc = _doc_id(claim)
    if doc is not None:
        rows = readkit.run_plan(q.QueryPlan(
            "runs_claim_doc", "MATCH (d:_DocMeta) WHERE d.doc_id = $id AND d.owner_id = $owner "
            "RETURN " + validity.expr("d", "until") + " AS vu, d.superseded_by AS sb",
            {"id": pkns.key(owner, doc), "owner": owner}), store)
        if rows:
            out.update(found=True, valid_until=str(rows[0].get("vu") or ""),
                       superseded_by=str(rows[0].get("sb") or ""))
    elif claim.startswith(("record:", "decision:")):
        label, pk = (("Record", "record_id") if claim.startswith("record:")
                     else ("Decision", "decision_id"))
        cols = "x.props AS props, " + validity.expr("x", "until") + " AS vu"
        rows = readkit.run_plan(q.QueryPlan(
            f"runs_claim_{label}", f"MATCH (x:{label}) WHERE x.{pk} = $id AND x.owner_id = $owner "
            f"RETURN {cols}", {"id": pkns.key(owner, claim), "owner": owner}), store)
        if rows:
            props = readkit.props(rows[0].get("props"))
            vu = str(rows[0].get("vu") or props.get("valid_until") or "")
            sb = str(props.get("superseded_by")
                     or readkit.superseded_by(store, owner, label, pk, [claim]).get(claim) or "")
            out.update(found=True, valid_until=vu, superseded_by=sb)
    out["retired"] = bool(out["valid_until"] or out["superseded_by"])
    return out


def _episodes(store, owner: str) -> list[dict]:
    return readkit.run_plan(q.QueryPlan(
        "runs_list", "MATCH (e:Episode) WHERE e.owner_id = $owner AND "
        "e.episode_id STARTS WITH $prefix RETURN e.episode_id AS id, e.title AS title, "
        "e.date AS date, e.props AS props",
        {"owner": owner, "prefix": pkns.key(owner, events.RUN_PREFIX)}), store)


def parse_flagged(value) -> bool:
    if value in (None, "", False, "false", "0"):
        return False
    if value in (True, "true", "1"):
        return True
    raise ValueError("invalid_flagged: expected true or false")


def list_runs(store, *, owner: str, cited: str | None = None, role: str | None = None,
              run: str | None = None, flagged: bool = False, limit: int = DEFAULT_LIMIT,
              stored: bool = False, now=None) -> dict:
    from vinc_mcp import run_protocol as rp

    base = {"kind": "runs", "executed": False}
    if not owner:
        return {**base, "error": "owner is required", fc.KEY: fc.OWNER_REQUIRED}
    want_role = events.role_id(role)
    wanted = set(_aliases(cited)) if cited else set()
    try:
        rows = _episodes(store, owner)
        claim = claim_status(store, owner, cited) if cited else None
    except readkit.StoreFailed as exc:
        return {**base, "error": str(exc)}
    runs = []
    for row in rows:
        props = run_state.readable(row.get("props"))
        title = readkit.title(row.get("title"))
        if not stored:
            read = rp.as_read(props, now)
            if read is not props:
                if read.get("role") and read.get("run_id"):
                    title = rp._title(read, pkns.strip(row["id"]))
                props = read
            elif props.get("verdict") and props.get("role") and props.get("run_id"):
                title = rp._title(props, pkns.strip(row["id"]))
        run_role = events.role_id(props.get("role")) or ""
        if want_role and run_role != want_role:
            continue
        ids = list(props.get("cited_ids") or [])
        matched = [c for c in dict.fromkeys(ids) if c in wanted]
        if cited and not matched:
            continue
        if run and run not in (pkns.strip(row["id"]), str(props.get("run_id") or "")):
            continue
        flags = list(props.get("capability_flags") or [])
        if flagged and not flags:
            continue
        item = {"id": pkns.strip(row["id"]), "run_id": str(props.get("run_id") or ""),
                "role": run_role, "outcome": str(props.get("outcome") or ""),
                "end_reason": str(props.get("end_reason") or ""),
                "title": title, "date": str(row.get("date") or ""),
                "host": str(props.get("host") or ""), "cited_ids": ids, "capability_flags": flags}
        if isinstance(props.get("model_family"), str) and props["model_family"]:
            item["model_family"] = props["model_family"]
        if isinstance(props.get("trace_ref"), dict):
            item["trace_ref"] = dict(props["trace_ref"])
        if props.get("verdict"):
            item["verdict"] = props["verdict"]
            if props.get("verdict_note"):
                item["verdict_note"] = props["verdict_note"]
        for key in ("review", "routing"):
            if isinstance(props.get(key), dict):
                item[key] = props[key]
        if props.get("record_notes"):
            item["notes"] = list(props["record_notes"])
        if run:
            item["props"] = props if stored else run_state.public(props)
        if cited:
            item["matched"] = matched
        runs.append(item)
    runs.sort(key=lambda r: (r["date"], r["id"]), reverse=True)
    out = {"kind": "runs", "executed": True, "runs": runs[:limit], "total": len(runs),
           "truncated": len(runs) > limit}
    if claim is not None:
        out["claim"] = claim
    return out


def person_waits(store, *, owners=None, limit: int = DEFAULT_LIMIT,
                 after: tuple[str, str] | None = None) -> dict:
    from vinc_mcp import run_protocol as rp

    base = {"kind": "runs.person_waits", "executed": False}
    if owners is not None and (not isinstance(owners, list)
                               or not all(isinstance(o, str) and o for o in owners)):
        return {**base, "error": "invalid_owners: expected a JSON list of owner ids"}
    if after is not None and (not isinstance(after, (tuple, list)) or len(after) != 2
                              or not all(isinstance(v, str) and v for v in after)):
        return {**base, "error": "invalid_cursor: expected (owner, id) strings"}
    if owners == []:
        return {"kind": "runs.person_waits", "executed": True, "runs": [],
                "total": 0, "truncated": False}
    want = limit + 1
    batch = max(want, 1)
    clauses = ["e.owner_id IN $owners"] if owners is not None else [
        "e.owner_id IS NOT NULL AND e.owner_id <> ''"]
    params: dict = {"prefix": events.RUN_PREFIX, "waiting": '"waiting"', "batch": batch}
    if owners is not None:
        params["owners"] = sorted(set(owners))
    if pkns.enabled():
        clauses.append("e.episode_id STARTS WITH (e.owner_id + $sep + $prefix)")
        params["sep"] = pkns.SEP
    else:
        clauses.append("e.episode_id STARTS WITH $prefix")
    clauses.append("e.props CONTAINS $waiting")
    where = " AND ".join(clauses)
    items: list[dict] = []
    cursor: tuple[str, str] | None = (after[0], after[1]) if after is not None else None
    try:
        while len(items) < want:
            q_where = where
            q_params = dict(params)
            if cursor is not None:
                q_where += " AND (e.owner_id > $lo OR (e.owner_id = $lo AND e.episode_id > $li))"
                q_params["lo"] = cursor[0]
                q_params["li"] = pkns.key(cursor[0], cursor[1])
            rows = readkit.run_plan(q.QueryPlan(
                "runs_person_waits",
                f"MATCH (e:Episode) WHERE {q_where} "
                "RETURN e.owner_id AS owner, e.episode_id AS id, e.props AS props "
                "ORDER BY e.owner_id, e.episode_id LIMIT $batch",
                q_params), store)
            if not rows:
                break
            before = cursor
            for row in rows:
                owner = row.get("owner")
                rid = pkns.strip(row.get("id") or "")
                if not isinstance(owner, str) or not owner:
                    continue
                cursor = (owner, rid)
                if rid.startswith(events.RUN_PREFIX) and rp.person_wait(run_state.readable(row.get("props"))):
                    items.append({"owner": owner, "id": rid})
                    if len(items) >= want:
                        break
            if len(rows) < batch or cursor == before:
                break
    except readkit.StoreFailed as exc:
        return {**base, "error": str(exc)}
    truncated = len(items) > limit
    page = items[:limit]
    out = {"kind": "runs.person_waits", "executed": True, "runs": page,
           "total": len(page), "truncated": truncated}
    if truncated and page:
        out["next_cursor"] = {"owner": page[-1]["owner"], "id": page[-1]["id"]}
    return out
