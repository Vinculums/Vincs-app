from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import cli, graph_import, import_common, remote_client


def _run(argv: list[str]) -> tuple[int, dict]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--json", *argv])
    text = out.getvalue() or err.getvalue()
    return code, json.loads(text[text.index("{"):])


def _run_human(argv: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--format", "human", *argv])
    return code, out.getvalue() + err.getvalue()


def _make_csv_graph(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "nodes.csv").write_text(
        "id:ID,:LABEL,name,h_index:int,score:float,active:boolean,aliases:string[],org_type\n"
        "p1,Person;Reviewer,Ana Souza,44,0.85,true,AS;Ana,\n"
        "p2,Person,Ben Okafor,14,0.4,false,,\n"
        "p1,Person,Ana Duplicate,99,1.0,true,,\n"
        "o1,Organization,KAIST,,,,,university\n"
        "pap1,Paper,Graph Survey,,,,, \n"
        "pap2,Paper,Graph Followup,,,,, \n",
        encoding="utf-8",
    )
    (folder / "edges.csv").write_text(
        ":START_ID,:END_ID,:TYPE,since:int,weight:float,role\n"
        "p1,o1,AFFILIATED_WITH,2019,,\n"
        "p1,o1,MEMBER_OF,2021,,\n"
        "p1,pap1,AUTHORED,,,first\n"
        "pap2,pap1,EXTENDS,,0.75,\n"
        "pap2,pap1,CITES,,0.5,\n"
        "p1,missing_id,AUTHORED,,,co-author\n",
        encoding="utf-8",
    )
    return folder


def _make_notion_folder(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "People 0123456789abcdef0123456789abcdef.csv").write_text(
        "Name,Role,Skills,Start date,Owned projects\n"
        'Ana Souza,Engineer,"Go, Python","January 6, 2024",'
        '"Search Revamp (https://www.notion.so/Search-Revamp-11111111111111111111111111111111?pvs=21), '
        'Billing v2 (https://www.notion.so/Billing-v2-22222222222222222222222222222222?pvs=21)"\n'
        'Ben Okafor,PM,SQL,"July 17, 2022",\n',
        encoding="utf-8-sig",
    )
    (folder / "Projects.csv").write_text(
        "Name,Status,Tags,Budget,Progress,Start,Owner\n"
        'Search Revamp,Done,"backend, growth","$5,000",90%,"September 16, 2026",'
        'Ana Souza (https://www.notion.so/Ana-Souza-33333333333333333333333333333333?pvs=21)\n'
        'Billing v2,In progress,"infra","$25,000",0%,"February 26, 2026",'
        'Ana Souza (https://www.notion.so/Ana-Souza-33333333333333333333333333333333?pvs=21)\n',
        encoding="utf-8-sig",
    )
    (folder / "Meetings.csv").write_text(
        "Name,Date,Duration (min),Summary,Project,Attendees\n"
        'Kickoff,"June 28, 2026",45,Agreed on scope.,'
        'Search Revamp (https://www.notion.so/Search-Revamp-11111111111111111111111111111111?pvs=21),'
        '"Ana Souza (https://www.notion.so/Ana-Souza-33333333333333333333333333333333?pvs=21), '
        'Ben Okafor (https://www.notion.so/Ben-Okafor-44444444444444444444444444444444?pvs=21)"\n',
        encoding="utf-8-sig",
    )
    return folder


def _make_json_nodelink(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    payload = {
        "nodes": [
            {"id": "c1", "type": "Concept", "title": "Hybrid Search",
             "topic": "rag/search", "props": {"rank": 1, "active": True}},
            {"id": "d1", "type": "Decision", "title": "Use hybrid search",
             "date": "2026-11-01", "props": {"choice": "hybrid"}},
            {"id": "e1", "type": "Episode", "title": "Bench run 1",
             "date": "2026-11-02", "props": {"summary": "Ran eval", "latency_ms": 42.5}},
            {"id": "t1", "type": "Widget", "title": "Alpha Widget",
             "props": {"count": 7}},
        ],
        "links": [
            {"source": "d1", "target": "c1", "type": "about", "props": {}},
            {"source": "e1", "target": "c1", "type": "about", "props": {}},
            {"source": "t1", "target": "c1", "type": "uses", "props": {"weight": 0.9}},
        ],
    }
    (folder / "graph.json").write_text(json.dumps(payload), encoding="utf-8")
    return folder


GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "folder_import" / "graph_import_concept_golden.json"


def _write_concept_mapping(folder: Path, dest: Path) -> Path:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    fmt = graph_import.read_source(folder).fmt
    mapping = dict(golden[fmt]["mapping"])
    dest.write_text(json.dumps(mapping), encoding="utf-8")
    return dest


def _read_store(data: str) -> tuple[dict[str, dict], list[dict]]:
    from api.cli_tools import _bridge
    from vinc_mcp import tools
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    with _bridge(SimpleNamespace(cmd="node", data=data)) as bridge:
        store = bridge.app.store
        for label, pk in (("Concept", "concept_id"), ("Decision", "decision_id"),
                          ("Record", "record_id"), ("Episode", "episode_id"),
                          ("Entity", "entity_id")):
            extra = ", n.props AS props, n.tags AS tags, n.domain AS domain" if label != "Entity" else ", n.tags AS tags, n.type AS etype"
            for row in store.run(f"MATCH (n:{label}) RETURN n.{pk} AS id, n.title AS title{extra}"):
                nid = str(row["id"])
                if "\x1f" in nid:
                    nid = nid.split("\x1f", 1)[1]
                row["id"] = nid
                row["label"] = label
                if isinstance(row.get("props"), str) and row["props"]:
                    row["props"] = json.loads(row["props"])
                nodes[nid] = row
        for nid in sorted(nodes):
            res = tools.call("vinc_edges", {"node": nid}, bridge)
            for e in res.get("edges") or []:
                edges.append(e)
    return nodes, edges


def test_csv_graph_detects_parses_typed_values_duplicates_and_dangling(tmp_path):
    folder = _make_csv_graph(tmp_path / "pg")
    graph = graph_import.read_source(folder)
    assert graph.fmt == "csv_graph"
    assert len(graph.nodes) == 5
    assert len(graph.duplicates) == 1 and graph.duplicates[0]["id"] == "p1"
    assert len(graph.dangling_edges) == 1 and graph.dangling_edges[0]["to"] == "missing_id"
    by_id = {n.source_id: n for n in graph.nodes}
    assert by_id["p1"].props["h_index"] == 44 and isinstance(by_id["p1"].props["h_index"], int)
    assert by_id["p1"].props["score"] == 0.85 and isinstance(by_id["p1"].props["score"], float)
    assert by_id["p1"].props["active"] is True
    assert by_id["p1"].props["aliases"] == ["AS", "Ana"]
    assert by_id["p1"].tags == ["Reviewer"]
    assert len(graph.edges) == 5


def test_notion_csv_detects_relations_dates_numbers_and_deduplicates_back_columns(tmp_path):
    folder = _make_notion_folder(tmp_path / "notion")
    graph = graph_import.read_source(folder)
    assert graph.fmt == "notion_csv"
    assert sorted(n.source_type for n in graph.nodes) == [
        "Meetings", "People", "People", "Projects", "Projects"
    ]
    assert len(graph.back_columns) == 1
    assert graph.back_columns[0]["source_type"] == "People"
    assert graph.back_columns[0]["column"] == "Owned projects"
    assert graph.back_columns[0]["inverse_of"] == "Projects.Owner"
    assert graph.back_columns[0]["edges_deduplicated"] == 2
    assert len(graph.edges) == 5
    by_title = {n.title: n for n in graph.nodes}
    assert by_title["Ana Souza"].props["Start date"] == "2024-01-06"
    assert by_title["Ana Souza"].props["Skills"] == ["Go", "Python"]
    assert by_title["Search Revamp"].props["Budget"] == 5000
    assert by_title["Search Revamp"].props["Progress"] == 0.9
    assert by_title["Billing v2"].props["Progress"] == 0
    assert by_title["Kickoff"].props["Duration (min)"] == 45
    assert by_title["Kickoff"].props["Date"] == "2026-06-28"


def test_json_nodelink_parses_nodes_links_and_preserves_types(tmp_path):
    folder = _make_json_nodelink(tmp_path / "nl")
    graph = graph_import.read_source(folder)
    assert graph.fmt == "json_nodelink"
    assert len(graph.nodes) == 4
    assert len(graph.edges) == 3
    mapping = graph_import.draft_mapping(graph)
    assert mapping["types"]["Concept"]["target"] == "concept"
    assert mapping["types"]["Decision"]["target"] == "decision"
    assert mapping["types"]["Episode"]["target"] == "episode"
    assert mapping["types"]["Widget"]["target"] == "entity"
    assert mapping["types"]["Widget"]["entity_type"] == "Widget"
    assert "source_type_prop" not in mapping["types"]["Widget"]
    assert mapping["relations"]["about"]["action"] == "about"
    assert mapping["relations"]["uses"]["action"] == "relates_to"


def test_draft_mapping_cli_writes_file_without_touching_store(tmp_path, monkeypatch):
    folder = _make_notion_folder(tmp_path / "notion")
    db = tmp_path / "db"
    monkeypatch.setenv("MEMORY_DATA_DIR", str(db))
    out_map = tmp_path / "my-map.json"
    code, res = _run(["import", "graph", str(folder), "--draft-mapping", "--mapping", str(out_map)])
    assert code == 0, res
    assert res["kind"] == "import.graph.draft"
    assert res["applied"] is False
    assert out_map.is_file()
    assert not db.exists()
    written = json.loads(out_map.read_text(encoding="utf-8"))
    assert written["types"]["People"]["target"] == "entity"
    assert written["types"]["People"]["entity_type"] == "People"
    assert written["types"]["People"]["date"] is None
    assert "Start date" in written["types"]["People"]["props"]
    assert written["relations"]["Owned projects"]["action"] == "skip"
    assert written["relations"]["Owner"]["action"] == "keep"


def test_dry_run_reports_unmapped_refusals_dropped_fields_duplicates_and_writes_nothing(tmp_path, monkeypatch):
    folder = _make_csv_graph(tmp_path / "pg")
    db = tmp_path / "db"
    monkeypatch.setenv("MEMORY_DATA_DIR", str(db))
    mapping = {
        "version": 1,
        "namespace": "pg-test",
        "types": {
            "Person": {"target": "entity", "title": "name", "props": ["h_index", "score"]},
            "Organization": {"target": "record", "title": "name", "props": ["org_type"]},
            "Paper": {"target": "concept", "title": "name", "props": []},
        },
        "relations": {
            "AFFILIATED_WITH": {"action": "keep", "reverse": False},
            "AUTHORED": {"action": "relates_to", "reverse": False},
            "EXTENDS": {"action": "supersedes", "reverse": False},
            "CITES": {"action": "about", "reverse": False},
        },
    }
    map_file = tmp_path / "map.json"
    map_file.write_text(json.dumps(mapping), encoding="utf-8")
    code, report = _run(["--target", "local", "import", "graph", str(folder),
                         "--mapping", str(map_file), "--dry-run"])
    assert code == 0, report
    assert report["applied"] is False and report["dry_run"] is True
    assert report["calls"]["made"] == 0
    assert report["unmapped"]["relations"] == ["MEMBER_OF"]
    assert "prop:active" in report["dropped_fields"]["entity"]
    reasons = {r["reason"] for r in report["refused_edges"]}
    assert "unsupported_type" in reasons
    assert "about_pair" in reasons
    assert "supersedes_pair" in reasons
    assert all(r["remedy"] for r in report["refused_edges"])
    assert len(report["duplicates"]) == 1
    assert len(report["dangling_edges"]) == 1


def test_import_csv_graph_two_pass_typed_props_and_idempotent_rerun(tmp_path, monkeypatch):
    folder = _make_csv_graph(tmp_path / "pg")
    db = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db)
    mapping = _write_concept_mapping(folder, tmp_path / "concept-map.json")
    code1, r1 = _run(["--target", "local", "import", "graph", str(folder), "--mapping", str(mapping)])
    assert code1 == 0, r1
    assert r1["nodes"]["created"] == 5 and r1["nodes"]["matched"] == 0
    assert r1["edges"]["created"] == 4 and r1["edges"]["unchanged"] == 0
    assert len(r1["edge_losses"]["collapsed_edges"]) == 1
    assert r1["edge_losses"]["props_folded_into_evidence"] == 5

    nodes, edges = _read_store(db)
    by_title = {n["title"]: n for n in nodes.values()}
    ana = by_title["Ana Souza"]
    assert ana["props"]["h_index"] == 44 and isinstance(ana["props"]["h_index"], int)
    assert ana["props"]["score"] == 0.85 and isinstance(ana["props"]["score"], float)
    assert ana["props"]["active"] is True
    assert ana["props"]["aliases"] == ["AS", "Ana"]
    assert ana["props"]["source_type"] == "Person"
    assert "Reviewer" in ana["tags"]

    rel_edges = {(e["from"], e["to"], e["type"]): e for e in edges}
    assert any(e["type"] == "DERIVES_FROM" and "EXTENDS" in (e.get("evidence") or "") for e in rel_edges.values())
    assert any("AFFILIATED_WITH" in (e.get("evidence") or "") and "MEMBER_OF" in (e.get("evidence") or "")
               for e in rel_edges.values())

    code2, r2 = _run(["--target", "local", "import", "graph", str(folder), "--mapping", str(mapping)])
    assert code2 == 0, r2
    assert r2["nodes"]["created"] == 0 and r2["nodes"]["matched"] == 5
    assert r2["edges"]["created"] == 0 and r2["edges"]["unchanged"] == 4


def test_entity_keep_and_fold_actions_with_reverse(tmp_path, monkeypatch):
    folder = _make_csv_graph(tmp_path / "pg")
    db = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db)
    mapping = {
        "version": 1,
        "namespace": "ent",
        "types": {
            "Person": {"target": "entity", "title": "name", "props": ["h_index"]},
            "Organization": {"target": "entity", "title": "name", "props": ["org_type"]},
            "Paper": {"target": "concept", "title": "name", "props": []},
        },
        "relations": {
            "AFFILIATED_WITH": {"action": "keep", "reverse": False},
            "MEMBER_OF": {"action": "fold_tags", "reverse": False},
            "AUTHORED": {"action": "fold_prop", "reverse": True, "prop": "authors"},
            "EXTENDS": {"action": "derives_from", "reverse": False},
            "CITES": {"action": "skip", "reverse": False},
        },
    }
    map_file = tmp_path / "ent.json"
    map_file.write_text(json.dumps(mapping), encoding="utf-8")
    code, rep = _run(["--target", "local", "import", "graph", str(folder), "--mapping", str(map_file)])
    assert code == 0, rep
    assert rep["nodes"]["created"] == 5
    assert rep["edges"]["created"] == 2
    assert rep["edge_losses"]["props_dropped"] >= 1
    assert "prop:active" in rep["dropped_fields"]["entity"]

    nodes, edges = _read_store(db)
    by_title = {n["title"]: n for n in nodes.values()}
    assert by_title["Ana Souza"]["label"] == "Entity"
    assert "MEMBER_OF:KAIST" in by_title["Ana Souza"]["tags"]
    assert by_title["Graph Survey"]["props"]["authors"] == "Ana Souza"
    assert any(e["type"] == "TYPED" and e.get("subtype") == "AFFILIATED_WITH"
               and e.get("props") == {"since": 2019} for e in edges)


