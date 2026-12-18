from __future__ import annotations

import json
import os
import sys
import time
from urllib.parse import urlencode
from store import diagnostics, run_state
from contextlib import contextmanager

from store.config import load_config
from vinc_mcp import community_tools, toolcall, tools
from vinc_mcp.bridge import DEFAULT_OWNER
from vinc_mcp.host_adapters import FORMAT_HOSTS

from .cli_target import describe_space, describe_target
from .cli_transport import attached_bridge, data_file
from .cli_output import usage_error


def _type_read(args) -> dict:
    return {k: getattr(args, k) for k in ("entity_type", "rel_type", "infer", "include_inferred")
            if getattr(args, k, None) is not None}


class _InProcessBridge:
    def __init__(self, app):
        self.app = app
        self.owner = os.environ.get("VINC_OWNER") or DEFAULT_OWNER

    def request(self, method, path, params=None, body=None, **_kw):
        from . import routes

        started = time.perf_counter()
        if method == "GET":
            _status, result = routes.dispatch(self.app, method, path, params or {})
        elif method == "POST":
            _status, result = routes.dispatch(self.app, method, path, body or {})
        else:
            raise ValueError(f"unsupported local method: {method}")
        route = path + ("?" + urlencode(params) if params else "")
        diagnostics.trace(method, route, _status, started, transport="local")
        return result


@contextmanager
def _bridge(args):
    attached = attached_bridge(args)
    if attached is not None:
        yield attached
        return
    from .server import VincApp

    cfg = load_config({"data_dir": data_file(args)})
    app = VincApp.open(cfg, quiet_boot=not diagnostics.enabled())
    try:
        yield _InProcessBridge(app)
    finally:
        app.close()


_CONFIRMED_EDITOR_TOOLS = frozenset({
    "vinc_community_share_withdraw",
    "vinc_community_pack_withdraw",
    "vinc_community_import_agent_replacing_role",
})


def _confirm_subject(name: str, data: dict) -> str | None:
    if name == "vinc_delete":
        return f"delete node {data['node_id']}" if data.get("node_id") else name
    if name == "vinc_delete_edge":
        if data.get("from_id") and data.get("to_id") and data.get("type"):
            return f"delete edge {data['from_id']} -[{data['type']}]-> {data['to_id']}"
        return name
    if name == "vinc_merge_nodes":
        if data.get("drop_id") and data.get("keep_id"):
            return f"merge node {data['drop_id']} into {data['keep_id']}"
        if data.get("drop_id"):
            return f"merge node {data['drop_id']}"
        return name
    if name == "vinc_doc_delete":
        return f"delete document {data['doc_id']}" if data.get("doc_id") else name
    if name == "vinc_tokens_import":
        if not data.get("retire_missing"):
            return None
        return f"retire missing tokens in {data['topic']}" if data.get("topic") else name
    if name == "vinc_run_submit":
        if not data.get("owner_close"):
            return None
        return f"owner-close run {data['run']}" if data.get("run") else name
    if name == "vinc_community_share_withdraw":
        return f"withdraw agent share {data['shareId']}" if data.get("shareId") else name
    if name == "vinc_community_pack_withdraw":
        return f"withdraw pack {data['packId']}" if data.get("packId") else name
    if name == "vinc_community_import_agent_replacing_role":
        expected = data.get("expectedTarget")
        role_id = expected.get("id") if isinstance(expected, dict) else None
        share_id = data.get("shareId")
        if role_id and share_id:
            return f"replace role {role_id} with share {share_id}"
        if role_id:
            return f"replace role {role_id}"
        if share_id:
            return f"replace role with share {share_id}"
        return name
    if name in _CONFIRMED_EDITOR_TOOLS or tools.tool_tier(name) == "admin":
        return name
    return None


def confirm_line(subject: str, *, target: str, space: str) -> str:
    return f"{subject} | target: {target} | space: {space}"


def confirm(args, subject: str, *, target: str | None = None, space=None) -> bool:
    yes = bool(getattr(args, "yes", False))
    tty = sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()
    if not yes and not tty:
        return False
    where = target if target is not None else describe_target("local", store_path=data_file(args))
    which = space() if callable(space) else (space if space is not None else describe_space("personal"))
    line = confirm_line(subject, target=where, space=which)
    if yes:
        sys.stderr.write(f"{line}\n")
        sys.stderr.flush()
        return True
    try:
        sys.stderr.write(f"{line}? Type yes to continue: ")
        sys.stderr.flush()
        return sys.stdin.readline().strip() == "yes"
    except (EOFError, OSError):
        return False


