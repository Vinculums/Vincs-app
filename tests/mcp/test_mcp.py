# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import community_tools, rpc, toolcall, tools  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402
from vinc_mcp.http_server import MCPHTTPApp, make_server  # noqa: E402
from vinc_mcp.install import (  # noqa: E402
    CLIENTS, client_label, install_json, manual_entry, uninstall_json,
)
from vinc_mcp.oauth import OAuthGate, _s256  # noqa: E402
from vinc_mcp.rpc import (  # noqa: E402
    LATEST_PROTOCOL_VERSION, PROTOCOL_VERSIONS, Dispatcher,
)

D11_TOOLS = {"vinc_search", "vinc_recall", "vinc_graph", "vinc_decide",
             "vinc_domains", "vinc_topic_nodes", "vinc_tokens_export", "vinc_suggest_ties", "vinc_ingest",
             "vinc_ingest_rows", "vinc_tokens_import",
             "vinc_delete", "vinc_delete_edge", "vinc_merge_nodes",
             "vinc_diagnose",
             "vinc_merge_candidates", "vinc_merge_reject",
             "vinc_neighbors", "vinc_edges", "vinc_role", "vinc_path",
             "vinc_role_check",
             "vinc_role_export",
             "vinc_procedure", "vinc_policy",
             "vinc_decide_paths",
             "vinc_doc_get", "vinc_doc_list", "vinc_doc_put", "vinc_doc_delete",
             "vinc_doc_extract_preview", "vinc_doc_extract_apply",
             "vinc_merge_rejections",
             "vinc_conventions",
             "vinc_brief", "vinc_node",
             "vinc_whoami", "vinc_operation_status", *community_tools.LISTED,
             "vinc_events",
             "vinc_runs",
             "vinc_run_start", "vinc_run_submit",
             "vinc_eval_cards"}


class _StubBridge(Bridge):

    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:test")
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"executed": False, "echo": path}


