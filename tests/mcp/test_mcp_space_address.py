# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import http_server as H  # noqa: E402
from vinc_mcp import tools  # noqa: E402

TEAM = "0198c0de-1111-7222-8333-444455556666"


class SplitSpaceTests(unittest.TestCase):

    def test_팀_주소를_가른다(self):
        self.assertEqual(H.split_space(f"/t/{TEAM}/mcp"), (TEAM, "/mcp"))

    def test_개인_주소는_그대로다(self):
        self.assertEqual(H.split_space("/mcp"), (None, "/mcp"))
        self.assertEqual(H.split_space("/health"), (None, "/health"))

    def test_대문자_uuid_는_접힌다(self):
        self.assertEqual(H.split_space(f"/t/{TEAM.upper()}/mcp"), (TEAM, "/mcp"))

    def test_모양이_틀리면_스페이스가_아니다(self):
        for bad in ("/t/not-a-uuid/mcp", "/t//mcp", "/t/123/mcp",
                    f"/t/{TEAM[:-1]}/mcp"):
            self.assertIsNone(H.split_space(bad)[0], bad)


class ToolTierTests(unittest.TestCase):

    def test_모든_도구에_등급이_있다(self):
        for t in tools.TOOLS:
            self.assertIn(tools.tool_tier(t["name"]), ("viewer", "editor", "admin"))

    def test_모르는_도구는_admin_이다(self):
        self.assertEqual(tools.tool_tier("vinc_brand_new"), "admin")
        self.assertFalse(tools.role_allows("editor", "vinc_brand_new"))

    def test_모르는_역할은_거부된다(self):
        for role in ("OWNER", "Admin", "", "owner", None):
            self.assertFalse(tools.role_allows(role, "vinc_search"), repr(role))

    def test_등급이_실제로_갈린다(self):
        self.assertTrue(tools.role_allows("viewer", "vinc_search"))
        self.assertFalse(tools.role_allows("viewer", "vinc_ingest"))
        self.assertTrue(tools.role_allows("editor", "vinc_ingest"))
        self.assertFalse(tools.role_allows("editor", "vinc_delete"))
        self.assertTrue(tools.role_allows("admin", "vinc_delete"))

    def test_op_로_매핑되는_도구는_기존_두_표와_어긋나지_않는다(self):
        import inspect
        import re
        route2op = {p: op for op, (_m, p) in H._PROXY_OPS.items()}
        checked = 0
        for spec in tools.TOOLS:
            try:
                src = inspect.getsource(spec["run"])
            except Exception:
                continue
            m = re.search(r'request\(\s*"(?:GET|POST)",\s*"(/[a-z0-9/\-]+)"', src)
            op = route2op.get(m.group(1)) if m else None
            if not op:
                continue
            checked += 1
            want = ("admin" if op in H._ADMIN_OPS
                    else "editor" if op in H._EDITOR_OPS else "viewer")
            self.assertEqual(tools.tool_tier(spec["name"]), want, f"{spec['name']}/{op}")
        self.assertGreaterEqual(checked, 15, "매핑이 통째로 실패하면 이 검사는 공허하다")


class _Bridge:

    def __init__(self):
        self.last = None
        self.owner = "user:local"

    def request(self, method, path, params=None, body=None, timeout=60):
        self.last = (method, path, params, body)
        return {"executed": True}


class ResolveAuthSpaceTests(unittest.TestCase):

    def _app(self, verify):
        return H.MCPHTTPApp(_Bridge(), static_token="S", verify_key=verify)

    def test_활성_멤버는_팀_owner_와_역할을_받는다(self):
        app = self._app(lambda tok, team=None: (
            {"owner": f"team:{team}", "plan": "team", "role": "editor",
             "member": "user:u1"} if team else {"owner": "user:u1", "plan": "pro"}))
        got = app.resolve_auth("Bearer vinc_sk_ok", TEAM)
        self.assertTrue(got["ok"])
        self.assertEqual(got["owner"], f"team:{TEAM}")
        self.assertEqual(got["role"], "editor")
        self.assertEqual(got["member"], "user:u1")

    def test_비멤버는_개인으로_떨어지지_않는다(self):
        app = self._app(lambda tok, team=None: (
            None if team else {"owner": "user:u1", "plan": "pro"}))
        got = app.resolve_auth("Bearer vinc_sk_ok", TEAM)
        self.assertFalse(got["ok"])
        self.assertIsNone(got["owner"])

    def test_팀_주소에_개인_owner_가_오면_거절한다(self):
        app = self._app(lambda tok, team=None: {"owner": "user:u1", "plan": "pro"})
        self.assertFalse(app.resolve_auth("Bearer vinc_sk_ok", TEAM)["ok"])

    def test_정적_토큰은_팀_주소를_못_쓴다(self):
        app = self._app(lambda tok, team=None: {"owner": f"team:{team}",
                                                "plan": "team", "role": "admin"})
        self.assertFalse(app.resolve_auth("Bearer S", TEAM)["ok"])

    def test_키도_oauth_도_아닌_토큰은_팀_주소를_못_쓴다(self):
        app = self._app(lambda tok, team=None: {"owner": f"team:{team}",
                                                "plan": "team", "role": "admin"})
        self.assertFalse(app.resolve_auth("Bearer some-random-token", TEAM)["ok"])

    def test_개인_경로는_그대로다(self):
        app = self._app(lambda tok, team=None: {"owner": "user:u1", "plan": "pro"})
        got = app.resolve_auth("Bearer vinc_sk_ok")
        self.assertTrue(got["ok"])
        self.assertEqual(got["owner"], "user:u1")
        self.assertNotIn("role", got)


