# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import http_server as H  # noqa: E402

TEAM = "0198c0de-1111-7222-8333-444455556666"
OTHER = "0198c0de-2222-7333-8444-555566667777"


class _RecordingBridge:

    def __init__(self):
        self.owner = "user:local"
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"executed": True}

    def owners(self):
        out = []
        for _m, _p, params, body in self.calls:
            src = body if isinstance(body, dict) and "owner" in body else (params or {})
            out.append(src.get("owner"))
        return out


class _SpaceServer(unittest.TestCase):

    def setUp(self):
        self.bridge = _RecordingBridge()
        self.role = "editor"
        self.scope = "full"
        self.asked = []

        def verify(tok, team=None):
            self.asked.append(team)
            if team is None:
                return {"owner": "user:u1", "plan": "pro", "scope": self.scope}
            if team != TEAM:
                return None
            return {"owner": f"team:{team}", "plan": "team", "scope": self.scope,
                    "role": self.role, "member": "user:u1"}

        app = H.MCPHTTPApp(self.bridge, static_token="S", verify_key=verify)
        self.httpd = H.make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()

    def post(self, msg, path="/mcp"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(msg).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer vinc_sk_ok",
                     "MCP-Protocol-Version": "2025-06-18"},
            method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode() or "{}")

    @staticmethod
    def call(i, name, **args):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                "params": {"name": name, "arguments": args}}


class RoutingTests(_SpaceServer):
    def test_인자로_고른_팀에_스탬핑된다(self):
        code, _ = self.post(self.call(1, "vinc_search", query="x", space=TEAM))
        self.assertEqual(code, 200)
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])

    def test_안_실으면_개인이다(self):
        code, _ = self.post(self.call(1, "vinc_search", query="x"))
        self.assertEqual(code, 200)
        self.assertEqual(self.bridge.owners(), ["user:u1"])

    def test_personal_은_개인을_가리키는_이름이다(self):
        self.post(self.call(1, "vinc_search", query="x", space="personal"))
        self.assertEqual(self.bridge.owners(), ["user:u1"])

    def test_대문자_uuid_도_같은_팀이다(self):
        self.post(self.call(1, "vinc_search", query="x", space=TEAM.upper()))
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])



class ProfileSpaceTests(unittest.TestCase):

    def test_로컬에_스페이스를_실으면_거절한다(self):
        from vinc_mcp import tools
        with self.assertRaises(ValueError) as e:
            tools.call("vinc_search", {"query": "x", "space": TEAM},
                       _RecordingBridge())
        self.assertIn("no spaces", str(e.exception))

    def test_로컬은_target_remote_를_받지_않는다(self):
        from vinc_mcp import remote, tools
        old = remote.call
        remote.call = lambda *a, **k: self.fail("remote.call 이 불렸다")
        try:
            with self.assertRaises(ValueError):
                tools.call("vinc_search", {"query": "x", "target": "remote"},
                           _RecordingBridge())
        finally:
            remote.call = old

    def test_스페이스_없는_로컬은_그대로다(self):
        from vinc_mcp import tools
        b = _RecordingBridge()
        tools.call("vinc_search", {"query": "x"}, b)
        self.assertTrue(b.calls)
        for _m, _p, params, body in b.calls:
            self.assertNotIn("space", params or {})
            self.assertNotIn("space", body or {})

    def test_허브_프로파일에서는_벗긴다(self):
        from vinc_mcp import tools
        b = _RecordingBridge()
        tools.call("vinc_search", {"query": "x", "space": TEAM}, b, hub=True)
        for _m, _p, params, body in b.calls:
            self.assertNotIn("space", params or {})

    def test_스키마가_두_프로파일에_다르게_싣는다(self):
        from vinc_mcp import tools
        local = {t["name"]: t for t in tools.specs()}["vinc_search"]
        hub = {t["name"]: t for t in tools.specs(hub=True)}["vinc_search"]
        self.assertIn("space", hub["inputSchema"]["properties"])
        self.assertNotIn("space", local["inputSchema"]["properties"])
        for spec in (local, hub):
            self.assertNotIn("target", spec["inputSchema"]["properties"])
        self.assertNotIn("target",
                         hub["inputSchema"]["properties"]["space"]["description"])