def test_two_pass_ordering_and_hosted_quota_and_exit_codes(tmp_path, monkeypatch):
    folder = _make_json_nodelink(tmp_path / "nl")
    graph = graph_import.read_source(folder)
    mapping = graph_import.draft_mapping(graph)

    seen_calls: list[tuple[str, int, int]] = []

    def ok_call(name, args):
        if name == "vinc_whoami":
            return {"quota": {"metered": True, "remaining": 10, "resets_at": "2026-11-24T00:00:00Z"}}
        seen_calls.append((name, len(args.get("nodes") or []), len(args.get("edges") or [])))
        return {"executed": True, "merged": {
            "nodes": {"created": len(args.get("nodes") or []), "matched": 0},
            "edges": {"created": len(args.get("edges") or []), "unchanged": 0, "skipped_duplicate": 0},
        }}

    rep = graph_import.run(graph, mapping, ok_call, target="account", metered=True)
    assert rep["calls"]["made"] == 3 and rep["calls"]["planned"] == 3
    assert rep["quota_fit"] == {"needed": 2, "remaining": 10, "fits": True}
    assert seen_calls == [("vinc_ingest", 4, 0), ("vinc_ingest", 0, 3)]

    def low_quota_call(name, args):
        if name == "vinc_whoami":
            return {"quota": {"metered": True, "remaining": 1, "resets_at": "2026-11-24T00:00:00Z"}}
        return {"executed": True, "merged": {"nodes": {"created": 4, "matched": 0}, "edges": {}}}

    rep_q = graph_import.run(graph, mapping, low_quota_call, target="account", metered=True)
    assert rep_q["stopped"]["reason"] == "quota_exceeded"
    assert import_common.stop_exit(rep_q) == 6
    assert rep_q["nodes"]["batches"] == 1 and rep_q["edges"]["batches"] == 0

    def unknown_call(name, args):
        if name == "vinc_whoami":
            return {"quota": {"metered": True, "remaining": 10}}
        raise import_common.CallFailed(
            {"error": {"code": "outcome_unknown", "message": "timed out"}}, exit_code=7)

    rep_u = graph_import.run(graph, mapping, unknown_call, target="account", metered=True)
    assert rep_u["stopped"]["reason"] == "outcome_unknown"
    assert import_common.stop_exit(rep_u) == 7

    def fake_remote_call(name, args, space="personal"):
        if name == "vinc_whoami":
            return {"quota": {"metered": True, "remaining": 0, "resets_at": "2026-11-24T00:00:00Z"}}
        if name == "vinc_node":
            probes.append(args["node_id"])
            return {"found": False}
        raise AssertionError("should not write when remaining is 0")

    probes: list[str] = []
    monkeypatch.setattr(remote_client, "call", fake_remote_call)
    code, cli_rep = _run(["--target", "account", "--space", "personal", "import", "graph", str(folder)])
    assert code == 6
    assert cli_rep["stopped"]["reason"] == "quota_exceeded"
    assert len(probes) == 1 and cli_rep["calls"]["lookups"] == 1


