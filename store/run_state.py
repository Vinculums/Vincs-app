# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import hashlib
import json
import math
import os
import re
import unicodedata

from . import run_review as _review

RUN_PREFIX = "episode:run-"
RUN_TOPIC = "vinc/work/runs"
LEGACY_TOPIC = "vinc/agent/harness"
ROLE_PREFIX = "concept:agent-"
_TOPIC_SLUG_MAX = 48
_month_re = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])")
QUESTION_KEYS = ("state", "pending", "asks", "last_asked_at", "task_cancelled", "actions_run", "record_pending",
                 "record_notes", "host_record_ids", "person_required", "closed_note", "last_submit")
CLOSE_KEYS = ("closed_by", "closed_at", "close_reason")
ANSWER_KEYS = ("approved", "answer", "answered_at", "answered_actions", "answered_by", "answer_via",
               "answer_text") + CLOSE_KEYS
STATE_KEYS = QUESTION_KEYS + ANSWER_KEYS
ROLE_KEYS = ("role", "role_hash")
CARD_KEYS = ("run_id", "task", "subject", "host", "step", "started_at")
STATES = ("working", "waiting", "done")
DONE = "done"
_PERSON_ONLY = "person_only"
CODE = "run_state_protected"
_NAMED_MAX = 20
_MISSING = object()
EXPIRES_MAX_S = 43200
EXPIRES_DEFAULT_S = 3600
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
_COUNT_DIGITS = 18
CHECK_VERDICTS = ("pass", "fail", "blocked")
WORK_VERDICTS = ("delivered", "partial", "blocked")
VERDICTS = ("pass", "fail", "delivered", "partial", "blocked")
VERDICT_NOTE_MAX = 300
NOTE_MAX = 300
PROPS = ("run_id", "role", "role_hash", "outcome", "state", "step", "asks", "task", "subject",
         "host", "model_family", "trace_ref", "started_at", "ended_at", "end_reason", "expired_at",
         "last_asked_at", "used", "cited_ids", "citations_missing", "capabilities_used",
         "capability_flags", "pending", "approved", "answer", "answered_at", "answered_actions",
         "answered_by", "answer_via", "answer_text", "task_cancelled", "verdict", "verdict_note",
         "record_notes", "person_required", "closed_note", "review", "routing", "last_submit") + CLOSE_KEYS
PENDING_PROPS = ("actions", "checks", "question", "asked_at", "expires_at", "kind", "requests")
_host_max = 120
_model_family_max = 120
_trace_name_max = 255
_trace_uri_max = 2048
_trace_sha256 = re.compile(r"[0-9a-f]{64}")
_trace_keys = frozenset({"sha256", "bytes", "name", "uri"})


def _month(started_at) -> str:
    if isinstance(started_at, str):
        text = started_at.strip()
        if _month_re.match(text):
            return text[:7]
    elif isinstance(started_at, (datetime.datetime, datetime.date)):
        return started_at.strftime("%Y-%m")
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m")


def topic(role, started_at=None) -> str:
    base = f"{RUN_TOPIC}/{_month(started_at)}"
    if not isinstance(role, str) or not role.startswith(ROLE_PREFIX):
        return base
    slug = re.sub(r"[^a-z0-9]+", "-", role[len(ROLE_PREFIX):].lower())[:_TOPIC_SLUG_MAX].strip("-")
    return f"{base}/{slug}" if slug else base

def run_id(nid) -> str | None:
    if not isinstance(nid, str):
        return None
    text = nid.strip()
    return text if text.startswith(RUN_PREFIX) else None


def props_of(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value) if value else {}
        except (TypeError, ValueError):
            return {}
    return value if isinstance(value, dict) else {}


def count(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, float):
        value = int(value) if value.is_integer() else 0
    elif isinstance(value, str):
        text = value.strip()
        value = int(text) if text.isdecimal() and len(text) <= _COUNT_DIGITS else 0
    return max(value, 0) if isinstance(value, int) else 0


def number(value) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return value if isinstance(value, float) and math.isfinite(value) else None


