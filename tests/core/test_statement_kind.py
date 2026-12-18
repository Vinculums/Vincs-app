from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from store.embedded_backend import is_read, is_write  # noqa: E402

WRITES = [
    "CALL CREATE_FTS_INDEX('Concept','x',['name'])", "CALL DROP_FTS_INDEX('Concept','x')",
    "LOAD EXTENSION fts", "INSTALL fts", "CHECKPOINT", "MERGE (n:Concept {concept_id:'a'})",
    "MATCH (n) DETACH DELETE n", "MATCH (n) SET n.x = 1", "BEGIN TRANSACTION",
    "CALL CREATE_VECTOR_INDEX('C','v','e')", "CALL enable_cached_prepared_statement='NONE'",
    "COPY Concept FROM 'x.csv'", "PROFILE CHECKPOINT", "MATCH (n) RETURN n; CREATE (m:C)",
    "WITH 1 AS x CREATE (:C)", "CALL some_unknown_proc() RETURN *", "",
    "MATCH (n:C) /* ' */ DETACH DELETE n /* ' */ RETURN 1",
    "MATCH (n) // it's\nDETACH DELETE n // '\nRETURN 1",
    "MATCH (n:`a'b`) DELETE n RETURN `x//y`",
    "MATCH (n) RETURN n /* never closed",
    "MATCH (n) WHERE n.t = 'open RETURN n", "MATCH (n:`open) RETURN n",
]
READS = [
    "MATCH (n:Concept) WHERE n.title = 'CREATE me' RETURN n",
    "OPTIONAL MATCH (n) RETURN n.offset, n.set", "UNWIND $ids AS i RETURN i",
    "EXPLAIN MATCH (n) RETURN n", "PROFILE MATCH (n) RETURN n",
    "CALL QUERY_FTS_INDEX('Chunk','chunk_ft',$q) RETURN node",
    "CALL QUERY_VECTOR_INDEX('ChunkVec','chunk_vec',$e,10) RETURN node",
    "CALL SHOW_TABLES() RETURN name", "CALL TABLE_INFO('Concept') RETURN *",
    "CALL SHOW_INDEXES() RETURN *", "RETURN 1",
    "MATCH (n) /* DELETE n */ RETURN n", "MATCH (n) // CREATE (m)\nRETURN n",
    "MATCH (n:`CREATE`) RETURN n.`x'//y`", "MATCH (n) WHERE n.t = 'a /* b' RETURN n",
    "MATCH (n) WHERE n.t = \"it's // fine\" RETURN n",
    "MATCH (n) RETURN n // no newline", "MATCH (n:C) RETURN n // x", "MATCH (n:C) RETURN n // it's",
]


@pytest.mark.parametrize("q", WRITES)
def test_anything_off_the_read_allowlist_is_a_write(q):
    assert is_write(q) and not is_read(q)


@pytest.mark.parametrize("q", READS)
def test_reads_on_the_allowlist(q):
    assert is_read(q)


@pytest.mark.parametrize("q", ["MATCH (n:C) RETURN n // x", "MATCH (n:C) RETURN n // it's"])
def test_trailing_line_comment_is_a_read(q):
    assert is_read(q) and not is_write(q)
