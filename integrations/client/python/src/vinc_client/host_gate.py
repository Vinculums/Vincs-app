from __future__ import annotations

from typing import Any, Mapping

from .output_gate import Delivery, OutputGate

ON_INTERRUPT = ("deliver", "stop")


def check_on_interrupt(on_interrupt: str) -> str:
    if on_interrupt not in ON_INTERRUPT:
        raise ValueError("on_interrupt is 'deliver' or 'stop'")
    return on_interrupt


def person_only_facts(value: Any) -> dict[str, Any]:
    data = value.model_dump() if hasattr(value, "model_dump") else value
    if isinstance(data, Mapping) and "person_only_requests" in data:
        return {"person_only_requests": data["person_only_requests"]}
    return {}


def gate_final_output(gate: OutputGate, text: str, facts: Mapping[str, Any], *,
                      on_interrupt: str) -> Delivery:
    if check_on_interrupt(on_interrupt) == "stop":
        return Delivery(text, gate.require_pass(text, **facts))
    return gate.deliver(text, **facts)
