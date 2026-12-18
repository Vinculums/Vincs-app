from __future__ import annotations

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from api import cli, vault_import
from api.export import build_files
from store.vault import VaultCodec
from store.vault.name import sanitize_label
from store.vault.notes import LinkIndex, read_front

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "vault_codec"
GRAPH = json.loads((CORPUS / "graph.json").read_text(encoding="utf-8"))


def _load(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _export_graph() -> dict[str, bytes]:
    return build_files("user:local", "md", {"nodes": GRAPH["nodes"], "edges": GRAPH["edges"]},
                       {"docs": GRAPH["docs"]},
                       {"docs": [{"doc_id": d["doc_id"], "topic": d["topic"]} for d in GRAPH["docs"]]})


def _cli(argv: list[str]) -> tuple[int, dict]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv)
    text = out.getvalue() or err.getvalue()
    return code, json.loads(text[text.index("{"):])


def test_export_goes_through_the_codec_and_matches_the_golden_vault():
    files = _export_graph()
    assert files == _load(CORPUS / "export")
    assert not any(p.startswith(("nodes/", "documents/")) for p in files)
    decoded = VaultCodec().decode(files)
    assert decoded.report["skipped"] == [] and decoded.report["dangling"] == []
    assert decoded.raw == {"vinc-export.json": files["vinc-export.json"]}


def test_old_stems_are_written_as_aliases_so_old_links_still_resolve():
    files = _export_graph()
    legacy = _load(CORPUS / "legacy")
    decoded = VaultCodec().decode(files)
    index = LinkIndex((p, read_front(files[p].decode("utf-8"))[0].get("aliases", []))
                      for p in files if p.endswith(".md"))
    for path in legacy:
        if path.startswith("nodes/") and not path.split("/")[-1].startswith("doc."):
            old = path.rsplit("/", 1)[-1][:-3]
            assert index.resolve(old) is not None, old
    assert index.resolve("item") == "concept/지식-그래프.md"
    assert all("aliases" not in n for n in decoded.graph.nodes)
    assert all("aliases" not in d for d in decoded.graph.docs)


def test_a_windows_device_name_with_an_extension_is_guarded():
    for raw in ("NUL.txt", "con.tar.gz", "COM1.md", "lpt9.x"):
        assert sanitize_label(raw).startswith("_"), raw
    assert sanitize_label("Nullable.txt") == "Nullable.txt"
    files = build_files("user:local", "md", {"nodes": [
        {"id": "concept:NUL.txt", "type": "concept", "title": "n"},
        {"id": "concept:nul.TXT", "type": "concept", "title": "m"}], "edges": []}, {"docs": []}, {"docs": []})
    names = [p.rsplit("/", 1)[-1] for p in files if p.startswith("concept/")]
    assert len(names) == 2 and all(n.startswith("_") for n in names)
    assert len({n.casefold() for n in names}) == 2


def _seed(data: str) -> None:
    from api.cli_tools import _bridge
    from vinc_mcp import tools
    with _bridge(SimpleNamespace(cmd="doc", data=data)) as bridge:
        for doc in ({"doc_id": "doc:guide", "title": "Guide", "topic": "work/search",
                     "text": "# Guide\n\nSee the search notes.\n"},
                    {"doc_id": "doc:NUL.txt", "title": "Device", "text": "device name\n"}):
            assert not tools.call("vinc_doc_put", dict(doc), bridge).get("error")
        result = tools.call("vinc_ingest", {"nodes": [
            {"id": "concept:hybrid-search", "type": "concept", "title": "Hybrid Search", "domain": "work/search",
             "tags": ["rag"], "props": {"name": "kept", "body": "kept too", "id": "inner"}},
            {"id": "concept:지식-그래프", "type": "concept", "title": "지식 그래프", "domain": "work/search"},
            {"id": "decision:use-hybrid", "type": "decision", "title": "Use hybrid", "domain": "work/search"}],
            "edges": [
                {"from": "decision:use-hybrid", "to": "concept:hybrid-search", "type": "about",
                 "evidence": "the guide says so"},
                {"from": "concept:hybrid-search", "to": "concept:지식-그래프", "type": "relates_to",
                 "evidence": "both index notes"}]}, bridge)
        assert not result.get("error"), result


