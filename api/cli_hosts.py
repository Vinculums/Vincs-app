from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Callable

from vinc_mcp import host_adapters, role_contract

CONFIG_FILE = "hosts.json"
CONFIG_VERSION = 1
WRITABLE = ("file", "section")
SKILL_FORMATS = ("skill", "antigravity")
ROLE_CMDS = ("sync", "resolve", "migrate", "rules")
COMMENTS = {".toml": "# "}
SYNC_STAMP = re.compile(r"(?:# )?<!-- vinc role sync: space (\S+), rev (\S+), contract hash (\S+) -->")
LEGACY_STAMP = re.compile(r"(?:# )?<!-- vinc role source: rev \S+, contract hash \S+ -->")
SECTION_BEGIN = re.compile(r"^<!-- vinc role section: (?:space (\S+), ([a-z0-9][a-z0-9._-]*)|([a-z0-9][a-z0-9._-]*)) "
                           r"rev .*-->$")
SECTION_END = re.compile(r"^<!-- vinc role section end: (?:space (\S+), ([a-z0-9][a-z0-9._-]*)|([a-z0-9][a-z0-9._-]*)) -->$")
HEADING = re.compile(r"^## .*\(`([a-z0-9][a-z0-9._-]*)`\)\s*$")
DEFAULTS_ID = "concept:agent-defaults"
HINT = "vinc host on claude-code --dir ~/.claude/agents"

Call = Callable[[str, dict], dict]


class SyncError(Exception):
    pass


def config_path() -> Path:
    from store.config import vinc_home
    return vinc_home() / CONFIG_FILE


def load() -> dict:
    path = config_path()
    if not path.exists():
        return {"version": CONFIG_VERSION, "hosts": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path}: not readable host config ({exc})") from None
    if not isinstance(data, dict) or not isinstance(data.get("hosts"), dict):
        raise ValueError(f"{path}: host config must be an object with a hosts object")
    return data


def save(data: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def _home() -> Path:
    return Path.home().resolve()


def _inside_home(path: Path) -> bool:
    home = _home()
    return path == home or home in path.parents


def target_dir(raw: str, *, outside_home: bool = False) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    if not outside_home and not _inside_home(path):
        raise ValueError(f"{path} is outside your home folder; pass --outside-home to use it")
    return path


def _label(host: str) -> str:
    got = host_adapters.builtin(host)
    return got["label"] if got else host


def _unverified(adapter: dict) -> int:
    return sum(1 for f in adapter["fields"].values() if f.get("state") == "unverified")


def host_list() -> dict:
    enabled = load()["hosts"]
    rows = []
    for host in host_adapters.ids():
        adapter = host_adapters.builtin(host)
        kind = adapter["delivery"]["kind"]
        dirs = (enabled.get(host) or {}).get("dirs") or []
        rows.append({"id": host, "label": adapter["label"], "available": True, "delivery": kind,
                     "syncable": kind in WRITABLE, "enabled": host in enabled, "dirs": dirs,
                     "unverified": _unverified(adapter)})
    lines = []
    for r in rows:
        state = "on " + ", ".join(r["dirs"]) if r["enabled"] else "off"
        how = r["delivery"] if r["syncable"] else f"{r['delivery']}, not synced"
        lines.append(f"{r['id']} ({r['label']}): {state} ({how}; {r['unverified']} unverified fields)")
    return {"kind": "host_list", "executed": True, "config": str(config_path()), "hosts": rows, "lines": lines}


def _refuse(host: str, message: str) -> dict:
    return {"kind": "host_change", "executed": False, "host": host,
            "error": {"code": "host_refused", "message": message}}


def host_on(host: str, dirs: list[str] | None, *, outside_home: bool = False) -> dict:
    adapter = host_adapters.builtin(host)
    if adapter is None:
        return _refuse(host, "unknown host; known: " + ", ".join(host_adapters.ids()))
    kind = adapter["delivery"]["kind"]
    if kind not in WRITABLE:
        return _refuse(host, f"{host} delivery is {kind}; role sync writes no file for it, "
                             f"use vinc role export --host {host}")
    if not dirs:
        return _refuse(host, f"{host} needs a folder: vinc host on {host} --dir DIR")
    try:
        wanted = [target_dir(d, outside_home=outside_home) for d in dirs]
    except ValueError as exc:
        return _refuse(host, str(exc))
    data = load()
    entry = data["hosts"].setdefault(host, {"dirs": []})
    for path in wanted:
        if str(path) not in entry["dirs"]:
            entry["dirs"].append(str(path))
        if not _inside_home(path):
            entry.setdefault("outside_home", [])
            if str(path) not in entry["outside_home"]:
                entry["outside_home"].append(str(path))
    data["version"] = CONFIG_VERSION
    path = save(data)
    return {"kind": "host_change", "executed": True, "host": host, "enabled": True, "dirs": entry["dirs"],
            "config": str(path), "lines": [f"{host}: on " + ", ".join(entry["dirs"])]}


def host_off(host: str) -> dict:
    data = load()
    was = data["hosts"].pop(host, None)
    if was is not None:
        save(data)
    return {"kind": "host_change", "executed": True, "host": host, "enabled": False,
            "changed": was is not None, "config": str(config_path()),
            "lines": [f"{host}: off" + ("" if was is not None else " (was not on)")]}


def list_roles(call: Call) -> list[str]:
    out, offset = [], 0
    while True:
        try:
            got = call("vinc_role", {"limit": 1000, **({"offset": offset} if offset else {})})
        except Exception as exc:
            raise SyncError(f"role list failed: {exc}") from None
        if not (isinstance(got, dict) and got.get("executed") is True and isinstance(got.get("roles"), list)
                and not got.get("error")):
            raise SyncError("role list failed: " + _why(got))
        for r in got["roles"]:
            if not (isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]):
                raise SyncError("role list failed: a row has no id")
            out.append(r["id"])
        nxt = got.get("next_offset")
        if not nxt:
            return out
        if type(nxt) is not int or nxt <= offset:
            raise SyncError("role list failed: bad next_offset")
        offset = nxt


