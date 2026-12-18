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
from vinc_mcp import tools, viewurl  # noqa: E402

TEAM = "0198c0de-1111-7222-8333-444455556666"
OTHER = "0198c0de-2222-7333-8444-555566667777"


class ParseTests(unittest.TestCase):
    def test_쿼리에서_스페이스를_읽는다(self):
        self.assertEqual(viewurl.space_of(
            f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x"), TEAM)
        self.assertEqual(viewurl.space_of(
            "https://vincs.io/app/?space=personal#view/trace/concept:x"), "personal")
        self.assertEqual(viewurl.space_of(
            "http://tauri.localhost/?space=local#view/trace/concept:x"), "local")

    def test_대문자도_접는다(self):
        self.assertEqual(viewurl.space_of(
            f"https://vincs.io/app/?space={TEAM.upper()}#view"), TEAM)

    def test_스페이스가_없으면_빈_값이다(self):
        for url in ("#view/trace/concept:x", "https://vincs.io/app/#view/trace/concept:x",
                    "", None, "https://vincs.io/app/?other=1#view"):
            self.assertEqual(viewurl.space_of(url), "", repr(url))

    def test_해시_안의_물음표는_스페이스가_아니다(self):
        self.assertEqual(viewurl.space_of(f"#view/trace/concept:x?space={TEAM}"), "")

    def test_해시_해석은_스페이스와_무관하다(self):
        a = viewurl.parse(f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x/d2")
        b = viewurl.parse("#view/trace/concept:x/d2")
        self.assertEqual(a, b)


class _RecordingBridge:
    def __init__(self):
        self.owner = "user:local"
        self.calls = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, params, body))
        return {"kind": "graph", "executed": True}

    def owners(self):
        out = []
        for _m, _p, params, body in self.calls:
            src = body if isinstance(body, dict) and "owner" in body else (params or {})
            out.append(src.get("owner"))
        return out


class HubRoutingTests(unittest.TestCase):

    def setUp(self):
        self.bridge = _RecordingBridge()

        def verify(tok, team=None):
            if team is None:
                return {"owner": "user:u1", "plan": "pro", "scope": "full"}
            if team != TEAM:
                return None
            return {"owner": f"team:{team}", "plan": "team", "scope": "full",
                    "role": "editor", "member": "user:u1"}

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
    def graph(url, **extra):
        return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "vinc_graph", "arguments": {"url": url, **extra}}}

    def test_주소의_팀으로_간다(self):
        code, _ = self.post(self.graph(
            f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x/d1"))
        self.assertEqual(code, 200)
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])

    def test_personal_주소는_개인으로_간다(self):
        self.post(self.graph("https://vincs.io/app/?space=personal#view/trace/concept:x"))
        self.assertEqual(self.bridge.owners(), ["user:u1"])

    def test_스페이스_없는_구_주소는_종전대로_개인이다(self):
        self.post(self.graph("https://vincs.io/app/#view/trace/concept:x"))
        self.assertEqual(self.bridge.owners(), ["user:u1"])

    def test_비멤버_팀_주소는_인자와_같은_답으로_막힌다(self):
        _, by_url = self.post(self.graph(
            f"https://vincs.io/app/?space={OTHER}#view/trace/concept:x"))
        _, by_arg = self.post(self.graph("#view/trace/concept:x", space=OTHER))
        self.assertTrue(by_url["result"]["isError"])
        self.assertEqual(by_url["result"]["content"], by_arg["result"]["content"])
        self.assertEqual(self.bridge.calls, [])

    def test_명시_인자가_주소를_이긴다(self):
        self.post(self.graph(f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x",
                             space="personal"))
        self.assertEqual(self.bridge.owners(), ["user:u1"])

    def test_local_주소는_이유를_말하고_브리지를_안_부른다(self):
        _, got = self.post(self.graph(
            "http://tauri.localhost/?space=local#view/trace/concept:x"))
        self.assertTrue(got["result"]["isError"])
        self.assertIn("one device", got["result"]["content"][0]["text"])
        self.assertEqual(self.bridge.calls, [])

    def test_팀_주소로_붙은_세션은_주소가_이긴다(self):
        self.post(self.graph("https://vincs.io/app/?space=personal#view/trace/concept:x"),
                  path=f"/t/{TEAM}/mcp")
        self.assertEqual(self.bridge.owners(), [f"team:{TEAM}"])