class ToolContractTests(unittest.TestCase):
    def test_tool_names_match_d11(self):
        self.assertEqual({t["name"] for t in tools.TOOLS}, D11_TOOLS)
        self.assertEqual({t["name"] for t in tools.specs()},
                         D11_TOOLS - set(tools._ACCOUNT_ONLY_TOOLS))

    def test_specs_have_schema_and_description(self):
        for t in tools.specs():
            self.assertTrue(t["description"], t["name"])
            self.assertEqual(t["inputSchema"]["type"], "object", t["name"])

    def test_top_level_schemas_are_plain_objects_for_openai_hosts(self):
        banned = {"oneOf", "anyOf", "allOf", "enum", "const", "not"}
        for profile in (tools.specs(), tools.specs(hub=True)):
            for t in profile:
                self.assertFalse(banned & set(t["inputSchema"]), t["name"])

    def test_write_surfaces_are_explicit(self):
        b = _StubBridge()
        for t in tools.TOOLS:
            if community_tools.is_read(t["name"]):
                with self.assertRaises(tools.InvalidArgument):
                    toolcall.call(t["name"], {}, b)
                continue
            if community_tools.is_write(t["name"]):
                with self.assertRaises(PermissionError):
                    tools.call(t["name"], {"client_name": "test"}, b)
                continue
            args = {"query": "x", "seed_id": "concept:x", "topic": "x",
                    "node": "concept:x", "nodes": [{"id": "c:x", "type": "concept"}],
                    "node_id": "concept:x", "keep_id": "concept:x", "drop_id": "concept:y",
                    "from_id": "concept:x", "to_id": "concept:y", "type": "relates_to",
                    "a": "concept:x", "b": "concept:y",
                    "text": "x", "doc_id": "d0",
                    "role": "concept:agent-x", "output": "x", "task": "x", "run": "r0",
                    "paths": ["vinc:api/sync.py"],
                    "operation_id": "00000000-0000-4000-8000-000000000488"}
            if t["name"] == "vinc_edges":
                args.pop("nodes")
            tools.call(t["name"], args, b)
        writes = sorted({c[1] for c in b.calls if c[0] == "POST"})
        self.assertEqual(writes, ["/delete", "/delete-edge", "/doc/delete", "/doc/extract",
                                  "/doc/put", "/ingest/fragment", "/ingest/rows", "/ingest/tokens",
                                  "/merge-nodes", "/merge-reject"])

    def test_owner_default_injected(self):
        b = _StubBridge()
        tools.call("vinc_domains", {}, b)
        self.assertEqual(b.calls[0][2]["owner"], "user:test")
        tools.call("vinc_recall", {"owner": "user:alice"}, b)
        self.assertEqual(b.calls[1][2]["owner"], "user:alice")

    def test_required_argument_enforced(self):
        with self.assertRaises(tools.InvalidArgument):
            toolcall.call("vinc_search", {}, _StubBridge())
        with self.assertRaises(KeyError):
            tools.call("vinc_nope", {}, _StubBridge())

    def test_ingest_stamps_owner(self):
        b = _StubBridge()
        tools.call("vinc_ingest", {"nodes": [{"id": "c:x", "type": "concept"}]}, b)
        self.assertEqual(b.calls[0][3]["owner"], "user:test")

    def test_ingest_schema_is_open_layer(self):
        schema = next(t for t in tools.specs() if t["name"] == "vinc_ingest")["inputSchema"]
        node_type = schema["properties"]["nodes"]["items"]["properties"]["type"]
        edge_props = schema["properties"]["edges"]["items"]["properties"]
        self.assertNotIn("enum", node_type)
        self.assertNotIn("enum", edge_props["type"])
        self.assertIn("role", edge_props)
        self.assertNotIn("theme_id", schema["properties"])
        desc = next(t for t in tools.TOOLS if t["name"] == "vinc_ingest")["reference"]
        self.assertIn("proposed_types", desc)
        self.assertNotIn("unknown type values are skipped", desc)

    def test_ingest_drops_client_theme_id(self):
        b = _StubBridge()
        tools.call("vinc_ingest", {"nodes": [{"id": "p:x", "type": "policy", "title": "X"}],
                                   "theme_id": "art"}, b)
        self.assertNotIn("theme_id", b.calls[0][3])


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.d = Dispatcher(_StubBridge())

    def _rpc(self, method, params=None, msg_id=1):
        return self.d.handle({"jsonrpc": "2.0", "id": msg_id,
                              "method": method, "params": params or {}})

    def test_initialize_echoes_known_version(self):
        r = self._rpc("initialize", {"protocolVersion": "2025-03-26"})
        self.assertEqual(r["result"]["protocolVersion"], "2025-03-26")
        self.assertIn("tools", r["result"]["capabilities"])

    def test_initialize_falls_back_to_the_latest_supported_version(self):
        for want in ("1999-01-01", "2099-12-31"):
            r = self._rpc("initialize", {"protocolVersion": want})
            self.assertEqual(r["result"]["protocolVersion"], LATEST_PROTOCOL_VERSION)
        self.assertEqual(LATEST_PROTOCOL_VERSION, max(PROTOCOL_VERSIONS))

    def test_notification_returns_none(self):
        self.assertIsNone(self.d.handle({"jsonrpc": "2.0",
                                         "method": "notifications/initialized"}))
        self.assertTrue(self.d.initialized)

    def test_tools_list_and_call(self):
        r = self._rpc("tools/list")
        self.assertEqual({t["name"] for t in r["result"]["tools"]},
                         D11_TOOLS - set(tools._ACCOUNT_ONLY_TOOLS))
        r = self._rpc("tools/call", {"name": "vinc_search", "arguments": {"query": "x"}})
        self.assertFalse(r["result"]["isError"])
        payload = json.loads(r["result"]["content"][0]["text"])
        self.assertEqual(payload["echo"], "/search")

    def test_unknown_method_is_32601(self):
        r = self._rpc("resources/list")
        self.assertEqual(r["error"]["code"], -32601)
        self.assertEqual(self._rpc("resources/subscribe")["error"]["code"], -32601)
        self.assertEqual(self._rpc("completion/complete")["error"]["code"], -32601)

    def test_missing_argument_is_a_tool_result_not_32602(self):
        r = self._rpc("tools/call", {"name": "vinc_search", "arguments": {}})
        self.assertNotIn("error", r)
        self.assertTrue(r["result"]["isError"])
        self.assertEqual(r["result"]["_meta"]["vinc_invalid_argument"],
                         {"tool": "vinc_search", "argument": "query",
                          "reason": "missing required argument"})

    def test_unknown_tool_is_still_32602(self):
        r = self._rpc("tools/call", {"name": "vinc_nope", "arguments": {}})
        self.assertEqual(r["error"]["code"], -32602)

    def test_tool_runtime_failure_becomes_isError(self):
        real = Bridge(base="http://127.0.0.1:9", token="t")
        r = Dispatcher(real).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "vinc_search",
                                                "arguments": {"query": "x"}}})
        self.assertTrue(r["result"]["isError"])


