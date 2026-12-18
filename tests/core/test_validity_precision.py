from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

import pytest

from api import docstore
from api import fragment as frag
from api import query as q
from store import embedded_schema as es
from store import pkns, validity
from store.backend import open_store
from store.config import load_config

OWNER = "user:v29"
ROOT = Path(__file__).resolve().parents[2]
ALLOWED = {"store/path_index.py", "store/validity.py"}
OLD = re.compile(r"\b(?!props\b)[A-Za-z_]\w*\.valid_(?:from|until)\b(?!_)|\{alias\}\.valid_(?:from|until)\b(?!_)")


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


def _cypher_strings(text: str):
    for m in re.finditer(r"([fFrR]{0,2})(\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*')", text):
        yield text.count("\n", 0, m.start()) + 1, m.group(2)


def test_no_code_outside_the_migration_reads_or_writes_the_old_string_columns():
    hits = []
    for top in ("api", "store", "vinc_mcp", "vinc_rag", "engines"):
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel in ALLOWED:
                continue
            for line, lit in _cypher_strings(path.read_text(encoding="utf-8")):
                if re.search(r"\b(MATCH|RETURN|SET|WHERE|AS|coalesce)\b", lit) or "{alias}" in lit:
                    for m in OLD.finditer(lit):
                        hits.append(f"{rel}:{line}: {m.group(0)}")
    assert hits == []


@pytest.mark.parametrize("raw,date,prec", [
    ("2026", "2026-01-01", "Y"), ("2026-03", "2026-03-01", "M"), ("2026-03-05", "2026-03-05", "D"),
    ("2026-03-05T10:00:00Z", "2026-03-05", "TT10:00:00Z"), ("", None, None), (None, None, None),
    ("not a date", None, None), ("2026-02-30", None, "X2026-02-30")])
def test_split_keeps_the_precision(raw, date, prec):
    assert validity.split(raw) == (date, prec)
    if date:
        assert validity.render(_dt.date.fromisoformat(date), prec) == (raw[:10] if prec == "D" else raw)


def test_schema_v29_adds_the_precision_columns():
    stmts = es.migration_statements(28)
    for lbl in ("Concept", "Record", "Decision", "_DocMeta"):
        assert f"ALTER TABLE {lbl} ADD valid_from_prec STRING" in stmts
        assert f"ALTER TABLE {lbl} ADD valid_until_prec STRING" in stmts
    assert "ALTER TABLE _DocMeta ADD valid_from_date DATE" in stmts
    assert es.VALIDITY_PRECISION_VERSION == 29
    assert es.DECISION_VALIDITY_VERSION == 30


@pytest.mark.parametrize("label,kind", [("Concept", "concept"), ("Record", "record")])
def test_validity_round_trips_byte_for_byte(store, label, kind):
    nodes = [{"id": f"{kind}:{p}", "type": kind, "title": p, "valid_from": vf, "valid_until": vu}
             for p, vf, vu in (("y", "2026", "2027"), ("m", "2026-03", "2026-09"),
                               ("d", "2026-03-05", ""))]
    frag.merge_fragment({"owner": OWNER, "nodes": nodes}, store=store)
    for n in nodes:
        got = q.node(n["id"], owner=OWNER, store=store)["node"]
        assert (got["valid_from"], got["valid_until"]) == (n["valid_from"], n["valid_until"])
    row = store.run(f"MATCH (n:{label}) WHERE n.title = 'm' RETURN n.valid_from_date AS d, "
                    "n.valid_from_prec AS p")[0]
    assert (str(row["d"]), row["p"]) == ("2026-03-01", "M")
    assert not [c for c, _t in store.table_columns(label) if c in ("valid_from", "valid_until")]


def test_a_document_keeps_its_validity_form(store):
    docstore.put_doc(store, owner=OWNER, doc_id="doc.v29", title="t", text="# t\n\nbody text",
                     valid_from="2026-04", valid_until="2027")
    row = store.run("MATCH (d:_DocMeta) WHERE d.doc_id CONTAINS 'doc.v29' RETURN "
                    + validity.cols("d") + ", d.valid_from_prec AS p")[0]
    assert (row["valid_from"], row["valid_until"], row["p"]) == ("2026-04", "2027", "M")


