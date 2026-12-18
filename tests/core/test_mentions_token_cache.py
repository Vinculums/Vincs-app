from __future__ import annotations

import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore as ds  # noqa: E402
from api import fragment  # noqa: E402
from engines import mentions_link as ml  # noqa: E402
from store import pkns  # noqa: E402
from store.embedded_backend import import_driver  # noqa: E402

_DRIVER, _ = import_driver()
OWNER = "user:a"
WORDS = ["maya", "chen", "grant", "draft", "committee", "graph", "nodes", "edge", "co-op",
         "e-mail", "x", "k8s", "데이터", "그래프", "회의", "monday", "review", "o'neil"]


def _corpus(seed: int):
    rng = random.Random(seed)
    chunks = []
    for i in range(60):
        words = [rng.choice(WORDS) for _ in range(rng.randint(5, 40))]
        sep = rng.choice([" ", " - ", ", ", "—"])
        chunks.append({"chunk_id": f"doc{i % 7}#{i:05d}", "source_file": f"notes/f{i % 5}.md",
                       "text": sep.join(words).title() if i % 3 == 0 else sep.join(words)})
    concepts = []
    for j in range(25):
        title = " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 3)))
        concepts.append({"concept_id": f"concept.c{j}", "title": title,
                         "stem": rng.choice(WORDS + [""]),
                         "source_file": f"notes/f{j % 9}.md" if j % 2 else ""})
    return chunks, concepts


def _chunk_tokenizations(calls, chunks):
    texts = {c["text"] for c in chunks}
    return sum(1 for t in calls if t in texts)


class TokenCacheTest(unittest.TestCase):
    def setUp(self):
        self.cache = ml.TokenCache()

    def _counting(self):
        calls: list[str] = []
        real = ml.tokens

        def spy(text):
            calls.append(text)
            return real(text)
        return calls, mock.patch.object(ml, "tokens", spy)

    def test_cached_links_equal_uncached(self):
        for seed in range(5):
            chunks, concepts = _corpus(seed)
            want = ml.compute_links(chunks, concepts, cache=None)
            self.assertEqual(ml.compute_links(chunks, concepts, cache=self.cache), want)
            self.assertEqual(ml.compute_links(chunks, concepts, cache=self.cache), want)

    def test_unchanged_chunks_are_not_tokenized_again(self):
        chunks, concepts = _corpus(1)
        ml.compute_links(chunks, concepts, cache=self.cache)
        calls, patch = self._counting()
        with patch:
            ml.compute_links(chunks, concepts, cache=self.cache)
        self.assertEqual(_chunk_tokenizations(calls, chunks), 0)
        self.assertEqual(len(self.cache), len(chunks))

    def test_updated_chunk_is_tokenized_again(self):
        chunks, _ = _corpus(2)
        concepts = [{"concept_id": "concept.ada", "title": "Ada Lovelace"}]
        self.assertEqual(ml.compute_links(chunks, concepts, cache=self.cache), [])
        changed = [dict(c) for c in chunks]
        changed[4]["text"] = "we read ada lovelace notes"
        calls, patch = self._counting()
        with patch:
            got = ml.compute_links(changed, concepts, cache=self.cache)
        self.assertEqual(calls.count(changed[4]["text"]), 1)
        self.assertEqual(_chunk_tokenizations(calls, chunks), 0)
        self.assertEqual(got, ml.compute_links(changed, concepts, cache=None))
        self.assertEqual([r["chunk_id"] for r in got], [changed[4]["chunk_id"]])

    def test_forget_doc_drops_only_that_doc(self):
        chunks, concepts = _corpus(3)
        ml.compute_links(chunks, concepts, cache=self.cache)
        gone = [c["chunk_id"] for c in chunks if c["chunk_id"].startswith("doc1#")]
        self.assertTrue(gone)
        self.assertEqual(self.cache.forget_doc("doc1"), len(gone))
        self.assertFalse(any(cid in self.cache for cid in gone))
        self.assertEqual(len(self.cache), len(chunks) - len(gone))

    def test_rule_change_clears_cache(self):
        chunks, concepts = _corpus(4)
        ml.compute_links(chunks, concepts, cache=self.cache)
        with mock.patch.object(ml, "MENTIONS_RULE", "next-rule"):
            calls, patch = self._counting()
            with patch:
                got = ml.compute_links(chunks, concepts, cache=self.cache)
        self.assertEqual(_chunk_tokenizations(calls, chunks), len({c["text"] for c in chunks}))
        self.assertEqual(got, ml.compute_links(chunks, concepts, cache=None))

    def test_limit_evicts_oldest(self):
        cache = ml.TokenCache(limit=3)
        for i in range(5):
            cache.get(f"d#{i}", f"text {i}")
        self.assertEqual(len(cache), 3)
        self.assertNotIn("d#0", cache)
        self.assertIn("d#4", cache)
        off = ml.TokenCache(limit=0)
        off.get("d#0", "text")
        self.assertEqual(len(off), 0)