def test_human_output_and_usage_errors(tmp_path, monkeypatch):
    folder = _make_notion_folder(tmp_path / "notion")
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    code, text = _run_human(["--target", "local", "import", "graph", str(folder), "--dry-run"])
    assert code == 0
    assert "format: notion_csv" in text
    assert "back-column deduplicated" in text
    assert "entity types: Meetings, People, Projects" in text
    mapping = _write_concept_mapping(folder, tmp_path / "concept-map.json")
    code, text = _run_human(["--target", "local", "import", "graph", str(folder), "--dry-run",
                             "--mapping", str(mapping)])
    assert code == 0
    assert "relation types recorded in evidence" in text
    assert "entity types: none" in text

    code_err, err_text = _run_human(["--target", "local", "--space", "team-1", "import", "graph", str(folder)])
    assert code_err == 2 and "--space" in err_text

    code_nf, nf_text = _run_human(["--target", "local", "import", "graph", str(folder),
                                   "--mapping", str(tmp_path / "nope.json")])
    assert code_nf == 2 and "mapping file not found" in nf_text


@pytest.mark.parametrize("fmt", ["csv_graph", "notion_csv", "json_nodelink"])
def test_explicit_concept_mapping_output_is_unchanged_golden(tmp_path, fmt):
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))[fmt]
    makers = {"csv_graph": _make_csv_graph, "notion_csv": _make_notion_folder,
              "json_nodelink": _make_json_nodelink}
    graph = graph_import.read_source(makers[fmt](tmp_path / fmt))
    plan = graph_import.plan_import(graph, json.loads(json.dumps(golden["mapping"])))
    got = json.loads(json.dumps({"nodes": plan.nodes, "edges": plan.edges,
                                 "refused_edges": plan.refused_edges}, sort_keys=True))
    want = {k: golden[k] for k in ("nodes", "edges", "refused_edges")}
    assert got == want
    assert plan.entity_types == []


