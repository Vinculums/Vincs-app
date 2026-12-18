from __future__ import annotations

import os
import pytest

from store import pkns
from store.backend import StoreConfig, open_store
from store.embedded_schema import SCHEMA_VERSION


def _seed_concept(store, owner: str = "tenant:alice", cid: str = "concept:keep") -> None:
    store.run(
        "MERGE (c:Concept {concept_id: $id}) SET c.owner_id = $o, c.title = 'Keep'",
        {"id": pkns.key(owner, cid), "o": owner},
    )


def test_fresh_store_migrates_from_zero(tmp_path):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "fresh"), buffer_pool_mb=64))
    try:
        res = store.migrate(dim=8)
        assert res["migrated_from"] == 0
        assert res["migrated_to"] == SCHEMA_VERSION
        assert res["backup"] == ""
    finally:
        store.close()


def test_schema_meta_read_error_stops_migrate_with_no_writes(tmp_path, monkeypatch):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "pop"), buffer_pool_mb=64))
    try:
        store.migrate(dim=8)
        _seed_concept(store)

        writes: list[str] = []
        orig_run = store.run
        orig_exec = store._conn.execute

        def guarded_run(query, params=None, **kw):
            if "_SchemaMeta" in query and "RETURN m.value" in query:
                raise RuntimeError("transient engine lock timeout")
            if store._WRITE_CLAUSE.search(query):
                writes.append(query)
            return orig_run(query, params, **kw)

        def guarded_exec(query, params=None):
            if any(k in query.upper() for k in ("CREATE ", "ALTER ", "DROP ", "MERGE ", "DELETE ", "SET ")):
                writes.append(query)
            return orig_exec(query, params) if params is not None else orig_exec(query)

        monkeypatch.setattr(store, "run", guarded_run)
        monkeypatch.setattr(store._conn, "execute", guarded_exec)

        with pytest.raises(RuntimeError, match="transient engine lock timeout"):
            store.migrate(dim=8)

        assert writes == []
    finally:
        store.close()


def test_missing_schema_version_row_on_populated_store_stops_migrate(tmp_path):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "missing_row"), buffer_pool_mb=64))
    try:
        store.migrate(dim=8)
        _seed_concept(store)
        store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' DELETE m")
        with pytest.raises(RuntimeError, match="schema_version"):
            store.migrate(dim=8)
    finally:
        store.close()


def test_populated_store_takes_backup_before_rewrite_at_any_version(tmp_path):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "older"), buffer_pool_mb=64))
    try:
        store.migrate(dim=8)
        _seed_concept(store)
        older = max(1, SCHEMA_VERSION - 1)
        store.run(
            "MERGE (m:_SchemaMeta {key: 'schema_version'}) SET m.value = $v",
            {"v": str(older)},
        )
        res = store.migrate(dim=8)
        assert res["migrated_from"] == older
        assert res["migrated_to"] == SCHEMA_VERSION
        assert res["backup"]
        assert os.path.exists(res["backup"])
    finally:
        store.close()


def test_migrate_logs_swallowed_errors_with_statement(tmp_path, monkeypatch, capsys):
    store = open_store(StoreConfig(data_dir=str(tmp_path / "log_err"), buffer_pool_mb=64))
    try:
        store.migrate(dim=8)
        _seed_concept(store)
        orig_load = store._load_ext

        def fail_load(ext):
            if ext == "vector":
                raise RuntimeError("ext unavailable")
            return orig_load(ext)

        monkeypatch.setattr(store, "_load_ext", fail_load)
        store.migrate(dim=8)
        err = capsys.readouterr().err
        assert "LOAD EXTENSION vector" in err
        assert "ext unavailable" in err
    finally:
        store.close()
