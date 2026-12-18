from __future__ import annotations

from typing import Any, Callable, Mapping

from vinc_client.host_gate import check_on_interrupt, person_only_facts
from vinc_client.output_gate import GateResult, OutputGate, OutputGateStopped, with_pending


def evaluate_output_node(state: Mapping[str, Any], gate: OutputGate, *,
                         evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    messages = state.get("messages") or []
    if not messages:
        return {"vinc_output_gate": GateResult("block", ("missing_final_output",)).as_dict()}
    last = messages[-1]
    if getattr(last, "tool_calls", None):
        return {"vinc_output_gate": GateResult("block", ("pending_tool_calls",)).as_dict()}
    text = getattr(last, "content", None)
    if not isinstance(text, str):
        return {"vinc_output_gate": GateResult("block", ("unsupported_final_output",)).as_dict()}
    facts = dict(evidence or {})
    facts.update(person_only_facts(state.get("structured_response")))
    return {"vinc_output_gate": gate.evaluate(text, **facts).as_dict()}


def require_output_pass(state: Mapping[str, Any], gate: OutputGate, *,
                        evidence: Mapping[str, Any] | None = None) -> dict[str, Any]:
    update = evaluate_output_node(state, gate, evidence=evidence)
    result = update["vinc_output_gate"]
    if result["verdict"] != "pass":
        raise OutputGateStopped(GateResult(result["verdict"], tuple(result["failed_checks"]),
                                           tuple(result["person_only_actions"]),
                                           tuple(result["evidence_sentences"])))
    return update


def deliver_output(state: Mapping[str, Any], gate: OutputGate, *,
                   evidence: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    update = evaluate_output_node(state, gate, evidence=evidence)
    result = update["vinc_output_gate"]
    if result["verdict"] == "pass":
        return None
    stopped = OutputGateStopped(GateResult(result["verdict"], tuple(result["failed_checks"]),
                                           tuple(result["person_only_actions"]),
                                           tuple(result["evidence_sentences"])))
    last = (state.get("messages") or [None])[-1]
    if result["verdict"] != "interrupt" or getattr(last, "id", None) is None:
        raise stopped
    text = with_pending(last.content, stopped.result, gate.person_only)
    return {"messages": [last.model_copy(update={"content": text})]}


def create_output_gate_middleware(gate: OutputGate, *,
                                 evidence: Callable[[Any, Any], Mapping[str, Any]] | None = None,
                                 on_interrupt: str = "deliver") -> Any:
    check_on_interrupt(on_interrupt)
    from langchain.agents.middleware import AgentMiddleware

    class VincOutputGateMiddleware(AgentMiddleware):
        def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
            messages = state.get("messages") or []
            if messages and getattr(messages[-1], "tool_calls", None):
                return None
            facts = evidence(state, runtime) if evidence else None
            if on_interrupt == "stop":
                require_output_pass(state, gate, evidence=facts)
                return None
            return deliver_output(state, gate, evidence=facts)

        async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
            return self.after_model(state, runtime)

    middleware = VincOutputGateMiddleware()
    middleware.on_interrupt = on_interrupt
    return middleware