def test_unknown_labels_default_to_entity_keeping_the_label(tmp_path):
    graph = graph_import.source_from_dict({"fmt": "json_nodelink", "root": str(tmp_path), "nodes": [
        {"source_id": "a", "source_type": "Person", "title": "Ana"},
        {"source_id": "b", "source_type": "Lab Group", "title": "KAIST AI"},
        {"source_id": "c", "source_type": "Concept", "title": "Graphs"},
        {"source_id": "d", "source_type": "Module", "title": "api.graph_import"},
        {"source_id": "e", "source_type": "code_module", "title": "store.pkns"},
    ], "edges": []})
    mapping = graph_import.draft_mapping(graph, namespace="t")
    assert mapping["types"]["Person"]["target"] == "entity"
    assert mapping["types"]["Person"]["entity_type"] == "Person"
    assert mapping["types"]["Lab Group"]["entity_type"] == "entity"
    assert mapping["types"]["Lab Group"]["source_type_prop"] is True
    assert mapping["types"]["Concept"]["target"] == "concept"
    assert mapping["types"]["Module"]["target"] == "concept"
    assert mapping["types"]["code_module"]["target"] == "concept"

    plan = graph_import.plan_import(graph, mapping)
    by_title = {n["title"]: n for n in plan.nodes}
    assert by_title["Ana"]["type"] == "Person" and by_title["Ana"]["id"].startswith("entity:")
    assert by_title["KAIST AI"]["type"] == "entity"
    assert by_title["KAIST AI"]["props"]["source_type"] == "Lab Group"
    assert by_title["api.graph_import"]["type"] == "concept"
    assert by_title["api.graph_import"]["props"]["source_type"] == "Module"
    assert plan.entity_types == ["Person", "entity"]