def _why(got: Any) -> str:
    if isinstance(got, dict):
        err = got.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or "error")
        return str(err or got.get("note") or "no roles list in the answer")
    return "no result"


def _exports(call: Call, roles: list[str], fmt: str, servers: list[str] | None) -> list[dict]:
    out = []
    for rid in roles:
        try:
            got = call("vinc_role_export", {"role": rid, "format": fmt,
                                            **({"vinc_servers": ",".join(servers)} if servers else {})})
        except Exception as exc:
            raise SyncError(f"export of {rid} failed: {exc}") from None
        if (not isinstance(got, dict) or got.get("executed") is not True or got.get("error")
                or not isinstance(got.get("content"), str)):
            raise SyncError(f"export of {rid} failed: {_why(got)}")
        out.append(got)
    return out


def _stamp_at(lines: list[str]) -> int:
    if lines and lines[0].rstrip("\r\n") == "---":
        for i in range(1, len(lines)):
            if lines[i].rstrip("\r\n") == "---":
                return i + 1
        return -1
    return 0


def stamp_of(text: str) -> dict | None:
    lines = text.split("\n")
    at = _stamp_at(lines)
    if at < 0 or at >= len(lines):
        return None
    hit = SYNC_STAMP.fullmatch(lines[at].rstrip("\r"))
    if hit:
        return {"space": hit.group(1), "rev": hit.group(2), "hash": hit.group(3)}
    if LEGACY_STAMP.fullmatch(lines[at].rstrip("\r")):
        return {"space": None}
    return None


def stamped(text: str, space: str, export: dict, suffix: str = ".md") -> str:
    line = COMMENTS.get(suffix, "") + f"<!-- vinc role sync: space {space}, rev {export.get('rev')}, contract hash {export.get('hash')} -->"
    lines = text.split("\n")
    at = _stamp_at(lines)
    if at < 0:
        at = 0
    return "\n".join(lines[:at] + [line] + lines[at:])


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError:
        return ""


def _rel(export: dict, fmt: str) -> Path:
    rel = Path(export.get("path") or export["filename"])
    want = 2 if fmt in SKILL_FORMATS else 1
    if (rel.is_absolute() or len(rel.parts) != want or any(p in ("", ".", "..") or p.startswith(".")
                                                           for p in rel.parts)):
        raise SyncError(f"export of {export.get('id')} names an unsafe path {rel}")
    return rel


def _inside(root: Path, path: Path) -> bool:
    return root in path.parents


