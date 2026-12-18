import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from api import packfile
from api.cli_tools import tool_request
from vinc_mcp import community_tools, capability_maps, roles, tools

OWNER = "user:u1"
PACK = Path(__file__).resolve().parents[2] / "starter-packs" / "agents" / "default-agents.json"
FULL = re.compile(r"mcp__(?P<server>[A-Za-z0-9_.-]+?)__(?P<tool>[a-z0-9_]+)")


def claude_disallowed(props):
    return roles.disallowed(props, roles.adapter_for())


def pack_role(rid: str) -> dict:
    nodes = json.loads(PACK.read_text(encoding="utf-8"))["fragment"]["nodes"]
    return next(n for n in nodes if n["id"] == rid)


def got(node: dict) -> dict:
    return {"executed": True, "found": True,
            "node": {"id": node["id"], "title": node["title"], "domain": node.get("domain") or "agent",
                     "rev": 1, "tags": node.get("tags") or [], "props": node["props"]},
            "relations": [], "peers": []}


def role(props: dict, rid: str = "concept:agent-x") -> dict:
    base = {"mission": "Do the work.", "tier": "execute", "rung": "strong"}
    return got({"id": rid, "title": "X", "props": {**base, **props}})


def disallowed(result: dict) -> list[str]:
    line = next(l for l in result["content"].splitlines() if l.startswith("disallowedTools: "))
    return line.removeprefix("disallowedTools: ").split(", ")


def export(source: dict, fmt: str = "claude", **kw) -> dict:
    return roles.render_role_export(source, fmt, owner=OWNER, pack_encoder=packfile.to_bytes, **kw)


def test_the_default_pack_maker_blocks_its_vinc_tools_under_full_names():
    names = disallowed(export(got(pack_role("concept:agent-maker"))))
    vinc = [n for n in names if "vinc_" in n]
    assert vinc and all(FULL.fullmatch(n) for n in vinc), vinc
    for tool in ("vinc_delete", "vinc_merge_nodes", "vinc_doc_delete", "vinc_delete_edge"):
        assert {f"mcp__vinc__{tool}", f"mcp__claude_ai_Vinc__{tool}"} <= set(names), tool
    assert not any(n.startswith("vinc_") for n in names)
    assert "mcp__vinc__vinc_ingest" not in names and "mcp__vinc__vinc_search" not in names


@pytest.mark.parametrize("cap,closed,open_", [
    ("vinc.delete", ("vinc_delete", "vinc_delete_edge", "vinc_merge_nodes", "vinc_doc_delete"),
     ("vinc_ingest", "vinc_search")),
    ("vinc.write", ("vinc_ingest", "vinc_ingest_rows", "vinc_tokens_import", "vinc_doc_put", "vinc_doc_extract",
                    "vinc_doc_extract_preview", "vinc_doc_extract_apply", "vinc_merge_reject",
                    "vinc_community_page_save", "vinc_community_moderate_lock", "vinc_run_start",
                    "vinc_run_submit"),
     ("vinc_delete", "vinc_node")),
])
def test_a_vinc_capability_closes_the_vinc_tools_it_names(cap, closed, open_):
    for verdict in ("deny", "approve"):
        names = set(claude_disallowed({"capabilities": {verdict: [cap]}}))
        for tool in closed:
            assert {f"mcp__vinc__{tool}", f"mcp__claude_ai_Vinc__{tool}"} <= names, (verdict, tool)
        for tool in open_:
            assert f"mcp__vinc__{tool}" not in names, (verdict, tool)
    assert cap not in capability_maps.unenforced({"deny": [cap]})


def test_an_allow_list_for_other_servers_does_not_hide_the_graph():
    names = claude_disallowed({"capabilities": {"allow": ["github.pr.read"]}})
    assert "mcp__linear__save_issue" in names and not any("vinc_" in n for n in names)


GRAPH_WRITES = ("vinc_ingest", "vinc_ingest_rows", "vinc_tokens_import", "vinc_doc_put", "vinc_doc_extract",
                "vinc_doc_extract_preview", "vinc_doc_extract_apply", "vinc_merge_reject",
                "vinc_run_start", "vinc_run_submit")
COMMUNITY_READS = ("vinc_community_feed", "vinc_community_post", "vinc_community_topics",
                   "vinc_community_agent_detail", "vinc_community_agent_export",
                   "vinc_community_preview_agent_import", "vinc_community_get_agent_import_result")
