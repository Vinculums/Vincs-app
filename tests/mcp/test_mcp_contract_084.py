# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds           # noqa: E402
from api import fragment as frag         # noqa: E402
from api import graphmd                  # noqa: E402
from api import query as q               # noqa: E402
from api.server import VincApp           # noqa: E402
from vinc_mcp.rpc import _tool_specs     # noqa: E402

SERVED = {t["name"]: t for t in _tool_specs()}
from vinc_mcp.tools import HOST_TOOLS, TOOLS  # noqa: E402
REF = {t["name"]: t["reference"] for t in TOOLS + HOST_TOOLS}

OWNER = "user:w2"


def _fresh_store():
    keys = ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR", "MEMORY_EMBEDDING_MODEL")
    keep = {k: os.environ.get(k) for k in keys}
    os.environ["MEMORY_STORE_BACKEND"] = "embedded"
    os.environ["MEMORY_DATA_DIR"] = os.path.join(tempfile.mkdtemp(), "store")
    os.environ["MEMORY_EMBEDDING_MODEL"] = "local-en"
    from store.backend import open_store
    from store.config import load_config
    cfg = load_config()
    store = open_store(cfg)
    store.provision(dim=cfg.embedding_dim)
    return store, cfg, keep


def _restore(keep):
    for k, v in keep.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


class NeighborsBothEnds(unittest.TestCase):
    def setUp(self):
        self.store, self.cfg, self._keep = _fresh_store()
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:view", "type": "concept", "title": "View",
                 "domain": "vinc/design"},
                {"id": "concept:billing", "type": "concept", "title": "Billing",
                 "domain": "vinc/product"},
                {"id": "record:memo", "type": "record", "title": "Memo",
                 "domain": "vinc/design"},
                {"id": "episode:s1", "type": "episode", "title": "Session 1",
                 "domain": "vinc/design", "date": "2026-08-22"},
                {"id": "bridge:b1", "type": "bridge", "title": "Bridge one"},
            ],
            "edges": [
                {"from": "record:memo", "to": "concept:view", "type": "relates_to"},
                {"from": "episode:s1", "to": "concept:view", "type": "about"},
                {"from": "bridge:b1", "to": "concept:view", "type": "connects_via"},
                {"from": "bridge:b1", "to": "concept:billing", "type": "connects_via"},
            ],
        }, store=self.store)
        self.assertFalse(res.get("warnings"), res.get("warnings"))

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def _n(self, node):
        return q.neighbors(node, owner=OWNER, cfg=self.cfg, store=self.store)

    def test_개념_시드는_종전대로_부착을_본다(self):
        got = self._n("concept:view")
        self.assertTrue(got["found"], got)
        self.assertEqual(got["by_rel"].get("ATTACHES_TO"), 1, got)
        self.assertEqual(got["by_rel"].get("ABOUT"), 1, got)
        self.assertEqual(got["by_rel"].get("CONNECTS"), 1, got)

    def test_기록_시드가_붙어_있는_개념을_돌려준다(self):
        got = self._n("record:memo")
        self.assertTrue(got["found"], got)
        self.assertEqual([(n["rel"], n["id"]) for n in got["neighbors"]],
                         [("ATTACHES_TO", "concept:view")], got)
        self.assertEqual(got["neighbors"][0]["title"], "View",
                         "제목이 안 실리면 상류는 id 만 보고 다음 홉을 고른다")

    def test_사건_시드가_ABOUT_대상을_돌려준다(self):
        got = self._n("episode:s1")
        self.assertEqual([(n["rel"], n["id"]) for n in got["neighbors"]],
                         [("ABOUT", "concept:view")], got)

    def test_다리_시드가_잇는_양쪽을_돌려준다(self):
        got = self._n("bridge:b1")
        self.assertEqual(sorted(n["id"] for n in got["neighbors"]),
                         ["concept:billing", "concept:view"], got)

    def test_관계가_정말_없을_때만_빈다(self):
        frag.merge_fragment({"owner": OWNER,
                             "nodes": [{"id": "record:lonely", "type": "record",
                                        "title": "Lonely"}]}, store=self.store)
        got = self._n("record:lonely")
        self.assertEqual(got["count"], 0, got)
        self.assertTrue(got["found"], "있는 노드를 없다고 하면 안 된다")

    def test_남의_부착은_스코프_밖이다(self):
        frag.merge_fragment({
            "owner": "user:other",
            "nodes": [{"id": "record:theirs", "type": "record", "title": "Theirs"},
                      {"id": "concept:theirs", "type": "concept", "title": "Theirs"}],
            "edges": [{"from": "record:theirs", "to": "concept:theirs",
                       "type": "relates_to"}],
        }, store=self.store)
        self.assertEqual(self._n("record:theirs")["count"], 0,
                         "역방향 플랜이 owner 스코프를 안 걸었다(SEC-1)")

    def test_설명이_양방향을_말한다(self):
        desc = REF["vinc_neighbors"]
        self.assertIn("BOTH ends", desc)
        for word in ("record", "episode", "bridge"):
            self.assertIn(word, desc, f"{word} 시드가 된다는 말이 없다")