class _HTTPFixture(unittest.TestCase):
    oauth = None
    static = "statictok"

    def setUp(self):
        self.app = MCPHTTPApp(_StubBridge(), static_token=self.static, oauth=self.oauth)
        self.httpd = make_server(self.app, "127.0.0.1", 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _post(self, path, body, token=None, form=False):
        if form:
            data = urllib.parse.urlencode(body).encode()
            ctype = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            ctype = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method="POST")
        req.add_header("Content-Type", ctype)
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")


class HealthStateTests(unittest.TestCase):

    def _serve(self, app):
        httpd = make_server(app, "127.0.0.1", 0)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        with urllib.request.urlopen(
                f"http://127.0.0.1:{httpd.server_address[1]}/health", timeout=5) as r:
            return r.status, json.loads(r.read().decode())

    def test_health_reports_snapshot_state(self):
        from vinc_mcp.hub_state import Store
        tmp = tempfile.mkdtemp()
        store = Store(os.path.join(tmp, "work", "oauth.db"),
                      snapshot=os.path.join(tmp, "persist", "oauth.db"))
        self.addCleanup(store.close)
        app = MCPHTTPApp(_StubBridge(), static_token="t",
                         oauth=OAuthGate("https://mcp.test", None, store=store))
        code, obj = self._serve(app)
        self.assertEqual(code, 200)
        self.assertEqual(obj["status"], "ok")
        st = obj["oauth_state"]
        self.assertEqual(st["snapshot_state"], "ok")
        self.assertTrue(st["snapshot"].endswith("oauth.db"))
        self.assertNotEqual(st["journal_mode"], "wal")

    def test_health_ok_without_oauth(self):
        code, obj = self._serve(MCPHTTPApp(_StubBridge(), static_token="t"))
        self.assertEqual(code, 200)
        self.assertEqual(obj["status"], "ok")
        self.assertNotIn("oauth_state", obj)


