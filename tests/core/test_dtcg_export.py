from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from api import cli, dtcg, dtcg_export, fragment, remote_client, routes
from api.cli_parser import _UsageError
from api.cli_tools import tool_request
from api.server import VincApp
from store.backend import open_store
from store.config import app_store_config
from vinc_mcp import rest_routes, toolcall, tools
from vinc_mcp.bridge import Bridge

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "mcp"))
from test_rest_v1 import Server as RestServer  # noqa: E402

SPROUT = ROOT / "tests" / "fixtures" / "dtcg" / "sprout"
NAMES = ("resolver.json", "base.tokens.json", "light.tokens.json", "dark.tokens.json")
TOPIC = "sprout/design/tokens"
OWNER = "user:u1"
OTHER = "user:other-owner"
TEAM = "0198c0de-1111-7222-8333-444455556666"


def originals() -> list[dict]:
    return [{"name": n, "text": (SPROUT / n).read_text(encoding="utf-8")} for n in NAMES]


def fragment_of(files: list[dict], topic: str = TOPIC, prefix: str | None = None) -> dict:
    out = dtcg.to_fragment(dtcg.parse(files), topic, prefix)
    out.pop("warnings")
    return out


def _open(path: Path):
    s = open_store(app_store_config(str(path)))
    s.migrate(dim=768)
    return s


def write_set(store, files=None, *, owner=OWNER, topic=TOPIC, prefix=None) -> dict:
    return fragment.merge_fragment(
        {"owner": owner, **fragment_of(files or originals(), topic, prefix), "create_only": True}, store=store)


@pytest.fixture(params=[False, True], ids=["plain", "namespaced"])
def store(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "on" if request.param else "off")
    s = _open(tmp_path / "db")
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def seeded(store):
    written = write_set(store)
    assert written["merged"] == {"nodes": {"created": 22, "matched": 0}, "edges": {"created": 8}}
    return store


class _StoreBridge(Bridge):
    def __init__(self, store, owner=OWNER):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=owner)
        self.app = VincApp(store=store)
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, dict(params or {})))
        _code, obj = routes.dispatch(self.app, method, path, dict(params or {}))
        return obj


def assert_equal_files(exported: list[dict], originals_: list[dict] | None = None) -> None:
    originals_ = originals_ or originals()
    assert [f["name"] for f in exported] == [f["name"] for f in originals_]
    for got, want in zip(exported, originals_):
        assert dtcg.same(json.loads(got["text"]), json.loads(want["text"])), want["name"]


def test_import_shaped_write_then_export_gives_four_files_equal_to_the_originals(seeded):
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["executed"] is True and out["kind"] == "tokens_export"
    assert out["topic"] == TOPIC and out["set"] == f"concept:{dtcg.default_prefix(TOPIC)}"
    assert out["tokens"] == 21 and out["missing"] == [] and out["stale"] == [] and out["warnings"] == []
    assert_equal_files(out["files"])
    assert [s["name"] for s in out["sources"]] == list(NAMES)
    assert out["sources"][1]["sha256"] == dtcg.sha256(originals()[1]["text"])
    base = json.loads(out["files"][1]["text"])
    assert list(base["space"]["1"]["$value"]) == ["value", "unit"]
    assert list(base["color"]["leaf"]) == ["600", "300", "200"]


def test_the_store_holds_one_concept_per_token_with_both_contexts_and_one_edge_per_target(seeded):
    nodes = seeded.run("MATCH (c:Concept) WHERE c.domain = $d RETURN c.concept_id AS id", {"d": TOPIC})
    assert len(nodes) == 22
    edges = seeded.run("MATCH (a:Concept)-[r:DERIVES_FROM]->(b:Concept) RETURN a.concept_id AS a, b.concept_id AS b, "
                       "r.evidence AS ev", {})
    assert len(edges) == 8 and len({(e["a"], e["b"]) for e in edges}) == 8
    from api import query
    rows = query.topic_nodes(TOPIC, kind="concept", exact=True, owner=OWNER, props=True, store=seeded)["rows"]
    accent = next(r for r in rows if r["title"] == "semantic.accent")["props"]
    assert accent["dtcg"]["contexts"] == {"theme/light": "{color.leaf.600}", "theme/dark": "{color.leaf.300}"}
    assert accent["code_ref"] == "light.tokens.json#semantic.accent"
    root = next(r for r in rows if r["props"]["dtcg"].get("role") == "set")["props"]["dtcg"]
    assert [f["sha256"] for f in root["files"]] == [dtcg.sha256(f["text"]) for f in originals()[1:]]