class ConventionsAreRecomputed(unittest.TestCase):
    def setUp(self):
        self.store, self.cfg, self._keep = _fresh_store()
        self.app = VincApp(self.cfg, store=self.store)
        frag.merge_fragment({
            "owner": OWNER,
            "nodes": [{"id": "concept:a", "type": "concept", "title": "A",
                       "domain": "design"}],
        }, store=self.store)
        built = graphmd.build(self.store, owner=OWNER,
                              day="2026-01-01")
        self.assertIn("design", built["text"])
        ds.put_doc(self.store, owner=OWNER, text=built["text"],
                   doc_id=graphmd.conventions_doc_id(OWNER), title="GRAPH.md",
                   origin=graphmd.CONVENTIONS_ORIGIN)

    def tearDown(self):
        self.app.jobs.shutdown(drain=False)
        self.store.close()
        _restore(self._keep)

    def _read(self):
        code, res = self.app.read_conventions({"owner": OWNER})
        self.assertEqual(code, 200, res)
        return res

    def test_저장_뒤에_생긴_도메인이_보인다(self):
        before = self._read()
        self.assertNotIn("infra", before["text"])
        frag.merge_fragment({
            "owner": OWNER,
            "nodes": [{"id": "concept:b", "type": "concept", "title": "B",
                       "domain": "infra"}],
        }, store=self.store)
        after = self._read()
        self.assertEqual(after["source"], "doc")
        self.assertTrue(after["generated_recomputed"], after)
        self.assertIn("infra", after["text"],
                      "생성 구역이 저장 시점에 굳어 있다 — 낡은 도메인 목록으로 쓰게 된다")

    def test_저장된_built_날짜는_라벨로_남는다(self):
        self.assertIn("built 2026-01-01", self._read()["text"])

    def test_산문은_그대로다(self):
        got = self._read()["text"]
        self.assertIn("Do not coin a near-duplicate type", got)

    def test_마커가_깨진_문서는_손대지_않는다(self):
        ds.put_doc(self.store, owner=OWNER, text="# GRAPH.md\n\n손으로 쓴 것\n",
                   doc_id=graphmd.conventions_doc_id(OWNER), title="GRAPH.md",
                   origin=graphmd.CONVENTIONS_ORIGIN)
        got = self._read()
        self.assertFalse(got["generated_recomputed"])
        self.assertIn("손으로 쓴 것", got["text"])

    def test_설명이_재계산을_말한다(self):
        desc = REF["vinc_conventions"]
        self.assertIn("recomputed", desc)
        self.assertIn("every call", desc)