class _Gate:

    def __init__(self, table):
        self.table = table
        self.issuer = "https://mcp.example"
        self.store = None

    def resolve(self, token):
        return self.table.get(token)

    def resource_metadata(self, resource_path="/mcp"):
        from vinc_mcp.oauth import OAuthGate
        return OAuthGate.resource_metadata(self, resource_path)


class OAuthSpaceTests(unittest.TestCase):

    TOKEN = "oauth-access-token"

    def _app(self, member, *, owner="user:u1"):
        gate = _Gate({self.TOKEN: {"owner": owner, "plan": "pro",
                                   "client_id": "c1"}})
        return H.MCPHTTPApp(_Bridge(), static_token="S", oauth=gate,
                            verify_key=lambda tok, team=None: None,
                            verify_member=member)

    def test_활성_멤버는_팀_owner_와_역할을_받는다(self):
        app = self._app(lambda sub, team: {"owner": f"team:{team}",
                                           "role": "editor",
                                           "member": f"user:{sub}"})
        got = app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)
        self.assertTrue(got["ok"])
        self.assertEqual(got["owner"], f"team:{TEAM}")
        self.assertEqual(got["role"], "editor")
        self.assertEqual(got["source"], "oauth")

    def test_계정에_묻는_것은_토큰의_사람과_그_팀이다(self):
        asked = []
        app = self._app(lambda sub, team: (asked.append((sub, team))
                                           or {"owner": f"team:{team}",
                                               "role": "viewer"}))
        app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)
        self.assertEqual(asked, [("u1", TEAM)])

    def test_비멤버는_개인으로_떨어지지_않는다(self):
        app = self._app(lambda sub, team: None)
        got = app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)
        self.assertFalse(got["ok"])
        self.assertIsNone(got["owner"])

    def test_계정이_개인_owner_를_줘도_받지_않는다(self):
        app = self._app(lambda sub, team: {"owner": "user:u1", "role": "admin"})
        self.assertFalse(app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)["ok"])

    def test_역할이_없으면_거절한다(self):
        for bad in ({"owner": f"team:{TEAM}"}, {"owner": f"team:{TEAM}", "role": ""}):
            app = self._app(lambda sub, team, r=bad: r)
            self.assertFalse(app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)["ok"], bad)

    def test_관리키_부트스트랩_토큰은_못_쓴다(self):
        app = self._app(lambda sub, team: {"owner": f"team:{team}", "role": "admin"},
                        owner=None)
        self.assertFalse(app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)["ok"])

    def test_모르는_토큰은_거절한다(self):
        app = self._app(lambda sub, team: {"owner": f"team:{team}", "role": "admin"})
        self.assertFalse(app.resolve_auth("Bearer nope", TEAM)["ok"])

    def test_verify_member_가_없으면_팀_oauth_만_닫힌다(self):
        gate = _Gate({self.TOKEN: {"owner": "user:u1", "plan": "pro"}})
        app = H.MCPHTTPApp(_Bridge(), static_token="S", oauth=gate,
                           verify_key=lambda tok, team=None: None)
        self.assertFalse(app.resolve_auth(f"Bearer {self.TOKEN}", TEAM)["ok"])
        self.assertTrue(app.resolve_auth(f"Bearer {self.TOKEN}")["ok"])

    def test_개인_oauth_는_바이트_그대로다(self):
        app = self._app(lambda sub, team: {"owner": f"team:{team}", "role": "admin"})
        got = app.resolve_auth(f"Bearer {self.TOKEN}")
        self.assertTrue(got["ok"])
        self.assertEqual(got["owner"], "user:u1")
        self.assertEqual(got["scope"], "full")
        self.assertNotIn("role", got)


