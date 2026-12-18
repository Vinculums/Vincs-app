from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from api import cli_account, cli_parser, neighbors, remote_client, routes
from api.server import VincApp
from store.config import load_config
from vinc_mcp import community_tools, openapi_v1, rest_routes, tool_reference, toolcall, tools

from test_rest_v1 import Server


MCP_ONLY_READ_PARAMS: dict[tuple[str, str], str] = {
    ("vinc_recall", "debug"): "local-only query plan diagnostic stripped on hub",
    ("vinc_domains", "debug"): "local-only query plan diagnostic stripped on hub",
}


def test_every_mcp_read_parameter_has_a_v1_counterpart_or_reason():
    v1_params_by_tool: dict[str, set[str]] = {}
    for route in rest_routes.READ_ROUTES:
        bucket = v1_params_by_tool.setdefault(route.tool, set())
        bucket.update(route.query)
        bucket.update(route.body)
        bucket.update(arg for _, arg in route.path_args)

    missing: list[tuple[str, str]] = []
    seen_mcp: set[tuple[str, str]] = set()
    for tool in tools.TOOLS:
        name = tool["name"]
        if tools.tool_tier(name) != "viewer" or name in community_tools.READ_TOOLS:
            continue
        props = set((tool.get("inputSchema") or {}).get("properties") or ())
        v1_params = v1_params_by_tool.get(name, set())
        for param in sorted(props - {"owner", "space"}):
            seen_mcp.add((name, param))
            if param not in v1_params:
                reason = MCP_ONLY_READ_PARAMS.get((name, param))
                if not isinstance(reason, str) or not reason.strip():
                    missing.append((name, param))

    assert not missing, f"MCP read parameters missing from REST v1 without MCP-only reason: {missing}"
    stale = [key for key in MCP_ONLY_READ_PARAMS
             if key not in seen_mcp or key[1] in v1_params_by_tool.get(key[0], set())]
    assert not stale, f"Stale entries in MCP_ONLY_READ_PARAMS: {stale}"


