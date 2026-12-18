# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import sys

from . import cli_output


def _emit(obj: dict) -> int:
    from .cli import _emit as emit
    return emit(obj)


def _serve_http_kwargs(args) -> dict:
    from .cli import _serve_http_kwargs as build
    return build(args)


def run_refs(args) -> int:
    from . import cli_target
    from store import diagnostics
    space = cli_target.resolve_space(args.space)
    from . import refs
    roots = args.roots or [os.getcwd()]
    manifest = args.manifest or os.path.join(roots[0], "scripts", "graph-refs.json")
    if any(not os.path.isdir(root) for root in roots):
        return cli_output.usage_error("--root must name an existing directory")
    if args.refscmd == "check":
        result = refs.offline_result(manifest=manifest, roots=roots)
        _emit(result)
        return result["status"]
    from . import remote_client
    from contextlib import redirect_stdout, redirect_stderr
    import io
    if not remote_client.api_key():
        result = {"error": {"code": "not_authenticated", "message":
                  "Set VINC_API_KEY to refresh graph citations.",
                  "request_id": "", "details": {}}}
        _emit(result)
        return 4
    def account_call(name, data):
        try:
            return remote_client.call(name, data, space=space)
        except remote_client.RemoteFailure as exc:
            if exc.result.get("error", {}).get("code") == "not_found":
                return {"found": False}
            if exc.exit_code == 5:
                return {"isError": True, "content": [{"type": "text", "text":
                        exc.result.get("error", {}).get("message", "unavailable")}]}
            raise
    try:
        progress = io.StringIO()
        with redirect_stdout(progress), redirect_stderr(progress):
            status = refs.refresh(
                manifest=manifest, root=roots[0],
                scan=lambda: refs.scan_roots(roots),
                fetch=lambda: refs.fetch_docs(call=account_call),
                verify=lambda ids, **kw: refs.verify_nodes(ids, call=account_call, **kw))
        if cli_output.chosen_format() == "human" and status == 0:
            sys.stderr.write(progress.getvalue())
        elif diagnostics.enabled():
            for line in progress.getvalue().splitlines():
                if line.startswith("vinc: debug "):
                    print(line, file=sys.stderr)
        return _emit({"kind": "refs.refresh", "executed": status == 0,
                      "manifest": manifest, "status": status})
    except remote_client.RemoteFailure as exc:
        _emit(exc.result)
        return exc.exit_code
    except SystemExit as exc:
        return cli_output.internal_error(exc)


def run_migrate_dim(args) -> int:
    from store.location import LocationError, env_location
    try:
        env_db = env_location()
    except LocationError:
        env_db = None
    if env_db is not None or os.environ.get("VINC_DATABASE_URI"):
        print("vinc: migrate-dim skipped: the store is a database (VINC_DATABASE_URI)",
              file=sys.stderr, flush=True)
        return 0
    from store import migrate, persistence
    from store.config import load_config, resolve_data_dir
    data_dir = resolve_data_dir(args.data)
    _restore = persistence.restore_newest(data_dir)
    if _restore not in ("off", "present"):
        print(f"vinc-migrate-dim: store restore — {_restore}", file=sys.stderr, flush=True)
    _fatal = persistence.restore_state_is_fatal(_restore)
    if _fatal:
        print(f"vinc-migrate-dim: 기동 중단 — {_fatal}", file=sys.stderr, flush=True)
        return 1
    cfg = load_config({"data_dir": data_dir})
    model = (os.environ.get("VINC_EMBED_MODEL") or "").strip() or cfg.embedding_model
    from . import docstore
    try:
        out = migrate.migrate_dim_if_needed(data_dir, model=model,
                                            target_dim=cfg.embedding_dim,
                                            requeue=docstore.switch_embed_model)
    except Exception as exc:                     # noqa: BLE001 — 사유를 전부 내보낸다
        print(f"vinc-migrate-dim: ⚠ 재구축 실패 — {type(exc).__name__}: {exc}",
              file=sys.stderr, flush=True)
        return 3
    print(json.dumps(out, ensure_ascii=False), flush=True)
    return 0


def run_migrate_lex(args) -> int:
    from store.backend import open_store
    from store.config import load_config
    store = open_store(load_config({"data_dir": args.data}))
    if store is None:
        print("vinc-migrate-lex: 스토어를 열 수 없다", file=sys.stderr, flush=True)
        return 1
    try:
        cfg = load_config({"data_dir": args.data})
        store.provision(dim=cfg.embedding_dim)
        before = store.run("MATCH (v:ChunkVec) RETURN count(v) AS c")[0]["c"]
        out = store.migrate_lex_index(batch=args.batch)
        after = store.run("MATCH (v:ChunkVec) RETURN count(v) AS c")[0]["c"]
        from store.lexical import lex_text
        empty = sum(1 for r in store.run(
            "MATCH (c:Chunk) WHERE coalesce(c.lex, '') = '' RETURN c.text AS t", raw=True)
            if lex_text(r.get("t") or ""))
        out.update(lex_ready=store.lex_ready(), vectors_before=before,
                   vectors_after=after, chunks_without_lex=empty)
    finally:
        store.close()
    print(json.dumps(out, ensure_ascii=False), flush=True)
    ok = out["lex_ready"] and out["vectors_before"] == out["vectors_after"]             and out["chunks_without_lex"] == 0
    return 0 if ok else 3


