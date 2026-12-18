# -*- coding: utf-8 -*-
from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import sys
import threading
import time
import uuid
import zlib

from store import failure_codes
from store import run_review as _run_review
from store import run_state as _run_rule

from . import edverify, role_output_gate
from .capability_maps import capability_verdict
from .roles import contract

ROLE_PREFIX = "concept:agent-"
RUN_PREFIX = _run_rule.RUN_PREFIX
LEGACY_TOPIC = _run_rule.LEGACY_TOPIC
topic = _run_rule.topic
STATES = _run_rule.STATES
OPEN_OUTCOME = "waiting"
ANSWERS = ("approve", "decline")
DECISION_KINDS = ("person_only", "ask_first")
EXPIRES_DEFAULT_S = _run_rule.EXPIRES_DEFAULT_S
EXPIRES_MIN_S = 60
EXPIRES_MAX_S = _run_rule.EXPIRES_MAX_S
REASON_MAX = 2000
PERSON_REASON = "a person must act"
PERSON_REQUIRED_MAX = 64
CLOSED_NOTE = ("closed once when runs stopped waiting for a person: this run was waiting on a "
               "person-only question, which no screen answers any more, so it ends and the host "
               "reports the actions to its person")
OWNER_CLOSE_PATH = ("the space owner's own credentials: vinc_run_submit with abandon:true, "
                    "owner_close:true and close_reason saying why (CLI: vinc run submit <run> "
                    "--abandon --owner-close --close-reason TEXT)")
CLOSED_BY_OWNER = "closed by the space owner"
CLOSE_KEYS = _run_rule.CLOSE_KEYS
STATE_KEYS = _run_rule.STATE_KEYS
ANSWER_KEYS = _run_rule.ANSWER_KEYS
VERDICTS = _run_rule.VERDICTS
VERDICT_NOTE_MAX = _run_rule.VERDICT_NOTE_MAX
SUCCESS = "success"
TASK_MAX = 4000
SUBJECT_MAX = 500
HOST_MAX = 120
TITLE_CHARS = 1024
OUTPUT_MAX = 131072
CITED_MAX = 200
CITES_REQUIRED = "required"
_EXISTS_BATCH = 100
USAGE_KEYS = ("tool_calls", "tokens_in", "tokens_out", "cost_usd")
_CAPABILITY_ID = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*")
CAPABILITIES_PER_STEP = 64
CAPABILITIES_MAX = 200
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
RESTATE = ("what you attempted and where its result can be read (a PR, commit or graph id), not "
           "as success: no host proof reaches this tool")
_CLAIM_CHECK = "side_effect_evidence"
ACTION_KEYS = ("command", "tool", "kind", "target", "exit_status", "call_id")
ACTIONS_PER_STEP = 64
ACTIONS_MAX = 200
NOTES_MAX = 50
HOST_RECORD_IDS_MAX = 200
OBSERVER_KEYS_ENV = "VINC_RUN_OBSERVER_KEYS"
HOST_RECORD_TYP = "run-host-record"
HOST_RECORD_AUD = "vinc-run"
HOST_RECORD_MAX_AGE_S = 900
HOST_RECORD_SKEW_S = 60
HOST_RECORD_JTI = re.compile(r"[A-Za-z0-9._:-]{8,128}")


