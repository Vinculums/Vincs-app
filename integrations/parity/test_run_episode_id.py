import sys
from pathlib import Path

import pytest

from vinc_client.run import run_episode_id

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from vinc_mcp import run_protocol  # noqa: E402


@pytest.mark.parametrize("run_id", ["r-1", "Run.With:Mixed-Case_9", "a" * 128, "x", "A", "a b"[:1]])
def test_the_hub_and_the_client_name_a_run_the_same_way(run_id):
    assert run_protocol.episode_id(run_id) == run_episode_id(run_id)