class RefusalShapeTests(_SpaceServer):

    def test_닿을_수_없는_스페이스는_전부_같은_답이다(self):
        seen = set()
        for bad in (OTHER, "not-a-uuid", "0198c0de", TEAM[:-1]):
            _code, body = self.post(self.call(1, "vinc_search", query="x", space=bad))
            res = body.get("result") or {}
            self.assertTrue(res.get("isError"), bad)
            seen.add(res["content"][0]["text"])
        self.assertEqual(len(seen), 1, f"거절 문구가 갈렸다: {seen}")

    def test_모양이_틀린_것은_계정에_묻지도_않는다(self):
        self.post(self.call(1, "vinc_search", query="x", space="nope"))
        self.assertEqual([t for t in self.asked if t is not None], [])
        self.assertEqual(self.bridge.calls, [])

    def test_거절은_브리지를_부르지_않는다(self):
        self.post(self.call(1, "vinc_search", query="x", space=OTHER))
        self.assertEqual(self.bridge.calls, [])

    def test_거절은_개인으로_떨어지지_않는다(self):
        self.post(self.call(1, "vinc_ingest", space=OTHER,
                            nodes=[{"id": "concept:x", "type": "concept"}]))
        self.assertEqual(self.bridge.owners(), [])


class GateTests(_SpaceServer):
    def test_인자로_고른_팀에도_역할_게이트가_걸린다(self):
        self.role = "viewer"
        _code, body = self.post(self.call(
            1, "vinc_ingest", space=TEAM,
            nodes=[{"id": "concept:x", "type": "concept"}]))
        self.assertTrue((body.get("result") or {}).get("isError"))
        self.assertIn("may not call", body["result"]["content"][0]["text"])
        self.assertEqual(self.bridge.calls, [])

    def test_열람자도_읽기는_된다(self):
        self.role = "viewer"
        self.post(self.call(1, "vinc_search", query="x", space=TEAM))
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])

    def test_읽기전용_키는_인자_경로에서도_쓰기를_못_한다(self):
        self.scope = "read"
        _code, body = self.post(self.call(
            1, "vinc_ingest", space=TEAM,
            nodes=[{"id": "concept:x", "type": "concept"}]))
        self.assertIn("read-only", body["result"]["content"][0]["text"])
        self.assertEqual(self.bridge.calls, [])


class BatchTests(_SpaceServer):
    def test_배치에서_메시지마다_스페이스가_갈린다(self):
        _code, body = self.post([
            self.call(1, "vinc_search", query="a"),
            self.call(2, "vinc_search", query="b", space=TEAM),
        ])
        self.assertEqual(len(body), 2)
        self.assertEqual(self.bridge.owners(), ["user:u1", f"team:{TEAM}"])

    def test_배치의_역할_게이트도_메시지마다_본다(self):
        self.role = "viewer"
        _code, body = self.post([
            self.call(1, "vinc_search", query="a"),
            self.call(2, "vinc_ingest", space=TEAM,
                      nodes=[{"id": "concept:x", "type": "concept"}]),
        ])
        self.assertIsInstance(body, list, body)
        self.assertEqual([item["id"] for item in body], [1, 2])
        by_id = {item["id"]: item for item in body}
        self.assertTrue((by_id[1].get("result") or {}).get("isError"), body)
        self.assertIn("not run: batch refused", by_id[1]["result"]["content"][0]["text"])
        self.assertTrue((by_id[2].get("result") or {}).get("isError"), body)
        self.assertIn("role 'viewer' may not call", by_id[2]["result"]["content"][0]["text"])
        self.assertEqual(self.bridge.calls, [])

    def test_한_메시지가_거절되면_전체가_안_돈다(self):
        self.post([
            self.call(1, "vinc_search", query="a"),
            self.call(2, "vinc_search", query="b", space=OTHER),
        ])
        self.assertEqual(self.bridge.calls, [])


