from __future__ import annotations

import hashlib
import math
import os
import re
import time
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Callable

from engines import domain_hierarchy
from store.vault import VaultCodec, VaultError, legacy
from store.vault.codec import MIRROR_PREFIX
from store.vault.manifest import MANIFEST
from store.vault.notes import LinkIndex, link_strings, read_front, scalar_text

from . import import_common
from .export import CODEC_FLAG, codec_enabled
from .import_common import (BATCH_ITEMS, _STOP_CODES, CallFailed, _code, _message, _quota,
                            _Session, _stop, batches)

ORIGIN_PREFIX = "markdown:"
LIST_PAGE = 200
RATE_WAIT_TOTAL_S = import_common.RATE_WAIT_TOTAL_S
MIRROR_WARNING = ("each run replaces the tags and properties of the imported notes' mirrors with "
                  "the values in the notes; edits made to them in Vinc are lost")
OUTSIDE = "outside the folder"

_LINK_RE = re.compile(r"(!?)\[\[([^\[\]|#^]*)((?:#|\^)[^\[\]|]*)?(?:\|([^\[\]]*))?\]\]")
_TAG_RE = re.compile(r"(?<![\w/#&])#([\w\-/]+)")
_FENCE_RE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M)
_DATAVIEW_RE = re.compile(r"^(```|~~~)\s*dataview(js)?\b", re.M)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_INLINE_FIELD_RE = re.compile(r"^\s*[-*]?\s*([A-Za-z_][\w\-]*)::")
_TAG_KEYS = ("tags", "tag")
_ALIAS_KEYS = ("aliases", "alias")
_SUPERSEDES = "supersedes"


@dataclass
class Note:
    rel: str
    title: str
    text: str
    front: dict
    body: str
    topic: str | None
    tags: list[str]
    props: dict
    aliases: list[str]
    links: list[tuple[str, str, bool]] = field(default_factory=list)
    dataview: int = 0
    front_error: str | None = None

    @property
    def origin(self) -> str:
        return ORIGIN_PREFIX + self.rel

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass
class Vault:
    root: Path
    notes: list[Note]
    skipped: list[dict]
    attachments: set[str]
    pairs: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    dangling: dict[str, list[str]] = field(default_factory=dict)
    embeds: list[dict] = field(default_factory=list)
    occurrences: int = 0


def _strings(value) -> list[str]:
    return link_strings(value)


def _tag_list(value) -> list[str]:
    out = []
    for item in _strings(value):
        for part in re.split(r"[,\s]+", item):
            part = part.strip().lstrip("#")
            if part:
                out.append(part)
    return out


def _code_free(body: str) -> str:
    return _INLINE_CODE_RE.sub("", _FENCE_RE.sub("", body))


def _body_tags(body: str) -> list[str]:
    return [t for t in _TAG_RE.findall(body) if not t.replace("/", "").isdigit()
            and not t.replace("/", "").replace("-", "").replace("_", "").isdigit()]


def _unique(items) -> list:
    seen, out = set(), []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _first(front: dict, keys) -> object:
    for key in keys:
        if key in front:
            return front[key]
    return None


def _inside(path: Path, base: Path) -> bool:
    try:
        return path.resolve(strict=True).is_relative_to(base)
    except (OSError, RuntimeError):
        return False


def _walk(base: Path, skipped: list[dict]):
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        here = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            full = here / name
            if name.startswith("."):
                continue
            if full.is_symlink():
                if not _inside(full, base):
                    skipped.append({"path": full.relative_to(base).as_posix(), "reason": OUTSIDE})
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            full = here / name
            if name.startswith("."):
                continue
            rel = full.relative_to(base).as_posix()
            if full.is_symlink() and not _inside(full, base):
                if full.suffix.lower() == ".md":
                    skipped.append({"path": rel, "reason": OUTSIDE})
                continue
            if full.is_file():
                yield full, rel


def _prop_text(value) -> str | None:
    text = scalar_text(value)
    if text is None and isinstance(value, list) and value and all(
            isinstance(i, list) and len(i) == 1 and isinstance(i[0], str) for i in value):
        return ", ".join(link_strings(value))
    return text