def legacy_recall(args) -> bool:
    return args.cmd == "recall" and bool(
        args.query or args.tenant or args.workspace or args.rank != "recency")


def _json_file(path: str, *, source: str = "JSON input") -> dict:
    stream = sys.stdin if path == "-" else open(path, encoding="utf-8")
    try:
        try:
            value = json.load(stream)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source}: {exc}") from None
    finally:
        if stream is not sys.stdin:
            stream.close()
    if not isinstance(value, dict):
        raise ValueError(f"{source}: tool arguments must be a JSON object")
    return value


def _text_file(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    try:
        with open(path, encoding="utf-8") as stream:
            return stream.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"--output: {exc}") from None


def _page(args) -> dict:
    return {k: v for k, v in (("limit", args.limit), ("offset", args.offset)) if v is not None}


def _rows_request(args, common: dict) -> dict:
    if not args.map:
        raise ValueError("--map is required with --csv or --ndjson")
    fmt, path = ("csv", args.csv) if args.csv else ("ndjson", args.ndjson)
    try:
        with open(path, encoding="utf-8", newline="") as stream:
            text = stream.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"--{fmt}: {exc}") from None
    data = {**common, "format": fmt, "text": text, "map": _json_file(args.map, source="--map")}
    if args.delimiter is not None:
        data["delimiter"] = args.delimiter
    if args.skip_bad_rows:
        data["on_bad_row"] = "skip"
    if getattr(args, "review_claims", False):
        data["review_claims"] = True
    return data