def _graph(files: dict[str, bytes]):
    graph = VaultCodec().decode(files).graph
    nodes = sorted(json.dumps({k: v for k, v in n.items() if k not in ("created",)}, sort_keys=True,
                              ensure_ascii=False) for n in graph.nodes)
    edges = sorted(json.dumps({k: e.get(k) for k in ("from", "to", "type", "evidence")}, sort_keys=True,
                              ensure_ascii=False) for e in graph.edges)
    docs = sorted(json.dumps({k: d.get(k) for k in ("doc_id", "title", "topic", "text")}, sort_keys=True,
                             ensure_ascii=False) for d in graph.docs)
    return nodes, edges, docs


def test_a_store_copy_exported_and_imported_gives_the_same_nodes_edges_and_documents(tmp_path, monkeypatch):
    first, second = str(tmp_path / "first"), str(tmp_path / "second")
    monkeypatch.setenv("MEMORY_DATA_DIR", first)
    _seed(first)
    out_a, out_b = tmp_path / "a", tmp_path / "b"
    assert _cli(["--format", "json", "export", "--format", "md", "--out", str(out_a), "--owner", "tenant:local"])[0] == 0
    files_a = _load(out_a)
    monkeypatch.setenv("MEMORY_DATA_DIR", second)
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(out_a)])
    assert code == 0, report
    assert report["store_copy"] is True and report["notes"]["failed"] == []
    assert report["warning"] is None
    assert _cli(["--format", "json", "export", "--format", "md", "--out", str(out_b), "--owner", "tenant:local"])[0] == 0
    files_b = _load(out_b)
    nodes, edges, docs = _graph(files_a)
    assert len(docs) == 2 and len(edges) == 2
    assert _graph(files_b) == (nodes, edges, docs)
    code, again = _cli(["--json", "--target", "local", "import", "markdown", str(out_a)])
    assert code == 0 and again["notes"]["written"] == 0


def test_an_edited_document_in_a_store_copy_raises_the_mirror_warning():
    files = _export_graph()
    edited = dict(files)
    edited["Document/Guide.md"] = files["Document/Guide.md"].replace(b"title: ", b"title: v2 ", 1)
    assert vault_import.plan_copy(files)[4] == []
    assert vault_import.plan_copy(edited)[4] == ["concept:doc.doc:Guide"]


def _mirror_props(tmp_path: Path, name: str) -> dict:
    import csv
    out = tmp_path / name
    assert _cli(["--format", "json", "export", "--format", "csv", "--out", str(out), "--owner", "tenant:local"])[0] == 0
    rows = csv.DictReader(io.StringIO((out / "nodes.csv").read_text(encoding="utf-8")))
    return {r["id"]: json.loads(r["props"] or "{}") for r in rows if r["id"].startswith("concept:doc.")}


def _edit_mirror(data: str, mirror: str) -> None:
    from api.cli_tools import _bridge
    from vinc_mcp import tools
    with _bridge(SimpleNamespace(cmd="doc", data=data)) as bridge:
        assert not tools.call("vinc_ingest", {"nodes": [{"id": mirror, "type": "concept",
                                                         "props": {"mine": "keep me"}}]}, bridge).get("error")


def test_reimporting_unchanged_notes_replaces_an_edited_mirror_and_says_so(tmp_path, monkeypatch):
    data = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", data)
    notes = CORPUS.parent / "markdown_notes"
    assert _cli(["--json", "--target", "local", "import", "markdown", str(notes)])[0] == 0
    mirror = sorted(_mirror_props(tmp_path, "a"))[0]
    _edit_mirror(data, mirror)
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(notes)])
    assert code == 0 and report["warning"] == vault_import.MIRROR_WARNING
    assert len(report["notes"]["mirrors_replaced"]) == report["notes"]["documents"] > 0
    assert "mine" not in _mirror_props(tmp_path, "b")[mirror]


def test_reimporting_an_unchanged_store_copy_replaces_an_edited_mirror_and_says_so(tmp_path, monkeypatch):
    first, second = str(tmp_path / "first"), str(tmp_path / "second")
    monkeypatch.setenv("MEMORY_DATA_DIR", first)
    _seed(first)
    out = tmp_path / "copy"
    assert _cli(["--format", "json", "export", "--format", "md", "--out", str(out), "--owner", "tenant:local"])[0] == 0
    monkeypatch.setenv("MEMORY_DATA_DIR", second)
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(out)])
    assert code == 0 and report["warning"] is None and report["notes"]["mirrors_replaced"] == []
    _edit_mirror(second, "concept:doc.doc:guide")
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(out)])
    assert code == 0 and report["warning"] == vault_import.MIRROR_WARNING
    assert "concept:doc.doc:guide" in report["notes"]["mirrors_replaced"]
    assert "mine" not in _mirror_props(tmp_path, "b")["concept:doc.doc:guide"]


