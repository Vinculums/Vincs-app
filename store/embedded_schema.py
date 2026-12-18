# -*- coding: utf-8 -*-
from __future__ import annotations

try:
    from . import schema_gen as _gen
except SyntaxError:
    from . import schema_file as _schema_file
    _gen = _schema_file.module_from_source("store")

_NODE_TABLES: dict[str, dict] = _gen.node_tables
_TRACKED_LABELS: tuple[str, ...] = _gen.tracked_labels
_META_TABLES: dict[str, dict] = _gen.meta_tables
_DERIVED_TABLES: dict[str, dict] = _gen.derived_tables


def owner_scoped_labels() -> list[str]:
    return [lbl for lbl, spec in _NODE_TABLES.items()
            if any(col == "owner_id" for col, _ in spec["cols"])]


_EVIDENCE_RELS: tuple[str, ...] = _gen.evidence_rels_v3

SCHEMA_VERSION = _gen.schema_version

PATH_INDEX_VERSION = _gen.path_index_version

INDEX_RELS: tuple[str, ...] = _gen.index_rels

LEX_INDEX_KEY = "lex_index"

NODE_VEC_REKEY_VERSION = _gen.node_vec_rekey_version

EPISODE_TIME_BACKFILL_VERSION = _gen.episode_time_backfill_version

DOMAIN_HIERARCHY_VERSION = _gen.domain_hierarchy_version
VALIDITY_PRECISION_VERSION = _gen.validity_precision_version
DECISION_VALIDITY_VERSION = _gen.decision_validity_version
VALIDITY_STRINGS_DROP_VERSION = _gen.validity_strings_drop_version
ENTITY_TYPES_VERSION = _gen.entity_types_version


def migration_statements(from_version: int) -> list[str]:
    return [stmt for version, stmts in _gen.migrations if from_version < version for stmt in stmts]


def drop_statements(from_version: int, to_version: int) -> list[str]:
    return [f"ALTER TABLE {label} DROP IF EXISTS {col}" for version, labels in _gen.drops
            if from_version < version <= to_version for label, cols in labels for col in cols]

_EDGE_EVIDENCE_COLS: list[tuple[str, str]] = [("evidence", "STRING"), ("confidence", "DOUBLE")]

_EDGE_BIRTH_COL: tuple[str, str] = ("created", "STRING")
EDGE_BIRTH_RELS: tuple[str, ...] = _gen.edge_birth_rels

_SEMANTIC_LABELS: tuple[str, ...] = _gen.semantic_labels

_LOUVAIN_PROJECTED_REL = _gen.louvain_projected_rel
_LOUVAIN_PROJECTED_LABELS: tuple[str, ...] = _gen.louvain_projected_labels

_PAGE_LABELS: tuple[str, ...] = _gen.page_labels


def wiki_pairs_open(owner) -> bool:
    return isinstance(owner, str) and owner.lower().startswith("community:")


def wiki_only_pair(rel: str, src: str, dst: str) -> bool:
    return (rel in _V22_PAIRS and (src, dst) not in _V22_PAIRS[rel]
            and (src, dst) not in _STANDARD_RECORD_PAIRS.get(rel, ()))

_REL_TABLES: list[tuple] = _gen.rel_tables

_TYPED_PAIRS: tuple[tuple[str, str], ...] = next(src for lbl, src, _d, _p in _REL_TABLES
                                                 if lbl == "TYPED")

_V22_PAIRS: dict[str, set[tuple[str, str]]] = _gen.v22_pairs

_STANDARD_RECORD_PAIRS: dict[str, set[tuple[str, str]]] = _gen.standard_record_pairs

EDGE_EVIDENCE_RELS: tuple[str, ...] = tuple(
    name for name, _f, _t, cols in _REL_TABLES
    if all(c in [tuple(x) for x in cols] for c in map(tuple, _EDGE_EVIDENCE_COLS)))


_EDGE_ORIGIN_COL: tuple[str, str] = ("origin", "STRING")
EDGE_ORIGIN_RELS: tuple[str, ...] = EDGE_EVIDENCE_RELS
AUTO_ORIGIN_PREFIX = "auto:"


def _render_node_tables(tables: dict, *, dim: int) -> list[str]:
    out = []
    for label, spec in tables.items():
        cols = ", ".join(f"{c} {t.replace('{dim}', str(dim))}" for c, t in spec["cols"])
        out.append(f"CREATE NODE TABLE {label}({cols}, PRIMARY KEY({spec['pk']}))")
    return out


def render_node_tables(*, dim: int) -> list[str]:
    return _render_node_tables(_NODE_TABLES, dim=dim)


def render_node_table(label: str, *, dim: int, as_label: str | None = None) -> str:
    return _render_node_tables({as_label or label: _NODE_TABLES[label]}, dim=dim)[0]


def render_meta_tables() -> list[str]:
    return _render_node_tables({**_META_TABLES, **_DERIVED_TABLES}, dim=0)


def render_rel_tables() -> list[str]:
    return [_render_rel_table(*entry) for entry in _REL_TABLES]


