from __future__ import annotations

import ast
import importlib
from pathlib import Path

from store import hub_contract

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("api", "vinc_mcp")

MIRRORS = {
    "DECIDE_PATHS_MAX": [("api.decide_read", "DECIDE_PATHS_MAX"), ("api.query", "DECIDE_PATHS_MAX"),
                         ("vinc_mcp.tool_handlers", "DECIDE_PATHS_MAX"), ("vinc_mcp.tools", "DECIDE_PATHS_MAX")],
    "EVENT_KINDS": [("api.events", "KINDS"), ("vinc_mcp.events", "KINDS")],
    "EVENT_RESERVED": [("api.events", "RESERVED"), ("vinc_mcp.events", "RESERVED")],
    "ROLE_TOPICS": [("api.role_contract", "TOPICS"), ("vinc_mcp.roles_render", "TOPICS"),
                    ("vinc_mcp.roles", "TOPICS")],
    "ROLE_DOMAIN": [("api.role_contract", "DOMAIN"), ("vinc_mcp.roles_render", "DOMAIN"),
                    ("vinc_mcp.roles", "DOMAIN")],
    "ROLE_ID_PREFIX": [("api.role_contract", "ID_PREFIX"), ("vinc_mcp.roles_render", "ID_PREFIX"),
                       ("vinc_mcp.roles", "ID_PREFIX")],
    "ROLE_DEFAULTS_CONCEPT": [("api.role_contract", "DEFAULTS_CONCEPT")],
    "ROLE_HOST_PREFIX": [("api.role_contract", "HOST_PREFIX")],
    "ROLE_ROSTER_CONCEPT": [("api.role_contract", "ROSTER_CONCEPT"), ("vinc_mcp.roles_render", "ROSTER_CONCEPT"),
                            ("vinc_mcp.roles", "ROSTER_CONCEPT")],
    "ROLE_POLICY_KEYS": [("api.role_policy_contract", "KEYS"), ("vinc_mcp.roles_render", "POLICY_KEYS"),
                         ("vinc_mcp.roles", "POLICY_KEYS")],
    "PROCEDURE_STEP_CHARS": [("api.role_contract", "STEP_CHARS")],
    "SHELL_STEPS_BYTES": [("api.role_contract", "STEPS_BYTES")],
}


def _contract() -> dict[str, object]:
    return {n: getattr(hub_contract, n) for n in dir(hub_contract) if n.isupper()}


def _names_for(hub_name: str) -> set[str]:
    return {hub_name} | {local for _, local in MIRRORS.get(hub_name, ())}


def redefinitions(src: str) -> list[tuple[int, str, str]]:
    found = []
    contract = _contract()
    for stmt in ast.parse(src).body:
        if isinstance(stmt, ast.Assign):
            targets, value = stmt.targets, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            targets, value = [stmt.target], stmt.value
        else:
            continue
        try:
            literal = ast.literal_eval(value)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            continue
        names = [n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name)]
        for hub_name, hub_value in contract.items():
            if type(literal) is not type(hub_value) or literal != hub_value:
                continue
            distinctive = isinstance(hub_value, tuple) and len(hub_value) > 1
            if distinctive or any(n in _names_for(hub_name) for n in names):
                found.append((stmt.lineno, ",".join(names), hub_name))
    return found


def test_hub_contract_imports_nothing_from_api_or_vinc_mcp():
    tree = ast.parse((ROOT / "store" / "hub_contract.py").read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append("." * node.level + (node.module or ""))
    assert imported == ["__future__"], imported


def test_contract_holds_at_least_three_shared_constants():
    assert set(MIRRORS) == set(_contract())
    assert len(MIRRORS) >= 3


def test_every_mirror_name_is_the_contract_object():
    wrong = []
    for hub_name, places in MIRRORS.items():
        for module, local in places:
            if getattr(importlib.import_module(module), local) is not getattr(hub_contract, hub_name):
                wrong.append(f"{module}.{local}")
    assert not wrong, f"store.hub_contract 와 다른 객체: {wrong}"


def test_api_and_vinc_mcp_do_not_define_a_contract_constant_again():
    found = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            for line, names, hub_name in redefinitions(path.read_text(encoding="utf-8")):
                found.append(f"{path.relative_to(ROOT).as_posix()}:{line} {names} = store.hub_contract.{hub_name}")
    assert not found, "store.hub_contract 의 상수를 다시 정의했다: " + "; ".join(found)


def test_redefinition_scan_catches_a_copy_and_passes_a_rebinding():
    copy = ('KINDS = ("role.reading_changed", "run.citation_superseded", "role.lesson_added",\n'
            '         "run.waiting", "run.answered", "run.person_required", "run.blocked",\n'
            '         "decision.recorded")\n'
            "DECIDE_PATHS_MAX = 200\n"
            "RESERVED: tuple[str, ...] = ()\n"
            'X = ("output_kind", "act_policy", "budget", "capabilities", "tool_servers")\n')
    assert [h for _, _, h in redefinitions(copy)] == [
        "EVENT_KINDS", "DECIDE_PATHS_MAX", "EVENT_RESERVED", "ROLE_POLICY_KEYS"]
    rebinding = ("KINDS = hub_contract.EVENT_KINDS\nDECIDE_PATHS_MAX = hub_contract.DECIDE_PATHS_MAX\n"
                 "PAGE_LIMIT = 200\nEMPTY = ()\n")
    assert redefinitions(rebinding) == []
