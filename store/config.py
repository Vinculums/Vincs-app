# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import pathlib
from dataclasses import dataclass, field

EMBEDDING_DIM_BY_MODEL = {
    "local-en": 768,
    "local-en-large": 1024,
    "anthropic": 1024,
    "local": 768,
    "BAAI/bge-base-en-v1.5": 768,
    "BAAI/bge-large-en-v1.5": 1024,
    "intfloat/multilingual-e5-base": 768,
    "intfloat/multilingual-e5-large": 1024,
    "BAAI/bge-m3": 1024,
    "dragonkue/BGE-m3-ko": 1024,
}
DEFAULT_EMBEDDING_MODEL = "local-en"
EMBEDDING_MODEL_ALIASES = ("local-en", "local-en-large", "anthropic", "local")


@dataclass
class StoreConfig:
    backend: str = "embedded"
    data_dir: str | None = None
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    core_days: int = 30
    archival_days: int = 90
    tenant_id: str | None = None
    max_db_size: int = 0
    buffer_pool_mb: int = 0

    checkpoint_threshold_mb: int = 4
    database: dict | None = None
    database_secret: str | None = field(default=None, repr=False)
    lease_holder: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def embedding_dim(self) -> int:
        try:
            return EMBEDDING_DIM_BY_MODEL[self.embedding_model]
        except KeyError:
            raise ValueError(
                f"unknown embedding model {self.embedding_model!r} — vector dimension "
                f"cannot be guessed. Known: {sorted(EMBEDDING_DIM_BY_MODEL)}"
            ) from None

    def redacted(self) -> dict:
        d = self.__dict__.copy()
        d.pop("database_secret", None)
        d["embedding_dim"] = self.embedding_dim
        return d


def load_config(overrides: dict | None = None) -> StoreConfig:
    overrides = overrides or {}

    def pick(key: str, env: str, default):
        if key in overrides and overrides[key] is not None:
            return overrides[key]
        return os.environ.get(env, default)

    cfg = StoreConfig(
        backend=pick("backend", "MEMORY_STORE_BACKEND", "embedded"),
        data_dir=pick("data_dir", "MEMORY_DATA_DIR", None) or None,
        embedding_model=(pick("embedding_model", "MEMORY_EMBEDDING_MODEL", None)
                         or os.environ.get("VINC_EMBED_MODEL")
                         or DEFAULT_EMBEDDING_MODEL),
        tenant_id=overrides.get("tenant_id"),
    )
    cfg.max_db_size = int(pick("max_db_size", "VINC_MAX_DB_SIZE", 0) or 0)
    cfg.buffer_pool_mb = int(pick("buffer_pool_mb", "VINC_BUFFER_POOL_MB", 0) or 0)
    cfg.checkpoint_threshold_mb = int(
        pick("checkpoint_threshold_mb", "VINC_CHECKPOINT_THRESHOLD_MB",
             StoreConfig.checkpoint_threshold_mb) or 0)
    cfg.core_days = int(pick("core_days", "MEMORY_CORE_DAYS", 30))
    cfg.archival_days = int(pick("archival_days", "MEMORY_ARCHIVAL_DAYS", 90))
    return cfg

def vinc_home() -> pathlib.Path:
    return pathlib.Path.home() / ".vinc"


LOCAL_CONFIG = "config.json"


INSTALLATION_FILE = "installation_id"


def installation_id(home: pathlib.Path | None = None) -> str:
    import uuid
    root = home or vinc_home()
    path = root / INSTALLATION_FILE
    try:
        text = path.read_text(encoding="ascii").strip()
        if len(text) == 32 and all(c in "0123456789abcdef" for c in text):
            return text
    except OSError:
        pass
    new = uuid.uuid4().hex
    try:
        root.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(new, encoding="ascii")
        try:
            os.link(tmp, path)
        except FileExistsError:
            won = path.read_text(encoding="ascii").strip()
            if len(won) == 32 and all(c in "0123456789abcdef" for c in won):
                tmp.unlink(missing_ok=True)
                return won
            os.replace(tmp, path)
        except OSError:
            os.replace(tmp, path)
        else:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass
    return new


def read_local_config(home: pathlib.Path | None = None) -> dict:
    path = (home or vinc_home()) / LOCAL_CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_local_config(updates: dict, home: pathlib.Path | None = None) -> dict:
    root = home or vinc_home()
    root.mkdir(parents=True, exist_ok=True)
    cur = read_local_config(root)
    for k, v in updates.items():
        if v is None:
            cur.pop(k, None)
        else:
            cur[k] = v
    path = root / LOCAL_CONFIG
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return cur


def configured_data_file(home: pathlib.Path | None = None) -> str | None:
    folder = read_local_config(home).get("data_path")
    if not isinstance(folder, str) or not folder.strip():
        return None
    folder = os.path.expanduser(folder.strip())
    if not os.path.isabs(folder):
        return None
    return os.path.join(folder, "db")


def resolve_data_dir(cli_value: str | None = None, *, create: bool = True) -> str:
    explicit = cli_value or os.environ.get("MEMORY_DATA_DIR")
    if explicit:
        return explicit
    root = vinc_home()
    if create:
        for sub in ("packs", "inbox", "backups"):
            (root / sub).mkdir(parents=True, exist_ok=True)
    chosen = configured_data_file(root)
    if chosen:
        if create:
            try:
                os.makedirs(os.path.dirname(chosen), exist_ok=True)
            except OSError:
                pass
        return chosen
    return str(root / "db")


def database_config(location, *, secret: str | None, home: pathlib.Path | None = None,
                    overrides: dict | None = None) -> StoreConfig:
    cfg = load_config({**(overrides or {}), "backend": location.engine})
    cfg.data_dir = None
    cfg.database = {"uri": location.uri, "database": location.database, "user": location.user}
    cfg.database_secret = secret
    cfg.lease_holder = None
    try:
        from .neo4j_backend import installation_holder
        cfg.lease_holder = installation_holder(installation_id(home))
    except Exception:   # noqa: BLE001 — 보유자 id 가 없으면 어댑터가 프로세스 한정 id 를 쓴다
        pass
    return cfg


def app_store_config(cli_value: str | None = None, *, secret: str | None = None,
                     home: pathlib.Path | None = None) -> StoreConfig:
    from .location import DatabaseLocation, LocationError, env_location, env_secret, read_location
    try:
        env_db = env_location()
        if env_db is not None:
            secret = secret or env_secret()
    except LocationError as exc:
        cfg = load_config({"data_dir": None})
        cfg.extra["open_blocked"] = f"storage environment: {exc}"
        return cfg
    if env_db is not None:
        if home is None:
            resolve_data_dir()
        return database_config(env_db, secret=secret, home=home)
    if cli_value or os.environ.get("MEMORY_DATA_DIR"):
        return load_config({"data_dir": resolve_data_dir(cli_value)})
    try:
        loc = read_location(read_local_config(home))
    except LocationError as exc:
        cfg = load_config({"data_dir": None})
        cfg.extra["open_blocked"] = f"storage settings: {exc}"
        return cfg
    if isinstance(loc, DatabaseLocation):
        if home is None:
            resolve_data_dir()
        return database_config(loc, secret=secret, home=home)
    return load_config({"data_dir": resolve_data_dir(cli_value)})
