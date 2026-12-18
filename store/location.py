# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

SECRET_ENV = "VINC_DATABASE_SECRET"

NEO4J_SCHEMES = ("neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc")
ENCRYPTED_SCHEMES = ("neo4j+s", "neo4j+ssc", "bolt+s", "bolt+ssc")

_DB_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9.\-]{2,62}$")
_SECRET_REF = re.compile(r"^[A-Za-z0-9._:/@\-]{1,200}$")


class LocationError(ValueError):
    pass


@dataclass(frozen=True)
class AccountLocation:
    kind = "account"

    def to_dict(self) -> dict:
        return {"kind": self.kind}


@dataclass(frozen=True)
class FolderLocation:
    path: str | None = None
    kind = "folder"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "path": self.path}


@dataclass(frozen=True)
class DatabaseLocation:
    uri: str
    database: str
    user: str
    secret_ref: str
    engine: str = "neo4j"
    kind = "database"

    @property
    def encrypted(self) -> bool:
        return urlsplit(self.uri).scheme in ENCRYPTED_SCHEMES

    @property
    def label(self) -> str:
        return f"{urlsplit(self.uri).hostname or self.uri}/{self.database}"

    def to_dict(self) -> dict:
        return {"kind": self.kind, "engine": self.engine, "uri": self.uri,
                "database": self.database, "user": self.user, "secret_ref": self.secret_ref}


StorageLocation = AccountLocation | FolderLocation | DatabaseLocation


def _text(raw: dict, key: str) -> str:
    v = raw.get(key)
    if not isinstance(v, str) or not v.strip():
        raise LocationError(f"database location needs {key}")
    return v.strip()


def parse_database(raw: dict) -> DatabaseLocation:
    engine = raw.get("engine", "neo4j")
    if engine != "neo4j":
        raise LocationError(f"unsupported database engine {engine!r} (supported: neo4j)")
    if "password" in raw or "secret" in raw:
        raise LocationError("a database location holds a secret reference, never the password")
    uri = _text(raw, "uri")
    parts = urlsplit(uri)
    if parts.scheme not in NEO4J_SCHEMES:
        raise LocationError(f"database uri must start with one of {', '.join(NEO4J_SCHEMES)}")
    if not parts.hostname:
        raise LocationError("database uri has no host")
    if parts.username or parts.password:
        raise LocationError("database uri must not hold a user or password")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise LocationError("database uri is host and port only; the database name goes in database")
    try:
        parts.port
    except ValueError:
        raise LocationError("database uri has an invalid port") from None
    database = _text(raw, "database")
    if not _DB_NAME.match(database):
        raise LocationError("database name must start with a letter and use letters, digits, dots "
                            "or dashes (3 to 63 characters)")
    secret_ref = _text(raw, "secret_ref")
    if not _SECRET_REF.match(secret_ref):
        raise LocationError("secret_ref must be a keyring entry name")
    return DatabaseLocation(uri=uri.rstrip("/"), database=database, user=_text(raw, "user"),
                            secret_ref=secret_ref)


def parse_location(raw) -> StorageLocation:
    if not isinstance(raw, dict):
        raise LocationError("location must be an object with a kind")
    kind = raw.get("kind")
    if kind == "account":
        return AccountLocation()
    if kind == "folder":
        path = raw.get("path")
        if path in (None, ""):
            return FolderLocation()
        if not isinstance(path, str):
            raise LocationError("folder path must be text")
        path = os.path.expanduser(path.strip())
        if not os.path.isabs(path):
            raise LocationError("folder path must be absolute")
        return FolderLocation(path)
    if kind == "database":
        return parse_database(raw)
    raise LocationError("location kind must be account, folder or database")


def read_location(conf: dict) -> StorageLocation | None:
    mode = conf.get("mode")
    if mode == "account":
        return AccountLocation()
    if mode == "local":
        path = conf.get("data_path")
        if isinstance(path, str) and path.strip() and os.path.isabs(os.path.expanduser(path.strip())):
            return FolderLocation(os.path.expanduser(path.strip()))
        return FolderLocation()
    if mode == "database":
        raw = conf.get("database")
        if not isinstance(raw, dict):
            raise LocationError("storage mode is database but no database is configured")
        return parse_database(raw)
    return None


def take_secret(environ=None) -> str | None:
    env = os.environ if environ is None else environ
    value = env.pop(SECRET_ENV, None)
    return value or None


URI_ENV = "VINC_DATABASE_URI"
NAME_ENV = "VINC_DATABASE_NAME"
USER_ENV = "VINC_DATABASE_USER"
SECRET_FILE_ENV = "VINC_DATABASE_SECRET_FILE"
ACCEPT_PLAINTEXT_ENV = "VINC_DATABASE_ACCEPT_PLAINTEXT"
ENV_SECRET_REF = f"env:{SECRET_ENV}"

_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def is_local_uri(uri: str) -> bool:
    return (urlsplit(uri).hostname or "").lower() in _LOCAL_HOSTS


def env_location(environ=None) -> DatabaseLocation | None:
    from .envflag import truthy
    env = os.environ if environ is None else environ
    uri = (env.get(URI_ENV) or "").strip()
    if not uri:
        return None
    loc = parse_database({"uri": uri, "database": (env.get(NAME_ENV) or "neo4j").strip(),
                          "user": (env.get(USER_ENV) or "neo4j").strip(),
                          "secret_ref": ENV_SECRET_REF})
    host = (urlsplit(loc.uri).hostname or "").lower()
    if not loc.encrypted and not is_local_uri(loc.uri) and not truthy(env.get(ACCEPT_PLAINTEXT_ENV)):
        raise LocationError(
            f"{URI_ENV} is an unencrypted connection to {host}: use neo4j+s:// or bolt+s://, "
            f"or set {ACCEPT_PLAINTEXT_ENV}=on to accept it")
    return loc


def env_secret(environ=None) -> str | None:
    env = os.environ if environ is None else environ
    value = env.get(SECRET_ENV)
    if value:
        return value
    path = (env.get(SECRET_FILE_ENV) or "").strip()
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            line = fh.readline().rstrip("\r\n")
    except OSError as exc:
        raise LocationError(f"cannot read {SECRET_FILE_ENV} ({type(exc).__name__})") from None
    return line or None
