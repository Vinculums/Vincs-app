# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import sys
import shutil
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402
from store.querybase import mirror_id  # noqa: E402


def _pk(nid: str, owner: str = "user:a") -> str:
    return pkns.key(owner, nid)

_DRIVER, _NAME = import_driver()

_SAMPLES = [
    "",
    "한 줄",
    "끝에 개행\n",
    "문단 하나.\n\n문단 둘.\n\n\n문단 셋(빈 줄 런).",
    "가" * 5000,
    ("# 제목\n\n" + "본문 한국어 텍스트와 English mixed. " * 80 + "\n\n"
     + "## 절\n" + "다음 절 내용입니다.\n" * 60),
    "\n\n선두 빈 줄\n\n" + "x\n" * 1500,
    "CRLF\r\n\r\n다음 문단\r\n마지막",
]


class PureChunkingTests(unittest.TestCase):
    def test_lossless_by_construction(self):
        for text in _SAMPLES:
            for max_chars in (50, 500, ds.DEFAULT_MAX_CHARS):
                chunks = ds.chunk_doc(text, max_chars=max_chars)
                self.assertEqual("".join(c["text"] for c in chunks), text,
                                 f"손실 발생: max_chars={max_chars}")

    def test_토큰_기준_청킹도_무손실이다(self):
        for text in _SAMPLES:
            for mt in (20, 100, 400):
                chunks = ds.chunk_doc(text, max_tokens=mt)
                self.assertEqual("".join(c["text"] for c in chunks), text,
                                 f"토큰 모드 손실: max_tokens={mt}")
                prev = 0
                for c in chunks:
                    self.assertEqual(c["start"], prev)
                    prev = c["end"]
                self.assertEqual(prev, len(text))

    def test_토큰_상한이_실제로_지켜진다(self):
        def count(s):
            return len(s.split()) + 1

        text = ("단어 " * 300 + "\n\n") * 4 + "word " * 500
        for mt in (10, 40, 120):
            chunks = ds.chunk_doc(text, max_tokens=mt, count=count)
            self.assertEqual("".join(c["text"] for c in chunks), text)
            over = [count(c["text"]) for c in chunks if count(c["text"]) > mt]
            self.assertEqual(over, [], f"상한 초과 {len(over)}건(max_tokens={mt}): {over[:5]}")

    def test_추정기가_과소평가하지_않는다(self):
        ko = ds.estimate_tokens("양자역학의 해밀토니안 형식은 대응원리를 통해")
        en = ds.estimate_tokens("The Hamiltonian formulation of classical mechanics")
        self.assertGreater(ko / 26, en / 50, "한글이 영문보다 문자당 토큰이 적게 나왔다")
        self.assertEqual(ds.estimate_tokens(""), 0)
        self.assertGreaterEqual(ds.estimate_tokens("a"), 1)

    def test_기본은_여전히_문자_기준이다(self):
        for text in _SAMPLES:
            self.assertEqual(ds.plan_boundaries(text),
                             ds.plan_boundaries(text, max_chars=ds.DEFAULT_MAX_CHARS))
            self.assertEqual([c["text"] for c in ds.chunk_doc(text)],
                             [c["text"] for c in ds.chunk_doc(text, max_tokens=0)])

    def test_offsets_contiguous_and_bounded(self):
        for text in _SAMPLES:
            chunks = ds.chunk_doc(text, max_chars=100)
            prev_end = 0
            for c in chunks:
                self.assertEqual(c["start"], prev_end)
                self.assertGreaterEqual(c["end"], c["start"])
                prev_end = c["end"]
                if c is not chunks[-1]:
                    self.assertLessEqual(len(c["text"]), 100)
            self.assertEqual(prev_end, len(text))

    def test_empty_doc_single_empty_chunk(self):
        chunks = ds.chunk_doc("")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["text"], "")
        self.assertEqual((chunks[0]["start"], chunks[0]["end"]), (0, 0))

    def test_prefers_paragraph_boundaries(self):
        text = ("A" * 60 + "\n\n" + "B" * 60 + "\n\n" + "C" * 60)
        chunks = ds.chunk_doc(text, max_chars=100)
        self.assertEqual(chunks[0]["end"], 62)
        self.assertTrue(chunks[0]["text"].endswith("\n\n"))

    def test_identity_deterministic_and_stable(self):
        h = ds._sha("본문")
        a = ds.make_doc_id("user:a", h, "제목", "노트")
        self.assertEqual(a, ds.make_doc_id("user:a", h, "제목", "노트"))
        self.assertNotEqual(a, ds.make_doc_id("user:b", h, "제목", "노트"))
        self.assertEqual(ds.chunk_id_of(a, 7), f"{a}#00007")

    def test_section_title_first_heading(self):
        chunks = ds.chunk_doc("서문\n\n# 큰제목\n내용\n## 소제목\n", max_chars=10_000)
        self.assertEqual(chunks[0]["section_title"], "큰제목")

    def test_external_boundaries_normalized_lossless(self):
        text = "문단 하나입니다.\n\n문단 둘.\n\n문단 셋 마지막."
        starts = [10, 0, 10, 8, 999, -3, 20]
        chunks = ds.chunk_doc(text, boundaries=starts)
        self.assertEqual("".join(c["text"] for c in chunks), text)
        self.assertEqual(chunks[0]["start"], 0)
        for i in range(1, len(chunks)):
            self.assertEqual(chunks[i]["start"], chunks[i - 1]["end"])

    def test_empty_boundaries_and_empty_text(self):
        self.assertEqual(ds.chunk_doc("", boundaries=[3, 5])[0]["text"], "")
        self.assertEqual("".join(c["text"] for c in ds.chunk_doc("abc", boundaries=[9])), "abc")

    def test_origin_stable_id_survives_edit(self):
        a = ds.doc_id_for_origin("user:a", "CONTEXT/x.md")
        self.assertEqual(a, ds.doc_id_for_origin("user:a", "CONTEXT/x.md"))
        self.assertNotEqual(a, ds.doc_id_for_origin("user:a", "CONTEXT/y.md"))
        self.assertNotEqual(a, ds.doc_id_for_origin("user:b", "CONTEXT/x.md"))

    def test_highlight_ranges_pure(self):
        text = "Quantum 얽힘은 quantum 상태를 공유한다."
        rngs = ds.highlight_ranges(text, {"quantum", "얽힘은"})
        got = [text[r["char_start"]:r["char_end"]] for r in rngs]
        self.assertEqual(got, ["Quantum", "얽힘은", "quantum"])
        self.assertEqual(ds.highlight_ranges(text, set()), [])
        self.assertEqual(ds.highlight_ranges("", {"x"}), [])

    def test_concept_terms(self):
        t = ds._concept_terms("양자 얽힘 이론", "quantum")
        self.assertIn("양자", t); self.assertIn("얽힘", t); self.assertIn("quantum", t)
        self.assertNotIn("", t)

    def test_extract_concepts_deterministic(self):
        text = ("# 문서제목\n\n서문.\n\n## 양자 얽힘\n\n두 입자가 상태를 공유한다.\n"
                "### 벨 부등식\n실험 검증 기준.\n\n## 양자 얽힘\n중복 헤딩.\n")
        cands = ds.extract_concepts(text)
        self.assertEqual([c["title"] for c in cands], ["양자 얽힘", "벨 부등식"])
        self.assertEqual(cands[0]["one_liner"], "두 입자가 상태를 공유한다.")
        self.assertEqual(cands, ds.extract_concepts(text))
        self.assertEqual(ds.extract_concepts("헤딩 없음\n그냥 본문"), [])

    def test_extract_concepts_underline_headings(self):
        text = ("문서 제목\n=========\n\n서문.\n\n"
                "경계 슬라이스\n------------\n무손실이 정의상 성립한다.\n\n"
                "근거 문장\n~~~~~~~~~\n관계마다 출처 문장이 붙는다.\n")
        got = ds.extract_concepts(text)
        self.assertEqual([c["title"] for c in got], ["경계 슬라이스", "근거 문장"])
        self.assertEqual(got[0]["one_liner"], "무손실이 정의상 성립한다.")
        self.assertEqual(got, ds.extract_concepts(text))

    def test_extract_concepts_rejects_lookalikes(self):
        fm = "---\ntitle: 문서\ntags: [a, b]\n---\n\n본문.\n\n## 진짜 헤딩\n내용.\n"
        self.assertEqual([c["title"] for c in ds.extract_concepts(fm)], ["진짜 헤딩"])
        self.assertEqual(ds.extract_concepts("문단.\n\n---\n\n다음 문단.\n"), [])
        self.assertEqual(ds.extract_concepts("| a | b |\n|---|---|\n| 1 | 2 |\n"), [])
        self.assertEqual(ds.extract_concepts("- 항목\n-----\n"), [])
        fence = "```\n## 코드 속 주석\n제목처럼 보임\n-------------\n```\n\n## 밖의 헤딩\n내용.\n"
        self.assertEqual([c["title"] for c in ds.extract_concepts(fence)], ["밖의 헤딩"])
        self.assertEqual(ds.extract_concepts("가" * 200 + "\n-----\n"), [])

    def test_extract_concepts_rejects_structure_and_clauses(self):
        text = ("# 문서\n\n## Method\n측정 방법.\n\n## Provenance\n출처 표.\n\n"
                "## Overall verdict\n판정 요약.\n\n"
                "## What is on the table precisely\n절 문장이다.\n\n"
                "## It reintroduces both defects that were just removed\n일곱 단어 초과.\n\n"
                "## Optimistic concurrency control\n낙관적 동시성 제어.\n")
        got = [c["title"] for c in ds.extract_concepts(text)]
        self.assertEqual(got, ["Optimistic concurrency control"])


