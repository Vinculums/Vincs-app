from __future__ import annotations

import os
from urllib.parse import urlparse

from store.config import read_local_config

DEFAULT_API_URL = "https://mcp.vincs.io"

TOOL_CMDS = frozenset({"whoami", "conventions", "node", "edges", "role", "path", "ties",
                       "diagnose", "operation", "ingest", "delete", "edge", "merge", "call",
                       "search", "recall", "brief", "decide", "domains", "topic", "doc", "gate",
                       "shim", "events", "run", "runs", "eval", "procedure", "policy",
                       "decide-paths"})

DEVICE_CMDS = frozenset({"backup", "export", "share", "import", "activate", "pin",
                         "tag", "touch", "learner", "graph", "plan", "onboard",
                         "domain-backfill", "schema", "serve", "store-probe", "migrate-dim",
                         "migrate-lex", "migrate-body-mentions", "migrate-starter-roles",
                         "migrate-identifiers", "store-rebuild"})


def local_only(args) -> bool:
    if args.cmd in DEVICE_CMDS:
        return True
    if args.cmd == "graph-md":
        return args.gmcmd != "check"
    if args.cmd == "mcp":
        return args.mcpcmd == "serve-http"
    return False


def resolve_target(explicit: str | None) -> str:
    chosen = explicit or os.environ.get("VINC_TARGET")
    if chosen:
        if chosen not in ("local", "account"):
            raise ValueError("target must be local or account")
        return chosen
    mode = read_local_config().get("mode")
    return mode if mode in ("local", "account") else "local"


def resolve_space(explicit: str | None, tool_args: dict | None = None) -> str:
    value = explicit or (tool_args or {}).get("space") or os.environ.get("VINC_SPACE") or "personal"
    return str(value).strip().lower() or "personal"


def account_host(base_url: str | None = None) -> str:
    raw = (base_url or os.environ.get("VINC_API_URL") or DEFAULT_API_URL).strip()
    parsed = urlparse(raw)
    return parsed.netloc or raw


def describe_target(target: str, *, store_path: str | None = None, base_url: str | None = None) -> str:
    if target == "account":
        return f"account ({account_host(base_url)})"
    return f"local ({store_path})" if store_path else "local"


def describe_space(space: str, *, space_name: str | None = None) -> str:
    sid = (space or "personal").strip() or "personal"
    name = (space_name or ("Personal" if sid == "personal" else "")).strip()
    return f"{name} ({sid})" if name else sid


def lookup_space_name(whoami: dict | None, space: str) -> str | None:
    if not isinstance(whoami, dict):
        return None
    target = (space or "personal").strip().lower()
    for row in whoami.get("spaces") or []:
        if isinstance(row, dict) and str(row.get("id") or "").strip().lower() == target:
            name = str(row.get("name") or "").strip()
            if name:
                return name
    for row in whoami.get("communities") or []:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("id") or "").strip().lower()
        if rid == target or f"community:{rid}" == target:
            name = str(row.get("name") or "").strip()
            if name:
                return name
    return None