class ExtractCandidates(unittest.TestCase):
    def test_절_번호와_글머리를_벗긴다(self):
        text = ("# Doc\n\n## 1. The decisions\nFirst.\n\n"
                "## 3.1 Two id formulas\nSecond.\n\n"
                "## A) Key invariants\nThird.\n")
        got = ds.extract_concepts(text)
        self.assertEqual([c["title"] for c in got],
                         ["The decisions", "Two id formulas", "Key invariants"])
        self.assertEqual([c["slug"] for c in got],
                         ["the-decisions", "two-id-formulas", "key-invariants"],
                         "slug 은 정리된 제목에서 나온다 — 절 번호는 문서 안에서만 뜻이 있다")

    def test_숫자로_시작하는_진짜_제목은_지킨다(self):
        got = ds.extract_concepts("# Doc\n\n## 12 factors of X\nBody.\n")
        self.assertEqual([c["title"] for c in got], ["12 factors of X"])

    def test_인라인_마크를_푼다(self):
        text = ("# Doc\n\n## The **chunk** is `canon`\n"
                "See [the spec](http://x) and [[" + "vinc.canon.chunk-ssot]].\n")
        got = ds.extract_concepts(text)
        self.assertEqual(got[0]["title"], "The chunk is canon")
        self.assertEqual(got[0]["one_liner"],
                         "See the spec and vinc.canon.chunk-ssot.")

    def test_one_liner_가_문장_끝까지_간다(self):
        text = ("# Doc\n\n## Identity\n"
                "A document joins on its id,\nnot on a path.\nAnother sentence.\n")
        self.assertEqual(ds.extract_concepts(text)[0]["one_liner"],
                         "A document joins on its id, not on a path.")

    def test_이미_문장으로_끝난_줄은_그대로다(self):
        text = "# Doc\n\n## Identity\nOne. Two.\nNext line.\n"
        self.assertEqual(ds.extract_concepts(text)[0]["one_liner"], "One. Two.")

    def test_설명_없는_헤딩은_후보가_아니다(self):
        text = "# Doc\n\n## Empty\n\n## Full\nHas a body.\n"
        got = ds.extract_concepts(text)
        self.assertEqual([c["title"] for c in got], ["Full"])
        self.assertTrue(all(c["one_liner"] for c in got))

    def test_인용부호로_시작하는_본문도_읽는다(self):
        text = "# Doc\n\n## Canon\n> The chunk is the source of truth.\n"
        self.assertEqual(ds.extract_concepts(text)[0]["one_liner"],
                         "The chunk is the source of truth.")

    def test_결정론이다(self):
        text = ("# Doc\n\n## 1. One\nBody one,\nwrapped.\n\n## 2. Two\nBody two.\n")
        self.assertEqual(ds.extract_concepts(text), ds.extract_concepts(text))

    def test_설명이_그_규칙을_말한다(self):
        desc = REF["vinc_doc_extract_preview"]
        self.assertIn("section number", desc)
        self.assertIn("first sentence", desc)
        self.assertIn("one_liner", desc)


