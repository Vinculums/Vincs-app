from __future__ import annotations

from store import validity

from pathlib import Path

from api import query
from store import embedded_schema as es
from store import pkns
from store.backend import open_store
from store.config import app_store_config
from store.embedded_backend import import_driver

OWNER = "user:v27-test"

_V26_CONCEPT = (
    "CREATE NODE TABLE Concept("
    "concept_id STRING, stem STRING, owner_id STRING, domain STRING, topic STRING, "
    "title STRING, one_liner STRING, status STRING, created STRING, tags STRING[], "
    "source_file STRING, props STRING, content_time STRING, updated_at STRING, "
    "rev INT64, sync_seq INT64, PRIMARY KEY(concept_id))"
)


def _open(path: Path):
    s = open_store(app_store_config(str(path)))
    s.migrate(dim=768)
    return s


def _version(store) -> str:
    rows = store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")
    return rows[0]["v"]


def _create_genuine_v26_db(db_path: Path) -> None:
    lb, _ = import_driver()
    db = lb.Database(str(db_path))
    conn = lb.Connection(db)
    for stmt in es.render_embedded_ddl(dim=768):
        if stmt.startswith("CREATE NODE TABLE Concept"):
            stmt = _V26_CONCEPT
        conn.execute(stmt)
    conn.execute("CREATE (:_SchemaMeta {key: 'schema_version', value: '26'})")
    conn.execute(
        "CREATE (:Concept {concept_id: $id, stem: 'fr-03', owner_id: $o, "
        "domain: 'plan', topic: '', title: 'FR-03 export to CSV', one_liner: 'Export', "
        "status: 'active', created: '2026-09-01', tags: [], source_file: '', props: '{}', "
        "content_time: '', updated_at: '2026-09-01', rev: 1, sync_seq: 1})",
        {"id": pkns.key(OWNER, "concept:fr-03"), "o": OWNER},
    )
    conn.close()
    db.close()


def test_schema_v27_adds_concept_validity_columns():
    assert es.SCHEMA_VERSION >= 27
    ddl = es.render_embedded_ddl(dim=768)
    concept_ddl = next(s for s in ddl if s.startswith("CREATE NODE TABLE Concept"))
    assert "valid_from STRING" not in concept_ddl and "valid_until STRING" not in concept_ddl
    assert "valid_from_date DATE" in concept_ddl and "valid_until_date DATE" in concept_ddl
    assert es.migration_statements(26)[:2] == [
        "ALTER TABLE Concept ADD valid_from STRING DEFAULT ''",
        "ALTER TABLE Concept ADD valid_until STRING DEFAULT ''",
    ]
    v28_step = [s for s in es.migration_statements(27) if s not in es.migration_statements(28)]
    assert v28_step
    assert all("valid_" not in s or "_date" in s for s in v28_step)


def test_genuine_v26_store_migrates_to_v27_and_keeps_concepts_visible(tmp_path):
    path = tmp_path / "v26"
    _create_genuine_v26_db(path)

    store = _open(path)
    try:
        assert _version(store) == str(es.SCHEMA_VERSION)
        rows = store.run(
            "MATCH (c:Concept) WHERE c.concept_id = $id "
            "RETURN " + validity.expr("c", "from", blank=True) + " AS vf, " + validity.expr("c", "until", blank=True) + " AS vu, c.title AS t",
            {"id": pkns.key(OWNER, "concept:fr-03")})
        assert rows == [{"vf": "", "vu": "", "t": "FR-03 export to CSV"}]
        card = query.node_context(owner=OWNER, node="concept:fr-03", store=store)
        assert card.get("title") == "FR-03 export to CSV"
    finally:
        store.close()

    again = _open(path)
    try:
        assert _version(again) == str(es.SCHEMA_VERSION)
        rows = again.run("MATCH (c:Concept) RETURN count(c) AS n")
        assert rows[0]["n"] == 1
    finally:
        again.close()
