# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from typing import Callable

DEFAULT_MAX_CHARS = 2000

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(\S.*)$", re.MULTILINE)


_RE_HANGUL = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣᄀ-ᇿ]")
_RE_CJK = re.compile(r"[぀-ヿ一-鿿㐀-䶿]")
_EST_MARGIN = 1.3
_TOK_PER_HANGUL = 1.034 * _EST_MARGIN
_TOK_PER_CJK = 1.440 * _EST_MARGIN
_TOK_PER_OTHER = 0.307 * _EST_MARGIN


def estimate_tokens(s: str) -> int:
    if not s:
        return 0
    ko = len(_RE_HANGUL.findall(s))
    cjk = len(_RE_CJK.findall(s))
    return int(ko * _TOK_PER_HANGUL + cjk * _TOK_PER_CJK
               + max(0, len(s) - ko - cjk) * _TOK_PER_OTHER) + 1


def plan_boundaries(text: str, *, max_chars: int = DEFAULT_MAX_CHARS,
                    max_tokens: int = 0,
                    count: Callable[[str], int] | None = None) -> list[int]:
    n = len(text)
    if n == 0:
        return [0]
    max_chars = max(1, int(max_chars))
    para = {m.end() for m in re.finditer(r"\n\s*\n", text)}
    lines = {m.end() for m in re.finditer(r"\n", text)}

    if max_tokens <= 0:
        bounds = [0]
        pos = 0
        while n - pos > max_chars:
            window_end = pos + max_chars
            cut = max((b for b in para if pos < b <= window_end), default=0) \
                or max((b for b in lines if pos < b <= window_end), default=0) \
                or window_end
            bounds.append(cut)
            pos = cut
        return bounds

    tok = count or estimate_tokens
    cpt = max(1.0, len(text) / max(1, tok(text[:4000] or text)))
    bounds = [0]
    pos = 0
    guard = 0
    while pos < n and guard < 100_000:
        guard += 1
        if tok(text[pos:]) <= max_tokens:
            break
        window_end = min(n, pos + max(1, int(max_tokens * cpt)))
        cut = max((b for b in para if pos < b <= window_end), default=0) \
            or max((b for b in lines if pos < b <= window_end), default=0) \
            or window_end
        shrink = 0
        while cut > pos + 1 and tok(text[pos:cut]) > max_tokens and shrink < 40:
            shrink += 1
            span = cut - pos
            target = pos + max(1, int(span * 0.85))
            cut = max((b for b in para if pos < b <= target), default=0) \
                or max((b for b in lines if pos < b <= target), default=0) \
                or target
        if cut <= pos:
            cut = min(n, pos + max(1, int(max_tokens * cpt)))
        piece_tok = max(1, tok(text[pos:cut]))
        cpt = 0.7 * cpt + 0.3 * ((cut - pos) / piece_tok)
        bounds.append(cut)
        pos = cut
    return bounds


def normalize_boundaries(text: str, starts: list[int]) -> list[int]:
    n = len(text)
    valid = sorted({0} | {int(s) for s in starts if 0 < int(s) < n})
    return valid


def _section_title(chunk: str) -> str:
    m = _HEADING_RE.search(chunk)
    return m.group(2).strip() if m else ""


def chunk_doc(text: str, *, max_chars: int = DEFAULT_MAX_CHARS,
              boundaries: list[int] | None = None,
              max_tokens: int = 0,
              count: Callable[[str], int] | None = None) -> list[dict]:
    if boundaries is not None:
        bounds = normalize_boundaries(text, boundaries) if text else [0]
    else:
        bounds = plan_boundaries(text, max_chars=max_chars,
                                 max_tokens=max_tokens, count=count)
    out = []
    for i, start in enumerate(bounds):
        end = bounds[i + 1] if i + 1 < len(bounds) else len(text)
        piece = text[start:end]
        out.append({"index": i, "start": start, "end": end,
                    "text": piece, "section_title": _section_title(piece)})
    return out