def safe_path(root: Path, path: Path) -> Path:
    real_root = Path(os.path.realpath(root))
    if real_root != root:
        raise SyncError(f"{root} is not its real path")
    if not _inside(root, path):
        raise SyncError(f"{path} is outside {root}")
    probe = path
    while probe != root:
        if probe.is_symlink():
            raise SyncError(f"{probe} is a symbolic link; skipped")
        probe = probe.parent
    if not _inside(real_root, Path(os.path.realpath(path))):
        raise SyncError(f"{path} resolves outside {root}")
    return path


def _suffix(adapter: dict | None) -> str:
    return Path(((adapter or {}).get("delivery") or {}).get("file") or "x.md").suffix or ".md"


def _owned(root: Path, fmt: str, skipped: list[str], suffix: str = ".md") -> list[Path]:
    if not root.is_dir():
        return []
    out = []
    if fmt in SKILL_FORMATS:
        for child in sorted(root.iterdir()):
            if child.is_symlink():
                skipped.append(str(child))
                continue
            if child.is_dir():
                f = child / "SKILL.md"
                if f.is_symlink():
                    skipped.append(str(f))
                elif f.is_file():
                    out.append(f)
    else:
        for f in sorted(root.glob("*" + suffix)):
            if f.is_symlink():
                skipped.append(str(f))
            elif f.is_file():
                out.append(f)
    return out


def _plan_files(root: Path, exports: list[dict], fmt: str, space: str, prune: bool, suffix: str = ".md") -> dict:
    writes, removes, kept, skipped, same = [], [], [], [], 0
    wanted: dict[Path, str] = {}
    lowered: dict[str, Path] = {}
    for export in exports:
        rel = _rel(export, fmt)
        key = str(rel).lower()
        if key in lowered:
            raise SyncError(f"{rel} and {lowered[key].relative_to(root)} differ only by case")
        path = root / rel
        lowered[key] = path
        if path.suffix != suffix:
            raise SyncError(f"export of {export.get('id')} names {rel}, not a {suffix} file")
        wanted[path] = stamped(export["content"], space, export, suffix)
    for path, text in wanted.items():
        safe_path(root, path)
        parent = path.parent
        if parent.is_dir():
            for sib in parent.iterdir():
                if sib.name != path.name and sib.name.lower() == path.name.lower():
                    raise SyncError(f"{path} collides with {sib} on a case-insensitive file system")
        if parent != root and root.is_dir():
            for sib in root.iterdir():
                if sib.name != parent.name and sib.name.lower() == parent.name.lower():
                    raise SyncError(f"{parent} collides with {sib} on a case-insensitive file system")
        have = _read(path)
        if have is None:
            writes.append((path, text))
            continue
        own = stamp_of(have)
        if not own or own["space"] != space:
            raise SyncError(f"{path} has no Vinc sync stamp from space {space}; refusing to overwrite it")
        if have != text:
            writes.append((path, text))
        else:
            same += 1
    owned = 0
    for path in _owned(root, fmt, skipped, suffix):
        own = stamp_of(_read(path) or "")
        if not own:
            continue
        if own["space"] != space:
            kept.append(str(path))
            continue
        owned += 1
        if path not in wanted:
            removes.append(path)
    held = []
    if removes and not prune and (not wanted or len(removes) * 2 > owned):
        held, removes = [str(p) for p in removes], []
    return {"writes": writes, "removes": removes, "same": same, "written": len(writes), "kept": kept,
            "skipped": skipped, "held": held}


def _split(text: str) -> list[str]:
    return re.findall(r"[^\n]*\n|[^\n]+$", text)


def _key(m) -> tuple:
    return (m.group(1), m.group(2)) if m.group(2) else (None, m.group(3))


def _show(key: tuple) -> str:
    return f"{key[1]} of space {key[0]}" if key[0] else f"{key[1]} (no space)"


