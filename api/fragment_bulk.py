# -*- coding: utf-8 -*-
from __future__ import annotations

import re

from store import identifiers, path_index, validity
from store.embedded_schema import EDGE_EVIDENCE_RELS

from . import revstamp

_PARAM = re.compile(r"\$(\w+)")
_VALIDITY_COLS = frozenset(f"valid_{b}_{s}" for b in ("from", "until") for s in ("date",))
_INTERVAL_LABELS = frozenset({"Record", "Concept", "Decision"})
_HELD_CHUNK = 2000
MISS = object()


def edge_name(rel: str, etype: str = "") -> str:
    return f"{rel}:{etype}" if etype else rel


class BulkWrites:
    def __init__(self, store, owner: str, *, owner_explicit: bool):
        self.store = store
        self.owner = owner
        self.osc = bool(owner_explicit and owner)
        self.fresh: dict[str, str] = {}
        self.known: dict[tuple[str, str], dict] = {}
        self.resolved: dict[str, str] = {}
        self.stored: dict[str, str] = {}
        self.held: dict[tuple[str, str, str], dict | None] = {}
        self.mirrored: set[tuple[str, str, str]] = set()
        self.intervals: dict[tuple[str, str], tuple[str, str]] = {}
        self.eligible: set[str] = set()
        self._nodes: dict[tuple, list[dict]] = {}
        self._entries: list[dict] = []
        self._sync: dict[tuple[str, str], dict[str, list[dict]]] = {}
        self._edges: dict[tuple, list[dict]] = {}
        self._pairs: set[tuple[str, str, str]] = set()
        self._stamps: dict[tuple[str, str], dict[str, list]] = {}
        self._stamped: set[str] = set()
        self._derived: dict[tuple[str, str], dict[str, dict]] = {}

    def mark_fresh(self, nid: str, ntype: str) -> None:
        self.fresh[nid] = ntype

    def is_fresh(self, nid: str, ntype: str) -> bool:
        return bool(nid and ntype and self.fresh.get(nid) == ntype)

    def mark_stored(self, nid: str, ntype: str) -> None:
        self.stored[nid] = ntype

    def is_stored(self, nid: str, ntype: str) -> bool:
        return bool(nid and ntype and (self.resolved.get(nid) == ntype or self.stored.get(nid) == ntype))

    def partner(self, src: str, st: str, dst: str, dt: str) -> bool:
        fresh = (self.is_fresh(src, st), self.is_fresh(dst, dt))
        return any(fresh) and (fresh[0] or self.is_stored(src, st)) and (fresh[1] or self.is_stored(dst, dt))

    def stored_pair(self, src: str, st: str, dst: str, dt: str) -> bool:
        return (not (self.is_fresh(src, st) or self.is_fresh(dst, dt))
                and self.is_stored(src, st) and self.is_stored(dst, dt))

    def bulkable(self, src: str, st: str, dst: str, dt: str) -> bool:
        return self.partner(src, st, dst, dt) or self.stored_pair(src, st, dst, dt)

    def take(self, name: str, ksrc: str, kdst: str, *, symmetric: bool):
        key = (name, ksrc, kdst)
        if key not in self.held:
            return MISS
        was = self.held.pop(key)
        return MISS if symmetric and key in self.mirrored else was

    def prefetch(self, probes: list[tuple]) -> None:
        counts: dict[tuple, int] = {}
        for rel, _ends, etype, ksrc, kdst, _sym in probes:
            key = (edge_name(rel, etype), frozenset((ksrc, kdst)))
            counts[key] = counts.get(key, 0) + 1
        shapes: dict[tuple, list[dict]] = {}
        for rel, ends, etype, ksrc, kdst, sym in probes:
            if counts[(edge_name(rel, etype), frozenset((ksrc, kdst)))] == 1:
                row = {"s": ksrc, "d": kdst, **({"t": etype} if etype else {})}
                shapes.setdefault((rel, bool(etype), ends, sym), []).append(row)
        own = " WHERE a.owner_id = $owner AND b.owner_id = $owner" if self.osc else ""
        op = {"owner": self.owner} if self.osc else {}
        for (rel, typed, ((sl, sp), (dl, dp)), sym), rows in shapes.items():
            link = f"{rel} {{type: row.t}}" if typed else rel
            cols = ", r.evidence AS ev, r.confidence AS conf" if rel in EDGE_EVIDENCE_RELS else ""
            for start in range(0, len(rows), _HELD_CHUNK):
                chunk = [{**row, "i": at} for at, row in enumerate(rows[start:start + _HELD_CHUNK])]
                found: dict[int, dict] = {}
                for r in self.store.run(
                        f"UNWIND $rows AS row MATCH (a:{sl} {{{sp}: row.s}}) MATCH (b:{dl} {{{dp}: row.d}}){own} "
                        f"MATCH (a)-[r:{link}]->(b) RETURN row.i AS i{cols}", {"rows": chunk, **op}):
                    found.setdefault(r["i"], {"evid": r["ev"], "conf": r["conf"]} if cols else {})
                for row in chunk:
                    self.held[(edge_name(rel, row.get("t", "")), row["s"], row["d"])] = found.get(row["i"])
                if sym:
                    for r in self.store.run(
                            f"UNWIND $rows AS row MATCH (b:{dl} {{{dp}: row.d}}) MATCH (a:{sl} {{{sp}: row.s}}){own} "
                            f"MATCH (b)-[:{rel}]->(a) RETURN row.i AS i", {"rows": chunk, **op}):
                        row = chunk[r["i"]]
                        self.mirrored.add((rel, row["s"], row["d"]))

    def holds(self, rel: str, ksrc: str, kdst: str, *, symmetric: bool) -> bool:
        return (rel, ksrc, kdst) in self._pairs or (symmetric and (rel, kdst, ksrc) in self._pairs)

    def add(self, rel: str, ends, ksrc: str, kdst: str, *, created: str,
            ev_set: str, ev_params: dict, etype: str = "") -> None:
        (sl, sp), (dl, dp) = ends
        shape = (rel, bool(etype), sl, sp, dl, dp, ev_set)
        row = {"s": ksrc, "d": kdst, "ec": created, **ev_params}
        if etype:
            row["t"] = etype
        self._edges.setdefault(shape, []).append(row)
        self._pairs.add((edge_name(rel, etype), ksrc, kdst))

    def stamp(self, ends, ksrc: str, kdst: str) -> None:
        for (label, pk), key in zip(ends, (ksrc, kdst)):
            seq = revstamp.next_seq(self.store, self.owner)
            at = revstamp.hlc_now(self.store)
            held = self._stamps.setdefault((label, pk), {})
            self._stamped.add(key)
            row = held.get(key)
            if row is None:
                held[key] = [1, at, seq]
            else:
                row[0] += 1
                row[1], row[2] = at, seq

    def add_node(self, label: str, pk: str, key: str, cols: tuple[str, ...], values: dict,
                 current: dict | None = None) -> None:
        self._nodes.setdefault((label, pk, cols), []).append({"id": key, **values})
        if label in _INTERVAL_LABELS:
            span = {**(current or {}), **values}
            self.intervals[(label, key)] = (str(span.get("valid_from") or ""), str(span.get("valid_until") or ""))

    def add_derived(self, label: str, pk: str, key: str, fields: dict) -> None:
        self._derived.setdefault((label, pk), {})[key] = {"id": key, **fields}

    def add_entries(self, rows: list[dict]) -> None:
        self._entries.extend(rows)

    def sync_entries(self, owner: str, kind: str, nid: str, rows: list[dict]) -> None:
        self._sync.setdefault((owner, kind), {})[nid] = rows

    def flush_nodes(self) -> None:
        if not (self._nodes or self._entries or self._sync or self._derived):
            return
        nodes, entries, synced, derived = self._nodes, self._entries, self._sync, self._derived
        self._nodes, self._entries, self._sync, self._derived = {}, [], {}, {}
        for (label, pk, cols), rows in nodes.items():
            sets = ", ".join(f"n.{c} = " + (validity.cast_value(c, f"row.{c}") if c in _VALIDITY_COLS else f"row.{c}")
                             for c in cols)
            self.store.run(f"UNWIND $rows AS row MERGE (n:{label} {{{pk}: row.id}}) SET {sets}",
                           {"rows": rows})
        if entries:
            identifiers.write_entries(self.store, entries)
        for (owner, kind), targets in synced.items():
            identifiers.sync_target_entries(self.store, owner, kind, targets)
        for (label, pk), rows in derived.items():
            path_index.sync_nodes(self.store, label, pk, list(rows.values()))

    def settle(self, ksrc: str, kdst: str) -> None:
        self.flush_nodes()
        if ksrc in self._stamped or kdst in self._stamped:
            self.flush()

    def flush(self) -> None:
        self.flush_nodes()
        if not (self._edges or self._stamps):
            return
        edges, stamps = self._edges, self._stamps
        self._edges, self._stamps, self._stamped = {}, {}, set()
        own = " WHERE a.owner_id = $owner AND b.owner_id = $owner" if self.osc else ""
        op = {"owner": self.owner} if self.osc else {}
        for (rel, typed, sl, sp, dl, dp, ev_set), rows in edges.items():
            tail = _PARAM.sub(r"row.\1", ev_set)
            link = f"{rel} {{type: row.t}}" if typed else rel
            self.store.run(
                f"UNWIND $rows AS row MATCH (a:{sl} {{{sp}: row.s}}) MATCH (b:{dl} {{{dp}: row.d}}){own} "
                f"MERGE (a)-[r:{link}]->(b) ON CREATE SET r.created = row.ec{tail}",
                {"rows": rows, **op})
        own = " WHERE n.owner_id = $owner" if self.osc else ""
        for (label, pk), held in stamps.items():
            rows = [{"k": key, "c": c, "ua": at, "seq": seq} for key, (c, at, seq) in held.items()]
            self.store.run(
                f"UNWIND $rows AS row MATCH (n:{label} {{{pk}: row.k}}){own} "
                "SET n.updated_at = row.ua, n.rev = coalesce(n.rev, 0) + row.c, n.sync_seq = row.seq",
                {"rows": rows, **op})
