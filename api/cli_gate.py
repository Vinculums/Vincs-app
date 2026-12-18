from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess

from store import run_state
from vinc_mcp import toolcall, tools

from .cli_output import usage_error
from .node_schema import split_subject

ROLE = "concept:agent-decision-gate"
_READ_ONLY_PREFIX = "vinc_ro_"


def _git(args: list[str], cwd: str | None) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=60,
                              check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"git {' '.join(args)}: {exc}") from None
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise ValueError(f"git {' '.join(args)} failed: {detail[-1] if detail else done.returncode}")
    return done.stdout.decode("utf-8", errors="surrogateescape")


def diff_paths(ref: str, *, cwd: str | None = None) -> list[str]:
    out = _git(["diff", "--name-only", "--no-renames", "-z", f"{ref}...HEAD"], cwd)
    return [p for p in out.split("\0") if p]


def default_repo(*, cwd: str | None = None) -> str:
    try:
        url = _git(["remote", "get-url", "origin"], cwd).strip()
    except ValueError:
        url = ""
    if not url:
        url = _git(["rev-parse", "--show-toplevel"], cwd).strip()
    name = url.rstrip("/").replace("\\", "/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return name.removesuffix(".git").lower()


def qualify(path: str, repo: str) -> str:
    return path if split_subject(path.strip())[0] else f"{repo}:{path}"


def merge(results: list[dict]) -> dict:
    if not results:
        return {"kind": "decide_paths", "executed": True, "verdict": "pass", "paths": [],
                "path_count": 0, "flagged_paths": 0, "governing_count": 0,
                "retired_excluded": 0, "results_excluded": 0, "unqualified_paths": [],
                "note": "no touched paths"}
    bad = next((r for r in results if not isinstance(r, dict) or r.get("executed") is False
                or r.get("error")), None)
    if bad is not None:
        return bad
    first = results[0]
    out = {**first, "paths": [p for r in results for p in r.get("paths") or []],
           "unqualified_paths": [p for r in results for p in r.get("unqualified_paths") or []]}
    for key in ("path_count", "flagged_paths"):
        out[key] = sum(int(r.get(key) or 0) for r in results)
    out["governing_count"] = len({item["id"] for p in out["paths"]
                                  for item in p.get("governed_by") or []})
    if len(results) > 1:
        out["note"] = (f"sent in {len(results)} calls of at most {tools.DECIDE_PATHS_MAX} paths; "
                       "governing_count counts ids across every list shown, so a cut list "
                       "(truncated) can hide ids")
    out["verdict"] = "flag" if out["flagged_paths"] else "pass"
    return out


def markdown(result: dict) -> str:
    if not isinstance(result, dict):
        return str(result)
    if result.get("executed") is False or result.get("error"):
        err = result.get("error")
        message = err.get("message") if isinstance(err, dict) else err or result.get("note")
        return f"### Decision gate\n\nThe gate did not run: {message or 'unknown error'}.\n"
    paths = result.get("paths") or []
    flagged = [p for p in paths if p.get("count")]
    lines = ["### Decision gate", "",
             f"{len(flagged)} of {result.get('path_count', len(paths))} touched paths are governed "
             f"by {result.get('governing_count', 0)} recorded claims and decisions. Read them "
             "before merging; the gate does not decide whether this change breaks them.", ""]
    for p in flagged:
        lines.append(f"**`{p['path']}`** ({p['count']})")
        for item in p.get("governed_by") or []:
            how = (f"via `{item['via']}` ({item.get('relation', '')})" if item["match"] == "related"
                   else f"{item['match']} `{item.get('subject_path', '')}`")
            when = item.get("measured_at") or item.get("valid_from") or ""
            title = str(item.get("title") or "").replace("\n", " ")
            if len(title) > 160:
                title = title[:157] + "..."
            lines.append(f"- {item['kind']} `{item['id']}`: {title} ({how}"
                         + (f", {when}" if when else "") + ")")
        if p.get("truncated"):
            lines.append(f"- ... {p['count'] - len(p.get('governed_by') or [])} more")
        lines.append("")
    if not flagged:
        lines.append("No recorded claim or decision names these paths.")
        lines.append("")
    extra = []
    if result.get("retired_excluded"):
        extra.append(f"{result['retired_excluded']} retired claims left out")
    if result.get("unqualified_paths"):
        extra.append(f"{len(result['unqualified_paths'])} paths without a repository")
    if result.get("run_record"):
        rec = result["run_record"]
        extra.append("run recorded as `" + rec["episode_id"] + "`" if rec.get("recorded")
                     else "run not recorded: " + str(rec.get("reason") or ""))
    if extra:
        lines.append("_" + "; ".join(extra) + "._")
    return "\n".join(lines).rstrip() + "\n"


def _build_run_fragment():
    try:
        from vinc_client.run import build_run_fragment
    except ImportError:
        try:
            from vinc.sdk.run import build_run_fragment  # type: ignore[no-redef]
        except ImportError:
            return None
    return build_run_fragment


def record(result: dict, *, run_id: str, target: str, space: str, call, trace: dict | None,
           task_ref: str | None, host: str | None) -> dict:
    if target != "account":
        return {"recorded": False, "reason": "run records go to the account graph; "
                                             "pass --target account"}
    from .remote_client import api_key
    key = api_key() or ""
    if not key or key.startswith(_READ_ONLY_PREFIX):
        return {"recorded": False, "reason": "the key is read-only, so the gate writes nothing"}
    build = _build_run_fragment()
    if build is None:
        return {"recorded": False, "reason": "vinc_client is not installed"}
    ok = result.get("executed") is not False and not result.get("error")
    cited = sorted({item["id"] for p in result.get("paths") or []
                    for item in p.get("governed_by") or []})
    today = _dt.date.today().isoformat()
    fragment = build(
        run_id, role=ROLE, outcome="success" if ok else "error",
        title=(f"Decision gate run {run_id}: {result.get('verdict', 'error')}, "
               f"{result.get('flagged_paths', 0)} of {result.get('path_count', 0)} paths governed"),
        summary=(f"verdict {result.get('verdict', 'error')}; "
                 f"{result.get('governing_count', 0)} governing ids"),
        task_ref=task_ref, host=host, model_family="none", steps=1,
        tool_calls=max(1, -(-int(result.get("path_count") or 0) // tools.DECIDE_PATHS_MAX)),
        gate_results={"decision_gate": str(result.get("verdict") or "error")},
        cited_ids=cited[:200], trace=trace, domain=run_state.topic(ROLE, today),
        date=today)
    wrote = call("vinc_ingest", {"nodes": fragment["nodes"], "edges": fragment["edges"]})
    if not isinstance(wrote, dict) or wrote.get("error") or wrote.get("executed") is False:
        return {"recorded": False, "reason": "the write was refused",
                "detail": wrote.get("error") if isinstance(wrote, dict) else str(wrote)}
    return {"recorded": True, "episode_id": fragment["nodes"][0]["id"],
            "warnings": wrote.get("warnings") or []}


def _trace_ref(path: str) -> dict:
    return run_state.file_trace_ref(path)


def run(args, *, target: str, space: str) -> tuple[dict | None, int | None]:
    if (args.diff is None) == (args.paths is None):
        return None, usage_error("pass exactly one of --diff REF or --paths PATH...")
    try:
        raw = diff_paths(args.diff) if args.diff is not None else list(args.paths)
        repo = (args.repo or default_repo()).strip().lower() if any(
            not split_subject(p)[0] for p in raw) else ""
    except ValueError as exc:
        return None, usage_error(str(exc))
    paths = list(dict.fromkeys(qualify(p, repo) for p in raw if p.strip()))
    owner = getattr(args, "owner", None)
    common = {"owner": owner} if owner else {}
    if args.member_limit is not None:
        common["member_limit"] = args.member_limit
    chunks = [paths[i:i + tools.DECIDE_PATHS_MAX]
              for i in range(0, len(paths), tools.DECIDE_PATHS_MAX)]
    for chunk in chunks:
        try:
            tools.validate_args("vinc_decide_paths", {**common, "paths": chunk})
        except tools.InvalidArgument as exc:
            return None, usage_error(str(exc))

    if target == "account":
        from .remote_client import RemoteFailure, call as remote

        def call(name, data):
            return remote(name, data, space=space)
        try:
            result = merge([call("vinc_decide_paths", {**common, "paths": c}) for c in chunks])
            return _finish(args, result, target=target, space=space, call=call), None
        except RemoteFailure as exc:
            return exc.result, exc.exit_code
        except ValueError as exc:
            return None, usage_error(str(exc))
    from .cli_tools import _bridge
    with _bridge(args) as bridge:
        def call(name, data):
            return toolcall.call(name, data, bridge)
        result = merge([call("vinc_decide_paths", {**common, "paths": c}) for c in chunks])
        return _finish(args, result, target=target, space=space, call=call), None


def _finish(args, result: dict, *, target: str, space: str, call) -> dict:
    trace = None
    if getattr(args, "trace", None):
        with open(args.trace, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        trace = _trace_ref(args.trace)
    if getattr(args, "run_id", None):
        try:
            result = {**result, "run_record": record(
                result, run_id=args.run_id, target=target, space=space, call=call, trace=trace,
                task_ref=getattr(args, "task_ref", None), host=getattr(args, "host", None))}
        except ValueError as exc:
            result = {**result, "run_record": {"recorded": False, "reason": str(exc)}}
        except Exception as exc:   # noqa: BLE001 — 기록 실패가 verdict 를 지우지 않는다
            result = {**result, "run_record": {"recorded": False,
                                               "reason": f"{type(exc).__name__}: {exc}"}}
    if getattr(args, "summary", None):
        with open(args.summary, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown(result) + "\n")
    return result
