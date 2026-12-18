# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import fragment as frag  # noqa: E402
from api import brief as brief_mod  # noqa: E402
from api import query as q  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from vinc_mcp import tools as mcp_tools  # noqa: E402

_DRIVER, _NAME = import_driver()


class ResolveTests(unittest.TestCase):

    def test_빈_결과는_none(self):
        self.assertEqual(q._brief_resolve("x", []), ("none", []))

    def test_제목이_질문과_같으면_그것이다(self):
        hits = [{"id": "concept:b", "title": "beta", "hit_tokens": 9, "title_tokens": 9},
                {"id": "concept:a", "title": "Alpha Core", "hit_tokens": 1,
                 "title_tokens": 1}]
        status, picked = q._brief_resolve("  alpha core  ", hits)
        self.assertEqual((status, picked[0]["id"]), ("resolved", "concept:a"))

    def test_토큰이_맞은_단독_후보는_확정이다(self):
        hits = [{"id": "concept:a", "title": "alpha", "hit_tokens": 1, "title_tokens": 1}]
        status, picked = q._brief_resolve("무엇이든", hits)
        self.assertEqual((status, picked[0]["id"]), ("resolved", "concept:a"))

    def test_토큰이_하나도_안_맞은_단독_후보는_되묻는다(self):
        hits = [{"id": "concept:a", "title": "alpha", "hit_tokens": 0, "title_tokens": 0,
                 "arms": ["semantic"]}]
        status, picked = q._brief_resolve("무엇이든", hits)
        self.assertEqual((status, [h["id"] for h in picked]), ("choose", ["concept:a"]))

    def test_같은_제목이_둘이면_되묻는다(self):
        hits = [{"id": "concept:doc.alpha", "title": "Alpha", "hit_tokens": 1,
                 "title_tokens": 1},
                {"id": "concept:alpha", "title": "alpha", "hit_tokens": 1,
                 "title_tokens": 1},
                {"id": "concept:beta", "title": "alpha beta", "hit_tokens": 1,
                 "title_tokens": 1}]
        status, picked = q._brief_resolve("alpha", hits)
        self.assertEqual(status, "choose")
        self.assertEqual([h["id"] for h in picked], ["concept:doc.alpha", "concept:alpha"])

    def test_동점이면_추측하지_않고_되묻는다(self):
        hits = [{"id": "concept:a", "title": "alpha core", "hit_tokens": 1,
                 "title_tokens": 1},
                {"id": "concept:b", "title": "alpha edge", "hit_tokens": 1,
                 "title_tokens": 1}]
        status, picked = q._brief_resolve("alpha", hits)
        self.assertEqual(status, "choose")
        self.assertEqual([h["id"] for h in picked], ["concept:a", "concept:b"])

    def test_토큰_하나_차이로는_확신하지_않는다(self):
        hits = [{"id": "concept:a", "title": "alpha core", "hit_tokens": 1,
                 "title_tokens": 1},
                {"id": "concept:b", "title": "alpha edge core", "hit_tokens": 2,
                 "title_tokens": 2}]
        self.assertEqual(q._brief_resolve("어느 alpha core 인가", hits)[0], "choose")

    def test_두_토큰_차로_이기면_확정이다(self):
        hits = [{"id": "concept:a", "title": "alpha core", "hit_tokens": 1,
                 "title_tokens": 1},
                {"id": "concept:b", "title": "alpha edge core deep", "hit_tokens": 3,
                 "title_tokens": 3}]
        status, picked = q._brief_resolve("어느 alpha core 인가", hits)
        self.assertEqual((status, picked[0]["id"]), ("resolved", "concept:b"))

    def test_여러_팔이_함께_올린_후보가_먼저다(self):
        hits = [{"id": "concept:a", "title": "가", "hit_tokens": 2, "title_tokens": 2,
                 "arms": ["title"]},
                {"id": "concept:b", "title": "나", "hit_tokens": 2, "title_tokens": 2,
                 "arms": ["semantic", "title"]}]
        self.assertEqual(q._brief_resolve("아무 질문", hits)[1][0]["id"], "concept:b")

    def test_그래프_팔만_올라오면_확정하지_않는다(self):
        hits = [{"id": "concept:a", "title": "가", "hit_tokens": 0, "title_tokens": 0},
                {"id": "concept:b", "title": "나", "hit_tokens": 0, "title_tokens": 0}]
        self.assertEqual(q._brief_resolve("아무 질문", hits)[0], "choose")

    def test_되묻는_후보는_다섯까지다(self):
        hits = [{"id": f"concept:{i}", "title": "t", "hit_tokens": 0, "title_tokens": 0}
                for i in range(9)]
        with mock.patch.dict(os.environ):
            os.environ.pop("VINC_BRIEF_EXPOSE", None)
            self.assertEqual(len(q._brief_resolve("q", hits)[1]), q._BRIEF_CANDIDATES)
        self.assertEqual(q._BRIEF_CANDIDATES, 5)