def test_default_entity_import_writes_entities_locally(tmp_path, monkeypatch):
    folder = _make_csv_graph(tmp_path / "pg")
    db = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db)
    code, rep = _run(["--target", "local", "import", "graph", str(folder)])
    assert code == 0, rep
    assert rep["counts"]["nodes_by_kind"] == {"entity": 5}
    assert rep["types"]["would_create"] == ["Organization", "Paper", "Person"]
    nodes, _ = _read_store(db)
    entities = [n for n in nodes.values() if n["label"] == "Entity"]
    assert len(entities) == 5
    assert {n["etype"] for n in entities} == {"Organization", "Paper", "Person"}
    activated = sorted(n["title"] for n in nodes.values() if n["label"] == "Record" and n["title"].startswith("New type"))
    assert activated == ["New type Organization", "New type Paper", "New type Person"]


def test_dry_run_reports_types_and_refuse_blocks_before_any_write(tmp_path):
    folder = _make_csv_graph(tmp_path / "pg")
    graph = graph_import.read_source(folder)
    mapping = graph_import.draft_mapping(graph)
    calls: list[str] = []

    def call(name, args):
        calls.append(name)
        return {"executed": True, "merged": {"nodes": {"created": 0, "matched": 0},
                                             "edges": {"created": 0, "unchanged": 0, "skipped_duplicate": 0}}}

    rep = graph_import.run(graph, mapping, call, dry_run=True)
    assert rep["types"] == {"would_create": ["Organization", "Paper", "Person"], "unratified": []}

    known = {"Person"}
    checker = lambda types: [t for t in types if t not in known]  # noqa: E731
    warn = graph_import.run(graph, mapping, call, dry_run=True, unratified_check=checker)
    assert warn["types"]["unratified"] == ["Organization", "Paper"]
    assert "stopped" not in warn

    strict = graph_import.run(graph, mapping, call, dry_run=False, type_checks="refuse",
                              unratified_check=checker)
    assert "stopped" not in strict and strict["types"]["unratified"] == ["Organization", "Paper"]
    assert calls


