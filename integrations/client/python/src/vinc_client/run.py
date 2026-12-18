from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Iterable, Mapping

from .episode import build_episode_fragment, check_about

ROLE_PREFIX = "concept:agent-"
OUTCOMES = ("success", "failure", "blocked", "waiting", "abandoned", "error")
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_COUNTS = ("steps", "tool_calls", "tokens_in", "tokens_out")


def run_episode_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValueError("run_id must be 1 to 128 letters, digits, '.', '_', ':' or '-'")
    slug = re.sub(r"[^a-z0-9]+", "-", run_id.lower()).strip("-")[:48].strip("-") or "run"
    return f"episode:run-{slug}-{hashlib.sha256(run_id.encode('utf-8')).hexdigest()[:8]}"


def trace_ref(path: str | os.PathLike[str], *, uri: str | None = None) -> dict[str, Any]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    ref: dict[str, Any] = {"sha256": digest.hexdigest(), "bytes": size,
                           "name": os.path.basename(os.fspath(path))}
    if uri:
        ref["uri"] = str(uri)
    return ref


def _check_trace(trace: Mapping[str, Any]) -> dict[str, Any]:
    ref = dict(trace)
    if not isinstance(ref.get("sha256"), str) or not _SHA256.fullmatch(ref["sha256"]):
        raise ValueError("trace needs a lowercase sha256 hex digest; build it with trace_ref()")
    if not isinstance(ref.get("bytes"), int) or isinstance(ref["bytes"], bool) or ref["bytes"] < 0:
        raise ValueError("trace needs a non-negative byte count")
    return ref


def build_run_fragment(run_id: str, *, role: str, outcome: str, title: str | None = None,
                       summary: str = "", task_ref: str | None = None, host: str | None = None,
                       model_family: str | None = None, steps: int | None = None,
                       tool_calls: int | None = None, tokens_in: int | None = None,
                       tokens_out: int | None = None, cost_usd: float | None = None,
                       gate_results: Mapping[str, str] | None = None,
                       cited_ids: Iterable[str] = (),
                       shims_fired: Mapping[str, int] | None = None,
                       trace: Mapping[str, Any] | None = None, about: Iterable[str] = (),
                       date: str | None = None, domain: str | None = None,
                       tags: Iterable[str] | None = None) -> dict[str, Any]:
    if not isinstance(role, str) or not role.startswith(ROLE_PREFIX):
        raise ValueError(f"role must be a role id starting with {ROLE_PREFIX!r}")
    if outcome not in OUTCOMES:
        raise ValueError("outcome must be one of: " + ", ".join(OUTCOMES))
    props: dict[str, Any] = {"run_id": run_id, "role": role, "outcome": outcome}
    for key, value in (("task_ref", task_ref), ("host", host), ("model_family", model_family)):
        if value is not None:
            props[key] = str(value)
    counts = {"steps": steps, "tool_calls": tool_calls, "tokens_in": tokens_in,
              "tokens_out": tokens_out}
    for key in _COUNTS:
        value = counts[key]
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{key} must be a non-negative integer")
        props[key] = value
    if cost_usd is not None:
        if isinstance(cost_usd, bool) or not isinstance(cost_usd, (int, float)) or cost_usd < 0:
            raise ValueError("cost_usd must be a non-negative number")
        props["cost_usd"] = float(cost_usd)
    if gate_results is not None:
        props["gate_results"] = {str(k): str(v) for k, v in gate_results.items()}
    cited = [str(c).strip() for c in cited_ids if str(c).strip()]
    bad = [c for c in cited if ":" not in c]
    if bad:
        raise ValueError("cited_ids must be graph ids with a type prefix: " + ", ".join(bad))
    if cited:
        props["cited_ids"] = list(dict.fromkeys(cited))
    if shims_fired is not None:
        fired: dict[str, int] = {}
        for key, value in shims_fired.items():
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError("shims_fired counts must be non-negative integers")
            fired[str(key)] = value
        props["shims_fired"] = fired
    if trace is not None:
        props["trace_ref"] = _check_trace(trace)
    targets = check_about([role, *about])
    fragment = build_episode_fragment(
        title or f"Run {run_id} of {role[len('concept:'):]}: {outcome}",
        summary=summary, about=targets, date=date, domain=domain,
        tags=["agent-run"] if tags is None else tags, episode_id=run_episode_id(run_id))
    fragment["nodes"][0]["props"] = props
    return fragment
