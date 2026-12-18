from __future__ import annotations

import ast
import io
import re
import tempfile
import tokenize
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_CLIENT = "vinc_client"
_SDK = "vinc.sdk"
_DYNAMIC_IMPORTERS = {"import_module", "__import__"}
_CODE_IN_STRING = re.compile(r"(?:\A|[;\n])[ \t]*(?:from[ \t]+vinc_client\b|import[ \t]+vinc_client\b)")
_NAME_LITERAL = re.compile(r"""[rRuU]?(["'])vinc_client(?:\.\w+)*\1""")
_LAYOUT_TOKENS = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT}


def _is_client(name: str) -> bool:
    return name == _CLIENT or name.startswith(_CLIENT + ".")


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                ids.add(id(first.value))
    return ids


def _char_col(lines: list[str], row: int, byte_col: int) -> int:
    return len(lines[row - 1].encode("utf-8")[:byte_col].decode("utf-8"))


def _scan(text: str, label: str):
    try:
        tree = ast.parse(text)
        tokens = [t for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type not in _LAYOUT_TOKENS]
    except (SyntaxError, tokenize.TokenError) as exc:
        raise RuntimeError(f"{label}: cannot parse a file that names {_CLIENT}: {exc}") from exc
    lines = io.StringIO(text).readlines()
    docstrings = _docstring_ids(tree)
    edits: list[tuple[int, int, int, str]] = []
    problems: list[tuple[int, str]] = []

    def tokens_in(node):
        start = (node.lineno, _char_col(lines, node.lineno, node.col_offset))
        end = (node.end_lineno, _char_col(lines, node.end_lineno, node.end_col_offset))
        return [(i, t) for i, t in enumerate(tokens) if start <= t.start and t.end <= end]

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and _is_client(node.module):
            head = next((t for _, t in tokens_in(node) if t.type == tokenize.NAME and t.string == _CLIENT), None)
            if head is None:
                problems.append((node.lineno, "the module name of this import cannot be located"))
            else:
                edits.append((head.start[0], head.start[1], head.end[1], _SDK))
        elif isinstance(node, ast.Import) and any(_is_client(a.name) for a in node.names):
            if any(_is_client(a.name) and a.asname is None for a in node.names):
                problems.append((node.lineno, "an import of vinc_client without `as` binds that name, "
                                              "so it cannot be pointed at vinc.sdk"))
                continue
            for i, t in tokens_in(node):
                if t.type == tokenize.NAME and t.string == _CLIENT and tokens[i - 1].string in {"import", ","}:
                    edits.append((t.start[0], t.start[1], t.end[1], _SDK))
        elif isinstance(node, ast.Call):
            func = node.func
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if called not in _DYNAMIC_IMPORTERS:
                continue
            for arg in node.args[:1] + [k.value for k in node.keywords if k.arg == "name"]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and _is_client(arg.value):
                    first = _char_col(lines, arg.lineno, arg.col_offset)
                    last = _char_col(lines, arg.end_lineno, arg.end_col_offset)
                    literal = lines[arg.lineno - 1][first:last] if arg.lineno == arg.end_lineno else ""
                    if _NAME_LITERAL.fullmatch(literal) is None:
                        problems.append((arg.lineno, f"{called}() names vinc_client in a form that cannot be rewritten"))
                        continue
                    at = first + literal.index(_CLIENT)
                    edits.append((arg.lineno, at, at + len(_CLIENT), _SDK))
                elif isinstance(arg, ast.JoinedStr) and any(
                        isinstance(v, ast.Constant) and _CLIENT in str(v.value) for v in arg.values):
                    problems.append((arg.lineno, f"{called}() builds a vinc_client name at run time"))
        elif (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
              and _CODE_IN_STRING.search(node.value)):
            problems.append((node.lineno, "a string holds code that imports vinc_client; "
                                          "it cannot be rewritten, so build it from vinc.sdk"))
    return edits, problems


def leftover_client_imports(text: str, label: str = "<source>") -> list[tuple[int, str]]:
    if _CLIENT not in text:
        return []
    edits, problems = _scan(text, label)
    return sorted([(row, f"imports {_CLIENT}") for row, *_ in edits] + problems)


def rewrite_client_imports(text: str, label: str) -> str:
    if _CLIENT not in text:
        return text
    edits, problems = _scan(text, label)
    if problems:
        raise RuntimeError("; ".join(f"{label}:{row}: {why}" for row, why in sorted(problems)))
    lines = io.StringIO(text).readlines()
    for row, start, end, new in sorted(edits, reverse=True):
        lines[row - 1] = lines[row - 1][:start] + new + lines[row - 1][end:]
    result = "".join(lines)
    left = leftover_client_imports(result, label)
    if left:
        raise RuntimeError("; ".join(f"{label}:{row}: {why} after the rewrite" for row, why in left))
    return result


class CustomBuildHook(BuildHookInterface):
    def initialize(self, version, build_data):
        root = Path(self.root)
        if (root / "src/vinc/sdk/client.py").is_file():
            for path in sorted((root / "src/vinc").rglob("*.py")):
                name = path.relative_to(root).as_posix()
                left = leftover_client_imports(path.read_text(encoding="utf-8"), name)
                if left:
                    raise RuntimeError("; ".join(f"{name}:{row}: {why}" for row, why in left))
            return
        repo = root.parents[2]
        sources = {
            "sdk": repo / "integrations/client/python/src/vinc_client",
            "integrations/langgraph": repo / "integrations/langgraph/python/src/vinc_langgraph",
            "integrations/agent_framework": repo / "integrations/agent-framework/python/src/vinc_agent_framework",
            **{f"_runtime/{name}": repo / name
               for name in ("api", "store", "engines", "vinc_mcp", "vinc_rag")},
        }
        self._stage = tempfile.TemporaryDirectory(prefix="vincs-build-")
        stage = Path(self._stage.name)
        prefix = "src/vinc" if self.target_name == "sdist" else "vinc"
        for destination, source in sources.items():
            if not source.is_dir():
                raise RuntimeError(f"canonical package source missing: {source}")
            for path in sorted(source.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json"} and path.name != "py.typed":
                    continue
                relative = Path(destination) / path.relative_to(source)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if path.suffix == ".py":
                    text = path.read_bytes().decode("utf-8")
                    target.write_bytes(rewrite_client_imports(text, relative.as_posix()).encode("utf-8"))
                else:
                    target.write_bytes(path.read_bytes())
                build_data["force_include"][str(target)] = f"{prefix}/{relative.as_posix()}"

    def finalize(self, version, build_data, artifact_path):
        if hasattr(self, "_stage"):
            self._stage.cleanup()
