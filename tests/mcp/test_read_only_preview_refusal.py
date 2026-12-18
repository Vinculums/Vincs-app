from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from api import remote_client
from vinc_mcp import capability_maps, community_tools, http_server as hs, toolcall, tools

PERSON = "0191f0aa-1111-7abc-8def-0123456789ab"
MCP_ACCEPT = "application/json, text/event-stream"
ACCOUNT = "Mint a full-access key at https://vincs.io/account"
PREVIEW_TOOLS = ("vinc_tokens_import", "vinc_ingest_rows", "vinc_doc_extract",
                 "vinc_doc_extract_preview", "vinc_doc_extract_apply")
OAUTH_HIDDEN = ("vinc_community_pack_share", "vinc_community_pack_withdraw", "vinc_community_share_create",
                "vinc_community_share_version", "vinc_community_share_withdraw")
COMMUNITY = "community:12345678-1234-1234-1234-123456789abc"


def _preview_message(name):
    return (f"this key is read-only: {name} writes to the graph, and its previews and dry runs also need "
            f"a full-access key. {ACCOUNT}")


class _Bridge:
    owner = None

    def __init__(self):
        self.calls = []

    def request(self, method, path, params=None, body=None, **_kw):
        self.calls.append((method, path, params, body))
        if path == "/doc/extract":
            applied = [{"id": "concept:one"}] if body["apply"] else []
            return {"executed": True, "doc_id": body["id"], "apply": body["apply"],
                    "candidates": [{"title": "One"}], "applied": applied, "mentions": []}
        return {"executed": True}


@pytest.fixture
def hub(monkeypatch):
    toolcall.PREVIEW_RATE.clear()
    bridge = _Bridge()
    app = hs.MCPHTTPApp(bridge, static_token="t")

    def resolve(header, space=None, presented_at=None):
        owner = f"user:{PERSON}"
        if header in ("Bearer vinc_sk_read", "Bearer vinc_sk_full"):
            scope = "full" if header.endswith("full") else "read"
            return {"ok": True, "owner": space.lower() if space else owner, "plan": "free",
                    "scope": scope, "source": "apikey", "role": "editor", "member": owner}
        if header == "Bearer oauth":
            return {"ok": True, "owner": space.lower() if space else owner, "plan": "free",
                    "scope": "full", "source": "oauth", "role": "editor", "member": owner}
        return {"ok": False, "owner": None, "plan": None, "scope": None, "source": None}

    monkeypatch.setattr(app, "resolve_auth", resolve)
    server = ThreadingHTTPServer(("127.0.0.1", 0), hs._Handler)
    server.app = app
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", bridge
    finally:
        server.shutdown()
        server.server_close()
        toolcall.PREVIEW_RATE.clear()


def _http(url, method, body, token):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Content-Type": "application/json",
                                                         "Accept": MCP_ACCEPT,
                                                         "Authorization": "Bearer " + token})
    try:
        response = urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        return response.status, json.loads(response.read())


def _mcp(base, method, params, token, path="/mcp"):
    status, reply = _http(base + path, "POST", {"jsonrpc": "2.0", "id": 1, "method": method,
                                                "params": params}, token)
    assert status == 200, reply
    return reply


def _call(base, name, args, token, path="/mcp"):
    return _mcp(base, "tools/call", {"name": name, "arguments": args}, token, path)["result"]


def _listed(base, token, path="/mcp"):
    return {t["name"] for t in _mcp(base, "tools/list", {}, token, path)["result"]["tools"]}


MCP_READ_ONLY_CASES = [
    ("vinc_tokens_import", {"files": [{"name": "resolver.json", "text": "{}"}], "topic": "t", "dry_run": True}),
    ("vinc_ingest_rows", {"format": "csv", "text": "a\n1\n", "map": {}, "dry_run": True}),
    ("vinc_doc_extract", {"doc_id": "doc:a", "apply": False}),
    ("vinc_doc_extract", {"doc_id": "doc:a", "apply": True}),
    ("vinc_doc_extract_preview", {"doc_id": "doc:a"}),
    ("vinc_doc_extract_apply", {"doc_id": "doc:a"}),
]


@pytest.mark.parametrize("name,args", MCP_READ_ONLY_CASES)
def test_mcp_read_only_key_is_refused_with_the_preview_message(hub, name, args):
    base, bridge = hub
    result = _call(base, name, args, "vinc_sk_read")
    assert result["isError"] is True
    assert result["content"][0]["text"] == _preview_message(name)
    assert result["_meta"]["vinc_refusal"]["code"] == "read_only_key"
    assert bridge.calls == []


