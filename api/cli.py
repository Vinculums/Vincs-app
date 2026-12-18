# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys

from . import cli_admin
from . import cli_output
from .cli_parser import _Parser, _UsageError, build_parser  # noqa: F401  재수출
from store.querybase import split_csv as _csv


def _emit(obj: dict) -> int:
    unavailable = (isinstance(obj, dict) and
                   ("reachable store" in str(obj.get("error") or "") or
                    "reachable store" in str(obj.get("note") or "")))
    if unavailable:
        from store.embedded_backend import EmbeddedBackend
        reason = str(EmbeddedBackend.last_open_error or "")
        if "lock" in reason.lower() or "another process" in reason.lower():
            obj = {"kind": "error", "executed": False,
                   "error": {"code": "store_in_use", "message": "store is in use"}}
    return cli_output.emit(obj)


def _write_role_export(result: dict, out_dir: str) -> dict:
    import base64
    from pathlib import Path
    rel = Path(result.get("path") or result["filename"])
    if rel.is_absolute() or ".." in rel.parts:
        return {"kind": "role_export", "executed": False, "error": "invalid export path"}
    target = Path(out_dir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    data = (base64.b64decode(result["content"]) if result.get("encoding") == "base64"
            else str(result["content"]).encode("utf-8"))
    companion = result.get("companion") if isinstance(result.get("companion"), dict) else None
    extra = Path(str((companion or {}).get("filename") or ""))
    if companion and (extra.is_absolute() or ".." in extra.parts or len(extra.parts) != 1):
        return {"kind": "role_export", "executed": False, "error": "invalid export path"}
    target.write_bytes(data)
    written = {}
    if companion:
        side = Path(out_dir) / extra
        side.write_bytes(str(companion.get("content") or "").encode("utf-8"))
        written = {"companion_written": str(side)}
    return {"kind": "role_export", "executed": True, "id": result.get("id"), "format": result.get("format"),
            "written": str(target), **written, "bytes": len(data), "content_hash": result.get("content_hash"),
            "rev": result.get("rev"), "hash": result.get("hash")}


def _error_format(argv: list[str]) -> str | None:
    fmt = None
    for i, token in enumerate(argv):
        if token == "--":
            break
        if token == "--json":
            fmt = "json"
        elif token == "--format" and i + 1 < len(argv):
            if argv[i + 1] in ("human", "json", "ndjson"):
                fmt = argv[i + 1]
        elif token.startswith("--format="):
            if token.partition("=")[2] in ("human", "json", "ndjson"):
                fmt = token.partition("=")[2]
    return fmt


_ROOT_VALUE_OPTIONS = frozenset({"--target", "--space", "--format"})


def _verb_index(argv: list[str]) -> int | None:
    i = 0
    while i < len(argv):
        token = argv[i]
        if token in _ROOT_VALUE_OPTIONS:
            i += 2
            continue
        if token.startswith("-"):
            i += 1
            continue
        return i
    return None


def _expand_merge(argv: list[str]) -> list[str]:
    at = _verb_index(argv)
    if at is not None and argv[at] == "merge" and at + 1 < len(argv) and argv[at + 1] not in {
            "nodes", "candidates", "reject", "rejections", "--help", "-h"}:
        return argv[:at + 1] + ["nodes"] + argv[at + 1:]
    return argv


_PART_VERBS = {"ls", "list", "get", "--help", "-h"}


def _expand_part(argv: list[str]) -> list[str]:
    at = _verb_index(argv)
    if at is None or argv[at] not in ("procedure", "policy"):
        return argv
    rest = argv[at + 1:]
    if not rest or (rest[0].startswith("-") and rest[0] not in _PART_VERBS):
        return argv[:at + 1] + ["ls"] + rest
    if rest[0] not in _PART_VERBS:
        return argv[:at + 1] + ["get"] + rest
    return argv


def _main(argv: list[str] | None = None) -> int:
    argv = _expand_part(_expand_merge(list(sys.argv[1:] if argv is None else argv)))
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            try:
                _s.reconfigure(encoding="utf-8", errors="backslashreplace")
            except Exception:
                pass
    if hasattr(sys.stdin, "reconfigure"):
        try:
            sys.stdin.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = build_parser()
    args = ap.parse_args(argv)
    command = args.cmd
    for name in ("doccmd", "gmcmd", "mcpcmd", "nodecmd", "edgecmd", "mergecmd", "refscmd", "rolecmd", "hostcmd",
                 "gatecmd", "shimcmd", "storagecmd", "importcmd", "topiccmd"):
        if getattr(args, name, None):
            command += " " + getattr(args, name)
    cli_output.configure(args.console_format, command)
    from store import diagnostics
    diagnostics.configure(args.debug or os.environ.get("VINC_DEBUG") == "1")
    if getattr(args, "timeout", None) is not None:
        from . import remote_client
        remote_client.configure_timeout(args.timeout)
    cli_output.chosen_format()
    from . import cli_target

    if args.cmd == "refs":
        return cli_admin.run_refs(args)

    if args.cmd == "host":
        from . import cli_hosts
        result, exit_code = cli_hosts.run_host(args)
        rendered = _emit(result)
        return exit_code if exit_code is not None else rendered

    if args.cmd == "import" and getattr(args, "importcmd", None) == "markdown":
        from . import vault_import
        return vault_import.run_cli(args, _emit)

    if args.cmd == "import" and getattr(args, "importcmd", None) == "graph":
        from . import graph_import
        return graph_import.run_cli(args, _emit)

    if args.cmd not in cli_target.TOOL_CMDS:
        try:
            target = cli_target.resolve_target(args.target)
        except ValueError as exc:
            return cli_output.usage_error(str(exc))
        if cli_target.local_only(args) and target == "account":
            return cli_output.usage_error(f"{command} is local only; pass --target local")
        if target == "local" and args.space and args.space.strip().lower() != "personal":
            return cli_output.usage_error("--space requires --target account")
    else:
        try:
            target = cli_target.resolve_target(args.target)
        except ValueError as exc:
            return cli_output.usage_error(str(exc))
        if target == "local" and args.space and args.space.strip().lower() != "personal":
            return cli_output.usage_error("--space requires --target account")
        space = cli_target.resolve_space(args.space) if target == "account" else "personal"
        if args.cmd == "events" and args.eventscmd:
            from .cli_events import tail

            def _call():
                if target == "account":
                    from .cli_account import run as run_account
                    return run_account(args, space=space)
                from .cli_tools import run as run_local
                return run_local(args)
            return tail(args, _call, _emit)
        if args.cmd == "role" and args.rolecmd in ("sync", "resolve", "migrate", "rules"):
            from .cli_hosts import run_role
            result, exit_code = run_role(args, target=target, space=space)
        elif args.cmd == "gate":
            from .cli_gate import run as run_gate
            result, exit_code = run_gate(args, target=target, space=space)
        elif args.cmd == "shim":
            from .cli_shims import run as run_shim
            result, exit_code = run_shim(args, target=target, space=space)
        elif target == "account":
            from .cli_account import run as run_tool
            result, exit_code = run_tool(args, space=space)
        else:
            from .cli_tools import run as run_tool
            result, exit_code = run_tool(args)
        if result is None:
            return exit_code or 2
        if (args.cmd == "role" and args.rolecmd == "export" and getattr(args, "out", None)
                and isinstance(result, dict) and result.get("executed") and result.get("content") is not None):
            result = _write_role_export(result, args.out)
        if (args.cmd == "topic" and args.topiccmd == "export" and isinstance(result, dict)):
            from . import cli_tokens
            result = cli_tokens.finish(result, args)
        if (args.cmd == "topic" and args.topiccmd == "import" and isinstance(result, dict)):
            from . import cli_tokens
            result = cli_tokens.refusal_text(result)
        exact = ("Node" if args.cmd == "node" and args.nodecmd == "get" else
                 "Node" if args.cmd == "edges" and args.id is not None else
                 "Role" if args.cmd == "role" else
                 args.cmd.capitalize() if args.cmd in ("procedure", "policy") and args.partcmd == "get" else None)
        if (exact and isinstance(result, dict)
                and result.get("executed") is not False and result.get("found") is False):
            result = {**result, "error": {"code": "not_found",
                                         "message": f"{exact} not found: {args.id}"}}
        if args.cmd == "whoami" and isinstance(result, dict) and not result.get("error"):
            from .remote_client import api_key
            key = api_key() or ""
            result = {**result, "target": target,
                      "key_scope": ("local" if target == "local" else
                                    "read" if key.startswith("vinc_ro_") else "full")}
        rendered = _emit(result)
        return exit_code if exit_code is not None else rendered

    from .cli_transport import request_if_attached
    attached = request_if_attached(args, stdin=sys.stdin)
    if attached is not None:
        return _emit(attached)

    handler = _DEVICE_VERBS.get(args.cmd)
    if handler is not None:
        return handler(args)
    return 2


def _run_schema(args) -> int:
    from store import schema_file
    if args.schemacmd == "write":
        return _emit({"kind": "schema.write", "executed": True, "source": str(schema_file.PATH),
                      "paths": schema_file.write()})
    from store.backend import open_store as _open
    from store.config import load_config as _load
    _st = _open(_load())
    if _st is None:
        return _emit({"kind": "schema.check", "executed": False, "error": "no reachable store"})
    try:
        out = schema_file.check(_st)
    finally:
        _st.close()
    _emit(out)
    return 0 if out["ok"] else 1


def _run_domain_backfill(args) -> int:
    from engines import domain_hierarchy as _dh
    from store.backend import open_store as _open
    from store.config import load_config as _load
    pairs: dict[str, str] = {}
    for spec in (args.rename or []):
        if "=" not in spec:
            return _emit({"kind": "domain.backfill", "executed": False,
                          "error": f"--rename needs OLD=NEW, got {spec!r}"})
        old, new = spec.split("=", 1)
        pairs[old.strip()] = new.strip()
    _st = _open(_load())
    if _st is None:
        return _emit({"kind": "domain.backfill", "executed": False,
                      "error": "no reachable store"})
    try:
        if args.dry_run:
            seen: dict[str, int] = {}
            for lbl, pk in _dh.DOMAIN_LABELS.items():
                w = "WHERE n.domain IS NOT NULL AND n.domain <> ''"
                p: dict = {}
                if args.owner:
                    w += " AND n.owner_id = $owner"
                    p["owner"] = args.owner
                for r in _st.run(f"MATCH (n:{lbl}) {w} RETURN n.domain AS d", p) or []:
                    cur = r.get("d") or ""
                    tgt = _dh.normalize(pairs.get(cur, cur))
                    seen[f"{cur} -> {tgt}"] = seen.get(f"{cur} -> {tgt}", 0) + 1
            return _emit({"kind": "domain.backfill", "executed": True,
                          "dry_run": True, "would_link": sum(seen.values()),
                          "moves": dict(sorted(seen.items()))})
        res = _dh.backfill(_st, owner=args.owner, rename=pairs)
        return _emit({"kind": "domain.backfill", "executed": True, **res})
    finally:
        _st.close()


def _run_learner(args) -> int:
    from . import query as q
    return _emit(q.learner_model(owner=args.owner))


def _run_graph(args) -> int:
    from . import query as q
    return _emit(q.graph(owner=args.owner, domain=args.domain))


def _run_pin(args) -> int:
    from . import preference as pref
    return _emit(pref.pin(args.episode, pinned=not args.off, owner=args.owner))


def _run_tag(args) -> int:
    from . import preference as pref
    return _emit(pref.tag(args.episode, _csv(args.tags) or [], owner=args.owner))


def _run_touch(args) -> int:
    from . import preference as pref
    return _emit(pref.touch(args.episode, now=args.now, owner=args.owner))


def _run_activate(args) -> int:
    from . import activate as act
    return _emit(act.activate(args.query, owner=args.owner, domain=args.domain, tenant=args.tenant,
                              workspace=args.workspace, tags=_csv(args.tags),
                              rank=args.rank, limit=args.limit, include_model=not args.no_model,
                              generated_at=args.now, out_dir=args.out))


def _run_export(args) -> int:
    from . import export as export_module
    return _emit(export_module.export_store(args))


def _run_plan(args) -> int:
    from . import query as q
    if args.plankind == "recall":
        plan = q.recall_plan(args.query)
    elif args.plankind == "search":
        return _emit({"kind": "search", "arms": ["fulltext(BM25)", "vector(주입 시)"],
                      "fusion": "RRF(k=60)", "note": "store 메서드 경유 — 단일 Cypher 아님"})
    else:
        plan = q.decide_plan(args.topic)
    return _emit(plan.to_dict())


def _run_share(args) -> int:
    from . import share
    pack = share.build_share_pack(owner=args.owner, domain=args.domain,
                                  tags=_csv(args.tags), seed=args.seed, depth=args.depth,
                                  include_records=not args.no_records)
    if pack.get("executed"):
        from . import packfile
        size = packfile.write_file(args.out, pack)
        return _emit({"out": args.out, "bytes": size, "manifest": pack["manifest"]})
    return _emit(pack)


def _run_import(args) -> int:
    from . import share, packfile
    if not args.pack or not args.owner:
        return cli_output.usage_error(
            "import needs --pack and --owner, or use `import markdown <folder>` or `import graph <folder>`")
    pack = packfile.read_file(args.pack)
    if getattr(args, "bulk", False):
        from .bulk_import import bulk_import_fragment
        from store.config import load_config, resolve_data_dir
        from store.backend import open_store
        store = open_store(load_config({"data_dir": resolve_data_dir(getattr(args, "data", None), create=True)}))
        if store is None:
            return _emit({"error": "no reachable store — bulk import unavailable"})
        try:
            if hasattr(store, "migrate"):
                store.migrate(dim=int(getattr(store, "embed_dim", 1024) or 1024))
            frag = {"nodes": list(pack.get("nodes") or []), "edges": list(pack.get("edges") or [])}
            if pack.get("theme_id"):
                frag["theme_id"] = pack["theme_id"]
            res = bulk_import_fragment(
                frag,
                store=store,
                owner=args.owner,
                strict_empty=bool(getattr(args, "strict_empty", False)),
                relink=bool(getattr(args, "relink", False)),
                relink_entities=bool(getattr(args, "relink_entities", False)),
            )
            if getattr(args, "mirror", False):
                from .bulk_mirror import bulk_fill_mirror
                res["mirror"] = bulk_fill_mirror(
                    store,
                    owner=args.owner,
                    model=getattr(args, "mirror_model", None),
                    onnx_path=getattr(args, "mirror_onnx", None),
                    include_colbert=not bool(getattr(args, "no_colbert", False)),
                    batch_size=int(getattr(args, "mirror_batch", 32) or 32),
                    threads=int(getattr(args, "mirror_threads", 4) or 4),
                )
            return _emit(res)
        finally:
            store.close()
    from .import_plan import cli_mode
    return _emit(share.import_share_pack(pack, owner=args.owner, mode=cli_mode(args), landed=True))


def _run_storage(args) -> int:
    from . import cli_storage
    return cli_storage.run(args, _emit)


def _run_selfhost(args) -> int:
    from . import cli_selfhost
    return cli_selfhost.run(args)


def _run_backup(args) -> int:
    from .backup import make_backup
    from store.config import load_config, resolve_data_dir
    from store.backend import open_store
    store = open_store(load_config({"data_dir": resolve_data_dir(args.data, create=False)}))
    if store is None:
        return _emit({"error": "no reachable store (드라이버 미설치/락) — 백업 불가"})
    try:
        return _emit(make_backup(store, args.out, packs_dir=args.packs,
                                 profile_path=args.profile))
    finally:
        store.close()


def _run_onboard(args) -> int:
    from . import auth
    passphrase = args.passphrase
    if passphrase is None:
        import getpass
        passphrase = getpass.getpass("passphrase: ")
    return _emit(auth.create_profile(passphrase, path=args.profile, force=args.force))


_DEVICE_VERBS = {
    "domain-backfill": _run_domain_backfill,
    "schema": _run_schema,
    "learner": _run_learner,
    "graph": _run_graph,
    "pin": _run_pin,
    "tag": _run_tag,
    "touch": _run_touch,
    "activate": _run_activate,
    "export": _run_export,
    "plan": _run_plan,
    "share": _run_share,
    "import": _run_import,
    "migrate-dim": cli_admin.run_migrate_dim,
    "migrate-lex": cli_admin.run_migrate_lex,
    "migrate-body-mentions": cli_admin.run_migrate_body_mentions,
    "migrate-starter-roles": cli_admin.run_migrate_starter_roles,
    "migrate-identifiers": cli_admin.run_migrate_identifiers,
    "store-rebuild": cli_admin.run_store_rebuild,
    "store-probe": cli_admin.run_store_probe,
    "storage": _run_storage,
    "selfhost": _run_selfhost,
    "serve": cli_admin.run_serve,
    "backup": _run_backup,
    "graph-md": cli_admin.run_graph_md,
    "mcp": cli_admin.run_mcp,
    "onboard": _run_onboard,
}


def main(argv: list[str] | None = None) -> int:
    from store import diagnostics
    diagnostics.configure(False)
    cli_output.configure(None, "")
    backend_module = sys.modules.get("store.embedded_backend")
    if backend_module is not None:
        backend_module.EmbeddedBackend.last_open_error = ""
    from store.open_diagnostics import emit_open_failure
    diagnostic_token = emit_open_failure.set(
        "--debug" in (argv if argv is not None else sys.argv[1:]) or os.environ.get("VINC_DEBUG") == "1")
    try:
        return _main(argv)
    except _UsageError as exc:
        cli_output.configure(_error_format(argv if argv is not None else sys.argv[1:]), "")
        try:
            cli_output.chosen_format()
        except ValueError:
            cli_output.configure("human", "")
        return cli_output.usage_error(str(exc))
    except ValueError as exc:
        if str(exc).startswith("VINC_FORMAT must"):
            cli_output.configure("human", "")
            return cli_output.usage_error(str(exc))
        return cli_output.internal_error(exc, debug="--debug" in (argv or sys.argv[1:]))
    except SystemExit as exc:
        if exc.code is None or isinstance(exc.code, int):
            return int(exc.code or 0)
        return cli_output.internal_error(exc)
    except Exception as exc:  # noqa: BLE001 — CLI 오류 경계를 한 곳에 둔다.
        return cli_output.internal_error(exc, debug="--debug" in (argv or sys.argv[1:]))
    finally:
        diagnostics.configure(False)
        emit_open_failure.reset(diagnostic_token)


def _serve_http_kwargs(args) -> dict:
    from vinc_mcp.oauth import OAuthGate
    static = args.auth_token or os.environ.get("VINC_MCP_TOKEN") or None
    gate = None
    if args.oauth:
        from vinc_mcp.hub_state import Store, resolve_state_dir
        issuer = args.issuer or f"http://{args.host}:{args.port}"
        try:
            store = Store(os.path.join(resolve_state_dir(), "oauth.db"))
        except Exception as exc:   # noqa: BLE001 — 강등이 요점
            print(f"[mcp] 상태 저장소를 열지 못했다 — 인메모리로 강등한다: "
                  f"{type(exc).__name__}: {exc}", file=sys.stderr)
            print("[mcp] 재시작하면 커넥터 재인가가 필요하다. "
                  "경로가 네트워크 마운트가 아닌지 확인할 것.", file=sys.stderr)
            store = Store(":memory:", snapshot=None)
        st = store.health()
        print(f"[mcp] oauth state: {st['path']} · journal={st['journal_mode']} "
              f"· snapshot={st['snapshot'] or '(none)'} [{st['snapshot_state']}]"
              + (f" — {st['snapshot_error']}" if st.get("snapshot_error") else ""),
              file=sys.stderr)
        gate = OAuthGate(issuer, os.environ.get("VINC_OAUTH_ADMIN_KEY"), store=store)
    from vinc_mcp import entitlement
    vk = entitlement.verify_key if entitlement.enabled() else None
    vm = entitlement.verify_member if entitlement.enabled() else None
    from vinc_mcp import community
    vc = community.resolve if entitlement.enabled() else None
    cw = community.write if entitlement.enabled() else None
    cr = community.read if entitlement.enabled() else None
    quota_cfg = None
    from vinc_mcp import selfhost
    selfhost.check()
    if os.environ.get("VINC_QUOTA") == "on" and not selfhost.enabled():
        quota_cfg = {
            "free_limit": int(os.environ.get("VINC_FREE_DAILY_LIMIT", "300")),
            "burst_per_minute": int(os.environ.get("VINC_BURST_PER_MINUTE", "60")),
            "exempt_owners": frozenset(
                o.strip() for o in
                os.environ.get("VINC_QUOTA_EXEMPT_OWNERS", "").split(",") if o.strip()),
        }
    free_cap = None
    from vinc_mcp import edverify as _ev
    seed_raw = None if selfhost.enabled() else os.environ.get("VINC_MCP_ED25519_SEED")
    acct_raw = None if selfhost.enabled() else os.environ.get("VINC_ACCOUNT_PUBLIC_KEY")
    return dict(
        static_token=static, oauth=gate, verify_key=vk, verify_member=vm,
        verify_community=vc, community_write=cw, community_read=cr,
        quota_config=quota_cfg,
        mcp_seed=_ev.load_seed(seed_raw) if seed_raw else None,
        account_public=_ev.load_public(acct_raw) if acct_raw else None,
        connect_url=None if selfhost.enabled()
        else os.environ.get("VINC_CONNECT_URL") or "https://vincs.io/connect",
        free_max_domains=free_cap)


if __name__ == "__main__":
    sys.exit(main())
