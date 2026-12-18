from __future__ import annotations

import os

import pytest

from store.backend import CONTRACT_OPERATIONS, ReadOnlyError


def test_capabilities_is_a_declared_frozenset(store):
    assert isinstance(store.capabilities, frozenset)
    assert store.capabilities & CONTRACT_OPERATIONS


def test_snapshot_then_read_only_open_refuses_writes(store, read_only_twin):
    ro = read_only_twin("snap")
    try:
        rows = ro.run("MATCH (n:Concept) WHERE n.owner_id = 'u' RETURN count(n) AS n")
        assert rows[0]["n"] == 10
        with pytest.raises(ReadOnlyError):
            ro.run("CREATE (n:Concept {concept_id: 'new'})")
        with pytest.raises(ReadOnlyError):
            with ro.tx() as tx:
                tx.run("MERGE (n:Concept {concept_id: 'new'})")
    finally:
        ro.close()


@pytest.mark.parametrize("stmt", ["MATCH (n:Concept) /* ' */ DETACH DELETE n /* ' */ RETURN 1",
                                  "MATCH (n) // it's\nDETACH DELETE n // '\nRETURN 1",
                                  "CALL DROP_FTS_INDEX('Chunk', 'chunk_ft')", "CHECKPOINT",
                                  "LOAD EXTENSION fts", "INSTALL fts"])
def test_read_only_store_refuses_engine_writes(store, read_only_twin, stmt):
    ro = read_only_twin("snap-ops")
    try:
        before = ro.run("MATCH (n:Concept) RETURN count(n) AS n")[0]["n"]
        with pytest.raises(ReadOnlyError):
            ro.run(stmt)
        with pytest.raises(ReadOnlyError):
            with ro.tx(read_only=True) as tx:
                tx.run(stmt)
        assert ro.run("MATCH (n:Concept) RETURN count(n) AS n")[0]["n"] == before
    finally:
        ro.close()
