from __future__ import annotations

import pytest

from vinc_mcp.roles_mcp import _degraded_note

DID_NOT_RUN = "the semantic arm did not run"
MAY_HAVE_RUN = "The semantic arm may have run"


@pytest.mark.parametrize("arms", ["fts", "fts+exact"])
def test_a_missing_vector_arm_is_reported_before_the_runtime_mismatch(arms):
    note = _degraded_note({"vector_note": "x", "encoder_runtime_warning": True, "arms": arms})
    assert DID_NOT_RUN in note and MAY_HAVE_RUN not in note


@pytest.mark.parametrize("arms", ["fts+vector", "fts+vector+exact"])
def test_a_vector_arm_that_ran_reports_the_runtime_mismatch(arms):
    note = _degraded_note({"vector_note": "x", "encoder_runtime_warning": True, "arms": arms})
    assert MAY_HAVE_RUN in note
