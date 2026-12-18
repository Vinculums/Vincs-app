from __future__ import annotations

import datetime as _dt
import json
import random

import pytest

from api import fragment as frag
from api import query as q
from api import temporal_read
from store import embedded_schema as es
from store import path_index, querybase
from store.backend import open_store
from store.config import load_config

OWNER = "user:v28"


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    monkeypatch.setenv("MEMORY_EMBEDDING_MODEL", "local-en")
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    return store


@pytest.fixture
def store(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    yield s
    s.close()


def test_v28_migration_declares_dates_paths_and_governs():
    stmts = es.migration_statements(27)
    for lbl in ("Concept", "Record", "Decision"):
        assert f"ALTER TABLE {lbl} ADD valid_from_date DATE" in stmts
        assert f"ALTER TABLE {lbl} ADD valid_until_date DATE" in stmts
    assert not any("PARENT_OF" in s for s in stmts)
    ddl = "\n".join(es.render_embedded_ddl(dim=8))
    assert "CREATE NODE TABLE Path(key STRING, owner_id STRING, path STRING, PRIMARY KEY(key))" in ddl
    assert "CREATE REL TABLE GOVERNS(FROM Record TO Path, FROM Decision TO Path, subject STRING)" in ddl
    assert es.migration_statements(29) == es.migration_statements(31)


def test_chain_lists_every_ancestor_with_the_repository():
    assert path_index.chain("vinc:api/a/b.py") == ["vinc:api/a/b.py", "vinc:api/a", "vinc:api"]
    assert path_index.chain("vinc:api/") == ["vinc:api"]
    assert path_index.chain("api/x.py") == ["api/x.py", "api"]


def _date(rng):
    day = _dt.date(2025, 1, 1) + _dt.timedelta(days=rng.randrange(800))
    form = rng.randrange(4)
    if form == 0:
        return ""
    if form == 1:
        return day.isoformat()[:4]
    if form == 2:
        return day.isoformat()[:7]
    return day.isoformat()


def test_query_predicate_matches_holds_during_on_random_intervals(store):
    rng = random.Random(28)
    nodes, cases = [], {}
    for i in range(120):
        vf, vu = _date(rng), _date(rng)
        nid = f"record:rand-{i}"
        nodes.append({"id": nid, "type": "record", "title": f"r{i}", "created": "2025-01-01",
                      **({"valid_from": vf} if vf else {}), **({"valid_until": vu} if vu else {})})
        cases[nid] = (vf, vu)
    frag.merge_fragment({"owner": OWNER, "nodes": nodes}, store=store)
    for _ in range(25):
        scope = querybase.time_scope(_date(rng)[:rng.choice((4, 7, 10))] or "2026")
        got = temporal_read.query_verdicts(store, list(cases), owner=OWNER, as_of_scope=scope)
        for nid, (vf, vu) in cases.items():
            assert got[nid]["holds"] is querybase.holds_during(vf, vu, scope), (nid, vf, vu, scope)


def test_write_derives_paths_from_code_ref_and_decide_paths_uses_them(store):
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "record:file", "type": "record", "title": "file",
         "props": {"subject_path": "vinc:api/a.py"}},
        {"id": "record:dir", "type": "record", "title": "dir",
         "props": {"subject_path": "vinc:api/"}},
        {"id": "decision:ref", "type": "decision", "title": "ref",
         "props": {"code_ref": "Vinc:api/a.py#fn", "valid_from": "2025-01-01"}},
        {"id": "record:other", "type": "record", "title": "other",
         "props": {"subject_path": "vinc:apix/a.py"}}]}, store=store)
    assert path_index.enabled(store)
    rows = store.run("MATCH (n)-[g:GOVERNS]->(p:Path) RETURN g.subject AS s, p.path AS p")
    assert {(r["s"], r["p"]) for r in rows} >= {("vinc:api/a.py", "vinc:api/a.py"),
                                                  ("vinc:api/", "vinc:api")}
    got = q.decide_paths(["vinc:api/a.py"], owner=OWNER, store=store)
    by = {g["id"]: g["match"] for g in got["paths"][0]["governed_by"]}
    assert by == {"record:file": "exact", "decision:ref": "exact", "record:dir": "directory"}
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "record:file", "type": "record", "title": "file",
         "props": {"subject_path": "vinc:other.py"}}]}, store=store)
    got = q.decide_paths(["vinc:api/a.py"], owner=OWNER, store=store)
    assert "record:file" not in {g["id"] for g in got["paths"][0]["governed_by"]}