def tool_request(args) -> tuple[str, dict, str | None]:
    cmd = args.cmd
    owner = getattr(args, "owner", None)
    common = {"owner": owner} if owner else {}
    if cmd in {"ingest", "delete", "edge", "merge", "doc"}:
        common.update({key: getattr(args, key) for key in ("operation_id", "dry_run", "preview_digest",
            "create_only", "expected_content_hash") if getattr(args, key, None) is not None})
    if cmd == "operation":
        return "vinc_operation_status", {**common, "operation_id": args.operation_id}, None
    if cmd == "call":
        name = args.tool if args.tool.startswith("vinc_") else "vinc_" + args.tool
        if name not in {t["name"] for t in tools.TOOLS} | set(community_tools.OPERATOR_TOOLS) | set(tools.LEGACY_TOOLS):
            raise ValueError(community_tools.removed_message(name) or f"unknown tool: {args.tool}")
        if args.args is not None:
            try:
                data = json.loads(args.args)
            except json.JSONDecodeError as exc:
                raise ValueError(f"--args: {exc}") from None
            if not isinstance(data, dict):
                raise ValueError("--args: tool arguments must be a JSON object")
        elif args.args_file is None and sys.stdin.isatty():
            raise ValueError("pass --args JSON, --args-file PATH, or pipe JSON on stdin")
        else:
            data = _json_file(args.args_file or "-",
                              source="--args-file" if args.args_file else "stdin")
        return name, data, _confirm_subject(name, data)
    temporal = {key: getattr(args, key) for key in ("mode", "historical", "as_of", "known_at")
                if getattr(args, key, None) is not None} if cmd in ("search", "brief") else {}
    if cmd == "search":
        return "vinc_search", {**common, "query": args.query,
                               "limit": args.top_k, "cursor": args.cursor,
                               "detail": args.detail, **temporal, **_type_read(args)}, None
    if cmd == "recall":
        if legacy_recall(args):
            raise ValueError("--query, --tenant, --workspace and --rank preference work on "
                             "the local target only; use search for relevance queries")
        tags = [part.strip() for part in (args.tags or "").split(",") if part.strip()]
        return "vinc_recall", {**common, "domain": args.domain,
                               "tags": tags or None, "limit": args.limit}, None
    if cmd == "brief":
        return "vinc_brief", {**common, "query": args.query,
                              "max_excerpts": args.max_excerpts, **temporal, **_type_read(args)}, None
    if cmd == "decide":
        return "vinc_decide", {**common, "topic": args.topic,
                               "depth": args.depth}, None
    if cmd == "domains":
        detail = getattr(args, "detail", None)
        return "vinc_domains", {**common, **({"detail": detail} if detail else {})}, None
    if cmd == "topic":
        if args.topiccmd == "ls":
            data = {**common}
            if args.path:
                data["topic"] = args.path
            if getattr(args, "unfiled", False):
                data["unfiled"] = True
            if getattr(args, "kind", None) is not None:
                data["kind"] = args.kind
            if getattr(args, "exact", False):
                data["exact"] = True
            if getattr(args, "props", False):
                data["props"] = True
            data.update(_page(args))
            return "vinc_topic_nodes", data, None
        if args.topiccmd == "export":
            if not (args.out or args.check):
                raise ValueError("pass --out DIR to write the files or --check DIR to compare a folder")
            return "vinc_tokens_export", {**common, "topic": args.topic}, None
        if args.topiccmd == "import":
            from . import cli_tokens
            files, entry = cli_tokens.read_resolver(args.dtcg)
            data = {**common, "topic": args.topic, "files": files, "entry": entry}
            for key in ("prefix", "operation_id"):
                if getattr(args, key, None):
                    data[key] = getattr(args, key)
            for key in ("update", "retire_missing", "dry_run"):
                if getattr(args, key, False):
                    data[key] = True
            return "vinc_tokens_import", data, _confirm_subject("vinc_tokens_import", data)
    if cmd == "doc":
        if args.doccmd == "get":
            return "vinc_doc_get", {"doc_id": args.id, **common}, None
        if args.doccmd == "ls":
            return "vinc_doc_list", common, None
        if args.doccmd == "rm":
            data = {"doc_id": args.id, **common}
            return "vinc_doc_delete", data, _confirm_subject("vinc_doc_delete", data)
        if args.doccmd == "put":
            origin, title = args.origin, args.title
            if args.file:
                from . import textextract
                import os
                got = textextract.read_file(args.file)
                if not got.get("executed"):
                    raise ValueError(str(got.get("error") or "cannot read document file"))
                text = got["text"]
                if not args.id or getattr(args, "create_only", None):
                    name = os.path.basename(args.file)
                    origin = name if origin is None else origin
                    title = os.path.splitext(name)[0] if title is None else title
            else:
                text = sys.stdin.read()
            return "vinc_doc_put", {"text": text, "doc_id": args.id,
                                    "title": title, "origin": origin, **common,
                                    **{key: getattr(args, key) for key in (
                                        "topic", "content_time", "valid_from", "valid_until", "superseded_by")
                                       if getattr(args, key, None) is not None}}, None
    if cmd == "whoami":
        return "vinc_whoami", common, None
    if cmd == "conventions":
        return "vinc_conventions", {**common, "lang": args.lang,
                                    **({"topic": args.topic} if getattr(args, "topic", None) else {}),
                                    **{k: getattr(args, k) for k in ("types", "as_of") if getattr(args, k, None)}}, None
    if cmd == "node":
        if args.nodecmd == "get":
            name, data = "vinc_node", {"node_id": args.id}
        elif args.nodecmd == "neighbors":
            name, data = "vinc_neighbors", {"node": args.id, "limit": args.limit, **_type_read(args)}
        else:
            name, data = "vinc_graph", {"seed_id": args.id, "depth": args.depth, **_type_read(args)}
            if getattr(args, "detail", None):
                data["detail"] = args.detail
            if getattr(args, "review_mirror", False):
                data["review_mirror"] = True
        return name, {**common, **data}, None
    if cmd == "edges":
        data = {"node": args.id, "nodes": args.nodes, "type": args.type,
                "dir": args.dir, "limit": args.limit, "offset": getattr(args, "offset", None),
                **_type_read(args)}
        return "vinc_edges", {**common, **{k: v for k, v in data.items() if v is not None}}, None
    if cmd == "decide-paths":
        paths = list(args.paths or []) + list(args.path_ids or [])
        if not paths:
            raise ValueError("name at least one repo:path, as a positional or with --id")
        data = {"paths": paths, "member_limit": args.member_limit}
        return "vinc_decide_paths", {**common, **{k: v for k, v in data.items() if v is not None}}, None
    if cmd == "runs":
        if args.id and args.run and args.id != args.run:
            raise ValueError("name one run, as a positional or with --run")
        one = args.id or args.run
        if one:
            if args.role or args.cited or args.flagged:
                raise ValueError("--run reads one run; leave out --role, --cited and --flagged")
            return "vinc_runs", {**common, "run": one}, None
        data = {"cited": args.cited, "role": args.role, "flagged": args.flagged, "limit": args.limit}
        return "vinc_runs", {**common, **{k: v for k, v in data.items() if v not in (None, "")}}, None
    if cmd in ("procedure", "policy"):
        if args.partcmd in ("ls", "list"):
            return "vinc_" + cmd, {**common, **_page(args)}, None
        return "vinc_" + cmd, {**common, cmd: args.id}, None
    if cmd == "role":
        if args.rolecmd == "export":
            servers = getattr(args, "vinc_server", None)
            host = getattr(args, "host", None)
            fmt = next((f for f, h in FORMAT_HOSTS.items() if h == host), args.format) if host else args.format
            team = getattr(args, "roles", None)
            if not (args.id or team) or (args.id and team):
                raise ValueError("name one role, or pass --roles with --format grokbot or agents-md-router")
            return "vinc_role_export", {**common, "role": args.id or team, "format": fmt,
                                        **({"vinc_servers": ",".join(servers)} if servers else {})}, None
        if args.rolecmd in ("ls", "list"):
            return "vinc_role", {**common, **_page(args)}, None
        if args.rolecmd == "get":
            return "vinc_role", {**common, "role": args.id,
                                 **({"compact": True} if getattr(args, "compact", None) else {})}, None
        data = {**common, "role": args.id, "output": _text_file(args.output)}
        if args.person_only_requests is not None:
            try:
                requests = json.loads(args.person_only_requests)
            except json.JSONDecodeError as exc:
                raise ValueError(f"--person-only-requests: {exc}") from None
            if not isinstance(requests, list):
                raise ValueError("--person-only-requests: expected a JSON array")
            data["person_only_requests"] = requests
        if args.self_authored:
            data["self_authored"] = True
        return "vinc_role_check", data, None
    if cmd == "events":
        kinds = list(getattr(args, "kind", None) or [])
        kinds += [k.strip() for k in (getattr(args, "kinds", None) or "").split(",") if k.strip()]
        data = {"since": args.since, "role": args.role, "kinds": list(dict.fromkeys(kinds)), "limit": args.limit}
        return "vinc_events", {**common, **{k: v for k, v in data.items()
                                             if v not in (None, "", [])}}, None
    if cmd == "run":
        if args.runcmd == "start":
            data = {"role": args.role, "task": args.task, "subject": args.subject,
                    "run_id": args.run_id, "host": args.host,
                    "model_family": getattr(args, "model_family", None)}
            return "vinc_run_start", {**common, **{k: v for k, v in data.items()
                                                    if v not in (None, "")}}, None
        if args.runcmd == "submit":
            data = {"run": args.run, "answer": args.answer, "cited_ids": args.cited,
                    "verdict": getattr(args, "verdict", None),
                    "verdict_note": getattr(args, "verdict_note", None),
                    "host": getattr(args, "host", None),
                    "model_family": getattr(args, "model_family", None)}
            if args.abandon:
                data["abandon"] = True
            if getattr(args, "owner_close", False):
                data["owner_close"] = True
                data["close_reason"] = getattr(args, "close_reason", None)
            if args.output is not None:
                data["output"] = _text_file(args.output)
            trace_file = getattr(args, "trace", None)
            trace_raw = getattr(args, "trace_ref", None)
            if trace_file is not None and trace_raw is not None:
                raise ValueError("pass at most one of --trace or --trace-ref")
            if trace_file is not None:
                try:
                    data["trace_ref"] = run_state.file_trace_ref(trace_file)
                except (OSError, ValueError) as exc:
                    raise ValueError(f"--trace: {exc}") from None
            if trace_raw is not None:
                try:
                    parsed_ref = json.loads(trace_raw)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"--trace-ref: {exc}") from None
                cleaned_ref, problem = run_state.trace_ref(parsed_ref)
                if problem or cleaned_ref is None:
                    raise ValueError(f"--trace-ref: {problem}")
                data["trace_ref"] = cleaned_ref
            for flag, key in (("person_only_requests", "person_only_requests"), ("usage", "usage")):
                raw = getattr(args, flag)
                if raw is not None:
                    try:
                        data[key] = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"--{flag.replace('_', '-')}: {exc}") from None
            payload = {**common, **{k: v for k, v in data.items()
                                    if v not in (None, "", [])}}
            return "vinc_run_submit", payload, _confirm_subject("vinc_run_submit", payload)
        if args.runcmd == "show":
            return "vinc_runs", {**common, "run": args.run}, None
        data = {"cited": args.cited, "role": args.role, "flagged": getattr(args, "flagged", None),
                "limit": args.limit}
        return "vinc_runs", {**common, **{k: v for k, v in data.items()
                                           if v not in (None, "")}}, None
    if cmd == "eval":
        data = {"role": args.role, "limit": args.limit}
        return "vinc_eval_cards", {**common, **{k: v for k, v in data.items()
                                                 if v not in (None, "")}}, None
    if cmd == "path":
        return "vinc_path", {**common, "a": args.a, "b": args.b,
                             "max_depth": args.max_depth, **_type_read(args)}, None
    if cmd == "ties":
        return "vinc_suggest_ties", {**common, "node": args.id,
                                     "limit": args.limit}, None
    if cmd == "diagnose" and getattr(args, "what", None) == "reason":
        if getattr(args, "start", False):
            return "vinc_type_reason_start", {**common, **{k: getattr(args, k) for k in ("max_nodes", "max_seconds")
                                                            if getattr(args, k, None)}}, None
        return "vinc_diagnose", {**common, "kind": "type_reasoning"}, None
    if cmd == "diagnose":
        return "vinc_diagnose", {**common, "kind": args.kind, "node": args.node,
                                 **{k: getattr(args, k) for k in ("member_limit", "cursor")
                                    if getattr(args, k, None)}}, None
    if cmd == "ingest" and (getattr(args, "csv", None) or getattr(args, "ndjson", None)):
        return "vinc_ingest_rows", _rows_request(args, common), None
    if cmd == "ingest":
        if getattr(args, "map", None) or getattr(args, "dry_run", None) or getattr(args, "skip_bad_rows", False):
            raise ValueError("--map, --dry-run and --skip-bad-rows go with --csv or --ndjson")
        data = {**common, **_json_file(args.file)}
        if getattr(args, "review_claims", False):
            data["review_claims"] = True
        return "vinc_ingest", data, None
    if cmd == "delete":
        data = {**common, "node_id": args.id}
        return "vinc_delete", data, _confirm_subject("vinc_delete", data)
    if cmd == "edge":
        data = {**common, "from_id": args.from_id, "to_id": args.to_id, "type": args.type}
        return "vinc_delete_edge", data, _confirm_subject("vinc_delete_edge", data)
    if cmd == "merge":
        if args.mergecmd == "candidates":
            return "vinc_merge_candidates", {**common, "limit": args.limit}, None
        if args.mergecmd == "rejections":
            return "vinc_merge_rejections", common, None
        if args.mergecmd == "reject":
            return "vinc_merge_reject", {**common, "a": args.a, "b": args.b,
                                         "undo": args.undo, "note": args.note}, None
        data = {**common, "keep_id": args.keep, "drop_id": args.drop}
        return "vinc_merge_nodes", data, _confirm_subject("vinc_merge_nodes", data)
    if cmd == "doc" and args.doccmd == "extract":
        name = "vinc_doc_extract_apply" if args.apply else "vinc_doc_extract_preview"
        return name, {**common, "doc_id": args.id}, None
    raise ValueError(f"no tool mapping for {cmd}")


