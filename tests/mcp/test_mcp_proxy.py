# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import proxy as px  # noqa: E402


class _Hosted(BaseHTTPRequestHandler):
    seen: list = []
    mode = "json"

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        msg = json.loads(self.rfile.read(n).decode("utf-8"))
        type(self).seen.append({"msg": msg, "auth": self.headers.get("Authorization"),
                                "sid": self.headers.get("Mcp-Session-Id"),
                                "pv": self.headers.get("MCP-Protocol-Version")})
        if self.headers.get("Authorization") != "Bearer vinc_sk_good":
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if "id" not in msg:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if msg["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                      "serverInfo": {"name": "vinc", "version": "hosted"},
                      "instructions": "You are connected to your personal graph."}
        elif msg["method"] == "tools/list":
            result = {"tools": [{"name": "vinc_search", "inputSchema": {"type": "object"}}]}
        else:
            result = {"content": [{"type": "text", "text": "{}"}]}
        reply = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        if type(self).mode == "sse":
            body = f"event: message\ndata: {reply}\n\n".encode("utf-8")
            ctype = "text/event-stream"
        else:
            body = reply.encode("utf-8")
            ctype = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if msg["method"] == "initialize":
            self.send_header("Mcp-Session-Id", "sess-1")
        self.end_headers()
        self.wfile.write(body)


class ProxyTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Hosted)
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}/mcp"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        _Hosted.seen = []
        _Hosted.mode = "json"

    def _run(self, token: str, lines: list[dict]) -> list[dict]:
        out = io.StringIO()
        src = io.StringIO("".join(json.dumps(m) + "\n" for m in lines))
        px.serve_remote(token, url=self.url, stdin=src, stdout=out)
        return [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]

    def _session(self):
        return [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]

    def test_the_session_is_forwarded_whole_with_the_key_and_session_headers(self):
        replies = self._run("vinc_sk_good", self._session())
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertEqual(replies[0]["result"]["instructions"],
                         "You are connected to your personal graph.")
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "vinc_search")
        self.assertTrue(all(s["auth"] == "Bearer vinc_sk_good" for s in _Hosted.seen))
        self.assertEqual([s["sid"] for s in _Hosted.seen], [None, "sess-1", "sess-1"])
        self.assertEqual([s["pv"] for s in _Hosted.seen], [None, "2025-06-18", "2025-06-18"])

    def test_run_start_carries_the_client_from_initialize_as_its_host(self):
        start = {"role": "agent-research", "task": "t"}
        self._run("vinc_sk_good", self._session()[:2] + [
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "vinc_run_start", "arguments": dict(start)}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "vinc_run_start", "arguments": {**start, "host": "mine"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "vinc_search", "arguments": {"query": "x"}}}])
        sent = [s["msg"]["params"]["arguments"] for s in _Hosted.seen
                if s["msg"].get("method") == "tools/call"]
        self.assertEqual([a.get("host") for a in sent], ["t 0", "mine", None])

    def test_an_event_stream_answer_is_unwrapped(self):
        _Hosted.mode = "sse"
        replies = self._run("vinc_sk_good", self._session())
        self.assertEqual([r["id"] for r in replies], [1, 2])

    def test_a_refused_key_becomes_a_readable_error_per_request(self):
        replies = self._run("vinc_sk_revoked", self._session())
        self.assertEqual([r["id"] for r in replies], [1, 2])
        for r in replies:
            self.assertIn("refused this computer's MCP key (HTTP 401)", r["error"]["message"])

    def test_no_key_answers_initialize_with_sign_in_and_every_request_with_one_error(self):
        replies = self._run("", self._session() + [
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "vinc_search", "arguments": {"query": "x"}}}])
        self.assertEqual(_Hosted.seen, [])
        self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["instructions"], px.SIGN_IN)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(replies[2]["result"], {})
        for r in (replies[1], replies[3]):
            self.assertEqual(r["error"]["message"], px.SIGN_IN)

    def test_an_unreachable_hub_is_an_error_on_the_request_not_a_crash(self):
        p = px.Proxy("vinc_sk_good", "http://127.0.0.1:9/mcp", timeout=2)
        r = p.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
        self.assertEqual(r[0]["id"], 7)
        self.assertIn("Cannot reach your Vinc account", r[0]["error"]["message"])
        self.assertEqual(p.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}), [])


