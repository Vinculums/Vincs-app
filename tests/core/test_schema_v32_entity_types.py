from __future__ import annotations

import pytest

from api import fragment, node_schema, query, temporal_read
from store import embedded_schema as es
from store import entity_types, pkns, schema_file, topic_transfer, validity
from store.backend import open_store
from store.config import load_config
from store.vault.codec import VaultCodec
from vinc_rag import retrieval

OWNER = "user:v32"
NEW = ("types", "created", "content_time", "valid_from_date", "valid_until_date",
       "valid_from_prec", "valid_until_prec")


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    store = open_store(load_config({"data_dir": str(tmp_path / "db")}))
    store.provision(dim=8)
    return store


def _version(store) -> str:
    return store.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' RETURN m.value AS v")[0]["v"]


def _merge(store, *nodes):
    return fragment.merge_fragment({"owner": OWNER, "nodes": list(nodes), "edges": []}, store=store)


def _row(store, nid):
    return store.run("MATCH (n:Entity) WHERE n.entity_id = $k RETURN n.type AS type, n.types AS types, "
                     "n.created AS created, n.content_time AS content_time, " + validity.cols("n"),
                     {"k": pkns.key(OWNER, nid)})[0]


def test_schema_file_adds_the_entity_columns_at_v32():
    doc = schema_file.load()
    assert doc["version"] == es.SCHEMA_VERSION == es.ENTITY_TYPES_VERSION == 32
    cols = doc["labels"]["Entity"]["columns"]
    assert cols["types"] == "STRING[]"
    for col in NEW[1:]:
        assert cols[col] == doc["labels"]["Concept"]["columns"][col]
    assert [s.split()[4] for s in es.migration_statements(31)] == list(NEW)
    assert es.migration_statements(32) == []
    assert schema_file.stale() == []
    assert {"types", "content_time", "valid_from", "valid_until"} <= node_schema.KEPT_FIELDS["Entity"]
    assert node_schema.INTERVAL_FIELDS["entity"] == ("valid_from", "valid_until")