def parse_sections(text: str) -> list[tuple[str, Any]]:
    parts: list[tuple[str, Any]] = []
    open_key, body, outside = None, [], []
    for raw in _split(text):
        line = raw.rstrip("\r\n")
        begin, end = SECTION_BEGIN.match(line), SECTION_END.match(line)
        if open_key is None:
            if end:
                raise SyncError(f"section end for {_show(_key(end))} has no begin marker")
            if begin:
                key = _key(begin)
                if any(p[0] == "section" and p[1][0] == key for p in parts):
                    raise SyncError(f"section {_show(key)} appears twice")
                if outside:
                    parts.append(("text", outside))
                open_key, body, outside = key, [raw], []
            else:
                outside.append(raw)
        else:
            if begin:
                raise SyncError(f"section {_show(_key(begin))} begins inside section {_show(open_key)}")
            body.append(raw)
            if end:
                if _key(end) != open_key:
                    raise SyncError(f"section {_show(open_key)} ends with the marker of {_show(_key(end))}")
                parts.append(("section", (open_key, "".join(body))))
                open_key, body = None, []
    if open_key is not None:
        raise SyncError(f"section {_show(open_key)} has no end marker")
    if outside:
        parts.append(("text", outside))
    return parts


def section_text(name: str, export: dict, eol: str = "\n", space: str = "personal") -> str:
    lines = [f"<!-- vinc role section: space {space}, {name} rev {export.get('rev')}, "
             f"contract hash {export.get('hash')} -->",
             *export["content"].rstrip("\n").split("\n"), f"<!-- vinc role section end: space {space}, {name} -->"]
    return eol.join(line.rstrip("\r") for line in lines) + eol


