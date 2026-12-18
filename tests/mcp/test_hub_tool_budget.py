# -*- coding: utf-8 -*-
from __future__ import annotations

import json

import pytest

from test_community_mcp import A, _minimal, rpc, service  # noqa: F401
from vinc_mcp import community_tools, tools

MEASURED_TOOLS = 57
MEASURED_BYTES = 89_976
MARGIN_BYTES = 64
BUDGET_BYTES = MEASURED_BYTES + MARGIN_BYTES
REFUSED = "explicit community"


def _listing():
    served = tools.specs(hub=True)
    return served, len(json.dumps(served))


def test_the_hub_tool_list_stays_within_its_byte_budget():
    served, size = _listing()
    assert size <= BUDGET_BYTES, (
        f"the hub lists {len(served)} tools in {size:,} B (about {size // 4:,} tokens at bytes/4, an "
        f"estimate); the budget is {BUDGET_BYTES:,} B = {MEASURED_BYTES:,} B measured with "
        f"{MEASURED_TOOLS} tools + {MARGIN_BYTES:,} B margin. Trim the list, or raise the budget in "
        "this test in the same pull request.")


def test_the_hub_lists_the_community_write_tools_checked_below():
    listed = {t["name"] for t in tools.specs(hub=True)}
    assert community_tools.WRITE_TOOLS
    assert set(community_tools.WRITE_TOOLS) <= listed


@pytest.mark.parametrize("name", community_tools.WRITE_TOOLS)
def test_a_community_write_tool_never_runs_without_an_explicit_community_space(service, name):
    full = _minimal(name)
    without = {k: v for k, v in full.items() if k != "space"}
    _, result = rpc(service, name, without)
    assert result["isError"] and REFUSED in result["content"][0]["text"]
    _, result = rpc(service, name, {**without, "space": "personal"})
    assert result["isError"] and REFUSED in result["content"][0]["text"]
    _, result = rpc(service, name, {**without, "space": A.replace("community:", "")})
    assert result["isError"]
    assert not [r for r in service["requests"] if r[0] == "/internal/mcp/community"]
    assert not service["revisions"] and not service["bridge"].calls and not service["quota"]
    _, saved = rpc(service, name, full)
    assert saved.get("saved"), saved
    assert [r[1]["community"] for r in service["requests"] if r[0] == "/internal/mcp/community"] == [A[10:]]
