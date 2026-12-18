from __future__ import annotations

from typing import Any, Callable, Mapping

from agent_framework import AgentContext, AgentMiddleware, AgentResponse, Message
from vinc_client.host_gate import check_on_interrupt, gate_final_output, person_only_facts
from vinc_client.output_gate import GateResult, OutputGate, OutputGateStopped


class VincOutputGateMiddleware(AgentMiddleware):
    def __init__(self, gate: OutputGate, *,
                 evidence: Callable[[AgentContext], Mapping[str, Any]] | None = None,
                 on_interrupt: str = "deliver") -> None:
        self.gate = gate
        self.evidence = evidence
        self.on_interrupt = check_on_interrupt(on_interrupt)

    async def process(self, context: AgentContext, call_next: Any) -> None:
        if context.stream:
            raise OutputGateStopped(GateResult("block", ("streaming_output_not_gated",)))
        await call_next()
        result = context.result
        if result is None:
            raise OutputGateStopped(GateResult("block", ("missing_final_output",)))
        facts = dict(self.evidence(context)) if self.evidence else {}
        facts.update(person_only_facts(getattr(result, "value", None)))
        delivery = gate_final_output(self.gate, result.text, facts, on_interrupt=self.on_interrupt)
        if delivery.text != result.text:
            context.result = AgentResponse(
                messages=[*result.messages[:-1], Message("assistant", [delivery.text])],
                response_id=result.response_id, agent_id=result.agent_id,
                created_at=result.created_at, finish_reason=result.finish_reason,
                usage_details=result.usage_details, value=result.value,
                additional_properties=result.additional_properties)
        context.metadata["vinc_output_gate"] = delivery.result.as_dict()