class DecideConflicts(unittest.TestCase):
    def setUp(self):
        self.store, self.cfg, self._keep = _fresh_store()
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:cache", "type": "concept", "title": "Cache",
                 "domain": "vinc/engineering"},
                {"id": "concept:billing", "type": "concept", "title": "Billing",
                 "domain": "vinc/product"},
                {"id": "decision:keep", "type": "decision", "title": "Drop the cache",
                 "domain": "vinc/engineering"},
                {"id": "decision:drop", "type": "decision", "title": "Drop the cache",
                 "domain": "vinc/engineering"},
            ],
            "edges": [
                {"from": "decision:keep", "to": "concept:cache", "type": "about"},
                {"from": "decision:drop", "to": "concept:cache", "type": "about"},
                {"from": "concept:cache", "to": "concept:billing", "type": "relates_to"},
                {"from": "concept:cache", "to": "concept:billing",
                 "type": "prerequisite_of"},
                {"from": "concept:billing", "to": "concept:cache",
                 "type": "prerequisite_of"},
            ],
        }, store=self.store)
        self.assertFalse(res.get("warnings"), res.get("warnings"))

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def _decide(self):
        got = q.decide("concept:cache", depth=2, owner=OWNER, cfg=self.cfg,
                       store=self.store)
        self.assertTrue(got["found"], got)
        return got

    def test_같은_주제의_결정_둘을_상충으로_낸다(self):
        got = self._decide()
        same = [c for c in got["conflicts"]
                if c["reason"] == "decisions_on_same_subject"]
        self.assertEqual(len(same), 1, got["conflicts"])
        self.assertEqual({same[0]["source"], same[0]["target"]},
                         {"decision:drop", "decision:keep"})
        self.assertEqual(same[0]["subject"], "concept:cache")

    def test_역방향_유향_엣지를_상충으로_낸다(self):
        opp = [c for c in self._decide()["conflicts"]
               if c["reason"] == "opposite_direction"]
        self.assertEqual(len(opp), 1, opp)
        self.assertEqual(opp[0]["type"], "PREREQUISITE_OF")
        self.assertEqual(opp[0]["reverse_type"], "PREREQUISITE_OF")

    def test_제목이_같은_결정을_상충으로_낸다(self):
        dup = [c for c in self._decide()["conflicts"]
               if c["reason"] == "duplicate_decision_title"]
        self.assertEqual(len(dup), 1, dup)
        self.assertEqual(dup[0]["title"], "Drop the cache")

    def test_크로스도메인은_제_필드로_나간다(self):
        got = self._decide()
        self.assertNotIn("cross_domain", [c["reason"] for c in got["conflicts"]])
        self.assertTrue(got["cross_domain"], got)
        pairs = {(e["source"], e["target"]) for e in got["cross_domain"]}
        self.assertIn(("concept:cache", "concept:billing"), pairs)

    def test_무방향_관계는_모순이_아니다(self):
        conflicts, cut = q._decide_conflicts(
            [{"source": "a", "target": "b", "type": "RELATED_TO"},
             {"source": "b", "target": "a", "type": "RELATED_TO"}], [])
        self.assertEqual(conflicts, [])
        self.assertFalse(cut)

    def test_상한을_넘으면_잘렸다고_말한다(self):
        decs = [{"id": f"decision:d{i}", "title": f"T{i}", "subject": "concept:x"}
                for i in range(20)]
        conflicts, cut = q._decide_conflicts([], decs)
        self.assertEqual(len(conflicts), q._CONFLICT_CAP)
        self.assertTrue(cut)

    def test_설명이_네_상충과_크로스도메인_필드를_말한다(self):
        desc = REF["vinc_decide"]
        for token in ("decisions_on_same_subject", "opposite_direction", "cycle",
                      "duplicate_decision_title", "cross_domain",
                      "retired_decisions_excluded"):
            self.assertIn(token, desc)


def _e(s, t, rel):
    return {"source": s, "target": t, "type": rel}