_confirm = confirm
_tool_request = tool_request


def _type_reason(args) -> dict:
    owner = getattr(args, "owner", None)
    caps = {k: getattr(args, k) for k in ("max_nodes", "max_seconds") if getattr(args, k, None)}
    with _bridge(args) as bridge:
        params = {"owner": owner or getattr(bridge, "owner", None)}
        if not args.start:
            return bridge.request("GET", "/types/reason", params=params)
        if isinstance(bridge, _InProcessBridge):
            from . import type_reasoning
            app = bridge.app
            with app._open_reader() as reader:
                report = type_reasoning.run(reader, params["owner"], memory=type_reasoning.cgroup_memory(), **caps)
            type_reasoning.save(getattr(app.cfg, "data_dir", None), report)
            return report
        return bridge.request("POST", "/types/reason", body={**params, **caps})


def run(args) -> tuple[dict | None, int | None]:
    if getattr(args, "cmd", None) == "diagnose" and getattr(args, "what", None) == "reason":
        return _type_reason(args), None
    if getattr(args, "cmd", None) == "diagnose" and "qplan" in (getattr(args, "what", None),
                                                                getattr(args, "kind", None)):
        from store import qplan
        return qplan.summarize(qplan.default_folder()), None
    if legacy_recall(args):
        params = {k: getattr(args, k) for k in
                  ("query", "owner", "domain", "tenant", "workspace", "rank", "tags", "limit")}
        with _bridge(args) as bridge:
            return bridge.request("GET", "/recall", params={k: v for k, v in params.items()
                                                            if v not in (None, "")}), None
    try:
        name, data, destructive = tool_request(args)
    except (ValueError, json.JSONDecodeError) as exc:
        return None, usage_error(str(exc))
    if destructive and not data.get("dry_run") and not confirm(
            args, destructive,
            target=describe_target("local", store_path=data_file(args)),
            space=describe_space("personal")):
        return None, usage_error("confirmation required; pass --yes")
    try:
        return toolcall.call(name, data, open_bridge=lambda: _bridge(args)), None
    except tools.InvalidArgument as exc:
        return None, usage_error(str(exc))