def test_v28_store_is_backed_up_backfilled_and_reported(tmp_path, monkeypatch, capfd):
    s = _open(tmp_path, monkeypatch)
    for lbl in ("Concept", "Record", "_DocMeta"):
        for col in ("valid_from", "valid_until"):
            s.run(f"ALTER TABLE {lbl} ADD {col} STRING DEFAULT ''")
    s.run("MERGE (n:Concept {concept_id: $k}) SET n.owner_id = $o, "
          "n.valid_from = '2026-05', n.valid_until = '2026-06-01T12:00:00Z'",
          {"o": OWNER, "k": pkns.key(OWNER, "concept:old")})
    s.run("MERGE (n:Record {record_id: $k}) SET n.owner_id = $o, "
          "n.valid_from = 'someday', n.valid_until = ''", {"o": OWNER, "k": pkns.key(OWNER, "record:bad")})
    s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '28'")
    s.close()
    for _ in range(2):
        s = open_store(load_config({"data_dir": str(tmp_path / "db")}))
        s.provision(dim=8)
        row = s.run("MATCH (n:Concept) WHERE n.concept_id = $k RETURN "
                    + validity.cols("n") + ", n.valid_from_prec AS p, n.valid_until_date AS ud",
                    {"k": pkns.key(OWNER, "concept:old")})[0]
        assert (row["valid_from"], row["valid_until"], row["p"]) == ("2026-05", "2026-06-01T12:00:00Z", "M")
        assert str(row["ud"]) == "2026-06-02"
        bad = s.run("MATCH (n:Record) WHERE n.record_id = $k RETURN n.valid_from_date AS d, "
                    "n.valid_from_prec AS p, n.valid_until_prec AS up, " + validity.cols("n"),
                    {"k": pkns.key(OWNER, "record:bad")})[0]
        assert bad == {"d": None, "p": "Xsomeday", "up": "", "valid_from": "someday", "valid_until": ""}
        s.close()
    assert [p for p in tmp_path.iterdir() if p.name.startswith("db.v28-backup-")]
    err = capfd.readouterr().err
    assert "someday" in err and "2026-06-01T12:00:00Z" in err


def test_a_time_of_day_bound_is_kept_and_compared_as_holds_during_does(store):
    from store import temporal_predicate as tp
    from store.querybase import holds_during
    frag.merge_fragment({"owner": OWNER, "nodes": [{"id": "record:t", "type": "record", "title": "t"}]},
                        store=store)
    vf, vu = "2026-10-13T00:30:00+09:00", "2026-10-13T09:00:00+09:00"
    store.run("MATCH (n:Record) WHERE n.title = 't' SET " + validity.set_clause("n"), validity.params(vf, vu))
    got = q.node("record:t", owner=OWNER, store=store)["node"]
    assert (got["valid_from"], got["valid_until"]) == (vf, vu)
    row = store.run("MATCH (n:Record) WHERE n.title = 't' RETURN n.valid_from_date AS fd, "
                    "n.valid_until_date AS ud")[0]
    assert (str(row["fd"]), str(row["ud"])) == ("2026-10-13", "2026-10-14")

    def holds(lo, hi):
        rows = store.run("MATCH (n:Record) WHERE n.title = 't' RETURN " + tp.overlap("n") + " AS h",
                         tp.params((lo, hi)))
        return rows[0]["h"]

    for scope in (("2026-10-12", "2026-10-13"), ("2026-10-13", "2026-10-14"), ("2026-10-10", "2026-10-12"),
                  ("2026-10-14", "2026-10-15")):
        assert holds(*scope) is holds_during(vf, vu, scope), scope


@pytest.mark.parametrize("raw", ["next week", "2026-1-1", "someday soon", "2026-02-30"])
def test_text_that_is_not_a_date_is_kept_verbatim(store, raw):
    assert validity.precision_of(raw) == "X" + raw
    frag.merge_fragment({"owner": OWNER, "nodes": [{"id": "record:x", "type": "record", "title": "x"}]},
                        store=store)
    store.run("MATCH (n:Record) WHERE n.title = 'x' SET " + validity.set_clause("n"), validity.params(raw, raw))
    got = q.node("record:x", owner=OWNER, store=store)["node"]
    assert (got["valid_from"], got["valid_until"]) == (raw, raw)