def test_v31_store_is_backed_up_and_backfills_types_from_type(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    for col in NEW:
        s.run(f"ALTER TABLE Entity DROP {col}")
    s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '31'")
    s.run("MERGE (e:Entity {entity_id: $k}) SET e.type = 'Person', e.owner_id = $o, e.title = 'Ana'",
          {"k": pkns.key(OWNER, "person:ana"), "o": OWNER})
    s.run("MERGE (e:Entity {entity_id: $k}) SET e.type = '', e.owner_id = $o, e.title = 'Blank'",
          {"k": pkns.key(OWNER, "thing:blank"), "o": OWNER})
    assert schema_file.check(s)["ok"] is False
    s.close()
    for _ in range(2):
        s = open_store(load_config({"data_dir": str(tmp_path / "db")}))
        s.provision(dim=8)
        try:
            assert _version(s) == "32"
            assert _row(s, "person:ana")["types"] == ["Person"]
            assert _row(s, "thing:blank")["types"] == []
            assert (_row(s, "person:ana")["valid_from"], _row(s, "person:ana")["valid_until"]) == ("", "")
            assert schema_file.check(s)["ok"] is True
        finally:
            s.close()
    assert [p for p in tmp_path.iterdir() if p.name.startswith("db.v31-backup-")]


def test_fresh_store_is_v32_and_passes_check(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        assert _version(s) == "32"
        assert {c for c, _t in s.table_columns("Entity")} >= set(NEW)
        assert schema_file.check(s)["ok"] is True
    finally:
        s.close()


def test_writes_keep_type_and_types_consistent(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        res = _merge(s, {"id": "person:ana", "type": "Person", "title": "Ana",
                         "types": ["Researcher", "Person", "Author", "Author"],
                         "valid_from": "2020-03", "valid_until": "2024", "content_time": "2021",
                         "created": "2020-01-02"})
        assert res["merged"]["nodes"]["created"] == 1, res
        row = _row(s, "person:ana")
        assert row["type"] == "Person" and row["types"] == ["Person", "Researcher", "Author"]
        assert (row["valid_from"], row["valid_until"]) == ("2020-03", "2024")
        assert row["content_time"] == "2021" and row["created"].startswith("2020-01-02")

        _merge(s, {"id": "person:ana", "type": "Person", "title": "Ana"})
        assert _row(s, "person:ana")["types"] == ["Person", "Researcher", "Author"]

        _merge(s, {"id": "person:ana", "type": "Author", "title": "Ana"})
        row = _row(s, "person:ana")
        assert row["type"] == "Author" and row["types"] == ["Author", "Person", "Researcher"]

        _merge(s, {"id": "person:ana", "types": ["Person"], "title": "Ana"})
        row = _row(s, "person:ana")
        assert row["type"] == "Person" and row["types"] == ["Person"]

        _merge(s, {"id": "paper:one", "type": "Paper", "title": "One"})
        assert _row(s, "paper:one")["types"] == ["Paper"]
        assert entity_types.members(None, "X") == ["X"]
    finally:
        s.close()


def test_reads_carry_types_and_validity_and_as_of_filters_entities(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        _merge(s, {"id": "person:ana", "type": "Person", "title": "Ana Lovelace",
                   "types": ["Person", "Mathematician"], "valid_from": "2020", "valid_until": "2022"},
               {"id": "person:bo", "type": "Person", "title": "Bo Lovelace"})
        ctx = query.node_context(node="person:ana", owner=OWNER, store=s)
        assert ctx["types"] == ["Person", "Mathematician"] and ctx["entity_type"] == "Person"
        assert (ctx["valid_from"], ctx["valid_until"]) == ("2020", "2022")

        old, _known, _info = temporal_read.parse("2021", None)
        new, _known, _info = temporal_read.parse("2025", None)
        for read in (temporal_read.query_verdicts, temporal_read._scan_verdicts):
            then = read(s, ["person:ana", "person:bo"], owner=OWNER, as_of_scope=old)
            now = read(s, ["person:ana", "person:bo"], owner=OWNER, as_of_scope=new)
            assert then["person:ana"]["holds"] is True and now["person:ana"]["holds"] is False
            assert then["person:bo"]["holds"] is True and now["person:bo"]["holds"] is True

        hits = retrieval._node_fallback_search(s, "mathematician", owner=OWNER, historical=True)
        assert not [h for h in hits if h["id"].startswith("person:")], hits
        hits = retrieval._node_fallback_search(s, "Ana Lovelace", owner=OWNER, historical=True)
        assert [h["id"] for h in hits if h["id"] == "person:ana"], hits
    finally:
        s.close()


def test_topic_snapshot_and_vault_codec_carry_types_and_validity(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        _merge(s, {"id": "person:ana", "type": "Person", "title": "Ana",
                   "types": ["Person", "Author"], "valid_from": "2020-03-01"})
        snap = topic_transfer.read_snapshot(s)
        row = next(r for r in snap["nodes"]["Entity"] if r["entity_id"].endswith("person:ana"))
        assert row["types"] == ["Person", "Author"]
        assert row["valid_from_date"] == "2020-03-01" and row["valid_from_prec"] == "D"
    finally:
        s.close()
    node = {"id": "person:ana", "type": "Person", "title": "Ana", "types": ["Person", "Author"],
            "valid_from": "2020-03-01", "valid_until": "", "content_time": "2021", "created": "2020-01-02"}
    codec = VaultCodec()
    files, _manifest = codec.encode([node], [], [])
    got = next(n for n in codec.decode(files).graph.nodes if n["id"] == "person:ana")
    for key in ("types", "valid_from", "content_time", "created"):
        assert got[key] == node[key], (key, got)


@pytest.mark.parametrize("ns", ["0", "1"])
def test_entity_types_under_both_key_modes(tmp_path, monkeypatch, ns):
    monkeypatch.setenv("VINC_PK_NAMESPACED", ns)
    s = _open(tmp_path, monkeypatch)
    try:
        _merge(s, {"id": "person:ana", "type": "Person", "title": "Ana", "types": ["Person", "Author"]})
        assert _row(s, "person:ana")["types"] == ["Person", "Author"]
    finally:
        s.close()
