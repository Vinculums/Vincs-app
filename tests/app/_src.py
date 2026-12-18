# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
SRC = APP / "src"


def _css_files() -> tuple[str, ...]:
    index = (SRC / "app.css").read_text(encoding="utf-8")
    return tuple(f"src/{m}" for m in re.findall(r'(?m)^@import "\./(css/[\w-]+\.css)";', index))


UNITS: dict[str, tuple[str, ...]] = {
    "view": ("src/surfaces/view.ts", "src/surfaces/view-host.ts", "src/surfaces/view-props-card.ts",
             "src/surfaces/view-ask.ts", "src/surfaces/view-rail.ts", "src/surfaces/view-cards.ts",
             "src/surfaces/view-edge.ts", "src/surfaces/view-reader.ts"),
    "view-compass": ("src/surfaces/view-compass.ts", "src/surfaces/view-compass-model.ts",
                     "src/surfaces/view-compass-gather.ts", "src/surfaces/view-compass-tree.ts",
                     "src/surfaces/view-compass-shapes.ts", "src/surfaces/view-compass-side.ts",
                     "src/surfaces/view-compass-whole-draw.ts"),
    "home": ("src/surfaces/home.ts",),
    "settings": ("src/surfaces/settings.ts",),
    "agents-board": ("src/surfaces/agents-board.ts",),
    "agent-map": ("src/surfaces/agent-map.ts",),
    "main": ("src/main.ts", "src/theme-apply.ts"),
    "api": ("src/api.ts", "src/api-types.ts", "src/api-config.ts", "src/api-transport.ts", "src/api-space.ts"),
    "copy": ("src/copy.ts",),
    "lnb": ("src/lnb.ts", "src/lnb-state.ts", "src/lnb-tree-view.ts", "src/view-switch.ts",
            "src/agent-roster.ts"),
    "lnb-tree": ("src/lnb-tree.ts",),
    "topbar": ("src/gnb-search.ts",),
    "gnb-search": ("src/gnb-search.ts",),
    "view-hooks": ("src/view-hooks.ts",),
    "gnb-fit": ("src/gnb-fit.ts",),
    "page-top": ("src/page-top.ts",),
    "components": ("src/components.ts",),
    "keys": ("src/keys.ts",),
    "live": ("src/live.ts",),
    "surface-binding": ("src/surface-binding.ts",),
    "view-compass-card": ("src/view-compass-card.ts",),
    "nav-state": ("src/nav-state.ts",),
    "page-title": ("src/page-title.ts",),
    "view-n3": ("src/view-n3.ts",),
    "theme": ("src/theme.ts",),
    "account-signals": ("src/account-signals.ts",),
    "account-connect": ("src/account-connect.ts",),
    "connect": ("src/connect.ts",),
    "firstrun": ("src/firstrun.ts",),
    "storage-mode": ("src/storage-mode.ts",),
    "signin-chip": ("src/signin-chip.ts",),
    "doc-editor": ("src/doc-editor.ts",),
    "doc-options": ("src/doc-options.ts",),
    "doc-delete": ("src/doc-delete.ts",),
    "sheets": ("src/sheets.ts",),
    "share-docs": ("src/share-docs.ts",),
    "tools": ("src/tools.ts",),
    "empty-invite": ("src/empty-invite.ts",),
    "vinc-loaders": ("src/vinc-loaders.js",),
    "view-prefs": ("src/view-prefs.ts",),
    "view-tint": ("src/view-tint.ts",),
    "topic-tint-table": ("src/topic-tint-table.ts",),
    "props-edit": ("src/props-edit.ts",),
    "node-basics": ("src/node-basics.ts",),
    "agent-editor": ("src/agent-editor.ts",),
    "agent-create": ("src/agent-create.ts",),
    "hosts": ("src/hosts.ts",),
    "app.css": ("src/app.css", *_css_files()),
    "vinc-loaders.css": ("src/vinc-loaders.css",),
    "index.html": ("index.html",),
    "vite.config": ("vite.config.ts",),
    "main.rs": ("src-tauri/src/main.rs",),
    "capabilities": ("src-tauri/capabilities/default.json",),
}