def _note(root: Path, path: Path, text: str, rel: str) -> Note:
    front, body, problem = read_front(text)
    plain = _code_free(body)
    folder = PurePosixPath(rel).parent.as_posix()
    domain = front.get("domain")
    topic = domain_hierarchy.normalize(domain) if isinstance(domain, str) and domain.strip() else (
        domain_hierarchy.normalize(folder) if folder not in ("", ".") else None)
    tags = _unique(_tag_list(_first(front, _TAG_KEYS)) + _body_tags(plain))
    aliases = [a.strip() for a in _strings(_first(front, _ALIAS_KEYS)) if a.strip()]
    props = {k: _prop_text(v) for k, v in front.items()
             if _prop_text(v) is not None and k not in _TAG_KEYS + _ALIAS_KEYS}
    note = Note(rel=rel, title=path.stem, text=text, front=front, body=body, topic=topic or None,
                tags=tags, props=props, aliases=aliases,
                dataview=len(_DATAVIEW_RE.findall(body)), front_error=problem)
    for key, value in front.items():
        if key in _TAG_KEYS + _ALIAS_KEYS:
            continue
        for item in _strings(value):
            for bang, target, _anchor, _alias in _LINK_RE.findall(item):
                note.links.append((target, key, bool(bang)))
    for line in plain.splitlines():
        inline = _INLINE_FIELD_RE.match(line)
        where = inline.group(1) if inline else "body"
        for bang, target, _anchor, _alias in _LINK_RE.findall(line):
            note.links.append((target, where, bool(bang)))
    return note


def read_vault(root: str | Path) -> Vault:
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise ValueError(f"not a directory: {root}")
    notes, skipped, attachments = [], [], set()
    for path, rel in _walk(base, skipped):
        if path.suffix.lower() != ".md":
            attachments.add(rel)
            continue
        try:
            text = path.read_bytes().decode("utf-8-sig")
        except UnicodeDecodeError:
            skipped.append({"path": rel, "reason": "not UTF-8 text"})
            continue
        except OSError as exc:
            skipped.append({"path": rel, "reason": f"unreadable: {type(exc).__name__}"})
            continue
        if not text.strip():
            skipped.append({"path": rel, "reason": "empty note"})
            continue
        notes.append(_note(base, path, text, rel))
    notes.sort(key=lambda n: n.rel)
    skipped.sort(key=lambda s: s["path"])
    vault = Vault(root=base, notes=notes, skipped=skipped, attachments=attachments)
    _link(vault)
    return vault


def _attachment(vault: Vault, target: str) -> bool:
    key = target.strip().casefold()
    return any(a.casefold() == key or a.casefold().endswith("/" + key) for a in vault.attachments)


def _link(vault: Vault) -> None:
    by_rel = {n.rel: n for n in vault.notes}
    index = LinkIndex((n.rel, n.aliases) for n in vault.notes)

    def resolve(target: str, source: Note) -> Note | None:
        hit = index.resolve(target, source.rel)
        return by_rel[hit] if hit else None
    for note in vault.notes:
        for target, where, embed in note.links:
            if embed:
                hit = resolve(target, note)
                vault.embeds.append({"from": note.rel, "target": target.strip(),
                                     "found": bool(hit) or _attachment(vault, target)})
                continue
            if not target.strip():
                continue
            vault.occurrences += 1
            hit = resolve(target, note)
            if hit is None:
                vault.dangling.setdefault(target.strip(), [])
                if note.rel not in vault.dangling[target.strip()]:
                    vault.dangling[target.strip()].append(note.rel)
                continue
            if hit is note:
                continue
            vault.pairs.setdefault((note.rel, hit.rel), set()).add(where)


def vault_to_dict(vault: Vault, *, namespace: str | None = None) -> dict:
    ns = str(namespace or vault.root.name)
    return {
        "namespace": ns,
        "notes": [
            {
                "rel": n.rel,
                "title": n.title,
                "origin": n.origin,
                "content_hash": n.content_hash,
                "topic": n.topic,
                "tags": list(n.tags),
                "props": dict(n.props),
                "aliases": list(n.aliases),
                "dataview": n.dataview,
                "text": n.text,
            }
            for n in vault.notes
        ],
        "skipped": [dict(s) for s in vault.skipped],
        "attachments": sorted(vault.attachments),
        "pairs": [
            {"src": src, "dst": dst, "wheres": sorted(wheres)}
            for (src, dst), wheres in sorted(vault.pairs.items())
        ],
        "dangling": [{"target": t, "from": list(s)} for t, s in sorted(vault.dangling.items())],
        "embeds": [dict(e) for e in vault.embeds],
        "occurrences": vault.occurrences,
    }


def _mirror(doc_id: str) -> str:
    return "concept:doc." + doc_id