class DecideFlowConflicts(unittest.TestCase):

    def _reasons(self, edges, decisions=()):
        conflicts, _ = q._decide_conflicts(list(edges), list(decisions))
        return conflicts

    def test_흐름이_같은_혼합_쌍은_상충이_아니다(self):
        for rel in ("DERIVES_FROM", "INHERITS_FROM"):
            self.assertEqual(self._reasons([_e("a", "b", "PREREQUISITE_OF"),
                                            _e("b", "a", rel)]), [], rel)

    def test_흐름이_반대인_혼합_쌍은_상충이다(self):
        got = self._reasons([_e("a", "b", "PREREQUISITE_OF"), _e("a", "b", "DERIVES_FROM")])
        self.assertEqual(got, [{"source": "a", "target": "b", "type": "PREREQUISITE_OF",
                                "reason": "opposite_direction",
                                "reverse_type": "DERIVES_FROM"}])

    def test_셋_이상의_고리를_낸다(self):
        got = self._reasons([_e("a", "b", "PREREQUISITE_OF"),
                             _e("b", "c", "PREREQUISITE_OF"),
                             _e("a", "c", "DERIVES_FROM")])
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]["reason"], "cycle")
        self.assertEqual(got[0]["nodes"], ["a", "b", "c"])
        self.assertEqual(got[0]["members"], ["a", "b", "c"])
        self.assertEqual((got[0]["source"], got[0]["target"], got[0]["type"]),
                         ("a", "b", "PREREQUISITE_OF"))

    def test_고리는_가장_짧은_것을_대표로_싣고_구성원은_전부_싣는다(self):
        edges = [_e("a", "b", "PREREQUISITE_OF"), _e("b", "c", "PREREQUISITE_OF"),
                 _e("c", "d", "PREREQUISITE_OF"), _e("d", "a", "PREREQUISITE_OF"),
                 _e("c", "a", "PREREQUISITE_OF")]
        got = [c for c in self._reasons(edges) if c["reason"] == "cycle"]
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]["nodes"], ["a", "b", "c"])
        self.assertEqual(got[0]["members"], ["a", "b", "c", "d"])

    def test_자기_고리와_사슬은_상충이_아니다(self):
        self.assertEqual(self._reasons([_e("a", "a", "PREREQUISITE_OF")]), [])
        self.assertEqual(self._reasons([_e("a", "b", "PREREQUISITE_OF"),
                                        _e("b", "c", "PREREQUISITE_OF"),
                                        _e("a", "c", "PREREQUISITE_OF")]), [])

    def test_순서는_입력_순서와_무관하다(self):
        edges = [_e("x", "y", "PREREQUISITE_OF"), _e("y", "x", "PREREQUISITE_OF"),
                 _e("a", "b", "PREREQUISITE_OF"), _e("b", "c", "PREREQUISITE_OF"),
                 _e("c", "a", "PREREQUISITE_OF")]
        self.assertEqual(self._reasons(edges), self._reasons(list(reversed(edges))))

    def test_구조_상충은_결정_쌍_폭증에_잘리지_않는다(self):
        decs = [{"id": f"decision:d{i:02}", "title": f"T{i}", "subject": "concept:x"}
                for i in range(20)]
        conflicts, cut = q._decide_conflicts(
            [_e("a", "b", "PREREQUISITE_OF"), _e("b", "a", "PREREQUISITE_OF")], decs)
        self.assertTrue(cut)
        self.assertEqual(len(conflicts), q._CONFLICT_CAP)
        self.assertEqual(conflicts[0]["reason"], "opposite_direction")


