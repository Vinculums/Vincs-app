from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path

from store.vault import VaultCodec
from store.vault.name import VaultError

from .cli_transport import attached_bridge, data_file

CODEC_FLAG = "VINC_VAULT_CODEC"
FORMAT_VERSION = 2


def _scoped(domain: str, selected: str | None) -> bool:
    selected = (selected or "").rstrip("/")
    return not selected or domain == selected or domain.startswith(selected + "/")


def _payload(args) -> tuple[dict, dict, dict]:
    bridge = attached_bridge(args)
    if bridge is not None:
        nodes = bridge.request("GET", "/sync/pull-delta",
                               params={"owner": args.owner, "since": 0, "all": "true"})
        docs = bridge.request("GET", "/sync/docs-export",
                              params={"owner": args.owner, "since": 0, "all": "true"})
        listed = bridge.request("GET", "/docs", params={"owner": args.owner,
                                                         "detail": "full"})
        graph = bridge.request("GET", "/graph", params={"owner": args.owner})
        _enrich(nodes, graph)
        return nodes, docs, listed

    from . import docstore, docsync, query, sync
    from .server import VincApp
    from store.config import load_config

    cfg = load_config({"data_dir": data_file(args)})
    app = VincApp.open(cfg)
    try:
        if app.store is None:
            return {"executed": False, "error": "no reachable store"}, {}, {}
        nodes = sync.export_delta(owner=args.owner, since=0, everything=True,
                                  cfg=cfg, store=app.store)
        _enrich(nodes, query.graph(owner=args.owner, store=app.store))
        return (nodes, docsync.export_docs(app.store, owner=args.owner, since=0,
                                           everything=True),
                docstore.list_docs(app.store, owner=args.owner, detail="full"))
    finally:
        app.close()


def _enrich(bundle: dict, graph: dict) -> None:
    if not graph.get("executed"):
        bundle["executed"] = False
        bundle["error"] = graph.get("error") or graph.get("note") or "graph detail unavailable"
        return
    details = {n["id"]: n for n in graph.get("nodes", [])}
    for node in bundle.get("nodes", []):
        if node.get("one_liner") is None:
            node["one_liner"] = details.get(node["id"], {}).get("one_liner") or ""
    from .sync import _REL_TO_FRAGMENT
    evidence = {(e.get("source"), e.get("target"),
                 e.get("role") or _REL_TO_FRAGMENT.get(e.get("type"),
                                                       str(e.get("type") or "").lower())):
                e.get("evidence") for e in graph.get("edges", [])}
    for edge in bundle.get("edges", []):
        if not edge.get("evidence"):
            edge["evidence"] = evidence.get(
                (edge.get("from"), edge.get("to"), edge.get("type"))) or ""


def _yaml(value) -> str:
    return json.dumps(value if value is not None else "", ensure_ascii=False, sort_keys=True)


def codec_enabled() -> bool:
    return os.environ.get(CODEC_FLAG, "1").strip().lower() not in ("0", "false", "off", "no")


def _kept(row: dict, keys: list[str], always: tuple = ()) -> dict:
    return {k: row[k] for k in keys if k in always or row.get(k) not in (None, "")}


def vault_files(owner: str, nodes: list[dict], edges: list[dict], docs: list[dict]) -> dict[str, bytes]:
    marker = (json.dumps({"format_version": FORMAT_VERSION, "owner": owner,
                          "counts": {"nodes": len(nodes), "edges": len(edges), "documents": len(docs)}},
                         ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    files, _ = VaultCodec().encode([{**_kept(n, _NODE_KEYS), "type": n.get("type") or "node"} for n in nodes],
                                   [_kept(e, _EDGE_KEYS) for e in edges],
                                   [_kept(d, _DOC_KEYS, ("text",)) for d in docs],
                                   raw={MARKER: marker}, legacy_aliases=True)
    return files


def _cell(value, *, excel: bool):
    if isinstance(value, (dict, list)):
        value = _yaml(value)
    if excel and isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _csv_bytes(header: list[str], rows: list[dict], *, excel: bool) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(row.get(key, ""), excel=excel) for key in header])
    return ("\ufeff" if excel else "").encode("utf-8") + stream.getvalue().encode("utf-8")