def test_a_resolver_with_set_references_and_defs_round_trips_through_the_store(store):
    files = originals()
    resolver = {
        "version": "2025.10", "name": "Sprout", "$schema": "https://example.com/resolver.json",
        "$defs": {"unused": {"b": 1, "a": 2}},
        "sets": {"base": {"sources": [{"$ref": "base.tokens.json"}]},
                 "light-colors": {"description": "light", "sources": [{"$ref": "light.tokens.json"}]},
                 "dark-colors": {"sources": [{"$ref": "dark.tokens.json"}]}},
        "modifiers": {"theme": {"description": "t", "$extensions": {"z": 1, "a": 2},
                                "contexts": {"light": [{"$ref": "#/sets/light-colors"}],
                                             "dark": [{"$ref": "#/sets/dark-colors"}]}, "default": "light"}},
        "resolutionOrder": [{"$ref": "#/sets/base"}, {"$ref": "#/modifiers/theme"}],
    }
    files[0] = {"name": "resolver.json", "text": json.dumps(resolver, indent=2)}
    written = write_set(store, files)
    assert written["merged"]["nodes"]["created"] == 22
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=store)
    assert out["executed"] is True and out["tokens"] == 21
    assert_equal_files(out["files"], files)
    assert list(json.loads(out["files"][0]["text"])["$defs"]["unused"]) == ["b", "a"]


def test_export_reads_only_the_exact_topic_and_only_the_owners_nodes(seeded):
    fragment.merge_fragment({"owner": OWNER, "nodes": [
        {"id": "concept:sprout-note", "type": "concept", "title": "Note", "domain": TOPIC, "props": {"k": 1}},
        {"id": "concept:sub-token", "type": "concept", "title": "Sub", "domain": TOPIC + "/sub",
         "props": {"dtcg": {"path": "x.y", "type": "color", "value": "#fff", "files": []}}},
    ], "edges": []}, store=seeded)
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["executed"] is True and out["tokens"] == 21 and out["stale"] == []
    assert_equal_files(out["files"])
    assert dtcg_export.export_topic(TOPIC + "/", owner=OWNER, store=seeded)["topic"] == TOPIC
    foreign = dtcg_export.export_topic(TOPIC, owner=OTHER, store=seeded)
    assert foreign["executed"] is False and foreign["error"] == dtcg.NO_SET


def test_a_topic_without_a_token_set_or_with_two_is_named_in_the_error(seeded):
    empty = dtcg_export.export_topic("sprout/other", owner=OWNER, store=seeded)
    assert empty["executed"] is False and empty["error"] == "no_token_set" and empty["kind"] == "tokens_export"
    write_set(seeded, prefix="second")
    two = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert two["executed"] is False and two["error"] == "ambiguous_token_set"
    assert "concept:second" in two["note"] and "concept:sprout-design-tokens" in two["note"]


def test_a_token_node_that_left_the_topic_is_reported_missing_and_left_out_of_its_files(seeded):
    seeded.run("MATCH (c:Concept) WHERE c.title = 'semantic.accent' SET c.domain = 'sprout/elsewhere'", {})
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["executed"] is True and out["tokens"] == 20
    assert {(m["path"], m["file"]) for m in out["missing"]} == {
        ("semantic.accent", "light.tokens.json"), ("semantic.accent", "dark.tokens.json")}
    assert any("semantic.accent has no stored value for light.tokens.json" in w for w in out["warnings"])
    assert "accent" not in json.loads(out["files"][2]["text"])["semantic"]


