# -*- coding: utf-8 -*-
from __future__ import annotations

import getpass
import os
import sys
import time
from urllib.parse import urlsplit

KEYRING_SERVICE = "io.vincs.app"


def add_parser(sub) -> None:
    st = sub.add_parser("storage", help="where the graph lives: status, connect your own Neo4j, move")
    ss = st.add_subparsers(dest="storagecmd", required=True)
    ss.add_parser("status", help="show the storage location and the engine the sidecar opened")
    c = ss.add_parser("connect", help="check a Neo4j database and make it the storage location "
                                      "(no data is moved)")
    _db_args(c, required=True)
    c.add_argument("--accept-risk", action="store_true",
                   help="accept warnings such as an unencrypted connection or data that is not Vinc's")
    c.add_argument("--check-only", action="store_true", help="check the database and write nothing")
    m = ss.add_parser("move", help="copy the graph to a database or a folder and switch only when "
                                   "every row arrived")
    m.add_argument("--to", choices=("database", "folder"), required=True)
    m.add_argument("--path", help="folder for --to folder (default: the Vinc home)")
    _db_args(m, required=False)
    m.add_argument("--accept-risk", action="store_true")


def _db_args(p, *, required: bool) -> None:
    p.add_argument("uri", nargs=None if required else "?",
                   help="neo4j://, neo4j+s://, bolt:// or bolt+s:// host and port")
    p.add_argument("--database", default=None, help="database name (default: neo4j)")
    p.add_argument("--user", default=None, help="database user (default: neo4j)")
    p.add_argument("--secret-ref", default=None,
                   help="keyring entry name for the password (default: vinc-database:<host>/<database>)")


def _password() -> str:
    from store.location import SECRET_ENV
    value = os.environ.get(SECRET_ENV)
    if value:
        return value
    if not sys.stdin.isatty():
        raise SystemExit(f"no password: set {SECRET_ENV} or run in a terminal to be asked")
    return getpass.getpass("Database password: ")


def _remember(secret_ref: str, password: str) -> str:
    try:
        import keyring  # noqa: PLC0415 — 선택 의존. 없으면 환경 변수로 준다
        keyring.set_password(KEYRING_SERVICE, secret_ref, password)
        return "stored"
    except Exception as exc:   # noqa: BLE001 — 키링이 없는 기기가 있다
        from store.location import SECRET_ENV
        return (f"not stored ({type(exc).__name__}); pass the password as {SECRET_ENV} "
                "when you start `vinc serve`, or connect from the desktop app")


def keyring_secret(secret_ref: str) -> str | None:
    try:
        import keyring  # noqa: PLC0415
        return keyring.get_password(KEYRING_SERVICE, secret_ref) or None
    except Exception:   # noqa: BLE001
        return None


def _location(args, remembered: dict | None) -> dict:
    base = dict(remembered or {})
    uri = args.uri or base.get("uri")
    if not uri:
        raise SystemExit("give the database uri (or connect once so it is remembered)")
    database = args.database or (base.get("database") if uri == base.get("uri") else None) or "neo4j"
    user = args.user or (base.get("user") if uri == base.get("uri") else None) or "neo4j"
    host = urlsplit(uri).hostname or "database"
    ref = args.secret_ref or (base.get("secret_ref") if uri == base.get("uri") else None) \
        or f"vinc-database:{host}/{database}"
    return {"kind": "database", "engine": "neo4j", "uri": uri, "database": database, "user": user,
            "secret_ref": ref}


def _hub_sidecar_token() -> str | None:
    if os.environ.get("VINC_SIDECAR_TOKEN"):
        return os.environ["VINC_SIDECAR_TOKEN"]
    state = os.environ.get("VINC_SELFHOST_STATE") or "/data/selfhost"
    try:
        with open(os.path.join(state, "sidecar-token"), encoding="utf-8") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def _sidecar():
    try:
        from vinc_mcp.bridge import Bridge
        probe = Bridge()
        session = probe._read_session()
        if session and session.get("token"):
            base, token = f"http://127.0.0.1:{session['port']}", session["token"]
        elif _hub_sidecar_token():
            port = os.environ.get("VINC_SIDECAR_PORT") or "8787"
            base, token = f"http://127.0.0.1:{port}", _hub_sidecar_token()
        else:
            return None
        bridge = Bridge(base=base, token=token)
        return bridge if bridge.health() else None
    except Exception:   # noqa: BLE001
        return None


