# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

_JSON_CLIENTS: dict[str, str] = {
    "desktop": "Claude Desktop",
    "cursor": "Grok Build (Cursor)",
}
_CLI_CLIENTS: dict[str, tuple[str, str, list[str]]] = {
    "code": ("claude", "Claude Code", ["--scope", "user"]),
    "codex": ("codex", "Codex CLI", []),
}

CLIENTS: tuple[str, ...] = ("code", "desktop", "cursor", "codex")


def client_label(client: str) -> str:
    if client in _JSON_CLIENTS:
        return _JSON_CLIENTS[client]
    if client in _CLI_CLIENTS:
        return _CLI_CLIENTS[client][1]
    raise ValueError(f"unknown client: {client} (expected {'|'.join(CLIENTS)})")


def _server_command() -> tuple[str, list[str]]:
    if getattr(sys, "frozen", False):
        return sys.executable, ["mcp", "serve"]
    return sys.executable, ["-m", "api.cli", "mcp", "serve"]


def manual_entry() -> dict:
    command, args = _server_command()
    return {"mcpServers": {"vinc": {"command": command, "args": args}}}


def config_path(client: str) -> Path:
    if client == "desktop":
        sysname = platform.system()
        if sysname == "Windows":
            base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
            return Path(base) / "Claude" / "claude_desktop_config.json"
        if sysname == "Darwin":
            return (Path.home() / "Library" / "Application Support" / "Claude"
                    / "claude_desktop_config.json")
        return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"
    if client == "cursor":
        return Path.home() / ".cursor" / "mcp.json"
    raise ValueError(f"{client} is not a JSON-config client")


def _read_config(cfg_path: Path) -> dict:
    try:
        return json.loads(cfg_path.read_text(encoding="utf-8")) or {}
    except json.JSONDecodeError:
        return {}


def install_json(client: str, path: Path | None = None) -> dict:
    label = client_label(client)
    cfg_path = path or config_path(client)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg: dict = {}
    backup = None
    if cfg_path.exists():
        backup = str(cfg_path) + f".bak.{int(time.time())}"
        shutil.copy2(cfg_path, backup)
        cfg = _read_config(cfg_path)
    command, args = _server_command()
    servers = cfg.setdefault("mcpServers", {})
    servers["vinc"] = {"command": command, "args": args}
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return {"client": client, "label": label, "config": str(cfg_path),
            "backup": backup, "entry": servers["vinc"],
            "note": f"restart {label} to pick up the new server"}


def uninstall_json(client: str, path: Path | None = None) -> dict:
    label = client_label(client)
    cfg_path = path or config_path(client)
    if not cfg_path.exists():
        return {"client": client, "label": label, "removed": False,
                "config": str(cfg_path),
                "note": f"no {label} config found — nothing to remove"}
    backup = str(cfg_path) + f".bak.{int(time.time())}"
    shutil.copy2(cfg_path, backup)
    cfg = _read_config(cfg_path)
    servers = cfg.get("mcpServers")
    had = isinstance(servers, dict) and "vinc" in servers
    if had:
        del servers["vinc"]
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    return {"client": client, "label": label, "removed": had,
            "config": str(cfg_path), "backup": backup,
            "note": f"restart {label} to drop the server" if had
                    else "no 'vinc' entry was present"}


def repair_json(client: str, path: Path | None = None) -> dict:
    label = client_label(client)
    cfg_path = path or config_path(client)
    if not cfg_path.exists():
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path), "note": "no config"}
    cfg = _read_config(cfg_path)
    servers = cfg.get("mcpServers")
    if not isinstance(servers, dict):
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path), "note": "no 'vinc' entry"}
    entry = servers.get("vinc")
    if not isinstance(entry, dict):
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path), "note": "no 'vinc' entry"}
    old = entry.get("command")
    if not isinstance(old, str) or not old:
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path),
                "note": "entry has no command path — not ours to repair"}
    if Path(old).exists():
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path), "note": "entry still points at a file"}
    command, args = _server_command()
    if old == command:
        return {"client": client, "label": label, "repaired": False,
                "config": str(cfg_path), "note": "nothing to point it at"}
    backup = str(cfg_path) + f".bak.{int(time.time())}"
    shutil.copy2(cfg_path, backup)
    servers["vinc"] = {"command": command, "args": args}
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return {"client": client, "label": label, "repaired": True, "was": old,
            "config": str(cfg_path), "backup": backup, "entry": servers["vinc"],
            "note": f"restart {label} to pick up the moved server"}


def repair() -> dict:
    out = []
    for client in _JSON_CLIENTS:
        try:
            out.append(repair_json(client))
        except Exception as exc:
            out.append({"client": client, "repaired": False, "error": str(exc)})
    return {"repaired": [r for r in out if r.get("repaired")], "checked": out}


def _run_cli(client: str, argv: list[str], verb: str) -> dict:
    label = client_label(client)
    key = "registered" if verb == "add" else "removed"
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        return {"client": client, "label": label, key: False,
                "note": f"{argv[0]} CLI not found — run this once yourself:",
                "command": " ".join(argv)}
    except subprocess.TimeoutExpired:
        return {"client": client, "label": label, key: False,
                "note": f"{argv[0]} did not respond in time — run this once yourself:",
                "command": " ".join(argv)}
    ok = proc.returncode == 0
    return {"client": client, "label": label, key: ok,
            "output": (proc.stdout or proc.stderr).strip(),
            "command": " ".join(argv)}


def install_cli(client: str) -> dict:
    binary, _label, scope = _CLI_CLIENTS[client]
    command, args = _server_command()
    argv = [binary, "mcp", "add", *scope, "vinc", "--", command, *args]
    return _run_cli(client, argv, "add")


def uninstall_cli(client: str) -> dict:
    binary, _label, scope = _CLI_CLIENTS[client]
    return _run_cli(client, [binary, "mcp", "remove", *scope, "vinc"], "remove")


def install(client: str, *, config_path_override: str | None = None) -> dict:
    if client in _JSON_CLIENTS:
        return install_json(client, Path(config_path_override) if config_path_override else None)
    if client in _CLI_CLIENTS:
        return install_cli(client)
    raise ValueError(f"unknown client: {client} (expected {'|'.join(CLIENTS)})")


def uninstall(client: str, *, config_path_override: str | None = None) -> dict:
    if client in _JSON_CLIENTS:
        return uninstall_json(client, Path(config_path_override) if config_path_override else None)
    if client in _CLI_CLIENTS:
        return uninstall_cli(client)
    raise ValueError(f"unknown client: {client} (expected {'|'.join(CLIENTS)})")
