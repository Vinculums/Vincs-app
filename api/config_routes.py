# -*- coding: utf-8 -*-
from __future__ import annotations

import os

from store import config as store_config
from store import migrate
from store.config import load_config
from store.envflag import truthy
from store.location import (AccountLocation, DatabaseLocation, FolderLocation, LocationError,
                            env_location, parse_database, parse_location, read_location)
from store.neo4j_backend import BLOCKING_RISKS

from . import localmode
from . import sync


def _check_database(body: dict) -> tuple[dict | None, dict | None]:
    try:
        loc = parse_database({**{k: body.get(k) for k in ("uri", "database", "user")},
                              "secret_ref": "check"})
    except LocationError as exc:
        return None, {"error": "bad_location", "note": str(exc)}
    password = body.get("password")
    if not isinstance(password, str) or not password:
        return None, {"error": "missing field: password"}
    from store.neo4j_backend import inspect_database
    return inspect_database(loc.uri, user=loc.user, password=password, database=loc.database), None


_PINNED_NOTE = "this process was started with a fixed data path (--data or MEMORY_DATA_DIR)"


def pinned(extra: str = "") -> tuple[int, dict]:
    return 409, {"error": "pinned", "note": _PINNED_NOTE + extra}


def database_gate(check: dict, body: dict, *, writer_lease: bool = False) -> tuple[int, dict] | None:
    if not check["ok"]:
        return 400, {"error": check["problem"], "check": check}
    blocking = [r for r in check["risks"] if r in BLOCKING_RISKS]
    if blocking:
        return 400, {"error": blocking[0], "check": check}
    if writer_lease and (check.get("writer_lease") or {}).get("active"):
        return 409, {"error": "another_writer", "check": check,
                     "note": "another Vinc process is writing to this database"}
    if check["risks"] and not truthy(body.get("accept_risk")):
        return 409, {"error": "risky_database", "check": check}
    return None


def config_view(app) -> dict:
    home = store_config.vinc_home()
    conf = store_config.read_local_config(home)
    cur = getattr(app.cfg, "data_dir", None)
    pinned = app._data_pinned()
    want = store_config.resolve_data_dir(create=False)
    mode = conf.get("mode")
    location, location_error, source = None, None, "settings"
    try:
        location = env_location()
        if location is not None:
            source = "environment"
        else:
            location = read_location(conf)
    except LocationError as exc:
        location_error = str(exc)
    opened_db = (getattr(app.cfg, "backend", "") == "neo4j"
                 and dict(getattr(app.cfg, "database", None) or {}))
    if pinned:
        restart = False
    elif isinstance(location, DatabaseLocation):
        want_db = {"uri": location.uri, "database": location.database, "user": location.user}
        restart = opened_db != want_db
    elif opened_db:
        restart = True
    else:
        restart = bool(cur) and os.path.abspath(want) != os.path.abspath(cur)
    return {
        "executed": True,
        "mode": "local" if mode == "database" else mode if mode in ("account", "local") else None,
        "mode_chosen": conf.get("mode_chosen") is True,
        "data_path": conf.get("data_path") or None,
        "data_file": cur,
        "default_folder": str(home),
        "suggested_folder": localmode.suggested_folder(home),
        "pinned": pinned,
        "restart_needed": restart,
        "store_open": app.store is not None,
        "location": location.to_dict() if location is not None else None,
        "location_error": location_error,
        "location_source": source,
        "engine": getattr(app.store, "driver_name", None) if app.store is not None else None,
    }


def read_config(app, p):
    return 200, app._config_view()


def read_config_inspect(app, p):
    return 200, {"executed": True, **localmode.inspect_folder(str(p.get("path") or ""))}


def write_config_inspect_database(app, body):
    check, err = _check_database(body)
    if err:
        return 400, err
    return 200, {"executed": True, **check}


