from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Callable, Iterator

BATCH_ITEMS = 400
BATCH_BYTES = 3 * 1024 * 1024
RATE_RETRIES = 3
RATE_WAIT_CAP_S = 60.0
RATE_WAIT_TOTAL_S = 300.0
_STOP_CODES = ("quota_exceeded", "rate_limited", "outcome_unknown", "not_authenticated",
               "upstream_unavailable")
_STOP_EXIT = {"not_authenticated": 4, "upstream_unavailable": 5, "quota_exceeded": 6,
              "rate_limited": 6, "outcome_unknown": 7}
_ITEM_SEP_BYTES = len(", ")
_ENVELOPE_BYTES = len(json.dumps({"nodes": [], "edges": []}))


def _item_bytes(item: dict) -> int:
    return len(json.dumps(item, ensure_ascii=False).encode("utf-8")) + _ITEM_SEP_BYTES


def batches(items: list[dict], size: int = BATCH_ITEMS,
            max_bytes: int | None = BATCH_BYTES) -> list[list[dict]]:
    if max_bytes is None:
        return [items[i:i + size] for i in range(0, len(items), size)]
    out: list[list[dict]] = []
    chunk: list[dict] = []
    used = _ENVELOPE_BYTES
    for item in items:
        weight = _item_bytes(item)
        if chunk and (len(chunk) >= size or used + weight > max_bytes):
            out.append(chunk)
            chunk, used = [], _ENVELOPE_BYTES
        chunk.append(item)
        used += weight
    if chunk:
        out.append(chunk)
    return out


class CallFailed(Exception):
    def __init__(self, result: dict, exit_code: int | None = None):
        super().__init__(str(result))
        self.result = result
        self.exit_code = exit_code


def _code(result: dict) -> str:
    error = result.get("error") if isinstance(result, dict) else None
    if isinstance(error, dict):
        return str(error.get("code") or "")
    return str(result.get("status") or error or "") if isinstance(result, dict) else ""


def _message(result: dict) -> str:
    error = result.get("error") if isinstance(result, dict) else None
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or "")
    return str(error or result)


class _Session:
    def __init__(self, call: Callable[[str, dict], dict], sleep: Callable[[float], None]):
        self._call, self._sleep, self.made, self.waited = call, sleep, 0, 0.0

    def __call__(self, name: str, args: dict) -> dict:
        for attempt in range(RATE_RETRIES + 1):
            self.made += 1
            try:
                result = self._call(name, args)
            except CallFailed as exc:
                if _code(exc.result) != "rate_limited" or attempt == RATE_RETRIES:
                    raise
                wait = (exc.result.get("error") or {}).get("details", {}).get("retry_after_s")
                wait = min(RATE_WAIT_CAP_S, float(wait) if wait else 5.0)
                if self.waited + wait > RATE_WAIT_TOTAL_S:
                    raise
                self.waited += wait
                self._sleep(wait)
                continue
            return result
        raise AssertionError("unreachable")


def _quota(whoami: dict, space: str) -> dict | None:
    for row in whoami.get("spaces") or []:
        if str(row.get("id") or "").lower() == space and isinstance(row.get("quota"), dict):
            return row["quota"]
    quota = whoami.get("quota")
    return quota if isinstance(quota, dict) else None


def report_skeleton(kind: str, *, dry_run: bool, target: str, **sections) -> dict:
    return {"kind": kind, "executed": True, "applied": not dry_run, "dry_run": dry_run,
            "target": target, **sections, "calls": {"planned": 0, "made": 0}}


def _stop(report: dict, code: str, message: str, failure: dict | None = None,
          path: str | None = None) -> None:
    report["stopped"] = {"reason": code, "message": message}
    if path:
        report["stopped"]["path"] = path
    details = ((failure or {}).get("error") or {}).get("details") if isinstance(failure, dict) else None
    if isinstance(details, dict):
        for key, name in (("operation_id", "operation_id"), ("next", "next")):
            if details.get(key):
                report["stopped"][name] = details[key]
    report["error"] = {"code": code, "message": message}


def _stop_message(code: str, message: str, *, path: str | None, session: _Session,
                  done: int, total: int, noun: str) -> str:
    if code == "outcome_unknown":
        return (f"Stopped at {path}: {message} Nothing after it was sent; check the operation, "
                "then run the same command again.")
    if code == "rate_limited":
        return (f"The space kept refusing calls for going too fast; this run waited "
                f"{session.waited:.0f} s in total, its cap. Stopped after {done} of {total} {noun}. "
                f"Run the same command again in a few minutes to continue: {noun} already stored "
                "unchanged are not sent again.")
    return message


def _quota_fit(report: dict, quota: dict | None, todo: int, used: int, batches_needed: int, *,
               noun: str) -> int:
    report["quota"] = quota
    remaining = quota.get("remaining") if isinstance(quota, dict) and quota.get("metered") else None
    if not isinstance(remaining, int):
        return todo
    left = remaining - used
    if todo + batches_needed <= left:
        return todo
    fit = max(0, left - batches_needed)
    when = f" The daily allowance resets at {quota.get('resets_at')}." if quota.get("resets_at") else ""
    _stop(report, "quota_exceeded",
          f"This import needs {todo + batches_needed} more tool calls and the space has {left} "
          f"left today; sending {fit} of {todo} {noun} now.{when} Run the same command again "
          f"after the reset to continue: {noun} already stored unchanged are not sent again.")
    return fit


def human(head: list[str], report: dict, details: list[str]) -> str:
    lines = [*head, f"calls: {report['calls']['made']} made, {report['calls']['planned']} planned",
             *details]
    if report.get("stopped"):
        lines.append("stopped: " + report["stopped"]["message"])
    return "\n".join(lines)


def resolve_target(args) -> str:
    from . import cli_target
    target = cli_target.resolve_target(args.target)
    if target == "local" and args.space and args.space.strip().lower() != "personal":
        raise ValueError("--space requires --target account")
    return target


@contextmanager
def connect(args, target: str) -> Iterator[tuple[Callable[[str, dict], dict], dict]]:
    if target == "account":
        from . import cli_target
        from .remote_client import RemoteFailure, call as remote_call
        space = cli_target.resolve_space(args.space)

        def call(name, data):
            try:
                return remote_call(name, data, space=space)
            except RemoteFailure as exc:
                raise CallFailed(exc.result, exc.exit_code) from None
        yield call, {"space": space, "metered": True}
        return
    from vinc_mcp import toolcall
    from .cli_tools import _bridge
    with _bridge(args) as bridge:
        def call(name, data):
            result = toolcall.call(name, data, bridge)
            if isinstance(result, dict) and isinstance(result.get("error"), dict):
                raise CallFailed(result)
            return result
        call.store = getattr(getattr(bridge, "app", None), "store", None)
        call.owner = getattr(bridge, "owner", None)
        yield call, {}


def emit_report(report: dict, emit: Callable[[dict], int], render: Callable[[dict], str]) -> int:
    from . import cli_output
    if report.get("error") and cli_output.chosen_format() == "human":
        import sys
        sys.stdout.write(render(report) + "\n")
        return 1
    return emit(report)


def stop_exit(report: dict) -> int | None:
    return _STOP_EXIT.get((report.get("stopped") or {}).get("reason"))
