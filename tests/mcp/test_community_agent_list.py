from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vinc_mcp import community, community_tools, tools  # noqa: E402
from vinc_mcp.bridge import Bridge  # noqa: E402

SPACE = "community:019fa000-0000-7000-8000-000000000099"


class _StubBridge(Bridge):
    def __init__(self):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:u1")

    def request(self, method, path, params=None, body=None, timeout=60):
        raise AssertionError("community catalog reads must not hit graph bridge directly")


def test_agent_list_is_compact_read_only_and_accepts_search_filters():
    spec = [t for t in tools.specs(hub=True) if t["name"] == "vinc_community_agent_list"][0]
    raw = json.dumps(spec, ensure_ascii=False).encode("utf-8")
    assert len(raw) <= 1650, len(raw)
    assert spec["annotations"]["readOnlyHint"] is True
    assert spec["annotations"]["destructiveHint"] is False
    assert tools.tool_tier("vinc_community_agent_list") == "viewer"
    assert community.payload_problem("agent_list", {"query": "contract", "vertical": "legal-grc", "limit": 10}) is None
    assert community.payload_problem("agent_detail", {"query": "contract"}) is not None


def test_agent_list_dispatches_to_community_read_and_preserves_compact_row_shape():
    seen = []
    sample = {
        "executed": True,
        "agents": [{
            "publicId": "019fb000-0000-7000-8000-000000000001",
            "kind": "decision_pack",
            "title": "Legal GRC Pack",
            "mission": "Reviews clauses against policy.",
            "latestVersion": 2,
            "license": "Apache-2.0",
            "hash": "a" * 64,
            "evalSummary": {"basis": "operator_verified", "cards": 1, "latestDate": "2026-12-01",
                            "adapters": ["claude-code"], "modelFamilies": ["claude"], "latest": None},
            "takeCount": 14,
            "tier": "free_starter",
            "vertical": "legal-grc",
            "priceUsdCents": 0,
            "webUrl": "https://vincs.io/community/a/019fb000-0000-7000-8000-000000000001/v/2",
        }],
        "nextCursor": None,
    }

    def reader(req):
        seen.append(req)
        return sample

    out = tools.call(
        "vinc_community_agent_list",
        {"space": SPACE, "query": "legal", "vertical": "legal-grc", "host": "claude-code",
         "tier": "free_starter", "sort": "verified", "limit": 10},
        _StubBridge(),
        hub=True,
        community_read=reader,
    )
    assert out == sample
    assert len(seen) == 1
    assert seen[0]["action"] == "agent_list"
    assert seen[0]["space"] == SPACE
    assert seen[0]["payload"] == {
        "query": "legal", "vertical": "legal-grc", "host": "claude-code",
        "tier": "free_starter", "sort": "verified", "limit": 10,
    }
    assert community_tools.tool_for("agent_list") == "vinc_community_agent_list"