def write_config(app, body):
    updates: dict = {}
    info = None
    check = None
    if "location" in body:
        if any(k in body for k in ("mode", "data_path")):
            return 400, {"error": "send location alone, not with mode or data_path"}
        try:
            loc = parse_location(body["location"])
        except LocationError as exc:
            return 400, {"error": "bad_location", "note": str(exc)}
        if isinstance(loc, DatabaseLocation):
            if app._data_pinned():
                return pinned()
            check, err = _check_database({**loc.to_dict(), "password": body.get("password")})
            if err:
                return 400, err
            gate = database_gate(check, body)
            if gate:
                return gate
            d = loc.to_dict()
            d.pop("kind")
            updates.update({"mode": "database", "database": d})
        elif isinstance(loc, AccountLocation):
            updates["mode"] = "account"
        else:
            body = {**body, "mode": "local", "data_path": loc.path or ""}
    if "mode" in body:
        mode = body.get("mode")
        if mode not in ("account", "local"):
            return 400, {"error": "mode must be 'account' or 'local'"}
        updates["mode"] = mode
    if "mode_chosen" in body:
        if not isinstance(body.get("mode_chosen"), bool):
            return 400, {"error": "mode_chosen must be true or false"}
        updates["mode_chosen"] = body["mode_chosen"]
    if "data_path" in body:
        if app._data_pinned():
            return pinned()
        raw = body.get("data_path")
        if raw in (None, ""):
            updates["data_path"] = None
        else:
            info = localmode.inspect_folder(str(raw))
            if not info["ok"]:
                return 400, {"error": info["problem"], "inspect": info}
            if info["risks"] and not truthy(body.get("accept_risk")):
                return 409, {"error": "risky_folder", "inspect": info}
            try:
                os.makedirs(info["path"], exist_ok=True)
            except OSError as exc:
                return 400, {"error": "not_writable", "inspect": info,
                             "note": f"{type(exc).__name__}: {exc}"}
            home = store_config.vinc_home()
            same = os.path.normcase(os.path.abspath(info["path"])) \
                == os.path.normcase(os.path.abspath(str(home)))
            updates["data_path"] = None if same else info["path"]
    if not updates:
        return 400, {"error": "nothing to change (mode, mode_chosen, data_path)"}
    store_config.write_local_config(updates)
    view = app._config_view()
    if info is not None:
        view["inspect"] = info
    if check is not None:
        view["check"] = check
    return 200, view


def submit_config_move(app, body):
    try:
        to = parse_location(body.get("to"))
    except LocationError as exc:
        return 400, {"error": "bad_location", "note": str(exc)}
    copy_only = app._data_pinned()
    if copy_only and not (isinstance(to, DatabaseLocation) and body.get("from") is None):
        return pinned("; it can only copy its graph to a database")
    source = body.get("from")
    if source not in (None, "account"):
        return 400, {"error": "from must be omitted (this store) or 'account'"}
    if source == "account" and not isinstance(to, DatabaseLocation):
        return 400, {"error": "from account moves only to a database location"}
    if source == "account" and not body.get("token"):
        return 400, {"error": "missing field: token (member key)"}
    hub = None
    if source == "account":
        hub, refused = sync.trusted_hub(body.get("base"))
        if refused:
            return 400, refused
    if isinstance(to, DatabaseLocation):
        check, err = _check_database({**to.to_dict(), "password": body.get("password")})
        if err:
            return 400, err
        gate = database_gate(check, body, writer_lease=True)
        if gate:
            return gate
        password = body["password"]
        run = lambda: app._move_to_database(to, password, source=source, body=body,  # noqa: E731
                                            copy_only=copy_only, hub=hub)
    elif isinstance(to, FolderLocation):
        info = localmode.inspect_folder(to.path or str(store_config.vinc_home()))
        if not info["ok"]:
            return 400, {"error": info["problem"], "inspect": info}
        target = os.path.join(info["path"], "db")
        cur = getattr(app.cfg, "data_dir", None)
        if cur and os.path.normcase(os.path.abspath(cur)) == os.path.normcase(os.path.abspath(target)):
            return 409, {"error": "same_location", "inspect": info}
        if info["has_store"]:
            return 409, {"error": "folder_has_store", "inspect": info}
        if info["risks"] and not truthy(body.get("accept_risk")):
            return 409, {"error": "risky_folder", "inspect": info}
        run = lambda: app._move_to_folder(to, info, target)  # noqa: E731
    else:
        return 400, {"error": "move to the account with /sync/push-all"}
    if source is None and app.store is None:
        from .server import store_unavailable
        return 503, {"executed": False, **store_unavailable()}
    return app._submit_move("config:move", run)