class ResourceMetadataTests(unittest.TestCase):

    def _gate(self):
        from vinc_mcp.oauth import OAuthGate
        return OAuthGate("https://mcp.example", None)

    def test_개인_자원은_종전과_같다(self):
        self.assertEqual(self._gate().resource_metadata(),
                         {"resource": "https://mcp.example/mcp",
                          "authorization_servers": ["https://mcp.example"],
                          "scopes_supported": ["offline_access"]})

    def test_팀_자원은_자기_주소를_말한다(self):
        got = self._gate().resource_metadata(f"/t/{TEAM}/mcp")
        self.assertEqual(got["resource"], f"https://mcp.example/t/{TEAM}/mcp")

    def test_인가서버는_갈리지_않는다(self):
        g = self._gate()
        self.assertEqual(g.resource_metadata()["authorization_servers"],
                         g.resource_metadata(f"/t/{TEAM}/mcp")["authorization_servers"])
        self.assertEqual(g.as_metadata()["issuer"], "https://mcp.example")


class WellKnownRoutingTests(unittest.TestCase):

    def setUp(self):
        import json
        import threading
        import urllib.error
        import urllib.request
        from vinc_mcp.oauth import OAuthGate
        self._json, self._urlreq, self._urlerr = json, urllib.request, urllib.error
        gate = OAuthGate("https://mcp.example", None)
        app = H.MCPHTTPApp(_Bridge(), static_token="S", oauth=gate)
        self.httpd = H.make_server(app, "127.0.0.1", 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()

    def _get(self, path):
        try:
            with self._urlreq.urlopen(
                    f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
                return r.status, self._json.loads(r.read().decode())
        except self._urlerr.HTTPError as e:
            return e.code, self._json.loads(e.read().decode() or "{}")

    def test_루트_형태는_개인_자원이다(self):
        code, body = self._get("/.well-known/oauth-protected-resource")
        self.assertEqual(code, 200)
        self.assertEqual(body["resource"], "https://mcp.example/mcp")

    def test_경로_삽입형_개인(self):
        code, body = self._get("/.well-known/oauth-protected-resource/mcp")
        self.assertEqual(code, 200)
        self.assertEqual(body["resource"], "https://mcp.example/mcp")

    def test_경로_삽입형_팀은_자기_주소를_말한다(self):
        code, body = self._get(
            f"/.well-known/oauth-protected-resource/t/{TEAM}/mcp")
        self.assertEqual(code, 200)
        self.assertEqual(body["resource"], f"https://mcp.example/t/{TEAM}/mcp")

    def test_모르는_자원은_404_다(self):
        for bad in ("/.well-known/oauth-protected-resource/nope",
                    f"/.well-known/oauth-protected-resource/t/{TEAM}/other",
                    "/.well-known/oauth-protected-resource/t/not-a-uuid/mcp"):
            code, _ = self._get(bad)
            self.assertEqual(code, 404, bad)

    def test_인가서버_문서는_경로를_안_탄다(self):
        code, body = self._get("/.well-known/oauth-authorization-server")
        self.assertEqual(code, 200)
        self.assertEqual(body["issuer"], "https://mcp.example")


class VerifyKeyCacheTests(unittest.TestCase):

    def test_개인과_팀이_같은_캐시_칸을_쓰지_않는다(self):
        from vinc_mcp import entitlement
        calls: list = []

        class _Resp:
            def __init__(self, body):
                self._b = body
            def read(self):
                import json
                return json.dumps(self._b).encode()
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            import json
            body = json.loads(req.data.decode())
            calls.append(body.get("team"))
            if body.get("team"):
                return _Resp({"sub": "u1", "plan": "team",
                              "graph_owner": f"team:{body['team']}", "role": "viewer", "key_space": body["team"]})
            return _Resp({"sub": "u1", "plan": "pro"})

        real_open, real_seed = entitlement.hubhttp.urlopen, entitlement.account_link.hub_seed
        entitlement._cache.clear()
        try:
            entitlement.hubhttp.urlopen = fake_urlopen
            entitlement.account_link.hub_seed = lambda: b"\x01" * 32
            a = entitlement.verify_key("vinc_sk_x")
            b = entitlement.verify_key("vinc_sk_team_x", TEAM)
            self.assertEqual(len(calls), 2, "팀 질문이 개인 캐시에 먹히면 안 된다")
            self.assertEqual(a["owner"], "user:u1")
            self.assertEqual(b["owner"], f"team:{TEAM}")
            self.assertEqual(b["role"], "viewer")
        finally:
            entitlement.hubhttp.urlopen = real_open
            entitlement.account_link.hub_seed = real_seed
            entitlement._cache.clear()


if __name__ == "__main__":
    unittest.main()
