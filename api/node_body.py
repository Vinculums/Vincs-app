from __future__ import annotations

BODY_KEYS = ("note", "summary", "one_liner", "description", "desc",
             "finding", "lesson", "rationale", "why", "ruling", "detail", "evidence")

REFERENCE_KEY_TAILS = ("ref", "refs", "path", "paths", "url", "urls", "uri", "sha", "sha256",
                      "hash", "digest", "id", "ids", "commit", "command", "cmd", "encoder",
                      "model", "file", "files")

_EDGE_PUNCT = ".,;:!?()[]{}<>\"'`“”‘’«»…*"
_WORD_TAIL = "-'’"


def _is_word(token: str) -> bool:
    t = token.strip(_EDGE_PUNCT)
    return bool(t) and t[0].isalpha() and all(c.isalpha() or c in _WORD_TAIL for c in t)


def _word_count(value) -> int:
    if not isinstance(value, str):
        return 0
    tokens = value.split()
    words = sum(1 for t in tokens if _is_word(t))
    return words if words * 2 >= len(tokens) else 0


def is_prose(value) -> bool:
    return _word_count(value) >= 2


def is_sentence(value) -> bool:
    return _word_count(value) >= 3


def is_reference_key(key) -> bool:
    return str(key).lower().rsplit("_", 1)[-1] in REFERENCE_KEY_TAILS


def prop_body(props) -> tuple[str, str]:
    props = props if isinstance(props, dict) else {}
    for k in BODY_KEYS:
        v = props.get(k)
        if is_prose(v):
            return k, v.strip()
    rest = sorted(((str(k), v.strip()) for k, v in props.items()
                   if k not in BODY_KEYS and not is_reference_key(k) and is_sentence(v)),
                  key=lambda kv: (-len(kv[1]), kv[0]))
    return rest[0] if rest else ("", "")


def pick_body(props, *, title: str = "") -> dict:
    key, text = prop_body(props)
    if text:
        return {"text": text, "src": "props", "key": key}
    title = str(title or "").strip()
    if title:
        return {"text": title, "src": "title", "key": ""}
    return {"text": "", "src": "none", "key": ""}
