# -*- coding: utf-8 -*-
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import graph_edit  # noqa: E402
from api import query  # noqa: E402
from api import query_base  # noqa: E402

_SOURCE = ROOT / "api" / "graph_edit.py"
_SCHEMA_TABLES = ("SYNC_EDGE_RELS", "WIKI_EDGE_RELS", "_CC_RELS", "_FRAGMENT_EDGE_TO_REL",
                  "_OWNER_SCOPED_LABELS", "_SEED_TABLES")


def _tree() -> ast.Module:
    return ast.parse(_SOURCE.read_text(encoding="utf-8"))


def _defined() -> list[str]:
    out = []
    for stmt in _tree().body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(stmt.name)
        elif isinstance(stmt, ast.Assign):
            out.extend(n.id for t in stmt.targets for n in ast.walk(t) if isinstance(n, ast.Name))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            out.append(stmt.target.id)
    return out


def test_every_graph_edit_name_is_reexported_as_the_same_object():
    names = _defined()
    assert "delete_node" in names and "_NODE_PK" in names and "owner_stats" in names, names
    missing = [n for n in names if not hasattr(query, n)]
    other = [n for n in names if hasattr(query, n) and getattr(query, n) is not getattr(graph_edit, n)]
    assert not missing, f"api.query 가 다시 내보내지 않는 graph_edit 이름: {missing}"
    assert not other, f"api.query 의 같은 이름이 graph_edit 과 다른 객체다: {other}"


def test_graph_edit_does_not_import_api_query():
    found = []
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name == "api.query"]
        elif isinstance(node, ast.ImportFrom):
            mod = "." * node.level + (node.module or "")
            names = {a.name for a in node.names}
            if mod in ("api.query", ".query") or (mod in ("api", ".") and "query" in names):
                found.append(mod)
    assert not found, f"graph_edit 이 api.query 를 import 한다: {found}"


def test_schema_tables_are_the_query_base_objects():
    for name in _SCHEMA_TABLES:
        assert getattr(graph_edit, name) is getattr(query_base, name), name
        assert getattr(query, name) is getattr(query_base, name), name
