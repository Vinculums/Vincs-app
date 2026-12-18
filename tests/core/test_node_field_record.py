# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import node_schema, revstamp, sync  # noqa: E402

FROZEN_TRACKED = {
    "Concept": ("title", "domain", "tags", "props", "topic", "one_liner", "status", "stem",
                "content_time", "valid_from", "valid_until"),
    "Episode": ("title", "date", "domain", "summary", "tags", "pinned", "props"),
    "Record": ("title", "domain", "tags", "props", "content_time", "valid_from", "valid_until"),
    "Bridge": ("title", "status", "source_domain", "target_domain", "props"),
    "Entity": ("type", "types", "title", "tags", "domain", "props", "theme_id", "content_time", "valid_from", "valid_until"),
    "Decision": ("title", "domain", "tags", "props"),
}
FROZEN_SYNC_FIELDS = {
    "Concept": ("title", "domain", "tags", "props", "content_time", "one_liner", "valid_from",
                "valid_until"),
    "Episode": ("title", "date", "domain", "summary", "tags", "props"),
    "Record": ("title", "domain", "tags", "props", "content_time", "valid_from", "valid_until"),
    "Decision": ("title", "domain", "tags", "props"),
}
FROZEN_ENTITY_SYNC_FIELDS = ("title", "domain", "tags", "props", "entity_type",
                             "types", "content_time", "valid_from", "valid_until")
FROZEN_LATE_SYNC_FIELDS = {"Concept": ("one_liner", "valid_from", "valid_until"),
                           "Episode": ("props",)}


def _same(got: dict, want: dict) -> None:
    assert list(got.items()) == list(want.items())
    assert all(type(v) is tuple for v in got.values())


def test_추적_표는_기록에서_나오고_옮기기_전과_같다():
    _same(node_schema.tracked_fields_table(), FROZEN_TRACKED)
    _same(revstamp.TRACKED, FROZEN_TRACKED)
    assert revstamp.tracked_fields("Concept") == FROZEN_TRACKED["Concept"]


def test_동기화_표는_기록에서_나오고_옮기기_전과_같다():
    _same(node_schema.sync_fields_table(), FROZEN_SYNC_FIELDS)
    _same(sync.SYNC_FIELDS, {**FROZEN_SYNC_FIELDS, "Entity": FROZEN_ENTITY_SYNC_FIELDS})


def test_나중에_든_동기화_필드는_기록에서_나오고_옮기기_전과_같다():
    _same(node_schema.late_sync_fields_table(), FROZEN_LATE_SYNC_FIELDS)
    _same(sync._LATE_SYNC_FIELDS, {**FROZEN_LATE_SYNC_FIELDS,
                                   "Entity": ("types", "content_time", "valid_from", "valid_until")})


def test_기록의_꼴():
    for label, fields in node_schema.NODE_FIELDS.items():
        names = [f.name for f in fields]
        assert len(names) == len(set(names)), label
        for f in fields:
            assert not f.late or f.synced, (label, f.name)
