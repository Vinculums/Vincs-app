# -*- coding: utf-8 -*-
from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ENGINES = ["recall_ingest", "mentions_link"]


class ImportTests(unittest.TestCase):
    def test_all_engines_import_without_heavy_deps(self):
        for name in ENGINES:
            mod = importlib.import_module(f"engines.{name}")
            self.assertTrue(hasattr(mod, "main"), f"{name} has no main()")


class RecallParseTests(unittest.TestCase):
    def test_primary_domain_normalizes_list_form(self):
        r = importlib.import_module("engines.recall_ingest")
        self.assertEqual(r._primary_domain("art"), "art")
        self.assertEqual(r._primary_domain("[math, art]"), "math")
        self.assertEqual(r._primary_domain(""), "")

    def test_primary_domain_extracts_from_path_workspace(self):
        r = importlib.import_module("engines.recall_ingest")
        self.assertEqual(r._primary_domain("WORKSPACES/learning/physics/modern + CONTEXT/identity"), "physics")
        self.assertEqual(r._primary_domain("WORKSPACES/learning/pottery/intro"), "pottery")
        self.assertEqual(r._primary_domain("CONTEXT/identity + audit"), "")

    def test_parse_frontmatter(self):
        r = importlib.import_module("engines.recall_ingest")
        text = "---\nsession_id: s1\ntitle: Hello\nworkspace: planning\n---\n## 세션 요약\nbody\n"
        fm = r._parse_frontmatter(text)
        self.assertEqual(fm.get("session_id"), "s1")
        self.assertEqual(fm.get("title"), "Hello")

    def test_parse_body_sections(self):
        r = importlib.import_module("engines.recall_ingest")
        text = "## 세션 요약\nThis is the summary.\n\n## 완료 항목\n- done\n"
        sections = r._parse_body_sections(text)
        self.assertTrue(any("summary" in v.lower() or "요약" in k for k, v in sections.items()))

    def test_parse_body_sections_captures_h3(self):
        r = importlib.import_module("engines.recall_ingest")
        text = "### 세션 요약\n한 일\n\n### 완료 항목\n- a\n- b\n"
        sections = r._parse_body_sections(text)
        self.assertIn("완료 항목", sections)
        self.assertIn("세션 요약", sections)

    def test_build_episode_completed_items_and_patterns_are_lists(self):
        import tempfile
        from datetime import date as _date
        r = importlib.import_module("engines.recall_ingest")
        md = ("---\nowner: user:x\ndomain: math\n---\n"
              "### 완료 항목\n- 노트 작성\n- index 갱신\n"
              "### 발견된 패턴 후보\n- 묶음 패턴\n")
        d = Path(tempfile.mkdtemp()) / "session-01.md"
        d.write_text(md, encoding="utf-8")
        ep = r.build_episode(d, _date(2026, 7, 1))
        self.assertEqual(ep["completed_items"], ["노트 작성", "index 갱신"])
        self.assertEqual(ep["patterns"], ["묶음 패턴"])
        self.assertNotIn("completed", ep)