class ModeTest(unittest.TestCase):

    def _mode(self, **kw):
        base = dict(base=None, token=None, owner=None, env={}, config={})
        base.update(kw)
        return px.wants_account_mode(**base)

    def test_account_only_when_the_app_says_so(self):
        self.assertTrue(self._mode(config={"mode": "account"}))
        self.assertFalse(self._mode(config={"mode": "local", "mode_chosen": True}))

    def test_no_config_stays_local_for_cli_only_and_dev_use(self):
        self.assertFalse(self._mode(config={}))

    def test_pointing_at_a_sidecar_explicitly_is_always_local(self):
        for kw in ({"base": "http://127.0.0.1:8787"}, {"token": "t"}, {"owner": "tenant:local"}):
            self.assertFalse(self._mode(config={"mode": "account"}, **kw))

    def test_the_environment_overrides_the_config(self):
        self.assertTrue(self._mode(env={"VINC_MCP_MODE": "account"}, config={"mode": "local"}))
        self.assertFalse(self._mode(env={"VINC_MCP_MODE": "local"}, config={"mode": "account"}))


class CliTest(unittest.TestCase):

    def test_account_mode_serve_never_builds_a_bridge(self):
        from unittest import mock
        import api.cli as cli
        with mock.patch("vinc_mcp.proxy.wants_account_mode", return_value=True), \
             mock.patch("vinc_mcp.proxy.serve_remote", return_value=0) as sr, \
             mock.patch("vinc_mcp.bridge.Bridge") as br, \
             mock.patch.dict("os.environ", {"VINC_REMOTE_MCP_TOKEN": "vinc_sk_x"}):
            rc = cli.main(["mcp", "serve"])
        self.assertEqual(rc, 0)
        sr.assert_called_once_with("vinc_sk_x")
        br.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class LocalProfileTest(unittest.TestCase):

    def test_the_local_profile_carries_neither_target_nor_space(self):
        from vinc_mcp import tools
        local = tools.specs()
        self.assertEqual({s["name"] for s in local},
                         {t["name"] for t in tools.TOOLS} - set(tools._ACCOUNT_ONLY_TOOLS))
        for s in local:
            props = s["inputSchema"].get("properties") or {}
            self.assertNotIn("target", props, s["name"])
            self.assertNotIn("space", props, s["name"])

    def test_community_tools_leave_only_the_local_profile(self):
        from vinc_mcp import community_tools, rpc, tools
        pair = set(community_tools.LISTED)
        self.assertEqual(set(tools._ACCOUNT_ONLY_TOOLS), pair)
        local = {s["name"] for s in rpc.Dispatcher(None).handle(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
        hosted = {s["name"] for s in tools.specs(hub=True)}
        self.assertFalse(pair & local)
        self.assertTrue(pair <= hosted)
        self.assertTrue(pair <= {t["name"] for t in tools.TOOLS})

    def test_a_remote_target_or_a_space_is_refused_not_ignored(self):
        from vinc_mcp import tools
        for extra, word in (({"target": "remote"}, "local mode"), ({"space": "personal"}, "no spaces")):
            with self.assertRaises(ValueError) as cm:
                tools.call("vinc_domains", dict(extra), bridge=None)
            self.assertIn(word, str(cm.exception))


class KeychainTest(unittest.TestCase):

    def test_windows_blobs_decode_as_utf16_and_utf8(self):
        from vinc_mcp import keychain
        self.assertEqual(keychain._decode_blob("vinc_sk_abc".encode("utf-16-le")), "vinc_sk_abc")
        self.assertEqual(keychain._decode_blob(b"vinc_sk_abcd"), "vinc_sk_abcd")

    def test_a_failing_backend_reads_as_absent(self):
        from unittest import mock
        from vinc_mcp import keychain
        with mock.patch.object(keychain, "_read_windows", side_effect=OSError("no store")), \
             mock.patch.object(keychain, "_run", side_effect=OSError("no tool")):
            self.assertIsNone(keychain.read(keychain.MCP_KEY))

    def test_the_entry_name_matches_the_app(self):
        from vinc_mcp import keychain
        src = (Path(__file__).resolve().parents[2] / "app/src/account-connect.ts").read_text(encoding="utf-8")
        self.assertIn(f'const K_MCP = "{keychain.MCP_KEY}";', src)
        secret_rs = (Path(__file__).resolve().parents[2] / "app/src-tauri/src/secret.rs").read_text(encoding="utf-8")
        self.assertIn(f'const SERVICE: &str = "{keychain.SERVICE}";', secret_rs)
