from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from store import hub_contract

from .. import role_contract, tool_names as _tool_names

DIR = Path(__file__).resolve().parent
PREFIX = hub_contract.ROLE_HOST_PREFIX
FORMAT_HOSTS = {"claude": "claude-code", "skill": "skill", "gpt": "gpt", "agents-md": "agents-md",
                "vincpack": "vincpack", "mcp": "mcp", "codex": "codex", "cursor": "cursor",
                "antigravity": "antigravity", "grokbot": "grokbot",
                "agents-md-router": "agents-md-router"}


@lru_cache(maxsize=1)
def _load() -> dict[str, dict]:
    out = {}
    for path in sorted(DIR.glob("*.json")):
        adapter = json.loads(path.read_text(encoding="utf-8"))
        problems = role_contract.host_adapter_problems(adapter)
        if problems or adapter["id"] != path.stem:
            raise ValueError(f"built-in host adapter {path.name}: " + "; ".join(problems or ["id differs from file name"]))
        out[adapter["id"]] = adapter
    return out


def ids() -> tuple[str, ...]:
    return tuple(_load())


def builtin(host: str) -> dict | None:
    got = _load().get(host)
    return copy.deepcopy(got) if got is not None else None


def node_id(host: str) -> str:
    return PREFIX + host


def host_of(nid: str) -> str | None:
    return nid[len(PREFIX):] if isinstance(nid, str) and nid.startswith(PREFIX) else None


def override_problems(nid: str, props: Any) -> list[str]:
    return role_contract.host_override_problems(props, _load().get(host_of(nid) or ""))


def resolve(host: str, space: Any = None) -> dict | None:
    base = builtin(host)
    if base is None:
        return None
    usable = isinstance(space, dict) and not role_contract.host_override_problems(space, base)
    layer = space if usable else {}
    fields = {}
    for name in role_contract.HOST_FIELDS:
        field = base["fields"][name]
        mapped = field.get("map")
        set_by_space = sorted(((layer.get("fields") or {}).get(name) or {}).get("map") or {})
        if set_by_space:
            mapped = {**(mapped or {}), **layer["fields"][name]["map"]}
        day = (layer.get("verified") or {}).get(name)
        if day:
            field = {**field, "state": "enforced", "verified": max(day, field.get("verified") or day)}
        fields[name] = {**field, "map": mapped, "resolves_as": role_contract.host_resolves_as(field),
                        "space_keys": set_by_space, "space_verified": day or None}
    out = {"id": base["id"], "label": base["label"], "delivery": base["delivery"], "fields": fields,
           **({"fragments": copy.deepcopy(base["fragments"])} if base.get("fragments") else {}),
           "agents": layer.get("agents") or {}, "extra_deny": layer.get("extra_deny") or [],
           "space": {"id": node_id(host), "applied": usable,
                     **({"problems": role_contract.host_override_problems(space, base)}
                        if isinstance(space, dict) and not usable else {})} if space is not None else None}
    return out


def tool_names(adapter: Any) -> dict:
    fallback = _tool_names.FALLBACK
    fields = adapter.get("fields") if isinstance(adapter, dict) else None
    name = (fields or {}).get("mcp_name") or {}
    servers = (fields or {}).get("vinc_servers") or {}
    checked = name.get("state") == "enforced" and bool(name.get("verified")) and isinstance(name.get("map"), str)
    if not checked:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in fallback.items()}
    own = servers.get("map") if isinstance(servers.get("map"), list) else []
    host = adapter.get("id")
    return {"host": host, "mcp_name": name["map"], "vinc_servers": [str(s) for s in own],
            "host_servers": list(fallback["host_servers"]) if host == fallback["host"] else []}