def switch_to(app, updates: dict) -> dict:
    store_config.write_local_config({**updates, "mode_chosen": True})
    return app._config_view()


def move_to_database(app, to, password: str, *, source, body: dict,
                     copy_only: bool = False, hub: str | None = None) -> dict:
    from store.neo4j_backend import Neo4jBackend, installation_holder
    target = Neo4jBackend(to.uri, user=to.user, password=password, database=to.database,
                          holder=installation_holder(store_config.installation_id()))
    try:
        if target.read_only:
            return {"executed": False, "switched": False, "error": "another_writer",
                    "note": target.read_only_reason}
        if source == "account":
            target.provision(dim=app.cfg.embedding_dim)
            owner = body.get("owner") or "tenant:local"
            rep = sync.pull_everything(target, app.cfg, owner=owner,
                                       remote=sync.RemoteHTTP(body["token"],
                                                              hub or sync.configured_hub()))
        else:
            rep = migrate.copy_store(app.store, target, dim=app.cfg.embedding_dim)
    finally:
        target.close()
    d = to.to_dict()
    d.pop("kind")
    ok = int(rep.get("missing") or 0) == 0
    if copy_only:
        return {"executed": True, "switched": False, "copied": ok, "copy": rep,
                "next": ("set VINC_DATABASE_URI, VINC_DATABASE_NAME, VINC_DATABASE_USER and "
                         "VINC_DATABASE_SECRET for this database and restart the hub") if ok else None}
    view = app._switch_to({"mode": "database", "database": d}) if ok else None
    return {"executed": True, "switched": ok, "copy": rep, "config": view}


def move_to_folder(app, to, info: dict, target_file: str) -> dict:
    from store.backend import open_store
    os.makedirs(info["path"], exist_ok=True)
    dst = open_store(load_config({"data_dir": target_file}))
    if dst is None:
        from store.backend import last_open_error
        return {"executed": False, "switched": False, "error": "folder_store_unavailable",
                "note": last_open_error()}
    try:
        rep = migrate.copy_store(app.store, dst, dim=app.cfg.embedding_dim)
    finally:
        dst.close()
    home = store_config.vinc_home()
    same = os.path.normcase(os.path.abspath(info["path"])) == os.path.normcase(os.path.abspath(str(home)))
    ok = int(rep.get("missing") or 0) == 0
    view = app._switch_to({"mode": "local", "data_path": None if same else info["path"]}) if ok else None
    return {"executed": True, "switched": ok, "copy": rep, "config": view}


def submit_sync_push_all(app, body):
    token = body.get("token")
    if not token:
        return 400, {"error": "missing field: token (member key)"}
    owners = body.get("owners") or ["tenant:local", "user:local"]
    if not isinstance(owners, list) or not all(isinstance(o, str) and o for o in owners):
        return 400, {"error": "owners must be a list of owner ids"}
    hub, refused = sync.trusted_hub(body.get("base"), upload=True)
    if refused:
        return 400, refused
    remote = sync.RemoteHTTP(token, hub)
    return app._submit_move("sync:push-all", lambda: sync.push_everything(
        app.store, app.cfg, owners=owners, remote=remote))


def submit_sync_pull_all(app, body):
    token = body.get("token")
    if not token:
        return 400, {"error": "missing field: token (member key)"}
    owner = body.get("owner") or "tenant:local"
    hub, refused = sync.trusted_hub(body.get("base"))
    if refused:
        return 400, refused
    remote = sync.RemoteHTTP(token, hub)
    return app._submit_move("sync:pull-all", lambda: sync.pull_everything(
        app.store, app.cfg, owner=owner, remote=remote))