@unittest.skipIf(_DRIVER is None, "embedded driver (ladybug) missing")
class TokenCacheStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("MEMORY_STORE_BACKEND", "MEMORY_DATA_DIR")}
        os.environ.update({"MEMORY_STORE_BACKEND": "embedded",
                           "MEMORY_DATA_DIR": os.path.join(self._tmp, "store")})
        from store.backend import open_store
        from store.config import load_config
        self.store = open_store(load_config())
        self.store.provision(dim=4)
        ml.TOKEN_CACHE.clear()

    def tearDown(self):
        self.store.close()
        ml.TOKEN_CACHE.clear()
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _put(self, title, text):
        out = ds.put_doc(self.store, owner=OWNER, title=title, text=text)
        self.assertTrue(out.get("executed"), out)
        return out["doc_id"]

    def _concept(self, nid, title):
        out = fragment.merge_fragment({"owner": OWNER, "nodes": [
            {"id": nid, "type": "concept", "title": title, "domain": "research"}]},
            store=self.store)
        self.assertTrue(out.get("executed"), out)

    def _links(self):
        rows = self.store.run(
            "MATCH (ch:Chunk)-[m:MENTIONS]->(c:Concept) WHERE m.method <> 'body' "
            "RETURN ch.chunk_id AS chunk_id, c.concept_id AS node, m.method AS method") or []
        return sorted((r["chunk_id"], pkns.strip(r["node"]), r["method"]) for r in rows)

    def _expected(self):
        chunks = ml._fetch_chunks(self.store, OWNER)
        concepts = ml.fetch_concepts(self.store, OWNER)
        return sorted((r["chunk_id"], pkns.strip(r["concept_id"]), r["method"])
                      for r in ml.compute_links(chunks, concepts, cache=None))

    def test_writes_link_like_uncached_and_follow_chunk_changes(self):
        a = self._put("Monday meeting", "We met Maya Chen on Monday about the grant draft.")
        self._put("Committee", "The draft went to the grant committee for review.")
        self._concept("concept.maya", "Maya Chen")
        self.assertTrue(any(cid.startswith(f"{a}#") for cid in ml.TOKEN_CACHE._rows))
        self.assertEqual(self._links(), self._expected())
        self.assertIn("concept.maya", {n for _, n, _ in self._links()})

        out = ds.put_doc(self.store, owner=OWNER, title="Monday meeting", doc_id=a,
                         text="We met the review board on Monday.")
        self.assertTrue(out.get("executed"), out)
        self._concept("concept.board", "Review Board")
        self.assertEqual(self._links(), self._expected())
        self.assertNotIn("concept.maya", {n for _, n, _ in self._links()})

        ds.delete_doc(self.store, a, owner=OWNER)
        self.assertFalse(any(cid.startswith(f"{a}#") for cid in ml.TOKEN_CACHE._rows))
        self._concept("concept.grant", "Grant Committee")
        self.assertEqual(self._links(), self._expected())

    def test_rule_change_relinks_from_fresh_tokens(self):
        self._put("Monday meeting", "We met Maya Chen on Monday about the grant draft.")
        self._concept("concept.maya", "Maya Chen")
        ml.TOKEN_CACHE.get("stale#00000", "stale")
        self.store.run("MERGE (m:_SchemaMeta {key: $k}) SET m.value = 'old'", {"k": ml._RULE_KEY})
        out = ml.ensure_rule(self.store)
        self.assertTrue(out.get("changed"), out)
        self.assertNotIn("stale#00000", ml.TOKEN_CACHE)
        self.assertEqual(self._links(), self._expected())


if __name__ == "__main__":
    unittest.main()