COMMUNITY_WRITES = ("vinc_community_post_create", "vinc_community_post_reply", "vinc_community_page_save",
                    "vinc_community_page_revert", "vinc_community_social_edit", "vinc_community_react",
                    "vinc_community_report", "vinc_community_share_create", "vinc_community_share_version",
                    "vinc_community_share_withdraw", "vinc_community_pack_share", "vinc_community_pack_withdraw",
                    "vinc_community_import_agent", "vinc_community_import_agent_replacing_role")
COMMUNITY_MODERATE = ("vinc_community_moderate_lock", "vinc_community_moderate_unlock",
                      "vinc_community_moderate_remove", "vinc_community_moderate_restore",
                      "vinc_community_moderate_retire", "vinc_community_appoint_operator",
                      "vinc_community_resolve_report", "vinc_community_community_edit",
                      "vinc_community_topic_save", "vinc_community_share_remove",
                      "vinc_community_share_restore")
ALL_COMMUNITY_WRITES = COMMUNITY_WRITES + COMMUNITY_MODERATE


def shell_disallowed(props: dict) -> list[str]:
    entry = roles.build_payload([role(props)["node"]])["roles"][0]
    text = roles.render_shell(entry)
    line = next((l for l in text.splitlines() if l.startswith("disallowedTools: ")), None)
    return [] if line is None else line.removeprefix("disallowedTools: ").split(", ")


def qualified_vinc(names) -> list[str]:
    ordered = sorted(names)
    return [f"mcp__{host}__{name}" for host in ("vinc", "claude_ai_Vinc") for name in ordered]


def test_the_vinc_map_follows_every_tool_the_server_serves():
    assert len(COMMUNITY_READS) == 7 and len(COMMUNITY_WRITES) == 14 and len(COMMUNITY_MODERATE) == 11
    served = {t["name"]: t.get("annotations") or {}
              for t in tools.TOOLS + tools.HOST_TOOLS + community_tools.OPERATOR_SPECS}
    expected = {}
    for name, ann in served.items():
        if ann.get("readOnlyHint") and tools.tool_tier(name) == "viewer":
            expected[name] = ("vinc.read",)
        elif tools.tool_tier(name) == "admin":
            expected[name] = ("vinc.delete",)
        elif name in COMMUNITY_MODERATE:
            expected[name] = ("vinc.write", "vinc.community.write", "vinc.community.moderate")
        elif name in COMMUNITY_WRITES:
            expected[name] = ("vinc.write", "vinc.community.write")
        else:
            expected[name] = ("vinc.write",)
    for name in community_tools.WEB_ONLY:
        expected[name] = ("vinc.read",) if name in COMMUNITY_READS else ("vinc.write", "vinc.community.write")
    for name in tools.LEGACY_TOOLS:
        expected[name] = ("vinc.write",)
    assert dict(capability_maps.VINC_MAP) == expected
    assert not set(community_tools.WEB_ONLY + community_tools.OPERATOR_TOOLS) & {t["name"] for t in tools.TOOLS}
    for name in COMMUNITY_READS:
        assert capability_maps.VINC_MAP[name] == ("vinc.read",)
    for name in GRAPH_WRITES:
        assert capability_maps.VINC_MAP[name] == ("vinc.write",)


@pytest.mark.parametrize("verdict", ("deny", "approve"))
def test_vinc_write_still_closes_graph_and_all_community_writes(verdict):
    caps = {verdict: ["vinc.write"]}
    expected = sorted(GRAPH_WRITES + ALL_COMMUNITY_WRITES)
    got = capability_maps.blocked_tools(caps)
    assert got["vinc"] == expected
    assert got["capabilities"] == {"vinc.write": verdict}
    assert shell_disallowed({"capabilities": caps}) == qualified_vinc(expected)
    assert capability_maps.unenforced(caps) == []


@pytest.mark.parametrize("verdict", ("deny", "approve"))
def test_community_write_closes_all_25_community_writes_and_keeps_graph_writes_open(verdict):
    caps = {verdict: ["vinc.community.write"]}
    expected = sorted(ALL_COMMUNITY_WRITES)
    got = capability_maps.blocked_tools(caps)
    assert got["vinc"] == expected
    assert got["capabilities"] == {"vinc.community.write": verdict}
    assert not (set(GRAPH_WRITES) & set(got["vinc"]))
    assert not (set(COMMUNITY_READS) & set(got["vinc"]))
    assert shell_disallowed({"capabilities": caps}) == qualified_vinc(expected)
    assert capability_maps.unenforced(caps) == []


