# -*- coding: utf-8 -*-
from __future__ import annotations

import json


def _norm(v):
    if isinstance(v, list):
        return tuple(v)
    if isinstance(v, dict):
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    if v is None:
        return ""
    return v


def parse_base(fields_json: str | None) -> dict:
    if not fields_json:
        return {}
    try:
        d = json.loads(fields_json)
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        return {}


def dump_base(fields: dict) -> str:
    return json.dumps(fields, ensure_ascii=False, sort_keys=True)


def three_way(base: dict, local: dict, remote: dict, *,
              remote_newer: bool) -> tuple[dict, list[str]]:
    merged = dict(local)
    conflicts: list[str] = []
    fields = set(base) | set(local) | set(remote)
    for f in fields:
        b, l, r = _norm(base.get(f)), _norm(local.get(f)), _norm(remote.get(f))
        local_delta = l != b
        remote_delta = r != b
        if not remote_delta:
            continue
        if not local_delta:
            merged[f] = remote.get(f)
            continue
        if l == r:
            continue
        if remote_newer:
            merged[f] = remote.get(f)
            conflicts.append(f)
    return merged, conflicts


def maps_equal(a: dict, b: dict) -> bool:
    for k in set(a) | set(b):
        if _norm(a.get(k)) != _norm(b.get(k)):
            return False
    return True


def node_remote_newer(local_rev: int, local_ua: str, remote_rev: int, remote_ua: str,
                      local_id: str, remote_id: str = "") -> bool:
    if (remote_ua or "") != (local_ua or ""):
        return (remote_ua or "") > (local_ua or "")
    if int(remote_rev or 0) != int(local_rev or 0):
        return int(remote_rev or 0) > int(local_rev or 0)
    return (remote_id or local_id) > local_id
