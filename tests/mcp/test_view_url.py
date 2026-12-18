# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from vinc_mcp import viewurl  # noqa: E402
from vinc_mcp.tools import TOOLS  # noqa: E402

APP = Path(__file__).resolve().parents[2] / "app"
TABLE = json.loads((APP / "tests" / "fixtures" / "view-url-table.json").read_text(encoding="utf-8"))
ROW_KEYS = ("kind", "scope", "node", "doc", "ids", "depth")


def normalized(got: dict) -> dict:
    kind = "read" if got["kind"] == "node" and got["doc"] else got["kind"]
    return {"kind": kind, "scope": got["domains"], "node": got["seed"], "doc": got["doc"],
            "ids": got["ids"], "depth": got["depth"]}


class GrammarTests(unittest.TestCase):
    def test_문법의_모든_형태를_받는다(self):
        for form in viewurl.GRAMMAR:
            with self.subTest(form=form):
                self.assertNotEqual(viewurl.parse(form)["kind"], "none", form)

    def test_전체_URL_도_해시_조각도_받는다(self):
        whole = viewurl.parse("https://vincs.io/app/index.html#view/trace/concept:x/d2")
        frag = viewurl.parse("#view/trace/concept:x/d2")
        self.assertEqual(whole, frag)
        self.assertEqual(whole["seed"], "concept:x")
        self.assertEqual(whole["depth"], 2)

    def test_관점은_읽고_버린다(self):
        a = viewurl.parse("#view/trace/concept:x/d2/as/timeline")
        b = viewurl.parse("#view/trace/concept:x/d2")
        self.assertEqual(a, b)

    def test_깊이는_꼬리에_붙고_구_클라이언트가_무시한다(self):
        self.assertEqual(viewurl.parse("#view/vinc/eng/d3")["depth"], 3)
        self.assertEqual(viewurl.parse("#view/vinc/eng/3")["domains"],
                         ["vinc/eng/3"])

    def test_슬래시가_든_주제가_쪼개지지_않는다(self):
        self.assertEqual(viewurl.parse("#view/vinc/engineering")["domains"],
                         ["vinc/engineering"])

    def test_쉼표로_여러_주제(self):
        self.assertEqual(
            viewurl.parse("#view/vinc/engineering,vinc/design")["domains"],
            ["vinc/engineering", "vinc/design"])

    def test_모르는_표면은_none_이다(self):
        self.assertEqual(viewurl.parse("#packs/x")["kind"], "none")

    def test_URL_이_아니면_none(self):
        for junk in ("", "나는 URL 이 아니다", "https://vincs.io/", "#search/x", None):
            self.assertEqual(viewurl.parse(junk)["kind"], "none", repr(junk))

    def test_새_키워드는_반드시_예약어_목록에_있다(self):
        for kw in ("trace", "ids", "doc"):
            self.assertIn(kw, viewurl._KEYWORDS)
            self.assertNotEqual(viewurl.parse(f"#view/{kw}/x")["kind"], "domains", kw)


class _Bridge:

    def __init__(self):
        self.last = None

    def request(self, method, path, params=None, **kw):
        self.last = (method, path, dict(params or {}))
        return {"kind": "graph", "executed": True, "seed": (params or {}).get("seed")}

    owner = "user:a"