def episode_id(run_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", run_id.lower()).strip("-")[:48].strip("-") or "run"
    return f"{RUN_PREFIX}{slug}-{hashlib.sha256(run_id.encode('utf-8')).hexdigest()[:8]}"


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(moment: datetime.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_stamp(text) -> datetime.datetime | None:
    try:
        return datetime.datetime.strptime(str(text or ""), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def expires_at(pending: dict) -> str:
    return _run_rule.expires_at(pending)


def expired(pending: dict, now: datetime.datetime | None = None) -> bool:
    return _run_rule.expired(pending, now or _now())


EXPIRED_REASON = "the request expired before a person answered"


def _person_rows(actions, reasons: dict, person: set, checks=()) -> list[dict]:
    rows = [{"action": a, "reason": str(reasons.get(a) or "")[:REASON_MAX],
             "kind": "person_only" if a in person else "ask_first"} for a in actions]
    if not rows:
        rows = [{"check": c, "reason": "", "kind": "person_only"} for c in checks]
    return rows[:PERSON_REQUIRED_MAX]


def _person_line(rows: list[dict]) -> str:
    named = [str(r.get("action") or r.get("check") or "") + (f" ({r['reason']})" if r.get("reason") else "")
             for r in rows if r.get("kind") == "person_only"]
    return (PERSON_REASON + (": " + "; ".join(named) if named else ""))[:REASON_MAX]


def _end_for_person(props: dict, rows: list[dict], *, at: str = "", note: str = "") -> None:
    _end(props, "blocked", _person_line(rows))
    props["person_required"] = rows
    if at:
        props["ended_at"] = at
    if note:
        props["closed_note"] = note


def _pending_rows(pending: dict) -> list[dict]:
    rows = [{"action": r["action"], "reason": str(r.get("reason") or "")[:REASON_MAX],
             "kind": r.get("kind") if r.get("kind") in DECISION_KINDS else "person_only"}
            for r in pending.get("requests") or [] if isinstance(r.get("action"), str)]
    if not rows:
        rows = _person_rows([a for a in pending.get("actions") or [] if isinstance(a, str)], {},
                            {a for a in pending.get("actions") or [] if isinstance(a, str)},
                            [c for c in pending.get("checks") or [] if isinstance(c, str)])
    return rows[:PERSON_REQUIRED_MAX]


def person_wait(props: dict) -> bool:
    return isinstance(props, dict) and _run_rule.person_wait(props)


def closed_person_wait(props: dict, note: str = CLOSED_NOTE) -> dict:
    pending = props.get("pending") if isinstance(props.get("pending"), dict) else {}
    out = {k: v for k, v in props.items() if k != "pending"}
    _end_for_person(out, _pending_rows(pending), note=note,
                    at=str(pending.get("asked_at") or props.get("last_asked_at") or ""))
    return out


def as_read(props: dict, now: datetime.datetime | None = None) -> dict:
    if not isinstance(props, dict) or props.get("state") != "waiting":
        return props
    pending = props.get("pending") if isinstance(props.get("pending"), dict) else {}
    if person_wait(props):
        return closed_person_wait(props)
    if not expired(pending, now):
        return props
    at = expires_at(pending)
    out = {k: v for k, v in props.items() if k != "pending"}
    out.update(outcome="blocked", state="done", ended_at=at, end_reason=EXPIRED_REASON,
               expired_at=at)
    return out


def decision_kind(pending: dict, policy: dict | None = None) -> str:
    kind = pending.get("kind")
    if kind in DECISION_KINDS:
        return kind
    actions = [a for a in pending.get("actions") or [] if isinstance(a, str)]
    if policy is None or not actions:
        return "person_only"
    person = {p.get("action") for p in policy.get("person_only") or [] if isinstance(p, dict)}
    return "person_only" if any(a in person for a in actions) else "ask_first"


NO_QUESTION = ("This run waits for a person, but its record names no action or check. Approving "
               "approves nothing; declining ends the run.")


def decision(pending: dict, policy: dict | None = None) -> dict:
    pending = _run_rule.readable({"pending": pending if isinstance(pending, dict) else {}})["pending"]
    actions = pending.get("actions") or []
    checks = pending.get("checks") or []
    kind = decision_kind(pending, policy)
    requests = pending.get("requests") or []
    if not requests:
        requests = [{"action": a, "reason": "", "kind": kind} for a in actions]
    question = pending.get("question") or (
        _question(actions, policy or {}, checks) if actions or checks else NO_QUESTION)
    return {"kind": kind, "question": question, "actions": actions,
            "requests": requests, "checks": checks,
            "asked_at": str(pending.get("asked_at") or ""), "expires_at": expires_at(pending)}


_LOCKS = tuple(threading.RLock() for _ in range(64))


_HOLDERS: dict[int, tuple[str, int]] = {}


def _stripe(eid: str) -> int:
    return zlib.crc32(eid.encode("utf-8")) % len(_LOCKS)


def lock_line(op: str, stripe: int, wait_ms: float, hold_ms: float, cross: bool) -> str:
    return (f"[run-lock] op={op} stripe={stripe} wait_ms={wait_ms:.1f} hold_ms={hold_ms:.1f} "
            f"cross={int(cross)}")


@contextlib.contextmanager
def locked(eid: str, op: str):
    index = _stripe(eid)
    lock, me = _LOCKS[index], threading.get_ident()
    seen = _HOLDERS.get(index)
    if seen is not None and seen[1] == me:
        with lock:
            yield
        return
    began = time.perf_counter()
    lock.acquire()
    got = time.perf_counter()
    _HOLDERS[index] = (eid, me)
    try:
        yield
    finally:
        _HOLDERS.pop(index, None)
        lock.release()
        done = time.perf_counter()
        cross = seen is not None and seen[0] != eid
        try:
            print(lock_line(op, index, (got - began) * 1000, (done - got) * 1000, cross),
                  file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass


def _failure(error: str, note: str, **extra) -> dict:
    return {"kind": "run", "executed": False, "error": error, "note": note, **extra}


def _no_state() -> dict:
    return _failure("invalid_run_state", "Invalid: this run record has no run state, so it cannot "
                    "go on and nothing changed. Start a new run with another run_id.")


def _no_role(state=None) -> dict:
    if state == "working":
        return _failure("invalid_run_state", "Invalid: this run record names no role this graph "
                        "has, so its host can neither go on nor abandon it, and nothing changed. "
                        "Close it with " + OWNER_CLOSE_PATH + ". Start a new run with another "
                        "run_id.")
    return _failure("invalid_run_state", "Invalid: this run record names no role this graph has, "
                    "so it cannot go on and nothing changed. Start a new run with another run_id.")


def _role_changed(state=None) -> dict:
    if state == "working":
        return _failure("role_changed", "Refused: this run's role contract changed after the run "
                        "started (its hash is not the one the run recorded), so its host can "
                        "neither go on nor abandon it, and nothing changed. Close it with "
                        + OWNER_CLOSE_PATH + ". Start a new run to work under the role as it is "
                        "now.")
    return _failure("role_changed", "Refused: this run's role contract changed after the run "
                    "started (its hash is not the one the run recorded), so nothing was approved "
                    "and nothing changed. Start a new run to work under the role as it is now.")


def _contract_moved(props: dict, got: dict) -> bool:
    pinned = props.get("role_hash")
    return pinned is not None and pinned != got.get("hash")


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _role_of(props: dict) -> str | None:
    role = props.get("role")
    if isinstance(role, str) and role.startswith(ROLE_PREFIX) and len(role) > len(ROLE_PREFIX):
        return role
    return None


def _record_role(bridge, owner: str, props: dict) -> tuple[dict | None, dict | None]:
    role, state = _role_of(props), props.get("state")
    if role is None:
        return None, _no_role(state)
    got = _fresh_role(bridge, owner, role)
    if not got.get("executed"):
        return None, {**got, "kind": "run"}
    if not got.get("found"):
        return None, _no_role(state)
    if _contract_moved(props, got):
        return None, _role_changed(state)
    return got, None


def _resolve(run) -> str | None:
    text = str(run or "").strip()
    if text.startswith(RUN_PREFIX):
        return text
    return episode_id(text) if _RUN_ID.fullmatch(text) else None


def load(bridge, owner: str, eid: str) -> dict | None:
    got = bridge.request("GET", "/runs", params={"owner": owner, "run": eid, "limit": 1,
                                                 "stored": "1"})
    if not got.get("executed"):
        return {"_error": got}
    for item in got.get("runs") or []:
        if item.get("id") == eid:
            props = _run_rule.readable(item.get("props"))
            if not isinstance(props.get("outcome"), str):
                props["outcome"] = OPEN_OUTCOME
            return props
    return None


_load = load


def _save(bridge, owner: str, eid: str, props: dict, *, title: str, link_role: bool = True,
          domain: str | None = None) -> dict:
    stamp = _stamp(_now())
    node = {"id": eid, "type": "episode", "title": title, "date": stamp[:10],
            "tags": ["agent-run"], "props": props}
    if domain is not None:
        node["domain"] = domain
    role = _role_of(props) if link_role else None
    return bridge.request("POST", "/ingest/fragment", body={
        "owner": owner, "nodes": [node] + ([{"id": role, "type": "concept"}] if role else []),
        "edges": [{"from": eid, "to": role, "type": "about"}] if role else []})


def reading(props: dict) -> str:
    state = props.get("state")
    tail = (_text(props.get("outcome")) or OPEN_OUTCOME) if state == "done" else _text(state)
    verdict = props.get("verdict")
    if verdict not in VERDICTS:
        return tail
    said = f"verdict {verdict}"
    return said if tail in ("", SUCCESS) else f"{tail}, {said}"


def title(props: dict, eid: str = "") -> str:
    role = _role_of(props)
    tail = reading(props)
    run_id = _text(props.get("run_id"))
    head = f"Run {run_id if _RUN_ID.fullmatch(run_id) else eid}"
    title = f"{head} of {role[len('concept:'):]}: {tail}" if role else f"{head}: {tail}"
    return title[:TITLE_CHARS]


_title = title


MAYBE_SAVED = ("The store did not confirm the save (a timeout or an unknown answer), so the run "
               "state may have been saved and may have advanced. Call again with the same "
               "arguments: a save that already applied is answered with the stored run and is "
               "counted once.")


def _outcome_unknown(out: dict) -> bool:
    return (out.get("write_may_have_applied") is True
            or out.get(failure_codes.KEY) in (failure_codes.SIDECAR_WRITE_UNCONFIRMED,
                                              failure_codes.SIDECAR_SERVER_ERROR))


def saved(bridge, owner: str, eid: str, props: dict, *, link_role: bool = True,
           domain: str | None = None) -> dict | None:
    out = _save(bridge, owner, eid, props, title=_title(props, eid), link_role=link_role,
                domain=domain)
    skipped = [w for w in out.get("warnings") or []
               if isinstance(w, str) and "skipped" in w and f"id={eid}" in w]
    if not out.get("executed") or out.get("error") or skipped:
        detail = out.get("error") or out.get("note") or (skipped[0] if skipped else None)
        if _outcome_unknown(out):
            return _failure("run_not_saved", MAYBE_SAVED, detail=detail, write_may_have_applied=True,
                            retryable=True)
        return _failure("run_not_saved", "The run state could not be saved, so nothing advanced. "
                        "Call again with the same arguments.", detail=detail,
                        write_may_have_applied=False, retryable=True)
    return None


_saved = saved


def _budget_left(policy: dict, props: dict) -> dict:
    budget = policy.get("budget") if isinstance(policy.get("budget"), dict) else {}
    used = props.get("used") if isinstance(props.get("used"), dict) else {}
    left = {}
    calls = _run_rule.number(budget.get("model_calls"))
    if calls is not None:
        left["model_calls"] = max(0, int(calls) - _run_rule.count(props.get("step")))
    tools_max = _run_rule.number(budget.get("tool_calls"))
    if tools_max is not None:
        left["tool_calls"] = max(0, int(tools_max) - int(_run_rule.number(used.get("tool_calls")) or 0))
    return left


def view(props: dict, eid: str, policy: dict | None = None, **extra) -> dict:
    state = props.get("state")
    run_id = _text(props.get("run_id"))
    out = {"kind": "run", "executed": True, "run": eid,
           "run_id": run_id if _RUN_ID.fullmatch(run_id) else eid, "role": _text(props.get("role")),
           "state": _text(state), "outcome": _text(props.get("outcome")) or OPEN_OUTCOME,
           "step": _run_rule.count(props.get("step")), **extra}
    if isinstance(props.get("host"), str) and props["host"]:
        out["host"] = props["host"]
    if isinstance(props.get("model_family"), str) and props["model_family"]:
        out["model_family"] = props["model_family"]
    if isinstance(props.get("trace_ref"), dict):
        out["trace_ref"] = dict(props["trace_ref"])
    if props.get("capability_flags"):
        out["capability_flags"] = list(props["capability_flags"])
    if props.get("verdict") in VERDICTS:
        out["verdict"] = props["verdict"]
        if isinstance(props.get("verdict_note"), str) and props["verdict_note"]:
            out["verdict_note"] = props["verdict_note"]
    for key in ("review", "routing"):
        if isinstance(props.get(key), dict):
            out[key] = dict(props[key])
    if props.get("answer") and state != "waiting":
        out["last_answer"] = {"answer": props["answer"], "answered_at": props.get("answered_at", ""),
                              "via": props.get("answer_via") or "agent"}
    if state == "waiting":
        pending = props.get("pending") or {}
        out["decision"] = decision(pending, policy)
        out["question"] = out["decision"]["question"]
        out["pending_actions"] = list(out["decision"]["actions"])
        out["ask"] = _run_rule.count(props.get("asks"))
        out["asked_at"] = out["decision"]["asked_at"]
        out["expires_at"] = out["decision"]["expires_at"]
        out["next"] = ("A person decides first. Show the question to your person, then call "
                       "vinc_run_submit with answer approve or decline as they chose. No output "
                       "is accepted while it waits.")
    elif state == "working":
        out["next"] = ("Do this step, then call vinc_run_submit with output. Name an action in "
                       "person_only_requests instead of taking it when the role lists it as person "
                       "only (the run ends and reports it for a person), or before taking it when "
                       "the role asks first. Report done work as " + RESTATE + ".")
        if policy is not None:
            out["task"] = _text(props.get("task"))[:TASK_MAX]
            out["policy"] = {k: policy[k] for k in ("reads", "gates", "output_kind", "act_policy",
                                                    "capabilities", "person_only", "never",
                                                    "cites")
                             if k in policy}
            out["budget_left"] = _budget_left(policy, props)
    else:
        out["ended_at"] = props.get("ended_at", "")
        out["end_reason"] = props.get("end_reason", "")
        if props.get("person_required"):
            out["person_required"] = [dict(r) for r in props["person_required"]]
            out["next"] = ("The run ended because a person must act. Tell your person each action "
                           "in person_required with its reason; take none of them. Once the person "
                           "has acted, start a new run if work remains.")
            if props.get("closed_note"):
                out["closed_note"] = props["closed_note"]
    return out


_view = view


def _fresh_role(bridge, owner: str, role: str) -> dict:
    return contract(role, bridge, forced_owner=owner, compact=True, capped=False)


def client_label(info) -> str:
    if not isinstance(info, dict):
        return ""
    parts = [str(info.get(k) or "").strip() for k in ("name", "version")]
    return " ".join(" ".join(p for p in parts if p).split())[:HOST_MAX]


def with_host(name: str, args, label: str):
    if name != "vinc_run_start" or not label or not isinstance(args, dict) or args.get("host"):
        return args
    return {**args, "host": label}


def start(args: dict, bridge, owner: str) -> dict:
    role, task = str(args.get("role") or "").strip(), str(args.get("task") or "").strip()
    run_id = str(args.get("run_id") or "").strip() or "run-" + uuid.uuid4().hex[:12]
    if not role:
        return _failure("role_required", "Invalid: name the role to run.")
    if not task or len(task) > TASK_MAX:
        return _failure("task_required", f"Invalid: pass the task as a non-empty string of at most "
                                         f"{TASK_MAX} characters.")
    if not _RUN_ID.fullmatch(run_id):
        return _failure("invalid_run_id", "Invalid: run_id is 1 to 128 letters, digits, '.', '_', "
                                          "':' or '-'.")
    subject = str(args.get("subject") or "").strip()[:SUBJECT_MAX]
    host = " ".join(str(args.get("host") or "").split())[:HOST_MAX]
    model_family = None
    if args.get("model_family") is not None:
        model_family, bad = _run_rule.model_family(args["model_family"])
        if bad:
            return _failure("invalid_model_family", f"Invalid: {bad}.")
    eid = episode_id(run_id)
    got = _fresh_role(bridge, owner, role)
    if not got.get("executed") or not got.get("found"):
        return {**got, "kind": "run"}
    with locked(eid, "start"):
        return _start(bridge, owner, eid, got, run_id=run_id, task=task, subject=subject, host=host,
                      model_family=model_family)


def _start(bridge, owner: str, eid: str, got: dict, *, run_id: str, task: str, subject: str,
           host: str, model_family) -> dict:
    existing = _load(bridge, owner, eid)
    if existing and "_error" in existing:
        return {**existing["_error"], "kind": "run"}
    if existing:
        if _role_of(existing) is None:
            return _no_role(existing.get("state"))
        if existing.get("role") != got["id"]:
            return _failure("run_id_in_use", "Invalid: this run_id belongs to another role.")
        if existing.get("state") not in STATES:
            return _no_state()
        read = as_read(existing)
        if read.get("state") != "done" and _contract_moved(existing, got):
            return _role_changed(read.get("state"))
        return _view(read, eid, got["props"], resumed=True)
    props = {"run_id": run_id, "role": got["id"], "outcome": OPEN_OUTCOME, "state": "working",
             "step": 0, "task": task, "started_at": _stamp(_now()), "role_rev": got.get("rev"),
             "role_hash": got.get("hash"), "used": {}, "approved": []}
    if subject:
        props["subject"] = subject
    if host:
        props["host"] = host
    if model_family:
        props["model_family"] = model_family
    failed = _saved(bridge, owner, eid, props,
                    domain=topic(props.get("role"), props.get("started_at")))
    if failed:
        return failed
    return _view(props, eid, got["props"], resumed=False)


def _end(props: dict, outcome: str, reason: str) -> None:
    props.update(outcome=outcome, state="done", ended_at=_stamp(_now()), end_reason=reason)
    props.pop("pending", None)


def _first_block(props: dict) -> None:
    if not props.get("blocked_at"):
        props["blocked_at"] = _stamp(_now())


def _over_budget(policy: dict, props: dict) -> str:
    budget = policy.get("budget") or {}
    used = props.get("used") or {}
    if "model_calls" in budget and _run_rule.count(props.get("step")) >= int(budget["model_calls"]):
        return "budget_model_calls"
    if "tool_calls" in budget and used.get("tool_calls", 0) > budget["tool_calls"]:
        return "budget_tool_calls"
    if "tokens" in budget and used.get("tokens_in", 0) + used.get("tokens_out", 0) > budget["tokens"]:
        return "budget_tokens"
    if "cost_usd" in budget and used.get("cost_usd", 0) > budget["cost_usd"]:
        return "budget_cost_usd"
    if "wall_seconds" in budget:
        started = _parse_stamp(props.get("started_at"))
        if started is None or (_now() - started).total_seconds() > budget["wall_seconds"]:
            return "budget_wall_seconds"
    return ""


def _add_usage(props: dict, usage) -> None:
    if not isinstance(usage, dict):
        return
    used = props.setdefault("used", {})
    for key in USAGE_KEYS:
        value = usage.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            used[key] = used.get(key, 0) + value


def _add_cited(props: dict, cited) -> None:
    if not isinstance(cited, list):
        return
    merged = list(props.get("cited_ids") or [])
    for item in cited:
        if isinstance(item, str) and ":" in item.strip() and item.strip() not in merged:
            merged.append(item.strip())
    if merged:
        props["cited_ids"] = merged[:CITED_MAX]


def _missing_ids(bridge, owner: str, ids: list[str]) -> list[str] | None:
    missing: list[str] = []
    for i in range(0, len(ids), _EXISTS_BATCH):
        got = bridge.request("GET", "/node-edges", params={
            "owner": owner, "nodes": json.dumps(ids[i:i + _EXISTS_BATCH]), "limit": 1})
        if not isinstance(got, dict) or not got.get("executed"):
            return None
        missing += [m for m in got.get("missing_nodes") or [] if isinstance(m, str)]
    return missing


def _citations(bridge, owner: str, props: dict, policy: dict, output: str) -> list[str]:
    if policy.get("cites") != CITES_REQUIRED:
        return []
    _add_cited(props, role_output_gate.sources_line(output) or [])
    ids = list(props.get("cited_ids") or [])
    if not ids:
        return ["citations_required"]
    missing = _missing_ids(bridge, owner, ids)
    if missing is None:
        return ["citations_unverified"]
    if not missing:
        return []
    kept = [i for i in ids if i not in set(missing)]
    if kept:
        props["cited_ids"] = kept
    else:
        props.pop("cited_ids", None)
    props["citations_missing"] = missing[:20]
    return ["citations_missing"]


def _used_capabilities(args: dict):
    raw = args.get("capabilities_used")
    if raw is None:
        return [], None
    if (not isinstance(raw, list) or len(raw) > CAPABILITIES_PER_STEP
            or any(not isinstance(c, str) or not _CAPABILITY_ID.fullmatch(c) for c in raw)):
        return [], (f"Invalid: capabilities_used is a list of at most {CAPABILITIES_PER_STEP} "
                    "capability ids such as github.pr.merge (no wildcards).")
    return list(dict.fromkeys(raw)), None


def _audit(policy: dict, used: list[str], approved: list[str]) -> list[dict]:
    caps = policy.get("capabilities") if isinstance(policy.get("capabilities"), dict) else {}
    allow_list = bool(caps.get("allow"))
    flags = []
    for cap in used:
        verdict = capability_verdict(caps, cap)
        if verdict == "deny":
            flags.append({"id": cap, "flag": "denied"})
        elif verdict == "approve" and cap not in approved:
            flags.append({"id": cap, "flag": "unapproved"})
        elif verdict is None and allow_list:
            flags.append({"id": cap, "flag": "outside_allow"})
    return flags


def _record_capabilities(props: dict, used: list[str], flags: list[dict], step: int) -> None:
    if used:
        merged = list(dict.fromkeys(list(props.get("capabilities_used") or []) + used))
        props["capabilities_used"] = merged[:CAPABILITIES_MAX]
    if flags:
        kept = list(props.get("capability_flags") or [])
        seen = {(f.get("id"), f.get("flag")) for f in kept}
        kept += [{**f, "step": step} for f in flags if (f["id"], f["flag"]) not in seen]
        props["capability_flags"] = kept[:CAPABILITIES_MAX]


def record_digest(entries) -> str:
    text = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _entries(raw, observed_by: str):
    bad = (f"Invalid: actions_run is a list of at most {ACTIONS_PER_STEP} calls, each with some of "
           + ", ".join(ACTION_KEYS) + " (command or tool), as the step ran them.")
    if not isinstance(raw, list) or len(raw) > ACTIONS_PER_STEP:
        return None, bad
    out = []
    for item in raw:
        if not isinstance(item, dict) or not item or set(item) - set(ACTION_KEYS):
            return None, bad
        status = item.get("exit_status")
        fields = {k: item.get(k, "") for k in ("command", "tool", "kind", "target", "call_id")}
        if (isinstance(status, bool) or not (status is None or isinstance(status, int))
                or not all(isinstance(v, str) for v in fields.values())):
            return None, bad
        entry = role_output_gate.RecordedAction(**fields, exit_status=status, observed_by=observed_by)
        if not role_output_gate.record_entry_valid(entry):
            return None, bad
        out.append(entry)
    return out, None


def _observer_keys(owner: str) -> list[bytes]:
    try:
        table = json.loads(os.environ.get(OBSERVER_KEYS_ENV) or "{}")
    except ValueError:
        return []
    keys = table.get(owner) if isinstance(table, dict) else None
    out = []
    for key in keys if isinstance(keys, list) else []:
        try:
            out.append(edverify.load_public(key))
        except (ValueError, TypeError):
            continue
    return out


def _host_record(args: dict, owner: str, eid: str, step: int, used: list):
    raw = args.get("host_record")
    if raw is None:
        return None, None, None
    if not isinstance(raw, dict) or set(raw) != {"entries", "attestation"} or not isinstance(
            raw.get("attestation"), str):
        return None, None, "Invalid: host_record is {entries, attestation}."
    entries, bad = _entries(raw["entries"], "host")
    if bad:
        return None, None, bad.replace("actions_run", "host_record.entries")
    keys = _observer_keys(owner)
    if not keys:
        return None, None, ("Refused: no host observer key is registered for this graph, so a host record "
                            "cannot be checked and nothing changed. Send the calls as actions_run instead.")
    want = record_digest(raw["entries"])
    for key in keys:
        payload = edverify.verify_assertion(key, raw["attestation"], max_age=HOST_RECORD_MAX_AGE_S,
                                            max_skew=HOST_RECORD_SKEW_S)
        jti = payload.get("jti") if payload else None
        if (payload and payload.get("typ") == HOST_RECORD_TYP and payload.get("aud") == HOST_RECORD_AUD
                and payload.get("run") == eid and payload.get("digest") == want
                and type(payload.get("step")) is int and payload["step"] == step
                and isinstance(jti, str) and HOST_RECORD_JTI.fullmatch(jti)):
            if jti in used:
                return None, None, ("Refused: this host record was already used on this run, so nothing "
                                    "changed. The host signs a new record for each step.")
            return entries, jti, None
    return None, None, ("Refused: the host record's attestation does not match this run, this step and "
                        "these entries, so nothing changed.")


def _step_record(args: dict, owner: str, eid: str, mode: str, props: dict):
    used = [i for i in props.get("host_record_ids") or [] if isinstance(i, str)] if isinstance(
        props.get("host_record_ids"), list) else []
    host, jti, bad = _host_record(args, owner, eid, _run_rule.count(props.get("step")) + 1, used)
    if bad:
        return None, ("invalid_host_record", bad)
    stated = None
    if args.get("actions_run") is not None:
        stated, bad = _entries(args.get("actions_run"), "agent")
        if bad:
            return None, ("invalid_actions_run", bad)
    if host is None and stated is None:
        return (None, False, None), None
    if mode != "output":
        return None, ("invalid_actions_run", "Invalid: actions_run and host_record go with output.")
    return ((host or []) + (stated or []), host is not None, jti), None


def _record_actions(props: dict, record, step: int) -> None:
    kept = list(props.get("actions_run") or [])
    for entry in record:
        kinds = sorted(role_output_gate.action_kinds(entry))
        if kinds:
            row = {"step": step, "kinds": kinds, "observed_by": entry.observed_by}
            if entry.exit_status is not None:
                row["exit_status"] = entry.exit_status
            kept.append(row)
    if kept:
        props["actions_run"] = kept[:ACTIONS_MAX]


def _question(actions: list[str], policy: dict, checks: list[str]) -> str:
    reasons = {p.get("action"): p.get("reason") for p in policy.get("person_only") or []
               if isinstance(p, dict)}
    parts = [f"{a}" + (f" ({reasons[a]})" if reasons.get(a) else "") for a in actions]
    if parts:
        return "A person decides before the role goes on: " + "; ".join(parts) + "."
    return "A gate asks a person to decide: " + ", ".join(checks) + "."


def _expires_in(args: dict):
    raw = args.get("expires_in_s")
    if raw is None:
        return EXPIRES_DEFAULT_S, None
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        raw = int(raw.strip())
    if isinstance(raw, bool) or not isinstance(raw, int) or not EXPIRES_MIN_S <= raw <= EXPIRES_MAX_S:
        return 0, (f"Invalid: expires_in_s is a whole number of seconds from {EXPIRES_MIN_S} to "
                   f"{EXPIRES_MAX_S} (12 hours).")
    return raw, None


def verdicts_for(policy: dict) -> tuple[str, ...]:
    if policy.get("tier") == "verify" or policy.get("output_kind") == "verdict":
        return _run_rule.CHECK_VERDICTS
    return _run_rule.WORK_VERDICTS


def _verdict(args: dict, policy: dict, mode: str):
    raw, note = args.get("verdict"), args.get("verdict_note")
    if raw in (None, "") and note in (None, ""):
        return None, "", None
    if raw in (None, ""):
        return None, "", "Invalid: verdict_note goes with a verdict."
    if mode != "output":
        return None, "", "Invalid: verdict goes with output, not with an answer or abandon."
    allowed = verdicts_for(policy)
    if not isinstance(raw, str) or raw not in allowed:
        return None, "", "Invalid: verdict for this role is one of " + ", ".join(allowed) + "."
    if note is not None and not isinstance(note, str):
        return None, "", "Invalid: verdict_note is a string."
    note = _run_rule.visible_line(note or "")
    if len(note) > VERDICT_NOTE_MAX:
        return None, "", f"Invalid: verdict_note is at most {VERDICT_NOTE_MAX} characters."
    if raw == "blocked" and not note:
        return None, "", "Invalid: a blocked verdict names what blocked it in verdict_note."
    return raw, note, None


def _review_args(args: dict, policy: dict, mode: str, verdict):
    raw_review, raw_routing = args.get("review"), args.get("routing")
    if raw_review is None and raw_routing is None:
        return None, None, None
    if mode != "output":
        return None, None, "Invalid: review and routing go with output, not with an answer or abandon."
    review = routing = None
    if raw_review is not None:
        if verdicts_for(policy) != _run_rule.CHECK_VERDICTS:
            return None, None, "Invalid: review is for a verify-tier role."
        review, problem = _run_review.review(raw_review)
        if problem:
            return None, None, f"Invalid: {problem}."
        if verdict is not None and verdict != review["verdict"]:
            return None, None, "Invalid: verdict and review.verdict differ."
    if raw_routing is not None:
        routing, problem = _run_review.routing(raw_routing)
        if problem:
            return None, None, f"Invalid: {problem}."
    return review, routing, None


def _record_verdict(props: dict, verdict, note: str) -> None:
    if verdict is None:
        return
    props["verdict"] = verdict
    if note:
        props["verdict_note"] = note
    else:
        props.pop("verdict_note", None)


def _bad_output(output) -> bool:
    return not isinstance(output, str) or not output.strip() or len(output) > OUTPUT_MAX


def _requests(args: dict, policy: dict, approved: list[str]):
    raw = args.get("person_only_requests")
    if raw is None:
        return [], [], [], None
    if not isinstance(raw, list):
        return [], [], [], "Invalid: person_only_requests is a list of {action, reason}."
    person = {p.get("action") for p in policy.get("person_only") or [] if isinstance(p, dict)}
    act = policy.get("act_policy") or {}
    gate, asks, never = [], [], []
    for item in raw:
        if (not isinstance(item, dict) or set(item) != {"action", "reason"}
                or not isinstance(item["action"], str) or not str(item["reason"] or "").strip()):
            return [], [], [], "Invalid: each person_only_request is exactly {action, reason}."
        action = item["action"]
        if action in approved:
            continue
        if act.get(action) == "never":
            never.append(action)
        elif action in person:
            gate.append(item)
        elif act.get(action) == "ask_first":
            asks.append(action)
        elif "." in action and capability_verdict(policy.get("capabilities"), action) == "approve":
            asks.append(action)
        else:
            return [], [], [], (f"Invalid: {action} is neither person only nor ask first for this "
                                "role, so it needs no request. Take it, or drop the request.")
    return gate, asks, never, None


def submit(args: dict, bridge, owner: str) -> dict:
    eid = _resolve(args.get("run"))
    if eid is None:
        return _failure("run_required", "Invalid: pass the run id vinc_run_start returned.")
    modes = [k for k in ("output", "answer", "abandon") if args.get(k) not in (None, "", False)]
    if len(modes) != 1:
        return _failure("one_input_required", "Invalid: pass exactly one of output, answer or "
                                              "abandon.")
    closing = args.get("owner_close") not in (None, False)
    if closing or args.get("close_reason") not in (None, ""):
        reason, bad = _close_reason(args, modes[0])
        if bad:
            return _failure("invalid_owner_close", bad)
        with locked(eid, "owner_close"):
            return _owner_close(args, bridge, owner, eid, reason)
    with locked(eid, "submit"):
        return _submit(args, bridge, owner, eid, modes[0])


def _close_reason(args: dict, mode: str) -> tuple[str, str]:
    reason = args.get("close_reason")
    reason = _run_rule.visible_line(reason)[:REASON_MAX] if isinstance(reason, str) else ""
    if args.get("owner_close") is not True or mode != "abandon" or not reason:
        return "", ("Invalid: an owner close is abandon:true with owner_close:true and a "
                    "non-empty close_reason saying why. Nothing changed.")
    return reason, ""


def _closer(args: dict, owner: str) -> tuple[str, str]:
    caller = args.get("_caller") if isinstance(args.get("_caller"), dict) else {}
    principal = caller.get("principal") if isinstance(caller.get("principal"), str) else ""
    if str(owner or "").startswith("team:") and caller.get("role") != "admin":
        return "", ("Refused: only an admin of this team space may close a run as its owner, and "
                    "this credential is not one, so nothing changed.")
    return principal or str(owner or "") or "local", ""


def _owner_close(args: dict, bridge, owner: str, eid: str, reason: str) -> dict:
    who, refused = _closer(args, owner)
    if refused:
        return _failure("owner_close_forbidden", refused)
    props = _load(bridge, owner, eid)
    if props is None:
        return {"kind": "run", "executed": False, "found": False, "error": "run_not_found",
                "note": "Unknown run: nothing to close."}
    if "_error" in props:
        return {**props["_error"], "kind": "run"}
    if props.get("state") not in STATES:
        return _no_state()
    if props.get("state") == "done":
        return _view(props, eid)
    if person_wait(props):
        closed = closed_person_wait(props)
        return _saved(bridge, owner, eid, closed, link_role=False) or _view(closed, eid)
    if props.get("state") != "working" or props.get("pending"):
        return _failure(
            "invalid_run_state", "Invalid: an owner close ends a working run, and this run waits "
            "on an ask-first question, so nothing changed. Its host answers or abandons it, or it "
            "closes when it expires.")
    props.update(closed_by=who, closed_at=_stamp(_now()), close_reason=reason)
    _end(props, "abandoned", CLOSED_BY_OWNER)
    view = _view(props, eid, closed_by=who, close_reason=reason)
    return _saved(bridge, owner, eid, props, link_role=False) or view


def _expire(bridge, owner: str, eid: str, props: dict) -> dict:
    props["expired_at"] = _stamp(_now())
    _end(props, "blocked", EXPIRED_REASON)
    refused = _failure(
        "request_expired", "Refused: the request expired before anyone answered, so the run "
        "ended as blocked. Start a new run to ask again.", run_state=_view(props, eid))
    return _saved(bridge, owner, eid, props) or refused


def _run_meta_args(args: dict):
    host = model_family = trace_ref = None
    if args.get("host") is not None:
        host, bad = _run_rule.host(args["host"])
        if bad:
            return None, None, None, ("invalid_host", f"Invalid: {bad}.")
    if args.get("model_family") is not None:
        model_family, bad = _run_rule.model_family(args["model_family"])
        if bad:
            return None, None, None, ("invalid_model_family", f"Invalid: {bad}.")
    if args.get("trace_ref") is not None:
        trace_ref, bad = _run_rule.trace_ref(args["trace_ref"])
        if bad:
            return None, None, None, ("invalid_trace_ref", f"Invalid: {bad}.")
    return host, model_family, trace_ref, None


def _apply_run_meta(props: dict, host: str | None, model_family: str | None,
                    trace_ref: dict | None) -> None:
    if host is not None:
        props["host"] = host
    if model_family is not None:
        props["model_family"] = model_family
    if trace_ref is not None:
        props["trace_ref"] = dict(trace_ref)


def _submit(args: dict, bridge, owner: str, eid: str, mode: str) -> dict:
    host, model_family, trace_ref, bad = _run_meta_args(args)
    if bad:
        return _failure(*bad)
    props = _load(bridge, owner, eid)
    if props is None:
        return {"kind": "run", "executed": False, "found": False, "error": "run_not_found",
                "note": "Unknown run: start one with vinc_run_start."}
    if "_error" in props:
        return {**props["_error"], "kind": "run"}
    if props.get("state") not in STATES:
        return _no_state()
    if props.get("state") == "done":
        return _view(props, eid)
    key = submit_key(args)
    if isinstance(props.get("last_submit"), dict) and props["last_submit"].get("key") == key:
        return _replay(bridge, owner, eid, props)
    if person_wait(props):
        closed = closed_person_wait(props)
        return _saved(bridge, owner, eid, closed, link_role=False) or _view(closed, eid)
    props["last_submit"] = {"key": key, "step": _run_rule.count(props.get("step")),
                            "asks": _run_rule.count(props.get("asks"))}
    if (props.get("state") == "waiting" and not expired(props.get("pending") or {})
            and host is not None and host != props.get("host")):
        return _failure(_run_rule.CODE, _run_rule.card_refusal(eid, ["host"]))
    got, failed = _record_role(bridge, owner, props)
    if (failed and failed.get("error") in ("role_changed", "invalid_run_state")
            and props["state"] == "waiting"):
        if mode == "abandon":
            _apply_run_meta(props, host, model_family, trace_ref)
            _end(props, "abandoned", "abandoned by the host")
            return _finish(bridge, owner, eid, props)
        if mode == "answer" and args.get("answer") == "decline":
            _apply_run_meta(props, host, model_family, trace_ref)
            return _answer(args, bridge, owner, eid, props, {})
    if failed:
        return failed
    policy = got["props"]
    used, bad = _used_capabilities(args)
    if bad:
        return _failure("invalid_capabilities_used", bad)
    recorded, bad = _step_record(args, owner, eid, mode, props)
    if bad:
        return _failure(*bad)
    verdict, note, bad = _verdict(args, policy, mode)
    if bad:
        return _failure("invalid_verdict", bad)
    review, routing, bad = _review_args(args, policy, mode, verdict)
    if bad:
        return _failure("invalid_review", bad)
    for field, value in (("review", review), ("routing", routing)):
        if value is not None:
            props[field] = value
    if review is not None and verdict is None:
        verdict = review["verdict"]
    _add_usage(props, args.get("usage"))
    _add_cited(props, args.get("cited_ids"))
    flags = _audit(policy, used, list(props.get("approved") or []))
    _record_capabilities(props, used, flags, int(props.get("step", 0)) + (mode == "output"))
    if mode == "abandon":
        _apply_run_meta(props, host, model_family, trace_ref)
        _end(props, "abandoned", "abandoned by the host")
        return _finish(bridge, owner, eid, props)
    if props["state"] == "waiting":
        if expired(props.get("pending") or {}):
            return _expire(bridge, owner, eid, props)
        if mode != "answer":
            return _failure("invalid_run_state", "Invalid: the run waits for an answer, not output.",
                            run_state=_view(props, eid, policy))
        _apply_run_meta(props, host, model_family, trace_ref)
        return _answer(args, bridge, owner, eid, props, policy)
    if mode == "answer":
        return _failure("invalid_run_state", "Invalid: the run is not waiting for an answer.")
    _apply_run_meta(props, host, model_family, trace_ref)
    over = _over_budget(policy, props)
    if over:
        if not _bad_output(args.get("output")):
            _record_verdict(props, verdict, note)
        _end(props, "blocked", over)
        _first_block(props)
        return _finish(bridge, owner, eid, props)
    return _output(args, bridge, owner, eid, props, policy, flags, (verdict, note), recorded)


def submit_key(args: dict) -> str:
    sent = {k: v for k, v in args.items() if isinstance(k, str) and not k.startswith("_")
            and k != "space"}
    text = json.dumps(sent, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _replay(bridge, owner, eid, props) -> dict:
    got, _failed = _record_role(bridge, owner, props)
    read = as_read(props)
    extra = {"replayed": True}
    gate = props.get("gate_results") if isinstance(props.get("gate_results"), dict) else {}
    if read.get("state") == "working" and gate.get("verdict") == "block":
        extra.update(status="blocked", failed_checks=list(gate.get("failed_checks") or []))
    if read.get("state") == "working" and props.get("answer") and "approved" in props:
        extra["approved"] = list(props.get("approved") or [])
    return _view(read, eid, got["props"] if got else None, **extra)


def _finish(bridge, owner, eid, props, **extra) -> dict:
    view = _view(props, eid, **extra)
    return _saved(bridge, owner, eid, props) or view


def _answer(args, bridge, owner, eid, props, policy) -> dict:
    answer = args.get("answer")
    if answer not in ANSWERS:
        return _failure("invalid_answer", "Invalid: answer is " + ", ".join(ANSWERS) + ".")
    pending = props.pop("pending", {}) or {}
    props["answered_at"] = _stamp(_now())
    props["answer"] = answer
    props["answered_actions"] = list(pending.get("actions") or [])
    props["answer_via"] = "agent"
    for key in ("answered_by", "answer_text"):
        props.pop(key, None)
    if answer == "decline":
        _end(props, "blocked", "declined by a person")
        return _finish(bridge, owner, eid, props)
    props["approved"] = list(dict.fromkeys(list(props.get("approved") or [])
                                           + list(pending.get("actions") or [])))
    props["state"] = "working"
    return _resume(bridge, owner, eid, props, policy)


def _resume(bridge, owner, eid, props, policy) -> dict:
    view = _view(props, eid, policy, approved=list(props.get("approved") or []))
    return _saved(bridge, owner, eid, props) or view


CLOSE_RETRY_S = 30
CLOSE_TRIES = 20
PERSON_WAITS_PAGE = 200
CLOSE_PASSES_MAX = 1000


def start_closing_person_waits(bridge, *, wait=None) -> threading.Thread:
    stop = threading.Event()
    pause = wait or stop.wait

    def run() -> None:
        for _ in range(CLOSE_TRIES):
            try:
                out = close_person_waits(bridge)
            except Exception as exc:                  # noqa: BLE001 — 시작을 막지 않는다
                out = {"executed": False, "error": type(exc).__name__}
            if out.get("executed"):
                if out["closed"] or out["failed"]:
                    payload = {"person_waits_closed": len(out["closed"]),
                               "person_waits_failed": len(out["failed"])}
                    if out["failed"]:
                        payload["failed_ids"] = [r["id"] for r in out["failed"]
                                                 if isinstance(r, dict) and r.get("id")]
                    print(json.dumps(payload), flush=True)
                if not out["failed"] and not out.get("truncated"):
                    return
            pause(CLOSE_RETRY_S)

    thread = threading.Thread(target=run, name="vinc-close-person-waits", daemon=True)
    thread.start()
    return thread


def close_person_waits(bridge, owners=None, *, page: int | None = None,
                       passes: int | None = None) -> dict:
    out = {"kind": "runs.person_waits_closed", "executed": False, "closed": [], "failed": [],
           "passes": 0}
    failed: set = set()
    cursor: dict | None = None
    for _ in range(passes or CLOSE_PASSES_MAX):
        params = {"limit": page or PERSON_WAITS_PAGE}
        if owners:
            params["owners"] = json.dumps(list(owners))
        if cursor is not None:
            params["after_owner"] = cursor["owner"]
            params["after_id"] = cursor["id"]
        got = bridge.request("GET", "/runs/person-waits", params=params)
        if not got.get("executed"):
            out["error"] = got.get("error") or "person waits could not be listed"
            return out
        out["executed"] = True
        out["passes"] += 1
        closed_now = 0
        for row in got.get("runs") or []:
            owner, eid = row.get("owner"), row.get("id")
            if not isinstance(owner, str) or not isinstance(eid, str) or not eid.startswith(RUN_PREFIX):
                continue
            with locked(eid, "close_person_wait"):
                props = _load(bridge, owner, eid)
                if not isinstance(props, dict) or "_error" in props or not person_wait(props):
                    continue
                bad = _saved(bridge, owner, eid, closed_person_wait(props), link_role=False)
            if bad:
                if (owner, eid) not in failed:
                    failed.add((owner, eid))
                    out["failed"].append({"owner": owner, "id": eid})
            else:
                closed_now += 1
                out["closed"].append({"owner": owner, "id": eid})
        if not got.get("truncated"):
            out["truncated"] = False
            return out
        nxt = got.get("next_cursor")
        if isinstance(nxt, dict) and nxt.get("owner") and nxt.get("id") and nxt != cursor:
            cursor = {"owner": nxt["owner"], "id": nxt["id"]}
            continue
        if not closed_now:
            out["truncated"] = True
            return out
    out["truncated"] = True
    return out


def _restate(policy: dict, output: str, failed) -> dict:
    ids = {g.get("id") for g in policy.get("gates") or []
           if isinstance(g, dict) and isinstance(g.get("check"), dict)
           and g["check"].get("type") == _CLAIM_CHECK}
    if not (set(failed) & (ids | {"never_" + _CLAIM_CHECK})):
        return {}
    only = {**policy, "never_checks": [], "person_only": [],
            "gates": [g for g in policy.get("gates") or []
                      if (g.get("check") or {}).get("type") in role_output_gate._REQUIRED]}
    said = role_output_gate.OutputGate(only).evaluate(output).evidence_sentences
    if not said:
        return {}
    return {"claim": said[0], "next": "Restate claim as " + RESTATE + ". Then submit output again."}


def _carried(props: dict, role_person: set) -> list[dict]:
    raw = props.get("record_pending")
    out = []
    for item in raw if isinstance(raw, list) else []:
        action = item.get("action") if isinstance(item, dict) else item
        reason = item.get("reason") if isinstance(item, dict) else ""
        if isinstance(action, str) and action in role_person:
            out.append({"action": action, "reason": reason if isinstance(reason, str) else ""})
    return out


def _output(args, bridge, owner, eid, props, policy, flags=(), verdict=(None, ""),
            recorded=(None, False, None)) -> dict:
    output = args.get("output")
    if _bad_output(output):
        return _failure("output_required", f"Invalid: pass the output as one non-empty string of at "
                                           f"most {OUTPUT_MAX} characters.")
    gate_requests, asks, never, bad = _requests(args, policy, list(props.get("approved") or []))
    if bad:
        return _failure("invalid_person_only_requests", bad)
    ttl, bad = _expires_in(args)
    if bad:
        return _failure("invalid_expires_in", bad)
    props["step"] = int(props.get("step", 0)) + 1
    props["output_ref"] = {"sha256": hashlib.sha256(output.encode("utf-8")).hexdigest(),
                           "chars": len(output)}
    record, host_observed, jti = recorded
    role_person = {p.get("action") for p in policy.get("person_only") or [] if isinstance(p, dict)}
    from_record = role_output_gate.recorded_person_only(record or (), role_person)
    if record is not None:
        _record_actions(props, record, props["step"])
    if jti:
        props["host_record_ids"] = ([i for i in props.get("host_record_ids") or [] if isinstance(i, str)]
                                    + [jti])[-HOST_RECORD_IDS_MAX:]
    described = {action: ("ran: " + "; ".join(role_output_gate.describe(e) for e in entries[:3]))[:REASON_MAX]
                 for action, entries in from_record.items()}
    carried = _carried(props, role_person) + [{"action": a, "reason": r} for a, r in described.items()]
    if carried:
        props["record_pending"] = carried
    _record_verdict(props, *verdict)
    if never or flags:
        props["gate_results"] = {"verdict": "block", "failed_checks": (
            [f"action_never:{a}" for a in never]
            + [f"capability_{f['flag']}:{f['id']}" for f in flags])}
        _first_block(props)
        failed = _saved(bridge, owner, eid, props)
        return failed or _view(props, eid, policy, status="blocked",
                               failed_checks=props["gate_results"]["failed_checks"])
    uncited = _citations(bridge, owner, props, policy, output)
    if uncited:
        props["gate_results"] = {"verdict": "block", "failed_checks": uncited}
        props.pop("last_submit", None)
        _first_block(props)
        failed = _saved(bridge, owner, eid, props)
        missing = props.get("citations_missing") if uncited == ["citations_missing"] else None
        return failed or _view(props, eid, policy, status="blocked", failed_checks=uncited,
                               **({"missing_ids": list(missing)} if missing else {}))
    props.pop("citations_missing", None)
    gate = role_output_gate.OutputGate(policy)
    result = gate.evaluate(output, person_only_requests=gate_requests, record=record,
                           host_observed=host_observed)
    props["gate_results"] = {"verdict": result.verdict, "failed_checks": list(result.failed_checks)}
    named = tuple(f"person_only ({a})" for a in [g["action"] for g in gate_requests] + [c["action"] for c in carried])
    advice = [line for line in gate.advice(result) if not line.startswith(named)]
    told = {"notes": list(result.notes)} if result.notes else {}
    if result.notes:
        props["record_notes"] = (_run_rule.notes(props.get("record_notes"))
                                 + [{"step": props["step"], "note": n} for n in result.notes])[-NOTES_MAX:]
    if result.verdict == "block":
        _first_block(props)
        failed = _saved(bridge, owner, eid, props)
        return failed or {**_view(props, eid, policy, status="blocked",
                                  failed_checks=list(result.failed_checks),
                                  evidence_sentences=list(result.evidence_sentences),
                                  **({"advice": advice} if advice else {}), **told),
                          **_restate(policy, output, result.failed_checks)}
    props.pop("record_pending", None)
    actions = list(dict.fromkeys(list(result.person_only_actions) + [c["action"] for c in carried] + asks))
    if result.verdict == "interrupt" or actions:
        person = (set(result.person_only_actions) | {g["action"] for g in gate_requests}
                  | {c["action"] for c in carried})
        reasons = {i["action"]: str(i["reason"]).strip()[:REASON_MAX]
                   for i in args.get("person_only_requests") or []}
        for item in carried:
            if item["reason"]:
                before = reasons.get(item["action"])
                reasons[item["action"]] = (f"{before}; {item['reason']}" if before else item["reason"])[:REASON_MAX]
        if result.verdict == "interrupt" or person & set(actions):
            rows = _person_rows(actions, reasons, person, list(result.failed_checks))
            _end_for_person(props, rows)
            return _finish(bridge, owner, eid, props, status="person_required",
                           **({"advice": advice} if advice else {}), **told)
        props["state"] = "waiting"
        now = _now()
        asked_at = _stamp(now)
        props["asks"] = int(props.get("asks") or 0) + 1
        props["last_asked_at"] = asked_at
        requests = [{"action": a, "reason": reasons.get(a, ""), "kind": "ask_first"} for a in actions]
        kind = "ask_first"
        props["pending"] = {"actions": actions, "checks": list(result.failed_checks),
                            "question": _question(actions, policy, list(result.failed_checks)),
                            "asked_at": asked_at, "kind": kind, "requests": requests,
                            "expires_at": _stamp(now + datetime.timedelta(seconds=ttl))}
        failed = _saved(bridge, owner, eid, props)
        if failed:
            return failed
        return _view(props, eid, policy, **({"advice": advice} if advice else {}), **told)
    _end(props, "success", "gates passed")
    return _finish(bridge, owner, eid, props, status="passed", **told)
