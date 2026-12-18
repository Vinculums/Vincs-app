# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os

from .envflag import truthy

SEP = "\x1f"

_NORMALIZE = {
    "tenant:local": "tenant:local",
}


def enabled() -> bool:
    if truthy(os.environ.get("VINC_SELF_HOSTED")):
        return False
    return truthy(os.environ.get("VINC_PK_NAMESPACED"))


def compose(owner: str, id: str, normalize: bool = True) -> str:
    if not enabled():
        return id
    if normalize:
        if not owner or owner not in _NORMALIZE:
            raise ValueError(
                f"pkns.compose: owner {owner!r} is not in the normalization map — "
                "PR-E measures the hub and fills this row; do not guess it")
        owner = _NORMALIZE[owner]
    elif not owner:
        raise ValueError("pkns.compose: owner must not be empty")
    if SEP in id:
        head = id.split(SEP, 1)[0]
        if head != owner:
            raise ValueError(
                f"pkns.compose: key {id!r} belongs to owner {head!r}, not {owner!r}")
        return id
    return f"{owner}{SEP}{id}"


def strip(v: str) -> str:
    if SEP not in v:
        return v
    return v.split(SEP, 1)[1]


def has_sep(value) -> bool:
    if isinstance(value, str):
        return SEP in value
    if isinstance(value, dict):
        return any(has_sep(k) or has_sep(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(has_sep(v) for v in value)
    return False


def key(owner: str | None, nid: str) -> str:
    return compose(owner, nid, normalize=False) if (owner and nid) else nid


def keys(owner: str | None, ids):
    if not owner or not enabled():
        return ids
    return [key(owner, i) for i in ids]


def ekey(owner: str, src: str, rel: str, dst: str) -> str:
    return compose(owner, f"{strip(src)}|{rel}|{strip(dst)}", normalize=False)


_OWNER_MAX = 128


def looks_physical(v: str) -> bool:
    if v.count(SEP) != 1:
        return False
    head = v.split(SEP, 1)[0]
    return bool(head) and len(head) <= _OWNER_MAX and not any(c.isspace() for c in head)


def strip_deep(value):
    if not has_sep(value):
        return value
    if isinstance(value, dict):
        return {k: strip_deep(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(strip_deep(v) for v in value)
    if isinstance(value, str):
        return strip(value) if looks_physical(value) else value
    return value


def _demo() -> None:
    os.environ["VINC_PK_NAMESPACED"] = "on"
    try:
        assert compose("tenant:local", "concept:x") == "tenant:local\x1fconcept:x"
        composed = compose("tenant:local", "concept:x")
        assert compose("tenant:local", composed) == composed
        assert strip(composed) == "concept:x"
        assert compose("user:x", "concept:x", normalize=False) == "user:x\x1fconcept:x"
        for bad in ("", "user:local", "tenant:shared"):
            try:
                compose(bad, "concept:x")
                raise AssertionError(f"expected raise for owner={bad!r}")
            except ValueError:
                pass
        logical = ekey("u", "concept:a", "RELATED_TO", "concept:b")
        assert logical == "u\x1fconcept:a|RELATED_TO|concept:b"
        assert ekey("u", compose("u", "concept:a", normalize=False), "RELATED_TO",
                    compose("u", "concept:b", normalize=False)) == logical
        assert strip_deep(["u\x1fconcept:a", "concept:b"]) == ["concept:a", "concept:b"]
        assert strip_deep({"n": {"id": "u\x1fconcept:a"}}) == {"n": {"id": "concept:a"}}
        props = json.dumps({"ref": "u\x1fconcept:a"}, ensure_ascii=False)
        assert SEP not in props and strip_deep(props) is props
        body = "line one\nline \x1ftwo"
        assert strip_deep(body) == body
    finally:
        del os.environ["VINC_PK_NAMESPACED"]
    assert compose("", "concept:x") == "concept:x"
    assert strip("concept:x") == "concept:x"
    assert has_sep({"a": ["ok", "b\x1fc"]}) and not has_sep({"a": ["ok"]})
    print("pkns self-check OK")


if __name__ == "__main__":
    _demo()
