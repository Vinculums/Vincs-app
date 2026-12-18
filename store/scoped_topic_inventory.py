from __future__ import annotations

import datetime as _dt
import json
import time
from dataclasses import dataclass

from . import pkns
from .canon import canonical_json_ascii_v1 as canonical
from .embedded_schema import SCHEMA_VERSION, meta_table_specs, node_table_specs, rel_table_specs
from .querybase import DOC_MIRROR_PREFIX, doc_id_of, mirror_id
from .topic_transfer import (
    MAX_INVENTORY_BYTES, MAX_INVENTORY_ROWS, TransferRefused, KINDS,
    check_inventory_budget, referenced_ids, verify_store_shape, mapped_rejection_key,
    HISTORY, rejection_disposition, endpoint_ambiguity, tombstone_blocker, concept_endpoint,
)
from .topic_manifest import ManifestLimit

PAGE_ROWS = 128
PAGE_BYTES = 4 * 1024 * 1024
BATCH_KEYS = 32
SCAN_ROWS = 100_000
SCAN_SECONDS = 120


@dataclass(frozen=True)
class ScopedInventory:
    snapshot: dict
    blockers: tuple[str, ...]
    inspected_rows: int
    retained_rows: int
    retained_bytes: int


class InventoryReader:
    def __init__(self, store, *, scan_rows=SCAN_ROWS, scan_seconds=SCAN_SECONDS):
        self.store = store
        self.scan_rows, self.scan_seconds = scan_rows, scan_seconds
        self.started = time.monotonic()
        self.inspected = 0

    def page(self, query, params=None):
        rows = [{k: v.isoformat() if isinstance(v, (_dt.date, _dt.datetime)) else v for k, v in r.items()}
                for r in self.store.run(query, params or None, raw=True)]
        self.inspected += len(rows)
        for reason, observed, limit in (
                ("page_rows", len(rows), PAGE_ROWS),
                ("page_bytes", len(canonical(rows).encode()), PAGE_BYTES),
                ("scan_rows", self.inspected, self.scan_rows),
                ("scan_seconds", time.monotonic() - self.started, self.scan_seconds)):
            if observed > limit:
                raise ManifestLimit(reason, observed=observed, limit=limit)
        return rows

    def scan(self, head, projection, order, params=None, *, ordered=False):
        width = PAGE_ROWS
        if not ordered:
            while True:
                try:
                    first = self.page(f"{head} RETURN {projection} LIMIT {width}", params)
                    break
                except ManifestLimit as exc:
                    if exc.reason != 'page_bytes':raise
                    if width == 1:raise ManifestLimit('single_row_bytes', **exc.details) from None
                    width = max(1, width // 2)
            if len(first) < width:
                yield from first
                return
        offset = 0
        while True:
            try:
                rows = self.page(f"{head} RETURN {projection} ORDER BY {order} "
                                 f"SKIP {offset} LIMIT {width}", params)
            except ManifestLimit as exc:
                if exc.reason != 'page_bytes':raise
                if width == 1:raise ManifestLimit('single_row_bytes', **exc.details) from None
                width = max(1,width // 2)
                continue
            yield from rows
            if len(rows) < width:
                return
            offset += len(rows)

    def one(self, query, params=None):
        rows = self.page(query + " LIMIT 2", params)
        if len(rows) > 1:
            raise TransferRefused("duplicate_primary_key")
        return rows[0] if rows else None

    def exists(self, query, params=None):
        return bool(self.page(query + " LIMIT 1", params))


_Reader = InventoryReader


def node_projection(label, *, omit_embedding=False):
    specs = {**node_table_specs(), **meta_table_specs()}
    return ", ".join(f"n.{c} AS {c}" for c in specs[label]["cols"]
                     if not (omit_embedding and c == "embedding"))


_node_projection = node_projection


def _batches(values):
    values = sorted(set(values))
    for offset in range(0, len(values), BATCH_KEYS):
        yield values[offset:offset + BATCH_KEYS]


def read_scoped_inventory(store, *, source: str, target: str, topic: str,
                          after: bool = False, verify_shape: bool = True,
                          manifest=None, scan_rows=SCAN_ROWS, scan_seconds=SCAN_SECONDS) -> ScopedInventory:
    if verify_shape:
        verify_store_shape(store, vocabulary_owner=source)
    specs = {**node_table_specs(), **meta_table_specs()}
    reader = _Reader(store, scan_rows=scan_rows, scan_seconds=scan_seconds)
    max_rows = manifest.max_rows if manifest else MAX_INVENTORY_ROWS
    max_bytes = manifest.max_bytes if manifest else MAX_INVENTORY_BYTES
    owner = target if after else source
    result = {"schema_version": SCHEMA_VERSION,
              "nodes": {label: [] for label in node_table_specs()},
              "meta": {label: [] for label in meta_table_specs()}, "edges": []}
    if manifest is not None:
        result = manifest.snapshot
    blockers = set()
    retained = set()
    retained_bytes = 0

    def keep(label, row):
        nonlocal retained_bytes
        if row is None:
            raise TransferRefused("incomplete_inventory")
        pk = specs[label]["pk"]
        identity = (label, row[pk])
        if identity in retained:
            return
        retained.add(identity)
        result["meta" if label.startswith("_") else "nodes"][label].append(row)
        retained_bytes += len(canonical(row).encode())
        if len(retained) + len(result["edges"]) > max_rows or retained_bytes > max_bytes:
            raise ManifestLimit("retained_payload", rows=len(retained) + len(result["edges"]),
                                bytes=retained_bytes, row_limit=max_rows, byte_limit=max_bytes)

    def exact(label, key):
        pk = specs[label]["pk"]
        return reader.one(f"MATCH (n:{label}) WHERE n.{pk}=$key RETURN {_node_projection(label)}",
                          {"key": key})

    def matching(label, keys, *, ids_only=False):
        pk = specs[label]["pk"]
        projection = f"n.{pk} AS id" if ids_only else _node_projection(label)
        def fetch(batch):
            try:
                rows = reader.page(f"MATCH (n:{label}) WHERE n.{pk} IN $keys "
                                   f"RETURN {projection} ORDER BY n.{pk}", {"keys": batch})
            except ManifestLimit as exc:
                if exc.reason != 'page_bytes':raise
                if len(batch)==1:raise ManifestLimit('single_row_bytes', **exc.details) from None
                middle=len(batch)//2
                yield from fetch(batch[:middle]);yield from fetch(batch[middle:])
                return
            yield from rows
        for batch in _batches(keys):
            yield from fetch(batch)

    def within(value):
        return isinstance(value, str) and (value == topic or value.startswith(topic + "/"))

    def bridge_endpoints_within(key):
        seen, complete = False, True
        for label, pk in (("Concept", "concept_id"), ("Decision", "decision_id")):
            for end in reader.scan(
                    f"MATCH (b:Bridge)-[r:CONNECTS]->(n:{label}) WHERE b.bridge_id=$key",
                    "n.owner_id AS owner, n.domain AS domain", f"n.{pk}, r.role", {"key": key}):
                seen = True
                complete = complete and end["owner"] == owner and within(end["domain"])
        return seen and complete

    for label in KINDS + ("Bridge",):
        pk = specs[label]["pk"]
        candidates = []
        coordinate = (f"n.{pk} AS id, n.source_domain AS source_domain, "
                      "n.target_domain AS target_domain" if label == "Bridge" else
                      f"n.{pk} AS id, n.domain AS domain")
        for row in reader.scan(f"MATCH (n:{label}) WHERE n.owner_id=$owner",
                               coordinate, f"n.{pk}", {"owner": owner}):
            if label == "Bridge":
                left, right = within(row["source_domain"]), within(row["target_domain"])
                chosen = left and right
                if not row["source_domain"] and not row["target_domain"]:
                    chosen = bridge_endpoints_within(row["id"])
                if left != right and not after:
                    blockers.add("bridge_crosses_topic:" + row["id"])
            else:
                chosen = within(row["domain"])
            if chosen:
                candidates.append(row["id"])
                if len(candidates) > max_rows:
                    raise ManifestLimit("retained_rows", observed=len(candidates), limit=max_rows)
        found = 0
        for row in matching(label, candidates):
            keep(label, row)
            found += 1
        if found != len(candidates):
            raise TransferRefused("incomplete_inventory")

    selected = set(retained)
    docs = {doc_id_of(pkns.strip(nid)) for label, nid in selected
            if label == "Concept" and pkns.strip(nid).startswith(DOC_MIRROR_PREFIX)}
    from .document_topic import ranked_topics
    def include_derived(doc, primary):
        ldoc = pkns.strip(doc) if doc else ""
        if not ldoc or ldoc in docs or not within(primary):
            return
        meta = exact("_DocMeta", owner + pkns.SEP + ldoc) or exact("_DocMeta", ldoc)
        if meta is None or meta["owner_id"] != owner:
            return
        authored = ""
        for key in (owner + pkns.SEP + mirror_id(ldoc), mirror_id(ldoc)):
            mirror = exact("Concept", key)
            if mirror is not None and mirror["owner_id"] == owner and mirror.get("domain"):
                authored = mirror["domain"].strip()
                break
        if within(authored or primary):
            docs.add(ldoc)
    current, best, weight = None, "", 0
    for row in reader.scan(
            "MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) "
            "WHERE c.owner_id=$owner AND (ch.owner_id=$owner OR ch.owner_id='')",
            "ch.doc_id AS doc_id, trim(c.domain) AS domain, count(*) AS n",
            "doc_id, domain", {"owner": owner}, ordered=True):
        doc, domain = pkns.strip(row["doc_id"] or ""), row["domain"] or ""
        if doc != current:
            include_derived(current, best)
            current, best, weight = doc, "", 0
        if doc and domain:
            count = int(row["n"])
            winner = ranked_topics({best: weight, domain: count} if best else {domain: count})[0]
            if winner == domain:
                best, weight = domain, count
    include_derived(current, best)
    logical = {pkns.strip(nid) for _, nid in selected}
    doc_keys = {owner + pkns.SEP + d for d in docs} | set(docs)

    for row in matching("_DocMeta", doc_keys):
        keep("_DocMeta", row)
    from .querybase import is_conventions_doc_id
    if any(is_conventions_doc_id(doc) for doc in docs):
        reserved = 0
        for row in reader.scan("MATCH (n:_DocMeta) WHERE n.owner_id=$owner AND "
                               "(n.doc_id='graph.md' OR n.doc_id=$own_leg OR "
                               "n.doc_id STARTS WITH 'graph.md~' OR n.doc_id STARTS WITH $own_pre "
                               "OR n.origin='vinc:conventions')",
                               "n.doc_id AS doc_id, n.origin AS origin", "n.doc_id",
                               {"owner": owner, "own_leg": owner + pkns.SEP + "graph.md",
                                "own_pre": owner + pkns.SEP + "graph.md~"}):
            if is_conventions_doc_id(pkns.strip(row["doc_id"])) or row["origin"] == "vinc:conventions":
                reserved += 1
        if reserved != 1:
            blockers.add("ambiguous_owner_conventions")
    for label in ("Chunk", "ChunkVec"):
        pk = specs[label]["pk"]
        for batch in _batches(doc_keys):
            for row in reader.scan(f"MATCH (n:{label}) WHERE n.doc_id IN $docs",
                                   _node_projection(label), f"n.{pk}", {"docs": batch}):
                keep(label, row)
    for row in matching("_DocTombstone", doc_keys):
        keep("_DocTombstone", row)

    node_vectors = []
    vector_nodes = {}
    for row in reader.scan("MATCH (n:NodeVec) WHERE n.owner_id=$owner",
                           "n.vec_id AS id, n.node_id AS node_id", "n.vec_id", {"owner": owner}):
        if row["node_id"] in logical:
            node_vectors.append(row["id"])
            vector_nodes[row['id']] = row['node_id']
            if len(node_vectors) > max_rows:
                raise ManifestLimit("retained_rows", observed=len(node_vectors), limit=max_rows)
    found = 0
    for row in matching("NodeVec", node_vectors):
        keep("NodeVec", row)
        found += 1
    if found != len(node_vectors):
        raise TransferRefused("incomplete_inventory")
    for row in matching("_SyncBase", (owner + pkns.SEP + logical_id for logical_id in logical)):
        keep("_SyncBase", row)

    retained_rejections = set()
    rejection_endpoints = {}

    def rejection_endpoint(ref):
        if after and ref in logical:
            return "selected"
        if ref in rejection_endpoints:
            return rejection_endpoints[ref]
        matches = ([(label, row) for label in KINDS + ("Bridge",)
                    if (row := exact(label, source + pkns.SEP + ref)) is not None]
                   or [(label, row) for label in KINDS + ("Bridge",)
                       if (row := exact(label, ref)) is not None and row["owner_id"] == source])
        matches = concept_endpoint(matches, source)
        if not matches:
            state = "missing"
        elif len(matches) != 1 or matches[0][0] != "Concept" or matches[0][1]["owner_id"] != source:
            state = endpoint_ambiguity(matches, source)
        else:
            state = "selected" if ref in logical else "outside"
        rejection_endpoints[ref] = state
        return state

    for row in reader.scan("MATCH (n:_MergeRejection) WHERE n.owner_id=$owner",
                           _node_projection("_MergeRejection"), "n.pair_key", {"owner": owner}):
        refs = {pkns.strip(row["a_id"] or ""), pkns.strip(row["b_id"] or "")}
        if refs <= logical and "" not in refs:
            keep("_MergeRejection", row)

    for row in reader.scan("MATCH (n:_MergeRejection) WHERE n.owner_id=$source",
                           _node_projection("_MergeRejection"), "n.pair_key", {"source": source}):
        disposition = rejection_disposition(row, source, logical, rejection_endpoint)
        if disposition == "retain":
            keep("_MergeRejection", row)
            retained_rejections.add(row["pair_key"])
        if not after:
            if disposition not in ("move", "retain", "outside"):
                blockers.add(disposition)
            if disposition != "move" and set(referenced_ids(row["note"])) & (logical | docs):
                blockers.add("incoming_reference:merge_rejection")

    for label in HISTORY:
        for row in reader.scan(f"MATCH (n:{label}) WHERE n.owner_id=$source",
                               _node_projection(label), f"n.{specs[label]['pk']}", {"source": source}):
            keep(label, row)

    for key in ("seq:" + source, "seq:" + target):
        row = exact("_SyncMeta", key)
        if row is not None:
            keep("_SyncMeta", row)
    marker_keys = set()
    for label, key in tuple(retained):
        if label in ("Domain", "_SyncMeta") + HISTORY:
            continue
        if label == "_MergeRejection" and key in retained_rejections:
            continue
        if after:
            if label == "NodeVec":
                old = source + '#' + vector_nodes[key]
            elif label == "_MergeRejection":
                old = mapped_rejection_key(key, target, source)
            elif key.startswith(target + pkns.SEP):
                old = source + pkns.SEP + pkns.strip(key)
            else:
                old = key
        else:
            old = key
        marker_keys.add("topic-transfer:moved:" + source + ":" + label + ":" + pkns.strip(old))
    for row in matching("_SyncMeta", marker_keys):
        keep("_SyncMeta", row)

    if after:
        tombstone_keys = (source + pkns.SEP + pkns.strip(row[specs[label]["pk"]])
                          for label in KINDS + ("Bridge",) for row in result["nodes"][label])
        for row in matching("_Tombstone", tombstone_keys):
            keep("_Tombstone", row)

    boundary_ids = set()
    for spec in rel_table_specs():
        label, src, dst = spec["label"], spec["from"], spec["to"]
        owners = [f"{alias}.owner_id=$owner" for alias, kind in (("a", src), ("b", dst))
                  if "owner_id" in specs[kind]["cols"]]
        if not owners:
            continue
        src_pk, dst_pk = specs[src]["pk"], specs[dst]["pk"]
        columns = [f"a.{src_pk} AS src", f"b.{dst_pk} AS dst"]
        columns += [f"r.{c} AS {c}" for c in spec["props"]]
        order = ", ".join([f"a.{src_pk}", f"b.{dst_pk}"] + [f"r.{c}" for c in spec["props"]])
        head = f"MATCH (a:{src})-[r:{label}]->(b:{dst}) WHERE {' OR '.join(owners)}"
        for row in reader.scan(head, ", ".join(columns), order, {"owner": owner}):
            a, b = (src, row.pop("src")), (dst, row.pop("dst"))
            if a in selected or b in selected or a in retained or b in retained:
                edge={"label": label, "from_label": src, "to_label": dst,
                      "from": a[1], "to": b[1], "props": row}
                result['edges'].append(edge)
                retained_bytes += len(canonical(edge).encode())
                if len(retained) + len(result["edges"]) > max_rows or retained_bytes > max_bytes:
                    raise ManifestLimit("retained_payload", rows=len(retained) + len(result["edges"]),
                                        bytes=retained_bytes, row_limit=max_rows, byte_limit=max_bytes)
                for endpoint in (a, b):
                    if endpoint[0] == "Domain":
                        boundary_ids.add(endpoint[1])
            elif not after and set(referenced_ids(row)) & (logical | docs):
                blockers.add("incoming_reference:relationship")
    for name in sorted(boundary_ids):
        row = exact("Domain", name)
        if row is None:
            raise TransferRefused("incomplete_inventory")
        keep("Domain", row)

    if not after:
        destinations = {}
        tombstone_keys = set()
        for label, old in tuple(retained):
            if label in ("Domain", "_SyncMeta", "_DocTombstone", "_Tombstone"):
                continue
            if label == "_MergeRejection" and old in retained_rejections:
                continue
            if label == "NodeVec":
                new = target + "#" + vector_nodes[old]
            elif label == "_MergeRejection":
                new = mapped_rejection_key(old, source, target)
            elif old.startswith(source + pkns.SEP):
                new = target + pkns.SEP + pkns.strip(old)
            else:
                new = old
            if new != old:
                destinations.setdefault(label, set()).add(new)
            if label in KINDS + ("Bridge",):
                tombstone_keys.add(old)
        for label, keys in destinations.items():
            if any(matching(label, keys, ids_only=True)):
                blockers.add("key_collision:" + label)
        for row in matching("_Tombstone", tombstone_keys, ids_only=True):
            blockers.add(tombstone_blocker("_Tombstone", {pkns.strip(row["id"])}))

        for label in KINDS + ("Bridge", "Chunk", "_DocMeta"):
            pk = specs[label]["pk"]
            for row in reader.scan(f"MATCH (n:{label}) WHERE n.owner_id=$source",
                                   _node_projection(label, omit_embedding=True), f"n.{pk}",
                                   {"source": source}):
                key = row[pk]
                if (label, key) in retained:
                    continue
                if row.get("props"):
                    try:
                        row["props"] = json.loads(row["props"])
                    except (TypeError, ValueError):
                        blockers.add("opaque_props:" + key)
                if set(referenced_ids(row)) & (logical | docs):
                    blockers.add("incoming_reference:" + key)

        for label in ("Entity",) + tuple(l for l in node_table_specs() if l not in ("Entity",) and
                                           "owner_id" in specs[l]["cols"]):
            if reader.exists(f"MATCH (n:{label}) WHERE n.owner_id=$target "
                             f"RETURN n.{specs[label]['pk']} AS id", {"target": target}):
                blockers.add("target_not_empty")
        if reader.exists("MATCH (n:Entity) WHERE n.owner_id=$source RETURN n.entity_id AS id",
                         {"source": source}):
            blockers.add("entity_topic_membership_not_supported")
        if reader.exists("MATCH (n:_SyncMeta) WHERE n.key CONTAINS $target RETURN n.key AS id",
                         {"target": target}):
            blockers.add("target_has_metadata")
        if reader.exists("MATCH (n:_SyncBase) WHERE n.node_id STARTS WITH $prefix "
                         "RETURN n.node_id AS id", {"prefix": target + pkns.SEP}):
            blockers.add("target_has_metadata")
    else:
        for label, spec in {**node_table_specs(), **meta_table_specs()}.items():
            if "owner_id" not in spec["cols"]:
                continue
            for row in reader.scan(f"MATCH (n:{label}) WHERE n.owner_id=$target",
                                   f"n.{spec['pk']} AS id", f"n.{spec['pk']}", {"target": target}):
                if (label, row["id"]) not in retained:
                    raise TransferRefused("committed_payload_changed")
        for row in reader.scan("MATCH (n:_SyncMeta) WHERE n.key CONTAINS $target",
                               "n.key AS id", "n.key", {"target": target}):
            if ("_SyncMeta", row["id"]) not in retained:
                raise TransferRefused("committed_payload_changed")
        for row in reader.scan("MATCH (n:_SyncBase) WHERE n.node_id STARTS WITH $prefix",
                               "n.node_id AS id", "n.node_id", {"prefix": target + pkns.SEP}):
            if ("_SyncBase", row["id"]) not in retained:
                raise TransferRefused("committed_payload_changed")

    if manifest is None:
        check_inventory_budget(result)
    count = len(result["edges"]) + sum(len(rows) for group in ("nodes", "meta")
                                       for rows in result[group].values())
    return ScopedInventory(result, tuple(sorted(blockers)), reader.inspected,
                           count, manifest.serialized_bytes() if manifest else len(canonical(result).encode()))