class LocalProfileTests(unittest.TestCase):
    def setUp(self):
        self.bridge = _RecordingBridge()

    def test_계정_그래프_주소를_로컬에서_찾지_않는다(self):
        with self.assertRaises(ValueError) as cm:
            tools.call("vinc_graph",
                       {"url": f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x"},
                       self.bridge)
        self.assertIn("local mode", str(cm.exception))
        self.assertEqual(self.bridge.calls, [])

    def test_local_주소와_구_주소는_로컬에서_읽는다(self):
        for url in ("http://tauri.localhost/?space=local#view/trace/concept:x",
                    "#view/trace/concept:x"):
            tools.call("vinc_graph", {"url": url}, self.bridge)
        self.assertEqual(len(self.bridge.calls), 2)


class DocAddressTests(unittest.TestCase):
    def test_문서_주소는_다음_호출을_스페이스까지_적어_준다(self):
        run = next(t for t in tools.TOOLS if t["name"] == "vinc_graph")["run"]
        out = run({"url": f"https://vincs.io/app/?space={TEAM}#view/doc/vinc.spec.x",
                   "owner": "user:a"}, _RecordingBridge())
        self.assertFalse(out["executed"])
        self.assertIn(f"vinc_doc_get doc_id=vinc.spec.x space={TEAM}", out["note"])

    def test_개인_문서_주소에는_space_를_안_붙인다(self):
        run = next(t for t in tools.TOOLS if t["name"] == "vinc_graph")["run"]
        out = run({"url": "https://vincs.io/app/?space=personal#view/doc/vinc.spec.x",
                   "owner": "user:a"}, _RecordingBridge())
        self.assertTrue(out["note"].endswith("vinc_doc_get doc_id=vinc.spec.x"))


class CitationTests(unittest.TestCase):
    def test_커뮤니티_인용은_공개_커뮤니티_스페이스를_유지한다(self):
        owner = f"community:{TEAM}"
        for kind, ident in (("node", "concept:energy"), ("doc", f"page.{TEAM}.energy")):
            url = tools._cite_url(kind, ident, owner)
            self.assertEqual(viewurl.space_of(url), owner)
            parsed = viewurl.parse(url)
            self.assertEqual(parsed["seed"] if kind == "node" else parsed["doc"], ident)
            self.assertNotIn("space=personal", url)

    def test_팀에서_나간_인용은_팀_주소다(self):
        self.assertEqual(
            tools._cite_url("node", "concept:x", f"team:{TEAM}"),
            f"https://vincs.io/app/?space={TEAM}#view/trace/concept:x")

    def test_개인_인용은_personal_이다(self):
        self.assertEqual(tools._cite_url("doc", "vinc.spec.x", "user:u1"),
                         "https://vincs.io/app/?space=personal#view/doc/vinc.spec.x")

    def test_인용이_앱이_복사하는_주소와_같게_읽힌다(self):
        url = tools._cite_url("node", "concept:x", f"team:{TEAM}")
        self.assertEqual(viewurl.space_of(url), TEAM)
        self.assertEqual(viewurl.parse(url)["seed"], "concept:x")


APP = Path(__file__).resolve().parents[2] / "app" / "src"


class AppSourceTests(unittest.TestCase):

    def test_복사하는_주소에_스페이스가_실린다(self):
        src = (APP / "view-url.ts").read_text(encoding="utf-8")
        body = src[src.index("export function viewAddress"):]
        self.assertIn('"?space=" + enc(space)', body)
        self.assertLess(body.index('"?space="'), body.index("formatViewUrl(sel, opts)"))
        self.assertRegex(src, r"export function absoluteViewUrl\([^)]*\bspace: string\b")

    def test_view_url_ts_는_import_0_이다(self):
        src = (APP / "view-url.ts").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?m)^\s*import\s")

    def test_복사하는_자리가_전부_스페이스를_넘긴다(self):
        src = "".join((APP / "surfaces" / name).read_text(encoding="utf-8")
                      for name in ("view.ts", "view-cards.ts"))
        calls = src.count("absoluteViewUrl(")
        self.assertGreater(calls, 0)
        self.assertEqual(src.count("spaceName())"), calls,
                         "absoluteViewUrl 호출마다 spaceName() 을 넘겨야 한다")

    def test_스페이스_이름은_셋이다(self):
        src = (APP / "api-space.ts").read_text(encoding="utf-8")
        body = src[src.index("export function spaceName"):]
        body = body[:body.index("\n}\n")]
        for word in ('"local"', '"personal"', "cfg.team"):
            self.assertIn(word, body)

    def test_첫_화면_전에_주소의_스페이스를_연다(self):
        src = (APP / "main.ts").read_text(encoding="utf-8")
        self.assertLess(src.index("await adoptSpaceFromAddress()"), src.index("  route();"))
        self.assertLess(src.index("await adoptSpaceFromAddress()"),
                        src.index("mountLiveRefresh();"))

    def test_우리가_쓴_스페이스는_밖에서_온_링크로_읽지_않는다(self):
        src = (APP / "api-space.ts").read_text(encoding="utf-8")
        body = src[src.index("export async function adoptSpaceFromAddress"):]
        self.assertIn("raw !== mark", body)
        self.assertIn("sessionStorage", src[src.index("export function writeSpaceToAddress"):])


if __name__ == "__main__":
    unittest.main()