class ExposeFlagTests(unittest.TestCase):

    HITS = [{"id": f"concept:{i}", "title": "t", "hit_tokens": 0, "title_tokens": 0}
            for i in range(9)]

    def _n(self, value):
        with mock.patch.dict(os.environ):
            os.environ.pop("VINC_BRIEF_EXPOSE", None)
            if value is not None:
                os.environ["VINC_BRIEF_EXPOSE"] = value
            return len(q._brief_resolve("q", self.HITS)[1])

    def test_기본은_다섯이고_바꾸면_그만큼_싣는다(self):
        self.assertEqual(self._n(None), 5)
        self.assertEqual(self._n("3"), 3)

    def test_잘못된_값은_기본으로_읽는다(self):
        for bad in ("", "abc", "0", "-2"):
            self.assertEqual(self._n(bad), 5 if bad in ("", "abc") else 1, bad)


class BodyTests(unittest.TestCase):

    def test_one_liner_가_있으면_그것이다(self):
        b = q._brief_body({"one_liner": " 한 줄 ", "props": {"note": "무시"}})
        self.assertEqual((b["text"], b["src"]), ("한 줄", "one_liner"))

    def test_비면_props_로_내려간다(self):
        b = q._brief_body({"one_liner": "  ", "props": {"note": "카드 본문"}})
        self.assertEqual((b["text"], b["src"]), ("카드 본문", "props"))

    def test_이름없는_props_는_가장_긴_문장을_쓴다(self):
        b = q._brief_body({"props": {"zz": "짧다", "aa": "이것이 충분히 긴 문장이다."}})
        self.assertEqual((b["text"], b["src"]), ("이것이 충분히 긴 문장이다.", "props"))

    def test_문장이_아닌_props_값은_건너뛰고_발췌로_간다(self):
        ex = [{"excerpt": "발췌 문장.", "doc_title": "문서"}]
        for props in ({"zz": "가" * 13}, {"sealed_sha256": "9f86d081884c7d659a2feaa0"},
                      {"encoder": "intfloat/multilingual-e5-base int8 onnx, batch 16"},
                      {"note": "api/query.py:3420"}):
            with self.subTest(props=props):
                self.assertEqual(q._brief_body({"props": props, "excerpts": ex})["src"], "doc")

    def test_발췌도_없으면_제목이다(self):
        b = q._brief_body({"title": " 기록 제목은 주장이다 ", "props": {}, "excerpts": []})
        self.assertEqual((b["text"], b["src"], b["cite"]), ("기록 제목은 주장이다", "title", ""))

    def test_같은_길이면_키_이름으로_갈라_결정론이다(self):
        props = {"zz": "길이가 똑같은 문장 하나요", "aa": "길이가 똑같은 문장 하나요"}
        self.assertEqual(q._brief_body({"props": props})["text"],
                         q._brief_body({"props": dict(reversed(list(props.items())))})["text"])

    def test_마지막_폴백은_발췌이고_출처를_단다(self):
        b = q._brief_body({"props": {}, "excerpts": [
            {"excerpt": "  정본에서 인용한 문장.  ", "doc_title": "문서", "section": "§2"}]})
        self.assertEqual((b["text"], b["src"], b["cite"]),
                         ("정본에서 인용한 문장.", "doc", "문서 · §2"))

    def test_재료가_없으면_비었다고_말한다(self):
        b = q._brief_body({"props": {}, "excerpts": []})
        self.assertEqual((b["text"], b["src"]), ("", "none"))


