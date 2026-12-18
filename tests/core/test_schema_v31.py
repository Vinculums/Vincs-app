from __future__ import annotations

import json

import pytest

from store import embedded_backend as eb
from store import embedded_schema as es
from store import pkns, schema_file, validity
from store.backend import open_store
from store.config import load_config

OWNER = "user:v31"
LABELS = ("Concept", "Record", "_DocMeta")


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    store = open_store(load_config({"data_dir": str(tmp_path / "db")}))
    store.provision(dim=8)
    return store


def _reopen(tmp_path):
    store = open_store(load_config({"data_dir": str(tmp_path / "db")}))
    store.provision(dim=8)
    return store


def _string_cols(store) -> dict:
    return {lbl: sorted(c for c, _t in store.table_columns(lbl) if c in ("valid_from", "valid_until"))
            for lbl in LABELS + ("Decision",)}


def _legacy(store, version: int) -> None:
    for lbl in LABELS:
        for col in ("valid_from", "valid_until"):
            store.run(f"ALTER TABLE {lbl} ADD {col} STRING DEFAULT ''")
    store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = $v", {"v": str(version)})


def _version(store) -> str:
    return store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")[0]["v"]


def test_schema_file_drops_the_string_columns_at_v31():
    doc = schema_file.load()
    assert doc["version"] == es.SCHEMA_VERSION and es.VALIDITY_STRINGS_DROP_VERSION == 31
    for lbl in LABELS + ("Decision",):
        cols = doc["labels"][lbl]["columns"]
        assert "valid_from" not in cols and "valid_until" not in cols
        assert {"valid_from_date", "valid_until_date", "valid_from_prec", "valid_until_prec"} <= set(cols)
    assert es.drop_statements(30, 31) == [f"ALTER TABLE {lbl} DROP IF EXISTS {c}"
                                          for lbl in LABELS for c in ("valid_from", "valid_until")]
    assert es.drop_statements(31, 31) == []
    assert schema_file.stale() == []
    ddl = "\n".join(es.render_node_tables(dim=8))
    assert "valid_from STRING" not in ddl and "valid_until STRING" not in ddl


def test_fresh_store_has_no_string_columns_and_passes_check(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        assert _string_cols(s) == {lbl: [] for lbl in LABELS + ("Decision",)}
        assert _version(s) == str(es.SCHEMA_VERSION)
        assert schema_file.check(s)["ok"] is True
    finally:
        s.close()


def test_v28_store_backfills_from_the_strings_then_drops_them_in_one_startup(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    _legacy(s, 28)
    s.run("MERGE (n:Concept {concept_id: $k}) SET n.owner_id = $o, n.valid_from = '2026-05', "
          "n.valid_until = '2026-06-01T12:00:00Z', n.valid_from_prec = NULL, n.valid_until_prec = NULL",
          {"o": OWNER, "k": pkns.key(OWNER, "concept:old")})
    s.run("MERGE (n:Record {record_id: $k}) SET n.owner_id = $o, n.valid_from = 'someday', n.valid_until = ''",
          {"o": OWNER, "k": pkns.key(OWNER, "record:bad")})
    s.run("MERGE (n:Decision {decision_id: $k}) SET n.owner_id = $o, n.props = $p",
          {"o": OWNER, "k": pkns.key(OWNER, "decision:old"),
           "p": json.dumps({"decided_by": "a", "valid_from": "2025", "valid_until": "2025-07"})})
    s.close()
    for _ in range(2):
        s = _reopen(tmp_path)
        try:
            assert _version(s) == str(es.SCHEMA_VERSION)
            assert _string_cols(s) == {lbl: [] for lbl in LABELS + ("Decision",)}
            row = s.run("MATCH (n:Concept {concept_id: $k}) RETURN " + validity.cols("n")
                        + ", n.valid_from_prec AS p", {"k": pkns.key(OWNER, "concept:old")})[0]
            assert (row["valid_from"], row["valid_until"], row["p"]) == ("2026-05", "2026-06-01T12:00:00Z", "M")
            bad = s.run("MATCH (n:Record {record_id: $k}) RETURN n.valid_from_prec AS p, " + validity.cols("n"),
                        {"k": pkns.key(OWNER, "record:bad")})[0]
            assert bad == {"p": "Xsomeday", "valid_from": "someday", "valid_until": ""}
            dec = s.run("MATCH (n:Decision {decision_id: $k}) RETURN n.props AS p, " + validity.cols("n"),
                        {"k": pkns.key(OWNER, "decision:old")})[0]
            assert json.loads(dec["p"]) == {"decided_by": "a"}
            assert (dec["valid_from"], dec["valid_until"]) == ("2025", "2025-07")
            assert schema_file.check(s)["ok"] is True
        finally:
            s.close()
    assert [p for p in tmp_path.iterdir() if p.name.startswith("db.v28-backup-")]


def test_v30_store_is_backed_up_and_a_crash_during_the_drop_resumes(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    _legacy(s, 30)
    s.run("MERGE (n:Record {record_id: $k}) SET n.owner_id = $o, n.valid_from = '2024', "
          "n.valid_from_date = date('2024-01-01'), n.valid_from_prec = 'Y', n.valid_until_prec = ''",
          {"o": OWNER, "k": pkns.key(OWNER, "record:held")})
    s.close()

    real = eb.drop_statements

    class _Crash(list):
        def __iter__(self):
            for i, stmt in enumerate(list.__iter__(self)):
                if i == 3:
                    raise KeyboardInterrupt
                yield stmt

    monkeypatch.setattr(eb, "drop_statements", lambda a, b: _Crash(real(a, b)))
    s = open_store(load_config({"data_dir": str(tmp_path / "db")}))
    with pytest.raises(KeyboardInterrupt):
        s.provision(dim=8)
    assert _version(s) == "30"
    cols = _string_cols(s)
    assert cols["Concept"] == [] and cols["Record"] == ["valid_until"] and cols["_DocMeta"] == ["valid_from", "valid_until"]
    report = schema_file.check(s)
    assert report["ok"] is False and f"version: file {es.SCHEMA_VERSION}, store 30" in report["drift"]
    s.close()
    monkeypatch.setattr(eb, "drop_statements", real)

    for _ in range(2):
        s = _reopen(tmp_path)
        try:
            assert _version(s) == str(es.SCHEMA_VERSION)
            assert _string_cols(s) == {lbl: [] for lbl in LABELS + ("Decision",)}
            row = s.run("MATCH (n:Record {record_id: $k}) RETURN " + validity.cols("n"),
                        {"k": pkns.key(OWNER, "record:held")})[0]
            assert (row["valid_from"], row["valid_until"]) == ("2024", "")
            assert schema_file.check(s)["ok"] is True
        finally:
            s.close()
    assert [p for p in tmp_path.iterdir() if p.name.startswith("db.v30-backup-")]


def test_check_reports_a_dropped_column_that_is_still_present(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        s.run("ALTER TABLE Concept ADD valid_from STRING DEFAULT ''")
        report = schema_file.check(s)
        assert report["ok"] is False
        assert report["drift"] == ["Concept.valid_from: dropped in v31, still present"]
    finally:
        s.close()
