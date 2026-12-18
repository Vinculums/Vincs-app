# -*- coding: utf-8 -*-
from __future__ import annotations

from . import modern, run_protocol

EXTENSION = "io.modelcontextprotocol/tasks"
METHODS = ("tasks/get", "tasks/update", "tasks/cancel")
SUBMIT_TOOL = "vinc_run_submit"
ASK_KEY = "decision"
POLL_MS = 5000
TASK_SEP = ".q"


class TaskError(ValueError):
    pass


def client_capabilities(params) -> dict:
    meta = params.get("_meta") if isinstance(params, dict) else None
    caps = meta.get(modern.META_CAPABILITIES) if isinstance(meta, dict) else None
    return caps if isinstance(caps, dict) else {}


def tasks_declared(caps: dict) -> bool:
    ext = caps.get("extensions")
    return isinstance(ext, dict) and isinstance(ext.get(EXTENSION), dict)


def elicits(caps: dict) -> bool:
    declared = caps.get("elicitation")
    return isinstance(declared, dict) and (not declared or "form" in declared)


def task_id(eid: str, ask: int) -> str:
    return f"{eid}{TASK_SEP}{ask}"


def parse_task_id(text):
    if not isinstance(text, str):
        return None
    eid, sep, tail = text.rpartition(TASK_SEP)
    if not sep or not eid.startswith(run_protocol.RUN_PREFIX) or not tail.isdigit() or int(tail) < 1:
        return None
    return eid, int(tail)


def input_requests(question: str) -> dict:
    return {ASK_KEY: {"method": "elicitation/create", "params": {
        "mode": "form",
        "message": question or "A person decides before the role goes on.",
        "requestedSchema": {
            "type": "object",
            "properties": {"answer": {
                "type": "string", "enum": list(run_protocol.ANSWERS), "title": "Decision",
                "description": "approve lets the role take the listed actions; decline ends "
                               "the run as blocked."}},
            "required": ["answer"]}}}}


def answer_of(responses):
    got = responses.get(ASK_KEY) if isinstance(responses, dict) else None
    if not isinstance(got, dict) or got.get("action") != "accept":
        return None
    content = got.get("content")
    answer = content.get("answer") if isinstance(content, dict) else None
    return answer if answer in run_protocol.ANSWERS else None


def _task(props: dict, eid: str, ask: int, status: str, **extra) -> dict:
    asked = str(props.get("last_asked_at") or props.get("started_at") or "")
    return {"taskId": task_id(eid, ask), "status": status, "createdAt": asked,
            "lastUpdatedAt": str(props.get("answered_at") or asked), "ttlMs": None,
            "pollIntervalMs": POLL_MS, **extra}


def carry(result, params, args):
    if (not isinstance(result, dict) or not result.get("executed") or result.get("state") != "waiting"
            or not result.get("ask") or args.get("space")):
        return None
    caps = client_capabilities(params)
    question = str(result.get("question") or "")
    if tasks_declared(caps):
        now = str(result.get("asked_at") or "")
        return {"resultType": "task", "taskId": task_id(result["run"], int(result["ask"])),
                "status": "input_required", "statusMessage": question, "createdAt": now,
                "lastUpdatedAt": now, "ttlMs": None, "pollIntervalMs": POLL_MS}
    if elicits(caps):
        return modern.input_required(input_requests(question), client_capabilities=caps)
    return None


def _parsed(tid) -> tuple[str, int]:
    parsed = parse_task_id(tid)
    if parsed is None:
        raise TaskError("Failed to retrieve task: Task not found")
    return parsed


def _read(bridge, owner: str, tid) -> tuple[str, int, dict]:
    eid, ask = _parsed(tid)
    props = run_protocol.load(bridge, owner, eid)
    if props is not None and "_error" in props:
        raise RuntimeError(str(props["_error"].get("error") or "run could not be read"))
    if props is None or ask > int(props.get("asks") or 0):
        raise TaskError("Failed to retrieve task: Task not found")
    return eid, ask, props


def _current(props: dict, ask: int) -> bool:
    return props.get("state") == "waiting" and int(props.get("asks") or 0) == ask


def get(bridge, owner: str, params: dict, wrap) -> dict:
    eid, ask, props = _read(bridge, owner, params.get("taskId"))
    props = run_protocol.as_read(props)
    if _current(props, ask):
        if props.get("task_cancelled") == ask:
            return _task(props, eid, ask, "cancelled", statusMessage="The task was cancelled; the "
                         "run still waits for a person.")
        pending = props.get("pending") or {}
        question = run_protocol.decision(pending)["question"]
        return _task(props, eid, ask, "input_required", statusMessage=question,
                     inputRequests=input_requests(question))
    view = run_protocol.view(props, eid)
    return _task(props, eid, ask, "completed", statusMessage=f"The run is {props.get('state')}.",
                 result=wrap(view))


def update(bridge, owner: str, params: dict) -> dict:
    eid, _ask = _parsed(params.get("taskId"))
    with run_protocol.locked(eid, "tasks/update"):
        eid, ask, props = _read(bridge, owner, params.get("taskId"))
        answer = answer_of(params.get("inputResponses"))
        if answer and _current(props, ask) and props.get("task_cancelled") != ask:
            out = run_protocol.submit({"run": eid, "answer": answer}, bridge, owner)
            if not out.get("executed"):
                raise RuntimeError(str(out.get("error") or out.get("note") or "answer was not applied"))
    return {}


def cancel(bridge, owner: str, params: dict) -> dict:
    eid, _ask = _parsed(params.get("taskId"))
    with run_protocol.locked(eid, "tasks/cancel"):
        eid, ask, props = _read(bridge, owner, params.get("taskId"))
        if _current(props, ask) and props.get("task_cancelled") != ask:
            props["task_cancelled"] = ask
            failed = run_protocol.saved(bridge, owner, eid, props)
            if failed:
                raise RuntimeError(str(failed.get("error") or "task was not cancelled"))
    return {}