def plan_edges(vault: Vault, doc_ids: dict[str, str]) -> tuple[list[dict], int]:
    edges, pending, related = [], 0, {}
    for (src, dst), wheres in sorted(vault.pairs.items()):
        if src not in doc_ids or dst not in doc_ids:
            pending += 1
            continue
        if _SUPERSEDES in wheres:
            edges.append({"from": _mirror(doc_ids[src]), "to": _mirror(doc_ids[dst]),
                          "type": "supersedes", "evidence": _SUPERSEDES})
        rest = wheres - {_SUPERSEDES}
        if rest:
            key = (src, dst) if (dst, src) not in related else (dst, src)
            related.setdefault(key, set()).update(rest)
    for (src, dst), wheres in related.items():
        edges.append({"from": _mirror(doc_ids[src]), "to": _mirror(doc_ids[dst]),
                      "type": "relates_to", "evidence": ", ".join(sorted(wheres))})
    return edges, pending


def mirror_nodes(vault: Vault, doc_ids: dict[str, str]) -> list[dict]:
    return [{"id": _mirror(doc_ids[n.rel]), "type": "concept", "tags": n.tags, "props": n.props}
            for n in vault.notes if n.rel in doc_ids]


def _listed(session: _Session) -> list[dict]:
    found, cursor = [], None
    while True:
        args = {"detail": "full", "limit": LIST_PAGE, **({"cursor": cursor} if cursor else {})}
        page = session("vinc_doc_list", args)
        found += page.get("docs") or []
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            return found


def _existing(session: _Session) -> dict[str, dict]:
    found = {}
    for doc in _listed(session):
        origin = str(doc.get("origin") or "")
        if origin.startswith(ORIGIN_PREFIX):
            found.setdefault(origin[len(ORIGIN_PREFIX):], doc)
    return found


def _unchanged(note: Note, doc: dict | None) -> bool:
    return bool(doc and doc.get("content_hash") == note.content_hash
                and str(doc.get("title") or "") == note.title)


def _put(session: _Session, note: Note, doc: dict | None, report: dict) -> dict:
    args = {"text": note.text, "title": note.title, "origin": note.origin}
    if doc and doc.get("doc_id"):
        args["doc_id"] = doc["doc_id"]
        if doc.get("origin"):
            args["origin"] = str(doc["origin"])
    if note.topic:
        args["topic"] = note.topic
    try:
        result = session("vinc_doc_put", args)
    except CallFailed as exc:
        if _code(exc.result) != "domain_limit_reached" or "topic" not in args:
            raise
        args.pop("topic")
        report["notes"]["topic_dropped"].append(note.rel)
        result = session("vinc_doc_put", args)
    if not isinstance(result, dict) or result.get("error") or result.get("executed") is False:
        raise CallFailed(result if isinstance(result, dict) else {"error": str(result)})
    return result


def _warn(report: dict, replaced: list[str]) -> None:
    report["notes"]["mirrors_replaced"] = replaced
    report["warning"] = MIRROR_WARNING if replaced else None


def _report(vault: Vault, *, dry_run: bool, target: str) -> dict:
    return import_common.report_skeleton(
        "import.markdown", dry_run=dry_run, target=target, folder=str(vault.root),
        notes={"found": len(vault.notes) + len(vault.skipped), "documents": 0, "written": 0,
                  "unchanged": 0, "would_write": 0, "skipped": list(vault.skipped), "failed": [],
                  "not_sent": 0, "topic_dropped": [], "mirrors_replaced": [],
                  "front_matter_unreadable": [{"path": n.rel, "reason": n.front_error}
                                              for n in vault.notes if n.front_error]},
        links={"occurrences": vault.occurrences, "resolved_pairs": len(vault.pairs),
                  "dangling": [{"target": t, "from": s} for t, s in sorted(vault.dangling.items())],
                  "embeds": vault.embeds,
                  "dataview_blocks": [{"path": n.rel, "blocks": n.dataview}
                                      for n in vault.notes if n.dataview],
                  "pending": 0},
        warning=None,
        edges={"planned": 0, "sent": 0, "created": 0, "unchanged": 0, "skipped_duplicate": 0,
               "ingests": 0, "warnings": []})


_stop_message = partial(import_common._stop_message, noun="notes")
_quota_fit = partial(import_common._quota_fit, noun="notes")