class HTTPTransportTests(_HTTPFixture):
    def test_mcp_requires_bearer(self):
        code, obj = self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(code, 401)

    def test_static_token_round_trip(self):
        code, obj = self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                               token=self.static)
        self.assertEqual(code, 200)
        self.assertEqual({t["name"] for t in obj["result"]["tools"]},
                         D11_TOOLS | {t["name"] for t in tools.HOST_TOOLS})

    def test_notification_gets_202(self):
        req = urllib.request.Request(
            self.base + "/mcp",
            data=json.dumps({"jsonrpc": "2.0",
                             "method": "notifications/initialized"}).encode(),
            method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.static}")
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 202)

    def test_get_mcp_is_405_and_advertises_usable_methods(self):
        try:
            urllib.request.urlopen(self.base + "/mcp", timeout=5)
            self.fail("expected 405")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 405)
            self.assertIn("POST", e.headers.get("Allow") or "")

    def _delete(self, session=None, token=None):
        req = urllib.request.Request(self.base + "/mcp", method="DELETE")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        if session:
            req.add_header("Mcp-Session-Id", session)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_delete_terminates_session_and_is_idempotent(self):
        self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                   token=self.static)
        self.assertEqual(self._delete(token=self.static), 204)
        self.assertEqual(self._delete(token=self.static), 204)
        self.assertEqual(self._delete(session="never-existed", token=self.static), 204)

    def test_delete_requires_auth(self):
        self.assertEqual(self._delete(), 401)

    def test_arbitrary_session_ids_allocate_nothing(self):
        first = self.app.dispatcher()
        for _ in range(50):
            self.assertIs(self.app.dispatcher(), first, "Dispatcher 가 공유가 아니다")
        self.assertFalse(hasattr(self.app, "_sessions"),
                         "세션 표가 되살아났다 — 레플리카 간 불일치가 함께 돌아온다")

    def test_batch_request_gets_an_array_back(self):
        code, obj = self._post("/mcp", [{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                        {"jsonrpc": "2.0", "id": 2, "method": "ping"}],
                               token=self.static)
        self.assertEqual(code, 200)
        self.assertIsInstance(obj, list)
        self.assertEqual([r["id"] for r in obj], [1, 2])

    def test_batch_of_only_notifications_gets_202(self):
        req = urllib.request.Request(
            self.base + "/mcp",
            data=json.dumps([{"jsonrpc": "2.0", "method": "notifications/initialized"}]).encode(),
            method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.static}")
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 202)

    def test_empty_batch_is_rejected(self):
        code, _ = self._post("/mcp", [], token=self.static)
        self.assertEqual(code, 400)

    def _post_with_headers(self, body, headers):
        req = urllib.request.Request(self.base + "/mcp",
                                     data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.static}")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_protocol_version_header_is_validated(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(self._post_with_headers(ping, {}), 200)
        self.assertEqual(
            self._post_with_headers(ping, {"MCP-Protocol-Version": "2025-06-18"}), 200)
        self.assertEqual(
            self._post_with_headers(ping, {"MCP-Protocol-Version": "1999-01-01"}), 400)

    def _post_json_with_headers(self, body, headers, token=True):
        req = urllib.request.Request(self.base + "/mcp",
                                     data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json, text/event-stream")
        if token:
            req.add_header("Authorization", f"Bearer {self.static}")
        for k, v in headers.items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_initialize_with_a_newer_header_version_negotiates_from_its_body(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "gemini-like", "version": "1"}}}
        status, out = self._post_json_with_headers(init, {"MCP-Protocol-Version": "2025-11-25"})
        self.assertEqual(status, 200)
        self.assertIn(out["result"]["protocolVersion"], rpc.PROTOCOL_VERSIONS)
        ping = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        self.assertEqual(self._post_with_headers(ping, {"MCP-Protocol-Version": "2025-11-25"}), 400)
        self.assertEqual(self._post_with_headers(ping, {"MCP-Protocol-Version": "2025-06-18"}), 200)

    def test_an_unauthenticated_initialize_with_a_newer_header_gets_401_not_400(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                           "clientInfo": {"name": "gemini-like", "version": "1"}}}
        status, _ = self._post_json_with_headers(init, {"MCP-Protocol-Version": "2025-11-25"}, token=False)
        self.assertEqual(status, 401)

    def _post_chunked(self, body: bytes, headers, token=True):
        import http.client
        import urllib.parse
        parts = urllib.parse.urlparse(self.base)
        conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
        conn.putrequest("POST", "/mcp")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Accept", "application/json, text/event-stream")
        conn.putheader("Transfer-Encoding", "chunked")
        if token:
            conn.putheader("Authorization", f"Bearer {self.static}")
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        half = len(body) // 2
        for piece in (body[:half], body[half:]):
            conn.send(b"%x\r\n" % len(piece) + piece + b"\r\n")
        conn.send(b"0\r\n\r\n")
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, (json.loads(data) if data and resp.status == 200 else None)

    def test_a_chunked_initialize_with_a_newer_header_is_answered(self):
        init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "gemini-like", "version": "1"}}}).encode()
        headers = {"MCP-Protocol-Version": "2025-11-25", "Origin": "https://gemini.google.com"}
        status, out = self._post_chunked(init, headers)
        self.assertEqual(status, 200)
        self.assertIn(out["result"]["protocolVersion"], rpc.PROTOCOL_VERSIONS)
        self.assertEqual(self._post_chunked(init, headers, token=False)[0], 401)

    def test_browser_origin_outside_the_allowlist_is_refused(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(self._post_with_headers(ping, {"Origin": "https://evil.example"}), 403)
        self.assertEqual(self._post_with_headers(ping, {"Origin": "https://claude.ai"}), 200)
        self.assertEqual(self._post_with_headers(ping, {}), 200)

    def test_the_gemini_web_app_origin_is_allowed(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        self.assertEqual(self._post_with_headers(ping, {"Origin": "https://gemini.google.com"}), 200)
        self.assertEqual(self._post_with_headers(ping, {"Origin": "https://gemini.google.com.evil.example"}), 403)
        req = urllib.request.Request(self.base + "/mcp", method="OPTIONS")
        req.add_header("Origin", "https://gemini.google.com")
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), "https://gemini.google.com")

    def test_cors_reflects_known_browser_hosts_only(self):
        for origin, allowed in (("https://claude.ai", True),
                                ("https://chatgpt.com", True),
                                ("https://evil.example", False)):
            req = urllib.request.Request(self.base + "/mcp", method="OPTIONS")
            req.add_header("Origin", origin)
            with urllib.request.urlopen(req, timeout=5) as r:
                got = r.headers.get("Access-Control-Allow-Origin")
            self.assertEqual(got, origin if allowed else None, origin)

    def test_no_auth_config_refused(self):
        with self.assertRaises(ValueError):
            MCPHTTPApp(_StubBridge())