class MentionsLinkTests(unittest.TestCase):

    def setUp(self):
        self.m = importlib.import_module("engines.mentions_link")

    def test_source_basename_matches_when_the_chunk_does_not_state_the_title(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/abs/path/03-duality.md",
                   "text": "무관한 본문"}]
        concepts = [{"concept_id": "c1", "title": "쌍대성", "stem": "03-duality",
                     "source_file": "math/topo/03-duality.md"}]
        links = self.m.compute_links(chunks, concepts)
        self.assertEqual(links, [{"chunk_id": "ch1", "concept_id": "c1",
                                  "method": "source"}])

    def test_title_wins_over_shared_source_file(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/abs/path/03-duality.md",
                   "text": "이 절은 쌍대성 을 정의한다"}]
        concepts = [{"concept_id": "c1", "title": "쌍대성", "stem": "03-duality",
                     "source_file": "math/topo/03-duality.md"}]
        links = self.m.compute_links(chunks, concepts)
        self.assertEqual(links, [{"chunk_id": "ch1", "concept_id": "c1",
                                  "method": "title"}])

    def test_title_all_tokens_present(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": "이 문단은 gauge theory 와 duality 를 다룬다"}]
        concepts = [{"concept_id": "c1", "title": "gauge duality", "stem": "z",
                     "source_file": "b/y.md"}]
        links = self.m.compute_links(chunks, concepts)
        self.assertEqual([(l["concept_id"], l["method"]) for l in links],
                         [("c1", "title")])

    def test_title_partial_tokens_no_match(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": "gauge 만 언급하고 나머지는 없음"}]
        concepts = [{"concept_id": "c1", "title": "gauge duality symmetry",
                     "stem": "z", "source_file": "b/y.md"}]
        self.assertEqual(self.m.compute_links(chunks, concepts), [])

    def test_title_tokens_scattered_beyond_window_no_match(self):
        filler = " ".join(f"w{i}" for i in range(20))
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": f"vinc {filler} design {filler} hub"}]
        concepts = [{"concept_id": "c1", "title": "Vinc Design Hub", "stem": "z",
                     "source_file": "b/y.md"}]
        self.assertEqual(self.m.compute_links(chunks, concepts), [])

    def test_title_tokens_reordered_within_window_match(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": "the design hub inside vinc holds the token values"}]
        concepts = [{"concept_id": "c1", "title": "Vinc Design Hub", "stem": "z",
                     "source_file": "b/y.md"}]
        self.assertEqual([(l["concept_id"], l["method"])
                          for l in self.m.compute_links(chunks, concepts)],
                         [("c1", "title")])

    def test_title_window_is_anywhere_in_the_chunk(self):
        filler = " ".join(f"w{i}" for i in range(20))
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": f"vinc {filler} design {filler} hub {filler} vinc design hub"}]
        concepts = [{"concept_id": "c1", "title": "Vinc Design Hub", "stem": "z",
                     "source_file": "b/y.md"}]
        self.assertEqual(len(self.m.compute_links(chunks, concepts)), 1)

    def test_single_token_title_has_no_window(self):
        filler = " ".join(f"w{i}" for i in range(20))
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": f"alpha {filler} beta"}]
        concepts = [{"concept_id": "c1", "title": "alpha", "stem": "z", "source_file": ""}]
        self.assertEqual(len(self.m.compute_links(chunks, concepts)), 1)

    def test_window_boundary_is_exact(self):
        W = self.m._TITLE_WINDOW
        concepts = [{"concept_id": "c1", "title": "alpha beta", "stem": "z", "source_file": ""}]
        far = "alpha " + " ".join(f"w{i}" for i in range(W - 1)) + " beta"
        near = "alpha " + " ".join(f"w{i}" for i in range(W - 2)) + " beta"
        self.assertEqual(self.m.compute_links(
            [{"chunk_id": "ch1", "source_file": "", "text": far}], concepts), [])
        self.assertEqual(len(self.m.compute_links(
            [{"chunk_id": "ch1", "source_file": "", "text": near}], concepts)), 1)

    def test_stem_fallback(self):
        chunks = [{"chunk_id": "ch1", "source_file": "/a/x.md",
                   "text": "본문에 identifier renorm 가 토큰으로 등장"}]
        concepts = [{"concept_id": "c1", "title": "관측 불가 제목zzz",
                     "stem": "renorm", "source_file": "b/y.md"}]
        links = self.m.compute_links(chunks, concepts)
        self.assertEqual([(l["concept_id"], l["method"]) for l in links],
                         [("c1", "stem")])

    def _title_link(self, title: str, text: str) -> bool:
        links = self.m.compute_links(
            [{"chunk_id": "ch1", "source_file": "/a/x.md", "text": text}],
            [{"concept_id": "c1", "title": title, "stem": "", "source_file": ""}])
        return [l["method"] for l in links] == ["title"]

    def test_lossy_title_links_only_where_the_page_names_it(self):
        for text in ("Q-learning is a model-free method.", "we tried q learning first",
                     "Q‑learning (non-breaking hyphen)"):
            self.assertTrue(self._title_link("Q-learning", text), text)
        for text in ("Machine learning is broad.", "qlearning", "deep learning and Q values"):
            self.assertFalse(self._title_link("Q-learning", text), text)

    def test_lossy_two_word_title_needs_the_phrase(self):
        self.assertTrue(self._title_link("A* search", "We use A* search on the grid."))
        self.assertFalse(self._title_link("A* search", "Binary search runs in log n."))
        self.assertFalse(self._title_link("A* search", "a search for the key"))

    def test_dropped_number_still_discriminates(self):
        self.assertTrue(self._title_link("GPT-4", "GPT-4 is large."))
        self.assertTrue(self._title_link("GPT-4", "GPT-4는 크다."))
        self.assertFalse(self._title_link("GPT-4", "GPT-3 outperformed earlier models."))
        self.assertFalse(self._title_link("GPT-4", "GPT-40 tokens"))
        self.assertFalse(self._title_link("GPT-4", "the gpt family"))

    def test_korean_title_with_a_symbol(self):
        self.assertTrue(self._title_link("Q-러닝", "Q-러닝 알고리즘은 오프폴리시다"))
        self.assertFalse(self._title_link("Q-러닝", "딥 러닝 알고리즘은 크다"))

    def test_zero_token_title_links_by_its_phrase(self):
        self.assertTrue(self._title_link("C++", "I write C++ daily."))
        self.assertFalse(self._title_link("C++", "I write C daily."))
        self.assertFalse(self._title_link("R", "R is a language."))
        self.assertFalse(self._title_link("R", "the r in the formula"))

    def test_lossless_titles_keep_the_old_rule(self):
        self.assertTrue(self._title_link("Vinc Design Hub", "the design hub inside vinc"))
        self.assertTrue(self._title_link("Transformer", "An electrical transformer."))
        self.assertTrue(self._title_link("강화학습", "강화학습 은 보상을 최대화한다"))
        self.assertFalse(self._title_link("강화학습", "강화학습은 보상을 최대화한다"))

    def test_lossy_title_with_three_tokens_keeps_the_window_rule(self):
        self.assertTrue(self._title_link("QA session A progress, 2026-10-04",
                                         "# QA session A progress 2026 10 04"))
        self.assertTrue(self._title_link("A role is a node", "the role is a graph node"))

    def test_deterministic_sorted_output(self):
        chunks = [{"chunk_id": "ch2", "source_file": "/a/b.md", "text": "alpha beta"},
                  {"chunk_id": "ch1", "source_file": "/a/b.md", "text": "alpha beta"}]
        concepts = [{"concept_id": "cB", "title": "alpha", "stem": "s1", "source_file": ""},
                    {"concept_id": "cA", "title": "beta", "stem": "s2", "source_file": ""}]
        links = self.m.compute_links(chunks, concepts)
        keys = [(l["chunk_id"], l["concept_id"]) for l in links]
        self.assertEqual(keys, sorted(keys))


if __name__ == "__main__":
    unittest.main()
