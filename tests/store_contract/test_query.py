from __future__ import annotations

import time

import pytest

from store.backend import Plan, ReadOnlyError

Q = "MATCH (n:Concept) WHERE n.owner_id = $o RETURN n.concept_id AS id"


def test_run_portable_subset(store):
    assert len(store.run(Q, {"o": "u"})) == 10


def test_explain_returns_a_plan(store, requires):
    requires("explain")
    plan = store.explain(Q, {"o": "u"})
    assert isinstance(plan, Plan) and plan.operators and not plan.profiled



def test_explain_and_profile_never_use_the_shared_run(store, requires):
    requires("explain")
    from unittest.mock import patch
    with patch.object(store, "run", wraps=store.run) as run:
        store.explain(Q, {"o": "u"})
        store.profile(Q, {"o": "u"})
    assert run.call_count == 0

def test_profile_returns_a_non_empty_plan(store, requires):
    requires("profile")
    plan = store.profile(Q, {"o": "u"})
    assert plan.profiled and plan.operators
    assert plan.rows == 10


def test_profile_is_never_run_on_a_write(store, requires):
    requires("profile")
    with pytest.raises(ReadOnlyError):
        store.profile("CREATE (n:Concept {concept_id: 'p'})")


@pytest.mark.parametrize("stmt", ["CHECKPOINT", "CALL DROP_FTS_INDEX('Chunk', 'chunk_ft')"])
def test_profile_refuses_engine_writes(store, requires, stmt):
    requires("profile")
    with pytest.raises(ReadOnlyError):
        store.profile(stmt)


def test_profile_with_timeout_runs_on_its_own_connection(store, requires):
    requires("profile")
    plan = store.profile(Q, {"o": "u"}, timeout_s=5)
    assert plan.profiled and plan.rows == 10


SLOW = ("UNWIND range(1, 4000) AS a UNWIND range(1, 4000) AS b WITH a, b "
        "WHERE (a * b) % 7 = 3 RETURN count(*) AS k")


def test_profile_timeout_cancels_a_slow_read(store, requires):
    requires("profile")
    started = time.perf_counter()
    with pytest.raises(Exception, match="(?i)interrupt|timeout"):
        store.profile(SLOW, timeout_s=0.05)
    assert time.perf_counter() - started < 2.0
    assert len(store.run(Q, {"o": "u"})) == 10
