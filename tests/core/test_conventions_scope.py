# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import server as sv  # noqa: E402


class OwnerScopeTests(unittest.TestCase):
    def test_세_값이_갈린다(self):
        self.assertEqual(sv._owner_scope("user:019fae48-cc62-7984-b2b0-1698f4de55d4"),
                         "personal")
        self.assertEqual(sv._owner_scope("team:0198c0de-0000-7000-8000-000000000000"),
                         "team")
        for empty in (None, ""):
            self.assertEqual(sv._owner_scope(empty), "unscoped")

    def test_owner_없음과_개인을_구분한다(self):
        self.assertNotEqual(sv._owner_scope(None), sv._owner_scope("user:x"))


class ScopeAgreementTests(unittest.TestCase):

    SAMPLES = ("tenant:local", "user:local", "user:019fae48-cc62-7984-b2b0-1698f4de55d4",
               "team:0198c0de-1111-7222-8333-444455556666",
               "community:0191f0aa-3333-7abc-8def-0123456789ab", "", None)

    def test_두_사본이_같은_값을_낸다(self):
        from vinc_mcp.tools import owner_scope
        for owner in self.SAMPLES:
            self.assertEqual(sv._owner_scope(owner), owner_scope(owner), owner)

    def test_로컬_기본_소유자는_unscoped(self):
        from vinc_mcp.bridge import DEFAULT_OWNER
        from vinc_mcp.tools import owner_scope
        self.assertEqual(DEFAULT_OWNER, "tenant:local")
        self.assertEqual(sv._owner_scope(DEFAULT_OWNER), "unscoped")
        self.assertEqual(owner_scope(DEFAULT_OWNER), "unscoped")

    def test_whoami_가_로컬_소유자를_unscoped_로_답한다(self):
        from vinc_mcp import tools

        class _Bridge:
            owner = "tenant:local"

            def request(self, *a, **k):
                raise AssertionError("whoami 는 그래프를 읽지 않는다")

        out = tools.call("vinc_whoami", {}, _Bridge())
        self.assertEqual((out["owner"], out["scope"], out["spaces_source"]),
                         ("tenant:local", "unscoped", "not_applicable"))
        self.assertNotIn("spaces", out)


class TeamPrefixMirrorTests(unittest.TestCase):

    def test_사이드카_접두가_허브_정규식과_같은_것을_가리킨다(self):
        from vinc_mcp.http_server import _TEAM_OWNER_RE
        sample = "team:0198c0de-1111-7222-8333-444455556666"
        self.assertTrue(_TEAM_OWNER_RE.fullmatch(sample), "표본이 정본을 통과해야 한다")
        self.assertTrue(sample.startswith(sv._TEAM_OWNER_PREFIX))
        self.assertEqual(sv._owner_scope(sample), "team")

    def test_개인_owner_는_허브_정규식도_거부한다(self):
        from vinc_mcp.http_server import _TEAM_OWNER_RE
        personal = "user:0198c0de-1111-7222-8333-444455556666"
        self.assertIsNone(_TEAM_OWNER_RE.fullmatch(personal))
        self.assertEqual(sv._owner_scope(personal), "personal")


class ConventionsContractTests(unittest.TestCase):
    def test_설명이_돌려주는_필드를_말한다(self):
        from vinc_mcp.tools import TOOLS
        d = next(t for t in TOOLS if t["name"] == "vinc_conventions")["reference"]
        for field in ("`owner`", "`scope`"):
            self.assertIn(field, d, field)

    def test_설명이_팀에_닿는_주소를_말한다(self):
        from vinc_mcp.tools import TOOLS
        d = next(t for t in TOOLS if t["name"] == "vinc_conventions")["reference"]
        self.assertIn("team", d)
        self.assertIn("/t/<team-uuid>/mcp", d)
        self.assertNotIn("web app", d)

    def test_whoami_가_생겼고_첫_문은_여전히_말한다(self):
        from vinc_mcp.tools import TOOLS
        who = [t for t in TOOLS if t["name"] == "vinc_whoami"]
        self.assertEqual(len(who), 1, "스페이스 목록을 받을 자리가 있어야 한다")
        conv = next(t for t in TOOLS if t["name"] == "vinc_conventions")["reference"]
        for field in ("`owner`", "`scope`"):
            self.assertIn(field, conv, "첫 문이 신원을 계속 실어야 한다: " + field)
        self.assertEqual(len(TOOLS), 55)

    def test_whoami_는_조회_전용이라_열람자도_부른다(self):
        from vinc_mcp.tools import tool_tier, role_allows
        self.assertEqual(tool_tier("vinc_whoami"), "viewer")
        self.assertTrue(role_allows("viewer", "vinc_whoami"))


_DRIVER = None
try:
    from store.embedded_backend import import_driver
    _DRIVER, _ = import_driver()
except Exception:
    pass


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class ConventionsResponseE2E(unittest.TestCase):

    def setUp(self):
        import os
        import tempfile
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(tempfile.mkdtemp(), "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        self.app = sv.VincApp(store=self.store)

    def tearDown(self):
        import os
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _scope(self, owner):
        code, res = self.app.read_conventions({"owner": owner} if owner else {})
        self.assertEqual(code, 200, res)
        return res["source"], res.get("scope"), res.get("owner")

    def test_기본_템플릿_분기가_scope_를_싣는다(self):
        self.assertEqual(self._scope("user:a"), ("default", "personal", "user:a"))
        self.assertEqual(self._scope("team:0198c0de-1111-7222-8333-444455556666")[1],
                         "team")
        self.assertEqual(self._scope(None), ("default", "unscoped", ""))
        self.assertEqual(self._scope("tenant:local"), ("default", "unscoped", "tenant:local"))

    def test_저장본_분기도_scope_를_싣는다(self):
        from api import docstore, graphmd
        body = "\n".join(["# GRAPH.md", "", "## Node kinds",
                          "- Concept: one idea.", ""])
        docstore.put_doc(self.store, text=body,
                         doc_id=graphmd.conventions_doc_id("user:a"),
                         owner="user:a", title="GRAPH.md")
        source, scope, owner = self._scope("user:a")
        self.assertEqual((source, scope, owner), ("doc", "personal", "user:a"))

    def test_메서드가_클래스에_붙어_있다(self):
        for name in ("read_conventions", "read_nav_tree", "read_diagnose"):
            self.assertTrue(hasattr(sv.VincApp, name), name)


if __name__ == "__main__":
    unittest.main()
