from __future__ import annotations

import ast
from pathlib import Path

from vinc_mcp import roles, roles_contract, roles_mcp, roles_render

ROOT = Path(__file__).resolve().parents[2]


def _defined(module) -> list[str]:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    out = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out.append(node.name)
        elif isinstance(node, ast.Assign):
            out += [t.id for t in node.targets if isinstance(t, ast.Name)]
    return out


def test_every_name_the_three_modules_define_is_the_same_object_on_roles():
    for module in (roles_render, roles_contract, roles_mcp):
        names = _defined(module)
        assert names, module.__name__
        for name in names:
            assert getattr(roles, name) is getattr(module, name), (module.__name__, name)


def test_the_pinned_private_names_stay_on_roles():
    for name in ("_mcp_entries", "_focus_block", "_Fixed", "_gate_bullets", "_bullets", "_owner_of",
                 "serialize_result"):
        assert hasattr(roles, name), name


def _imports(module) -> set[str]:
    siblings = {"roles", "roles_render", "roles_contract", "roles_mcp", "encoding"}
    found: set[str] = set()
    for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            found |= ({node.module} if node.module else {alias.name for alias in node.names}) & siblings
        elif isinstance(node, ast.Import):
            found |= {alias.name.removeprefix("vinc_mcp.") for alias in node.names} & siblings
    return found


def test_the_three_modules_import_in_one_direction_with_no_cycle_even_inside_functions():
    graph = {module.__name__.rsplit(".", 1)[1]: _imports(module) for module in (roles_render, roles_contract, roles_mcp)}
    assert graph["roles_render"] == set()
    assert graph["roles_contract"] <= {"encoding", "roles_render"}
    assert graph["roles_mcp"] <= {"encoding", "roles_render", "roles_contract"}

    def reaches(start: str, seen: frozenset = frozenset()) -> set[str]:
        out: set[str] = set()
        for nxt in graph.get(start, ()):
            if nxt not in seen:
                out |= {nxt} | reaches(nxt, seen | {start})
        return out
    assert not any(name in reaches(name) for name in graph)