def _strings(value) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _dicts(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _flags(value) -> list[dict]:
    return [v for v in _dicts(value)
            if isinstance(v.get("id"), str) and isinstance(v.get("flag"), str)]


def notes(value) -> list[dict]:
    return [{"step": count(v.get("step")), "note": visible_line(v["note"])[:NOTE_MAX]}
            for v in _dicts(value) if isinstance(v.get("note"), str)]


def visible_line(text: str) -> str:
    kept = "".join(ch if unicodedata.category(ch) not in ("Cc", "Cf") else " " for ch in text)
    return " ".join(kept.split())


def _bounded_line(value, field: str, limit: int) -> tuple[str | None, str]:
    if not isinstance(value, str):
        return None, f"{field} must be a non-empty string of at most {limit} characters"
    cleaned = visible_line(value)
    if not cleaned or len(cleaned) > limit:
        return None, f"{field} must be a non-empty string of at most {limit} characters"
    return cleaned, ""


def host(value) -> tuple[str | None, str]:
    return _bounded_line(value, "host", _host_max)


def model_family(value) -> tuple[str | None, str]:
    return _bounded_line(value, "model_family", _model_family_max)


def trace_ref(value) -> tuple[dict | None, str]:
    if not isinstance(value, dict):
        return None, "trace_ref must be an object with sha256, bytes and name"
    extra = sorted(str(k) for k in value if k not in _trace_keys)
    if extra:
        return None, f"trace_ref has unknown keys: {', '.join(extra)}"
    sha256 = value.get("sha256")
    if not isinstance(sha256, str) or not _trace_sha256.fullmatch(sha256):
        return None, "trace_ref.sha256 must be a 64-character lowercase hex digest"
    size = value.get("bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        return None, "trace_ref.bytes must be a non-negative integer"
    name = value.get("name")
    if (not isinstance(name, str) or not name or len(name) > _trace_name_max
            or name != name.strip() or not name.isprintable()
            or "/" in name or "\\" in name or name in (".", "..")):
        return None, "trace_ref.name must be a file basename with no path separators"
    out = {"sha256": sha256, "bytes": size, "name": name}
    if "uri" in value:
        uri = value["uri"]
        if (not isinstance(uri, str) or not uri or len(uri) > _trace_uri_max
                or not uri.isprintable() or any(ch.isspace() for ch in uri)):
            return None, f"trace_ref.uri must be a non-empty URI string of at most {_trace_uri_max} characters"
        out["uri"] = uri
    return out, ""


def file_trace_ref(path: str | os.PathLike[str]) -> dict:
    raw_path = os.fspath(path)
    digest = hashlib.sha256()
    size = 0
    with open(raw_path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    name = os.path.basename(os.path.normpath(raw_path))
    ref, problem = trace_ref({"sha256": digest.hexdigest(), "bytes": size, "name": name})
    if problem or ref is None:
        raise ValueError(problem or "invalid trace file name")
    return ref


def readable(props) -> dict:
    out = dict(props_of(props))
    for key in ("step", "asks"):
        if key in out:
            out[key] = count(out[key])
    for key, read in (("cited_ids", _strings), ("capabilities_used", _strings),
                      ("approved", _strings), ("answered_actions", _strings),
                      ("capability_flags", _flags), ("record_notes", notes),
                      ("person_required", _dicts)):
        if key in out:
            out[key] = read(out[key])
    if "used" in out:
        used = out["used"] if isinstance(out["used"], dict) else {}
        out["used"] = {k: v for k, v in used.items() if number(v) is not None}
    if "closed_note" in out and not isinstance(out["closed_note"], str):
        out.pop("closed_note")
    if "last_submit" in out:
        mark = out["last_submit"]
        if isinstance(mark, dict) and isinstance(mark.get("key"), str) and mark["key"]:
            out["last_submit"] = {"key": mark["key"], "step": count(mark.get("step")),
                                  "asks": count(mark.get("asks"))}
        else:
            out.pop("last_submit")
    if "verdict" in out and out["verdict"] not in VERDICTS:
        out.pop("verdict")
    if "verdict_note" in out:
        if isinstance(out["verdict_note"], str):
            out["verdict_note"] = visible_line(out["verdict_note"])[:VERDICT_NOTE_MAX]
        else:
            out.pop("verdict_note")
    for key, read in (("review", _review.readable_review), ("routing", _review.readable_routing)):
        if key in out:
            got = read(out[key])
            if got is None:
                out.pop(key)
            else:
                out[key] = got
    if "model_family" in out:
        if isinstance(out["model_family"], str):
            got_mf = visible_line(out["model_family"])[:_model_family_max]
            if got_mf:
                out["model_family"] = got_mf
            else:
                out.pop("model_family")
        else:
            out.pop("model_family")
    if "trace_ref" in out:
        got_trace, _ = trace_ref(out["trace_ref"])
        if got_trace is None:
            out.pop("trace_ref")
        else:
            out["trace_ref"] = got_trace
    pending = out.get("pending")
    if out.get("state") == "waiting":
        out["asks"] = max(count(out.get("asks")), 1)
        if not isinstance(pending, dict):
            pending = out["pending"] = {}
    if isinstance(pending, dict):
        pending = out["pending"] = dict(pending)
        for key, read in (("actions", _strings), ("checks", _strings), ("requests", _dicts)):
            if key in pending:
                pending[key] = read(pending[key])
        if "question" in pending and not isinstance(pending["question"], str):
            pending.pop("question")
    return out


def public(props: dict) -> dict:
    return {k: v for k, v in props.items() if k != "last_submit"}


def writes(nodes) -> list[str]:
    blocked = []
    for node in nodes if isinstance(nodes, list) else []:
        rid = run_id(node.get("id")) if isinstance(node, dict) else None
        if rid is None:
            continue
        keys = set(props_of(node.get("props")))
        patched = set(props_of(node.get("props_patch")))
        if (keys | patched) & set(STATE_KEYS) or patched & set(ROLE_KEYS):
            blocked.append(rid)
    return blocked


def held(props) -> bool:
    return "state" in props_of(props)


def whole_props_refusal(rid: str) -> str:
    return (f"Refused: {rid} is a run record the run protocol keeps. A whole props would replace "
            f"its state ({', '.join(QUESTION_KEYS[:2])}, {', '.join(ANSWER_KEYS[:2])}, ...) and its "
            f"{', '.join(ROLE_KEYS)}, task and outcome. Send props_patch with the expected_rev you "
            f"read from vinc_node to change other keys. Nothing was written.")


def delete_refusal(rid: str, props=None) -> str:
    if readable(props).get("state") == "working":
        return (f"Refused: {rid} is a run that has not finished: it is working, and its record "
                f"keeps what its steps did. Its host ends it with vinc_run_submit abandon:true. "
                f"When the host is gone, or the run's role was deleted or changed so the host's "
                f"abandon is refused, the space owner closes it with their own credentials: "
                f"vinc_run_submit with abandon:true, owner_close:true and close_reason saying why "
                f"(CLI: vinc run submit <run> --abandon --owner-close --close-reason TEXT). After "
                f"that the owner can delete it. Nothing was deleted.")
    return (f"Refused: {rid} is a run that has not finished. It is working or waits on an "
            f"ask-first question, and deleting it would take that question away from the host "
            f"or erase the record of an answer. A waiting run closes when its host answers or "
            f"abandons it or its question expires; a working run closes when its host ends it "
            f"with vinc_run_submit abandon:true. After that the owner can delete it. Nothing was "
            f"deleted.")


def card_changes(stored: dict, title, props) -> list[str]:
    changed = []
    if title is not None:
        text = str(title)
        if (text if text.strip() else "") != (stored.get("title") or ""):
            changed.append("title")
    if props is not None:
        own, after = props_of(stored.get("props")), props_of(props)
        changed += [k for k in CARD_KEYS if after.get(k, _MISSING) != own.get(k, _MISSING)]
    return changed


def card_refusal(rid: str, fields: list[str]) -> str:
    return (f"Refused: {rid} waits on an ask-first question, and the person reads its "
            f"{', '.join(fields)} beside the question to decide. The card stays as it was "
            f"asked until the question is answered or expires; after that a write can change "
            f"it. Nothing was written.")


def keep_own(incoming, own, *, trusted: bool = False) -> tuple[dict, bool]:
    incoming = props_of(incoming)
    keys = STATE_KEYS
    if own is None:
        if trusted:
            return incoming, False
        kept = questions_only(incoming)
    else:
        own = props_of(own)
        if held(own):
            keys = STATE_KEYS + ROLE_KEYS
        if waiting(own):
            keys = keys + CARD_KEYS
        kept = {k: v for k, v in own.items() if k in keys}
    props = {k: v for k, v in incoming.items() if k not in keys}
    props.update(kept)
    differed = any(incoming.get(k, _MISSING) != kept.get(k, _MISSING) for k in keys)
    return props, differed


def _parse(text) -> datetime.datetime | None:
    try:
        return datetime.datetime.strptime(str(text or ""), _STAMP).replace(
            tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def expires_at(pending: dict) -> str:
    if pending.get("expires_at"):
        return str(pending["expires_at"])
    asked = _parse(pending.get("asked_at"))
    return (asked + datetime.timedelta(seconds=EXPIRES_DEFAULT_S)).strftime(_STAMP) if asked else ""


def expired(pending: dict, now: datetime.datetime) -> bool:
    until = _parse(expires_at(pending))
    return until is not None and now >= until


def person_wait(props) -> bool:
    read = readable(props)
    pending = read.get("pending") if isinstance(read.get("pending"), dict) else {}
    return read.get("state") == "waiting" and pending.get("kind") != "ask_first"


def waiting(props, now: datetime.datetime | None = None) -> bool:
    read = readable(props)
    if read.get("state") != "waiting":
        return False
    return not expired(read.get("pending") or {}, now or datetime.datetime.now(datetime.timezone.utc))


def unfinished(props, now: datetime.datetime | None = None) -> bool:
    read = readable(props)
    state = read.get("state")
    if state == DONE:
        return False
    if state == "waiting":
        return waiting(read, now)
    if state == "working":
        return True
    return any(read.get(k) not in (None, "", [], {}) for k in ANSWER_KEYS)


def _within_limit(pending: dict, now: datetime.datetime | None) -> dict:
    moment = (now or datetime.datetime.now(datetime.timezone.utc)).replace(microsecond=0)
    limit = moment + datetime.timedelta(seconds=EXPIRES_MAX_S)
    asked = _parse(pending.get("asked_at"))
    if asked is None or asked > moment:
        pending["asked_at"] = moment.strftime(_STAMP)
    until = _parse(pending.get("expires_at"))
    if until is None or until > limit:
        pending["expires_at"] = limit.strftime(_STAMP)
    return pending


def questions_only(props, now: datetime.datetime | None = None) -> dict:
    props = props_of(props)
    kept = {k: v for k, v in props.items() if k in QUESTION_KEYS}
    pending = kept.pop("pending", None)
    if not isinstance(pending, dict) and kept.get("state") == "waiting":
        pending = {}
    if isinstance(pending, dict):
        actions = pending.get("actions")
        actions = (list(dict.fromkeys(a for a in actions if isinstance(a, str)))
                   if isinstance(actions, list) else [])
        reasons: dict[str, str] = {}
        sent = pending.get("requests")
        for r in sent if isinstance(sent, list) else []:
            if (isinstance(r, dict) and isinstance(r.get("action"), str)
                    and isinstance(r.get("reason"), str)):
                reasons.setdefault(r["action"], r["reason"])
        kept["pending"] = _within_limit({
            **{k: v for k, v in pending.items() if k not in ("question", "requests")},
            "actions": actions, "kind": _PERSON_ONLY,
            "requests": [{"action": a, "reason": reasons.get(a, ""), "kind": _PERSON_ONLY}
                         for a in actions]}, now)
    kept["approved"] = []
    return kept


def warning(ids: list[str]) -> str:
    named = ", ".join(ids[:_NAMED_MAX])
    more = f" and {len(ids) - _NAMED_MAX} more" if len(ids) > _NAMED_MAX else ""
    return (f"{CODE}: kept this store's protocol state ({STATE_KEYS[0]}, "
            f"{', '.join(ANSWER_KEYS[:2])}, ...) and role on {len(ids)} run record(s): "
            f"{named}{more}. A run this store never saw keeps its question but no approval or "
            f"answer, a run that waits for a person keeps the title, {', '.join(CARD_KEYS[:3])}, "
            f"... the person reads, and a delete marker does not remove a run that has not "
            f"finished. A run's waiting, approval, answer and role change only through the run "
            f"protocol of the store that records them.")