def test_a_code_claim_without_a_path_is_refused(store):
    out = frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "record:nopath", "type": "record", "title": "about code",
         "props": {"kind": "code"}}]}, store=store)
    assert any("subject_path" in w and "record:nopath" in w for w in out["warnings"])
    assert not store.run("MATCH (n:Record) WHERE n.record_id = 'record:nopath' RETURN n.record_id AS id")


def test_v24_style_store_is_backed_up_and_backfilled(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    frag.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "decision:old", "type": "decision", "title": "old",
         "props": {"valid_from": "2026-03", "valid_until": "not a date",
                   "subject_path": "vinc:x/y.py"}}]}, store=s)
    s.run("MATCH ()-[g:GOVERNS]->() DELETE g")
    s.run("MATCH (n:Decision) SET n.valid_from_date = NULL, n.valid_from_prec = NULL, "
          "n.valid_until_prec = NULL, n.props = $p",
          {"p": '{"valid_from": "2026-03", "valid_until": "not a date", "subject_path": "vinc:x/y.py"}'})
    s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '24'")
    s.close()
    s = open_store(load_config({"data_dir": str(tmp_path / "db")}))
    s.provision(dim=8)
    backups = [p for p in tmp_path.iterdir() if p.name.startswith("db.v24-backup-")]
    assert backups, list(tmp_path.iterdir())
    row = s.run("MATCH (n:Decision) RETURN n.valid_from_date AS d, n.valid_until_date AS u")[0]
    assert str(row["d"]) == "2026-03-01" and row["u"] is None
    assert q.decide_paths(["vinc:x/y.py"], owner=OWNER, store=s)["paths"][0]["count"] == 1
    s.close()


def test_the_generated_modules_match_the_schema_file():
    from store import schema_file
    assert schema_file.stale() == []


def test_a_column_added_in_the_schema_file_reaches_the_ddl_and_the_migration():
    from store import schema_file
    doc = schema_file.load()
    doc["version"] = 33
    doc["labels"]["Record"]["columns"]["precision"] = "STRING"
    doc["migrations"].append({"version": 33, "statements": [
        "ALTER TABLE Record ADD precision STRING DEFAULT ''"]})
    gen: dict = {}
    exec(schema_file.render_store_module(doc), gen)
    assert gen["schema_version"] == 33
    assert ("precision", "STRING") in gen["node_tables"]["Record"]["cols"]
    assert [s for v, ss in gen["migrations"] if 32 < v for s in ss] == [
        "ALTER TABLE Record ADD precision STRING DEFAULT ''"]
    assert schema_file.stale(doc) == [str(schema_file.store_module)]


def test_schema_check_passes_on_a_fresh_store_and_names_drift(store):
    from store import schema_file
    assert schema_file.check(store)["ok"], schema_file.check(store)["drift"]
    doc = schema_file.load()
    doc["labels"]["Record"]["columns"]["nope"] = "STRING"
    assert "Record.nope: missing" in schema_file.check(store, doc)["drift"]


@pytest.mark.parametrize("damage", ["<<<<<<< HEAD\n", "def (:\n"])
def test_schema_write_regenerates_a_broken_generated_module(tmp_path, damage):
    import shutil
    import subprocess
    import sys
    from pathlib import Path
    from store import schema_file
    root = Path(schema_file.PATH).parent.parent
    for d in ("api", "store", "engines", "vinc_rag", "vinc_mcp", "vinc_store", "schema"):
        if (root / d).is_dir():
            shutil.copytree(root / d, tmp_path / d, ignore=shutil.ignore_patterns("__pycache__"))
    want = {}
    for rel in ("store/schema_gen.py", "api/node_schema_gen.py"):
        target = tmp_path / rel
        want[rel] = target.read_text(encoding="utf-8")
        lines = want[rel].splitlines(keepends=True)
        target.write_text("".join(lines[:2] + [damage] + lines[2:]), encoding="utf-8")
    out = subprocess.run([sys.executable, "-m", "api.cli", "schema", "write"], cwd=tmp_path,
                         env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(tmp_path),
                              "HOME": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1"},
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    for rel, text in want.items():
        assert (tmp_path / rel).read_text(encoding="utf-8") == text, rel