class DecideRetiredDecisions(unittest.TestCase):

    def setUp(self):
        self.store, self.cfg, self._keep = _fresh_store()
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:cache", "type": "concept", "title": "Cache",
                 "domain": "vinc/engineering"},
                {"id": "decision:old", "type": "decision", "title": "Keep the cache",
                 "domain": "vinc/engineering",
                 "props": {"valid_from": "2025-01-01", "valid_until": "2026-01-01"}},
                {"id": "decision:new", "type": "decision", "title": "Keep the cache",
                 "domain": "vinc/engineering", "props": {"valid_from": "2026-01-01"}},
                {"id": "decision:later", "type": "decision", "title": "Shard the cache",
                 "domain": "vinc/engineering", "props": {"valid_until": "2999-01-01"}},
            ],
            "edges": [
                {"from": "decision:old", "to": "concept:cache", "type": "about"},
                {"from": "decision:new", "to": "concept:cache", "type": "about"},
                {"from": "decision:later", "to": "concept:cache", "type": "about"},
            ],
        }, store=self.store)
        self.assertFalse(res.get("warnings"), res.get("warnings"))

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def test_은퇴한_결정은_빠지고_뺀_수를_말한다(self):
        got = q.decide("concept:cache", depth=2, owner=OWNER, cfg=self.cfg,
                       store=self.store)
        self.assertTrue(got["found"], got)
        involved = {x for c in got["conflicts"] for x in (c["source"], c["target"])}
        self.assertNotIn("decision:old", involved, got["conflicts"])
        same = [c for c in got["conflicts"] if c["reason"] == "decisions_on_same_subject"]
        self.assertEqual([(c["source"], c["target"]) for c in same],
                         [("decision:later", "decision:new")])
        self.assertFalse([c for c in got["conflicts"]
                          if c["reason"] == "duplicate_decision_title"])
        self.assertEqual(got.get("retired_decisions_excluded"), 1)

    def test_빈_끝날과_문자열_props_를_다룬다(self):
        rows = [{"id": "decision:a", "props": {"valid_until": ""}},
                {"id": "decision:b", "props": None}]
        keep, retired = q._current_decisions(rows, "2026-11-07")
        self.assertEqual((len(keep), retired), (2, 0))
        keep, retired = q._current_decisions(
            [{"id": "decision:c", "props": '{"valid_until": "2026-11-07"}'}], "2026-11-07")
        self.assertEqual((keep, retired), ([], 1))


class DecideOnDecision(unittest.TestCase):

    def setUp(self):
        self.store, self.cfg, self._keep = _fresh_store()
        res = frag.merge_fragment({
            "owner": OWNER,
            "nodes": [
                {"id": "concept:cache", "type": "concept", "title": "Cache",
                 "domain": "vinc/engineering"},
                {"id": "concept:billing", "type": "concept", "title": "Billing",
                 "domain": "vinc/product"},
                {"id": "decision:keep", "type": "decision", "title": "Keep the cache",
                 "domain": "vinc/engineering"},
                {"id": "decision:drop", "type": "decision", "title": "Drop the cache",
                 "domain": "vinc/engineering"},
                {"id": "decision:lone", "type": "decision", "title": "A lone call",
                 "domain": "vinc/engineering"},
            ],
            "edges": [
                {"from": "decision:keep", "to": "concept:cache", "type": "about"},
                {"from": "decision:drop", "to": "concept:cache", "type": "about"},
                {"from": "decision:keep", "to": "concept:billing",
                 "type": "prerequisite_of"},
            ],
        }, store=self.store)
        warns = res.get("warnings") or []
        self.assertEqual(len(warns), 1, warns)
        self.assertIn("decision:lone", warns[0])

    def tearDown(self):
        self.store.close()
        _restore(self._keep)

    def _decide(self, topic, depth=2):
        return q.decide(topic, depth=depth, owner=OWNER, cfg=self.cfg, store=self.store)

    def test_결정_id_로_찾고_제_엣지를_싣는다(self):
        got = self._decide("decision:keep")
        self.assertTrue(got["found"], got)
        kinds = {n["id"]: n["kind"] for n in got["nodes"]}
        self.assertEqual(kinds.get("decision:keep"), "decision", got["nodes"])
        self.assertIn("concept:cache", kinds)
        edges = {(e["source"], e["type"], e["target"]) for e in got["edges"]}
        self.assertIn(("decision:keep", "ABOUT", "concept:cache"), edges)
        self.assertIn(("decision:keep", "PREREQUISITE_OF", "concept:billing"), edges)
        same = [c for c in got["conflicts"] if c["reason"] == "decisions_on_same_subject"]
        self.assertEqual(len(same), 1, got["conflicts"])

    def test_결정_제목으로도_찾는다(self):
        got = self._decide("keep the CACHE")
        self.assertTrue(got["found"], got)
        self.assertIn("decision:keep", {n["id"] for n in got["nodes"]})

    def test_엣지_없는_결정도_노드로_선다(self):
        got = self._decide("decision:lone", depth=1)
        self.assertTrue(got["found"], got)
        self.assertEqual([(n["id"], n["label"]) for n in got["nodes"]],
                         [("decision:lone", "A lone call")])


