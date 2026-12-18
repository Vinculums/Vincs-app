from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .errors import VincError, VincInvalidArgument
from .output_gate import GateResult, OutputGate, sources_line
from .role_policy import RolePolicy
from .tool_policy import RoleToolPolicy

ROLE_PREFIX = "concept:agent-"
OUTCOME_BY_VERDICT = {"pass": "success", "block": "blocked", "interrupt": "waiting"}
_ERROR_CAP = 200


def role_address(address: str) -> str:
    text = str(address or "").strip()
    if not text or any(ch.isspace() for ch in text):
        raise VincInvalidArgument("invalid_argument", "Name the role to run.")
    if text.startswith("concept:"):
        text = text[len("concept:"):]
    if not text.startswith("agent-"):
        text = "agent-" + text
    return "concept:" + text


@dataclass(frozen=True)
class AgentPlan:

    role_id: str
    title: str
    pin: str
    rev: int | None
    contract: Mapping[str, Any]
    policy: RoleToolPolicy
    gate: OutputGate
    person_only: tuple[str, ...]
    hands_to: tuple[str, ...]
    receives_from: tuple[str, ...]
    budget: Mapping[str, float]

    @property
    def props(self) -> Mapping[str, Any]:
        return self.contract.get("props") or {}

    @property
    def may_write(self) -> bool:
        return may_write(self.contract)


def may_write(contract: Mapping[str, Any]) -> bool:
    props = contract.get("props") if isinstance(contract, Mapping) else None
    if not isinstance(props, Mapping) or not props.get("writes_graph"):
        return False
    run = RolePolicy.from_contract(contract)
    verdict = run.capability("vinc.write")
    return verdict != "deny" and not (run.capabilities.get("allow") and verdict != "allow")


def _others(edges: Any, side: str) -> tuple[str, ...]:
    seen: list[str] = []
    for edge in edges or ():
        other = edge.get(side) if isinstance(edge, Mapping) else None
        if isinstance(other, str) and other and other not in seen:
            seen.append(other)
    return tuple(seen)


def _plan(contract: Mapping[str, Any], capability_map: Mapping[str, str] | None,
          self_authored: bool) -> AgentPlan:
    props = contract.get("props")
    if not contract.get("id") or not isinstance(props, Mapping):
        raise VincInvalidArgument("invalid_role_contract", "The role has no readable contract.")
    policy = RoleToolPolicy.from_contract(contract, capability_map)
    run = RolePolicy.from_contract(contract)
    budget = {key: run.limit(key) for key in ("tool_calls", "model_calls", "tokens", "cost_usd",
                                              "wall_seconds") if run.limit(key) is not None}
    person = props.get("person_only")
    actions = tuple(p["action"] for p in person
                    if isinstance(p, Mapping) and isinstance(p.get("action"), str)) \
        if isinstance(person, list) else ()
    links = contract.get("works_with") or {}
    return AgentPlan(
        role_id=str(contract["id"]), title=str(contract.get("title") or ""),
        pin=str(contract.get("hash") or ""), rev=contract.get("rev"), contract=contract,
        policy=policy, gate=OutputGate(props, self_authored=self_authored),
        person_only=actions, hands_to=_others(links.get("hands_to"), "to"),
        receives_from=_others(links.get("receives_from"), "from"), budget=budget)


def plan_agent(client: Any, address: str, *, space: str | None = None,
               capability_map: Mapping[str, str] | None = None,
               self_authored: bool = False) -> AgentPlan:
    return _plan(client.role(role_address(address), space=space), capability_map, self_authored)


async def aplan_agent(client: Any, address: str, *, space: str | None = None,
                      capability_map: Mapping[str, str] | None = None,
                      self_authored: bool = False) -> AgentPlan:
    return _plan(await client.role(role_address(address), space=space), capability_map,
                 self_authored)


@dataclass
class AgentRun:

    run_id: str
    role_id: str
    outcome: str
    output: str | None
    gate: GateResult | None
    record: dict[str, Any] | None = None
    record_error: str | None = None
    cited_ids: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return {"success": "done", "blocked": "blocked", "waiting": "waiting"}.get(
            self.outcome, self.outcome)


def run_result(plan: AgentPlan, run_id: str, output: str | None,
               gate: GateResult | None) -> AgentRun:
    verdict = gate.verdict if gate is not None else "pass"
    cited = tuple(sources_line(output) or ()) if output else ()
    return AgentRun(run_id, plan.role_id, OUTCOME_BY_VERDICT.get(verdict, "blocked"), output,
                    gate, cited_ids=cited)


def _record_fields(result: AgentRun, host: str,
                   extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    fields: dict[str, Any] = {"host": host}
    if result.gate is not None:
        fields["gate_results"] = {"verdict": result.gate.verdict,
                                  "failed_checks": ",".join(result.gate.failed_checks)}
    if result.cited_ids:
        fields["cited_ids"] = list(result.cited_ids)
    for key, value in (extra or {}).items():
        fields.setdefault(key, value)
    return fields


def finish_run(client: Any, result: AgentRun, *, host: str, space: str | None = None,
               extra: Mapping[str, Any] | None = None) -> AgentRun:
    try:
        result.record = client.record_run(result.run_id, role=result.role_id,
                                          outcome=result.outcome, space=space,
                                          **_record_fields(result, host, extra))
    except VincError as exc:
        result.record_error = f"{exc.code}: {str(exc)[:_ERROR_CAP]}"
    return result


async def afinish_run(client: Any, result: AgentRun, *, host: str, space: str | None = None,
                      extra: Mapping[str, Any] | None = None) -> AgentRun:
    try:
        result.record = await client.record_run(result.run_id, role=result.role_id,
                                                outcome=result.outcome, space=space,
                                                **_record_fields(result, host, extra))
    except VincError as exc:
        result.record_error = f"{exc.code}: {str(exc)[:_ERROR_CAP]}"
    return result


def failed_run(plan: AgentPlan, run_id: str) -> AgentRun:
    return AgentRun(run_id, plan.role_id, "error", None, None)