@unittest.skipIf(_DRIVER is None, "임베디드 드라이버(ladybug) 미설치 — e2e skip")
class DocstoreE2E(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {}
        for k, v in {
            "MEMORY_STORE_BACKEND": "embedded",
            "MEMORY_DATA_DIR": os.path.join(self._tmp, "store"),
        }.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        from store.config import load_config
        from store.backend import open_store
        self.store = open_store(load_config())
        self.store.provision(dim=4)

    def tearDown(self):
        self.store.close()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _count_chunks(self, doc_id, owner="user:a"):
        rows = self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $d RETURN count(c) AS c", {"d": _pk(doc_id, owner)})
        return int(rows[0]["c"])

    def test_쓰기가_FTS_인덱스를_끊지_않는다(self):
        try:
            self.store.build_search_indexes(dim=4)
        except Exception as exc:
            self.skipTest(f"검색 확장 미가용: {str(exc)[:80]}")

        def fts_alive(word="정본검색어"):
            try:
                return len(self.store.fulltext_search(word, 5)) > 0
            except Exception:
                return False

        d1 = ds.put_doc(self.store, owner="user:a",
                        text="정본검색어 alpha\n\n" + "본문 하나. " * 60, title="A")
        self.assertTrue(d1["executed"])
        self.assertTrue(fts_alive(), "문서 저장이 FTS 를 끊었다")

        ids = self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d RETURN c.chunk_id AS id",
                             {"d": _pk(d1["doc_id"])})
        ds.apply_embeddings(self.store, d1["doc_id"],
                            {r["id"]: [0.1, 0.2, 0.3, 0.4] for r in ids}, owner="user:a")
        self.assertTrue(fts_alive(), "임베딩 적용이 FTS 를 끊었다 — 회귀")

        d2 = ds.put_doc(self.store, owner="user:a", text="버릴 문서 beta", title="B")
        ds.delete_doc(self.store, d2["doc_id"], owner="user:a")
        self.assertTrue(fts_alive(), "문서 삭제가 FTS 를 끊었다")

    def _chunk_ids(self, doc_id, owner="user:a"):
        return [r["id"] for r in self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id=$d RETURN c.chunk_id AS id "
            "ORDER BY c.chunk_index", {"d": _pk(doc_id, owner)})]

    def _count(self, cypher, params=None):
        r = self.store.run(cypher, params)
        return int(r[0][list(r[0])[0]]) if r else 0

    def test_청크당_벡터를_여럿_단다__재청킹이_아니다(self):
        text = "첫 문단. alpha\n\n둘째 문단. beta\n\n셋째. gamma\n\n넷째. delta"
        d = ds.put_doc(self.store, owner="user:a", text=text, title="T", max_chars=25)
        cids = self._chunk_ids(d["doc_id"])
        self.assertGreaterEqual(len(cids), 2)

        r = ds.apply_embeddings(self.store, d["doc_id"], {
            cids[0]: [[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0]],
            cids[1]: [[0, 0, 0, 1.0]]}, owner="user:a")
        self.assertTrue(r["executed"])
        self.assertEqual(r.get("vectors"), 4, "청크당 여러 벡터가 안 저장됐다")
        self.assertEqual(
            self._count("MATCH (v:ChunkVec) WHERE v.chunk_id=$i RETURN count(v) AS c",
                        {"i": _pk(cids[0])}), 3)
        self.assertEqual(self._chunk_ids(d["doc_id"]), cids,
                         "청크가 변했다 — 이건 재청킹이 아니어야 한다")

    def test_단일_벡터_형식도_받는다__하위호환(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문 하나. " * 30, title="T")
        cids = self._chunk_ids(d["doc_id"])
        r = ds.apply_embeddings(self.store, d["doc_id"], {cids[0]: [1.0, 0, 0, 0]}, owner="user:a")
        self.assertTrue(r["executed"])
        self.assertEqual(r.get("vectors"), 1)

    def test_재임베딩이_옛_자식을_남기지_않는다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"],
                            {cid: [[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0]]}, owner="user:a")
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[0, 0, 0, 1.0]]}, owner="user:a")
        self.assertEqual(
            self._count("MATCH (v:ChunkVec) WHERE v.chunk_id=$i RETURN count(v) AS c",
                        {"i": _pk(cid)}), 1, "옛 자식이 남았다 — 구·신 벡터 혼재")

    def test_폭이_틀린_벡터는_옛_벡터를_지우기_전에_거절한다(self):
        text = "첫 문단. alpha\n\n둘째 문단. beta\n\n셋째. gamma\n\n넷째. delta"
        d = ds.put_doc(self.store, owner="user:a", text=text, title="T", max_chars=25)
        cids = self._chunk_ids(d["doc_id"])
        ds.apply_embeddings(self.store, d["doc_id"], {c: [[1.0, 0, 0, 0]] for c in cids}, owner="user:a")

        def kept():
            return self._count("MATCH (v:ChunkVec) WHERE v.doc_id=$d RETURN count(v) AS c",
                               {"d": _pk(d["doc_id"])})
        self.assertEqual(kept(), len(cids))
        for bad in ([[0.0, 1.0]], [[]], []):
            payload = {cids[0]: [[0, 1.0, 0, 0]], cids[1]: bad}
            r = ds.apply_embeddings(self.store, d["doc_id"], payload, owner="user:a")
            self.assertEqual((r["executed"], r.get("error")),
                             (False, "vector_width_mismatch"), r)
            self.assertEqual(r.get("expected"), 4)
            self.assertEqual(kept(), len(cids), f"{bad!r}: 거절했는데 옛 벡터가 지워졌다")
        emb = self.store.run("MATCH (v:ChunkVec) WHERE v.chunk_id=$c RETURN v.embedding AS e",
                             {"c": _pk(cids[0])})[0]["e"]
        self.assertEqual(list(emb), [1.0, 0, 0, 0], "멀쩡한 쪽도 반쪽만 들어갔다")

    def test_문서_삭제가_자식_벡터까지_지운다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.assertGreater(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 0)
        ds.delete_doc(self.store, d["doc_id"], owner="user:a")
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 0)

    def test_벡터검색이_자식이_아니라_부모를_돌려준다(self):
        text = "첫 문단. alpha\n\n둘째. beta\n\n셋째. gamma\n\n넷째. delta"
        d = ds.put_doc(self.store, owner="user:a", text=text, title="T", max_chars=25)
        cids = self._chunk_ids(d["doc_id"])
        ds.apply_embeddings(self.store, d["doc_id"], {
            cids[0]: [[1.0, 0, 0, 0], [0.9, 0.1, 0, 0], [0.8, 0.2, 0, 0]],
            cids[1]: [[0, 0, 0, 1.0]]}, owner="user:a")
        try:
            self.store.build_search_indexes(dim=4)
        except Exception as exc:
            self.skipTest(f"검색 확장 미가용: {str(exc)[:60]}")
        hits = self.store.vector_search([1.0, 0, 0, 0], 5)
        ids = [h["id"] for h in hits]
        self.assertTrue(ids, "벡터검색이 비었다")
        self.assertTrue(set(ids) <= set(cids), f"자식 id 가 새 나왔다: {ids}")
        self.assertEqual(len(ids), len(set(ids)), f"부모로 접히지 않았다: {ids}")
        self.assertTrue(all(h.get("text") for h in hits), "부모 본문이 안 실렸다")

    def test_모델_전환이_전량_재임베딩을_건다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.switch_embed_model(self.store, "model-A")
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 1)

        r = ds.switch_embed_model(self.store, "model-A")
        self.assertFalse(r.get("changed"))
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 1,
                         "같은 모델인데 벡터를 지웠다")

        r = ds.switch_embed_model(self.store, "model-B")
        self.assertTrue(r.get("changed"))
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 0,
                         "옛 벡터가 남았다 — 구·신 모델 벡터가 한 색인에 섞인다")
        self.assertEqual(
            self._count("MATCH (d:_DocMeta) WHERE d.needs_embed=1 RETURN count(d) AS c"), 1,
            "재임베딩이 큐에 안 걸렸다 — 전환이 아무 일도 안 한 것이다")
        self.assertEqual(ds.embed_model_state(self.store)["stored"], "model-B")

    def test_기록이_없으면_출처를_모르므로_지운다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.assertEqual(ds.embed_model_state(self.store)["stored"], "")
        r = ds.switch_embed_model(self.store, "model-X")
        self.assertTrue(r.get("changed"))
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 0)

    def test_한_번도_임베딩된_적_없으면_그_뜻을_함께_말한다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        st = ds.embed_model_state(self.store)
        self.assertGreater(st["pending"], 0)
        self.assertIn("note", st, "대기만 있고 이력이 없는 상태가 설명 없이 남았다")

        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.assertNotIn("note", ds.embed_model_state(self.store),
                         "한 번이라도 적용된 뒤에는 이 문장이 소음이다")

    def _fill(self, did):
        ds.apply_embeddings(self.store, did,
                            {c: [[1.0, 0, 0, 0]] for c in self._chunk_ids(did)}, owner="user:a")

    def test_이행_상태가_정직하게_보고된다(self):
        dids = [ds.put_doc(self.store, owner="user:a", text=f"본문 {i}. " * 40,
                           title=f"T{i}")["doc_id"] for i in range(6)]
        ds.switch_embed_model(self.store, "model-A")
        st = ds.embed_model_state(self.store)
        self.assertTrue(st["migrating"] and st["pending"] == 6, st)
        self._fill(dids[0])
        st = ds.embed_model_state(self.store)
        self.assertFalse(st["migrating"], f"문턱 아래인데 벡터 팔을 끈다: {st}")
        self.assertEqual(st["migration_model"], "model-A", "드레인 전에 표식을 내렸다")
        for did in dids[1:]:
            self._fill(did)
        st = ds.embed_model_state(self.store)
        self.assertFalse(st["migrating"], "재임베딩이 끝났는데 이행 중이라고 한다")
        self.assertEqual(st["pending"], 0)
        self.assertEqual(st["migration_model"], "",
                         "드레인이 끝났는데 이행 표식이 남았다")

    def test_안_풀리는_문서_하나가_의미_검색을_붙잡지_못한다(self):
        dids = [ds.put_doc(self.store, owner="user:a", text=f"문서 {i} 본문",
                           title=f"T{i}")["doc_id"] for i in range(60)]
        ds.switch_embed_model(self.store, "model-A")
        for did in dids[1:]:
            self._fill(did)
        st = ds.embed_model_state(self.store)
        self.assertEqual((st["pending"], st["migration_model"]), (1, "model-A"))
        self.assertFalse(st["migrating"], "문서 하나가 전체 의미 검색을 끄고 있다")

    def test_일상_편집의_pending_은_이행이_아니다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.switch_embed_model(self.store, "model-A")
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        d2 = ds.put_doc(self.store, owner="user:a", text="고친 본문. " * 40,
                        title="T", doc_id=d["doc_id"])
        st = ds.embed_model_state(self.store)
        self.assertGreater(st["pending"], 0, f"편집이 재임베딩을 안 걸었다: {d2}")
        self.assertFalse(st["migrating"],
                         "편집 1건이 이행으로 오판됐다 — 벡터 팔이 전역으로 내려간다")
        self.assertEqual(st["migration_model"], "")

    def test_한번도_적용된적_없으면_age_s가_None이고_정체가_아니다(self):
        ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        ds.switch_embed_model(self.store, "model-A")
        st = ds.embed_model_state(self.store)
        self.assertGreater(st["pending"], 0)
        self.assertIsNone(st["age_s"])
        self.assertFalse(st["stalled"])

    def test_정체가_길어지면_stalled가_True다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        ds.switch_embed_model(self.store, "model-A")
        old_ts = ds.time.strftime("%Y-%m-%dT%H:%M:%SZ", ds.time.gmtime(ds.time.time() - 7200))
        self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k SET m.value = $v",
                       {"k": ds._EMBED_APPLIED_KEY, "v": old_ts})
        st = ds.embed_model_state(self.store, stall_after_s=1800)
        self.assertGreaterEqual(st["age_s"], 7000)
        self.assertTrue(st["stalled"], "2시간 무진행인데 정체로 안 잡혔다")

        cid2 = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid2: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k SET m.value = $v",
                       {"k": ds._EMBED_APPLIED_KEY, "v": old_ts})
        st2 = ds.embed_model_state(self.store, stall_after_s=1800)
        self.assertEqual(st2["pending"], 0)
        self.assertFalse(st2["stalled"], "밀린 일이 없는데 정체로 오판했다")

    def test_청크_없는_문서는_정체로_세지_않고_따로_센다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        cid = self._chunk_ids(d["doc_id"])[0]
        ds.apply_embeddings(self.store, d["doc_id"], {cid: [[1.0, 0, 0, 0]]}, owner="user:a")
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d "
                       "SET d.chunk_count = -1, d.needs_embed = 1", {"d": _pk(d["doc_id"])})
        self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d DETACH DELETE c", {"d": _pk(d["doc_id"])})
        old_ts = ds.time.strftime("%Y-%m-%dT%H:%M:%SZ", ds.time.gmtime(ds.time.time() - 7200))
        self.store.run("MATCH (m:_SchemaMeta) WHERE m.key = $k SET m.value = $v",
                       {"k": ds._EMBED_APPLIED_KEY, "v": old_ts})
        self.assertEqual(ds.pending_embed_chunks(self.store), [], "워커는 이 문서를 못 본다")
        st = ds.embed_model_state(self.store, stall_after_s=1800)
        self.assertEqual((st["pending"], st["pending_without_chunks"]), (1, 1))
        self.assertFalse(st["stalled"], "워커가 할 일이 없는데 정체로 알렸다")
        ds.put_doc(self.store, owner="user:a", text="다른 본문. " * 40, title="U")
        st = ds.embed_model_state(self.store, stall_after_s=1800)
        self.assertEqual((st["pending"], st["pending_without_chunks"]), (2, 1))
        self.assertTrue(st["stalled"], "워커가 볼 수 있는 일감이 멈췄는데 알리지 않았다")

    def test_reader_view_runs_pending_embed_and_state(self):
        d = ds.put_doc(self.store, owner="user:a", text="reader view pending embed test. " * 10, title="RV")
        reader = self.store.reader_view()
        try:
            pend = ds.pending_embed_chunks(reader, limit=16)
            self.assertEqual([c["doc_id"] for c in pend], [d["doc_id"]])
            st = ds.embed_model_state(reader)
            self.assertEqual(st["pending"], 1)
            self.assertNotIn("pending_without_chunks_error", st)
        finally:
            reader.close()

    def test_put_get_roundtrip_verified(self):
        text = "# 정본\n\n" + "무손실 복원 검증용 본문입니다. " * 120
        out = ds.put_doc(self.store, owner="user:a", text=text, title="정본")
        self.assertTrue(out["executed"] and not out.get("skipped"))
        got = ds.get_doc(self.store, out["doc_id"], owner="user:a")
        self.assertTrue(got["verified"], got.get("note"))
        self.assertEqual(got["text"], text)
        self.assertGreater(out["chunks"], 1)

    def test_쓰기_창의_읽기는_성공으로_답하지_않는다(self):
        text = "무손실 복원 검증용 본문입니다. " * 200
        out = ds.put_doc(self.store, owner="user:a", text=text, title="창")
        did = out["doc_id"]
        self.assertGreater(out["chunks"], 1)

        self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d DETACH DELETE c", {"d": _pk(did)})
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertFalse(got["executed"], "빈 본문을 성공으로 답했다")
        self.assertNotIn("text", got, "읽을 수 없는 문서에 본문 자리를 주면 안 된다")
        self.assertEqual((got["chunks"], got["chunk_count"]), (0, out["chunks"]))
        self.assertIn("incomplete", got["error"])

        out2 = ds.put_doc(self.store, owner="user:a", text=text, title="창2")
        did2 = out2["doc_id"]
        self.store.run("MATCH (c:Chunk) WHERE c.chunk_id = $i DETACH DELETE c",
                       {"i": _pk(self._chunk_ids(did2)[-1])})
        half = ds.get_doc(self.store, did2, owner="user:a")
        self.assertFalse(half["executed"], "앞부분만 남은 문서를 성공으로 답했다")
        self.assertNotIn("text", half)
        self.assertEqual(half["chunk_count"] - half["chunks"], 1)

        ds.delete_doc(self.store, did, owner="user:a")
        self.assertEqual(ds.get_doc(self.store, did, owner="user:a").get("error"),
                         "unknown doc_id")

    def test_자라는_re_put_은_그_한_순간도_성공이_아니다(self):
        out = ds.put_doc(self.store, owner="user:a", text="짧은 본문.", title="자람")
        did = out["doc_id"]
        self.assertEqual(out["chunks"], 1)

        long_text = "무손실 복원 검증용 본문입니다. " * 200
        seen: list[dict] = []
        real_run = self.store.run

        def spy(query, params=None):
            got = real_run(query, params)
            if query.startswith("MERGE (c:Chunk"):
                seen.append(ds.get_doc(self.store, did, owner="user:a"))
            return got

        self.store.run = spy
        try:
            grown = ds.put_doc(self.store, owner="user:a", text=long_text,
                               doc_id=did, title="자람")
        finally:
            self.store.run = real_run
        self.assertGreater(grown["chunks"], out["chunks"], "늘어나는 re-put 이 아니다")
        self.assertTrue(seen, "청크 루프를 한 번도 못 봤다 — 관측이 헛돌았다")
        for i, got in enumerate(seen):
            self.assertFalse(got["executed"],
                             f"청크 {i} 를 쓴 순간 반쪽 문서를 성공으로 답했다")
            self.assertNotIn("text", got, f"청크 {i} 순간에 본문 자리를 줬다")
        self.assertTrue(ds.get_doc(self.store, did, owner="user:a")["verified"],
                        "쓰기가 끝났는데 표식이 안 걷혔다")

        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.chunk_count = -1",
                       {"d": _pk(did)})
        stuck = ds.get_doc(self.store, did, owner="user:a")
        self.assertFalse(stuck["executed"], "표식이 남은 문서를 성공으로 답했다")
        self.assertIn("rewritten", stuck["error"])
        healed = ds.put_doc(self.store, owner="user:a", text=long_text,
                            doc_id=did, title="자람")
        self.assertFalse(healed.get("skipped"), "표식이 남은 문서를 무변경 스킵했다")
        self.assertTrue(ds.get_doc(self.store, did, owner="user:a")["verified"])

    def test_의도적으로_빈_문서는_계속_성공이다(self):
        out = ds.put_doc(self.store, owner="user:a", text="", title="빈 문서")
        got = ds.get_doc(self.store, out["doc_id"], owner="user:a")
        self.assertTrue(got["executed"])
        self.assertIs(got["verified"], True)
        self.assertEqual(got["text"], "")
        self.assertEqual(got["chunks"], 1)

    def test_edit_rechunk_no_orphans_and_skip_unchanged(self):
        long_text = "긴 본문. " * 800
        out = ds.put_doc(self.store, owner="user:a", text=long_text, title="편집")
        did = out["doc_id"]
        n_long = self._count_chunks(did)
        self.assertEqual(n_long, out["chunks"])
        again = ds.put_doc(self.store, owner="user:a", text=long_text,
                           doc_id=did, title="편집")
        self.assertTrue(again["skipped"])
        short_text = "짧아진 본문."
        edited = ds.put_doc(self.store, owner="user:a", text=short_text,
                            doc_id=did, title="편집")
        self.assertFalse(edited["skipped"])
        self.assertEqual(edited["replaced"], n_long)
        self.assertEqual(self._count_chunks(did), edited["chunks"])
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"])
        self.assertEqual(got["text"], short_text)

    def test_origin_is_kept_when_a_body_edit_omits_it(self):
        first = ds.put_doc(self.store, owner="user:a", text="첫 본문",
                           title="출처 문서", origin="source/first.md")
        did = first["doc_id"]
        edited = ds.put_doc(self.store, owner="user:a", text="바뀐 본문",
                            doc_id=did)
        self.assertTrue(edited["executed"])
        self.assertEqual(ds.get_doc(self.store, did, owner="user:a")["origin"],
                         "source/first.md")
        rows = self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $id RETURN c.source_file AS origin",
            {"id": _pk(did)})
        self.assertTrue(rows)
        self.assertTrue(all(r["origin"] == "source/first.md" for r in rows))

    def test_origin_only_edit_repairs_metadata_without_rechunking(self):
        first = ds.put_doc(self.store, owner="user:a", text="고정 본문",
                           title="출처 문서", origin="source/old.md")
        did = first["doc_id"]
        before_ids = self._chunk_ids(did)
        repaired = ds.put_doc(self.store, owner="user:a", text="고정 본문",
                              doc_id=did, origin="source/new.md")
        self.assertTrue(repaired["executed"])
        self.assertFalse(repaired["skipped"])
        self.assertEqual(repaired["replaced"], 0)
        self.assertEqual(self._chunk_ids(did), before_ids)
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"])
        self.assertEqual(got["origin"], "source/new.md")
        rows = self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $id RETURN c.source_file AS origin",
            {"id": _pk(did)})
        self.assertTrue(all(r["origin"] == "source/new.md" for r in rows))
        cleared = ds.put_doc(self.store, owner="user:a", text="고정 본문",
                             doc_id=did, origin="")
        self.assertFalse(cleared["skipped"])
        self.assertEqual(ds.get_doc(self.store, did, owner="user:a")["origin"], "")
        again = ds.put_doc(self.store, owner="user:a", text="고정 본문",
                           doc_id=did)
        self.assertTrue(again["skipped"])

    def test_owner_isolation_sec1(self):
        out = ds.put_doc(self.store, owner="user:a", text="alice 의 정본", title="t")
        did = out["doc_id"]
        ghost = did + "-does-not-exist"

        def same_as_missing(res, missing):
            strip = lambda d: {k: v for k, v in d.items() if k != "doc_id"}
            self.assertEqual(strip(res), strip(missing))
            self.assertNotIn(did, res.get("candidates", []))
            self.assertNotIn(did, res.get("hint", ""))

        got = ds.get_doc(self.store, did, owner="user:b")
        self.assertEqual(got["error"], "unknown doc_id")
        same_as_missing(got, ds.get_doc(self.store, ghost, owner="user:b"))
        dele = ds.delete_doc(self.store, did, owner="user:b")
        self.assertFalse(dele["found"])
        same_as_missing(dele, ds.delete_doc(self.store, ghost, owner="user:b"))
        same_as_missing(ds.reembed_doc(self.store, did, owner="user:b"),
                        ds.reembed_doc(self.store, ghost, owner="user:b"))
        same_as_missing(ds.extract_doc(self.store, did, owner="user:b"),
                        ds.extract_doc(self.store, ghost, owner="user:b"))
        put = ds.put_doc(self.store, owner="user:b", text="탈취 시도", doc_id=did)
        if pkns.enabled():
            self.assertTrue(put["executed"] and put["created"], put)
            self.assertEqual(ds.get_doc(self.store, did, owner="user:b")["text"], "탈취 시도")
        else:
            self.assertFalse(put["executed"], put)
            self.assertIn("doc_id unavailable", put["error"])
            self.assertNotIn("owner", put["error"])
        self.assertEqual(self._count_chunks(did), out["chunks"])
        mine = ds.get_doc(self.store, did, owner="user:a")
        self.assertEqual(mine["text"], "alice 의 정본")

    def test_an_ownerless_document_cannot_be_claimed_by_a_re_put(self):
        did = ds.put_doc(self.store, owner="user:a", text="레거시 정본", title="t")["doc_id"]
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.owner_id = ''",
                       {"d": _pk(did)})
        put = ds.put_doc(self.store, owner="user:b", text="탈취 시도", doc_id=did)
        if pkns.enabled():
            self.assertTrue(put["executed"], put)
            row = self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d RETURN d.owner_id AS o",
                                 {"d": _pk(did)})
            self.assertEqual(row[0]["o"], "")
        else:
            self.assertFalse(put["executed"], put)
            self.assertIn("doc_id unavailable", put["error"])
            self.assertEqual(ds._meta(self.store, did)["owner_id"], "")
            self.assertEqual(ds.get_doc(self.store, did)["text"], "레거시 정본")

    _PARAS = ("첫 문단입니다.\n\n", "둘째 문단입니다.\n\n", "셋째 문단입니다.\n\n")

    def _put_three(self, owner, doc_id):
        text = "".join(self._PARAS)
        starts = [0, len(self._PARAS[0]), len(self._PARAS[0]) + len(self._PARAS[1])]
        out = ds.put_doc(self.store, owner=owner, text=text, doc_id=doc_id, title="t",
                         boundaries=starts, max_chars=64)
        self.assertEqual(out["chunks"], 3)
        return text

    def _drop_meta(self, doc_id, owner="user:a"):
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d DELETE d", {"d": _pk(doc_id, owner)})

    def _chunk_owners(self, doc_id, owner="user:a"):
        return {r["o"] for r in self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $d RETURN c.owner_id AS o", {"d": _pk(doc_id, owner)})}

    def test_메타_없는_3청크를_1청크_re_put_이_치유한다(self):
        did = "d-rv12-metaless"
        self._put_three("user:a", did)
        ids = self._chunk_ids(did)
        ds.apply_embeddings(self.store, did, {i: [[1.0, 0, 0, 0]] for i in ids}, owner="user:a")
        self._drop_meta(did)

        out = ds.put_doc(self.store, owner="user:a", text="한 청크 본문.", doc_id=did,
                         title="t")
        self.assertTrue(out["executed"], out)
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got.get("executed"), got)
        self.assertTrue(got["verified"])
        self.assertEqual((out["chunks"], out["replaced"]), (1, 3))
        self.assertEqual(got["text"], "한 청크 본문.")
        self.assertEqual(self._count_chunks(did), 1)
        self.assertEqual(self._count(
            "MATCH (v:ChunkVec) WHERE v.doc_id = $d RETURN count(v) AS c", {"d": _pk(did)}), 0)
        self.assertTrue(ds.put_doc(self.store, owner="user:a", text="한 청크 본문.",
                                   doc_id=did, title="t")["skipped"])

    def test_꼬리_청크가_남은_문서는_같은_본문_re_put_이_스킵하지_않는다(self):
        did = ds.put_doc(self.store, owner="user:a", text="짧은 본문.", title="t")["doc_id"]
        for i in (1, 2):
            self.store.run(
                "CREATE (c:Chunk {chunk_id:$id, doc_id:$d, owner_id:'user:a', text:'꼬리', "
                "source_file:'', chunk_index:$i, char_start:100, char_end:102})",
                {"id": _pk(ds.chunk_id_of(did, i)), "d": _pk(did), "i": i})
        self.assertIn("3 of 1", ds.get_doc(self.store, did, owner="user:a")["error"])

        healed = ds.put_doc(self.store, owner="user:a", text="짧은 본문.", doc_id=did,
                            title="t")
        self.assertFalse(healed.get("skipped"), "꼬리가 남은 문서를 무변경 스킵했다")
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"], got)
        self.assertEqual(self._count_chunks(did), 1)
        self.assertTrue(ds.chunks_intact(self.store, did, owner="user:a"))

    def test_쓰기_창_표식이_남은_문서를_re_put_이_치유한다(self):
        old = "짧은 옛 본문."
        did = ds.put_doc(self.store, owner="user:a", text=old, title="t")["doc_id"]
        new = self._put_three("user:a", "d-rv12-scratch")
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.chunk_count = -1",
                       {"d": _pk(did)})
        self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d DETACH DELETE c", {"d": _pk(did)})
        for i, piece in enumerate(self._PARAS[:2]):
            self.store.run(
                "CREATE (c:Chunk {chunk_id:$id, doc_id:$d, owner_id:'user:a', text:$t, "
                "source_file:'', chunk_index:$i, char_start:0, char_end:1})",
                {"id": _pk(ds.chunk_id_of(did, i)), "d": _pk(did), "t": piece, "i": i})
        self.assertIn("rewritten", ds.get_doc(self.store, did, owner="user:a")["error"])

        same = ds.put_doc(self.store, owner="user:a", text=old, doc_id=did, title="t")
        self.assertFalse(same.get("skipped"))
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"], got)
        self.assertEqual((got["text"], self._count_chunks(did)), (old, 1))

        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.chunk_count = -1",
                       {"d": _pk(did)})
        ds.put_doc(self.store, owner="user:a", text=new, doc_id=did, title="t")
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"], got)
        self.assertEqual(got["text"], new)

    def test_메타_없는_남의_청크는_덮지도_지우지도_않는다(self):
        did = "d-rv12-foreign"
        self._put_three("user:b", did)
        self._drop_meta(did, owner="user:b")

        dele = ds.delete_doc(self.store, did, owner="user:a")
        self.assertFalse(dele["found"], dele)
        self.assertEqual(self._count_chunks(did, owner="user:b"), 3)

        put = ds.put_doc(self.store, owner="user:a", text="가져가기", doc_id=did, title="t")
        if pkns.enabled():
            self.assertTrue(put["executed"], put)
            self.assertEqual(self._chunk_owners(did, owner="user:b"), {"user:b"})
        else:
            self.assertFalse(put["executed"], put)
            self.assertIn("doc_id unavailable", put["error"])
            self.assertEqual(self._chunk_owners(did, owner="user:b"), {"user:b"})
            self.assertIsNone(ds._meta(self.store, did, owner="user:b"))

        mine = ds.delete_doc(self.store, did, owner="user:b")
        self.assertTrue(mine["found"], mine)
        self.assertEqual((mine["deleted_chunks"], self._count_chunks(did, owner="user:b")), (3, 0))

    def test_메타_없는_무소유_청크는_누구도_가져가지_못한다(self):
        if pkns.enabled():
            return
        did = "d-rv12-ownerless"
        self._put_three("user:a", did)
        self._drop_meta(did)
        self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d SET c.owner_id = ''", {"d": _pk(did)})
        put = ds.put_doc(self.store, owner="user:a", text="가져가기", doc_id=did, title="t")
        self.assertFalse(put["executed"], put)
        self.assertEqual(self._chunk_owners(did), {""})
        self.assertEqual(self._count_chunks(did), 3)

    def test_메타가_내_것이면_무소유_레거시_청크도_내_문서로_다시_쓴다(self):
        if pkns.enabled():
            return
        did = ds.put_doc(self.store, owner="user:a", text="레거시 본문", title="t")["doc_id"]
        self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d SET c.owner_id = ''", {"d": _pk(did)})
        out = ds.put_doc(self.store, owner="user:a", text="고친 본문", doc_id=did, title="t")
        self.assertTrue(out["executed"], out)
        self.assertEqual(ds.get_doc(self.store, did, owner="user:a")["text"], "고친 본문")
        self.assertEqual(self._chunk_owners(did), {"user:a"})

    def test_delete_removes_chunks_and_meta(self):
        out = ds.put_doc(self.store, owner="user:a", text="지울 문서", title="d")
        did = out["doc_id"]
        res = ds.delete_doc(self.store, did, owner="user:a")
        self.assertTrue(res["executed"] and res["deleted_meta"])
        self.assertEqual(self._count_chunks(did), 0)
        self.assertIn("error", ds.get_doc(self.store, did, owner="user:a"))
        self.assertTrue(ds.delete_doc(self.store, did, owner="user:a")["executed"])

    def test_purge_cascade_covers_ssot(self):
        from api import query as q
        ds.put_doc(self.store, owner="user:gone", text="탈퇴 회원의 정본 " * 50)
        ds.put_doc(self.store, owner="user:stay", text="남는 회원의 정본")
        out = q.purge_owner("user:gone", store=self.store)
        self.assertTrue(out["executed"])
        self.assertGreater(out["deleted"].get("Chunk", 0), 0)
        self.assertGreater(out["deleted"].get("_DocMeta", 0), 0)
        rows = self.store.run(
            "MATCH (c:Chunk) WHERE c.owner_id = $o RETURN count(c) AS c",
            {"o": "user:stay"})
        self.assertGreater(int(rows[0]["c"]), 0)

    def test_p2_file_ingest_via_docstore(self):
        text = "# 문서\n\n" + "본문. " * 300
        origin = "CONTEXT/reference-docs/A/001-doc.md"
        did = ds.doc_id_for_origin("user:a", origin)
        starts = list(range(0, len(text), 120))
        res = ds.put_doc(self.store, owner="user:a", text=text, doc_id=did,
                         title="문서", origin=origin, layer="G-A",
                         boundaries=starts, link=False)
        self.assertTrue(res["executed"] and not res["skipped"])
        self.assertGreater(res["chunks"], 1)
        self.assertEqual(ds._meta(self.store, did, owner="user:a").get("content_hash"), res["content_hash"])
        again = ds.put_doc(self.store, owner="user:a", text=text, doc_id=did,
                           title="문서", origin=origin, layer="G-A",
                           boundaries=starts, link=False)
        self.assertTrue(again["skipped"])
        got = ds.get_doc(self.store, did, owner="user:a")
        self.assertTrue(got["verified"])
        self.assertEqual(got["text"], text)
        lyr = self.store.run("MATCH (c:Chunk) WHERE c.doc_id=$d RETURN DISTINCT c.layer AS l",
                             {"d": _pk(did)})
        self.assertEqual([r["l"] for r in lyr], ["G-A"])

    def test_extract_apply_and_node_context(self):
        from api import query as q
        text = ("# 노트\n\n## quantum\n\n얽힘의 핵심 정리.\n\n본문에서 quantum 을 "
                "여러 번 다룬다.\n")
        out = ds.put_doc(self.store, owner="user:a", text=text, title="노트")
        did = out["doc_id"]
        prop = ds.extract_doc(self.store, did, owner="user:a")
        self.assertEqual([c["title"] for c in prop["candidates"]], ["quantum"])
        self.assertNotIn("applied", prop)
        self.assertEqual(prop["domain"], "")
        deny = ds.extract_doc(self.store, did, owner="user:a", apply=True)
        self.assertFalse(deny["executed"])
        self.assertIn("no topic", deny["error"])
        ds.put_doc(self.store, owner="user:a", doc_id=did, title="노트",
                   text="---\ndomain: physics\n---\n" + text)
        ap = ds.extract_doc(self.store, did, owner="user:a", apply=True)
        self.assertEqual(ap["applied"]["created"], 1)
        self.assertEqual(ap["domain"], "physics")
        self.assertGreater(ap["mentions"], 0)
        row = self.store.run("MATCH (c:Concept) WHERE c.concept_id=$i "
                             "RETURN c.status AS s, c.one_liner AS ol, c.domain AS d",
                             {"i": _pk("concept:quantum")})
        self.assertEqual(row[0]["s"], "proposed")
        self.assertEqual(row[0]["ol"], "얽힘의 핵심 정리.")
        self.assertEqual(row[0]["d"], "physics")
        ap2 = ds.extract_doc(self.store, did, owner="user:a", apply=True)
        self.assertEqual(ap2["applied"], {"created": 0, "matched": 1, "created_ids": []})
        self.assertIn("error", ds.extract_doc(self.store, did, owner="user:b"))
        ctx = q.node_context(owner="user:a", node="concept:quantum", store=self.store)
        self.assertTrue(ctx["executed"])
        self.assertEqual(ctx["one_liner"], "얽힘의 핵심 정리.")
        self.assertEqual(ctx["arm"], "mentions")
        self.assertGreater(len(ctx["excerpts"]), 0)
        self.assertEqual(ctx["excerpts"][0]["doc_title"], "노트")
        self.assertIn("quantum", ctx["excerpts"][0]["excerpt"])
        miss = q.node_context(owner="user:a", node="concept:ghost", store=self.store)
        self.assertFalse(miss["executed"])

    def test_extract_preview_inherits_frontmatter_or_authored_topic_without_writes(self):
        for index, (front, topic, expected) in enumerate([
                ("physics", "biology", "physics"), ("", "biology", "biology"), ("", "", "")]):
            with self.subTest(front=front, topic=topic):
                text = (f"---\ndomain: {front}\n---\n" if front else "") + f"# Note {index}\n\n## Candidate {index}\n\nBody."
                did = ds.put_doc(self.store, owner="user:a", doc_id=f"preview-topic-{index}",
                                 text=text, topic=topic)["doc_id"]
                before_doc = ds.get_doc(self.store, did, owner="user:a")
                before_nodes = self.store.run("MATCH (n:Concept) RETURN n.concept_id AS id, "
                                              "n.domain AS domain ORDER BY id")
                before_mentions = self.store.run("MATCH ()-[r:MENTIONS]->() RETURN count(r) AS n")
                for candidates in [None, [{"title": f"Caller edited candidate {index}"}]]:
                    preview = ds.extract_doc(self.store, did, owner="user:a", candidates=candidates)
                    self.assertTrue(preview["executed"])
                    self.assertEqual(preview["domain"], expected)
                    self.assertNotIn("applied", preview)
                self.assertEqual(ds.get_doc(self.store, did, owner="user:a"), before_doc)
                self.assertEqual(self.store.run("MATCH (n:Concept) RETURN n.concept_id AS id, "
                                                "n.domain AS domain ORDER BY id"), before_nodes)
                self.assertEqual(self.store.run("MATCH ()-[r:MENTIONS]->() RETURN count(r) AS n"),
                                 before_mentions)
                applied = ds.extract_doc(self.store, did, owner="user:a", apply=True,
                                         candidates=[{"title": f"Caller edited candidate {index}"}])
                if expected:
                    self.assertEqual(applied["domain"], expected)
                else:
                    self.assertFalse(applied["executed"])
                    self.assertIn("no topic", applied["error"])

    def test_extract_preview_inherits_derived_topic(self):
        self.store.run("MERGE (n:Concept {concept_id:$id}) SET n.owner_id='user:a', "
                       "n.title='Astronomy Seed', n.domain='astronomy'", {"id": _pk("concept:seed")})
        did = ds.put_doc(self.store, owner="user:a", text="# Note\n\n## Candidate\n\nAstronomy Seed.")["doc_id"]
        self.store.run("MATCH (n:Concept) WHERE n.concept_id=$id SET n.domain=''",
                       {"id": _pk(mirror_id(did))})
        self.store.run("MATCH (ch:Chunk), (n:Concept) WHERE ch.doc_id=$d AND n.concept_id=$id "
                       "MERGE (ch)-[:MENTIONS]->(n)", {"d": _pk(did), "id": _pk("concept:seed")})
        preview = ds.extract_doc(self.store, did, owner="user:a")
        self.assertEqual(preview["domain"], "astronomy")
        self.assertEqual(ds.extract_doc(self.store, did, owner="user:a", apply=True)["domain"],
                         preview["domain"])

    def test_extract_preview_denies_foreign_and_unreadable_documents_with_edited_candidates(self):
        did = ds.put_doc(self.store, owner="user:a", text="# Note\n\n## Candidate\n\nBody.")["doc_id"]
        edited = [{"title": "Caller edited candidate"}]
        foreign = ds.extract_doc(self.store, did, owner="user:b", candidates=edited)
        self.assertFalse(foreign["executed"])
        self.assertEqual(foreign["error"], "unknown doc_id")
        self.assertNotIn("domain", foreign)
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id=$id SET d.chunk_count=-1", {"id": _pk(did)})
        unreadable = ds.extract_doc(self.store, did, owner="user:a", candidates=edited)
        self.assertFalse(unreadable["executed"])
        self.assertIn("rewritten", unreadable["error"])
        self.assertNotIn("domain", unreadable)

    def test_ensure_rule_relinks_stale_links_once_and_stamps(self):
        from engines import mentions_link as ml
        self.store.run("MERGE (c:Concept {concept_id: $i}) SET c.owner_id = 'user:a', "
                       "c.title = 'Vinc Design Hub', c.domain = 'design'",
                       {"i": _pk("concept:design-hub")})
        filler = " ".join(f"w{i}" for i in range(20))
        far = ds.put_doc(self.store, owner="user:a", title="far",
                         text=f"vinc {filler} design {filler} hub")["doc_id"]
        near = ds.put_doc(self.store, owner="user:a", title="near",
                          text="the design hub inside vinc holds the tokens")["doc_id"]

        def links(doc_id):
            rows = self.store.run(
                "MATCH (ch:Chunk)-[m:MENTIONS]->(c:Concept) WHERE ch.doc_id = $d "
                "RETURN c.concept_id AS cid", {"d": _pk(doc_id)}) or []
            return sorted(r["cid"] for r in rows)

        self.assertEqual(links(far), [], "새 규칙에서는 흩어진 토큰이 걸리면 안 된다")
        self.assertEqual(links(near), ["concept:design-hub"])
        self.store.run(
            "MATCH (ch:Chunk), (c:Concept) WHERE ch.doc_id = $d AND c.concept_id = $i "
            "MERGE (ch)-[m:MENTIONS]->(c) SET m.method = 'title'",
            {"d": _pk(far), "i": _pk("concept:design-hub")})
        self.assertEqual(links(far), ["concept:design-hub"])

        first = ml.ensure_rule(self.store)
        self.assertTrue(first["executed"] and first["changed"], first)
        self.assertEqual(first["previous"], "", "표식이 없으면 바뀐 것으로 친다")
        self.assertEqual(links(far), [], "재링크가 옛 규칙의 링크를 지웠어야 한다")
        self.assertEqual(links(near), ["concept:design-hub"])

        second = ml.ensure_rule(self.store)
        self.assertTrue(second["executed"])
        self.assertFalse(second["changed"], "표식이 같으면 두 번 돌지 않는다")
        self.assertEqual(second["previous"], ml.MENTIONS_RULE)

    def test_domains_census_counts_untopiced(self):
        from api import query as q
        self.store.run("MERGE (c:Concept {concept_id: $i}) SET c.owner_id = 'user:a', "
                       "c.title = 'untopiced', c.domain = ''",
                       {"i": _pk("concept:untopiced")})
        res = q.domains(owner="user:a", store=self.store)
        self.assertTrue(res["executed"])
        row = next((r for r in res["rows"] if r["domain"] == "(none)"), None)
        self.assertIsNotNone(row, "무주제 행이 센서스에 없다")
        self.assertGreaterEqual(row["concepts"], 1)

    def test_extracted_concept_enters_the_next_delta(self):
        from api import sync
        text = ("---\ndomain: physics\n---\n"
                "# 노트\n\n## entropy\n\n무질서의 척도.\n\n본문에서 entropy 를 또 다룬다.\n")
        did = ds.put_doc(self.store, owner="user:a", text=text, title="노트")["doc_id"]
        first = sync.export_delta(owner="user:a", since=0, domains=[""], store=self.store)
        cursor = first["next_cursor"]

        ap = ds.extract_doc(self.store, did, owner="user:a", apply=True)
        self.assertEqual(ap["applied"]["created"], 1)
        row = self.store.run("MATCH (c:Concept) WHERE c.concept_id=$i "
                             "RETURN c.sync_seq AS seq, c.rev AS rev, c.created AS cr, "
                             "c.updated_at AS ua", {"i": _pk("concept:entropy")})[0]
        self.assertIsNotNone(row["seq"], "추적열 미기록 — delta 가 이 개념을 영영 못 본다")
        self.assertGreater(int(row["seq"]), cursor)
        self.assertEqual(int(row["rev"]), 1)
        self.assertEqual(row["cr"], row["ua"])

        got = sync.export_delta(owner="user:a", since=cursor, domains=["physics"],
                                store=self.store)
        self.assertIn("concept:entropy", [n["id"] for n in got["nodes"]])

    def test_node_context_projects_record_note(self):
        import json
        from api import query as q
        self.store.run("MERGE (c:Concept {concept_id:$i}) "
                       "SET c.title='X', c.owner_id='user:a'",
                       {"i": _pk("concept:x")})
        self.store.run(
            "MERGE (r:Record {record_id:$i}) "
            "SET r.title='카드1', r.owner_id='user:a', r.props=$p",
            {"i": _pk("rec:1"),
             "p": json.dumps({"note": "이건 주의할 점이다."}, ensure_ascii=False)})
        self.store.run(
            "MERGE (r:Record {record_id:$i}) "
            "SET r.title='카드2', r.owner_id='user:a', r.props=$p",
            {"i": _pk("rec:2"),
             "p": json.dumps({"one_liner": "one_liner 로만 실린 경우."}, ensure_ascii=False)})
        for rid in ("rec:1", "rec:2"):
            self.store.run(
                "MATCH (r:Record {record_id:$r}), (c:Concept {concept_id:$c}) "
                "MERGE (r)-[:ATTACHES_TO]->(c)",
                {"r": _pk(rid), "c": _pk("concept:x")})
        ctx = q.node_context(owner="user:a", node="concept:x", store=self.store)
        notes = {i["id"]: i["note"] for i in ctx["links"]["items"] if i["type"] == "ATTACHES_TO"}
        self.assertEqual(notes["rec:1"], "이건 주의할 점이다.")
        self.assertEqual(notes["rec:2"], "one_liner 로만 실린 경우.")

    def test_ledger_drilldown_matches_aggregate(self):
        from api import query as q
        for cid in ("a", "b", "c"):
            self.store.run("MERGE (n:Concept {concept_id:$id}) SET n.title=$id, "
                           "n.domain='phys', n.owner_id='user:a'", {"id": f"concept:{cid}"})
        self.store.run("MERGE (e:Episode {episode_id:'ep1'}) SET e.owner_id='user:a', "
                       "e.title='E'")
        self.store.run("MATCH (e:Episode {episode_id:'ep1'}), (c:Concept {concept_id:'concept:a'}) "
                       "MERGE (e)-[:ABOUT]->(c)")
        self.store.run("MERGE (r:Record {record_id:'rc1'}) SET r.owner_id='user:a', r.title='R'")
        self.store.run("MATCH (r:Record {record_id:'rc1'}), (c:Concept {concept_id:'concept:b'}) "
                       "MERGE (r)-[:ATTACHES_TO {type:'x'}]->(c)")
        self.store.run("MATCH (a:Concept {concept_id:'concept:a'}), (b:Concept {concept_id:'concept:b'}) "
                       "MERGE (a)-[:RELATED_TO]->(b)")
        led = q.ledger(owner="user:a", domain="phys", store=self.store)
        row = next(r for r in led["rows"] if r["domain"] == "phys")
        for mark in ("episodic", "record", "unsourced", "connected", "gateway", "orphan"):
            dd = q.ledger_drilldown(owner="user:a", domain="phys", mark=mark, store=self.store)
            self.assertTrue(dd["executed"])
            self.assertEqual(dd["total"], row[mark],
                             f"{mark}: 드릴다운 {dd['total']} != 원장 {row[mark]}")
        epi = q.ledger_drilldown(owner="user:a", domain="phys", mark="episodic", store=self.store)
        self.assertEqual([i["concept_id"] for i in epi["items"]], ["concept:a"])
        self.assertIn("error", q.ledger_drilldown(owner="user:a", domain="phys",
                                                  mark="bogus", store=self.store))

    def test_ledger_drilldown_root_and_subtree(self):
        from api import query as q
        for cid, dom in (("r1", "phys"), ("r2", "phys/sub"), ("r3", "chem")):
            self.store.run(
                "MERGE (n:Concept {concept_id:$id}) SET n.title=$id, "
                "n.domain=$dom, n.owner_id='user:a'",
                {"id": _pk(f"concept:{cid}"), "dom": dom},
            )
        self.store.run(
            "MERGE (n:Concept {concept_id:$id}) SET n.title='linked', "
            "n.domain='phys', n.owner_id='user:a'",
            {"id": _pk("concept:linked")},
        )
        self.store.run(
            "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
            "MERGE (a)-[:RELATED_TO]->(b)",
            {"a": _pk("concept:linked"), "b": _pk("concept:r1")},
        )
        root_dd = q.ledger_drilldown(owner="user:a", domain="", mark="orphan", store=self.store)
        self.assertTrue(root_dd["executed"])
        root_ids = {i["concept_id"] for i in root_dd["items"]}
        self.assertEqual(root_ids, {"concept:r2", "concept:r3"})
        self.assertEqual({i["domain"] for i in root_dd["items"]}, {"phys/sub", "chem"})
        exact_dd = q.ledger_drilldown(owner="user:a", domain="phys", mark="orphan", subtree=False, store=self.store)
        self.assertEqual([i["concept_id"] for i in exact_dd["items"]], [])
        sub_dd = q.ledger_drilldown(owner="user:a", domain="phys", mark="orphan", subtree=True, store=self.store)
        self.assertEqual([i["concept_id"] for i in sub_dd["items"]], ["concept:r2"])

    def _mention_link_count(self):
        rows = self.store.run("MATCH (ch:Chunk)-[m:MENTIONS]->() RETURN count(m) AS n") or []
        return int((rows[0].get("n") if rows else 0) or 0)

    def test_ensure_rule_reaches_chunks_whose_owner_was_never_stamped(self):
        from engines import mentions_link as ml
        self.store.run("MERGE (c:Concept {concept_id:$i}) SET c.owner_id='user:a', "
                       "c.title='Design Hub', c.domain='design'",
                       {"i": _pk("concept:design-hub")})
        ds.put_doc(self.store, owner="user:a", title="note",
                   text="the design hub holds the tokens")
        self.assertEqual(self._mention_link_count(), 1, "put_doc 경로는 원래 된다")
        self.store.run("MATCH (c:Chunk) SET c.owner_id = ''")
        self.store.run("CREATE (c:Chunk {chunk_id:'orphan1', doc_id:'no-such-doc', "
                       "text:'unrelated', owner_id:'user:b', source_file:''})")
        self.store.run("MATCH (ch:Chunk)-[m:MENTIONS]->() DELETE m")
        self.assertEqual(self._mention_link_count(), 0)

        res = ml.ensure_rule(self.store)
        self.assertTrue(res["changed"], res)
        self.assertEqual(self._mention_link_count(), 1,
                         "문서의 청크는 owner 를 되찾아 재링크돼야 한다")

    def test_ownerless_orphan_chunk_is_reported_not_hidden(self):
        from engines import mentions_link as ml
        self.store.run("CREATE (c:Chunk {chunk_id:'orphan1', doc_id:'no-such-doc', "
                       "text:'x', owner_id:'', source_file:''})")
        res = ml.ensure_rule(self.store)
        self.assertEqual(res["ownerless_remaining"], 1,
                         "귀속 못 한 청크가 응답에 드러나야 한다")

    def _seed_mention_doc(self, owner="user:a", topic=None):
        for cid, dom in (("concept:beta", "phys"), ("concept:delta", "phys"),
                         ("concept:gamma", "math")):
            self.store.run(
                "MERGE (n:Concept {concept_id:$id}) SET n.title=$t, n.domain=$d, "
                "n.owner_id=$o", {"id": _pk(cid, owner), "t": cid.split(":")[1],
                                  "d": dom, "o": owner})
        paras = ["beta gamma 문단 하나.", "beta gamma 문단 둘.", "delta gamma 문단 셋.",
                 "delta 문단 넷.", "무관한 문단 다섯."]
        text, starts, pos = "", [], 0
        for p in paras:
            starts.append(pos)
            block = p + "\n\n"
            text += block
            pos += len(block)
        out = ds.put_doc(self.store, owner=owner, text=text, title="언급",
                         boundaries=starts, max_chars=64, topic=topic)
        self.assertEqual(out["chunks"], len(paras))
        return out["doc_id"]

    def test_list_docs_primary_concept_in_topic(self):
        did = self._seed_mention_doc()
        doc = next(d for d in ds.list_docs(self.store, owner="user:a")["docs"]
                   if d["doc_id"] == did)
        self.assertEqual(doc["topic"], "phys")
        self.assertEqual(doc["topics"], ["phys", "math"])
        self.assertEqual(doc["primary_concept_id"], "concept:beta")
        self.assertEqual(doc["primary_concept_title"], "beta")

    def test_list_docs_unmentioned_doc_has_no_landing(self):
        out = ds.put_doc(self.store, owner="user:a", text="아무 개념도 안 부르는 글.",
                         title="고아")
        doc = next(d for d in ds.list_docs(self.store, owner="user:a")["docs"]
                   if d["doc_id"] == out["doc_id"])
        self.assertEqual((doc["topic"], doc["topics"]), ("", []))
        self.assertEqual((doc["primary_concept_id"], doc["primary_concept_title"]), ("", ""))

    def _doc_row(self, did, owner="user:a"):
        return next(d for d in ds.list_docs(self.store, owner=owner)["docs"]
                    if d["doc_id"] == did)

    def test_authored_topic_wins_and_leads_the_topics_list(self):
        did = self._seed_mention_doc(topic="bio/lab")
        doc = self._doc_row(did)
        self.assertEqual(doc["topic"], "bio/lab", "적힌 주제가 파생(phys)을 이겨야 한다")
        self.assertEqual(doc["topics"][0], "bio/lab")
        self.assertIn("phys", doc["topics"], "파생 주제는 뒤에 남는다(발견은 유효)")

    def test_topic_applies_even_when_the_text_is_unchanged(self):
        did = self._seed_mention_doc()
        again = ds.put_doc(self.store, owner="user:a", doc_id=did,
                           text=self._doc_text(did), title="언급", topic="bio/lab")
        self.assertTrue(again["skipped"], "본문이 같으면 건너뛴 판이어야 한다")
        self.assertEqual(again.get("topic"), "bio/lab", "건너뛰어도 주제는 적힌다")
        self.assertEqual(self._doc_row(did)["topic"], "bio/lab")

    def _doc_text(self, did):
        rows = self.store.run("MATCH (c:Chunk) WHERE c.doc_id = $d "
                              "RETURN c.text AS t, c.chunk_id AS i", {"d": _pk(did)}) or []
        return "".join(r["t"] for r in sorted(rows, key=lambda r: r["i"]))

    def test_authored_topic_survives_a_rewrite_that_does_not_pass_one(self):
        did = self._seed_mention_doc(topic="bio/lab")
        ds.put_doc(self.store, owner="user:a", doc_id=did, text="개념을 안 부르는 새 본문.")
        self.assertEqual(self._doc_row(did)["topic"], "bio/lab")

    def test_authored_topic_lands_on_the_document_when_nothing_matches_it(self):
        did = self._seed_mention_doc(topic="bio/lab")
        doc = self._doc_row(did)
        self.assertEqual(doc["primary_concept_id"], "concept:doc." + did)
        self.assertEqual(doc["primary_concept_title"], "언급")

    def test_mention_tally_owner_isolated(self):
        self._seed_mention_doc(owner="user:a")
        self.store.run("MERGE (n:Concept {concept_id:$i}) SET n.title='gamma', "
                       "n.domain='math', n.owner_id='user:b'",
                       {"i": _pk("concept:gamma-b", "user:b")})
        tally = ds.mention_tally(self.store, owner="user:a")
        self.assertNotIn("concept:gamma-b", tally.cdom)
        self.assertEqual(ds.mention_tally(self.store, owner="user:b").con, {})

    def test_doc_context_gives_concepts_sections_and_chunks(self):
        did = self._seed_mention_doc()
        ctx = ds.doc_context(self.store, did, owner="user:a")
        self.assertTrue(ctx["executed"])
        self.assertEqual(ctx["concepts"][0]["id"], "concept:gamma")
        self.assertEqual({c["id"] for c in ctx["concepts"]},
                         {"concept:beta", "concept:delta", "concept:gamma"})
        self.assertEqual(ctx["concepts"][0]["count"], 3)
        text = ds.get_doc(self.store, did, owner="user:a")["text"]
        self.assertEqual(len(ctx["chunks"]), 5)
        self.assertEqual([c["index"] for c in ctx["chunks"]], [0, 1, 2, 3, 4])
        self.assertTrue(text[ctx["chunks"][2]["char_start"]:].startswith("delta gamma 문단 셋."))
        self.assertEqual(ctx["sections"], [])

    def test_doc_context_outline_reads_every_depth_with_the_guards(self):
        text = ("---\ntags: [a]\n---\n\n# 제목\n\n본문\n\n## 절\n\n"
                "```\n## 펜스 안은 제목이 아니다\n```\n\n#### 깊은 절\n\n끝\n")
        did = ds.put_doc(self.store, owner="user:a", text=text, title="목차")["doc_id"]
        ctx = ds.doc_context(self.store, did, owner="user:a")
        self.assertEqual([(s["title"], s["level"]) for s in ctx["sections"]],
                         [("제목", 1), ("절", 2), ("깊은 절", 4)])
        for s in ctx["sections"]:
            self.assertTrue(text[s["char_start"]:].startswith("#"), s)

    def test_doc_context_counts_decisions_not_only_concepts(self):
        self.store.run("MERGE (n:Decision {decision_id:$i}) "
                       "SET n.title='gamma', n.domain='phys', n.owner_id='user:a'",
                       {"i": _pk("decision:gamma-call")})
        did = self._seed_mention_doc()
        ctx = ds.doc_context(self.store, did, owner="user:a")
        self.assertIn("decision:gamma-call", [c["id"] for c in ctx["concepts"]])

    def test_doc_context_owner_guard(self):
        did = self._seed_mention_doc(owner="user:a")
        self.assertFalse(ds.doc_context(self.store, did, owner="user:b")["executed"])
        self.assertFalse(ds.doc_context(self.store, "d-nope", owner="user:a")["executed"])

    def test_needs_embed_and_reembed(self):
        out = ds.put_doc(self.store, owner="user:a", text="편집 저장. " * 40, title="편집")
        did = out["doc_id"]
        self.assertTrue(out["needs_embed"])
        self.assertIn(did, ds.stale_docs(self.store, owner="user:a"))

        def vecs():
            return self._count("MATCH (v:ChunkVec) WHERE v.doc_id=$d RETURN count(v) AS c",
                               {"d": _pk(did)})

        ds.apply_embeddings(self.store, did, {c: [[1.0, 0.0, 0.0, 0.0]]
                                              for c in self._chunk_ids(did)}, owner="user:a")
        self.assertFalse(ds.get_doc(self.store, did, owner="user:a")["needs_embed"])
        self.assertGreater(vecs(), 0)

        r = ds.reembed_doc(self.store, did, owner="user:a")
        self.assertTrue(r["executed"] and r["queued"], r)
        self.assertTrue(ds.get_doc(self.store, did, owner="user:a")["needs_embed"],
                        "reembed 가 큐에 안 되돌렸다 — 워커가 다시 안 잡는다")
        self.assertIn(did, {c["doc_id"] for c in ds.pending_embed_chunks(self.store)})
        self.assertGreater(vecs(), 0, "옛 벡터는 워커가 새로 넣을 때까지 검색에 답해야 한다")
        self.assertIn("error", ds.reembed_doc(self.store, did, owner="user:b"))

    def test_worker_apply_stamps_each_chunk_vector_runtime(self):
        out = ds.put_doc(self.store, owner="user:a", text="runtime provenance " * 30,
                         title="Encoder runtime")
        did = out["doc_id"]
        chunks = self.store.run(
            "MATCH (c:Chunk) WHERE c.doc_id = $d RETURN c.chunk_id AS id", {"d": _pk(did)})
        embeddings = {row["id"]: [[1.0, 0.0, 0.0, 0.0]] for row in chunks}
        ds.apply_embeddings(self.store, did, embeddings, "ort=1.30.0;tok=0.23.2;np=2.5.3", owner="user:a")
        stamped = self.store.run(
            "MATCH (v:ChunkVec) WHERE v.doc_id = $d "
            "RETURN DISTINCT v.encoder_runtime AS runtime", {"d": _pk(did)})
        self.assertEqual(stamped, [{"runtime": "ort=1.30.0;tok=0.23.2;np=2.5.3"}])

    def test_인코딩_중_바뀐_본문의_벡터는_거절한다(self):
        d = ds.put_doc(self.store, owner="user:a", text="옛 본문 alpha", title="T")
        did = d["doc_id"]
        pend = [c for c in ds.pending_embed_chunks(self.store) if c["doc_id"] == did]
        h = pend[0]["content_hash"]
        self.assertEqual(h, d["content_hash"])
        vecs = {c["chunk_id"]: [[1.0, 0.0, 0.0, 0.0]] for c in pend}

        ds.put_doc(self.store, owner="user:a", text="새 본문 beta", title="T", doc_id=did)
        r = ds.apply_embeddings(self.store, did, vecs, content_hash=h, owner="user:a")
        self.assertEqual((r["executed"], r.get("error")), (False, "content_changed"), r)
        self.assertTrue(ds.get_doc(self.store, did, owner="user:a")["needs_embed"], "옛 본문 벡터로 큐가 비었다")
        self.assertEqual(self._count("MATCH (v:ChunkVec) WHERE v.doc_id=$d RETURN count(v) AS c",
                                     {"d": _pk(did)}), 0, "거절했는데 뭔가 썼다")

        h2 = [c for c in ds.pending_embed_chunks(self.store) if c["doc_id"] == did][0]["content_hash"]
        r = ds.apply_embeddings(self.store, did, vecs, content_hash=h2, owner="user:a")
        self.assertTrue(r["executed"], r)
        self.assertFalse(ds.get_doc(self.store, did, owner="user:a")["needs_embed"])

    def test_임베딩_대기열은_owner_마다_돌아가며_낸다(self):
        bulk = [ds.put_doc(self.store, owner="user:big", text=f"대량 적재 본문 {i}. " * 20,
                           title=f"B{i}")["doc_id"] for i in range(6)]
        small = ds.put_doc(self.store, owner="user:small", text="작은 쪽 본문. " * 20,
                           title="S")["doc_id"]

        def picked(limit):
            return list(dict.fromkeys(
                c["doc_id"] for c in ds.pending_embed_chunks(self.store, limit=limit)))
        self.assertEqual(picked(3), [bulk[0], small, bulk[1]], "작은 쪽이 대량 적재 뒤로 밀렸다")
        self.assertEqual(picked(8), [bulk[0], small, *bulk[1:]])
        self.assertEqual(picked(0), [])

    def test_owner_가_비어_있는_문서도_대기열에서_빠지지_않는다(self):
        did = ds.put_doc(self.store, owner="user:a", text="무소유 본문. " * 20, title="L")["doc_id"]
        self.store.run("MATCH (d:_DocMeta) WHERE d.doc_id = $d SET d.owner_id = NULL", {"d": _pk(did)})
        self.assertIn(did, {c["doc_id"] for c in ds.pending_embed_chunks(self.store)})

    def test_모델이_바뀐_뒤_도착한_벡터는_거절한다(self):
        d = ds.put_doc(self.store, owner="user:a", text="본문. " * 40, title="T")
        did = d["doc_id"]
        ds.switch_embed_model(self.store, "model-A")
        vecs = {c: [[1.0, 0.0, 0.0, 0.0]] for c in self._chunk_ids(did)}
        ds.switch_embed_model(self.store, "model-B")
        r = ds.apply_embeddings(self.store, did, vecs, content_hash=d["content_hash"],
                                model="model-A", owner="user:a")
        self.assertEqual(r.get("error"), "model_changed", r)
        self.assertTrue(ds.get_doc(self.store, did, owner="user:a")["needs_embed"])
        self.assertEqual(self._count("MATCH (v:ChunkVec) RETURN count(v) AS c"), 0)
        r = ds.apply_embeddings(self.store, did, vecs, content_hash=d["content_hash"],
                                model="model-B", owner="user:a")
        self.assertTrue(r["executed"], r)

    def test_doc_highlights_e2e(self):
        text = "# 노트\n\n양자 얽힘을 정리한다. 양자 상태는 공유된다.\n"
        out = ds.put_doc(self.store, owner="user:a", text=text, title="노트")
        did = out["doc_id"]
        self.store.run("MERGE (c:Concept {concept_id:$i}) SET c.title='양자', "
                       "c.stem='양자', c.owner_id='user:a'", {"i": _pk("concept:q")})
        hl = ds.doc_highlights(self.store, did, "concept:q", owner="user:a")
        self.assertTrue(hl["executed"])
        self.assertEqual(hl["method"], "tokens")
        got = [text[r["char_start"]:r["char_end"]] for r in hl["ranges"]]
        self.assertEqual(got, ["양자", "양자"])
        self.assertIn("error", ds.doc_highlights(self.store, did, "concept:q", owner="user:b"))
        self.assertIn("error", ds.doc_highlights(self.store, did, "concept:missing",
                                                 owner="user:a"))

    def test_docs_in_range_e2e(self):
        from api import query as q
        for eid, d in (("e1", "2026-03-10"), ("e2", "2026-06-01"), ("e3", "2026-09-20")):
            self.store.run("MERGE (e:Episode {episode_id:$id}) SET e.owner_id='user:a', "
                           "e.title=$id, e.date=$d, e.domain='phys'", {"id": eid, "d": d})
        self.store.run("MERGE (c:Concept {concept_id:'concept:k'}) SET c.owner_id='user:a', "
                       "c.title='K', c.created='2026-05-05', c.domain='phys'")
        r = q.docs_in_range(owner="user:a", start="2026-04-01", end="2026-08-01",
                            store=self.store)
        self.assertTrue(r["executed"])
        ids = {i["id"] for i in r["items"]}
        self.assertEqual(ids, {"e2", "concept:k"})
        self.assertEqual([i["ts"] for i in r["items"]], ["2026-05-05", "2026-06-01"])
        self.assertEqual(q.docs_in_range(owner="user:b", start="2020", end="2030",
                                         store=self.store)["total"], 0)

    def test_edge_context(self):
        from api import query as q
        for cid, t in (("concept:foo", "Foo"), ("concept:bar", "Bar")):
            self.store.run("MERGE (c:Concept {concept_id:$id}) SET c.title=$t, "
                           "c.one_liner=$ol, c.owner_id='user:a'",
                           {"id": _pk(cid), "t": t, "ol": f"{t} 한줄"})
        self.store.run(
            "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
            "MERGE (a)-[r:PREREQUISITE_OF]->(b) SET r.evidence='foo 를 먼저 알아야 bar 가 선다', "
            "r.confidence=0.8", {"a": _pk("concept:foo"), "b": _pk("concept:bar")})
        ds.put_doc(self.store, owner="user:a", text="Foo 개념을 정리한 문서.", title="근거")
        ctx = q.edge_context(owner="user:a", src="concept:foo", dst="concept:bar",
                             etype="PREREQUISITE_OF", store=self.store)
        self.assertTrue(ctx["executed"])
        self.assertEqual(ctx["evidence"], "foo 를 먼저 알아야 bar 가 선다")
        self.assertAlmostEqual(ctx["confidence"], 0.8)
        self.assertEqual(ctx["src"]["title"], "Foo")
        self.assertEqual(ctx["src"]["one_liner"], "Foo 한줄")
        self.assertIsNotNone(ctx["src"]["excerpt"])
        self.assertIn("Foo", ctx["src"]["excerpt"]["excerpt"])
        self.store.run(
            "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
            "MERGE (a)-[r:RELATED_TO]->(b) SET r.evidence='', r.confidence=0.0",
            {"a": _pk("concept:foo"), "b": _pk("concept:bar")})
        rev = q.edge_context(owner="user:a", src="concept:bar", dst="concept:foo",
                             etype="RELATED_TO", store=self.store)
        self.assertTrue(rev["executed"])
        self.assertEqual(rev["evidence"], "")
        bad = q.edge_context(owner="user:a", src="a", dst="b", etype="MENTIONS",
                             store=self.store)
        self.assertIn("unsupported", bad.get("error", ""))
        other = q.edge_context(owner="user:b", src="concept:foo", dst="concept:bar",
                               etype="PREREQUISITE_OF", store=self.store)
        self.assertFalse(other["executed"])

    def test_edge_context_excerpt_ranks_link_method_before_doc_id(self):
        from api import query as q
        for cid, name in (("concept:foo", "Foo"), ("concept:bar", "Bar")):
            self.store.run(
                "MERGE (c:Concept {concept_id:$id}) "
                "SET c.owner_id='user:a', c.title=$name",
                {"id": _pk(cid), "name": name})
        self.store.run(
            "MATCH (a:Concept {concept_id:$a}), (b:Concept {concept_id:$b}) "
            "MERGE (a)-[:PREREQUISITE_OF]->(b)",
            {"a": _pk("concept:foo"), "b": _pk("concept:bar")})
        for doc_id, method in (("a-source", "source"), ("m-stem", "stem"),
                               ("z-title", "title")):
            ds.put_doc(self.store, owner="user:a", doc_id=doc_id,
                       text=f"Evidence from {method}.", title=doc_id, link=False)
            self.store.run(
                "MATCH (ch:Chunk {doc_id:$doc}), (c:Concept {concept_id:$concept}) "
                "MERGE (ch)-[m:MENTIONS]->(c) SET m.method=$method",
                {"doc": _pk(doc_id), "concept": _pk("concept:foo"), "method": method})
        result = q.edge_context(owner="user:a", src="concept:foo", dst="concept:bar",
                                etype="PREREQUISITE_OF", store=self.store)
        self.assertTrue(result["executed"])
        self.assertEqual(result["src"]["excerpt"]["doc_id"], "z-title")
        self.assertIn("title", result["src"]["excerpt"]["excerpt"])
        self.assertIsNone(result["dst"]["excerpt"])

    def test_mentions_relink_per_doc(self):
        self.store.run(
            "MERGE (c:Concept {concept_id: 'k-quantum'}) "
            "SET c.title = 'quantum', c.stem = 'quantum', c.owner_id = 'user:a', "
            "c.source_file = ''")
        out = ds.put_doc(self.store, owner="user:a",
                         text="오늘은 quantum 얽힘을 정리했다.", title="노트")
        self.assertGreater(out["mentions"], 0)
        edited = ds.put_doc(self.store, owner="user:a", text="무관한 내용.",
                            doc_id=out["doc_id"], title="노트")
        self.assertEqual(edited["mentions"], 0)
        rows = self.store.run(
            "MATCH (ch:Chunk)-[:MENTIONS]->(:Concept) WHERE ch.doc_id = $d "
            "RETURN count(ch) AS c", {"d": _pk(out["doc_id"])})
        self.assertEqual(int(rows[0]["c"]), 0)

    def test_title_absent_preserves_and_empty_string_clears(self):
        out = ds.put_doc(self.store, owner="user:a", text="본문.", title="원래 제목")
        did = out["doc_id"]
        self.assertEqual(out["title"], "원래 제목")

        same = ds.put_doc(self.store, owner="user:a", text="본문.", doc_id=did)
        self.assertTrue(same["skipped"], "제목 보존이 안 되면 여기서 전량 재작성이 된다")
        self.assertEqual(same["title"], "원래 제목")
        self.assertEqual(ds._meta(self.store, did, owner="user:a")["title"], "원래 제목")

        ed = ds.put_doc(self.store, owner="user:a", text="본문 고침.", doc_id=did)
        self.assertFalse(ed["skipped"])
        self.assertEqual(ed["title"], "원래 제목")
        self.assertEqual(ds._meta(self.store, did, owner="user:a")["title"], "원래 제목")

        cleared = ds.put_doc(self.store, owner="user:a", text="본문 고침.", doc_id=did,
                             title="")
        self.assertEqual(cleared["title"], "")
        self.assertEqual(ds._meta(self.store, did, owner="user:a")["title"], "")