class OAuthFlowTests(_HTTPFixture):
    static = None

    def setUp(self):
        self.oauth = OAuthGate("http://issuer.test", admin_key="adminkey")
        super().setUp()

    def test_rebind_needs_the_admin_key(self):
        _, first = self._post("/register", {"redirect_uris": ["http://127.0.0.1:7777/cb"]})
        cid = first["client_id"]
        _, anon = self._post("/register", {"client_id": cid,
                                           "redirect_uris": ["http://127.0.0.1:7777/new"]})
        self.assertNotEqual(anon["client_id"], cid)
        self.assertEqual(self.oauth.store.get_client(cid)["redirect_uris"],
                         ["http://127.0.0.1:7777/cb"])
        _, admin = self._post("/register?key=adminkey",
                              {"client_id": cid,
                               "redirect_uris": ["http://127.0.0.1:7777/new"]})
        self.assertEqual(admin["client_id"], cid)
        self.assertEqual(self.oauth.store.get_client(cid)["redirect_uris"],
                         ["http://127.0.0.1:7777/new"])

    def test_client_id_may_arrive_in_the_basic_header(self):
        _, reg = self._post("/register", {"redirect_uris": ["http://127.0.0.1:7777/cb"]})
        verifier = "v" * 48
        q = urllib.parse.urlencode({
            "client_id": reg["client_id"], "redirect_uri": reg["redirect_uris"][0],
            "response_type": "code", "code_challenge": _s256(verifier),
            "code_challenge_method": "S256", "key": "adminkey"})

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        opener = urllib.request.build_opener(NoRedirect)
        try:
            resp = opener.open(self.base + "/authorize?" + q, timeout=5)
            location = resp.headers.get("Location")
        except urllib.error.HTTPError as e:
            location = e.headers.get("Location")
        code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["code"][0]

        body = urllib.parse.urlencode({
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": reg["redirect_uris"][0],
            "code_verifier": verifier}).encode()
        creds = base64.b64encode(
            (reg["client_id"] + ":none").encode()).decode()
        req = urllib.request.Request(self.base + "/token", data=body, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        req.add_header("Authorization", "Basic " + creds)
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("access_token", json.loads(r.read()))

    def _full_flow(self, key="adminkey"):
        _, reg = self._post("/register", {"redirect_uris": ["http://127.0.0.1:7777/cb"],
                                          "client_name": "t"})
        verifier = "v" * 48
        challenge = _s256(verifier)
        q = urllib.parse.urlencode({
            "client_id": reg["client_id"], "redirect_uri": reg["redirect_uris"][0],
            "response_type": "code", "code_challenge": challenge,
            "code_challenge_method": "S256", "state": "s1", "key": key})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        opener = urllib.request.build_opener(NoRedirect)
        try:
            resp = opener.open(self.base + "/authorize?" + q, timeout=5)
            status, location = resp.status, resp.headers.get("Location")
        except urllib.error.HTTPError as e:
            status, location = e.code, e.headers.get("Location")
        if status != 302:
            return status, None
        code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["code"][0]
        return self._post("/token", {
            "grant_type": "authorization_code", "code": code,
            "client_id": reg["client_id"], "redirect_uri": reg["redirect_uris"][0],
            "code_verifier": verifier}, form=True)

    def test_pkce_code_flow_issues_usable_bearer(self):
        code, tok = self._full_flow()
        self.assertEqual(code, 200)
        self.assertEqual(tok["token_type"], "Bearer")
        status, obj = self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                 token=tok["access_token"])
        self.assertEqual(status, 200)
        self.assertEqual(obj["result"], {})

    def test_wrong_admin_key_is_403(self):
        status, _ = self._full_flow(key="nope")
        self.assertEqual(status, 403)

    def test_wrong_verifier_rejected(self):
        _, reg = self._post("/register", {"redirect_uris": ["http://127.0.0.1:7777/cb"]})
        gate = self.oauth
        loc = gate.authorize({"client_id": reg["client_id"],
                              "redirect_uri": reg["redirect_uris"][0],
                              "response_type": "code",
                              "code_challenge": _s256("right" * 10),
                              "code_challenge_method": "S256", "key": "adminkey"})
        code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)["code"][0]
        status, obj = self._post("/token", {
            "grant_type": "authorization_code", "code": code,
            "client_id": reg["client_id"],
            "redirect_uri": reg["redirect_uris"][0],
            "code_verifier": "wrong" * 10}, form=True)
        self.assertEqual(status, 400)

    def test_refresh_token_rotates(self):
        _, tok = self._full_flow()
        status, tok2 = self._post("/token", {"grant_type": "refresh_token",
                                             "refresh_token": tok["refresh_token"]},
                                  form=True)
        self.assertEqual(status, 200)
        self.assertNotEqual(tok2["access_token"], tok["access_token"])
        self.assertTrue(self.oauth.verify(tok2["access_token"]))

    def test_authorize_disabled_without_admin_key(self):
        gate = OAuthGate("http://x", admin_key=None)
        with self.assertRaises(PermissionError):
            gate.authorize({"key": None})