def test_reimport_after_concept_import_keeps_concepts_and_says_so(tmp_path, monkeypatch):
    folder = _make_csv_graph(tmp_path / "pg")
    db = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", db)
    mapping = _write_concept_mapping(folder, tmp_path / "concept-map.json")
    golden_ns = json.loads(mapping.read_text(encoding="utf-8"))["namespace"]
    data = json.loads(mapping.read_text(encoding="utf-8"))
    data["namespace"] = "pg"
    mapping.write_text(json.dumps(data), encoding="utf-8")
    assert golden_ns == "golden"
    code1, r1 = _run(["--target", "local", "import", "graph", str(folder), "--mapping", str(mapping)])
    assert code1 == 0, r1
    assert r1["nodes"]["created"] == 5
    before, _ = _read_store(db)

    code2, r2 = _run(["--target", "local", "import", "graph", str(folder)])
    assert code2 == 0, r2
    assert r2["nodes"]["created"] == 0 and r2["nodes"]["matched"] == 5
    assert r2["counts"]["nodes_by_kind"] == {"concept": 5}
    assert r2["types"]["would_create"] == []
    labels = {n["label"]: n for n in r2["notices"]}
    assert set(labels) == {"Organization", "Paper", "Person"}
    assert labels["Person"]["earlier_concepts"] == 2
    assert "Person: kept as Concept because 2 earlier Concept nodes" in labels["Person"]["message"]
    assert "target: entity" in labels["Person"]["message"]
    after, _ = _read_store(db)
    assert set(after) == set(before)

    code3, text = _run_human(["--target", "local", "import", "graph", str(folder), "--dry-run"])
    assert code3 == 0
    assert "Paper: kept as Concept because 2 earlier Concept nodes" in text