class GraphUrlArgumentTests(unittest.TestCase):
    def setUp(self):
        self.run = next(t for t in TOOLS if t["name"] == "vinc_graph")["run"]
        self.bridge = _Bridge()

    def test_url_에서_시드와_깊이를_읽는다(self):
        self.run({"url": "#view/trace/concept:x/d3", "owner": "user:a"}, self.bridge)
        self.assertEqual(self.bridge.last[2]["seed"], "concept:x")
        self.assertEqual(self.bridge.last[2]["depth"], 3)

    def test_명시_인자가_url_을_이긴다(self):
        self.run({"url": "#view/trace/concept:x/d3", "seed_id": "concept:y",
                  "depth": 1, "owner": "user:a"}, self.bridge)
        self.assertEqual(self.bridge.last[2]["seed"], "concept:y")
        self.assertEqual(self.bridge.last[2]["depth"], 1)

    def test_url_로_왔다는_것을_밝힌다(self):
        out = self.run({"url": "#view/trace/concept:x", "owner": "user:a"}, self.bridge)
        self.assertEqual(out.get("from_url"), "concept:x")

    def test_노드가_아닌_선택은_거절하고_이유를_말한다(self):
        for url, word in (("#view/vinc/engineering", "domains"),
                          ("#view/doc/d4ab94561078498e3", "doc")):
            b = _Bridge()
            out = self.run({"url": url, "owner": "user:a"}, b)
            self.assertFalse(out["executed"], url)
            self.assertIn(word, out["note"])
            self.assertIsNone(b.last, "거절했으면 브리지를 부르면 안 된다")

    def test_임의_선택은_첫_개를_쓰되_말한다(self):
        out = self.run({"url": "#view/ids/concept:a,record:b", "owner": "user:a"},
                       self.bridge)
        self.assertEqual(self.bridge.last[2]["seed"], "concept:a")
        self.assertEqual(out.get("from_url"), "concept:a")

    def test_둘_다_없으면_거절한다(self):
        b = _Bridge()
        out = self.run({"owner": "user:a"}, b)
        self.assertFalse(out["executed"])
        self.assertIsNone(b.last)

    def test_읽을_수_없는_url_은_거절한다(self):
        b = _Bridge()
        out = self.run({"url": "https://example.com/", "owner": "user:a"}, b)
        self.assertFalse(out["executed"])
        self.assertIsNone(b.last)


class SchemaTests(unittest.TestCase):
    def test_seed_id_가_더는_필수가_아니고_url_이_선언돼_있다(self):
        spec = next(t for t in TOOLS if t["name"] == "vinc_graph")
        props = spec["inputSchema"]["properties"]
        self.assertIn("url", props)
        self.assertTrue(props["url"].get("description"))
        self.assertNotIn("required", spec["inputSchema"])


class ScopedAddressTests(unittest.TestCase):
    def test_공유_표의_모든_줄을_앱과_같게_읽는다(self):
        self.assertGreater(len(TABLE), 40)
        for row in TABLE:
            with self.subTest(url=row["url"]):
                self.assertEqual(normalized(viewurl.parse(row["url"])),
                                 {key: row[key] for key in ROW_KEYS})

    def test_문법의_모든_형태가_공유_표에_있다(self):
        urls = {row["url"] for row in TABLE}
        for form in viewurl.GRAMMAR:
            with self.subTest(form=form):
                self.assertIn(form, urls)

    def test_예약어_목록이_앱과_같다(self):
        source = (APP / "src" / "view-url.ts").read_text(encoding="utf-8")
        found = re.search(r"export const KEYWORDS = \[([^\]]*)\] as const;", source)
        self.assertIsNotNone(found)
        self.assertEqual(tuple(re.findall(r'"([^"]+)"', found.group(1))), viewurl._KEYWORDS)

    def test_read_도_예약어다(self):
        self.assertIn("read", viewurl._KEYWORDS)
        self.assertNotEqual(viewurl.parse("#view/read/x")["kind"], "domains")

    def test_read_는_노드와_문서를_읽는다(self):
        both = viewurl.parse("#view/read/concept:x/vinc.spec.dataplane")
        self.assertEqual((both["kind"], both["seed"], both["doc"], both["domains"]),
                         ("node", "concept:x", "vinc.spec.dataplane", []))
        only = viewurl.parse("#view/read/concept:x")
        self.assertEqual((only["kind"], only["seed"], only["doc"]), ("node", "concept:x", ""))
        self.assertEqual(viewurl.parse("#view/read/concept:x/d3")["depth"], 3)
        self.assertEqual(viewurl.parse("#view/read")["kind"], "none")

    def test_범위와_대상을_함께_읽는다(self):
        node = viewurl.parse("#view/vinc%2Fengineering/trace/concept%3Ax/d2/as/timeline")
        self.assertEqual((node["kind"], node["seed"], node["domains"], node["depth"]),
                         ("node", "concept:x", ["vinc/engineering"], 2))
        doc = viewurl.parse("#view/vinc/engineering/doc/vinc.spec.dataplane")
        self.assertEqual((doc["kind"], doc["doc"], doc["domains"]),
                         ("doc", "vinc.spec.dataplane", ["vinc/engineering"]))
        read = viewurl.parse("#view/a,b/read/concept:x/vinc.spec.dataplane")
        self.assertEqual((read["kind"], read["seed"], read["doc"], read["domains"]),
                         ("node", "concept:x", "vinc.spec.dataplane", ["a", "b"]))
        korean = viewurl.parse("#view/%ED%95%9C%EA%B8%80%2F%EC%A3%BC%EC%A0%9C/trace/concept%3A%ED%95%9C")
        self.assertEqual((korean["seed"], korean["domains"]), ("concept:한", ["한글/주제"]))

    def test_경계가_맞는_첫_예약어가_범위를_끊는다(self):
        got = viewurl.parse("#view/a/trace/doc/x")
        self.assertEqual((got["kind"], got["doc"], got["domains"]), ("doc", "x", ["a/trace"]))
        got = viewurl.parse("#view/a/read/read/d")
        self.assertEqual((got["kind"], got["seed"], got["doc"], got["domains"]), ("node", "read", "d", ["a"]))

    def test_경계가_안_맞으면_옛_규칙대로_주제_목록이다(self):
        for url, topic in (("#view/vinc/engineering", "vinc/engineering"),
                           ("#view/a/trace", "a/trace"),
                           ("#view/a/doc", "a/doc"),
                           ("#view/a/read", "a/read"),
                           ("#view/a/trace/x/y", "a/trace/x/y"),
                           ("#view/a/read/n/d/e", "a/read/n/d/e"),
                           ("#view/a/trace/", "a/trace/"),
                           ("#view//trace/x", "/trace/x"),
                           ("#view/vinc/eng/3", "vinc/eng/3")):
            with self.subTest(url=url):
                got = viewurl.parse(url)
                self.assertEqual((got["kind"], got["domains"], got["seed"], got["doc"]),
                                 ("domains", [topic], "", ""))

    def test_첫_세그먼트가_예약어면_옛_형태다(self):
        for url, kind in (("#view/trace/doc/x", "node"), ("#view/doc/trace/x", "doc"),
                          ("#view/ids/read/doc", "ids")):
            with self.subTest(url=url):
                self.assertEqual(viewurl.parse(url)["kind"], kind)
        self.assertEqual(viewurl.parse("#view/trace/doc/x")["seed"], "doc")
        self.assertEqual(viewurl.parse("#view/doc/trace/x")["doc"], "trace")

    def test_범위는_옛_모양을_안_바꾼다(self):
        got = viewurl.parse("#view/trace/concept:x/d2")
        self.assertEqual(got, {"kind": "node", "seed": "concept:x", "depth": 2,
                               "domains": [], "ids": [], "doc": ""})


