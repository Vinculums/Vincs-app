from __future__ import annotations

import datetime as _dt

import copy
import hashlib
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from . import canon, pkns, validity
from .embedded_schema import (
    SCHEMA_VERSION, derived_table_specs, meta_table_specs, node_table_specs, rel_table_specs,
)
from .querybase import DOC_MIRROR_PREFIX, doc_id_of, is_conventions_doc_id


class TransferRefused(ValueError):
    pass


MAX_INVENTORY_ROWS = 5000
MAX_INVENTORY_BYTES = 32 * 1024 * 1024


_canonical = canon.canonical_json_ascii_v1


def fingerprint(snapshot: dict) -> str:
    manifest = getattr(snapshot["edges"], "manifest", None)
    if manifest is not None:
        if manifest.snapshot is not snapshot:
            raise TransferRefused("invalid_manifest_snapshot")
        return manifest.fingerprint()
    normalized = copy.deepcopy(snapshot)
    for group in ("nodes", "meta"):
        for rows in normalized[group].values():
            rows.sort(key=_canonical)
    normalized["edges"].sort(key=_canonical)
    return hashlib.sha256(_canonical(normalized).encode()).hexdigest()


def check_inventory_budget(snapshot, *, extra_rows=0, extra_bytes=0):
    count = len(snapshot["edges"]) + sum(len(rows) for group in ("nodes", "meta")
                                          for rows in snapshot[group].values())
    if count + extra_rows > MAX_INVENTORY_ROWS or len(_canonical(snapshot).encode()) + extra_bytes > MAX_INVENTORY_BYTES:
        raise TransferRefused("conversion_inventory_limit")


def verify_store_shape(store, *, vocabulary_owner: str | None = None) -> None:
    _ = vocabulary_owner
    own = vars(store).get("path") if hasattr(store, "__dict__") else None
    path = own or getattr(getattr(store, "_cfg", None), "data_dir", None)
    if not path:
        raise TransferRefused("external_store_state_unchecked")
    specs = {**node_table_specs(), **meta_table_specs()}
    have = store.table_names() - set(derived_table_specs())
    expected = set(specs) | {r["label"] for r in rel_table_specs()}
    if have != expected:
        raise TransferRefused("unsupported_schema_tables")
    for label, spec in specs.items():
        cols = {name for name, _ in store.table_columns(label) or []}
        if cols != set(spec["cols"]):
            raise TransferRefused("unsupported_schema_columns:" + label)
    for spec in rel_table_specs():
        label = spec["label"]
        cols = {name for name, _ in store.table_columns(label) or []}
        if cols != set(spec["props"]):
            raise TransferRefused("unsupported_schema_columns:" + label)


def read_snapshot(store, *, vocabulary_owner: str | None = None,
                  max_rows: int = MAX_INVENTORY_ROWS, max_bytes: int = MAX_INVENTORY_BYTES) -> dict:
    verify_store_shape(store, vocabulary_owner=vocabulary_owner)
    specs = {**node_table_specs(), **meta_table_specs()}
    result = {"schema_version": SCHEMA_VERSION, "nodes": {}, "meta": {}, "edges": []}
    remaining_rows, remaining_bytes = max_rows, max_bytes
    def bounded(q):
        nonlocal remaining_rows, remaining_bytes
        rows = [{k: v.isoformat() if isinstance(v, (_dt.date, _dt.datetime)) else v for k, v in r.items()}
                for r in store.run(q + f" LIMIT {remaining_rows + 1}", raw=True)]
        remaining_rows -= len(rows)
        remaining_bytes -= len(_canonical(rows).encode())
        if remaining_rows < 0 or remaining_bytes < 0:
            raise TransferRefused("conversion_inventory_limit")
        return rows
    for label, spec in specs.items():
        projection = ", ".join(f"n.{c} AS {c}" for c in spec["cols"])
        group = "meta" if label.startswith("_") else "nodes"
        result[group][label] = bounded(f"MATCH (n:{label}) RETURN {projection}")
    for spec in rel_table_specs():
        label, src, dst = spec["label"], spec["from"], spec["to"]
        fields = [f"a.{specs[src]['pk']} AS src", f"b.{specs[dst]['pk']} AS dst"]
        fields += [f"r.{c} AS {c}" for c in spec["props"]]
        rows = bounded(f"MATCH (a:{src})-[r:{label}]->(b:{dst}) RETURN {', '.join(fields)}")
        for row in rows:
            result["edges"].append({"label": label, "from_label": src, "to_label": dst,
                                    "from": row.pop("src"), "to": row.pop("dst"), "props": row})
    return result


