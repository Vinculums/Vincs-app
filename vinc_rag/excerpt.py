# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re

from store.lexical import lex_tokens
from vinc_rag.retrieval import SNIPPET_CHARS, _snippet_start


def window_mode() -> str:
    v = str(os.environ.get("VINC_EXCERPT_WINDOW", "")).strip().lower()
    return "head" if v == "head" else "node"


def node_tokens(title: str, one_liner: str = "") -> set[str]:
    return lex_tokens(f"{title or ''} {one_liner or ''}")


def excerpt(text: str, title: str, one_liner: str = "") -> str:
    if window_mode() == "head":
        return " ".join(str(text or "").split())[:SNIPPET_CHARS]
    return focus(text, node_tokens(title, one_liner))


def focus(text: str, tokens: set[str] | None) -> str:
    flat = " ".join(str(text or "").split())
    start = _snippet_start(flat, tokens)
    return ("…" if start else "") + flat[start:start + SNIPPET_CHARS]


def by_rank(rows: list[dict], ranked_ids: list[str]) -> list[dict]:
    at = {cid: i for i, cid in enumerate(ranked_ids)}
    return [r for _, r in sorted(enumerate(rows),
                                 key=lambda x: at.get(str(x[1].get("cid") or ""), len(at) + x[0]))]


SECTION_CHARS = 6000


def section_span(chunks: list[dict], at: int, cap: int = SECTION_CHARS) -> tuple[int, int, str, bool]:
    sec = str(chunks[at].get("sec") or "")
    lo = hi = at
    while sec and lo > 0 and str(chunks[lo - 1].get("sec") or "") == sec:
        lo -= 1
    while sec and hi + 1 < len(chunks) and str(chunks[hi + 1].get("sec") or "") == sec:
        hi += 1
    text = "".join(str(c.get("text") or "") for c in chunks[lo:hi + 1])
    if len(text) <= cap:
        return lo, hi, text, False
    before = len("".join(str(c.get("text") or "") for c in chunks[lo:at]))
    start = max(0, min(before - cap // 3, len(text) - cap))
    return lo, hi, text[start:start + cap], True



QUOTE_CHARS = 520
_WIDEN_MAX = 2

_SENT_BREAK = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9가-힣])|(?<=[다요죠함음]\.)\s+")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_POINTS_BACK = re.compile(
    r"^[\W_]*(?:this|these|that|those|it|its|they|their|them|such|there|here|both|"
    r"the\s+(?:former|latter|two|three|four|five|same|above|following|other|first|second|third|last)|"
    r"all\s+(?:two|three|four|five)|(?:but|and|so|thus|hence|then|however|also|which|whereas|while|because)\b|"
    r"이|그|이러한|그러나|또한|따라서|이때|이는|이것|그것)",
    re.I)


def _sentences(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    for line in str(text or "").splitlines():
        if not line.strip() or _HEADING.match(line):
            continue
        flat = " ".join(line.split())
        parts = [p.strip() for p in _SENT_BREAK.split(flat) if p and p.strip()]
        if parts:
            blocks.append(parts)
    return blocks


def _points_back(sentence: str, is_first_in_block: bool) -> bool:
    s = sentence.strip()
    if _POINTS_BACK.match(s):
        return True
    if s[:1].islower():
        return True
    return is_first_in_block and bool(_BULLET.match(sentence)) and len(s) < 60


def _cut(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    head = text[:cap]
    sp = head.rfind(" ")
    return (head[:sp] if sp > cap // 2 else head).rstrip()


def quote_units(text: str, query: str, *, n: int = 2, cap: int = QUOTE_CHARS) -> list[dict]:
    from store.lexical import find_tokens, lex_tokens
    blocks = _sentences(text)
    if not blocks:
        return []
    toks = lex_tokens(query)
    scored = []
    for bi, parts in enumerate(blocks):
        for si, sent in enumerate(parts):
            hit = len({t for _, t in find_tokens(sent, toks)}) if toks else 0
            scored.append((hit, bi, si))
    top = [s for s in sorted(scored, key=lambda s: (-s[0], s[1], s[2])) if s[0] > 0][:max(1, n) * 2]
    if not top:
        top = [(0, 0, 0)]
    units: list[dict] = []
    used: set[tuple[int, int]] = set()
    for _, bi, si in top:
        if len(units) >= n:
            break
        lo = si
        widened = 0
        while lo > 0 and widened < _WIDEN_MAX and _points_back(blocks[bi][lo], lo == 0):
            lo -= 1
            widened += 1
        span = {(bi, k) for k in range(lo, si + 1)}
        if span & used:
            continue
        used |= span
        units.append({"text": _cut(" ".join(blocks[bi][lo:si + 1]), cap), "widened": widened > 0})
    return units
