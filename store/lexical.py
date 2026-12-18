# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import unicodedata


class _UnicodeSplit:
    def __init__(self, exclude: str = ""):
        self._exclude = frozenset(exclude)

    def is_sep(self, ch: str) -> bool:
        return bool(ch) and ch not in self._exclude and (
            ch.isspace() or unicodedata.category(ch)[0] in ("P", "S"))

    def fullmatch(self, ch: str) -> bool:
        return bool(ch) and all(self.is_sep(c) for c in ch)

    def split(self, text: str) -> list[str]:
        out: list[str] = []
        start = -1
        for i, ch in enumerate(text or ""):
            if self.is_sep(ch):
                if start >= 0:
                    out.append(text[start:i])
                    start = -1
            elif start < 0:
                start = i
        if start >= 0:
            out.append(text[start:])
        return out


_SPLIT = _UnicodeSplit()
_HANGUL = re.compile(r"[가-힣]+")


def _tokens(text: str, *, leading_unigram: bool = True):
    for w in _SPLIT.split(text or ""):
        if not w:
            continue
        pos = 0
        for m in _HANGUL.finditer(w):
            if m.start() > pos:
                yield w[pos:m.start()].lower()
            run = m.group(0)
            if len(run) == 1:
                yield run
            else:
                if leading_unigram:
                    yield run[0]
                for i in range(len(run) - 1):
                    yield run[i:i + 2]
            pos = m.end()
        if pos < len(w):
            yield w[pos:].lower()


def _is_hangul(ch: str) -> bool:
    return "가" <= ch <= "힣"


def _edge(ch: str) -> bool:
    return _is_hangul(ch) or bool(_SPLIT.fullmatch(ch))


def find_tokens(text: str, tokens: set[str]) -> list[tuple[int, str]]:
    if not text or not tokens:
        return []
    low = text.lower()
    if len(low) == len(text):
        low_to_orig = None
    else:
        pieces: list[str] = []
        low_to_orig = []
        for idx, ch in enumerate(text):
            lc = ch.lower()
            pieces.append(lc)
            low_to_orig.extend([idx] * len(lc))
        if len(low_to_orig) != len(low):
            low = "".join(pieces)
        low_to_orig.append(len(text))
    out: list[tuple[int, str]] = []
    n = len(text)
    for tok in tokens:
        if not tok:
            continue
        needle = tok.lower()
        hangul = all(_is_hangul(c) for c in needle)
        at = low.find(needle)
        while at >= 0:
            end = at + len(needle)
            if low_to_orig is not None and (
                (at > 0 and low_to_orig[at] == low_to_orig[at - 1])
                or (end < len(low) and low_to_orig[end] == low_to_orig[end - 1])
            ):
                at = low.find(needle, at + 1)
                continue
            orig_at = at if low_to_orig is None else low_to_orig[at]
            orig_end = end if low_to_orig is None else low_to_orig[end]
            prev = text[orig_at - 1] if orig_at else " "
            nxt = text[orig_end] if orig_end < n else " "
            if hangul and len(needle) == 2:
                ok = True
            elif hangul and len(needle) == 1:
                ok = not _is_hangul(prev)
            elif hangul:
                ok = not _is_hangul(prev) and not _is_hangul(nxt)
            else:
                ok = _edge(prev) and _edge(nxt)
            if ok:
                out.append((orig_at, tok))
            at = low.find(needle, at + 1)
    out.sort()
    return out


def lex_text(text: str) -> str:
    return " ".join(_tokens(text, leading_unigram=True))


def lex_query(text: str) -> str:
    return " ".join(_tokens(text, leading_unigram=False))


def lex_tokens(text: str) -> set[str]:
    return set(_tokens(text, leading_unigram=False))


def coverage(query_tokens: set[str], row_lex: str) -> float:
    if not query_tokens:
        return 0.0
    have = set((row_lex or "").split())
    return len(query_tokens & have) / len(query_tokens)