_NODE_KEYS = ["id", "type", "title", "domain", "tags", "valid_from", "valid_until",
              "one_liner", "props", "content_time", "created", "date", "summary"]
_EDGE_KEYS = ["from", "to", "type", "evidence", "confidence", "created"]
_DOC_TIME = ["content_time", "created_at", "valid_from", "valid_until", "superseded_by"]
_DOC_KEYS = ["doc_id", "title", "topic", "origin", "updated_at", "content_hash", "text",
             *_DOC_TIME]
MARKER = "vinc-export.json"


def _node_row(node: dict) -> dict:
    return {**node, "created": node.get("created") or node.get("_created") or ""}


def build_files(owner: str, fmt: str, node_bundle: dict, doc_bundle: dict,
                doc_list: dict, *, domain: str | None = None, excel: bool = False) -> dict[str, bytes]:
    nodes = sorted((_node_row(n) for n in node_bundle.get("nodes", [])
                    if _scoped(n.get("domain") or "", domain)),
                   key=lambda n: n["id"].encode("utf-8"))
    ids = {n["id"] for n in nodes}
    edges = sorted((e for e in node_bundle.get("edges", [])
                    if e.get("from") in ids and e.get("to") in ids),
                   key=lambda e: (e.get("from", ""), e.get("type", ""), e.get("to", "")))
    topics = {d["doc_id"]: d.get("topic") or "" for d in doc_list.get("docs", [])}
    docs = sorted((dict(d, topic=topics.get(d["doc_id"], ""))
                   for d in doc_bundle.get("docs", [])
                   if _scoped(topics.get(d["doc_id"], ""), domain)),
                  key=lambda d: d["doc_id"].encode("utf-8"))
    files: dict[str, bytes] = {}
    if fmt == "csv":
        files["nodes.csv"] = _csv_bytes(_NODE_KEYS, nodes, excel=excel)
        files["edges.csv"] = _csv_bytes(_EDGE_KEYS, edges, excel=excel)
        files["documents.csv"] = _csv_bytes(_DOC_KEYS, docs, excel=excel)
    else:
        files = vault_files(owner, nodes, edges, docs)
    return files


def export_store(args) -> dict:
    if args.excel and args.file_format != "csv":
        return {"kind": "export", "executed": False,
                "error": "--excel requires --format csv"}
    if args.file_format != "csv" and not codec_enabled():
        return {"kind": "export", "executed": False,
                "error": f"Markdown export is switched off by {CODEC_FLAG}=0"}
    nodes, docs, listed = _payload(args)
    if not nodes.get("executed") or not listed.get("executed") or "docs" not in docs:
        return {"kind": "export", "executed": False,
                "error": nodes.get("error") or nodes.get("note") or docs.get("error") or
                         listed.get("error") or "export source unavailable"}
    try:
        files = build_files(args.owner, args.file_format, nodes, docs, listed,
                            domain=args.domain, excel=args.excel)
    except VaultError as exc:
        return {"kind": "export", "executed": False, "error": str(exc)}
    root = Path(args.out)
    if root.exists() and not root.is_dir():
        return {"kind": "export", "executed": False, "error": "output is not a directory"}
    if root.exists():
        existing = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
        if existing - set(files):
            return {"kind": "export", "executed": False,
                    "error": "output contains files outside this export; choose a fresh directory"}
    base = root.resolve()
    for name, content in files.items():
        path = (root / name).resolve()
        if base not in path.parents:
            return {"kind": "export", "executed": False,
                    "error": f"refusing to write outside the output directory: {name}"}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    written = {p.relative_to(root).as_posix().casefold() for p in root.rglob("*") if p.is_file()}
    missing = sorted(n for n in files if n.casefold() not in written)
    if missing or len(written) < len(files):
        return {"kind": "export", "executed": False,
                "error": "some files were not written as named", "missing": missing[:20]}
    return {"kind": "export", "executed": True, "out": str(root),
            "format": args.file_format, "files": len(files),
            "sha256": hashlib.sha256(b"".join(
                name.encode("utf-8") + b"\0" + files[name]
                for name in sorted(files))).hexdigest()}
