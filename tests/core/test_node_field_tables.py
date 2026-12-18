# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment  # noqa: E402
from api import revstamp  # noqa: E402
from api import sync  # noqa: E402
from store import embedded_schema  # noqa: E402

_EXPORT_BOOKKEEPING = frozenset({"id", "updated_at", "rev", "sync_seq", "created"})
_BUNDLE_BOOKKEEPING = frozenset({"id", "type"})
_SELECT_ITEM = re.compile(r"(?:\b[a-z]\.([a-z_]+)|\bEND) AS ([a-z_]+)\b")

LABEL = "*"

KNOWN_DIFFERENCES: frozenset[tuple[str, str, str, str]] = frozenset({
    ("kept", "tracked", "Domain", LABEL),
    ("kept", "synced", "Domain", LABEL),
    ("kept", "exported", "Domain", LABEL),
    ("kept", "bundled", "Domain", LABEL),
    ("kept", "synced", "Bridge", LABEL),
    ("kept", "exported", "Bridge", LABEL),
    ("kept", "bundled", "Bridge", LABEL),
    ("tracked", "synced", "Bridge", LABEL),
    ("tracked", "exported", "Bridge", LABEL),
    ("tracked", "bundled", "Bridge", LABEL),
    ("tracked", "kept", "Concept", "topic"),
    ("tracked", "kept", "Concept", "status"),
    ("tracked", "kept", "Concept", "stem"),
    ("tracked", "kept", "Episode", "pinned"),
    ("tracked", "kept", "Bridge", "status"),
    ("tracked", "kept", "Bridge", "source_domain"),
    ("tracked", "kept", "Bridge", "target_domain"),
    ("tracked", "kept", "Entity", "type"),
    ("tracked", "kept", "Entity", "theme_id"),
    ("synced", "kept", "Entity", "type"),
    ("exported", "kept", "Entity", "type"),
    ("bundled", "kept", "Entity", "type"),
    ("tracked", "synced", "Entity", "theme_id"),
    ("tracked", "exported", "Entity", "theme_id"),
    ("tracked", "bundled", "Entity", "theme_id"),
    ("tracked", "synced", "Concept", "topic"),
    ("tracked", "synced", "Concept", "status"),
    ("tracked", "synced", "Concept", "stem"),
    ("tracked", "synced", "Episode", "pinned"),
    ("tracked", "bundled", "Concept", "topic"),
    ("tracked", "bundled", "Concept", "status"),
    ("tracked", "bundled", "Concept", "stem"),
    ("tracked", "bundled", "Episode", "pinned"),
    ("exported", "kept", "Concept", "topic"),
    ("exported", "synced", "Concept", "topic"),
    ("exported", "bundled", "Concept", "topic"),
    ("exported", "kept", "Episode", "pinned"),
    ("exported", "synced", "Episode", "pinned"),
    ("exported", "bundled", "Episode", "pinned"),
    ("tracked", "exported", "Concept", "status"),
    ("tracked", "exported", "Concept", "stem"),
})


_PLURAL = {"entity": "entities"}
_WIRE_NAMES = {"Entity": {"entity_type": "type"}}


def _column_names(label: str, fields) -> frozenset[str]:
    names = _WIRE_NAMES.get(label, {})
    return frozenset(names.get(f, f) for f in fields)


def _tables() -> dict[str, dict[str, frozenset[str]]]:
    synced_types = sync._SYNC_TYPES
    exported: dict[str, frozenset[str]] = {}
    bundled: dict[str, frozenset[str]] = {}
    for ntype, label in synced_types.items():
        plan = getattr(sync, f"_{_PLURAL.get(ntype, ntype + 's')}_delta_plan")(owner="o", domains=None, since=0)
        exported[label] = frozenset(
            alias for _col, alias in _SELECT_ITEM.findall(plan.cypher)
        ) - _EXPORT_BOOKKEEPING
        node = getattr(sync, f"_node_from_{ntype}")({"id": f"{ntype}:x"})
        bundled[label] = frozenset(
            k for k in node if not k.startswith("_")
        ) - _BUNDLE_BOOKKEEPING
    return {
        "kept": {lbl: frozenset(f) for lbl, f in fragment._KEPT_FIELDS.items()},
        "tracked": {lbl: frozenset(f) for lbl, f in revstamp.TRACKED.items()},
        "synced": {lbl: _column_names(lbl, f) for lbl, f in sync.SYNC_FIELDS.items()},
        "exported": {lbl: _column_names(lbl, f) for lbl, f in exported.items()},
        "bundled": {lbl: _column_names(lbl, f) for lbl, f in bundled.items()},
    }