def current_secret() -> str | None:
    from store.config import read_local_config
    from store.location import (SECRET_ENV, DatabaseLocation, LocationError, env_location,
                                env_secret, read_location)
    if os.environ.get(SECRET_ENV):
        return os.environ[SECRET_ENV]
    try:
        if env_location() is not None:
            return env_secret()
        loc = read_location(read_local_config())
    except LocationError:
        return None
    return keyring_secret(loc.secret_ref) if isinstance(loc, DatabaseLocation) else None


def _local_app():
    from .auth import SessionAuth
    from .server import VincApp
    from store.config import app_store_config
    return VincApp(app_store_config(secret=current_secret()), store=None, auth=SessionAuth("cli"))


def run(args, emit) -> int:
    cmd = args.storagecmd
    bridge = _sidecar()
    if cmd == "status":
        out = _local_app()._config_view() if bridge is None else bridge.request("GET", "/config")
        return emit({"executed": True, "location": out.get("location"),
                     "location_error": out.get("location_error"),
                     "sidecar": None if bridge is None else {
                         "engine": out.get("engine"), "store_open": out.get("store_open"),
                         "restart_needed": out.get("restart_needed")}})
    from store import config as sc
    remembered = sc.read_local_config().get("database")
    if cmd == "connect":
        loc = _location(args, remembered)
        password = _password()
        if args.check_only:
            body = {k: loc[k] for k in ("uri", "database", "user")} | {"password": password}
            out = (bridge.request("POST", "/config/inspect-database", body=body) if bridge
                   else _local_app().write_config_inspect_database(body)[1])
            return emit(out) if out.get("ok") else (emit(out) or 1)
        body = {"location": loc, "password": password, "mode_chosen": True,
                "accept_risk": bool(args.accept_risk)}
        out = bridge.request("POST", "/config", body=body) if bridge else _local_app().write_config(body)[1]
        if out.get("error"):
            emit(out)
            return 1
        out["keyring"] = _remember(loc["secret_ref"], password)
        return emit(out)
    if cmd == "move":
        body: dict = {"accept_risk": bool(args.accept_risk)}
        if args.to == "database":
            loc = _location(args, remembered)
            body.update(to=loc, password=_password())
        else:
            body["to"] = {"kind": "folder", "path": os.path.abspath(args.path) if args.path else None}
        if bridge is not None:
            out = bridge.request("POST", "/config/move", body=body)
            job = out.get("job_id")
            while job and out.get("status") in ("queued", "running", None) and not out.get("error"):
                time.sleep(1)
                out = bridge.request("GET", f"/jobs/{job}")
            result = out.get("result") if job else out
        else:
            from store.envflag import truthy
            if truthy(os.environ.get("VINC_SELF_HOSTED")):
                emit({"executed": False, "error": "hub_sidecar_unreachable",
                      "note": "the hub's sidecar did not answer: run this inside the running hub "
                              "container (docker exec), after it has started"})
                return 1
            from store.backend import open_store
            app = _local_app()
            app.store = open_store(app.cfg)
            if app.store is None:
                from store.backend import last_open_error
                emit({"executed": False, "error": "no reachable store", "note": last_open_error()})
                return 1
            try:
                code, out = app.submit_config_move(body)
                if code == 202:
                    j = app.jobs.get(out["job_id"])
                    j._done.wait()
                    out = j.to_dict()
                    result = out.get("result")
                else:
                    result = out
            finally:
                app.close()
        if not result or result.get("error") or not (result.get("switched") or result.get("copied")):
            emit(result or out)
            return 1
        if args.to == "database":
            result["keyring"] = _remember(body["to"]["secret_ref"], body["password"])
        return emit(result)
    return 2