def test_openapi_and_tool_reference_advertise_type_filters_and_space_edges():
    doc = openapi_v1.document()
    paths = doc["paths"]
    for path in ("/v1/search", "/v1/brief"):
        props = paths[path]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
        assert {"entity_type", "rel_type", "infer", "include_inferred", "raw"} <= set(props)
    graph_post = paths["/v1/graph"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert {"seed_id", "entity_type", "rel_type", "infer", "include_inferred"} <= set(graph_post)
    graph_get = {p["name"] for p in paths["/v1/nodes/{id}/graph"]["get"]["parameters"]}
    assert {"entity_type", "rel_type", "infer", "include_inferred"} <= graph_get
    neighbors_get = {p["name"] for p in paths["/v1/nodes/{id}/neighbors"]["get"]["parameters"]}
    assert {"entity_type", "rel_type", "infer", "include_inferred", "raw"} <= neighbors_get
    node_get = {p["name"] for p in paths["/v1/nodes/{id}"]["get"]["parameters"]}
    assert "raw" in node_get
    path_get = {p["name"] for p in paths["/v1/path"]["get"]["parameters"]}
    assert {"entity_type", "rel_type", "infer", "include_inferred"} <= path_get
    edges_get = {p["name"] for p in paths["/v1/edges"]["get"]["parameters"]}
    assert {"rel_type", "entity_type", "infer", "include_inferred", "limit", "offset"} <= edges_get
    node_edges_get = {p["name"] for p in paths["/v1/nodes/{id}/edges"]["get"]["parameters"]}
    assert {"rel_type", "entity_type", "infer", "include_inferred", "offset"} <= node_edges_get
    edges_post = paths["/v1/edges/query"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]
    assert {"nodes", "rel_type", "entity_type", "infer", "include_inferred", "offset"} <= set(edges_post)

    ref = json.loads(tool_reference.FILE.read_text(encoding="utf-8"))
    by_tool = {row["name"]: {p["name"] for p in row["params"]} for row in ref["tools"]}
    assert {"rel_type", "entity_type", "infer", "include_inferred", "offset"} <= by_tool["vinc_edges"]


def test_v1_read_routes_forward_type_filters_raw_and_seed_id():
    srv = Server()
    try:
        status, _, _ = srv.request(
            "POST", "/v1/search",
            body={"query": "widgets", "entity_type": "product", "rel_type": "relates_to",
                  "infer": True, "include_inferred": False, "raw": True})
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["entity_type"] == "product"
        assert params["rel_type"] == "relates_to"
        assert params["infer"] == "true"
        assert params["include_inferred"] == "false"

        status, _, _ = srv.request(
            "POST", "/v1/brief",
            body={"query": "widgets", "entity_type": "product", "rel_type": "relates_to",
                  "infer": True, "include_inferred": True, "raw": True})
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["entity_type"] == "product"
        assert params["rel_type"] == "relates_to"
        assert params["infer"] == "true"

        status, _, _ = srv.request("GET", "/v1/nodes/concept%3Aa?raw=true")
        assert status == 200
        assert srv.bridge.calls[-1][2]["node_id"] == "concept:a"

        status, _, _ = srv.request(
            "GET", "/v1/nodes/concept%3Aa/neighbors?entity_type=product&rel_type=relates_to&infer=true&include_inferred=false&raw=true")
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["entity_type"] == "product"
        assert params["rel_type"] == "relates_to"
        assert params["infer"] == "true"
        assert params["include_inferred"] == "false"

        status, _, _ = srv.request(
            "GET", "/v1/nodes/concept%3Aa/graph?entity_type=product&rel_type=relates_to&infer=true&include_inferred=false")
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["seed"] == "concept:a"
        assert params["entity_type"] == "product"
        assert params["rel_type"] == "relates_to"

        status, _, _ = srv.request(
            "POST", "/v1/graph",
            body={"seed_id": "concept:b", "entity_type": "product", "rel_type": "relates_to",
                  "infer": True, "include_inferred": False})
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["seed"] == "concept:b"
        assert params["entity_type"] == "product"

        status, _, _ = srv.request(
            "GET", "/v1/path?a=concept%3Aa&b=concept%3Ab&entity_type=product&rel_type=relates_to&infer=true&include_inferred=false")
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["entity_type"] == "product"
        assert params["rel_type"] == "relates_to"
        assert params["infer"] == "true"
        assert params["include_inferred"] == "false"

        status, _, _ = srv.request(
            "GET", "/v1/edges?rel_type=relates_to&entity_type=product&infer=true&include_inferred=false&limit=10&offset=5")
        assert status == 200
        params = srv.bridge.calls[-1][2]
        assert params["rel_type"] == "relates_to"
        assert params["entity_type"] == "product"
        assert params["limit"] == 10
        assert params["offset"] == 5
        assert params["node"] is None
    finally:
        srv.close()


def test_cli_and_remote_client_pass_type_filters_and_space_edges(monkeypatch):
    captured = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return b'{"executed":true}'

    monkeypatch.setattr(remote_client, "urlopen", lambda req, **_kw: captured.append(req) or Response())
    monkeypatch.setenv("VINC_API_KEY", "vinc_sk_test")
    monkeypatch.setenv("VINC_API_URL", "http://127.0.0.1:9999")

    parser = cli_parser.build_parser()

    args = parser.parse_args(["search", "--query", "widgets", "--entity-type", "product",
                              "--rel-type", "relates_to", "--infer", "--no-inferred"])
    res, code = cli_account.run(args, space="personal")
    assert code is None and res == {"executed": True}
    assert urlsplit(captured[-1].full_url).path == "/v1/search"
    body = json.loads(captured[-1].data.decode("utf-8"))
    assert body["entity_type"] == "product"
    assert body["rel_type"] == "relates_to"
    assert body["infer"] is True
    assert body["include_inferred"] is False

    args = parser.parse_args(["call", "vinc_search", "--args",
                              json.dumps({"query": "widgets", "entity_type": "product", "raw": True})])
    res, code = cli_account.run(args, space="personal")
    assert code is None and res == {"executed": True}
    body = json.loads(captured[-1].data.decode("utf-8"))
    assert body == {"query": "widgets", "entity_type": "product", "raw": True}

    args = parser.parse_args(["edges", "--rel-type", "relates_to", "--entity-type", "product",
                              "--limit", "5", "--offset", "2"])
    res, code = cli_account.run(args, space="personal")
    assert code is None and res == {"executed": True}
    parsed = urlsplit(captured[-1].full_url)
    assert parsed.path == "/v1/edges"
    assert parse_qs(parsed.query) == {
        "rel_type": ["relates_to"], "entity_type": ["product"], "limit": ["5"], "offset": ["2"],
    }

    args = parser.parse_args(["path", "concept:a", "concept:b", "--entity-type", "product",
                              "--rel-type", "relates_to", "--infer"])
    res, code = cli_account.run(args, space="personal")
    assert code is None and res == {"executed": True}
    parsed = urlsplit(captured[-1].full_url)
    assert parsed.path == "/v1/path"
    assert parse_qs(parsed.query)["entity_type"] == ["product"]
    assert parse_qs(parsed.query)["rel_type"] == ["relates_to"]
    assert parse_qs(parsed.query)["infer"] == ["true"]


class _AppBridge:
    def __init__(self, app, owner: str = "user:u1"):
        self.app = app
        self.owner = owner

    def request(self, method, path, params=None, body=None, **_kw):
        _status, result = routes.dispatch(self.app, method, path, params or body or {})
        return result


def test_space_wide_typed_edges_paged_via_mcp_and_v1(tmp_path):
    cfg = load_config({"data_dir": str(tmp_path / "db")})
    app = VincApp.open(cfg, quiet_boot=True)
    try:
        owner = "user:u1"
        other = "user:other"
        bridge = _AppBridge(app, owner)
        other_bridge = _AppBridge(app, other)
        nodes = [
            {"id": f"entity:p{i}", "kind": "entity", "type": "product" if i % 2 == 0 else "service",
             "title": f"Item {i}"}
            for i in range(6)
        ]
        edges = [
            {"from": f"entity:p{i}", "to": f"entity:p{i + 1}", "type": "relates_to",
             "evidence": f"ev-{i}", "confidence": 0.9}
            for i in range(5)
        ] + [
            {"from": "entity:p0", "to": "entity:p2", "type": "depends_on",
             "evidence": "dep", "confidence": 0.8},
        ]
        got = toolcall.call("vinc_ingest", {"nodes": nodes, "edges": edges}, bridge)
        assert got.get("executed") is True, got
        got_other = toolcall.call(
            "vinc_ingest",
            {"nodes": [{"id": "entity:o1", "kind": "entity", "type": "product", "title": "O1"},
                       {"id": "entity:o2", "kind": "entity", "type": "product", "title": "O2"}],
             "edges": [{"from": "entity:o1", "to": "entity:o2", "type": "relates_to",
                        "evidence": "other", "confidence": 0.7}]},
            other_bridge)
        assert got_other.get("executed") is True, got_other
        pages = []
        offset = 0
        while True:
            page = toolcall.call(
                "vinc_edges",
                {"rel_type": "relates_to", "limit": 2, "offset": offset},
                bridge,
            )
            assert page["executed"] is True
            assert page["rel_type"] == "relates_to"
            assert page["count"] == 5
            assert page["offset"] == offset
            pages.append(page)
            if not page["has_more"]:
                assert page["next_offset"] is None
                assert page["edges_truncated"] is False
                break
            assert page["next_offset"] == offset + len(page["edges"])
            assert page["edges_truncated"] is True
            offset = page["next_offset"]

        assert [len(p["edges"]) for p in pages] == [2, 2, 1]
        collected = [(e["from"], e["to"], e["subtype"]) for p in pages for e in p["edges"]]
        assert collected == [(f"entity:p{i}", f"entity:p{i + 1}", "relates_to") for i in range(5)]

        filtered = toolcall.call(
            "vinc_edges",
            {"rel_type": "relates_to", "entity_type": "product", "limit": 10},
            bridge,
        )
        assert filtered["executed"] is True
        assert filtered["count"] == 5

        srv = Server()
        srv.app.bridge = bridge
        try:
            status, _, v1_page = srv.request("GET", "/v1/edges?rel_type=relates_to&limit=2&offset=2")
            assert status == 200
            assert v1_page["count"] == 5
            assert v1_page["offset"] == 2
            assert v1_page["has_more"] is True
            assert v1_page["next_offset"] == 4
            assert [(e["from"], e["to"]) for e in v1_page["edges"]] == [
                ("entity:p2", "entity:p3"), ("entity:p3", "entity:p4"),
            ]

            status, _, err = srv.request("GET", "/v1/edges")
            assert status == 400 and err["error"]["code"] == "invalid_argument"
        finally:
            srv.close()

        with app._open_reader() as st:
            bad = neighbors.node_edges(owner=owner, store=st)
            assert bad["executed"] is False
    finally:
        app.close()