@dataclass(frozen=True)
class Plan:
    source: str
    target: str
    topic: str
    before_hash: str
    selected: tuple[tuple[str, str], ...]
    documents: tuple[str, ...]
    blockers: tuple[str, ...]
    conventions_policy: str = "retain"
    preserved: tuple[str, ...] = ()

    @property
    def ready(self):
        return not self.blockers


KINDS = ("Concept", "Record", "Decision", "Episode", "LearnerPattern")
_KINDS = KINDS
REFERENCE = re.compile(r"\[\[([^\]\s|]+)(?:[^\]]*)\]\]")
_REFERENCE = REFERENCE
_ATTACHMENTS = {"attachment", "attachments", "file", "files", "blob", "blobs", "asset", "assets"}
_EXTERNAL_RESOURCE = re.compile(r"^(?:[A-Za-z]:[\\/]|(?:file|blob|s3|azure|gs|az|https?):|[/\\])", re.I)
_MANAGED_RESOURCE = re.compile(r"^(?:blob|s3|azure|gs|az):", re.I)
_IMAGE_REFERENCE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b[^>]*>", re.I)
_IMAGE_SOURCE = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]*)|<img\b[^>]*?\bsrc\s*=\s*[\"']?([^\"'\s>]*)", re.I)
HISTORY = ("_Tombstone", "_EdgeTombstone", "_DocTombstone")
_HISTORY = HISTORY


def rejection_disposition(row, source, logical, endpoint_state):
    a, b = row.get("a_id"), row.get("b_id")
    if (not isinstance(a, str) or not isinstance(b, str) or not a or not b or a == b
            or not a.startswith("concept:") or not b.startswith("concept:")
            or a != pkns.strip(a) or b != pkns.strip(b) or "|" in a or "|" in b
            or row.get("pair_key") != source + "|" + "|".join(sorted((a, b)))):
        return "unsupported_merge_rejection_key"
    states = {endpoint_state(ref) for ref in (a, b)}
    unknown = "merge_rejection_topic_membership_unknown:" + "+".join(sorted(states)) + ":" + row_digest(row["pair_key"])
    if any(state.startswith("ambiguous") for state in states):
        return unknown
    if states == {"selected"}:
        return "move"
    if "missing" in states and states <= {"selected", "missing"}:
        return "retain"
    if "selected" in states:
        return "merge_rejection_history_not_supported"
    if "missing" in states:
        return unknown
    return "outside"


def row_digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def concept_endpoint(matches, source):
    own = [match for match in matches if match[0] == "Concept" and match[1].get("owner_id") == source]
    return own if len(own) == 1 else matches


def endpoint_ambiguity(matches, source=None):
    if len(matches) != 1:
        kinds = sorted(f"{label}/{'own' if row.get('owner_id') == source else 'other'}" for label, row in matches)
        return "ambiguous_multiple(" + ",".join(kinds) + ")"
    return "ambiguous_kind" if matches[0][0] != "Concept" else "ambiguous_owner"


def retained_edge_deletion(label, row, source):
    return label == "_EdgeTombstone" and str(row.get("ekey") or "").startswith(source + pkns.SEP)


def tombstone_blocker(label, refs):
    return f"existing_tombstone_history_not_supported:{label}:{row_digest(chr(31).join(sorted(refs)))}"


def rejection_endpoint_state(snapshot, source, logical, ref):
    rows = [(label, row, row[node_table_specs()[label]["pk"]] == source + pkns.SEP + ref)
            for label in _KINDS + ("Bridge",) for row in snapshot["nodes"][label]
            if row[node_table_specs()[label]["pk"]] in (ref, source + pkns.SEP + ref)]
    matches = ([(label, row) for label, row, composed in rows if composed]
               or [(label, row) for label, row, _ in rows if row.get("owner_id") == source])
    matches = concept_endpoint(matches, source)
    if not matches:
        return "missing"
    if (len(matches) != 1 or matches[0][0] != "Concept"
            or matches[0][1].get("owner_id") != source):
        return endpoint_ambiguity(matches, source)
    return "selected" if ref in logical else "outside"