def run(vault: Vault, call: Callable[[str, dict], dict], *, dry_run: bool = False,
        target: str = "local", space: str = "personal", metered: bool = False,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        on_progress: Callable[[str, int, int], None] | None = None) -> dict:
    clock = clock or time.monotonic
    started = clock()
    report = _report(vault, dry_run=dry_run, target=target)
    session = _Session(call, sleep or time.sleep)
    try:
        quota = _quota(session("vinc_whoami", {}), space) if metered else None
        existing = _existing(session)
    except CallFailed as exc:
        code = _code(exc.result) or "read_failed"
        _stop(report, code, _stop_message(code, _message(exc.result), path=None, session=session,
                                          done=0, total=len(vault.notes)), exc.result)
        report["calls"]["made"] = session.made
        report["elapsed_s"] = round(clock() - started, 3)
        return report
    reads = session.made
    doc_ids = {rel: str(doc["doc_id"]) for rel, doc in existing.items() if doc.get("doc_id")}
    todo = [n for n in vault.notes if not _unchanged(n, existing.get(n.rel))]
    report["notes"]["unchanged"] = len(vault.notes) - len(todo)
    _warn(report, [n.rel for n in vault.notes if n.rel in doc_ids])
    full_ids = {**doc_ids, **{n.rel: n.rel for n in vault.notes}}
    full_edges, _ = plan_edges(vault, full_ids)
    batches_needed = math.ceil((len(vault.notes) + len(full_edges)) / BATCH_ITEMS)
    report["calls"]["planned"] = reads + len(todo) + batches_needed
    report["edges"]["planned"] = len(full_edges)
    if dry_run:
        report["notes"]["would_write"] = len(todo)
        if metered:
            report["quota"] = quota
        report["calls"]["made"] = session.made
        report["elapsed_s"] = round(clock() - started, 3)
        return report
    fit = _quota_fit(report, quota, len(todo), reads - 1, batches_needed) if metered else len(todo)
    report["notes"]["not_sent"] = len(todo) - fit
    if on_progress is not None:
        on_progress("notes", 0, fit)
    halted = False
    for index, note in enumerate(todo[:fit]):
        try:
            result = _put(session, note, existing.get(note.rel), report)
        except CallFailed as exc:
            code = _code(exc.result)
            if code == "outcome_unknown":
                report["notes"]["failed"].append({"path": note.rel, "error": _message(exc.result)})
            if code in _STOP_CODES:
                _stop(report, code, _stop_message(code, _message(exc.result), path=note.rel,
                                                  session=session, done=index, total=len(todo)),
                      exc.result, note.rel if code == "outcome_unknown" else None)
                report["notes"]["not_sent"] += fit - index - (code == "outcome_unknown")
                halted = True
                break
            report["notes"]["failed"].append({"path": note.rel, "error": _message(exc.result)})
            if on_progress is not None:
                on_progress("notes", index + 1, fit)
            continue
        doc_ids[note.rel] = str(result["doc_id"])
        report["notes"]["written"] += 0 if result.get("skipped") else 1
        report["notes"]["unchanged"] += 1 if result.get("skipped") else 0
        if on_progress is not None:
            on_progress("notes", index + 1, fit)
    report["notes"]["documents"] = sum(1 for n in vault.notes if n.rel in doc_ids)
    if halted or (report.get("stopped") and not report["notes"]["documents"]):
        _warn(report, [])
        report["calls"]["made"] = session.made
        report["elapsed_s"] = round(clock() - started, 3)
        return report
    edges, pending = plan_edges(vault, doc_ids)
    report["links"]["pending"] = pending
    _warn(report, [n.rel for n in vault.notes if n.rel in doc_ids and n.rel in existing])
    edge_batches = batches(mirror_nodes(vault, doc_ids) + edges, max_bytes=None)
    if on_progress is not None:
        on_progress("edges", 0, len(edge_batches))
    for b_idx, chunk in enumerate(edge_batches):
        payload = {"nodes": [i for i in chunk if "id" in i], "edges": [i for i in chunk if "from" in i]}
        try:
            result = session("vinc_ingest", payload)
        except CallFailed as exc:
            code = _code(exc.result) or "ingest_failed"
            _stop(report, code, _stop_message(code, _message(exc.result), path="the edges",
                                              session=session, done=len(todo), total=len(todo)),
                  exc.result)
            break
        report["edges"]["ingests"] += 1
        report["edges"]["sent"] += len(payload["edges"])
        merged = (result.get("merged") or {}).get("edges") or {}
        same = int(merged.get("unchanged") or 0)
        report["edges"]["created"] += int(merged.get("created") or 0) - same
        report["edges"]["unchanged"] += same
        report["edges"]["skipped_duplicate"] += int(merged.get("skipped_duplicate") or 0)
        report["edges"]["warnings"] += [w for w in result.get("warnings") or []
                                        if "edge" in str(w)][:20]
        if on_progress is not None:
            on_progress("edges", b_idx + 1, len(edge_batches))
        if result.get("error") or result.get("executed") is False:
            _stop(report, "ingest_failed", _message(result))
            break
    report["calls"]["made"] = session.made
    report["elapsed_s"] = round(clock() - started, 3)
    return report


