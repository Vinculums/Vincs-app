# -*- coding: utf-8 -*-
from __future__ import annotations

import ast
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "vinc_mcp"

OPENER_NAMES = {"urlopen", "build_opener", "OpenerDirector", "urlretrieve", "install_opener"}

ALLOWED = {
    "bridge.py": ({"urlopen"},
                  "사이드카로만 간다: 주소는 운영자가 VINC_SIDECAR_BASE 로 정하고 기본은 루프백이다"),
    "hubhttp.py": ({"build_opener"},
                   "리다이렉트 처리기를 갈아 끼운 opener 하나를 짓는 자리다"),
}


def _dotted(expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        inner = _dotted(expr.value)
        return f"{inner}.{expr.attr}" if inner else ""
    return ""


def _references(path: Path, module: str, names: set[str]) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    parent, _, leaf = module.rpartition(".")
    module_aliases = {module}
    name_aliases: dict[str, str] = {}
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == module and a.asname:
                    module_aliases.add(a.asname)
        elif isinstance(node, ast.ImportFrom) and node.module == module:
            for a in node.names:
                if a.name == "*":
                    name_aliases.update({n: n for n in names})
                    found.append((node.lineno, "*"))
                elif a.name in names:
                    name_aliases[a.asname or a.name] = a.name
                    found.append((node.lineno, a.name))
        elif isinstance(node, ast.ImportFrom) and parent and node.module == parent:
            for a in node.names:
                if a.name == leaf:
                    module_aliases.add(a.asname or leaf)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in names \
                and _dotted(node.value) in module_aliases:
            found.append((node.lineno, node.attr))
        elif isinstance(node, ast.Name) and node.id in name_aliases:
            found.append((node.lineno, name_aliases[node.id]))
    return sorted(set(found))


def _opener_refs(path: Path) -> list[tuple[int, str]]:
    return _references(path, "urllib.request", OPENER_NAMES)


def _raw_connections(path: Path) -> list[tuple[int, str]]:
    return (_references(path, "http.client", {"HTTPConnection", "HTTPSConnection"})
            + _references(path, "socket", {"create_connection"}))


def test_no_default_opener_outside_the_allow_list():
    offenders = []
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        allowed = ALLOWED.get(rel, (set(), ""))[0]
        offenders += [f"vinc_mcp/{rel}:{n} {name}" for n, name in _opener_refs(path)
                      if name not in allowed]
    assert offenders == [], ("이 자리는 리다이렉트를 따르는 opener 로 이어진다. hubhttp.urlopen·"
                             "hubhttp.request 를 쓰거나 허용 목록에 한 줄 이유와 함께 올린다:\n"
                             + "\n".join(offenders))


def test_the_allow_list_has_no_stale_entries():
    for rel, (names, _) in ALLOWED.items():
        used = {name for _, name in _opener_refs(PKG / rel)}
        assert names <= used, f"vinc_mcp/{rel} 은 더는 {sorted(names - used)} 를 쓰지 않는다"


def test_raw_connections_are_counted_and_shown():
    seen = []
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        seen += [f"vinc_mcp/{rel}:{n} {name}" for n, name in _raw_connections(path)]
    if seen:
        warnings.warn("raw connections under vinc_mcp/ (counted, not failing):\n  "
                      + "\n  ".join(seen), UserWarning, stacklevel=1)


def test_the_scanner_sees_each_spelling(tmp_path):
    src = tmp_path / "m.py"
    src.write_text(
        "import urllib.request\n"
        "import urllib.request as ur\n"
        "from urllib.request import urlopen\n"
        "from urllib.request import urlopen as uo\n"
        "from urllib import request\n"
        "urllib.request.urlopen('x')\n"
        "ur.urlopen('x')\n"
        "urlopen('x')\n"
        "uo('x')\n"
        "request.urlopen('x')\n"
        "hubhttp.urlopen('x')\n"
        "u = urllib.request.urlopen\n"
        "list(map(urlopen, ['x']))\n"
        "urllib.request.build_opener().open('x')\n"
        "urllib.request.OpenerDirector().open('x')\n"
        "request.urlretrieve('x', 'f')\n"
        "ur.install_opener(None)\n"
        "getattr(urllib.request, 'urlopen')('x')\n",
        encoding="utf-8")
    assert [n for n, _ in _opener_refs(src)] == [3, 4, 6, 7, 8, 9, 10, 12, 13, 14, 15, 16, 17]


def test_the_scanner_follows_a_star_import(tmp_path):
    src = tmp_path / "m.py"
    src.write_text("from urllib.request import *\nbuild_opener()\n", encoding="utf-8")
    assert _opener_refs(src) == [(1, "*"), (2, "build_opener")]


def test_the_counter_sees_raw_connections(tmp_path):
    src = tmp_path / "m.py"
    src.write_text("import http.client\nimport socket\nfrom http.client import HTTPConnection\n"
                   "http.client.HTTPSConnection('h')\nsocket.create_connection(('h', 1))\n"
                   "HTTPConnection('h')\n", encoding="utf-8")
    assert [n for n, _ in _raw_connections(src)] == [3, 4, 6, 5]
