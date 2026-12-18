from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

from . import dtcg


def _read_dir(root: str, names: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for name in names:
        target = Path(root) / name
        try:
            out[name] = target.read_bytes().decode("utf-8", errors="replace") if target.is_file() else None
        except OSError:
            out[name] = None
    return out


def _write(files: list[dict], out_dir: str) -> list[str]:
    root = Path(out_dir)
    written: list[str] = []
    for item in files:
        target = root / item["name"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item["text"], encoding="utf-8", newline="\n")
        written.append(str(target))
    return written


def refusal_text(result: dict) -> dict:
    if result.get("executed") is False and isinstance(result.get("error"), str) and result.get("note"):
        return {**result, "error": f"{result['error']}: {result['note']}"}
    return result


def _refs(value: Any) -> Iterator[str]:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get("$ref"), str):
                yield item["$ref"]
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def read_resolver(path: str) -> tuple[list[dict], str]:
    resolver = Path(path)
    try:
        text = resolver.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"--dtcg: {exc}") from None
    files = [{"name": resolver.name, "text": text}]
    try:
        document = json.loads(text)
    except ValueError:
        return files, resolver.name
    seen = {resolver.name}
    for ref in sorted(set(_refs(document))):
        if ref in seen or "#" in ref or "://" in ref or not dtcg.safe_name(ref):
            continue
        target = resolver.parent / ref
        try:
            content = target.read_bytes().decode("utf-8", errors="replace") if target.is_file() else None
        except OSError:
            content = None
        if content is not None:
            seen.add(ref)
            files.append({"name": ref, "text": content})
    return files, resolver.name


def finish(result: dict, args) -> dict:
    files = result.get("files")
    if result.get("executed") is False:
        return refusal_text(result)
    if result.get("executed") is not True or not isinstance(files, list):
        return result
    if not all(isinstance(item, dict) and dtcg.safe_name(item.get("name")) for item in files):
        return {"kind": "tokens_export", "executed": False, "error": "invalid_export_path",
                "note": "the export names a file outside the target folder"}
    out = {key: result[key] for key in ("topic", "set", "tokens", "sources", "warnings") if key in result}
    out.update(kind="tokens_export", executed=True)
    if args.check:
        actual = _read_dir(args.check, [item["name"] for item in files])
        drift = dtcg.diff_files(files, actual)
        sources = {item["name"]: item["sha256"] for item in result.get("sources", [])}
        out.update(
            kind="tokens_check", checked=args.check, in_sync=not drift, drift=drift,
            files=[{"name": item["name"],
                    "in_sync": not any(d["file"] == item["name"] for d in drift),
                    "matches_import": actual[item["name"]] is not None
                    and dtcg.sha256(actual[item["name"]]) == sources.get(item["name"])}
                   for item in files])
    if args.out:
        out["written"] = _write(files, args.out)
    return out


def human(result: dict) -> str:
    lines: list[str] = []
    if "in_sync" in result:
        lines.append(f"{result['checked']}: " + ("in sync with the graph" if result["in_sync"]
                                                  else f"{len(result['drift'])} difference(s) from the graph"))
        for item in result["drift"]:
            where = item["path"] or "(file)"
            lines.append("\t".join(part for part in (item["file"], item["kind"], where, item.get("detail", "")) if part))
        lines.extend(f"changed since import: {item['name']}" for item in result["files"] if not item["matches_import"])
    lines.extend("wrote " + path for path in result.get("written", []))
    lines.extend("warning: " + str(w) for w in result.get("warnings", []))
    return "\n".join(lines)


def human_import(result: dict) -> str:
    tokens, edges = result.get("tokens") or {}, result.get("edges") or {}
    head = f"{'dry run, nothing written: ' if result.get('dry_run') else ''}{result.get('mode')} {result.get('set')}"
    lines = [f"{head} in {result.get('topic')}"]
    lines.append(", ".join(f"{count} {name.replace('_', ' ')}" for name, count in tokens.items()))
    lines.append("edges: " + ", ".join(f"{count} {name}" for name, count in edges.items()))
    for item in result.get("changed", []):
        lines.append("changed\t" + "\t".join((item["id"], item["path"], ",".join(item["fields"]))))
    for item in result.get("missing", []):
        lines.append("missing\t" + "\t".join((item["id"], item["path"], item.get("valid_until") or "kept")))
    lines.extend("warning: " + str(w) for w in result.get("warnings", []))
    if result.get("next"):
        lines.append("next: " + result["next"])
    return "\n".join(lines)
