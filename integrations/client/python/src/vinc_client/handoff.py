from __future__ import annotations

from typing import Any, Iterable

from .output_gate import OutputGate, ToolProof
from .package import DEFAULT_PACKAGE_MAX_CHARS, format_package, package_space, validate_package


def check_package_handoff(node: dict[str, Any], *, space: str, gate: OutputGate,
                          readable_ids: Iterable[str], repositories: Iterable[str],
                          evidence_nodes: dict[str, dict[str, Any]] | None = None,
                          proofs: Iterable[ToolProof] = (),
                          max_chars: int = DEFAULT_PACKAGE_MAX_CHARS) -> str:
    validate_package(node)
    selected = package_space(space)
    available = tuple(readable_ids)
    props = node["props"]
    manifest = {"producer": props["produced_by"], "run": props["run_id"],
                "claims": [{"what": claim["claim"], "evidence_ids": list(claim["evidence_ids"])}
                           for claim in props["claims"]]}
    answer = "\n".join([props["conclusion"], *[claim["claim"] for claim in props["claims"]]])
    gate.require_pass(answer, phase="handoff", manifest=manifest,
                      resolved_sources=available, proofs=proofs, repositories=repositories)
    return format_package(node, space=selected, readable_ids=available,
                          evidence_nodes=evidence_nodes, max_chars=max_chars)