def human(report: dict) -> str:
    notes, links, edges = report["notes"], report["links"], report["edges"]
    verb = "would write" if report.get("dry_run") else "written"
    head = [f"folder: {report['folder']}",
             f"notes: {notes['found']} found, {notes['would_write'] if report.get('dry_run') else notes['written']} "
             f"{verb}, {notes['unchanged']} unchanged, {len(notes['skipped'])} skipped, "
             f"{len(notes['failed'])} failed, {notes['not_sent']} not sent",
             f"links: {links['occurrences']} wikilinks, {links['resolved_pairs']} resolved pairs, "
             f"{len(links['dangling'])} dangling targets, {links['pending']} waiting for a note",
             f"edges: {edges['planned']} planned, {edges['sent']} sent in {edges['ingests']} ingests, "
             f"{edges['created']} new or changed, {edges['unchanged']} unchanged, "
             f"{edges['skipped_duplicate']} already present the other way",
            *(["note: " + report["warning"]] if report.get("warning") else [])]
    lines = [f"skipped: {s['path']} ({s['reason']})" for s in notes["skipped"]]
    lines += [f"front matter not read: {s['path']} ({s['reason']})"
              for s in notes.get("front_matter_unreadable", [])]
    lines += [f"failed: {f['path']} ({f['error']})" for f in notes["failed"]]
    lines += [f"dangling: {d['target']} (from {', '.join(d['from'])})" for d in links["dangling"]]
    lines += [f"embed: {e['target']} in {e['from']}" + ("" if e["found"] else " (not in the folder)")
              for e in links["embeds"]]
    lines += [f"dataview: {d['path']} has {d['blocks']} block(s), kept as text"
              for d in links["dataview_blocks"]]
    return import_common.human(head, report, lines)


COPY_DOC_ARGS = ("doc_id", "text", "title", "topic", "origin", "content_time", "valid_from",
                 "valid_until", "superseded_by")


def read_files(root: str | Path) -> dict[str, bytes]:
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        raise ValueError(f"not a directory: {root}")
    files = {}
    for path in sorted(base.rglob("*")):
        if path.is_file() and not path.is_symlink():
            files[path.relative_to(base).as_posix()] = path.read_bytes()
    return files


def is_store_copy(root: str | Path) -> bool:
    base = Path(root).expanduser()
    return (base / MANIFEST).is_file() or (base / legacy.MARKER).is_file()


def plan_copy(files: dict[str, bytes]) -> tuple[list[dict], list[dict], list[dict], dict, list[str]]:
    decoded = VaultCodec().decode(files)
    graph = decoded.graph
    docs = [{k: d[k] for k in COPY_DOC_ARGS if d.get(k) not in (None, "") or k == "text"}
            for d in graph.docs if isinstance(d.get("doc_id"), str)]
    ids = {MIRROR_PREFIX + d["doc_id"] for d in docs}
    if decoded.report.get("legacy"):
        replaced = sorted(ids)
    else:
        changed = set(decoded.changed)
        replaced = sorted(i for i in ids if decoded.paths.get(i) in changed)
    return docs, graph.nodes, graph.edges, decoded.report, replaced