class GroundsTests(unittest.TestCase):
    def test_노드_문서_관계_id_를_모아_정렬한다(self):
        g = q._brief_grounds("concept:a",
                             [{"doc_id": "d2"}, {"doc_id": "d1"}, {"doc_id": ""}],
                             [{"id": "record:r"}, {"id": ""}])
        self.assertEqual(g, ["concept:a", "d1", "d2", "record:r"])


class ShrinkTests(unittest.TestCase):

    def _fat(self):
        return {"kind": "brief", "status": "resolved",
                "excerpts": [{"doc_id": f"d{i}", "excerpt": "가" * 400} for i in range(20)],
                "links": {"items": [{"id": f"concept:{i}", "title": "나" * 100}
                                    for i in range(20)]},
                "grounds": [f"d{i}" for i in range(20)]}

    def test_발췌를_먼저_덜고_관계는_남긴다(self):
        out = mcp_tools._shrink_brief_result(self._fat(), 6000)
        self.assertIsNotNone(out)
        self.assertLess(len(out["excerpts"]), 20, "발췌가 하나도 안 줄었다")
        self.assertEqual(len(out["links"]["items"]), 20, "관계가 발췌보다 먼저 잘렸다")
        self.assertIn("shrunk to fit", out["note"])

    def test_발췌를_다_덜어도_모자라면_그때_관계를_던다(self):
        out = mcp_tools._shrink_brief_result(self._fat(), 1500)
        self.assertIsNotNone(out)
        self.assertEqual(out["excerpts"], [])
        self.assertLess(len(out["links"]["items"]), 20)

    def test_근거_id_는_잘려도_남는다(self):
        out = mcp_tools._shrink_brief_result(self._fat(), 6000)
        self.assertEqual(len(out["grounds"]), 20)

    def test_한_줄도_안_들어가면_거부한다(self):
        self.assertIsNone(mcp_tools._shrink_brief_result(self._fat(), 10))

    def test_등재되어_있다(self):
        self.assertIs(mcp_tools.SHRINKERS["vinc_brief"],
                      mcp_tools._shrink_brief_result)


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class QueryIdTests(unittest.TestCase):

    def test_한국어_슬러그를_통째로_잡고_ASCII_접두를_뒤에_둔다(self):
        self.assertEqual(q._brief_query_ids("concept:graph-md는-설명서가-아니다 는 뭔가"),
                         ["concept:graph-md는-설명서가-아니다", "concept:graph-md"])

    def test_한글로_시작하는_슬러그도_잡는다(self):
        self.assertEqual(q._brief_query_ids("concept:사과-나무 는?"), ["concept:사과-나무"])

    def test_끝의_마침표는_id_에_붙지_않는다(self):
        self.assertEqual(q._brief_query_ids("See concept:사과-나무."), ["concept:사과-나무"])
        self.assertEqual(q._brief_query_ids("See concept:alpha-core."), ["concept:alpha-core"])

    def test_조사가_붙은_ASCII_id_는_접두를_되물림_후보로_둔다(self):
        self.assertEqual(q._brief_query_ids("concept:alpha-core는 무엇인가"),
                         ["concept:alpha-core는", "concept:alpha-core"])


