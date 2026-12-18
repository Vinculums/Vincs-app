from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from api.export import build_files
from store.vault import Manifest, VaultCodec, VaultError, VaultGraph, changed_files
from store.vault.codec import MIRROR_PREFIX
from store.vault.link import parse_link
from store.vault.name import fold_case, sanitize_label
from store.vault.yaml import emit_yaml_entries, parse_yaml_value

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CORPUS = FIXTURES / "vault_codec"
GRAPH = json.loads((CORPUS / "graph.json").read_text(encoding="utf-8"))
NODE_FRONT = ["id", "title", "domain", "tags", "valid_from", "valid_until", "one_liner", "content_time",
              "created", "date", "summary"]
DOC_FRONT = ["doc_id", "title", "topic", "origin", "updated_at", "content_hash", "content_time", "created_at",
             "valid_from", "valid_until", "superseded_by"]


def load(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def graph_of(data: dict) -> VaultGraph:
    return VaultGraph(data["nodes"], data["edges"], data["docs"])


def round_trip(graph: VaultGraph, manifest: Manifest | None = None, raw=None) -> VaultGraph:
    files, _ = VaultCodec().encode(graph.nodes, graph.edges, graph.docs, manifest, raw)
    decoded = VaultCodec().decode(files)
    assert decoded.report["skipped"] == [] and decoded.report["dangling"] == []
    return decoded.graph


def legacy_files() -> dict[str, bytes]:
    return build_files("user:local", "md", {"nodes": GRAPH["nodes"], "edges": GRAPH["edges"]},
                       {"docs": GRAPH["docs"]},
                       {"docs": [{"doc_id": d["doc_id"], "topic": d["topic"]} for d in GRAPH["docs"]]})


def test_fixture_graph_round_trips_with_evidence_validity_mirrors_and_reserved_prop_names():
    graph = graph_of(GRAPH)
    assert round_trip(graph).canonical() == graph.canonical()
    hybrid = next(n for n in GRAPH["nodes"] if n["id"] == "concept:hybrid search")
    assert {"name", "body", "id", "type"} <= set(hybrid["props"])
    assert any("valid_to" in e for e in GRAPH["edges"])
    assert any(n["id"].startswith(MIRROR_PREFIX) for n in GRAPH["nodes"])


def test_encode_is_byte_stable_against_the_golden_vault():
    files, _ = VaultCodec().encode(GRAPH["nodes"], GRAPH["edges"], GRAPH["docs"])
    assert files == load(CORPUS / "vinc")


def test_mirror_is_written_into_its_document_note_not_as_a_separate_file():
    files, _ = VaultCodec().encode(GRAPH["nodes"], GRAPH["edges"], GRAPH["docs"])
    assert not any("doc.doc" in path for path in files)
    note = files["Document/guide-a3f0a935.md"].decode("utf-8")
    assert "\nmirror:\n" in note and "\nrelates_to:\n" in note
    decoded = VaultCodec().decode(files).graph
    assert sum(1 for n in decoded.nodes if n["id"] == "concept:doc.doc:guide") == 1


def test_unchanged_vault_reports_no_changed_files_by_crc32():
    files = load(CORPUS / "vinc")
    assert VaultCodec().decode(files).changed == []
    edited = dict(files)
    edited["Person/maya.md"] = files["Person/maya.md"] + b"\nA new line.\n"
    assert VaultCodec().decode(edited).changed == ["Person/maya.md"]
    manifest = VaultCodec().decode(files).manifest
    gone = {k: v for k, v in files.items() if k != "concept/_con.md"}
    assert changed_files(gone, manifest) == ["concept/_con.md"]


def test_unsafe_and_case_colliding_names_leave_no_unresolved_link():
    files, _ = VaultCodec().encode(GRAPH["nodes"], GRAPH["edges"], GRAPH["docs"])
    notes = [p for p in files if p.endswith(".md")]
    assert len({fold_case(p) for p in notes}) == len(notes)
    for path in notes:
        for part in path[:-3].split("/"):
            assert sanitize_label(part) == part
        for line in files[path].decode("utf-8").splitlines():
            if "[[" in line:
                target = parse_link(line.split("target: ", 1)[-1].strip().strip('"'))
                assert target is not None and f"{target.label}/{target.key}.md" in files


def test_manifest_records_learned_keys_bodies_raw_files_and_file_crcs():
    raw = {".settings/app.json": b"{}\n", "assets/pic.png": b"\x89PNG"}
    files, manifest = VaultCodec().encode(GRAPH["nodes"], GRAPH["edges"], GRAPH["docs"], raw=raw)
    data = json.loads(files[".vinc/manifest.json"])
    assert data["learned"]["keys"]["concept"] == "id" and data["learned"]["keys"]["Document"] == "doc_id"
    assert data["bodies"]["default"] == ["body"]
    assert data["learned"]["raw_files"] == sorted(raw)
    assert data["learned"]["folded_keys"] == []
    assert set(data["files"]) == set(files) - {".vinc/manifest.json"}
    decoded = VaultCodec().decode(files)
    assert decoded.raw == raw
    assert manifest.learned.rel_types == ["about", "relates_to", "wrote"]


def test_legacy_export_is_golden_and_reads_back_as_the_graph_it_was_built_from():
    files = load(CORPUS / "legacy")
    decoded = VaultCodec().decode(files)
    assert decoded.report["legacy"] is True and decoded.report["skipped"] == []
    nodes = [{**{k: n.get(k) if n.get(k) is not None else "" for k in NODE_FRONT},
              "type": n["type"], "props": n["props"]} for n in GRAPH["nodes"]]
    edges = [{k: e.get(k) or "" for k in ("from", "to", "type", "evidence")} for e in GRAPH["edges"]]
    docs = [{**{k: d.get(k) if d.get(k) is not None else "" for k in DOC_FRONT}, "text": d["text"]}
            for d in GRAPH["docs"]]
    assert decoded.graph.canonical() == VaultGraph(nodes, edges, docs).canonical()
    assert round_trip(decoded.graph).canonical() == decoded.graph.canonical()


def test_hand_edited_vault_decodes_and_round_trips_with_raw_files():
    files = load(FIXTURES / "markdown_notes")
    decoded = VaultCodec().decode(files)
    assert decoded.report["skipped"] == []
    assert ".settings/app.json" in decoded.raw
    titles = {n["id"] for n in decoded.graph.nodes}
    assert "note:People/Maya Chen" in titles
    again = round_trip(decoded.graph, decoded.manifest, decoded.raw)
    assert again.canonical() == decoded.graph.canonical()


def test_decisis_vault_decodes_and_re_encodes_to_the_same_note_bytes():
    files = load(CORPUS / "decisis")
    decoded = VaultCodec().decode(files)
    assert (len(decoded.graph.nodes), len(decoded.graph.edges)) == (8, 6)
    assert decoded.report["dangling"] == [] and len(decoded.report["views"]) == 5
    payments = next(n for n in decoded.graph.nodes if n["id"] == "concept:payments")
    assert payments["decisis_note"] == "# Payments" and payments["type"] == "Concept"
    encoded, _ = VaultCodec().encode(decoded.graph.nodes, decoded.graph.edges, decoded.graph.docs,
                                     decoded.manifest)
    notes = {p: b for p, b in files.items() if p.endswith(".md") and p not in decoded.report["views"]}
    assert {p: encoded[p] for p in notes} == notes
    assert round_trip(decoded.graph, decoded.manifest).canonical() == decoded.graph.canonical()


def test_a_note_with_unsupported_yaml_is_reported_and_skipped():
    files, _ = VaultCodec().encode(GRAPH["nodes"], GRAPH["edges"], GRAPH["docs"])
    files["concept/broken.md"] = b"---\nid: &a x\n---\n"
    decoded = VaultCodec().decode(files)
    assert [s["path"] for s in decoded.report["skipped"]] == ["concept/broken.md"]


def test_codec_rejects_fields_it_would_misread():
    with pytest.raises(VaultError):
        VaultCodec().encode([], [], [{"doc_id": "doc:x", "mirror": 1}])
    with pytest.raises(VaultError):
        VaultCodec().encode([{"id": "concept:a", "type": "concept", "about": 1}],
                            [{"from": "concept:a", "to": "concept:a", "type": "about"}], [])


_ALPHABET = ["a", "Z", " ", ":", "#", "-", "[", "]", "|", "/", "\n", "\t", "'", '"', "\\", "지", "é", "1",
             ".", "{", "}", ",", "&", "*", "!", "%", "@", "`", "~", "?", ">", "\r", "\u2028", "\x85", "\ufeff", "\x00"]
_SPECIAL = ["", " ", "true", "null", "123", "1.5", "-", "---", "## body", "[[x]]", "a: b", "x #y", "~",
            "0x10", "1e3", ".inf", "  lead", "trail  ", "\n", "NaN"]


def _text(rnd: random.Random) -> str:
    if rnd.random() < 0.3:
        return rnd.choice(_SPECIAL)
    size = rnd.choice([1, 3, 8, 40, 120])
    return "".join(rnd.choice(_ALPHABET) for _ in range(size))


def _value(rnd: random.Random, depth: int = 0):
    pick = rnd.random()
    if depth < 3 and pick < 0.12:
        return [_value(rnd, depth + 1) for _ in range(rnd.randint(0, 3))]
    if depth < 3 and pick < 0.24:
        return {_key(rnd): _value(rnd, depth + 1) for _ in range(rnd.randint(0, 3))}
    return rnd.choice([None, True, False, rnd.randint(-10 ** 12, 10 ** 12), rnd.uniform(-1e6, 1e6),
                       rnd.choice([0.0, 1e-7, 1e20, -2.5]), _text(rnd), _text(rnd)])


def _key(rnd: random.Random) -> str:
    return rnd.choice(["name", "body", "id", "type", "labels", "target", "text", "tags", "k:x", "a b", "", "#"]
                      + [_text(rnd) or "k"])


def _random_graph(rnd: random.Random) -> VaultGraph:
    kinds = ["concept", "Concept", "decision", "document", "a/b", "con", "지식"]
    nodes = []
    for i in range(rnd.randint(1, 8)):
        node = {"id": f"{rnd.choice(kinds)}:{_text(rnd) or 'x'}{i}", "type": rnd.choice(kinds),
                "props": {_key(rnd): _value(rnd) for _ in range(rnd.randint(0, 4))}}
        for name in ("title", "valid_from", "valid_until", "summary", "body"):
            if rnd.random() < 0.5:
                node[name] = _text(rnd)
        nodes.append(node)
    docs = []
    for i in range(rnd.randint(0, 3)):
        doc_id = f"doc:{_text(rnd) or 'd'}{i}"
        docs.append({"doc_id": doc_id, "title": _text(rnd), "text": _text(rnd), "superseded_by": _text(rnd)})
        if rnd.random() < 0.6:
            nodes.append({"id": MIRROR_PREFIX + doc_id, "type": "concept", "tags": [_text(rnd)],
                          "props": {_key(rnd): _value(rnd)}})
    ids = [n["id"] for n in nodes]
    edges = []
    for _ in range(rnd.randint(0, 10)):
        edge = {"from": rnd.choice(ids), "to": rnd.choice(ids), "type": rnd.choice(["about", "relates_to", "x y"]),
                "evidence": _text(rnd)}
        for name in ("valid_from", "valid_to", "superseded_by", "confidence"):
            if rnd.random() < 0.4:
                edge[name] = _value(rnd)
        edges.append(edge)
    return VaultGraph(nodes, edges, docs)


@pytest.mark.parametrize("seed", range(300))
def test_random_graphs_round_trip(seed):
    graph = _random_graph(random.Random(seed))
    for node in graph.nodes:
        node["props"].pop("target", None)
    assert round_trip(graph).canonical() == graph.canonical()


@pytest.mark.parametrize("seed", range(300))
def test_random_yaml_values_round_trip(seed):
    rnd = random.Random(10_000 + seed)
    entries = {_key(rnd) or "k": _value(rnd) for _ in range(rnd.randint(1, 6))}
    text = emit_yaml_entries(list(entries.items()))
    assert parse_yaml_value(text) == json.loads(json.dumps(entries, sort_keys=True))