def run_copy(files: dict[str, bytes], call: Callable[[str, dict], dict], *, folder: str,
             dry_run: bool = False, target: str = "local", space: str = "personal",
             metered: bool = False, sleep: Callable[[float], None] | None = None,
             clock: Callable[[], float] | None = None,
             on_progress: Callable[[str, int, int], None] | None = None) -> dict:
    clock = clock or time.monotonic
    started = clock()
    docs, nodes, edges, decoded_report, replaced = plan_copy(files)
    report = import_common.report_skeleton(
        "import.markdown", dry_run=dry_run, target=target, folder=folder, store_copy=True,
        notes={"found": len(docs) + len(nodes), "documents": len(docs), "written": 0, "unchanged": 0,
               "would_write": len(docs), "skipped": decoded_report.get("skipped", []), "failed": [],
               "not_sent": 0, "topic_dropped": [], "mirrors_replaced": [], "front_matter_unreadable": []},
        links={"occurrences": len(edges), "resolved_pairs": len(edges),
               "dangling": [{"target": d["target"], "from": [d["from"]]} for d in decoded_report.get("dangling", [])],
               "embeds": [], "dataview_blocks": [], "pending": 0},
        warning=None,
        edges={"planned": len(edges), "sent": 0, "created": 0, "unchanged": 0, "skipped_duplicate": 0,
               "ingests": 0, "warnings": []})
    report["calls"]["planned"] = len(docs) + math.ceil((len(nodes) + len(edges)) / BATCH_ITEMS)
    session = _Session(call, sleep or time.sleep)
    if dry_run:
        try:
            present = {str(d.get("doc_id")) for d in _listed(session)}
        except CallFailed as exc:
            code = _code(exc.result) or "read_failed"
            _stop(report, code, _message(exc.result), exc.result)
            present = set()
        _warn(report, sorted(MIRROR_PREFIX + d["doc_id"] for d in docs if d["doc_id"] in present))
        report["calls"]["planned"] += session.made
        report["calls"]["made"] = session.made
        report["elapsed_s"] = round(clock() - started, 3)
        return report
    report["notes"]["would_write"] = 0
    replaced_now = set()
    for index, doc in enumerate(docs):
        try:
            result = session("vinc_doc_put", dict(doc))
        except CallFailed as exc:
            code = _code(exc.result) or "doc_put_failed"
            report["notes"]["failed"].append({"path": doc["doc_id"], "error": _message(exc.result)})
            if code in _STOP_CODES:
                _stop(report, code, _message(exc.result), exc.result, doc["doc_id"])
                report["notes"]["not_sent"] = len(docs) - index - 1
                break
            continue
        report["notes"]["written" if not result.get("skipped") else "unchanged"] += 1
        mirror = MIRROR_PREFIX + doc["doc_id"]
        if not result.get("created"):
            replaced_now.add(mirror)
        if on_progress is not None:
            on_progress("notes", index + 1, len(docs))
    _warn(report, sorted(replaced_now))
    chunks = batches(nodes + edges, max_bytes=None)
    if not report.get("stopped"):
        for chunk in chunks:
            payload = {"nodes": [i for i in chunk if "id" in i], "edges": [i for i in chunk if "from" in i]}
            try:
                result = session("vinc_ingest", payload)
            except CallFailed as exc:
                _stop(report, _code(exc.result) or "ingest_failed", _message(exc.result), exc.result)
                break
            report["edges"]["ingests"] += 1
            report["edges"]["sent"] += len(payload["edges"])
            merged = (result.get("merged") or {}).get("edges") or {}
            same = int(merged.get("unchanged") or 0)
            report["edges"]["created"] += int(merged.get("created") or 0) - same
            report["edges"]["unchanged"] += same
            report["edges"]["warnings"] += [str(w) for w in result.get("warnings") or []][:20]
            if result.get("error") or result.get("executed") is False:
                _stop(report, "ingest_failed", _message(result))
                break
    report["calls"]["made"] = session.made
    report["elapsed_s"] = round(clock() - started, 3)
    return report


def run_cli(args, emit: Callable[[dict], int]) -> int:
    from .cli_output import usage_error
    try:
        target = import_common.resolve_target(args)
    except ValueError as exc:
        return usage_error(str(exc))
    copy = is_store_copy(args.folder)
    if copy and not codec_enabled():
        return usage_error(f"importing a Vinc export is switched off by {CODEC_FLAG}=0")
    try:
        files = read_files(args.folder) if copy else None
        vault = None if copy else read_vault(args.folder)
    except ValueError as exc:
        return usage_error(str(exc))
    except VaultError as exc:
        return usage_error(str(exc))
    with import_common.connect(args, target) as (call, wiring):
        report = (run_copy(files, call, folder=str(Path(args.folder).expanduser().resolve()),
                           dry_run=args.dry_run, target=target, **wiring) if copy
                  else run(vault, call, dry_run=args.dry_run, target=target, **wiring))
    code = import_common.emit_report(report, emit, human)
    stopped = import_common.stop_exit(report)
    if stopped is not None:
        return stopped
    if code == 0 and report["notes"]["failed"]:
        return 1
    return code