def _flaky_ingest(bridge):
    from vinc_mcp import tools

    def ok(name, args):
        return tools.call(name, args, bridge)

    def fail(name, args):
        if name == "vinc_ingest":
            return {"error": "boom", "code": "ingest_failed"}
        return ok(name, args)
    return ok, fail


def test_a_notes_import_interrupted_before_the_mirrors_is_repaired_by_the_next_run(tmp_path, monkeypatch):
    from api.cli_tools import _bridge
    data = str(tmp_path / "db")
    monkeypatch.setenv("MEMORY_DATA_DIR", data)
    notes = CORPUS.parent / "markdown_notes"
    with _bridge(SimpleNamespace(cmd="doc", data=data)) as bridge:
        ok, fail = _flaky_ingest(bridge)
        first = vault_import.run(vault_import.read_vault(notes), fail, target="local")
        assert first["stopped"] and first["notes"]["written"] > 0
        second = vault_import.run(vault_import.read_vault(notes), ok, target="local")
    assert not second.get("stopped") and second["edges"]["created"] > 0
    assert any(p.get("role") == "Professor" for p in _mirror_props(tmp_path, "a").values())


def test_a_store_copy_import_interrupted_before_the_mirrors_is_repaired_by_the_next_run(tmp_path, monkeypatch):
    from api.cli_tools import _bridge
    first, second = str(tmp_path / "first"), str(tmp_path / "second")
    monkeypatch.setenv("MEMORY_DATA_DIR", first)
    _seed(first)
    _edit_mirror(first, "concept:doc.doc:guide")
    out = tmp_path / "copy"
    assert _cli(["--format", "json", "export", "--format", "md", "--out", str(out), "--owner", "tenant:local"])[0] == 0
    monkeypatch.setenv("MEMORY_DATA_DIR", second)
    files = _load(out)
    with _bridge(SimpleNamespace(cmd="doc", data=second)) as bridge:
        ok, fail = _flaky_ingest(bridge)
        broken = vault_import.run_copy(files, fail, folder=str(out), target="local")
        assert broken["stopped"] and broken["notes"]["written"] > 0
        fixed = vault_import.run_copy(files, ok, folder=str(out), target="local")
    assert not fixed.get("stopped")
    assert _mirror_props(tmp_path, "a")["concept:doc.doc:guide"].get("mine") == "keep me"


def test_an_exact_old_stem_alias_wins_over_a_case_folded_stem():
    index = LinkIndex([("concept/Hybrid Search.md", ["Hybrid-Search"]), ("concept/hybrid-search.md", [])])
    assert index.resolve("Hybrid-Search") == "concept/Hybrid Search.md"
    assert index.resolve("hybrid-search") == "concept/hybrid-search.md"
    assert index.resolve("HYBRID-SEARCH") == "concept/hybrid-search.md"


def test_an_unquoted_wikilink_front_matter_value_stays_a_prop(tmp_path):
    (tmp_path / "A.md").write_text("---\nup: [[Beta]]\n---\ntext\n", encoding="utf-8")
    (tmp_path / "Beta.md").write_text("beta\n", encoding="utf-8")
    vault = vault_import.read_vault(tmp_path)
    note = next(n for n in vault.notes if n.rel == "A.md")
    assert note.props == {"up": "[[Beta]]"}
    assert ("A.md", "Beta.md") in vault.pairs


def test_a_store_copy_dry_run_lists_only_mirrors_that_already_exist(tmp_path, monkeypatch):
    first, second = str(tmp_path / "first"), str(tmp_path / "second")
    monkeypatch.setenv("MEMORY_DATA_DIR", first)
    _seed(first)
    out = tmp_path / "copy"
    assert _cli(["--format", "json", "export", "--format", "md", "--out", str(out), "--owner", "tenant:local"])[0] == 0
    monkeypatch.setenv("MEMORY_DATA_DIR", second)
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(out), "--dry-run"])
    assert code == 0 and report["warning"] is None and report["notes"]["mirrors_replaced"] == []
    assert _cli(["--json", "--target", "local", "import", "markdown", str(out)])[0] == 0
    code, report = _cli(["--json", "--target", "local", "import", "markdown", str(out), "--dry-run"])
    assert code == 0 and report["warning"] == vault_import.MIRROR_WARNING
    assert report["notes"]["mirrors_replaced"] == ["concept:doc.doc:NUL.txt", "concept:doc.doc:guide"]
