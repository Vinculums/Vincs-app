from __future__ import annotations

import os
import sys
import time

from store.config import resolve_data_dir
from vinc_mcp.bridge import Bridge

from .cli_target import TOOL_CMDS


def _same_file(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def data_file(args) -> str:
    explicit = getattr(args, "data", None) or os.environ.get("MEMORY_DATA_DIR")
    if explicit:
        return resolve_data_dir(explicit, create=False)
    if args.cmd in TOOL_CMDS or args.cmd in {"backup", "graph-md", "export"} or (
            args.cmd == "import" and getattr(args, "importcmd", None) == "markdown"):
        return resolve_data_dir(create=False)
    return os.path.join(os.getcwd(), "vinc_store")


def attached_bridge(args) -> Bridge | None:
    probe = Bridge()
    session = probe._read_session()
    if not session or not session.get("token"):
        return None
    bridge = Bridge(base=f"http://127.0.0.1:{session['port']}", token=session["token"])
    if not bridge.health():
        return None
    try:
        config = bridge.request("GET", "/config", timeout=3, retries=0)
    except Exception:  # noqa: BLE001 — 설정을 못 읽는 사이드카에는 붙지 않는다
        return None
    if not config.get("executed") or not config.get("store_open"):
        return None
    served = config.get("data_file")
    if not served or not _same_file(str(served), data_file(args)):
        return None
    return bridge


def _route(args, stdin) -> tuple[str, str, dict | None, dict | None] | None:
    cmd = args.cmd
    if cmd == "learner":
        return "GET", "/learner", {"owner": args.owner}, None
    if cmd == "graph":
        return "GET", "/graph", {"owner": args.owner, "domain": args.domain}, None
    if cmd in ("pin", "tag", "touch"):
        body = {"episode": args.episode, "owner": args.owner}
        if cmd == "pin":
            body["off"] = args.off
        elif cmd == "tag":
            body["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
        else:
            body["now"] = args.now
        return "POST", f"/{cmd}", None, body
    if cmd == "activate":
        return "POST", "/activate", None, {
            "query": args.query, "owner": args.owner, "domain": args.domain,
            "tenant": args.tenant, "workspace": args.workspace, "rank": args.rank,
            "tags": [t.strip() for t in args.tags.split(",") if t.strip()] if args.tags else None,
            "limit": args.limit, "now": args.now, "no_model": args.no_model, "out": args.out}
    if cmd == "share":
        return "GET", "/share", {"owner": args.owner, "domain": args.domain,
                                    "tags": args.tags, "seed": args.seed, "depth": args.depth,
                                    "no_records": "1" if args.no_records else ""}, None
    if cmd == "import":
        if getattr(args, "bulk", False) or not args.pack or not args.owner:
            return None
        from . import packfile
        from .import_plan import cli_mode
        return "POST", "/ingest/pack", None, {"owner": args.owner,
                                                  "pack": packfile.read_file(args.pack),
                                                  "import_mode": cli_mode(args)}
    if cmd == "backup":
        return "POST", "/backup", None, {"out": args.out}
    return None


def _finish_job(bridge: Bridge, result: dict) -> dict:
    job_id = result.get("job_id")
    if not job_id:
        return result
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        state = bridge.request("GET", f"/jobs/{job_id}", timeout=30)
        if state.get("status") == "done":
            return state.get("result") or {}
        if state.get("status") == "error":
            return {"error": state.get("error") or "sidecar job failed"}
        if state.get("status") == "expired":
            return {"error": state.get("error") or f"sidecar job expired: {job_id}"}
        time.sleep(0.2)
    return {"error": "sidecar job timed out"}


def request_if_attached(args, *, stdin=None) -> dict | None:
    if args.cmd not in {"learner", "graph", "pin", "tag", "touch", "activate", "share",
                        "import", "backup"}:
        return None
    if args.cmd == "backup" and (args.packs or args.profile):
        return None
    bridge = attached_bridge(args)
    if bridge is None:
        return None
    route = _route(args, stdin or sys.stdin)
    if route is None:
        return None
    method, path, params, body = route
    result = _finish_job(bridge, bridge.request(method, path, params=params, body=body))
    if args.cmd == "share" and result.get("executed"):
        from . import packfile
        size = packfile.write_file(args.out, result)
        return {"out": args.out, "bytes": size, "manifest": result["manifest"]}
    return result