def run_migrate_body_mentions(args) -> int:
    from store import embedded_schema
    from store.backend import open_store
    from store.config import load_config
    store = open_store(load_config({"data_dir": args.data}))
    if store is None:
        return _emit({"kind": "migrate-body-mentions", "executed": False,
                      "error": "no reachable store"})
    try:
        out = embedded_schema.migrate_body_mentions(store, approved=args.approve)
    except ValueError as exc:
        return cli_output.usage_error(str(exc))
    finally:
        store.close()
    return _emit({"kind": "migrate-body-mentions", **out})


def run_migrate_starter_roles(args) -> int:
    from store.backend import open_store
    from store.config import load_config
    from . import starter_offer, starter_upgrade
    store = open_store(load_config({"data_dir": args.data}))
    if store is None:
        return _emit({"kind": starter_upgrade.KIND, "executed": False, "error": "no reachable store"})
    try:
        if args.pack:
            ids = [i.strip() for i in args.ids.split(",") if i.strip()] if args.ids else None
            out = starter_offer.run(store, apply=args.apply, owner=args.owner, ids=ids,
                                    include_new=args.include_new)
        else:
            out = starter_upgrade.run(store, apply=args.apply, owner=args.owner)
    except starter_upgrade.KeyModeMismatch as exc:
        return cli_output.usage_error(str(exc))
    finally:
        store.close()
    return _emit(out)


def run_migrate_identifiers(args) -> int:
    from store import identifiers as ididx
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config({"data_dir": args.data})
    store = open_store(cfg)
    if store is None:
        return _emit({"kind": "migrate-identifiers", "executed": False, "error": "no reachable store"})
    try:
        store.provision(dim=cfg.embedding_dim)
        out = ididx.backfill_identifiers(store, owner=args.owner, apply=bool(args.apply and not args.dry_run))
    finally:
        store.close()
    return _emit(out)


def run_store_rebuild(args) -> int:
    from store import migrate
    from store.backend import open_store
    from store.config import load_config
    from . import docstore
    return migrate._main_rebuild(args, open_store, load_config,
                                 requeue=docstore.switch_embed_model)


def run_store_probe(args) -> int:
    from store.backend import open_store
    from store.config import load_config
    from store.wal_guard import PROBE_RAISED
    store = open_store(load_config({"data_dir": args.data}))
    if store is None:
        return PROBE_RAISED
    store.close()
    return 0


def run_serve(args) -> int:
    inherited_token = os.environ.pop("VINC_SIDECAR_TOKEN", None)
    session_token = args.token or inherited_token or None
    from . import server
    from store.config import app_store_config
    from store.location import take_secret
    from store import persistence
    secret = take_secret()
    if secret is None and not args.data:
        from .cli_storage import current_secret
        secret = current_secret()
    cfg = app_store_config(args.data, secret=secret)
    data_dir = cfg.data_dir or ""
    _restore = persistence.restore_newest(data_dir) if data_dir else "off"
    if _restore not in ("off", "present"):
        print(f"vinc: store restore — {_restore}", file=sys.stderr, flush=True)
    _fatal = persistence.restore_state_is_fatal(_restore)
    if _fatal:
        print(f"vinc: 기동 중단 — {_fatal}", file=sys.stderr, flush=True)
        return 1
    packs = args.packs
    pinned = bool(args.data or os.environ.get("MEMORY_DATA_DIR"))
    if packs is None:
        if not pinned:
            from store.config import vinc_home
            packs = str(vinc_home() / "packs")
        elif data_dir.endswith(os.sep.join((".vinc", "db"))):
            packs = os.path.join(os.path.dirname(data_dir), "packs")
    server.serve(cfg,
                 host=args.host, port=args.port, parent_pid=args.parent_pid,
                 token=session_token, packs_dir=packs, profile_path=args.profile,
                 data_pinned=pinned)
    return 0


def _remote_domain_store(rows: list[dict]):
    class _Store:
        def run(self, *_args, **_kw):
            out = []
            for row in rows:
                dom = row.get("domain")
                if not dom:
                    continue
                if any(k in row for k in ("episodes", "concepts", "records", "decisions", "entities")):
                    for kind in ("episodes", "concepts", "records", "decisions", "entities"):
                        n = int(row.get(kind) or 0)
                        if n:
                            out.append({"domain": dom, "n": n, "kind": kind})
                else:
                    out.append({"domain": dom, "n": int(row.get("total") or 0), "kind": "concepts"})
            return out

        def close(self):
            pass

    return _Store()