def test_import_of_a_v28_dump_derives_the_date_and_precision(store, tmp_path, monkeypatch):
    from store import migrate
    dump = {"schema_version": 28, "nodes": {
        "Concept": [{"concept_id": pkns.key(OWNER, "concept:old"), "owner_id": OWNER, "title": "old",
                     "valid_from": "2026-05", "valid_until": "2027"}],
        "Record": [{"record_id": pkns.key(OWNER, "record:junk"), "owner_id": OWNER, "title": "junk",
                    "valid_from": "next week", "valid_until": "2026-06-01T12:00:00Z"}],
        "Decision": [{"decision_id": pkns.key(OWNER, "decision:d"), "owner_id": OWNER, "title": "d",
                      "props": '{"valid_from": "2025-03", "valid_until": "2025-04-02"}'}]},
        "edges": [], "meta": {}}
    migrate.import_store(store, dump, dim=8)
    rows = {r["t"]: r for r in store.run(
        "MATCH (n) WHERE n.title IN ['old', 'junk', 'd'] RETURN n.title AS t, " + validity.cols("n")
        + ", n.valid_from_prec AS p")}
    assert {t: (r["valid_from"], r["valid_until"], r["p"]) for t, r in rows.items()} == {
        "old": ("2026-05", "2027", "M"), "junk": ("next week", "2026-06-01T12:00:00Z", "Xnext week"),
        "d": ("2025-03", "2025-04-02", "M")}
    dprops = store.run("MATCH (n:Decision) WHERE n.title = 'd' RETURN n.props AS p")[0]["p"]
    assert "valid_from" not in dprops and "valid_until" not in dprops


def test_decision_writes_store_validity_only_in_columns(store):
    import json
    from api import graph_read, mutation_contract, node_read, share, sync

    nodes = [
        {"id": "decision:ym", "type": "decision", "title": "ym", "domain": "eng",
         "props": {"decided_by": "owner", "valid_from": "2025", "valid_until": "2026-09"}},
        {"id": "decision:empty", "type": "decision", "title": "empty", "domain": "eng",
         "props": {"decided_by": "owner", "valid_from": "2026-03-05", "valid_until": ""}},
        {"id": "decision:none", "type": "decision", "title": "none", "domain": "eng",
         "props": {"decided_by": "owner"}},
    ]
    frag.merge_fragment({"owner": OWNER, "nodes": nodes}, store=store)
    raw = {r["t"]: json.loads(r["p"] or "{}") for r in store.run(
        "MATCH (n:Decision) WHERE n.owner_id = $o RETURN n.title AS t, n.props AS p", {"o": OWNER})}
    for t, props in raw.items():
        assert "valid_from" not in props and "valid_until" not in props, (t, props)

    got_ym = q.node("decision:ym", owner=OWNER, store=store)["node"]
    assert got_ym["props"] == {"decided_by": "owner", "valid_from": "2025", "valid_until": "2026-09"}
    got_empty = q.node("decision:empty", owner=OWNER, store=store)["node"]
    assert got_empty["props"] == {"decided_by": "owner", "valid_from": "2026-03-05", "valid_until": ""}
    got_none = q.node("decision:none", owner=OWNER, store=store)["node"]
    assert got_none["props"] == {"decided_by": "owner"}

    ctx = node_read.node_context(node="decision:ym", owner=OWNER, store=store)
    assert ctx["props"]["valid_from"] == "2025" and ctx["props"]["valid_until"] == "2026-09"
    assert (ctx["valid_from"], ctx["valid_until"]) == ("2025", "2026-09")

    delta = sync.export_delta(owner=OWNER, since=0, everything=True, store=store)
    by_id = {n["id"]: n for n in delta["nodes"]}
    assert by_id["decision:ym"]["props"] == {"decided_by": "owner", "valid_from": "2025", "valid_until": "2026-09"}
    assert by_id["decision:empty"]["props"] == {"decided_by": "owner", "valid_from": "2026-03-05", "valid_until": ""}
    assert by_id["decision:none"]["props"] == {"decided_by": "owner"}

    for nid in ("decision:ym", "decision:empty", "decision:none"):
        snap = sync._local_snapshot(store, "Decision", "decision_id", nid, OWNER)
        assert snap["props"] == by_id[nid]["props"], nid

    pack = share.build_share_pack(owner=OWNER, domain="eng", store=store)
    pnodes = {n["id"]: n for n in pack["fragment"]["nodes"]}
    assert pnodes["decision:ym"]["props"] == {"decided_by": "owner", "valid_from": "2025", "valid_until": "2026-09"}

    tn = graph_read.topic_nodes("eng", owner=OWNER, props=True, store=store)
    trows = {r["id"]: r for r in tn["rows"]}
    assert trows["decision:ym"]["props"] == {"decided_by": "owner", "valid_from": "2025", "valid_until": "2026-09"}

    rev1 = got_ym["rev"]
    frag.merge_fragment({"owner": OWNER, "nodes": [nodes[0]]}, store=store)
    assert q.node("decision:ym", owner=OWNER, store=store)["node"]["rev"] == rev1

    patched = mutation_contract.prepare_fragment(
        store, {"owner": OWNER, "nodes": [{"id": "decision:ym", "type": "decision",
                                           "expected_rev": rev1, "props_patch": {"note": "kept"}}]}, OWNER)
    frag.merge_fragment(patched, store=store)
    after_patch = q.node("decision:ym", owner=OWNER, store=store)["node"]
    assert after_patch["rev"] == rev1 + 1
    assert after_patch["props"] == {"decided_by": "owner", "note": "kept",
                                    "valid_from": "2025", "valid_until": "2026-09"}
    raw_after = json.loads(store.run(
        "MATCH (n:Decision) WHERE n.title = 'ym' RETURN n.props AS p")[0]["p"])
    assert "valid_from" not in raw_after and "valid_until" not in raw_after