def test_a_page_boundary_does_not_lose_tokens(seeded, monkeypatch):
    monkeypatch.setattr(dtcg_export, "PAGE", 5)
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["tokens"] == 21
    assert_equal_files(out["files"])


def test_too_many_nodes_is_refused_not_truncated(seeded, monkeypatch):
    monkeypatch.setattr(dtcg_export, "PAGE", 5)
    monkeypatch.setattr(dtcg_export, "MAX_NODES", 10)
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["executed"] is False and out["error"] == "too_many_tokens"


def test_a_malformed_stored_set_is_an_error_not_a_partial_file(seeded):
    rows = seeded.run("MATCH (c:Concept) WHERE c.title STARTS WITH 'DTCG token set' RETURN c.concept_id AS id, c.props AS p", {})
    props = json.loads(rows[0]["p"])
    del props["dtcg"]["files"][0]["skeleton"]
    seeded.run("MATCH (c:Concept) WHERE c.title STARTS WITH 'DTCG token set' SET c.props = $p",
               {"p": json.dumps(props)})
    out = dtcg_export.export_topic(TOPIC, owner=OWNER, store=seeded)
    assert out["executed"] is False and out["error"] == "inconsistent_token_set" and "malformed" in out["note"]


def test_the_sidecar_route_exports_and_validates_the_topic(seeded):
    app = VincApp(store=seeded)
    code, out = routes.dispatch(app, "GET", "/tokens/export", {"topic": TOPIC, "owner": OWNER})
    assert code == 200 and out["tokens"] == 21
    assert_equal_files(out["files"])
    for params in ({"owner": OWNER}, {"topic": "  ", "owner": OWNER}):
        code, out = routes.dispatch(app, "GET", "/tokens/export", params)
        assert code == 400 and out["error"].startswith("invalid_topic")
    code, out = routes.dispatch(app, "GET", "/tokens/export", {"topic": "sprout/none", "owner": OWNER})
    assert code == 200 and out["error"] == "no_token_set"


def test_the_mcp_tool_is_a_read_tool_that_returns_the_files(seeded):
    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_tokens_export")
    assert spec["annotations"]["readOnlyHint"] is True and spec["inputSchema"]["required"] == ["topic"]
    assert tools.tool_tier("vinc_tokens_export") == "viewer"
    assert len(spec["summary"]) <= 300
    bridge = _StoreBridge(seeded)
    out = toolcall.call("vinc_tokens_export", {"topic": TOPIC}, bridge)
    assert out["executed"] is True and bridge.calls[-1][:2] == ("GET", "/tokens/export")
    assert_equal_files(out["files"])


def test_rest_v1_exports_with_a_get_and_maps_failures(seeded):
    route = next(r for r in rest_routes.READ_ROUTES if r.tool == "vinc_tokens_export")
    assert (route.method, route.path, route.query) == ("GET", "/v1/topics/tokens", ("topic",))
    srv = RestServer(role="viewer", scope="read")
    bridge = _StoreBridge(seeded)
    srv.bridge.request = bridge.request
    try:
        status, _, body = srv.request("GET", "/v1/topics/tokens?topic=sprout%2Fdesign%2Ftokens")
        assert status == 200 and body["tokens"] == 21
        assert_equal_files(body["files"])
        status, _, body = srv.request("GET", "/v1/topics/tokens?topic=sprout%2Fnone")
        assert status == 404 and body["error"]["code"] == "not_found"
        status, _, body = srv.request("GET", "/v1/topics/tokens")
        assert status == 400 and body["error"]["code"] == "invalid_argument"
        write_set(seeded, prefix="second")
        status, _, body = srv.request("GET", "/v1/topics/tokens?topic=sprout%2Fdesign%2Ftokens")
        assert status == 409 and body["error"]["code"] == "conflict"
        assert body["error"]["details"]["error"] == "ambiguous_token_set"
    finally:
        srv.close()