class AddressStillWinsTests(_SpaceServer):

    def test_팀_주소에서는_personal_인자가_무시된다(self):
        self.post(self.call(1, "vinc_search", query="x", space="personal"),
                  path=f"/t/{TEAM}/mcp")
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])

    def test_팀_주소는_다른_팀_인자로도_못_옮긴다(self):
        self.post(self.call(1, "vinc_search", query="x", space=OTHER),
                  path=f"/t/{TEAM}/mcp")
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])


class WhereAmITests(unittest.TestCase):

    def test_로컬은_아무_말도_안_한다(self):
        from vinc_mcp.rpc import _where_am_i
        self.assertIsNone(_where_am_i(None))

    def test_팀_주소는_고정을_말한다(self):
        from vinc_mcp.rpc import _where_am_i
        txt = _where_am_i(f"team:{TEAM}")
        self.assertIn(TEAM, txt)
        self.assertIn("ignored", txt)

    def test_개인은_기본이_개인임을_말한다(self):
        from vinc_mcp import entitlement, rpc
        old = entitlement.list_spaces
        entitlement.list_spaces = lambda sub: [
            {"id": TEAM, "name": "Acme", "role": "editor"}]
        try:
            txt = rpc._where_am_i("user:u1")
        finally:
            entitlement.list_spaces = old
        self.assertIn("personal", txt)
        self.assertIn("`space`", txt)
        self.assertIn(TEAM, txt)
        self.assertIn("Acme", txt)

    def test_목록을_못_얻어도_문단은_나간다(self):
        from vinc_mcp import entitlement, rpc
        old = entitlement.list_spaces
        entitlement.list_spaces = lambda sub: None
        try:
            txt = rpc._where_am_i("user:u1")
        finally:
            entitlement.list_spaces = old
        self.assertIn("personal", txt)
        self.assertIn("could not be fetched", txt)


class ListSpacesShapeTests(unittest.TestCase):

    def _with_account(self, payload):
        import io
        from vinc_mcp import entitlement as E
        E._spaces_cache.clear()

        class _Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        old_open = E.hubhttp.urlopen
        old_seed, old_sign = E.account_link.hub_seed, E.account_link.sign
        E.account_link.hub_seed = lambda: b"\x00" * 32
        E.account_link.sign = lambda seed, typ, raw, sub=None: "assertion"
        E.hubhttp.urlopen = lambda req, timeout=None: _Resp(
            json.dumps(payload).encode())
        try:
            return E.list_spaces("u1")
        finally:
            E.hubhttp.urlopen = old_open
            E.account_link.hub_seed, E.account_link.sign = old_seed, old_sign
            E._spaces_cache.clear()

    def test_모양이_맞는_행만_담는다(self):
        rows = self._with_account({"spaces": [
            {"id": TEAM, "name": "Acme", "role": "editor"},
            {"id": OTHER, "role": "viewer"},
            {"id": "", "role": "admin"},
            {"id": TEAM},
            "not-a-dict",
        ]})
        self.assertEqual(rows, [{"id": TEAM, "name": "Acme", "role": "editor"},
                                {"id": OTHER, "name": "", "role": "viewer"}])

    def test_팀_등급은_계정이_실었을_때만_정규화해_담는다(self):
        rows = self._with_account({"spaces": [
            {"id": TEAM, "name": "Acme", "role": "editor", "plan": "team"},
            {"id": "t-gen", "name": "G", "role": "editor", "plan": "genius"},
            {"id": "t-prem", "name": "P", "role": "editor", "plan": "premium"},
            {"id": "t-cur", "name": "C", "role": "viewer", "plan": "curious"},
            {"id": OTHER, "name": "B", "role": "viewer"}]})
        self.assertEqual(rows, [
            {"id": TEAM, "name": "Acme", "role": "editor", "plan": "premium"},
            {"id": "t-gen", "name": "G", "role": "editor", "plan": "premium"},
            {"id": "t-prem", "name": "P", "role": "editor", "plan": "premium"},
            {"id": "t-cur", "name": "C", "role": "viewer", "plan": "free"},
            {"id": OTHER, "name": "B", "role": "viewer"}])

    def test_빈_목록과_못_물었다를_가른다(self):
        self.assertEqual(self._with_account({"spaces": []}), [])
        self.assertIsNone(self._with_account({"nope": 1}))


if __name__ == "__main__":
    unittest.main()