class GraphScopedUrlTests(unittest.TestCase):
    def setUp(self):
        self.run = next(t for t in TOOLS if t["name"] == "vinc_graph")["run"]
        self.bridge = _Bridge()

    def test_범위가_붙은_trace_주소의_시드를_읽는다(self):
        out = self.run({"url": "#view/vinc%2Fengineering/trace/concept:x/d3", "owner": "user:a"},
                       self.bridge)
        self.assertEqual(self.bridge.last[2]["seed"], "concept:x")
        self.assertEqual(self.bridge.last[2]["depth"], 3)
        self.assertEqual(out.get("from_url"), "concept:x")

    def test_전체_주소의_범위_trace_도_읽는다(self):
        self.run({"url": "https://vincs.io/app/?space=personal#view/%ED%95%9C%EA%B8%80/trace/concept%3Ax",
                  "owner": "user:a"}, self.bridge)
        self.assertEqual(self.bridge.last[2]["seed"], "concept:x")

    def test_read_주소는_노드를_시드로_쓴다(self):
        for url in ("#view/read/concept:x/vinc.spec.dataplane",
                    "#view/read/concept:x",
                    "#view/vinc/engineering/read/concept:x/vinc.spec.dataplane"):
            with self.subTest(url=url):
                b = _Bridge()
                self.run({"url": url, "owner": "user:a"}, b)
                self.assertEqual(b.last[2]["seed"], "concept:x")

    def test_범위가_붙은_문서는_거절하고_이유를_말한다(self):
        b = _Bridge()
        out = self.run({"url": "#view/vinc/engineering/doc/vinc.spec.dataplane", "owner": "user:a"}, b)
        self.assertFalse(out["executed"])
        self.assertIn("doc", out["note"])
        self.assertIn("doc_id=vinc.spec.dataplane", out["note"])
        self.assertIsNone(b.last)

    def test_범위만_있는_주소는_여전히_거절한다(self):
        b = _Bridge()
        out = self.run({"url": "#view/vinc/engineering/trace", "owner": "user:a"}, b)
        self.assertFalse(out["executed"])
        self.assertIn("domains", out["note"])
        self.assertIsNone(b.last)


if __name__ == "__main__":
    unittest.main()