def deletion_references(label, row, source):
    fields = {"_Tombstone": ("node_id",), "_EdgeTombstone": ("src", "dst"),
              "_DocTombstone": ("doc_id",)}[label]
    refs = set()
    for field in fields:
        value = row.get(field)
        if not isinstance(value, str) or not value or (pkns.SEP in value and not value.startswith(source + pkns.SEP)):
            raise TransferRefused("unsupported_tombstone_identity")
        refs.add(pkns.strip(value))
    return refs


def retained_history_counts(snapshot, plan):
    logical = {pkns.strip(key) for _, key in plan.selected} | set(plan.documents)
    counts = dict.fromkeys(_HISTORY, 0)
    for label in _HISTORY:
        for row in snapshot["meta"][label]:
            if row.get("owner_id") != plan.source:
                continue
            try:
                refs = deletion_references(label, row, plan.source)
            except TransferRefused:
                continue
            if not refs & logical or retained_edge_deletion(label, row, plan.source):
                counts[label] += 1
    retained = sum(row.get("owner_id") == plan.source and rejection_disposition(
        row, plan.source, logical,
        lambda ref: rejection_endpoint_state(snapshot, plan.source, logical, ref)) == "retain"
        for row in snapshot["meta"]["_MergeRejection"])
    if retained:
        counts["_MergeRejection"] = retained
    return counts


def external_images(text):
    found = _IMAGE_REFERENCE.findall(text)
    if not found:
        return None
    sources = []
    for ref in found:
        match = _IMAGE_SOURCE.match(ref)
        sources.append((match.group(1) or match.group(2) or "") if match else "")
    return not any(_MANAGED_RESOURCE.match(src) for src in sources), len(found)