class _IndexMissing(RuntimeError):

    def __init__(self):
        super().__init__("Table ChunkVec doesn't have an index with name chunk_vec")


class _StoreWithNoVectorIndex:
    scoped_chunk_search = True

    def __init__(self):
        self.scheduled: list = []
        self.built_inline: list = []

    def run(self, *_a, **_k):
        return [{"c": 1}]

    def fulltext_search(self, _q, top_k, _filters=None):
        return [{"id": "doc-1#00000", "text": "keyword hit", "score": 1.0}]

    def vector_search(self, *_a, **_k):
        raise _IndexMissing()

    def schedule_search_indexes(self, *, dim=None):
        self.scheduled.append(dim)

    def ensure_search_indexes(self, *, dim=None):
        self.built_inline.append(dim)
        return {}

    def close(self):
        pass


class SearchFallsBackWithoutWaiting(unittest.TestCase):
    def setUp(self):
        self.store = _StoreWithNoVectorIndex()
        from store.config import load_config
        self.cfg = load_config()

    def _search(self):
        return q.search("anything", query_embedding=[0.1] * 4, top_k=5,
                        cfg=self.cfg, store=self.store)

    def test_키워드_결과를_버리지_않는다(self):
        got = self._search()
        self.assertTrue(got["executed"], got)
        self.assertEqual([r["id"] for r in got["rows"]], ["doc-1#00000"], got)

    def test_강등을_말한다(self):
        got = self._search()
        self.assertTrue(got.get("vector_note"), "조용히 강등됐다 — 사유가 없다")
        self.assertEqual(got["arms"], "fts",
                         "벡터 팔이 안 돌았는데 응답은 돌았다고 말한다")



    def test_예약_실패는_검색_실패가_아니다(self):
        def boom(**_k):
            raise RuntimeError("job queue is gone")
        self.store.schedule_search_indexes = boom
        self.assertTrue(self._search()["executed"])

    def test_쓰기_지점은_타임아웃_0_을_예약으로_읽는다(self):
        class _Jobs:
            def __init__(self):
                self.submitted, self.waited = [], []

            def submit(self, label, _fn, owner="unset"):
                self.submitted.append((label, owner))
                return types.SimpleNamespace(to_dict=lambda: {"status": "queued"})

            def run_sync(self, label, fn, timeout=None, owner="unset"):
                self.waited.append((label, timeout, owner))
                return fn()

        import threading
        app = types.SimpleNamespace(jobs=_Jobs(), _index_lock=threading.Lock(), _index_job=None)
        VincApp._at_write_point(app, "search.index", lambda: {}, 0.0)
        self.assertEqual(app.jobs.submitted, [("search.index", None)])
        self.assertFalse(app.jobs.waited)
        VincApp._at_write_point(app, "graph.algo", lambda: {}, 60.0)
        self.assertEqual(app.jobs.waited, [("graph.algo", 60.0, None)])

    def test_벡터_아닌_실패는_사유로_말하고_키워드_결과는_지킨다(self):
        def other(*_a, **_k):
            raise RuntimeError("connection reset")
        self.store.vector_search = other
        got = self._search()
        self.assertFalse(got.get("error"), got)
        self.assertEqual([r["id"] for r in got["rows"]], ["doc-1#00000"], got)
        self.assertIn("connection reset", str(got.get("vector_note") or ""), got)
        self.assertNotIn("vector_rebuilding", got, "진짜 실패를 재빌드 창으로 그렸다")
        self.assertFalse(self.store.scheduled, "실패를 재빌드로 착각해 예약했다")

    def test_설명이_그_계약을_말한다(self):
        desc = REF["vinc_search"]
        self.assertIn("vector_note", desc)
        self.assertIn("never waits", desc)


if __name__ == "__main__":
    unittest.main()