def test_v29_to_v30_migration_strips_decision_props_after_columns_and_is_idempotent(tmp_path, monkeypatch):
    import json
    s = _open(tmp_path, monkeypatch)
    s.run("MERGE (n:Decision {decision_id: $k}) SET n.owner_id = $o, n.title = 'unheld', "
          "n.props = $p",
          {"o": OWNER, "k": pkns.key(OWNER, "decision:unheld"),
           "p": json.dumps({"decided_by": "a", "valid_from": "2025", "valid_until": "2025-07-01T00:00:00+02:00"})})
    s.run("MERGE (n:Decision {decision_id: $k}) SET n.owner_id = $o, n.title = 'held', "
          "n.props = $p, n.valid_from_date = date('2024-03-01'), n.valid_from_prec = 'M', "
          "n.valid_until_date = NULL, n.valid_until_prec = ''",
          {"o": OWNER, "k": pkns.key(OWNER, "decision:held"),
           "p": json.dumps({"decided_by": "b", "valid_from": "2024-03", "valid_until": ""})})
    s.run("MERGE (n:Decision {decision_id: $k}) SET n.owner_id = $o, n.title = 'bad', "
          "n.props = $p",
          {"o": OWNER, "k": pkns.key(OWNER, "decision:bad"),
           "p": json.dumps({"valid_from": "2026-02-30"})})
    s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '29'")
    s.close()

    for run in range(2):
        s = open_store(load_config({"data_dir": str(tmp_path / "db")}))
        s.provision(dim=8)
        for nid, want in (
            ("decision:unheld", {"decided_by": "a", "valid_from": "2025", "valid_until": "2025-07-01T00:00:00+02:00"}),
            ("decision:held", {"decided_by": "b", "valid_from": "2024-03", "valid_until": ""}),
            ("decision:bad", {"valid_from": "2026-02-30"}),
        ):
            got = q.node(nid, owner=OWNER, store=s)["node"]
            assert got["props"] == want, (run, nid, got["props"])
        for r in s.run("MATCH (n:Decision) WHERE n.owner_id = $o RETURN n.props AS p", {"o": OWNER}):
            p = json.loads(r["p"] or "{}")
            assert "valid_from" not in p and "valid_until" not in p
        if run == 0:
            s.run("MATCH (m:_SchemaMeta) WHERE m.key = 'schema_version' SET m.value = '29'")
        s.close()
    assert [p for p in tmp_path.iterdir() if p.name.startswith("db.v29-backup-")]
