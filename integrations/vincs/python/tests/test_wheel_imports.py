import ast
import re
from pathlib import Path

import pytest

CLIENT = "vinc_client"
CODE_IN_STRING = re.compile(r"(?:\A|[;\n])[ \t]*(?:from[ \t]+vinc_client\b|import[ \t]+vinc_client\b)")
DYNAMIC = {"import_module", "__import__"}


def _named(value):
    return value == CLIENT or value.startswith(CLIENT + ".")


def client_imports(source):
    tree = ast.parse(source)
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                  and n.body and isinstance(n.body[0], ast.Expr)
                  and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str)}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and _named(node.module):
            found.append((node.lineno, "from-import"))
        elif isinstance(node, ast.Import) and any(_named(alias.name) for alias in node.names):
            found.append((node.lineno, "import"))
        elif isinstance(node, ast.Call):
            callee = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            args = node.args[:1] + [k.value for k in node.keywords if k.arg == "name"]
            if callee in DYNAMIC and any(
                    isinstance(a, ast.Constant) and isinstance(a.value, str) and _named(a.value)
                    or isinstance(a, ast.JoinedStr) and CLIENT in ast.unparse(a) for a in args):
                found.append((node.lineno, "dynamic import"))
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str)
              and id(node) not in docstrings and CODE_IN_STRING.search(node.value)):
            found.append((node.lineno, "import in a string"))
    return sorted(found)


@pytest.mark.parametrize("source, shapes", [
    ("from vinc_client import A\n", ["from-import"]),
    ("def f():\n    try:\n        from vinc_client.run import x\n    except ImportError:\n        pass\n",
     ["from-import"]),
    ("import vinc_client\nimport os, vinc_client.run as run\n", ["import", "import"]),
    ("import importlib\nimportlib.import_module('vinc_client.run')\n__import__('vinc_client')\n",
     ["dynamic import", "dynamic import"]),
    ("import subprocess\nsubprocess.run(['python', '-c', 'import vinc_client'])\n", ["import in a string"]),
    ('"""from vinc_client import A"""\n# import vinc_client\nlog = "vinc_client is not installed"\n', []),
])
def test_the_scan_sees_every_form(source, shapes):
    assert [shape for _, shape in client_imports(source)] == shapes


def _wheel_modules():
    import vinc
    root = Path(vinc.__file__).resolve().parent
    return root, sorted(root.rglob("*.py"))


def test_no_module_in_the_wheel_imports_vinc_client():
    root, modules = _wheel_modules()
    names = {path.relative_to(root).as_posix() for path in modules}
    assert {"sdk/client.py", "_runtime/api/cli_gate.py", "integrations/langgraph/middleware.py"} <= names
    left = []
    for path in modules:
        source = path.read_text(encoding="utf-8")
        if CLIENT in source:
            left += [f"{path.relative_to(root).as_posix()}:{row} {shape}" for row, shape in client_imports(source)]
    assert not left, "the wheel still imports vinc_client: " + ", ".join(left)