def _schema_columns() -> dict[str, frozenset[str]]:
    out = {}
    for lbl, spec in embedded_schema.node_table_specs().items():
        cols = set(spec["cols"])
        cols |= {f for f in ("valid_from", "valid_until") if {f + "_date", f + "_prec"} <= cols}
        out[lbl] = frozenset(cols)
    return out


def _differences(tables: dict[str, dict[str, frozenset[str]]]) -> set[tuple[str, str, str, str]]:
    out: set[tuple[str, str, str, str]] = set()
    for a, ta in tables.items():
        for b, tb in tables.items():
            if a == b:
                continue
            for label, fields in ta.items():
                if label not in tb:
                    out.add((a, b, label, LABEL))
                    continue
                out.update((a, b, label, f) for f in fields - tb[label])
    return out


def _describe(diff: tuple[str, str, str, str]) -> str:
    a, b, label, field = diff
    if field == LABEL:
        return f"{a} 표에는 라벨 {label} 이 있는데 {b} 표에는 없다"
    return f"{a} 표의 {label} 에는 '{field}' 가 있는데 {b} 표의 {label} 에는 없다"


class FieldTablesAgree(unittest.TestCase):

    def test_no_new_difference_between_the_tables(self):
        found = _differences(_tables())
        new = sorted(found - KNOWN_DIFFERENCES)
        if new:
            self.fail("새 불일치(한 표에만 더했거나 뺐다):\n  "
                      + "\n  ".join(_describe(d) for d in new))

    def test_every_known_difference_still_exists(self):
        gone = sorted(KNOWN_DIFFERENCES - _differences(_tables()))
        if gone:
            self.fail("KNOWN_DIFFERENCES 에서 지울 항목(이제 차이가 없다):\n  "
                      + "\n  ".join(_describe(d) for d in gone))

    def test_every_field_is_a_real_column(self):
        schema = _schema_columns()
        missing = []
        for name, table in _tables().items():
            for label, fields in sorted(table.items()):
                if label not in schema:
                    missing.append(f"{name} 표의 라벨 {label} 은 스키마에 테이블이 없다")
                    continue
                missing.extend(f"{name} 표의 {label} 에 '{f}' 가 있는데 스키마의 {label} 에는 그 열이 없다"
                               for f in sorted(fields - schema[label]))
        if missing:
            self.fail("\n  ".join(["스키마에 없는 필드:", *missing]))

    def test_synced_labels_are_the_sync_types(self):
        self.assertEqual(set(sync.SYNC_FIELDS), set(sync._SYNC_TYPES.values()),
                         "sync.SYNC_FIELDS 의 라벨과 sync._SYNC_TYPES 의 라벨이 다르다")
        node_labels = {lbl for lbl, _pk in fragment._NODE_MAP.values()} | {fragment._ENTITY_LABEL}
        self.assertLessEqual(set(sync.SYNC_FIELDS), node_labels,
                             "sync.SYNC_FIELDS 에 fragment._NODE_MAP 이 모르는 라벨이 있다")

    def test_late_sync_fields_are_sync_fields(self):
        for label, fields in sync._LATE_SYNC_FIELDS.items():
            extra = set(fields) - set(sync.SYNC_FIELDS.get(label, ()))
            self.assertFalse(extra, f"sync._LATE_SYNC_FIELDS 의 {label} 에 동기화 필드가 아닌 "
                             f"{sorted(extra)} 가 있다")

    def test_contract_fields_cover_every_kept_field(self):
        kept = set().union(*fragment._KEPT_FIELDS.values())
        self.assertEqual(kept, set(fragment._CONTRACT_FIELDS),
                         "fragment._KEPT_FIELDS 의 필드 합집합과 fragment._CONTRACT_FIELDS 가 다르다")

    def test_the_parser_reads_every_export_plan(self):
        for label, fields in _tables()["exported"].items():
            self.assertIn("title", fields, f"{label} 내보내기 SELECT 를 읽지 못했다")


if __name__ == "__main__":
    unittest.main()