class InstallDesktopTests(unittest.TestCase):
    def test_merge_preserves_existing_and_backs_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "claude_desktop_config.json"
            p.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}},
                                     "theme": "dark"}), encoding="utf-8")
            res = install_json("desktop", p)
            cfg = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("other", cfg["mcpServers"])
            self.assertIn("vinc", cfg["mcpServers"])
            self.assertEqual(cfg["theme"], "dark")
            self.assertTrue(Path(res["backup"]).exists())

    def test_fresh_config_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "claude_desktop_config.json"
            res = install_json("desktop", p)
            self.assertIsNone(res["backup"])
            cfg = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("vinc", cfg["mcpServers"])

    def test_uninstall_removes_only_vinc_and_backs_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "claude_desktop_config.json"
            p.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}},
                                     "theme": "dark"}), encoding="utf-8")
            install_json("desktop", p)
            res = uninstall_json("desktop", p)
            cfg = json.loads(p.read_text(encoding="utf-8"))
            self.assertTrue(res["removed"])
            self.assertNotIn("vinc", cfg["mcpServers"])
            self.assertIn("other", cfg["mcpServers"])
            self.assertEqual(cfg["theme"], "dark")
            self.assertTrue(Path(res["backup"]).exists())

    def test_uninstall_idempotent_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "claude_desktop_config.json"
            p.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
            self.assertFalse(uninstall_json("desktop", p)["removed"])
            missing = Path(tmp) / "nope" / "claude_desktop_config.json"
            self.assertFalse(uninstall_json("desktop", missing)["removed"])


class HostNeutralInstallTests(unittest.TestCase):

    def test_cursor_uses_the_same_merge_and_preserves_neighbours(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mcp.json"
            p.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}),
                         encoding="utf-8")
            res = install_json("cursor", p)
            cfg = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(res["label"], "Grok Build (Cursor)")
            self.assertIn("vinc", cfg["mcpServers"])
            self.assertIn("other", cfg["mcpServers"])
            self.assertTrue(uninstall_json("cursor", p)["removed"])
            self.assertNotIn("vinc", json.loads(p.read_text(encoding="utf-8"))["mcpServers"])

    def test_every_declared_client_has_a_label(self):
        for client in CLIENTS:
            self.assertTrue(client_label(client))
        with self.assertRaises(ValueError):
            client_label("nope")

    def test_manual_entry_is_paste_ready(self):
        entry = manual_entry()["mcpServers"]["vinc"]
        self.assertTrue(entry["command"])
        self.assertIn("mcp", entry["args"])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "mcp.json"
            self.assertEqual(install_json("cursor", p)["entry"], entry)


if __name__ == "__main__":
    unittest.main()