def _rel_props(label: str, props) -> list[tuple[str, str]]:
    out = list(props) + [_EDGE_BIRTH_COL] if label in EDGE_BIRTH_RELS else list(props)
    return out + [_EDGE_ORIGIN_COL] if label in EDGE_ORIGIN_RELS else out


def _rel_pairs(src, dst) -> list[tuple[str, str]]:
    if dst is None:
        return list(src)
    srcs = (src,) if isinstance(src, str) else tuple(src)
    dsts = (dst,) if isinstance(dst, str) else tuple(dst)
    return [(s, d) for s in srcs for d in dsts]


DOMAIN_RELS: tuple[str, ...] = tuple(
    t[0] for t in _gen.rel_tables if any("Domain" in (a, b) for a, b in _rel_pairs(t[1], t[2])))

REACH_RELS: tuple[str, ...] = tuple(
    t[0] for t in _gen.rel_tables if t[0] not in INDEX_RELS and t[0] not in DOMAIN_RELS)


def _render_rel_table(label, src, dst, props, *, as_label: str | None = None,
                      swap: dict[str, str] | None = None) -> str:
    sw = swap or {}
    cols = "".join(f", {p} {t}" for p, t in _rel_props(label, props))
    pairs = ", ".join(f"FROM {sw.get(s, s)} TO {sw.get(d, d)}" for s, d in _rel_pairs(src, dst))
    return f"CREATE REL TABLE {as_label or label}({pairs}{cols})"


def render_rel_table(label: str, *, as_label: str | None = None,
                     swap: dict[str, str] | None = None) -> str:
    for entry in _REL_TABLES:
        if entry[0] == label:
            return _render_rel_table(*entry, as_label=as_label, swap=swap)
    raise KeyError(label)


def rel_tables_on(node_label: str) -> list[dict]:
    out: list[dict] = []
    for label, src, dst, props in _REL_TABLES:
        pairs = _rel_pairs(src, dst)
        if any(node_label in pair for pair in pairs):
            out.append({"label": label, "pairs": pairs,
                        "props": [p for p, _ in _rel_props(label, props)]})
    return out


def node_table_specs() -> dict[str, dict]:
    return {lbl: {"pk": spec["pk"], "cols": [c for c, _ in spec["cols"]]}
            for lbl, spec in _NODE_TABLES.items()}


def derived_table_specs() -> dict[str, dict]:
    return {lbl: {"pk": spec["pk"], "cols": [c for c, _ in spec["cols"]]}
            for lbl, spec in _DERIVED_TABLES.items()}


def meta_table_specs() -> dict[str, dict]:
    return {lbl: {"pk": spec["pk"], "cols": [c for c, _ in spec["cols"]]}
            for lbl, spec in _META_TABLES.items()}


def rel_table_specs() -> list[dict]:
    out: list[dict] = []
    for lbl, src, dst, props in _REL_TABLES:
        cols = [p for p, _ in props]
        if lbl in EDGE_BIRTH_RELS:
            cols.append(_EDGE_BIRTH_COL[0])
        if lbl in EDGE_ORIGIN_RELS:
            cols.append(_EDGE_ORIGIN_COL[0])
        for s, d in _rel_pairs(src, dst):
            out.append({"label": lbl, "from": s, "to": d, "props": list(cols)})
    return out


def render_embedded_ddl(*, dim: int) -> list[str]:
    return render_node_tables(dim=dim) + render_meta_tables() + render_rel_tables()


BODY_MENTIONS_COLUMNS = (
    ("char_start", "INT64"), ("char_end", "INT64"),
    ("source_hash", "STRING"), ("body_provenance", "STRING"),
)
BODY_MENTIONS_SCHEMA_KEY = "body_mentions_schema"


def body_mentions_ready(store) -> bool:
    try:
        rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key=$k RETURN m.value AS v",
                         {"k": BODY_MENTIONS_SCHEMA_KEY}) or []
    except Exception:
        return False
    if not rows or rows[0].get("v") != "1":
        return False
    try:
        store.run("MATCH ()-[m:MENTIONS]->() RETURN m.char_start, m.char_end, "
                  "m.source_hash, m.body_provenance LIMIT 1")
    except Exception:
        return False
    return True


def migrate_body_mentions(store, *, approved: bool = False) -> dict:
    if approved is not True:
        raise ValueError("body mentions schema migration requires explicit approval")
    from .embedded_backend import DDL_GUARD, EmbeddedBackend
    if not isinstance(store, EmbeddedBackend):
        raise ValueError("body mentions schema requires the embedded writer")
    with DDL_GUARD.exclusive():
        if body_mentions_ready(store):
            return {"executed": True, "changed": False}
        existing = {r.get("name") for r in store.run("CALL table_info('MENTIONS') RETURN *")}
        store.run("BEGIN TRANSACTION")
        try:
            for name, typ in BODY_MENTIONS_COLUMNS:
                if name not in existing:
                    store.run(f"ALTER TABLE MENTIONS ADD {name} {typ}")
            store.run("MERGE (m:_SchemaMeta {key:$k}) SET m.value='1'",
                      {"k": BODY_MENTIONS_SCHEMA_KEY})
            store.run("COMMIT")
        except Exception:
            try:
                store.run("ROLLBACK")
            except Exception:
                pass
            raise
    return {"executed": True, "changed": True}