_HINT = "코드가 다른 파일로 옮겨 갔으면 tests/app/_src.py 의 UNITS 에서 그 이름에 새 파일을 더한다"


class Source(str):

    unit: str
    files: tuple[str, ...]

    def __new__(cls, text: str, unit: str, files: tuple[str, ...]) -> "Source":
        self = super().__new__(cls, text)
        self.unit, self.files = unit, files
        return self


def read(*units: str) -> Source:
    assert units, "읽을 이름이 없다"
    files: list[str] = []
    for unit in units:
        assert unit in UNITS, f"UNITS 에 없는 이름이다: {unit!r}. tests/app/_src.py 의 UNITS 에 그 파일을 적는다"
        files.extend(UNITS[unit])
    texts = []
    for rel in files:
        path = APP / rel
        assert path.is_file(), f"{'+'.join(units)} 의 파일이 없다: app/{rel}. {_HINT}"
        texts.append(path.read_text(encoding="utf-8"))
    return Source("\n".join(texts), "+".join(units), tuple(files))


def _where(src: str) -> str:
    if isinstance(src, Source):
        return f"이름 {src.unit!r}(app/{', app/'.join(src.files)})"
    return "주어진 조각"


def at(src: str, needle: str, start: int = 0) -> int:
    i = src.find(needle, start)
    assert i >= 0, f"{_where(src)} 에서 사라졌다: {needle!r}. {_HINT}"
    return i


def cut(src: str, start: str, end: str) -> str:
    a = at(src, start)
    b = src.find(end, a)
    assert b >= 0, f"{_where(src)} 에서 {start!r} 뒤의 끝 표지 {end!r} 가 없다"
    return src[a:b]


_REGEX_AFTER = set("(,=:[!&|?{};~+-*%<>^")
_REGEX_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "void", "yield", "await",
                "delete", "instanceof", "new", "throw"}


def _quoted(src: str, i: int) -> int:
    q, j, n = src[i], i + 1, len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
        elif c == q:
            return j + 1
        elif c == "\n":
            return j
        else:
            j += 1
    return n


def _template(src: str, i: int) -> int:
    j, n = i + 1, len(src)
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
        elif c == "`":
            return j + 1
        elif src.startswith("${", j):
            j = _match(src, j + 1, "{", "}") + 1
        else:
            j += 1
    return n


def _regex(src: str, i: int) -> int:
    j, n, cls = i + 1, len(src), False
    while j < n:
        c = src[j]
        if c == "\\":
            j += 2
            continue
        if c == "\n":
            return i + 1
        if c == "[":
            cls = True
        elif c == "]":
            cls = False
        elif c == "/" and not cls:
            j += 1
            while j < n and src[j].isalpha():
                j += 1
            return j
        j += 1
    return i + 1


def _regex_can_start(src: str, i: int, prev: str) -> bool:
    if not prev or prev in _REGEX_AFTER:
        return True
    if prev.isalnum() or prev in "_$":
        m = re.search(r"([A-Za-z_$][\w$]*)\s*$", src[max(0, i - 16):i])
        return bool(m and m.group(1) in _REGEX_WORDS)
    return False


def _code(src: str, i: int, css: bool = False):
    n, prev = len(src), ""
    while i < n:
        c = src[i]
        if c in "\"'":
            i, prev = _quoted(src, i), "a"
            continue
        if src.startswith("/*", i):
            k = src.find("*/", i + 2)
            i = n if k < 0 else k + 2
            continue
        if not css:
            if src.startswith("//", i):
                k = src.find("\n", i)
                i = n if k < 0 else k
                continue
            if c == "`":
                i, prev = _template(src, i), "a"
                continue
            if c == "/" and _regex_can_start(src, i, prev):
                k = _regex(src, i)
                if k > i + 1:
                    i, prev = k, "a"
                    continue
        yield i
        if not c.isspace():
            prev = c
        i += 1