@pytest.mark.parametrize("verdict", ("deny", "approve"))
def test_community_moderate_closes_only_the_11_operator_tools(verdict):
    caps = {verdict: ["vinc.community.moderate"]}
    expected = sorted(COMMUNITY_MODERATE)
    got = capability_maps.blocked_tools(caps)
    assert got["vinc"] == expected
    assert got["capabilities"] == {"vinc.community.moderate": verdict}
    assert not (set(GRAPH_WRITES) & set(got["vinc"]))
    assert not (set(COMMUNITY_WRITES) & set(got["vinc"]))
    assert not (set(COMMUNITY_READS) & set(got["vinc"]))
    assert shell_disallowed({"capabilities": caps}) == qualified_vinc(expected)
    assert capability_maps.unenforced(caps) == []


@pytest.mark.parametrize("verdict", ("deny", "approve"))
def test_community_and_vinc_wildcard_patterns_close_the_matching_tools(verdict):
    community_caps = {verdict: ["vinc.community.*"]}
    got = capability_maps.blocked_tools(community_caps)
    assert got["vinc"] == sorted(ALL_COMMUNITY_WRITES)
    assert got["capabilities"] == {"vinc.community.moderate": verdict, "vinc.community.write": verdict}
    assert shell_disallowed({"capabilities": community_caps}) == qualified_vinc(ALL_COMMUNITY_WRITES)
    assert capability_maps.unenforced(community_caps) == []

    all_caps = {verdict: ["vinc.*"]}
    got_all = capability_maps.blocked_tools(all_caps)
    assert got_all["vinc"] == sorted(capability_maps.VINC_MAP)
    assert got_all["capabilities"] == {
        "vinc.community.moderate": verdict, "vinc.community.write": verdict,
        "vinc.delete": verdict, "vinc.read": verdict, "vinc.write": verdict,
    }
    assert shell_disallowed({"capabilities": all_caps}) == qualified_vinc(capability_maps.VINC_MAP)
    assert capability_maps.unenforced(all_caps) == []


def test_any_closed_capability_on_a_multi_capability_tool_closes_it_without_duplicates():
    def vinc_only(names):
        return [n for n in names if n.startswith(("mcp__vinc__", "mcp__claude_ai_Vinc__"))]

    caps = {"allow": ["vinc.community.write"], "deny": ["vinc.write"]}
    got = capability_maps.blocked_tools(caps)
    assert got["vinc"] == sorted(GRAPH_WRITES + ALL_COMMUNITY_WRITES)
    assert vinc_only(shell_disallowed({"capabilities": caps})) == qualified_vinc(GRAPH_WRITES + ALL_COMMUNITY_WRITES)

    split = {"allow": ["vinc.write"], "deny": ["vinc.community.write"]}
    got_split = capability_maps.blocked_tools(split)
    assert got_split["vinc"] == sorted(ALL_COMMUNITY_WRITES)
    assert vinc_only(shell_disallowed({"capabilities": split})) == qualified_vinc(ALL_COMMUNITY_WRITES)

    both = {"deny": ["vinc.write"], "approve": ["vinc.community.write"]}
    got_both = capability_maps.blocked_tools(both)
    assert got_both["vinc"] == sorted(GRAPH_WRITES + ALL_COMMUNITY_WRITES)
    assert got_both["capabilities"] == {"vinc.community.write": "approve", "vinc.write": "deny"}
    assert shell_disallowed({"capabilities": both}) == qualified_vinc(GRAPH_WRITES + ALL_COMMUNITY_WRITES)

    allow_only = {"allow": ["vinc.community.write"]}
    assert capability_maps.blocked_tools(allow_only)["vinc"] == []
    assert vinc_only(shell_disallowed({"capabilities": allow_only})) == []


def test_the_export_takes_the_vinc_server_names_and_keeps_their_case():
    source = got(pack_role("concept:agent-maker"))
    names = disallowed(export(source, vinc_servers="vinc,MyVinc,claude_ai_Vinc,vinc"))
    assert [n for n in names if n.endswith("__vinc_delete")] == [
        "mcp__vinc__vinc_delete", "mcp__MyVinc__vinc_delete", "mcp__claude_ai_Vinc__vinc_delete"]
    assert disallowed(export(source, vinc_servers=["claude_ai_Vinc"]))[0] == "mcp__claude_ai_Vinc__vinc_delete"
    assert {FULL.fullmatch(n)["server"] for n in disallowed(export(source))} == {"vinc", "claude_ai_Vinc"}
    bad = export(source, vinc_servers="vinc,bad name")
    assert bad["executed"] is False and bad["error"] == "invalid_vinc_servers"
    skill = export(source, "skill", vinc_servers="Graph")["content"]
    assert "Graph__vinc_delete" in skill and "  Graph:\n    tools:\n      exclude:" in skill


