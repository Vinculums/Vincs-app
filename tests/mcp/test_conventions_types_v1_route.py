from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

from api import remote_client
from vinc_mcp import rest_routes

from test_rest_v1 import Server


def test_conventions_route_carries_types_and_as_of():
    route = next(r for r in rest_routes.ROUTES if r.tool == "vinc_conventions")
    assert {"types", "as_of"} <= set(route.query)


def test_remote_client_selects_conventions_route_with_types_and_as_of(monkeypatch):
    captured = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self):
            return b'{"executed":true}'

    monkeypatch.setattr(remote_client, "urlopen", lambda request, **_kw: captured.append(request) or Response())
    remote_client.call("vinc_conventions", {"types": "list", "as_of": "2026-06-01", "owner": "evil"},
                       key="test-only-key", base_url="http://127.0.0.1:9999")
    url = urlsplit(captured[0].full_url)
    assert url.path == "/v1/conventions"
    assert parse_qs(url.query) == {"types": ["list"], "as_of": ["2026-06-01"]}
    assert captured[0].get_method() == "GET"


def test_hub_rest_and_mcp_reach_types_export():
    srv = Server()
    try:
        status, _h, rest = srv.request("GET", "/v1/conventions?types=shacl&as_of=2026-06-01")
        assert status == 200, rest
        method, path, params, _ = srv.bridge.calls[-1]
        assert (method, path) == ("GET", "/types/export")
        assert params["format"] == "shacl" and params["as_of"] == "2026-06-01"
        assert params["owner"] == "user:u1"
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "vinc_conventions", "arguments": {"types": "list", "as_of": "2026-06-01"}}}
        status, _h, mcp = srv.request("POST", "/mcp", body=rpc)
        assert status == 200 and not mcp["result"].get("isError"), mcp
        method, path, params, _ = srv.bridge.calls[-1]
        assert (method, path) == ("GET", "/types/export")
        assert params["format"] == "json" and params["as_of"] == "2026-06-01"
        assert json.loads(mcp["result"]["content"][0]["text"])["executed"] is True
    finally:
        srv.close()