def _has_managed(value):
    if isinstance(value, dict):
        return any(_has_managed(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_managed(v) for v in value)
    return isinstance(value, str) and bool(_MANAGED_RESOURCE.match(value))


def preserved_reference_counts(plan):
    counts = {"external_references": 0, "external_attachments": 0}
    for item in plan.preserved:
        code = item.split(":", 1)[0]
        if code == "external_reference":
            counts["external_references"] += 1
        elif code == "external_attachment":
            counts["external_attachments"] += 1
    return counts


def referenced_ids(value):
    if isinstance(value, dict):
        for key, val in value.items():
            compact = re.sub(r"[^a-z0-9]", "", key.lower())
            if compact in ("docid", "supersededby", "nodeid", "ref") and isinstance(val, str) and val:
                yield pkns.strip(val)
            yield from referenced_ids(val)
    elif isinstance(value, list):
        for val in value:
            yield from referenced_ids(val)
    elif isinstance(value, str):
        yield from _REFERENCE.findall(value)


def _document_rows(rows, doc, *, ordered=False):
    if hasattr(rows, "where"):
        return rows.where(doc_id=doc, order_by="chunk_index" if ordered else "pk")
    matches = (r for r in rows if r["doc_id"] == doc)
    return sorted(matches, key=lambda r: r["chunk_index"]) if ordered else matches


def _row_by_key(rows, pk, key):
    if hasattr(rows, "get"):
        return rows.get(key)
    return next((r for r in rows if r[pk] == key), None)


def _validate_snapshot(snapshot: dict) -> set[str]:
    expected = {"schema_version", "nodes", "meta", "edges"}
    if set(snapshot) != expected:
        raise TransferRefused("unsupported_snapshot_fields:" + ",".join(sorted(set(snapshot) ^ expected)))
    specs = {**node_table_specs(), **meta_table_specs()}
    if set(snapshot["nodes"]) != set(node_table_specs()) or set(snapshot["meta"]) != set(meta_table_specs()):
        raise TransferRefused("incomplete_inventory")
    blocks = set()
    for label, rows in {**snapshot["nodes"], **snapshot["meta"]}.items():
        if not isinstance(rows, Sequence):
            raise TransferRefused("invalid_inventory_rows:" + label)
        wanted = set(specs[label]["cols"])
        for row in rows:
            if not isinstance(row, dict) or wanted - set(row):
                raise TransferRefused("incomplete_columns:" + label)
            if set(row) - wanted:
                blocks.add("incomplete_columns:" + label)
            if not isinstance(row[specs[label]["pk"]], str):
                raise TransferRefused("invalid_primary_key:" + label)
    relations = {(r["label"], r["from"], r["to"]): set(r["props"]) for r in rel_table_specs()}
    if not isinstance(snapshot["edges"], Sequence):
        raise TransferRefused("invalid_relationship_inventory")
    for edge in snapshot["edges"]:
        if not isinstance(edge, dict) or set(edge) != {"label", "from_label", "to_label", "from", "to", "props"}:
            raise TransferRefused("unsupported_relationship_fields")
        key = (edge["label"], edge["from_label"], edge["to_label"])
        if key not in relations or not isinstance(edge["props"], dict):
            raise TransferRefused("unsupported_relationship_schema")
        if set(edge["props"]) != relations[key]:
            blocks.add("unsupported_relationship_columns:" + edge["label"])
    return blocks


def _derived_topic_documents(snapshot, owner, within):
    from .document_topic import ranked_topics
    concepts = {row["concept_id"]: row for row in snapshot["nodes"]["Concept"]
                if row["owner_id"] == owner}
    authored = {doc_id_of(pkns.strip(key)): row["domain"].strip()
                for key, row in concepts.items()
                if pkns.strip(key).startswith(DOC_MIRROR_PREFIX) and row.get("domain")}
    owned = {row["doc_id"] for row in snapshot["meta"]["_DocMeta"] if row["owner_id"] == owner}
    chunks = {row["chunk_id"]: row["doc_id"] for row in snapshot["nodes"]["Chunk"]
              if row["owner_id"] in (owner, "") and row["doc_id"] in owned}
    counts = {}
    for edge in snapshot["edges"]:
        if (edge["label"], edge["from_label"], edge["to_label"]) != ("MENTIONS", "Chunk", "Concept"):
            continue
        doc = chunks.get(edge["from"])
        concept = concepts.get(edge["to"])
        domain = (concept.get("domain") or "").strip() if concept else ""
        if doc and domain:
            tally = counts.setdefault(doc, {})
            tally[domain] = tally.get(domain, 0) + 1
    return {pkns.strip(doc) for doc, tally in counts.items()
            if (topics := ranked_topics(tally, authored.get(pkns.strip(doc), ""))) and within(topics[0])}


def _derived_topic_bridges(snapshot, owner, within):
    endpoints = {(label, row[pk]): row for label, pk in (("Concept", "concept_id"),
                                                       ("Decision", "decision_id"))
                 for row in snapshot["nodes"][label]}
    candidates, refused = set(), set()
    for edge in snapshot["edges"]:
        if edge["label"] != "CONNECTS" or edge["from_label"] != "Bridge":
            continue
        key = edge["from"]
        candidates.add(key)
        endpoint = endpoints.get((edge["to_label"], edge["to"]))
        if endpoint is None or endpoint["owner_id"] != owner or not within(endpoint.get("domain")):
            refused.add(key)
    return candidates - refused


def plan_transfer(snapshot: dict, *, source: str, target: str, topic: str,
                  conventions_policy: str = "retain") -> Plan:
    blocks = _validate_snapshot(snapshot)
    preserved = set()
    if conventions_policy not in ("retain", "move_original"):
        raise TransferRefused("invalid_conventions_policy")
    if not source.startswith("user:") or pkns.SEP in source or not source[5:]:
        raise TransferRefused("personal_source_required")
    try:
        if not target.startswith("team:") or str(UUID(target[5:])) != target[5:]:
            raise ValueError
    except ValueError:
        raise TransferRefused("new_team_owner_required") from None
    if not topic or topic != topic.strip("/") or any(p in ("", ".", "..") for p in topic.split("/")):
        raise TransferRefused("explicit_topic_required")
    if snapshot.get("schema_version") != SCHEMA_VERSION:
        raise TransferRefused("unsupported_schema_version")
    specs = {**node_table_specs(), **meta_table_specs()}
    if set(snapshot["nodes"]) != set(node_table_specs()) or set(snapshot["meta"]) != set(meta_table_specs()):
        raise TransferRefused("incomplete_inventory")
    selected = set()
    within = lambda d: isinstance(d, str) and (d == topic or d.startswith(topic + "/"))
    derived_bridges = _derived_topic_bridges(snapshot, source, within)
    allrows = {**snapshot["nodes"], **snapshot["meta"]}
    for label, rows in allrows.items():
        pk = specs[label]["pk"]
        ids = [r[pk] for r in rows]
        if len(set(ids)) != len(ids):
            blocks.add("duplicate_primary_key:" + label)
        for row in rows:
            if set(row) != set(specs[label]["cols"]):
                blocks.add("incomplete_columns:" + label)
            if row.get("owner_id") == target:
                blocks.add("target_not_empty")
            if row.get("owner_id") != source:
                continue
            if label in _KINDS and within(row.get("domain")):
                selected.add((label, row[pk]))
            if label == "Bridge" and (within(row.get("source_domain")) or within(row.get("target_domain"))):
                if within(row.get("source_domain")) and within(row.get("target_domain")):
                    selected.add((label, row[pk]))
                else:
                    blocks.add("bridge_crosses_topic:" + row[pk])
            elif (label == "Bridge" and not row.get("source_domain") and not row.get("target_domain")
                  and row[pk] in derived_bridges):
                selected.add((label, row[pk]))
    if not selected:
        blocks.add("empty_topic")
    for row in snapshot["meta"]["_SyncMeta"]:
        if target in row["key"]:
            blocks.add("target_has_metadata")
    if any(r["owner_id"] == source for r in snapshot["nodes"]["Entity"]):
        blocks.add("entity_topic_membership_not_supported")
    docs = {doc_id_of(pkns.strip(nid)) for label, nid in selected
            if label == "Concept" and pkns.strip(nid).startswith(DOC_MIRROR_PREFIX)}
    docs.update(_derived_topic_documents(snapshot, source, within))
    metas = {r["doc_id"]: r for r in snapshot["meta"]["_DocMeta"]}
    for doc in docs:
        dkey = source + pkns.SEP + doc if (source + pkns.SEP + doc) in metas else doc
        tkeys = {source + pkns.SEP + doc, doc}
        if any(r["doc_id"] in tkeys and (r["doc_id"] == source + pkns.SEP + doc or r.get("owner_id") in (source, None, ""))
               for r in snapshot["meta"]["_DocTombstone"]):
            code = "document_tombstone_conflicts_with_live_doc" if dkey in metas else "existing_tombstone_history_not_supported"
            blocks.add(code + ":" + doc)
        if dkey not in metas or metas[dkey].get("owner_id") != source:
            blocks.add("document_owner_missing:" + doc)
            continue
        if (is_conventions_doc_id(doc) or metas[dkey].get("origin") == "vinc:conventions") and conventions_policy != "move_original":
            blocks.add("owner_conventions_require_separate_decision:" + doc)
        successor = metas[dkey].get("superseded_by")
        if successor and pkns.strip(successor) not in docs:
            blocks.add("external_document_successor:" + successor)
        chunks = _document_rows(snapshot["nodes"]["Chunk"], dkey, ordered=True)
        digest = hashlib.sha256()
        chunk_keys = set()
        count = 0
        offset = 0
        for i, chunk in enumerate(chunks):
            count += 1
            chunk_keys.add(chunk["chunk_id"])
            digest.update((chunk["text"] or "").encode())
            if (chunk["owner_id"] != source or chunk["chunk_index"] != i
                    or chunk["char_start"] != offset or chunk["char_end"] != offset + len(chunk["text"] or "")):
                blocks.add("document_chunks_not_intact:" + doc)
            offset = chunk["char_end"]
        if count != metas[dkey]["chunk_count"] or digest.hexdigest() != metas[dkey]["content_hash"]:
            blocks.add("document_integrity_failed:" + doc)
        for label in ("Chunk", "ChunkVec"):
            for row in _document_rows(snapshot["nodes"][label], dkey):
                if row["doc_id"] == dkey:
                    if row["owner_id"] != source:
                        blocks.add("shared_document_owner:" + doc)
                    selected.add((label, row[specs[label]["pk"]]))
        selected.add(("_DocMeta", dkey))
        for vector in _document_rows(snapshot["nodes"]["ChunkVec"], dkey):
            if vector["doc_id"] == dkey and vector["chunk_id"] not in chunk_keys:
                blocks.add("chunk_vector_join_mismatch:" + doc)
    logical = {pkns.strip(nid) for _, nid in selected}
    for label, rows in allrows.items():
        if label not in _KINDS + ("Bridge", "Chunk", "_DocMeta"):
            continue
        for row in rows:
            if row.get("owner_id") != source:
                continue
            key = row[specs[label]["pk"]]
            props = row.get("props")
            fields = dict(row)
            if props:
                try:
                    fields["props"] = json.loads(props)
                except (TypeError, ValueError):
                    blocks.add("opaque_props:" + key)
            refs = set(referenced_ids(fields))
            if (label, key) in selected:
                for ref in refs - (logical | docs):
                    preserved.add("external_reference:" + ref)
            elif refs & (logical | docs):
                blocks.add("incoming_reference:" + key)
    for edge in snapshot["edges"]:
        a, b = (edge["from_label"], edge["from"]), (edge["to_label"], edge["to"])
        if a not in selected and b not in selected:
            owned = any(r.get("owner_id") == source and r[specs[label]["pk"]] == key
                        for label, key in (a, b) for r in allrows[label])
            if owned and set(referenced_ids(edge["props"])) & (logical | docs):
                blocks.add("incoming_reference:relationship")
    for row in snapshot["nodes"]["NodeVec"]:
        if row["owner_id"] == source and row["node_id"] in logical:
            selected.add(("NodeVec", row["vec_id"]))
            if row["vec_id"] != source + "#" + row["node_id"]:
                blocks.add("unsupported_node_vector_key")
    for edge in snapshot["edges"]:
        a, b = (edge["from_label"], edge["from"]), (edge["to_label"], edge["to"])
        sa, sb = a in selected, b in selected
        if sa != sb:
            other = b if sa else a
            if other[0] != "Domain" or not within(other[1]) or edge["label"] not in ("IN_DOMAIN", "CROSSES"):
                blocks.add("boundary_relation:" + edge["label"] + ":" + pkns.strip(other[1]))
        if sa or sb:
            for ref in _REFERENCE.findall(str(edge["props"].get("evidence") or "")):
                if ref not in logical and ref not in docs:
                    preserved.add("external_reference:" + ref)
    for label, nid in tuple(selected):
        row = _row_by_key(allrows[label], specs[label]["pk"], nid)
        if "theme_id" in row and row["theme_id"]:
            blocks.add("owner_vocabulary_not_supported:" + nid)
        source_file = str(row.get("source_file") or "")
        if label not in ("Chunk", "Concept") and (_EXTERNAL_RESOURCE.match(source_file) or "/" in source_file or "\\" in source_file):
            blocks.add("external_source_file_not_supported:" + nid)
        if "props" in row and row["props"]:
            try:
                props = json.loads(row["props"])
            except (TypeError, ValueError):
                blocks.add("opaque_props:" + nid)
                props = {}
            def inspect(value):
                if isinstance(value, dict):
                    for key, val in value.items():
                        compact = re.sub(r"[^a-z0-9]", "", key.lower())
                        if (compact in _ATTACHMENTS or compact in (
                                "attachmenturl", "attachmentpath", "asseturl", "bloburi",
                                "filepath", "filepaths", "fileurl")) and val:
                            if _has_managed(val):
                                blocks.add("external_attachments_not_supported:managed:" + nid)
                            else:
                                preserved.add("external_attachment:" + nid)
                        if compact in ("vocabulary", "themeid") and val:
                            blocks.add("owner_vocabulary_not_supported:" + nid)
                        if compact in ("graphmd", "conventions") and val:
                            blocks.add("owner_conventions_require_separate_decision:" + nid)
                        if compact in ("docid", "supersededby", "nodeid", "ref") and val and isinstance(val, str):
                            if val not in logical and val not in docs:
                                preserved.add("external_reference:" + val)
                        inspect(val)
                elif isinstance(value, list):
                    for val in value:
                        inspect(val)
                elif isinstance(value, str):
                    if _MANAGED_RESOURCE.match(value):
                        blocks.add("external_resource_reference_not_supported:" + nid)
                    image = external_images(value)
                    if image:
                        if image[0]:
                            preserved.add("external_attachment:" + nid)
                        else:
                            blocks.add("external_attachments_not_supported:managed_image:" + nid)
                    for ref in _REFERENCE.findall(value):
                        if ref not in logical and ref not in docs:
                            preserved.add("external_reference:" + ref)
            inspect(props)
        if label == "Chunk":
            image = external_images(row["text"] or "")
            if image:
                if image[0]:
                    preserved.add("external_attachment:" + nid)
                else:
                    blocks.add("external_attachments_not_supported:managed_image:" + nid)
            for ref in _REFERENCE.findall(row["text"] or ""):
                if ref not in logical and ref not in docs:
                    preserved.add("external_reference:" + ref)
    for row in snapshot["meta"]["_SyncBase"]:
        if row["node_id"] == source + pkns.SEP + pkns.strip(row["node_id"]) and pkns.strip(row["node_id"]) in logical:
            selected.add(("_SyncBase", row["node_id"]))
    for row in snapshot["meta"]["_MergeRejection"]:
        if row["owner_id"] == source:
            refs = {pkns.strip(row["a_id"] or ""), pkns.strip(row["b_id"] or "")}
            disposition = rejection_disposition(row, source, logical,
                lambda ref: rejection_endpoint_state(snapshot, source, logical, ref))
            if disposition == "move":
                selected.add(("_MergeRejection", row["pair_key"]))
                for ref in set(referenced_ids(row["note"])) - (logical | docs):
                    preserved.add("external_reference:" + ref)
            elif disposition not in ("retain", "outside"):
                blocks.add(disposition)
            if disposition != "move" and set(referenced_ids(row["note"])) & (logical | docs):
                blocks.add("incoming_reference:merge_rejection")
    for label in _HISTORY:
        for row in snapshot["meta"][label]:
            if row.get("owner_id") == source:
                try:
                    refs = deletion_references(label, row, source)
                except TransferRefused as exc:
                    blocks.add(str(exc))
                    continue
                if refs & (logical | docs) and not retained_edge_deletion(label, row, source):
                    blocks.add(tombstone_blocker(label, refs & (logical | docs)))
    for label, nid in selected:
        if label in _KINDS + ("Bridge",) and not nid.startswith(source + pkns.SEP):
            blocks.add("namespaced_node_key_required:" + nid)
    conventions = [row for row in snapshot["meta"]["_DocMeta"]
                   if row["owner_id"] == source and (is_conventions_doc_id(pkns.strip(row["doc_id"]))
                                                     or row.get("origin") == "vinc:conventions")]
    if conventions_policy == "move_original" and any(pkns.strip(row["doc_id"]) in docs for row in conventions):
        if len(conventions) != 1 or not is_conventions_doc_id(pkns.strip(conventions[0]["doc_id"])):
            blocks.add("ambiguous_owner_conventions")
    return Plan(source, target, topic, fingerprint(snapshot), tuple(sorted(selected)), tuple(sorted(docs)), tuple(sorted(blocks)), conventions_policy,
                tuple(sorted(preserved)))


def mapped_rejection_key(key: str, source: str, target: str) -> str:
    prefix = source + "|"
    if not key.startswith(prefix):
        raise TransferRefused("unsupported_merge_rejection_key")
    return target + "|" + key[len(prefix):]


def transformed_snapshot(snapshot: dict, plan: Plan, *, stamp: str) -> dict:
    if not plan.ready:
        raise TransferRefused(";".join(plan.blockers))
    if fingerprint(snapshot) != plan.before_hash:
        raise TransferRefused("plan_stale")
    out = copy.deepcopy(snapshot)
    specs = {**node_table_specs(), **meta_table_specs()}
    selected, mapping = set(plan.selected), {}
    for label, nid in selected:
        if label == "NodeVec":
            row = next(r for r in out["nodes"][label] if r["vec_id"] == nid)
            new = plan.target + "#" + row["node_id"]
            if nid != plan.source + "#" + row["node_id"]:
                raise TransferRefused("unsupported_node_vector_key")
        elif label == "_MergeRejection":
            new = mapped_rejection_key(nid, plan.source, plan.target)
        else:
            new = plan.target + pkns.SEP + pkns.strip(nid) if nid.startswith(plan.source + pkns.SEP) else nid
        mapping[(label, nid)] = new
    seqs = {r["key"]: int(r["value"]) for r in out["meta"]["_SyncMeta"] if r["key"].startswith("seq:")}
    def seq(owner):
        key = "seq:" + owner
        seqs[key] = seqs.get(key, 0) + 1
        return seqs[key]
    for group in ("nodes", "meta"):
        for label, rows in out[group].items():
            pk = specs[label]["pk"]
            for row in rows:
                old = row[pk]
                if (label, old) not in selected:
                    continue
                row[pk] = mapping[(label, old)]
                if "owner_id" in row:
                    row["owner_id"] = plan.target
                if label == "ChunkVec" and row["chunk_id"].startswith(plan.source + pkns.SEP):
                    row["chunk_id"] = plan.target + pkns.SEP + pkns.strip(row["chunk_id"])
                if label in ("Chunk", "ChunkVec") and row["doc_id"].startswith(plan.source + pkns.SEP):
                    row["doc_id"] = plan.target + pkns.SEP + pkns.strip(row["doc_id"])
                if "sync_seq" in row:
                    row["sync_seq"] = seq(plan.target)
                    row["updated_at"] = stamp
                    if "rev" in row:
                        row["rev"] = int(row["rev"] or 0) + 1
                if label in _KINDS + ("Bridge",):
                    out["meta"]["_Tombstone"].append({"node_id": old, "label": label,
                        "owner_id": plan.source, "deleted_at": stamp, "rev": row.get("rev") or 1,
                        "sync_seq": seq(plan.source), "origin": "topic-transfer"})
                if label == "_DocMeta":
                    out["meta"]["_DocTombstone"].append({"doc_id": old, "owner_id": plan.source,
                        "deleted_at": stamp, "sync_seq": seq(plan.source)})
                marker = "topic-transfer:moved:" + plan.source + ":" + label + ":" + pkns.strip(old)
                out["meta"]["_SyncMeta"].append({"key": marker, "value": plan.target})
    for edge in out["edges"]:
        edge["from"] = mapping.get((edge["from_label"], edge["from"]), edge["from"])
        edge["to"] = mapping.get((edge["to_label"], edge["to"]), edge["to"])
    for key, value in seqs.items():
        rows = [r for r in out["meta"]["_SyncMeta"] if r["key"] == key]
        if rows:
            rows[0]["value"] = str(value)
        else:
            out["meta"]["_SyncMeta"].append({"key": key, "value": str(value)})
    for label, rows in {**out["nodes"], **out["meta"]}.items():
        pk = specs[label]["pk"]
        if len({r[pk] for r in rows}) != len(rows):
            raise TransferRefused("key_collision:" + label)
    return out


def write_difference(store, before: dict, after: dict, *, vocabulary_owner=None, verify_snapshot=None):
    specs = {**node_table_specs(), **meta_table_specs()}
    for group in ("nodes", "meta"):
        for label, rows in after[group].items():
            pk = specs[label]["pk"]
            old = {r[pk]: r for r in before[group][label]}
            for row in rows:
                if old.get(row[pk]) == row:
                    continue
                setters = ", ".join(f"n.{c}=" + validity.cast_value(c, f"${c}") for c in row if c != pk)
                params = {c: validity.param(c, v) for c, v in row.items()}
                store.run(f"MERGE (n:{label} {{{pk}:${pk}}})" + (" SET " + setters if setters else ""), params, raw=True)
    fault_point("nodes")
    old_edges = Counter(_canonical(e) for e in before["edges"])
    for edge in after["edges"]:
        encoded = _canonical(edge)
        if old_edges[encoded]:
            old_edges[encoded] -= 1
            continue
        sp, dp = specs[edge["from_label"]]["pk"], specs[edge["to_label"]]["pk"]
        props = ", ".join(f"{c}:${c}" for c in edge["props"])
        store.run(f"MATCH (a:{edge['from_label']}), (b:{edge['to_label']}) "
                  f"WHERE a.{sp}=$src AND b.{dp}=$dst CREATE (a)-[:{edge['label']}"
                  + (" {" + props + "}" if props else "") + "]->(b)",
                  {"src": edge["from"], "dst": edge["to"], **edge["props"]}, raw=True)
    fault_point("edges")
    for group in ("nodes", "meta"):
        for label, rows in before[group].items():
            pk = specs[label]["pk"]
            keep = {r[pk] for r in after[group][label]}
            for row in rows:
                if row[pk] not in keep:
                    store.run(f"MATCH (n:{label}) WHERE n.{pk}=$key DETACH DELETE n", {"key": row[pk]}, raw=True)
    fault_point("delete")
    observed = (verify_snapshot() if verify_snapshot is not None else
                read_snapshot(store, vocabulary_owner=vocabulary_owner))
    if fingerprint(observed) != fingerprint(after):
        raise TransferRefused("payload_verification_failed")
    from . import identifiers
    identifiers.sync_snapshot_diff(store, before, after)


_write_difference = write_difference


_FAULT_HOOK = None


def fault_point(point: str) -> None:
    if _FAULT_HOOK is not None:
        _FAULT_HOOK(point)


