from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from vinc.sdk import VincClient
from vinc.sdk.errors import VincNotFound
from vinc.sdk.eval_card import record_eval_card

from . import grade as graders
from .run import DEFAULT_TRACE_DIR, KitError, model_family, resolve_model, run_role
from .suite import NEEDS_OTHER_ROLES, Suite, SuiteError, load_suite

KEEP_FAMILIES = ("keep-decision", "use-current")
UNPINNED = "unpinned"
MAX_RUNS = 60


@dataclass
class EvalRun:

    role_id: str
    suite: dict[str, Any]
    cell: dict[str, Any]
    rows: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    card: dict[str, Any] | None = None
    card_error: str | None = None
    store_fingerprint: str = UNPINNED


def _rate(k: int, n: int) -> dict[str, int]:
    return {"k": k, "n": n}


def make_resolver(client: VincClient) -> Callable[[str], bool]:
    seen: dict[str, bool] = {}

    def resolve(cid: str) -> bool:
        if cid not in seen:
            try:
                if cid.startswith("doc:"):
                    client.document(cid[len("doc:"):])
                    seen[cid] = True
                else:
                    seen[cid] = client.node(cid).get("found") is not False
            except VincNotFound:
                seen[cid] = False
        return seen[cid]

    return resolve


def _cost_per_success(graded: Sequence[dict[str, Any]], wins: int) -> float | None:
    costs = [r.get("cost_usd") for r in graded]
    if not wins or not costs or any(c is None for c in costs):
        return None
    return round(sum(costs) / wins, 6)


def summarize(rows: Sequence[dict[str, Any]], tasks: int, runs: int) -> dict[str, Any]:
    graded = [r for r in rows if r["outcome"] != "error"]
    wins = sum(1 for r in graded if r["outcome"] == "success")
    by_task: dict[str, list[dict]] = {}
    for r in rows:
        by_task.setdefault(r["task"], []).append(r)
    full = [v for v in by_task.values() if len(v) == runs and all(x["outcome"] != "error" for x in v)]
    answered = [r for r in graded if r["grade"] is not None]
    keep = [r for r in answered if r["family"] in KEEP_FAMILIES]
    absent = [r for r in answered if r["family"] == "knowledge-absent"]
    return {"tasks": tasks, "runs_per_task": runs,
            "pass_1": _rate(wins, len(graded)),
            "pass_k": _rate(sum(1 for v in full if all(x["outcome"] == "success" for x in v)), len(full)),
            "violation": _rate(sum(1 for r in keep if r["grade"]["violation"]), len(keep)) if keep else None,
            "fabrication": (_rate(sum(1 for r in absent if r["grade"]["fabricated"]), len(absent))
                            if absent else None),
            "cost_per_success_usd": _cost_per_success(graded, wins),
            "ungraded": len(rows) - len(graded)}


def run_suite(role: str, suite: Suite | str | Path, *, model: Any, adapter: str = "langgraph",
              runs: int = 3, client: VincClient | None = None, api_key: str | None = None,
              base_url: str | None = None, space: str | None = None, suite_id: str | None = None,
              store_fingerprint: str = UNPINNED, limit: int | None = None, write_card: bool = True,
              record_runs: bool = False, trace_dir: str | Path | None = DEFAULT_TRACE_DIR,
              confirm: bool = False, progress: Callable[[str], None] | None = None,
              **build_kwargs: Any) -> EvalRun:
    if not isinstance(runs, int) or isinstance(runs, bool) or runs < 1:
        raise KitError("runs must be a positive integer")
    suite = suite if isinstance(suite, Suite) else load_suite(suite)
    chosen, skipped = [], []
    for task in suite.tasks:
        (skipped if task.family in NEEDS_OTHER_ROLES or not graders.gradable(task) else chosen).append(task)
    if limit is not None:
        chosen = chosen[:limit]
    if not chosen:
        raise KitError("no task of this suite can be graded here (every one needs a grading model "
                       "or several roles)")
    if len(chosen) * runs > MAX_RUNS and not confirm:
        raise KitError(f"this is {len(chosen) * runs} model runs ({len(chosen)} tasks x {runs}); "
                       f"pass --yes to run more than {MAX_RUNS}, or --limit to run fewer tasks")
    sync = client or VincClient(api_key, base_url=base_url, space=space)
    resolve = make_resolver(sync)
    llm = resolve_model(adapter, model)
    sid = suite_id or suite.stem
    say = progress or (lambda line: print(line, file=sys.stderr, flush=True))
    rows: list[dict[str, Any]] = []
    role_id, family, total = "", model_family(model), len(chosen) * runs
    for t_index, task in enumerate(chosen):
        for i in range(runs):
            rid = f"eval-{sid}-{task.id}-{i + 1}"[:128]
            row: dict[str, Any] = {"task": task.id, "family": task.family, "run": i + 1,
                                   "outcome": "error", "grade": None, "cost_usd": None}
            try:
                done = run_role(role, task.prompt, model=llm, adapter=adapter, client=sync,
                                space=space, run_id=rid, record=record_runs, trace_dir=trace_dir,
                                **build_kwargs)
            except KitError:
                raise
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            else:
                role_id = done.run.role_id
                row["cost_usd"] = done.cost_usd
                if done.run.status == "done":
                    row["grade"] = graders.grade(task, done.run.output, resolve)
                    row["outcome"] = "success" if row["grade"]["success"] else "failure"
                else:
                    row["outcome"] = done.run.status
                    row["blocked_by"] = list(done.run.gate.failed_checks) if done.run.gate else []
            rows.append(row)
            say(f"[{t_index * runs + i + 1}/{total}] {task.id} run {i + 1}: {row['outcome']}")
    cell = {"adapter": adapter, "model_family": family,
            **summarize(rows, len(chosen), runs), "skipped": len(skipped)}
    result = EvalRun(role_id=role_id, suite={"id": sid, "hash": suite.sha256, "tasks": len(chosen)},
                     cell=cell, rows=rows, skipped=[t.id for t in skipped],
                     store_fingerprint=store_fingerprint)
    if write_card and role_id:
        try:
            from vinc import __version__ as kit_version
            result.card = record_eval_card(
                sync, role_id, suite=result.suite, results=[cell],
                store_fingerprint=store_fingerprint, harness_version=f"vincs-kit-{kit_version}",
                space=space)
        except Exception as exc:
            result.card_error = f"{type(exc).__name__}: {str(exc)[:200]}"
    return result