def run_graph_md(args) -> int:
    from . import cli_target, graphmd
    from datetime import date
    from store.config import load_config, resolve_data_dir
    from store.backend import open_store

    target = cli_target.resolve_target(getattr(args, "target", None))
    if target == "account" and args.gmcmd == "check":
        from . import remote_client
        space = cli_target.resolve_space(getattr(args, "space", None))
        try:
            if args.doc:
                got = remote_client.call("vinc_conventions", {}, space=space)
                text = got.get("text") or ""
            elif args.file:
                with open(args.file, encoding="utf-8") as fh:
                    text = fh.read()
            else:
                return _emit({"error": "pass --file or --doc"})
            remote_store = None
            if not args.no_store:
                doms = remote_client.call("vinc_domains", {}, space=space)
                remote_store = _remote_domain_store(doms.get("rows") or [])
            res = graphmd.check(text, store=remote_store)
            _emit(res)
            return int(res["exit_code"])
        except remote_client.RemoteFailure as exc:
            _emit(exc.result)
            return exc.exit_code

    want_store = args.doc or not (args.gmcmd == "check" and args.no_store)
    store = None
    cfg = None
    if want_store:
        cfg = load_config({"data_dir": resolve_data_dir(args.data, create=bool(args.doc))})
        store = open_store(cfg)
        if store is None:
            if args.gmcmd == "build":
                return _emit({"error": "no reachable store (드라이버 미설치/락) — "
                                       "생성 구역을 채울 수 없다"})
        else:
            store.provision(dim=cfg.embedding_dim)
    try:
        if args.doc and not args.owner:
            return _emit({"error": "--doc needs --owner — 정본은 무소유로 두지 않는다(SEC-1)"})
        if args.gmcmd == "build":
            from . import docstore
            existing = None
            path = args.file
            if args.doc:
                conv_id = docstore.resolve_conventions_doc_id(store, args.owner)
                got = docstore.get_doc(store, conv_id, owner=args.owner)
                existing = got.get("text") if got.get("executed") else None
            elif path and os.path.exists(path):
                with open(path, encoding="utf-8") as fh:
                    existing = fh.read()
            res = graphmd.build(store, owner=args.owner,
                                existing=existing, lang=args.lang,
                                day=date.today().isoformat())
            if not res.get("executed"):
                return _emit(res)
            slim = {k: v for k, v in res.items() if k != "text"}
            if args.doc:
                put = docstore.put_doc(store, owner=args.owner, text=res["text"],
                                       doc_id=conv_id,
                                       title="GRAPH.md", origin=graphmd.CONVENTIONS_ORIGIN)
                return _emit(slim | {"doc": put})
            out = args.out or (path if existing is not None else None)
            if out:
                with open(out, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(res["text"])
                return _emit(slim | {"out": out})
            sys.stdout.write(res["text"])
            return 0
        if args.gmcmd == "check":
            if args.doc:
                from . import docstore
                got = docstore.get_doc(
                    store, docstore.resolve_conventions_doc_id(store, args.owner),
                    owner=args.owner)
                if not got.get("executed"):
                    return _emit({"error": "no conventions document in this store "
                                           "(run `graph-md build --doc` first)"})
                text = got.get("text") or ""
            elif args.file:
                with open(args.file, encoding="utf-8") as fh:
                    text = fh.read()
            else:
                return _emit({"error": "pass --file or --doc"})
            res = graphmd.check(text, store=store, owner=args.owner)
            _emit(res)
            return int(res["exit_code"])
    finally:
        if store is not None:
            store.close()
    return 2


def run_mcp(args) -> int:
    if args.mcpcmd == "install":
        from vinc_mcp.install import install
        return _emit(install(args.client, config_path_override=args.config_path))
    if args.mcpcmd == "uninstall":
        from vinc_mcp.install import uninstall
        return _emit(uninstall(args.client, config_path_override=args.config_path))
    if args.mcpcmd == "repair":
        from vinc_mcp.install import repair
        return _emit(repair())
    if args.mcpcmd == "manual":
        from vinc_mcp.install import manual_entry
        return _emit(manual_entry())
    if args.mcpcmd == "serve":
        from vinc_mcp.proxy import serve_remote, wants_account_mode
        if wants_account_mode(base=args.base, token=args.token, owner=args.owner):
            from vinc_mcp import keychain
            return serve_remote(os.environ.get("VINC_REMOTE_MCP_TOKEN")
                                or keychain.read(keychain.MCP_KEY) or "")
    from vinc_mcp.bridge import Bridge
    bridge = Bridge(base=args.base, token=args.token, owner=args.owner)
    from store.envflag import truthy
    held = args.mcpcmd == "serve-http" and truthy(os.environ.get("VINC_MCP_HOLD"))
    if not held:
        bridge.ensure(spawn=not args.no_spawn)
    if args.mcpcmd == "serve":
        from vinc_mcp.stdio import serve as serve_stdio
        return serve_stdio(bridge)
    if args.mcpcmd == "serve-http":
        from vinc_mcp.http_server import serve_http, serve_http_held
        if held:
            def _build():
                bridge.ensure(spawn=False, wait=5.0)
                return _serve_http_kwargs(args)
            return serve_http_held(bridge, _build, host=args.host, port=args.port)
        return serve_http(bridge, host=args.host, port=args.port, **_serve_http_kwargs(args))
    return 2