def _plan_section(root: Path, exports: list[dict], prune: bool, space: str = "personal") -> dict:
    path = root / "AGENTS.md"
    safe_path(root, path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    try:
        have = raw.decode("utf-8") if raw is not None else ""
    except UnicodeDecodeError:
        raise SyncError(f"{path} is not UTF-8; refusing to touch it") from None
    eol = "\r\n" if "\r\n" in have else "\n"
    parts = parse_sections(have)
    wanted = {}
    for export in exports:
        name = export["id"].removeprefix("concept:")
        if name.lower() in {n.lower() for n in wanted}:
            raise SyncError(f"section {name} collides with another role by case")
        wanted[name] = section_text(name, export, eol, space)
    for kind, value in parts:
        if kind == "text":
            for line in value:
                hit = HEADING.match(line.rstrip("\r\n"))
                if hit and hit.group(1) in wanted:
                    raise SyncError(f"{path}: {hit.group(1)} is written outside a marked section; "
                                    "move it into a marked section or remove it")
    mine = [v[0][1] for k, v in parts if k == "section" and v[0][0] == space]
    kept = [str(path) + "#" + _show(v[0]) for k, v in parts if k == "section" and v[0][0] != space]
    gone = [n for n in mine if n not in wanted]
    held = []
    if gone and not prune and (not wanted or len(gone) * 2 > len(mine)):
        held, gone = gone, []
    out, written, same, seen = [], 0, 0, set()
    for kind, value in parts:
        if kind == "text":
            out.extend(value)
            continue
        key, body = value
        if key[0] != space or key[1] not in wanted:
            if key[0] == space and key[1] in gone:
                if out and out[-1].strip() == "" and out[-1].endswith("\n"):
                    out.pop()
                continue
            out.append(body)
            continue
        name = key[1]
        seen.add(name)
        if body.rstrip("\r\n") == wanted[name].rstrip("\r\n"):
            same += 1
            out.append(body)
        else:
            written += 1
            out.append(wanted[name] if body.endswith("\n") else wanted[name].rstrip("\r\n"))
    for name, body in wanted.items():
        if name in seen:
            continue
        written += 1
        if out and not out[-1].endswith("\n"):
            out[-1] += eol
        if out:
            out.append(eol)
        out.append(body)
    text = "".join(out)
    if raw is not None and have and not have.endswith("\n") and text.endswith("\n"):
        text = text[:-len(eol)] if text.endswith(eol) else text[:-1]
    new = text.encode("utf-8")
    changed = new != (raw or b"") and not (raw is None and not new)
    return {"writes": [(path, new)] if changed else [], "removes": [], "same": same, "written": written,
            "removed": len(gone), "kept": kept, "skipped": [], "held": [str(path) + "#" + n for n in held]}


def _write(root: Path, path: Path, data: bytes) -> None:
    import tempfile
    safe_path(root, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_path(root, path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.{os.getpid()}.", suffix=".vinc-tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        safe_path(root, path)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _apply(root: Path, writes: list, removes: list) -> None:
    for path, data in writes:
        _write(root, path, data if isinstance(data, bytes) else data.encode("utf-8"))
    for path in removes:
        safe_path(root, path)
        path.unlink()
        if path.name == "SKILL.md" and path.parent != root and not any(path.parent.iterdir()):
            safe_path(root, path.parent / "SKILL.md")
            path.parent.rmdir()


def _target(host: str, root: Path, exports: list[dict], fmt: str, kind: str, check: bool, space: str,
            prune: bool, suffix: str = ".md") -> dict:
    if Path(os.path.realpath(root)) != root:
        raise SyncError(f"{root} is not its real path")
    if kind == "section":
        plan = _plan_section(root, exports, prune, space)
    else:
        plan = _plan_files(root, exports, fmt, space, prune, suffix)
        plan["removed"] = len(plan["removes"])
    drift = bool(plan["writes"] or plan["removes"])
    if not check and drift:
        _apply(root, plan["writes"], plan["removes"])
    status = ("stale" if drift else "unchanged") if check else ("written" if drift else "unchanged")
    if plan["held"]:
        status = "stale" if check else "failed"
    out = {"host": host, "dir": str(root), "status": status, "written": plan["written"],
           "unchanged": plan["same"], "removed": plan["removed"]}
    for key in ("kept", "skipped", "held"):
        if plan[key]:
            out[key] = plan[key]
    if plan["held"]:
        out["error"] = (f"would remove {len(plan['held'])} of the synced files at once; kept them, "
                        "pass --prune to remove")
    return out


def _line(r: dict, check: bool) -> str:
    if r["status"] == "failed" and "written" not in r:
        return f"{r['host']} {r.get('dir') or '-'}: failed, {r['error']}"
    verb = "to write" if check else "written"
    gone = "to remove" if check else "removed"
    line = (f"{r['host']} {r['dir']}: {r['status']}, {r['written']} {verb}, "
            f"{r['unchanged']} unchanged, {r['removed']} {gone}")
    for key, word in (("held", "held back"), ("kept", "kept from another space or an older export"),
                      ("skipped", "symbolic links skipped")):
        if r.get(key):
            line += f", {len(r[key])} {word}"
    return line + (f"; {r['error']}" if r.get("error") else "")


def sync(call: Call, *, hosts: list[str] | None = None, check: bool = False,
         servers: list[str] | None = None, space: str = "personal", prune: bool = False) -> tuple[dict, int]:
    enabled = load()["hosts"]
    kind = "role_sync_check" if check else "role_sync"
    if not enabled and not hosts:
        listing = host_list()
        return ({"kind": kind, "executed": True, "hosts": [], "enabled": [],
                 "note": "no host is on for this machine, so nothing was written",
                 "available": [r["id"] for r in listing["hosts"] if r["syncable"]],
                 "hint": HINT,
                 "lines": ["No host is on for this machine; nothing was written.",
                           *listing["lines"], HINT]}, 0)
    results, exports = [], {}
    roles: list[str] | None = None
    roles_error = None
    for host in hosts or list(enabled):
        adapter = host_adapters.builtin(host)
        entry = enabled.get(host)
        if adapter is None or entry is None or adapter["delivery"]["kind"] not in WRITABLE:
            why = ("unknown host" if adapter is None
                   else "not on for this machine" if entry is None else "no file to write")
            results.append({"host": host, "dir": None, "status": "failed", "error": why})
            continue
        fmt, dkind = adapter["delivery"]["format"], adapter["delivery"]["kind"]
        allowed = set(entry.get("outside_home") or [])
        for raw in entry.get("dirs") or []:
            try:
                root = target_dir(raw, outside_home=raw in allowed)
                if roles is None and roles_error is None:
                    try:
                        roles = list_roles(call)
                    except SyncError as exc:
                        roles_error = str(exc)
                if roles_error:
                    raise SyncError(roles_error)
                if fmt not in exports:
                    exports[fmt] = _exports(call, roles or [], fmt, servers)
                results.append(_target(host, root, exports[fmt], fmt, dkind, check, space, prune, _suffix(adapter)))
            except (SyncError, ValueError, OSError) as exc:
                results.append({"host": host, "dir": raw, "status": "failed", "error": str(exc)})
    bad = any(r["status"] == "failed" for r in results) or (check and any(r["status"] == "stale" for r in results))
    return ({"kind": kind, "executed": True, "hosts": results, "roles": len(roles or []),
             "lines": [_line(r, check) for r in results]}, 1 if bad else 0)


def _props(got: Any) -> dict | None:
    if isinstance(got, dict) and got.get("executed") and got.get("found"):
        node = got.get("node")
        if isinstance(node, dict) and isinstance(node.get("props"), dict):
            return node["props"]
    return None


def _node_props(call: Call, nid: str) -> dict | None:
    try:
        return _props(call("vinc_node", {"node_id": nid}))
    except Exception:
        return None


def _role(call: Call, rid: str) -> dict:
    got = call("vinc_role", {"role": rid})
    if not isinstance(got, dict) or not got.get("executed") or not got.get("found"):
        raise SyncError(f"role {rid}: {_why(got) if isinstance(got, dict) and got.get('error') else 'not found'}")
    return got


def resolved(props: dict, rid: str, adapter: dict, defaults: dict | None) -> dict:
    eff = role_contract.effective(props, defaults)
    layer = (adapter.get("agents") or {}).get(rid) or {}
    fields = adapter["fields"]
    rung = eff.get("rung")
    level = layer.get("effort") or eff.get("effort")
    model = layer.get("model") or (fields["model"].get("map") or {}).get(rung)
    effort = (fields["effort"].get("map") or {}).get(level, level) if level else None
    budget = props.get("budget") if isinstance(props.get("budget"), dict) else {}
    limits = {k: v for k, v in budget.items() if type(v) is int and v > 0}
    if type(layer.get("model_calls")) is int:
        limits["model_calls"] = layer["model_calls"]
    names = fields["limits"].get("map") or {}
    return {"rung": rung, "model": model, "effort": effort, "limits": limits,
            "host_fields": {k: names[k] for k in limits if k in names},
            "states": {n: fields[n]["resolves_as"] for n in ("model", "effort", "limits")}}


def resolve(call: Call, rid: str, hosts: list[str] | None = None) -> tuple[dict, int]:
    try:
        got = _role(call, rid)
    except SyncError as exc:
        return {"kind": "role_resolve", "executed": False, "error": {"code": "not_found", "message": str(exc)}}, 1
    wanted = hosts or list(load()["hosts"]) or list(host_adapters.ids())
    defaults = _node_props(call, DEFAULTS_ID)
    out, lines = {}, []
    for host in wanted:
        if host_adapters.builtin(host) is None:
            out[host] = {"available": False}
            lines.append(f"{host}: unavailable")
            continue
        adapter = host_adapters.resolve(host, _node_props(call, host_adapters.node_id(host)))
        row = resolved(got["props"], got["id"], adapter, defaults)
        out[host] = row
        lim = ", ".join(f"{row['host_fields'].get(k, k)} {v}" for k, v in row["limits"].items()) or "none"
        lines.append(f"{host}: model {row['model'] or '-'}, effort {row['effort'] or '-'}, limits {lim}")
    return {"kind": "role_resolve", "executed": True, "id": got["id"], "hosts": out, "lines": lines}, 0


def rules(call: Call, rid: str | None, hosts: list[str] | None = None) -> tuple[dict, int]:
    got = call("vinc_role", {"rules": True, **({"role": rid} if rid else {})})
    if not isinstance(got, dict) or not got.get("executed") or not got.get("found"):
        why = _why(got) if isinstance(got, dict) and got.get("error") else "not found"
        return {"kind": "role_rules", "executed": False, "error": {"code": "not_found", "message": why}}, 1
    if not rid:
        return {**got, "lines": [f"{e['id']}: {e['label']}" for e in got.get("catalog") or []]}, 0
    wanted = hosts or list(load()["hosts"]) or [h["id"] for h in got.get("hosts") or []]
    lines = []
    for i, line in enumerate(got.get("rules") or []):
        enf = (got.get("enforcement") or [])[i] if i < len(got.get("enforcement") or []) else {}
        hosts_of = enf.get("hosts") or {}
        enf["hosts"] = {h: hosts_of[h] for h in wanted if h in hosts_of}
        parts = (["output check"] if enf.get("output_check") else []) + [f"{h}: {v}" for h, v in enf["hosts"].items()]
        lines.append(f"{line.get('label')} [{line.get('how')}]" + (" - " + ", ".join(parts) if parts else ""))
    return {**got, "lines": lines}, 0


def migration(props: dict) -> list[dict]:
    out = []
    iso = props.get("isolation")
    if isinstance(iso, str) and iso in role_contract.LEGACY_ISOLATIONS:
        out.append({"field": "isolation", "from": iso, "to": role_contract.LEGACY_ISOLATIONS[iso],
                    "why": "isolation names a neutral mode; hosts map it"})
    for key in ("gates", "never_checks"):
        items = props.get(key)
        if not isinstance(items, list):
            continue
        for i, item in enumerate(items):
            check = item.get("check") if key == "gates" and isinstance(item, dict) else item
            if role_contract.retired(check):
                out.append({"field": f"{key}[{i}]", "from": check["type"], "to": None,
                            "why": "retired gate kind; removed"})
    if "model" in props:
        out.append({"field": "model", "from": props["model"], "to": None,
                    "why": "model names live in host adapters; the role keeps its rung"})
    if "effort" in props and props["effort"] not in role_contract.EFFORTS:
        out.append({"field": "effort", "from": props["effort"], "to": None,
                    "why": "effort must be one of " + ", ".join(role_contract.EFFORTS)})
    return out


def migrate(call: Call, rid: str | None, *, dry_run: bool) -> tuple[dict, int]:
    if not dry_run:
        return ({"kind": "role_migrate", "executed": False,
                 "error": {"code": "dry_run_required",
                           "message": "role migrate only reports; pass --dry-run"}}, 2)
    try:
        ids = [rid] if rid else list_roles(call)
        rows = []
        for one in ids:
            got = _role(call, one)
            rows.append({"id": got["id"], "changes": migration(got["props"])})
    except SyncError as exc:
        return {"kind": "role_migrate", "executed": False, "error": {"code": "failed", "message": str(exc)}}, 1
    lines = []
    for r in rows:
        if not r["changes"]:
            lines.append(f"{r['id']}: no change")
        for c in r["changes"]:
            lines.append(f"{r['id']} {c['field']}: {c['from']} -> {c['to'] if c['to'] is not None else 'removed'}"
                         f" ({c['why']})")
    return {"kind": "role_migrate", "executed": True, "dry_run": True, "written": False, "roles": rows,
            "lines": lines}, 0


def run_host(args) -> tuple[dict, int | None]:
    try:
        if args.hostcmd == "ls":
            return host_list(), None
        if args.hostcmd == "on":
            return host_on(args.host, args.dir, outside_home=bool(args.outside_home)), None
        return host_off(args.host), None
    except ValueError as exc:
        return {"kind": "host_change", "executed": False, "error": {"code": "host_config", "message": str(exc)}}, None


def caller(args, *, target: str, space: str) -> Call:
    if target == "account":
        from .cli_target import resolve_space
        from .remote_client import RemoteFailure, call as remote

        def account(name: str, data: dict) -> dict:
            try:
                return remote(name, data, space=resolve_space(getattr(args, "space", None), data))
            except RemoteFailure as exc:
                return exc.result if isinstance(exc.result, dict) else {"executed": False, "error": str(exc)}
        return account
    from vinc_mcp import toolcall
    from .cli_tools import _bridge

    def local(name: str, data: dict) -> dict:
        owner = getattr(args, "owner", None)
        return toolcall.call(name, {**({"owner": owner} if owner else {}), **data},
                             open_bridge=lambda: _bridge(args))
    return local


def run_role(args, *, target: str, space: str) -> tuple[dict, int]:
    call = caller(args, target=target, space=space)
    try:
        if args.rolecmd == "sync":
            return sync(call, hosts=args.host, check=bool(args.check), servers=args.vinc_server,
                        space=space or "personal", prune=bool(args.prune))
        if args.rolecmd == "resolve":
            return resolve(call, args.id, args.host)
        if args.rolecmd == "rules":
            return rules(call, args.id, args.host)
        return migrate(call, args.id, dry_run=bool(args.dry_run))
    except ValueError as exc:
        return {"kind": "role_" + args.rolecmd, "executed": False,
                "error": {"code": "host_config", "message": str(exc)}}, 1