if __name__ == "__main__":
    unittest.main()


class FailureHintTests(unittest.TestCase):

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
        if self.store is None:
            self.skipTest("드라이버 미가용")
        self.store.provision(dim=4)
        ds.put_doc(self.store, owner="user:a", doc_id="vinc.design.system",
                   text="# 디자인 시스템\n본문", title="Vinc 디자인 시스템")

    def tearDown(self):
        if getattr(self, "store", None):
            self.store.close()
        for k, v in getattr(self, "_env", {}).items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(getattr(self, "_tmp", ""), ignore_errors=True)

    def test_없는_문서는_후보와_다음_수를_준다(self):
        res = ds.get_doc(self.store, "vinc.design.systm", owner="user:a")
        self.assertFalse(res["executed"])
        self.assertEqual(res["error"], "unknown doc_id")
        self.assertIn("vinc_doc_list", res["hint"])
        self.assertIn("vinc.design.system", res.get("candidates", []),
                      f"오타 한 글자인데 후보를 못 냈다: {res.get('candidates')}")

    def test_아무것도_안_지웠으면_그렇다고_말한다(self):
        res = ds.delete_doc(self.store, "vinc.design.systm", owner="user:a")
        self.assertTrue(res["executed"])
        self.assertFalse(res["found"])
        self.assertIn("nothing was deleted", res["error"])
        self.assertIn("vinc.design.system", res.get("candidates", []))

    def test_진짜_삭제는_found_참이다(self):
        res = ds.delete_doc(self.store, "vinc.design.system", owner="user:a")
        self.assertTrue(res["executed"] and res["found"])
        self.assertNotIn("error", res)