class BriefE2E(unittest.TestCase):
    OWNER = "user:a"

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:alpha-core", "type": "concept", "title": "alpha core",
             "domain": "eng", "one_liner": "The core of alpha."},
            {"id": "concept:alpha-edge", "type": "concept", "title": "alpha edge",
             "domain": "eng"},
            {"id": "record:note-card", "type": "record", "title": "A note",
             "props": {"note": "카드 본문은 props.note 에 있다."}},
        ], "edges": [
            {"from": "concept:alpha-edge", "to": "concept:alpha-core",
             "type": "relates_to", "evidence": "둘은 같은 계약을 공유한다.",
             "confidence": 0.5},
            {"from": "record:note-card", "to": "concept:alpha-core",
             "type": "relates_to", "evidence": "측정으로 확인했다."},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _brief(self, query, **kw):
        return q.brief(query, owner=self.OWNER, store=self.store, **kw)

    def test_한_번의_호출로_본문과_관계와_근거가_함께_온다(self):
        out = self._brief("alpha core")
        self.assertEqual(out["kind"], "brief")
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "concept:alpha-core")
        self.assertEqual(out["one_liner"], "The core of alpha.")
        self.assertEqual(out["body_src"], "one_liner")
        ids = {i["id"] for i in out["links"]["items"]}
        self.assertIn("concept:alpha-edge", ids)
        self.assertIn("record:note-card", ids)
        self.assertIn("concept:alpha-core", out["grounds"])
        self.assertIn("record:note-card", out["grounds"])

    def test_links_는_연결수를_직접_싣고_neighbors_와_같다(self):
        links = self._brief("alpha core")["links"]
        self.assertEqual(links["attached"], 1, "부착이 안 심겼으면 이 비교는 무의미하다")
        self.assertEqual(links["degree"], links["out"] + links["in"])
        self.assertEqual(links["total"], links["degree"] + links["attached"])
        self.assertGreater(links["total"], links["degree"],
                           "degree 가 연결수와 같아 보이면 이 검사가 결함을 못 잡는다")
        n = q.neighbors("concept:alpha-core", owner=self.OWNER, store=self.store)
        self.assertEqual(links["total"], n["count"],
                         "brief 와 neighbors 가 같은 노드를 두고 다른 수를 말한다")

    def test_근거_있는_관계가_앞에_선다(self):
        items = self._brief("alpha core")["links"]["items"]
        self.assertEqual(items[0]["id"], "concept:alpha-edge")
        self.assertTrue(items[0]["evidence"])

    def test_부착_레코드의_카드_본문이_실린다(self):
        items = self._brief("alpha core")["links"]["items"]
        note = {i["id"]: i["note"] for i in items}["record:note-card"]
        self.assertEqual(note, "카드 본문은 props.note 에 있다.")

    def test_비기면_되묻고_노드를_고르지_않는다(self):
        out = self._brief("alpha")
        self.assertEqual(out["status"], "choose")
        self.assertEqual({c["id"] for c in out["candidates"]},
                         {"concept:alpha-core", "concept:alpha-edge"})
        self.assertNotIn("node", out)

    def test_같은_제목이_둘이면_이름을_대도_되묻는다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:doc.alpha-core", "type": "concept", "title": "alpha core",
             "domain": "eng"}]}, store=self.store)
        out = self._brief("alpha core")
        self.assertEqual(out["status"], "choose", out.get("node"))
        self.assertNotIn("node", out)
        self.assertEqual({c["id"] for c in out["candidates"][:2]},
                         {"concept:alpha-core", "concept:doc.alpha-core"})
        self.assertIn("concept:alpha-edge", [c["id"] for c in out["candidates"]])

    def test_맞는_것이_없으면_없다고_말한다(self):
        out = self._brief("존재하지않는질문어휘")
        self.assertEqual(out["status"], "none")
        self.assertEqual(out["candidates"], [])

    def test_관계는_근거_문장까지_실어_인용할_수_있다(self):
        items = {i["id"]: i for i in self._brief("alpha core")["links"]["items"]}
        self.assertEqual(items["concept:alpha-edge"]["evidence_text"],
                         "둘은 같은 계약을 공유한다.")

    def test_화면_경로의_페이로드는_그대로다(self):
        ctx = q.node_context(owner=self.OWNER, node="concept:alpha-core",
                             store=self.store)
        self.assertTrue(ctx["links"]["items"], "관계가 없으면 이 검사는 공허하다")
        for it in ctx["links"]["items"]:
            self.assertNotIn("evidence_text", it)

    def test_남의_그래프는_보이지_않는다(self):
        out = q.brief("alpha core", owner="user:b", store=self.store)
        self.assertEqual(out["status"], "none")


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class BriefRecordE2E(unittest.TestCase):

    OWNER = "user:a"
    NOTE = "6 MCP 호출 중 유용은 3, 낭비가 3이었다."

    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {"MEMORY_STORE_BACKEND": "embedded",
                     "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")}.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:call-efficiency", "type": "concept",
             "title": "call efficiency", "domain": "mcp",
             "one_liner": "호출 수로 재는 효율."},
            {"id": "record:agent-test-card", "type": "record",
             "title": "agent test card", "domain": "mcp",
             "props": {"note": BriefRecordE2E.NOTE}},
            {"id": "record:cap-outweighs-depth", "type": "record", "domain": "ai",
             "title": "the 24-candidate cap costs 3.2x what the depth cutoff does"},
        ], "edges": [
            {"from": "record:agent-test-card", "to": "concept:call-efficiency",
             "type": "relates_to"},
        ]}, store=self.store)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _brief(self, query, **kw):
        return q.brief(query, owner=self.OWNER, store=self.store, **kw)

    def test_기록이_해소된다(self):
        out = self._brief("agent test card")
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertEqual(out["node"]["id"], "record:agent-test-card")
        self.assertEqual(out["node"]["kind"], "record")

    def test_기록의_카드_본문이_답으로_온다(self):
        out = self._brief("agent test card")
        self.assertEqual(out["one_liner"], self.NOTE)
        self.assertEqual(out["body_src"], "props")

    def test_제목만으로_답이_되는_기록도_한_번에_온다(self):
        out = self._brief("24-candidate cap costs what the depth cutoff does")
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertEqual(out["node"]["id"], "record:cap-outweighs-depth")
        self.assertIn("3.2x", out["node"]["title"])

    def test_기록도_자기_부착을_보여_준다(self):
        out = self._brief("agent test card")
        self.assertEqual([i["id"] for i in out["links"]["items"]],
                         ["concept:call-efficiency"])
        self.assertEqual(out["links"]["degree"], 1)
        self.assertIn("concept:call-efficiency", out["grounds"])

    def test_기록은_근거_없음이_사실이다(self):
        it = self._brief("agent test card")["links"]["items"][0]
        self.assertFalse(it["evidence"])
        self.assertEqual(it["evidence_text"], "")

    def test_안_열리는_1위는_건너뛰고_그_사실을_밝힌다(self):
        real, seen = q.node_context, []

        def flaky(*, node, **kw):
            seen.append(node)
            if node == "record:agent-test-card":
                return {"executed": False, "note": "unknown node: " + node}
            return real(node=node, **kw)

        brief_mod.node_context = flaky
        try:
            out = self._brief("agent test card call")
        finally:
            brief_mod.node_context = real
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertNotEqual(out["node"]["id"], "record:agent-test-card")
        self.assertEqual([f["id"] for f in out["fell_through"]],
                         ["record:agent-test-card"])
        self.assertIn("unknown node", out["fell_through"][0]["note"])

    def test_제목_언어가_다르면_id_로_맞아도_진다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:silent-truncation", "type": "concept",
             "title": "무음 절단", "domain": "mcp"},
            {"id": "record:embed-dim-split", "type": "record", "domain": "eng",
             "title": "the embedding dimension split is silent and connected to "
                      "the namespace change"},
        ]}, store=self.store)
        hits = {h["id"]: h for h in q.search(
            "What is silent truncation connected to?",
            owner=self.OWNER, store=self.store)["node_hits"]}
        self.assertEqual(hits["concept:silent-truncation"]["hit_tokens"],
                         hits["record:embed-dim-split"]["hit_tokens"])
        self.assertEqual(hits["concept:silent-truncation"]["title_tokens"], 0)
        self.assertEqual(hits["concept:silent-truncation"]["matched_in"], "id")

        out = self._brief("What is silent truncation connected to?")
        self.assertEqual(out["status"], "resolved")
        self.assertEqual(out["node"]["id"], "record:embed-dim-split")
        self.assertEqual(out.get("fell_through", []), [])

    def test_질문이_id_를_담고_있으면_랭킹을_거치지_않고_그_노드다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:silent-truncation", "type": "concept",
             "title": "무음 절단", "domain": "mcp"},
            {"id": "record:embed-dim-split", "type": "record", "domain": "eng",
             "title": "the embedding dimension split is silent and connected to "
                      "the namespace change"},
        ]}, store=self.store)
        out = self._brief("What is concept:silent-truncation connected to?")
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertEqual(out["node"]["id"], "concept:silent-truncation")
        self.assertEqual(out.get("resolved_via"), "id")
        self.assertEqual(out["node"]["kind"], "concept")
        self.assertIn("concept:silent-truncation", out["grounds"])

    def test_질문의_id_가_안_열리면_없다고_답하고_랭킹으로_가지_않는다(self):
        out = self._brief("concept:no-such-node agent test card")
        self.assertEqual(out["status"], "none", out.get("node"))
        self.assertNotIn("node", out)
        self.assertNotIn("resolved_via", out)
        self.assertNotIn("fell_through", out)
        self.assertEqual(out["candidates"], [])
        unread = out.get("unreadable", [])
        self.assertEqual([u["id"] for u in unread], ["concept:no-such-node"])
        self.assertIn("unknown node", unread[0]["note"])
        self.assertIn("unknown node", out["note"])

    def test_id_만_담은_질문도_없으면_none(self):
        out = self._brief("concept:does-not-exist-xyz")
        self.assertEqual(out["status"], "none")
        self.assertEqual([u["id"] for u in out["unreadable"]],
                         ["concept:does-not-exist-xyz"])

    def test_한국어_슬러그_id_는_잘리지_않고_그_노드를_연다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:graph-md", "type": "concept", "title": "graph md",
             "domain": "eng"},
            {"id": "concept:graph-md는-설명서가-아니다", "type": "concept",
             "title": "GRAPH.md는 설명서가 아니다", "domain": "eng"},
        ]}, store=self.store)
        out = self._brief("concept:graph-md는-설명서가-아니다 에 대해 알려줘")
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertEqual(out["node"]["id"], "concept:graph-md는-설명서가-아니다")
        self.assertEqual(out.get("resolved_via"), "id")
        self.assertEqual(out.get("fell_through", []), [])

    def test_조사가_붙은_id_는_접두로_열고_그_대체를_밝힌다(self):
        frag.merge_fragment({"owner": self.OWNER, "nodes": [
            {"id": "concept:graph-md", "type": "concept", "title": "graph md",
             "domain": "eng"},
        ]}, store=self.store)
        out = self._brief("concept:graph-md는 무엇인가")
        self.assertEqual(out["status"], "resolved", out.get("note"))
        self.assertEqual(out["node"]["id"], "concept:graph-md")
        self.assertEqual(out.get("resolved_via"), "id")
        self.assertEqual([f["id"] for f in out.get("fell_through", [])],
                         ["concept:graph-md는"])

    def test_아무것도_못_읽으면_읽지_못했다고_말한다(self):
        real = q.node_context
        brief_mod.node_context = lambda *, node, **kw: {"executed": False,
                                                "note": "unknown node: " + node}
        try:
            out = self._brief("agent test card call")
        finally:
            brief_mod.node_context = real
        self.assertEqual(out["status"], "none")
        self.assertTrue(out["unreadable"])
        self.assertIn("unknown node", out["note"])