def test_call_lookup_probes_a_bounded_sample_per_label(tmp_path):
    graph = graph_import.read_source(_make_csv_graph(tmp_path / "pg"))
    mapping = graph_import.draft_mapping(graph)
    asked: list[str] = []

    def call(name, args):
        asked.append(args["node_id"])
        return {"found": args["node_id"].startswith("concept:")}

    kept, notices = graph_import.keep_earlier_concepts(
        graph, mapping, graph_import.call_concept_lookup(call), per_label=1)
    assert len(asked) == 3
    assert {n["label"] for n in notices} == {"Organization", "Paper", "Person"}
    assert all(spec["target"] == "concept" for spec in kept["types"].values())

    fresh, none = graph_import.keep_earlier_concepts(graph, mapping, lambda ids: set())
    assert none == [] and fresh is mapping


def test_entity_concept_derives_and_prerequisite_edges_are_stored(tmp_path, monkeypatch):
    folder = tmp_path / "mix"
    folder.mkdir()
    (folder / "graph.json").write_text(json.dumps({
        "nodes": [{"id": "a", "labels": ["Person"], "name": "A"},
                  {"id": "b", "labels": ["Concept"], "name": "B"}],
        "links": [{"source": "a", "target": "b", "type": "EXTENDS"},
                  {"source": "b", "target": "a", "type": "REQUIRES"}],
    }), encoding="utf-8")
    graph = graph_import.read_source(folder)
    mapping = graph_import.draft_mapping(graph)
    assert mapping["relations"]["EXTENDS"]["action"] == "derives_from"
    assert mapping["relations"]["REQUIRES"]["action"] == "prerequisite_of"
    monkeypatch.setenv("MEMORY_DATA_DIR", str(tmp_path / "db"))
    code, rep = _run(["--target", "local", "import", "graph", str(folder)])
    assert code == 0, rep
    assert rep["refused_edges"] == []
    assert rep["edges"]["created"] == 2 and rep["edges"]["warnings"] == []


