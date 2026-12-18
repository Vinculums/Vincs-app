from __future__ import annotations

import argparse
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from api import cli_tools, remote_client
from vinc_mcp import rest_api, rest_routes, tools

from test_rest_v1 import TEAM, Server


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        return b'{"executed":true}'


def _capture(monkeypatch):
    captured = []
    monkeypatch.setattr(remote_client, "urlopen", lambda request, **_kw: captured.append(request) or _Response())
    return captured


def _args(**kw):
    base = dict(cmd="diagnose", what="reason", start=False, kind=None, node=None,
                max_nodes=None, max_seconds=None, owner=None)
    return argparse.Namespace(**{**base, **kw})


def test_route_table_reads_report_and_starts_admin_only():
    diagnose = next(r for r in rest_routes.ROUTES if r.tool == "vinc_diagnose")
    assert "kind" in diagnose.query
    assert "type_reasoning" in tools._BY_NAME["vinc_diagnose"]["inputSchema"]["properties"]["kind"]["enum"]
    start = next(r for r in rest_routes.ROUTES if r.tool == "vinc_type_reason_start")
    assert (start.method, start.path) == ("POST", "/v1/types/reason")
    assert start in rest_routes.WRITE_ROUTES
    assert rest_api._tier("vinc_type_reason_start") == "admin"


def test_start_is_not_on_the_mcp_tool_list():
    assert "vinc_type_reason_start" not in {t["name"] for t in tools.specs(hub=True)}
    assert len(json.dumps(tools.specs(hub=True), ensure_ascii=False).encode()) <= 90_040


def test_cli_diagnose_reason_maps_to_report_not_components():
    name, data, _ = cli_tools.tool_request(_args())
    assert (name, data.get("kind")) == ("vinc_diagnose", "type_reasoning")
    name, data, _ = cli_tools.tool_request(_args(start=True, max_nodes=10))
    assert name == "vinc_type_reason_start" and data.get("max_nodes") == 10


def test_remote_client_selects_report_route(monkeypatch):
    captured = _capture(monkeypatch)
    remote_client.call("vinc_diagnose", {"kind": "type_reasoning", "owner": "evil"}, space=TEAM,
                       key="test-only-key", base_url="http://127.0.0.1:9999")
    url = urlsplit(captured[0].full_url)
    assert (captured[0].get_method(), url.path) == ("GET", "/v1/diagnose")
    assert parse_qs(url.query) == {"kind": ["type_reasoning"], "space": [TEAM]}


def test_remote_client_selects_start_route(monkeypatch):
    captured = _capture(monkeypatch)
    remote_client.call("vinc_type_reason_start", {"max_nodes": 10, "owner": "evil"}, space=TEAM,
                       key="test-only-key", base_url="http://127.0.0.1:9999")
    url = urlsplit(captured[0].full_url)
    assert (captured[0].get_method(), url.path) == ("POST", "/v1/types/reason")
    assert json.loads(captured[0].data) == {"max_nodes": 10}


def test_hub_reads_report_for_a_team_space():
    srv = Server(role="viewer")
    try:
        status, _h, body = srv.request("GET", f"/v1/diagnose?kind=type_reasoning&space={TEAM}")
        assert status == 200, body
        method, path, params, _ = srv.bridge.calls[-1]
        assert (method, path) == ("GET", "/diagnose")
        assert params["kind"] == "type_reasoning" and params["owner"] == "team:" + TEAM
    finally:
        srv.close()


@pytest.mark.parametrize("role", ["viewer", "editor"])
def test_hub_refuses_start_below_admin(role):
    srv = Server(role=role)
    try:
        before = len(srv.bridge.calls)
        status, _h, body = srv.request("POST", f"/v1/types/reason?space={TEAM}", body={})
        assert status == 403 and body["error"]["code"] == "role_forbidden", body
        assert len(srv.bridge.calls) == before
    finally:
        srv.close()


def test_hub_admin_starts_a_run():
    srv = Server(role="admin")
    try:
        status, _h, body = srv.request("POST", f"/v1/types/reason?space={TEAM}", body={"max_seconds": 30})
        assert status == 202, body
        method, path, _params, sent = srv.bridge.calls[-1]
        assert (method, path) == ("POST", "/types/reason")
        assert sent == {"owner": "team:" + TEAM, "max_seconds": 30}
    finally:
        srv.close()
