from __future__ import annotations

from typing import Any, Callable, Mapping

from langgraph.types import interrupt
from vinc_client.approval import ApprovalRequest, prepare_person_only, resolve_person_only
from vinc_client.output_gate import OutputGate


def create_person_only_node(gate: OutputGate, *, role_id: str, run_id: str,
                           evidence: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None):
    def approve(state: Mapping[str, Any]) -> dict[str, Any]:
        checked = prepare_person_only(state.get("role_output"), gate, role_id=role_id,
                                      run_id=run_id, evidence=evidence(state) if evidence else None)
        if isinstance(checked, ApprovalRequest):
            decision = interrupt(checked.model_dump())
            checked = resolve_person_only(checked, decision)
        return {"vinc_approval": checked.as_dict()}
    return approve