REST_READ_ONLY_CASES = [
    ("/v1/topics/tokens", {"files": [{"name": "resolver.json", "text": "{}"}], "topic": "t", "dry_run": True}, "vinc_tokens_import"),
    ("/v1/records/rows", {"format": "csv", "text": "a\n1\n", "map": {}, "dry_run": True}, "vinc_ingest_rows"),
    ("/v1/documents/doc%3Aa/extract", {"apply": False}, "vinc_doc_extract_preview"),
    ("/v1/documents/doc%3Aa/extract", {}, "vinc_doc_extract_preview"),
    ("/v1/documents/doc%3Aa/extract", {"apply": True}, "vinc_doc_extract_apply"),
]


@pytest.mark.parametrize("path,body,name", REST_READ_ONLY_CASES)
def test_rest_read_only_key_gets_the_same_message_and_code_as_mcp(hub, path, body, name):
    base, bridge = hub
    status, reply = _http(base + path, "POST", body, "vinc_sk_read")
    assert status == 403
    assert reply["error"]["code"] == "read_only_key"
    assert reply["error"]["message"] == _preview_message(name)
    mcp = _call(base, name, {"doc_id": "doc:a"} if "extract" in name else body, "vinc_sk_read")
    assert mcp["content"][0]["text"] == reply["error"]["message"]
    assert mcp["_meta"]["vinc_refusal"]["code"] == reply["error"]["code"]
    assert bridge.calls == []


def test_other_write_tools_keep_the_short_read_only_message(hub):
    base, bridge = hub
    result = _call(base, "vinc_ingest", {"nodes": [], "edges": []}, "vinc_sk_read")
    assert result["content"][0]["text"] == f"this key is read-only: vinc_ingest writes to the graph. {ACCOUNT}"
    assert "_meta" not in result
    status, reply = _http(base + "/v1/fragments", "POST", {"nodes": [], "edges": []}, "vinc_sk_read")
    assert status == 403 and reply["error"]["code"] == "read_only_key"
    assert reply["error"]["message"] == result["content"][0]["text"]
    assert bridge.calls == []


def test_the_gate_reads_the_tier_and_not_the_arguments():
    for name in PREVIEW_TOOLS:
        assert tools.tool_tier(name) == "editor", name
        for args in ({}, {"dry_run": True}, {"apply": False}):
            got = toolcall.preflight(name, args, base_auth={"ok": True, "owner": "user:u1", "scope": "read",
                                                            "source": "apikey"},
                                     address_space=None, authenticate=lambda _s: {},
                                     valid_space=lambda _s: True)
            assert got.kind == "read_only" and got.message == _preview_message(name), (name, args)


def test_preview_and_apply_annotations_and_capability_maps():
    specs = {t["name"]: t for t in tools.TOOLS}
    assert specs["vinc_doc_extract_preview"]["annotations"]["readOnlyHint"] is True
    assert specs["vinc_doc_extract_apply"]["annotations"]["readOnlyHint"] is False
    assert "vinc_doc_extract" not in specs
    for name in ("vinc_doc_extract", "vinc_doc_extract_preview", "vinc_doc_extract_apply"):
        assert capability_maps.VINC_MAP[name] == ("vinc.write",), name


def test_full_key_preview_writes_nothing_and_apply_writes(hub):
    base, bridge = hub
    preview = _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a", "apply": True}, "vinc_sk_full")
    assert not preview.get("isError")
    assert json.loads(preview["content"][0]["text"])["applied"] == []
    assert [c[3]["apply"] for c in bridge.calls] == [False]
    assert "operation_id" not in bridge.calls[0][3]
    applied = _call(base, "vinc_doc_extract_apply", {"doc_id": "doc:a"}, "vinc_sk_full")
    assert not applied.get("isError")
    assert json.loads(applied["content"][0]["text"])["applied"] == [{"id": "concept:one"}]
    assert [c[3]["apply"] for c in bridge.calls] == [False, True]


def test_full_key_rest_route_maps_apply_to_preview_and_apply(hub):
    base, bridge = hub
    for body, flag in (({"apply": False, "operation_id": "0191f0aa-3333-7abc-8def-0123456789ab"}, False),
                       ({}, False), ({"apply": True}, True)):
        status, reply = _http(base + "/v1/documents/doc%3Aa/extract", "POST", body, "vinc_sk_full")
        assert status == 200, reply
        assert bridge.calls[-1][3]["apply"] is flag
        assert ("operation_id" in bridge.calls[-1][3]) is False
        assert reply["applied"] == ([{"id": "concept:one"}] if flag else [])