_NS_DOC = """같은 검사 전부를 **PK 네임스페이싱을 켠 채** 다시 돈다.

조인 읽기는 search 가 준 id 를 node_context 에 다시 넣는다. 그 사이에서 물리 키와
논리 id 를 헷갈리면 상세가 통째로 빈 채 status 만 resolved 로 남는다 — 기본 스위트는
플래그가 꺼져 있어 초록으로 통과한다. 그래서 검사를 새로 쓰지 않고 있는 검사를 두
모드로 돌린다."""


def _namespaced(base):

    class _Ns(base):
        def setUp(self):
            self._pk_prev = os.environ.get("VINC_PK_NAMESPACED")
            os.environ["VINC_PK_NAMESPACED"] = "on"
            super().setUp()

        def tearDown(self):
            try:
                super().tearDown()
            finally:
                if self._pk_prev is None:
                    os.environ.pop("VINC_PK_NAMESPACED", None)
                else:
                    os.environ["VINC_PK_NAMESPACED"] = self._pk_prev

    _Ns.__name__ = _Ns.__qualname__ = base.__name__ + "UnderNamespacing"
    _Ns.__doc__ = _NS_DOC
    return _Ns


BriefUnderNamespacing = _namespaced(BriefE2E)


if __name__ == "__main__":
    unittest.main()

BriefRecordUnderNamespacing = _namespaced(BriefRecordE2E)
