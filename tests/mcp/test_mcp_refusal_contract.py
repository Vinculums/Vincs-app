from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from vinc_mcp import events, modern, run_tasks, toolcall
from vinc_mcp.rpc import Dispatcher
from tests.mcp.test_rest_v1 import Server as HubServer, TEAM


_MODERN_VER = modern.MODERN_VERSIONS[0]
_TASK_META = {
    modern.META_VERSION: _MODERN_VER,
    modern.META_CAPABILITIES: {"extensions": {run_tasks.EXTENSION: {}}},
}


def _task_rpc(method: str, req_id: int = 1, task_id: str = "task-1"):
    params = {"taskId": task_id, "_meta": _TASK_META}
    if method == "tasks/update":
        params["inputResponses"] = {"approved": True}
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}


def _post_mcp(srv: HubServer, path: str, body, *, headers: dict[str, str] | None = None):
    import urllib.error
    import urllib.request
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(srv.base + path, data=data, method="POST")
    req.add_header("Authorization", "Bearer vinc_sk_good")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


class McpRefusalContractTests(unittest.TestCase):

    def test_row1_and_row2_tasks_refusals_name_real_cause_with_forbidden_code(self):
        for method in ("tasks/update", "tasks/cancel"):
            with self.subTest(case="read_key", method=method):
                srv = HubServer(scope="read")
                self.addCleanup(srv.close)
                status, res = _post_mcp(
                    srv, "/mcp", _task_rpc(method),
                    headers={"MCP-Protocol-Version": _MODERN_VER,
                             "Mcp-Method": method, "Mcp-Name": "task-1"})
                self.assertEqual(status, 200, res)
                self.assertIn("error", res, res)
                self.assertEqual(res["error"]["code"], events.FORBIDDEN)
                self.assertNotEqual(res["error"]["code"], -32602)
                self.assertIn("this key is read-only", res["error"]["message"])
                self.assertIn(method, res["error"]["message"])
                self.assertEqual(srv.bridge.calls, [])

            with self.subTest(case="team_viewer_full_key", method=method):
                srv = HubServer(role="viewer", scope="full")
                self.addCleanup(srv.close)
                status, res = _post_mcp(
                    srv, f"/t/{TEAM}/mcp", _task_rpc(method),
                    headers={"MCP-Protocol-Version": _MODERN_VER,
                             "Mcp-Method": method, "Mcp-Name": "task-1"})
                self.assertEqual(status, 200, res)
                self.assertIn("error", res, res)
                self.assertEqual(res["error"]["code"], events.FORBIDDEN)
                self.assertNotEqual(res["error"]["code"], -32602)
                self.assertIn("role 'viewer' may not call", res["error"]["message"])
                self.assertNotIn("read-only", res["error"]["message"])
                self.assertEqual(srv.bridge.calls, [])

            with self.subTest(case="team_editor_full_key", method=method):
                srv = HubServer(role="editor", scope="full")
                self.addCleanup(srv.close)
                stub = {"taskId": "task-1", "status": "completed"}
                target = "update" if method == "tasks/update" else "cancel"
                with patch.object(run_tasks, target, return_value=stub) as fn:
                    status, res = _post_mcp(
                        srv, f"/t/{TEAM}/mcp", _task_rpc(method),
                        headers={"MCP-Protocol-Version": _MODERN_VER,
                                 "Mcp-Method": method, "Mcp-Name": "task-1"})
                self.assertEqual(status, 200, res)
                self.assertNotIn("error", res, res)
                self.assertEqual(fn.call_count, 1)

    def test_row1_and_row2_direct_dispatcher_tasks_refusals(self):
        class _NoBridge:
            owner = "user:local"

        disp = Dispatcher(_NoBridge(), hub=True)
        for method in ("tasks/update", "tasks/cancel"):
            read_reply = disp.handle(
                _task_rpc(method),
                ctx=toolcall.CallContext(
                    forced_owner="user:a",
                    caller={"principal": "user:a", "role": None, "source": "apikey", "scope": "read"},
                    events_auth={"principal": "user:a", "can_write": False},
                ),
            )
            self.assertEqual(read_reply["error"]["code"], events.FORBIDDEN)
            self.assertIn("this key is read-only", read_reply["error"]["message"])

            viewer_reply = disp.handle(
                _task_rpc(method),
                ctx=toolcall.CallContext(
                    forced_owner=f"team:{TEAM}",
                    caller={"principal": "user:a", "role": "viewer", "source": "apikey", "scope": "full"},
                    events_auth={"principal": "user:a", "can_write": False},
                ),
            )
            self.assertEqual(viewer_reply["error"]["code"], events.FORBIDDEN)
            self.assertIn("role 'viewer' may not call", viewer_reply["error"]["message"])
            self.assertNotIn("read-only", viewer_reply["error"]["message"])

    def test_row3_and_row4_refused_batch_returns_array_for_every_id_and_runs_nothing(self):
        srv = HubServer(scope="read")
        self.addCleanup(srv.close)
        batch = [
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
             "params": {"name": "vinc_search", "arguments": {"query": "hello"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
             "params": {"name": "vinc_ingest", "arguments": {"nodes": [], "edges": []}}},
        ]
        status, res = _post_mcp(srv, "/mcp", batch)
        self.assertEqual(status, 200, res)
        self.assertIsInstance(res, list)
        self.assertEqual([item["id"] for item in res], [10, 11])
        self.assertEqual(srv.bridge.calls, [])
        by_id = {item["id"]: item for item in res}
        self.assertTrue(by_id[10]["result"]["isError"])
        self.assertIn("not run: batch refused", by_id[10]["result"]["content"][0]["text"])
        self.assertTrue(by_id[11]["result"]["isError"])
        self.assertIn("this key is read-only", by_id[11]["result"]["content"][0]["text"])

    def test_community_space_tasks_all_report_tasks_not_served(self):
        import os
        comm = "community:0198c0de-1111-7222-8333-444455556666"
        srv = HubServer(scope="full")
        self.addCleanup(srv.close)
        with patch.dict(os.environ, {"VINC_PK_NAMESPACED": "on"}):
            for method in ("tasks/get", "tasks/update", "tasks/cancel"):
                body = _task_rpc(method)
                body["params"]["space"] = comm
                status, res = _post_mcp(
                    srv, "/mcp", body,
                    headers={"MCP-Protocol-Version": _MODERN_VER,
                             "Mcp-Method": method, "Mcp-Name": "task-1"})
                self.assertEqual(status, 200, res)
                self.assertEqual(res["error"]["code"], events.FORBIDDEN, res)
                self.assertEqual(res["error"]["message"], "tasks are not served in community spaces", res)
        self.assertEqual(srv.bridge.calls, [])


if __name__ == "__main__":
    unittest.main()