def _people_graph(tmp_path: Path, old: int, new: int):
    rows = [{"source_id": f"n{i}", "source_type": "Person", "title": f"New {i}"} for i in range(new)]
    rows += [{"source_id": f"o{i}", "source_type": "Person", "title": f"Old {i}"} for i in range(old)]
    return graph_import.source_from_dict({"fmt": "json_nodelink", "nodes": rows, "edges": []},
                                         namespace="fx2")


def test_account_sample_spreads_and_never_drafts_entity_silently(tmp_path):
    assert graph_import.spread_sample([str(i) for i in range(20)], 8)[:3] == ["0", "9", "19"]
    assert len(graph_import.spread_sample([str(i) for i in range(20)], 8)) == 8

    graph = _people_graph(tmp_path, old=2, new=3)
    mapping = graph_import.draft_mapping(graph, namespace="fx2")
    earlier = {graph_import.stable_id("fx2", "concept", "Person", f"o{i}") for i in range(2)}
    asked: list[str] = []

    def call(name, args):
        asked.append(args["node_id"])
        return {"found": args["node_id"] in earlier}

    kept, notices = graph_import.keep_earlier_concepts(
        graph, mapping, graph_import.call_concept_lookup(call), per_label=3)
    assert len(asked) == 3
    assert kept["types"]["Person"]["target"] == "concept"
    assert notices[0]["kept"] == "concept"

    big = _people_graph(tmp_path, old=1, new=40)
    big_map = graph_import.draft_mapping(big, namespace="fx2")
    earlier_one = {graph_import.stable_id("fx2", "concept", "Person", "o0")}
    probe = graph_import.call_concept_lookup(lambda n, a: {"found": a["node_id"] in earlier_one})
    for limit in (3, graph_import.PROBE_PER_LABEL):
        out, notes = graph_import.keep_earlier_concepts(big, big_map, probe, per_label=limit)
        assert out["types"]["Person"]["target"] == "concept"
        assert notes and notes[0]["label"] == "Person"

    lonely = _people_graph(tmp_path, old=0, new=40)
    lonely_map = graph_import.draft_mapping(lonely, namespace="fx2")
    nothing = graph_import.call_concept_lookup(lambda n, a: {"found": False})
    out, notes = graph_import.keep_earlier_concepts(lonely, lonely_map, nothing, per_label=8)
    assert out["types"]["Person"]["target"] == "entity"
    assert notes == [{"label": "Person", "kept": "entity", "checked": 8, "ids": 40, "partial": True,
                      "message": "Person: checked 8 of 40 ids; if this folder was imported before as "
                                 "Concepts, pass a mapping with target: concept"}]
    rep = graph_import.run(lonely, lonely_map, lambda n, a: {"found": False}, dry_run=True,
                           earlier_concepts=nothing, earlier_per_label=8)
    assert rep["calls"]["lookups"] == 8
    assert "Person: checked 8 of 40 ids" in graph_import.human(rep)
