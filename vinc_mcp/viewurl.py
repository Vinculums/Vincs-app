# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote

_KEYWORDS = ("trace", "ids", "doc", "read", "as")

_DEPTH_RE = re.compile(r"\Ad([0-9]{1,2})\Z")

GRAMMAR: tuple[str, ...] = (
    "#view",
    "#view/vinc/engineering",
    "#view/vinc/engineering,vinc/design",
    "#view/vinc/engineering/d3",
    "#view/trace/concept:optimistic-locking",
    "#view/trace/concept:optimistic-locking/d1",
    "#view/ids/concept:a,record:b,decision:c",
    "#view/doc/d4ab94561078498e3",
    "#view/doc/vinc.spec.dataplane",
    "#view/as/2d",
    "#view/trace/concept:x/d2/as/timeline",
    "#view/read/concept:x",
    "#view/read/concept:x/vinc.spec.dataplane",
    "#view/read/concept:x/vinc.spec.dataplane/d1/as/2d",
    "#view/vinc/engineering/trace/concept:optimistic-locking",
    "#view/vinc%2Fengineering/trace/concept:optimistic-locking/d2",
    "#view/vinc/engineering,vinc/design/trace/concept:x",
    "#view/한글/trace/concept:한글",
    "#view/%ED%95%9C%EA%B8%80/doc/vinc.spec.dataplane",
    "#view/vinc/engineering/doc/vinc.spec.dataplane",
    "#view/vinc/engineering/read/concept:x",
    "#view/vinc%2Fengineering/read/concept:x/vinc.spec.dataplane/d1",
    "#view/vinc/trace/concept:x/d2/as/timeline",
    "https://vincs.io/app/?space=personal#view/trace/concept:x/d1",
    "https://vincs.io/app/?space=0198c0de-1111-7222-8333-444455556666#view/doc/vinc.spec.dataplane",
    "https://vincs.io/app/?space=personal#view/vinc%2Fengineering/read/concept:x/vinc.spec.dataplane",
    "http://tauri.localhost/?space=local#view/trace/concept:x/d1/as/2d",
)


PERSONAL, LOCAL = "personal", "local"


def _fits_boundary(key: str, after: int) -> bool:
    if key == "read":
        return after in (1, 2)
    return key in ("trace", "doc") and after == 1


def _scoped_target(body: list[str], out: dict) -> bool:
    for at in range(1, len(body)):
        key, rest = body[at], body[at + 1:]
        if not _fits_boundary(key, len(rest)) or not all(rest):
            continue
        domains = [d for d in "/".join(body[:at]).split(",") if d]
        if not domains:
            continue
        out["domains"] = domains
        if key == "doc":
            out.update(kind="doc", doc=rest[0])
        else:
            out.update(kind="node", seed=rest[0], doc=rest[1] if len(rest) > 1 else "")
        return True
    return False


def space_of(url) -> str:
    if not isinstance(url, str):
        return ""
    head = url.split("#", 1)[0]
    if "?" not in head:
        return ""
    query = head.split("?", 1)[1]
    got = parse_qs(query).get("space") or [""]
    return got[0].strip().lower()


def parse(url: str) -> dict:
    out: dict = {"kind": "none", "seed": "", "depth": 0,
                 "domains": [], "ids": [], "doc": ""}
    if not isinstance(url, str) or "#" not in url:
        return out
    frag = url[url.index("#"):]
    parts = [unquote(p) for p in frag.split("/")]
    if not parts or parts[0] != "#view":
        return out
    body = parts[1:]
    if "as" in body:
        body = body[:body.index("as")]
    if body:
        m = _DEPTH_RE.match(body[-1])
        if m:
            out["depth"] = int(m.group(1))
            body = body[:-1]
    if not body:
        out["kind"] = "all" if out["depth"] or frag.startswith("#view") else "none"
        return out
    head = body[0]
    if head == "trace":
        out.update(kind="node", seed=body[1] if len(body) > 1 else "")
        return out if out["seed"] else {**out, "kind": "none"}
    if head == "ids":
        out.update(kind="ids",
                   ids=[i for i in (body[1] if len(body) > 1 else "").split(",") if i])
        return out if out["ids"] else {**out, "kind": "none"}
    if head == "doc":
        out.update(kind="doc", doc=body[1] if len(body) > 1 else "")
        return out if out["doc"] else {**out, "kind": "none"}
    if head == "read":
        out.update(kind="node", seed=body[1] if len(body) > 1 else "",
                   doc=body[2] if len(body) > 2 else "")
        return out if out["seed"] else {**out, "kind": "none"}
    if head in _KEYWORDS:
        return out
    if _scoped_target(body, out):
        return out
    joined = "/".join(body)
    out.update(kind="domains",
               domains=[d for d in joined.split(",") if d])
    return out if out["domains"] else {**out, "kind": "none"}
