from __future__ import annotations

import pytest

from store.backend import ReadOnlyError, Tx

COUNT = "MATCH (n:Concept) RETURN count(n) AS n"


def test_rollback_leaves_the_store_unchanged(store, requires):
    requires("tx")
    before = store.run(COUNT)[0]["n"]
    tx = store.tx().__enter__()
    assert isinstance(tx, Tx)
    tx.run("CREATE (n:Concept {concept_id: 'tmp1', owner_id: 'u'})")
    assert tx.run(COUNT)[0]["n"] == before + 1
    tx.rollback()
    assert store.run(COUNT)[0]["n"] == before


def test_an_exception_rolls_back(store, requires):
    requires("tx")
    before = store.run(COUNT)[0]["n"]
    with pytest.raises(RuntimeError):
        with store.tx() as tx:
            tx.run("CREATE (n:Concept {concept_id: 'tmp2', owner_id: 'u'})")
            raise RuntimeError("boom")
    assert store.run(COUNT)[0]["n"] == before


def test_commit_persists(store, requires):
    requires("tx")
    before = store.run(COUNT)[0]["n"]
    with store.tx() as tx:
        tx.run("CREATE (n:Concept {concept_id: 'tmp3', owner_id: 'w'})")
    assert store.run(COUNT)[0]["n"] == before + 1
    store.run("MATCH (n:Concept) WHERE n.owner_id = 'w' DELETE n")
    assert store.run(COUNT)[0]["n"] == before


def test_read_only_transaction_refuses_writes(store, requires):
    requires("tx")
    with store.tx(read_only=True) as tx:
        assert tx.run(COUNT)[0]["n"] >= 1
        with pytest.raises(ReadOnlyError):
            tx.run("CREATE (n:Concept {concept_id: 'tmp4'})")


def test_comment_quote_does_not_hide_a_delete_from_a_read_only_tx(store, requires):
    requires("tx")
    before = store.run(COUNT)[0]["n"]
    with pytest.raises(ReadOnlyError):
        with store.tx(read_only=True) as tx:
            tx.run("MATCH (n:Concept) /* ' */ DETACH DELETE n /* ' */ RETURN 1")
    assert store.run(COUNT)[0]["n"] == before