def test_cli_parses_export_and_needs_a_folder_to_write_or_check():
    parser = cli.build_parser()
    args = parser.parse_args(["topic", "export", "--dtcg", "--topic", TOPIC, "--out", "x", "--owner", OWNER])
    assert tool_request(args) == ("vinc_tokens_export", {"owner": OWNER, "topic": TOPIC}, None)
    check = parser.parse_args(["topic", "export", "--dtcg", "--topic", TOPIC, "--check", "x"])
    assert tool_request(check) == ("vinc_tokens_export", {"topic": TOPIC}, None)
    bare = parser.parse_args(["topic", "export", "--dtcg", "--topic", TOPIC])
    with pytest.raises(ValueError, match="--out DIR .* --check DIR"):
        tool_request(bare)
    with pytest.raises(_UsageError, match="--dtcg"):
        parser.parse_args(["topic", "export", "--topic", TOPIC, "--out", "x"])
    with pytest.raises(_UsageError, match="--topic"):
        parser.parse_args(["topic", "export", "--dtcg", "--out", "x"])


@pytest.fixture
def local_cli(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", "off")
    db_dir = tmp_path / "cli_db"
    s = _open(db_dir)
    write_set(s)
    s.close()
    monkeypatch.setenv("MEMORY_DATA_DIR", str(db_dir))
    monkeypatch.setenv("VINC_TARGET", "local")
    monkeypatch.setattr("api.cli_tools.attached_bridge", lambda _args: None)


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_cli_export_writes_the_files_and_check_passes_on_that_folder(local_cli, tmp_path):
    folder = tmp_path / "tokens"
    code, out, _ = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--out", str(folder),
                           "--owner", OWNER)
    assert code == 0
    result = json.loads(out)
    assert result["kind"] == "tokens_export" and result["tokens"] == 21 and "files" not in result
    assert sorted(Path(p).name for p in result["written"]) == sorted(NAMES)
    assert_equal_files([{"name": n, "text": (folder / n).read_text(encoding="utf-8")} for n in NAMES])
    code, out, _ = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check", str(folder),
                           "--owner", OWNER)
    checked = json.loads(out)
    assert code == 0 and checked["kind"] == "tokens_check" and checked["in_sync"] is True and checked["drift"] == []
    assert all(f["in_sync"] for f in checked["files"])
    assert [f["matches_import"] for f in checked["files"]] == [False] * 4


def test_cli_check_against_the_original_files_is_in_sync_and_matches_the_import_hashes(local_cli):
    code, out, _ = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check", str(SPROUT),
                           "--owner", OWNER)
    checked = json.loads(out)
    assert code == 0 and checked["in_sync"] is True
    assert [f["matches_import"] for f in checked["files"]] == [True] * 4


def test_cli_check_exits_one_and_names_the_token_that_drifted(local_cli, tmp_path):
    folder = tmp_path / "edited"
    folder.mkdir()
    for name in NAMES:
        (folder / name).write_text((SPROUT / name).read_text(encoding="utf-8"), encoding="utf-8")
    light = json.loads((folder / "light.tokens.json").read_text(encoding="utf-8"))
    light["semantic"]["moisture-low"]["$value"] = "{color.alert.800}"
    (folder / "light.tokens.json").write_text(json.dumps(light, indent=2), encoding="utf-8")
    code, out, err = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check", str(folder),
                             "--owner", OWNER)
    assert code == 1 and out == ""
    result = json.loads(err)
    assert result["in_sync"] is False
    assert result["drift"] == [{"file": "light.tokens.json", "path": "semantic.moisture-low", "token": True,
                                "kind": "changed", "detail": "differs in $value"}]
    assert [f["name"] for f in result["files"] if not f["in_sync"]] == ["light.tokens.json"]
    code, out, err = run_cli("--format", "human", "topic", "export", "--dtcg", "--topic", TOPIC, "--check",
                             str(folder), "--owner", OWNER)
    assert code == 1 and out == ""
    assert "1 difference(s) from the graph" in err
    assert "light.tokens.json\tchanged\tsemantic.moisture-low\tdiffers in $value" in err
    assert "changed since import: light.tokens.json" in err