class Bridge:
    owner = OWNER

    def __init__(self):
        self.calls = []

    def request(self, method, path, params=None, **_kwargs):
        self.calls.append(params)
        return export(got(pack_role("concept:agent-maker")), params["format"],
                      vinc_servers=params.get("vinc_servers"))


def test_the_tool_the_rest_route_and_the_cli_carry_the_server_names():
    bridge = Bridge()
    result = tools.call("vinc_role_export", {"role": "agent-maker", "format": "claude",
                                             "vinc_servers": "Vinc"}, bridge)
    assert bridge.calls[-1]["vinc_servers"] == "Vinc" and disallowed(result)[0] == "mcp__Vinc__vinc_delete"
    refused = tools.call("vinc_role_export", {"role": "agent-maker", "format": "claude",
                                              "vinc_servers": "a b"}, bridge)
    assert refused["error"] == "invalid_vinc_servers" and len(bridge.calls) == 1
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))
    from test_rest_v1 import Server
    srv = Server(scope="read")
    srv.bridge.request = bridge.request
    try:
        status, _headers, body = srv.request(
            "GET", "/v1/roles/agent-maker/export?format=claude&vinc_servers=claude_ai_Vinc")
        assert status == 200 and disallowed(body)[0] == "mcp__claude_ai_Vinc__vinc_delete"
    finally:
        srv.close()
    args = SimpleNamespace(cmd="role", rolecmd="export", owner=None, id="agent-maker", format="claude",
                           out=None, vinc_server=["vinc", "claude_ai_Vinc"])
    assert tool_request(args) == ("vinc_role_export", {"role": "agent-maker", "format": "claude",
                                                       "vinc_servers": "vinc,claude_ai_Vinc"}, None)


def test_a_bare_name_is_qualified_or_named_in_the_shell_never_passed_silently():
    props = {"disallowed_tools": ["Bash", "merge_pull_request", "vinc_delete", "frobnicate",
                                  "mcp__x__y"], "tool_servers": {"gh": "github"}}
    names = claude_disallowed(props)
    assert names == ["Bash", "mcp__github__merge_pull_request", "mcp__gh__merge_pull_request",
                     "mcp__vinc__vinc_delete", "mcp__claude_ai_Vinc__vinc_delete", "frobnicate",
                     "mcp__x__y"]
    assert capability_maps.unqualified(props) == ["frobnicate"]
    text = export(role(props))["content"]
    section = text.split("## Disallowed tools no host tool matches", 1)[1]
    assert "frobnicate" in section and "merge_pull_request" not in section
    clean = export(role({"disallowed_tools": ["Bash", "vinc_delete"]}))["content"]
    assert "## Disallowed tools no host tool matches" not in clean


def test_vinc_s_own_search_and_fetch_are_qualified_like_its_other_tools():
    props = {"disallowed_tools": ["search", "fetch"]}
    assert claude_disallowed(props) == [
        "mcp__vinc__search", "mcp__claude_ai_Vinc__search", "mcp__vinc__fetch", "mcp__claude_ai_Vinc__fetch"]
    assert capability_maps.unqualified(props) == []
    assert "## Disallowed tools no host tool matches" not in export(role(props))["content"]


def test_the_fix_rule_is_exported_as_its_own_section_after_verify():
    rule = "A failed package is fixed by the Checker through fh; a fresh session re-checks the fix in the four risk classes."
    entry = roles.build_payload([role({"verify": "Check the rows.", "fix_rule": rule})["node"]])["roles"][0]
    text = roles.render_shell(entry)
    assert "## Fix rule\n\n" + rule in text
    assert text.index("## Verify") < text.index("## Fix rule")


def test_the_compact_shell_carries_the_fix_rule_and_a_role_without_one_is_unchanged():
    rule = "A failed package is fixed by the Checker through fh; a fresh session re-checks the fix in the four risk classes."
    entry = roles.build_payload([role({"fix_rule": rule})["node"]])["roles"][0]
    text = roles.render_shell(entry, compact=True)
    assert "## Fix rule\n" + rule in text
    assert text.index("## Person only") < text.index("## Fix rule")
    plain = roles.build_payload([role({})["node"]])["roles"][0]
    assert "## Fix rule" not in roles.render_shell(plain, compact=True)