def test_old_name_still_runs_and_is_not_listed(hub):
    base, bridge = hub
    assert "vinc_doc_extract" not in _listed(base, "vinc_sk_full")
    assert {"vinc_doc_extract_preview", "vinc_doc_extract_apply"} <= _listed(base, "vinc_sk_full")
    for flag in (False, True):
        result = _call(base, "vinc_doc_extract", {"doc_id": "doc:a", "apply": flag}, "vinc_sk_full")
        assert not result.get("isError")
        assert bridge.calls[-1][3]["apply"] is flag


def test_preview_input_size_is_bounded_before_the_bridge(hub, monkeypatch):
    base, bridge = hub
    monkeypatch.setenv("VINC_DOC_EXTRACT_PREVIEW_MAX_BYTES", "200")
    big = [{"title": "x" * 300}]
    result = _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a", "candidates": big}, "vinc_sk_full")
    assert result["isError"] is True and "200-byte limit" in result["content"][0]["text"]
    many = [{"title": "t"}] * (tools.DOC_EXTRACT_PREVIEW_MAX_CANDIDATES + 1)
    monkeypatch.delenv("VINC_DOC_EXTRACT_PREVIEW_MAX_BYTES")
    result = _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a", "candidates": many}, "vinc_sk_full")
    assert result["isError"] is True and "at most" in result["content"][0]["text"]
    assert bridge.calls == []


def test_preview_is_rate_limited_per_owner(hub, monkeypatch):
    base, bridge = hub
    monkeypatch.setenv("VINC_DOC_EXTRACT_PREVIEW_PER_MINUTE", "2")
    for _ in range(2):
        assert not _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a"}, "vinc_sk_full").get("isError")
    denied = _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a"}, "vinc_sk_full")
    assert denied["isError"] is True and denied["_meta"]["vinc_rate"]["limit"] == 2
    status, reply = _http(base + "/v1/documents/doc%3Aa/extract", "POST", {"apply": False}, "vinc_sk_full")
    assert status == 429, reply
    assert len(bridge.calls) == 2
    assert not _call(base, "vinc_doc_extract_apply", {"doc_id": "doc:a"}, "vinc_sk_full").get("isError")


def test_oauth_tools_list_hides_the_five_community_publish_tools(hub):
    base, _bridge = hub
    with_key = _listed(base, "vinc_sk_full")
    assert set(OAUTH_HIDDEN) <= with_key
    assert set(OAUTH_HIDDEN) <= set(community_tools.LISTED)
    with_oauth = _listed(base, "oauth")
    assert not set(OAUTH_HIDDEN) & with_oauth
    assert with_key - with_oauth == set(OAUTH_HIDDEN)


@pytest.mark.parametrize("name", OAUTH_HIDDEN)
@pytest.mark.parametrize("space", [None, COMMUNITY])
def test_oauth_direct_call_gets_the_full_access_key_error(hub, name, space):
    base, bridge = hub
    path = "/mcp" if space is None else "/mcp?space=" + space
    result = _call(base, name, {"client_name": "test"}, "oauth", path)
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert text == toolcall.key_required_message(name)
    assert "full-access API key" in text and "https://vincs.io/account" in text
    assert result["_meta"]["vinc_refusal"]["code"] == "full_access_key_required"
    assert bridge.calls == []


def test_oauth_session_keeps_preview_and_apply(hub):
    base, bridge = hub
    assert not _call(base, "vinc_doc_extract_preview", {"doc_id": "doc:a"}, "oauth").get("isError")
    assert bridge.calls[-1][3]["apply"] is False


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self):
        return b'{"executed":true}'


@pytest.mark.parametrize("name,flag", [("vinc_doc_extract_preview", False), ("vinc_doc_extract_apply", True)])
def test_remote_client_routes_the_split_names_to_the_extract_route(monkeypatch, name, flag):
    captured = []
    monkeypatch.setattr(remote_client, "urlopen", lambda request, **_kw: captured.append(request) or _Response())
    remote_client.call(name, {"doc_id": "doc:a", "apply": not flag}, key="test-only-key",
                       base_url="http://127.0.0.1:9999")
    assert captured[0].get_method() == "POST"
    assert captured[0].full_url == "http://127.0.0.1:9999/v1/documents/doc%3Aa/extract"
    body = json.loads(captured[0].data)
    assert body["apply"] is flag
    assert ("operation_id" in body) is flag
