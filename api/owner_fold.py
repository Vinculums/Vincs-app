# -*- coding: utf-8 -*-
from __future__ import annotations

from store import identifiers as ididx, pkns

LEGACY = "user:local"
CANON = "tenant:local"

_META_LABELS = ("_Tombstone", "_EdgeTombstone", "_DocMeta", "_DocTombstone")


def _labels() -> list[str]:
    from store.embedded_schema import owner_scoped_labels
    return [lbl for lbl in owner_scoped_labels() if lbl != "NodeVec"] + list(_META_LABELS)


def _count(store, label: str) -> int:
    rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o RETURN count(n) AS c",
                     {"o": LEGACY})
    return int(rows[0].get("c") or 0) if rows else 0


_OWNERLESS = "(n.owner_id IS NULL OR n.owner_id = '')"


def _ownerless_labels() -> tuple[str, ...]:
    from api.fragment import _OWNER_SCOPED_LABELS
    return _OWNER_SCOPED_LABELS


def _count_ownerless(store, label: str) -> int:
    rows = store.run(f"MATCH (n:{label}) WHERE {_OWNERLESS} RETURN count(n) AS c")
    return int(rows[0].get("c") or 0) if rows else 0


def _meta_int(store, key: str) -> int | None:
    rows = store.run("MATCH (m:_SyncMeta) WHERE m.key = $k RETURN m.value AS v", {"k": key})
    if not rows:
        return None
    try:
        return int(rows[0].get("v"))
    except (TypeError, ValueError):
        return 0


def _fold_seq(store) -> bool:
    old_key, new_key = f"seq:{LEGACY}", f"seq:{CANON}"
    old = _meta_int(store, old_key)
    if old is None:
        return False
    cur = _meta_int(store, new_key) or 0
    store.run("MERGE (m:_SyncMeta {key: $k}) SET m.value = $v",
              {"k": new_key, "v": str(max(old, cur))})
    store.run("MATCH (m:_SyncMeta) WHERE m.key = $k DELETE m", {"k": old_key})
    return True


def _fold_merge_rejections(store) -> int:
    from api.query import rejection_pair_key
    rows = store.run(
        "MATCH (r:_MergeRejection) WHERE r.owner_id = $o RETURN r.pair_key AS k, "
        "r.a_id AS a, r.b_id AS b, r.rejected_at AS at, r.note AS note", {"o": LEGACY}) or []
    for r in rows:
        store.run(
            "MERGE (x:_MergeRejection {pair_key: $k}) "
            "ON CREATE SET x.owner_id = $o, x.a_id = $a, x.b_id = $b, "
            "x.rejected_at = $at, x.note = $note",
            {"k": rejection_pair_key(CANON, r.get("a"), r.get("b")), "o": CANON, "a": r.get("a"),
             "b": r.get("b"), "at": r.get("at") or "", "note": r.get("note") or ""})
        store.run("MATCH (x:_MergeRejection) WHERE x.pair_key = $k DELETE x", {"k": r.get("k")})
    return len(rows)


def fold_legacy_owner(store) -> dict:
    out: dict = {"kind": "owner.fold", "executed": False, "from": LEGACY, "to": CANON,
                 "moved": {}, "ownerless": {}}
    if pkns.enabled():
        out["skipped"] = "namespaced store"
        return out
    for lbl in _ownerless_labels():
        n = _count_ownerless(store, lbl)
        if n:
            store.run(f"MATCH (n:{lbl}) WHERE {_OWNERLESS} SET n.owner_id = $to", {"to": CANON})
            out["ownerless"][lbl] = n
    counts = {lbl: _count(store, lbl) for lbl in _labels()}
    rejections = _count(store, "_MergeRejection")
    identifiers = _count(store, "_IdentifierIndex")
    has_seq = _meta_int(store, f"seq:{LEGACY}") is not None
    mirror = _count(store, "NodeVec")
    if mirror:
        out["node_mirror_left"] = mirror
    if not any(counts.values()) and not rejections and not identifiers and not has_seq:
        out["executed"] = True
        return out

    for lbl, n in counts.items():
        if n:
            store.run(f"MATCH (n:{lbl}) WHERE n.owner_id = $o SET n.owner_id = $to",
                      {"o": LEGACY, "to": CANON})
            out["moved"][lbl] = n
    if rejections:
        out["moved"]["_MergeRejection"] = _fold_merge_rejections(store)
    if identifiers:
        out["moved"]["_IdentifierIndex"] = ididx.rekey_owner(store, LEGACY, CANON)
    if has_seq and _fold_seq(store):
        out["moved"]["seq"] = 1
    out["executed"] = True
    return out