def test_cli_check_names_a_missing_file_and_an_extra_token(local_cli, tmp_path):
    folder = tmp_path / "partial"
    folder.mkdir()
    for name in ("resolver.json", "base.tokens.json", "light.tokens.json"):
        (folder / name).write_text((SPROUT / name).read_text(encoding="utf-8"), encoding="utf-8")
    base = json.loads((folder / "base.tokens.json").read_text(encoding="utf-8"))
    base["space"]["8"] = {"$value": {"value": 32, "unit": "px"}}
    (folder / "base.tokens.json").write_text(json.dumps(base), encoding="utf-8")
    code, _, err = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--check", str(folder),
                           "--owner", OWNER)
    drift = {(d["file"], d["path"], d["kind"]) for d in json.loads(err)["drift"]}
    assert code == 1 and drift == {("dark.tokens.json", "", "file_missing"),
                                   ("base.tokens.json", "space.8", "missing_in_graph")}


def test_cli_out_and_check_together_write_after_checking(local_cli, tmp_path):
    folder = tmp_path / "both"
    code, out, err = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--out", str(folder),
                             "--check", str(folder), "--owner", OWNER)
    result = json.loads(err)
    assert code == 1 and result["kind"] == "tokens_check" and len(result["written"]) == 4
    assert {d["kind"] for d in result["drift"]} == {"file_missing"}
    assert (folder / "light.tokens.json").exists()


def test_cli_a_topic_with_no_set_fails_with_the_reason(local_cli, tmp_path):
    code, out, err = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", "sprout/none", "--out",
                             str(tmp_path / "o"), "--owner", OWNER)
    assert code == 1 and out == ""
    assert json.loads(err)["error"].startswith("no_token_set: no DTCG token set was found")
    assert not (tmp_path / "o").exists()
    code, _, err = run_cli("--format", "human", "topic", "export", "--dtcg", "--topic", "sprout/none", "--out",
                           str(tmp_path / "o"), "--owner", OWNER)
    assert code == 1 and "no_token_set: no DTCG token set was found" in err


def test_cli_without_out_or_check_is_a_usage_error(local_cli):
    code, _, err = run_cli("--format", "json", "topic", "export", "--dtcg", "--topic", TOPIC, "--owner", OWNER)
    assert code == 2 and "--out DIR" in err


def test_cli_refuses_an_export_that_names_a_path_outside_the_folder(tmp_path):
    from api import cli_tokens

    class Args:
        out = str(tmp_path / "o")
        check = None

    bad = {"executed": True, "files": [{"name": "../escape.json", "text": "{}"}], "sources": []}
    done = cli_tokens.finish(bad, Args)
    assert done["executed"] is False and done["error"] == "invalid_export_path"
    assert not (tmp_path / "escape.json").exists()


def test_cli_account_target_checks_through_the_v1_route(tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_API_URL", "https://api.test")
    monkeypatch.delenv("VINC_TARGET", raising=False)
    exported = dtcg.from_nodes([{**n, "props": json.loads(json.dumps(n["props"], sort_keys=True))}
                                for n in fragment_of(originals())["nodes"]])
    body = json.dumps({"kind": "tokens_export", "executed": True, "topic": TOPIC, **exported}).encode("utf-8")
    seen = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return body

    def fake_urlopen(request, **_kw):
        seen.append(request)
        return _Resp()

    monkeypatch.setattr(remote_client, "urlopen", fake_urlopen)
    code, out, err = run_cli("--target", "account", "--space", TEAM, "--format", "json", "topic", "export",
                             "--dtcg", "--topic", TOPIC, "--check", str(SPROUT))
    assert code == 0, err
    assert json.loads(out)["in_sync"] is True
    url = urlsplit(seen[0].full_url)
    assert url.path == "/v1/topics/tokens"
    assert parse_qs(url.query) == {"topic": [TOPIC], "space": [TEAM]}
