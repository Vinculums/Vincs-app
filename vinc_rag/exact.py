# -*- coding: utf-8 -*-
from __future__ import annotations

import re

EXACT_MAX_TERMS = 3
_MIN_PHRASE = 3
_MAX_TERM = 200

_QUOTED = re.compile(r'"([^"\n]+)"|“([^”\n]+)”|`([^`\n]+)`')
_STRIP = "()[]{}<>,;:!?\"'‘’“”"
_IDCH = re.compile(r"[A-Za-z0-9_]")

_KEY = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*-[0-9]+")
_PR = re.compile(r"#[0-9]+")
_SNAKE = re.compile(r"(?=[A-Za-z0-9_]*[A-Za-z])[A-Za-z0-9]*_[A-Za-z0-9_]*[A-Za-z0-9]|_+[A-Za-z0-9]+[A-Za-z0-9_]*")
_CAMEL = re.compile(r"[A-Za-z][A-Za-z0-9]*[a-z0-9][A-Z][A-Za-z0-9]*")
_DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_PATH = re.compile(r"[\w.~-]+(?:/[\w.~-]+)+/?")
_EXT = re.compile(r"\.[A-Za-z0-9]{1,8}$")


def _looks_exact(tok: str) -> bool:
    if len(tok) < 3 or not tok.isascii():
        return False
    if _KEY.fullmatch(tok) or _PR.fullmatch(tok):
        return True
    if "/" in tok:
        if ":" in tok and not tok.startswith(("http:", "https:", "ftp:", "mailto:", "file:", "urn:")):
            repo, _, bare = tok.partition(":")
            return bool(re.fullmatch(r"[A-Za-z0-9_.-]+", repo)) and "/" in bare and _looks_exact(bare)
        return bool(_PATH.fullmatch(tok)) and (
            "_" in tok or tok.count("/") >= 2 or bool(_EXT.search(tok)))
    if _SNAKE.fullmatch(tok) or _CAMEL.fullmatch(tok):
        return True
    if _DOTTED.fullmatch(tok):
        return len(tok) >= 4 and any(len(p) > 1 for p in tok.split("."))
    return False


def exact_terms(query: str) -> tuple[str, ...]:
    q = query or ""
    out: list[str] = []
    rest = []
    last = 0
    for m in _QUOTED.finditer(q):
        rest.append(q[last:m.start()])
        last = m.end()
        phrase = " ".join(next(g for g in m.groups() if g is not None).split())
        if len(phrase) >= _MIN_PHRASE:
            out.append(phrase[:_MAX_TERM])
    rest.append(q[last:])
    for chunk in rest:
        for raw in chunk.split():
            tok = raw.strip(_STRIP).rstrip(".")
            if _looks_exact(tok):
                out.append(tok[:_MAX_TERM])
    seen: dict[str, None] = {}
    for t in out:
        seen.setdefault(t, None)
    return tuple(seen)[:EXACT_MAX_TERMS]


def _pattern(term: str) -> re.Pattern:
    left = r"(?<![A-Za-z0-9_])" if _IDCH.match(term[0]) else ""
    right = r"(?![A-Za-z0-9_])" if _IDCH.match(term[-1]) else ""
    return re.compile(left + re.escape(term) + right)


def occurrences(term: str, text: str) -> int:
    if not term or not text or term not in text:
        return 0
    return len(_pattern(term).findall(text))