def _match(src: str, i: int, open_: str, close: str, css: bool = False) -> int:
    depth = 0
    for j in _code(src, i, css):
        c = src[j]
        if c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return j
    raise AssertionError(f"{_where(src)} 의 {src[i:i + 60]!r} 에서 연 {open_!r} 가 닫히지 않는다")


def braced(src: str, head: str, *, inner: bool = False) -> str:
    a = at(src, head)
    for j in _code(src, a):
        if src[j] == "{":
            end = _match(src, j, "{", "}")
            return src[j + 1:end] if inner else src[a:end + 1]
    raise AssertionError(f"{_where(src)} 의 {head!r} 뒤에 여는 중괄호가 없다")


_DECLS = (
    r"(?<![\w$.])(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+{n}\s*(?:<[^>(]*>)?\s*\(",
    r"(?<![\w$.])(?:export\s+)?(?:const|let|var)\s+{n}\s*(?::[^=\n]+)?=\s*(?:async\s+)?(?:function\b[^(]*)?\(",
    r"(?<![\w$.])(?:export\s+)?(?:const|let|var)\s+{n}\s*(?::[^=\n]+)?=\s*(?:async\s+)?[A-Za-z_$][\w$]*\s*=>",
)


def _body_start(src: str, k: int, arrow: bool) -> tuple[str | None, int]:
    angle, prev = 0, ")"
    while True:
        for j in _code(src, k):
            c = src[j]
            if c.isspace():
                continue
            if src.startswith("=>", j):
                if arrow and angle == 0:
                    return "=>", j
                prev, k = ":", j + 2
                break
            if c in "([" or (c == "{" and (angle > 0 or prev in ":|&,<(")):
                close = {"(": ")", "[": "]", "{": "}"}[c]
                prev, k = close, _match(src, j, c, close) + 1
                break
            if c == "{":
                return "{", j
            if c == ";":
                return None, j
            if c == "<":
                angle += 1
            elif c == ">":
                angle -= 1
            prev = c
        else:
            return None, len(src)


def _decl_end(src: str, m: re.Match) -> int | None:
    k = m.end()
    if src[k - 1] == "(":
        arrow = not re.search(r"\bfunction\b", m.group(0))
        kind, j = _body_start(src, _match(src, k - 1, "(", ")") + 1, arrow)
        if kind is None:
            return None
        if kind == "{":
            return _match(src, j, "{", "}") + 1
        k = j + 2
    while k < len(src) and src[k].isspace():
        k += 1
    if src[k:k + 1] == "{":
        return _match(src, k, "{", "}") + 1
    depth = 0
    for j in _code(src, k):
        c = src[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return j
        elif c == ";" and depth == 0:
            return j + 1
    return len(src)


def func(src: str, name: str) -> str:
    hits = set()
    for pat in _DECLS:
        for m in re.finditer(pat.format(n=re.escape(name)), src):
            end = _decl_end(src, m)
            if end is not None:
                hits.add((m.start(), end))
    assert hits, f"{_where(src)} 에 {name} 의 선언이 없다. {_HINT}"
    assert len(hits) == 1, (
        f"{_where(src)} 에 {name} 의 선언이 {len(hits)} 개다"
        f"(줄 {sorted(src.count(chr(10), 0, a) + 1 for a, _ in hits)}). braced() 에 머리글을 주어 하나를 고른다")
    a, b = hits.pop()
    return src[a:b]


def css_rule(css: str, selector: str) -> str:
    m = re.search(r"(?m)^" + re.escape(selector) + r" \{[^}]*\}", css)
    assert m, f"{_where(css)} 에 {selector} 규칙이 없다. {_HINT}"
    return m.group(0)


def css_block(css: str, prelude: str) -> str:
    a = at(css, prelude)
    i = css.find("{", a)
    assert i >= 0, f"{_where(css)} 의 {prelude!r} 뒤에 여는 중괄호가 없다"
    return css[i + 1:_match(css, i, "{", "}", css=True)]
