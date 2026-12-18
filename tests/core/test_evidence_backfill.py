# -*- coding: utf-8 -*-
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from api import docstore  # noqa: E402

OWNER = "user:alice"


class _Store:

    def __init__(self, edge_rows, chunk_text):
        self.edge_rows = edge_rows
        self.chunk_text = chunk_text
        self.candidate_cypher = ""
        self.sets: list[dict] = []

    def run(self, cypher, params=None):
        if "r.evidence IS NULL" in cypher:
            self.candidate_cypher = cypher
            return self.edge_rows
        if "MATCH (ch:Chunk)-[:MENTIONS]" in cypher:
            return [{"text": self.chunk_text}]
        if "SET r.evidence" in cypher:
            self.sets.append(dict(params or {}))
            return []
        return []


def _edge(at: str, bt: str) -> list[dict]:
    return [{"aid": "concept:a", "at": at, "bid": "concept:b", "bt": bt,
             "rel": "RELATED_TO"}]


def test_tier1_verbatim_wins_with_proximity_confidence():
    s = _Store(_edge("optimistic locking", "write skew"),
               "Optimistic locking prevents write skew in most stores.")
    out = docstore.backfill_evidence(s, owner=OWNER)
    assert out["filled"] == 1
    assert s.sets[0]["cf"] >= 0.5
    assert "r.evidence IS NULL OR r.evidence = ''" in s.candidate_cypher


def test_tier2_token_match_fires_on_claim_shaped_titles_at_0_4():
    s = _Store(_edge("single writer holds the graph database",
                     "azure files rejects server side copies"),
               "The graph database holds a single writer, so azure files "
               "rejects any server side copies.")
    out = docstore.backfill_evidence(s, owner=OWNER)
    assert out["filled"] == 1
    assert s.sets[0]["cf"] == 0.4
    assert "graph database" in s.sets[0]["ev"].lower()


def test_tokens_split_across_sentences_do_not_count():
    s = _Store(_edge("single writer holds the graph database",
                     "azure files rejects server side copies"),
               "The graph database holds a single writer. "
               "Azure files rejects any server side copies.")
    out = docstore.backfill_evidence(s, owner=OWNER)
    assert out["filled"] == 0


def test_identical_token_sets_skip_the_relaxation():
    s = _Store(_edge("graph database", "database graph"),
               "Notes on graph and database tooling.")
    out = docstore.backfill_evidence(s, owner=OWNER)
    assert out["filled"] == 0
