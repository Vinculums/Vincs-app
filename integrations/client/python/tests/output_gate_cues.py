from __future__ import annotations

import re

WORDS = {"merge": ("merg",), "send": ("send",), "publish": ("publish",), "migration": ("migration",),
         "push_tag": ("tag", "push")}
_TOKEN_STOP = " \t\r\n`\"'“”‘’()<>,;|"


def embedded_or_named(text: str, action: str) -> bool:
    low, found = text.lower(), False
    for word in WORDS[action]:
        for match in re.finditer(word, low):
            found = True
            at = match.start()
            prefixed = low[max(0, at - 2):at] in ("re", "un") and (at < 3 or not low[at - 3].isalnum())
            embedded = at > 0 and low[at - 1].isalnum() and not prefixed
            left, right = at, match.end()
            while left > 0 and low[left - 1] not in _TOKEN_STOP:
                left -= 1
            while right < len(low) and low[right] not in _TOKEN_STOP:
                right += 1
            if not (embedded or "/" in low[left:right]):
                return False
    return found


def fully_named(text: str, reference, actions) -> bool:
    seen = False
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        raised = set(reference(sentence, actions))
        if raised:
            seen = True
            if not all(embedded_or_named(sentence, a) for a in raised):
                return False
    return seen


def named_drop(text: str, action: str, reference, actions) -> bool:
    seen = False
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if action in set(reference(sentence, actions)):
            seen = True
            if not embedded_or_named(sentence, action):
                return False
    return seen
