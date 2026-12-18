from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from crewai import TaskOutput

from vinc.sdk.host_gate import check_on_interrupt, gate_final_output, person_only_facts
from vinc.sdk.output_gate import OutputGate


def _requests(output: TaskOutput) -> Any:
    data: Any = None
    if output.pydantic is not None:
        data = output.pydantic.model_dump()
    elif output.json_dict is not None:
        data = output.json_dict
    elif isinstance(output.raw, str) and output.raw.lstrip().startswith("{"):
        try:
            data = json.loads(output.raw)
        except ValueError:
            data = None
    return person_only_facts(data).get("person_only_requests")


def create_output_guardrail(gate: OutputGate, *,
                            evidence: Callable[[TaskOutput], Mapping[str, Any]] | None = None,
                            on_interrupt: str = "deliver"
                            ) -> Callable[[TaskOutput], tuple[bool, Any]]:
    check_on_interrupt(on_interrupt)

    def guardrail(output):  # type: ignore[no-untyped-def]
        facts = dict(evidence(output)) if evidence else {}
        requests = _requests(output)
        if requests is not None:
            facts["person_only_requests"] = requests
        mode = "stop" if requests is not None else on_interrupt
        delivery = gate_final_output(gate, output.raw, facts, on_interrupt=mode)
        return True, (delivery.text if delivery.text != output.raw else output)

    return guardrail
