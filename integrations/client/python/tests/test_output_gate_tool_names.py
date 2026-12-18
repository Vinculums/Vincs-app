from __future__ import annotations

import itertools

import pytest

from output_gate_corpus_record import PROPS

from vinc_client import output_gate as og
from vinc_client import tool_names
from vinc_client.output_gate import OutputGate, RecordedAction

_OLD_INTERNAL = ("claude-code-remote", "claude_code_remote", "vinc")


def _old_tool_kinds(tool: str, target: str) -> set[str]:
    name = tool.strip().lower()
    server, _, basename = name.rpartition("__") if name.startswith("mcp__") else ("", "", name)
    if name in og._TOOL_KINDS or basename in og._TOOL_KINDS:
        return set(og._TOOL_KINDS.get(name) or og._TOOL_KINDS[basename])
    if basename in og._BRANCH_WRITE_TOOLS:
        return og._ref_kinds(target or None, "") or {"vcs.push"}
    if basename.startswith(("publish_", "deploy_")):
        return {"publish"} if basename.startswith("publish_") else {"deploy"}
    if basename in og._MAIL_SERVER_TOOLS and server and not any(s in server for s in _OLD_INTERNAL):
        return {"message.send"}
    return set()


_SERVERS = ["", "vinc", "claude_ai_Vinc", "claude-code-remote", "claude_code_remote", "github", "slack",
            "gmail", "my__srv", "mcp", "x"]
_TOOLS = [*og._TOOL_KINDS, *og._BRANCH_WRITE_TOOLS, *og._MAIL_SERVER_TOOLS, "publish_site", "deploy_x",
          "vinc_search", "read_file", "", "a__b"]
_PLAIN = ["Bash", "Read", "send_message", "merge_pull_request", "mcp__", "mcp__send_message", "mcp____reply",
          "MCP__Gmail__Send_Message", " mcp__slack__post_message ", "mcp_gmail_send_message", "push_files"]


def _names():
    yield from _PLAIN
    for server, tool in itertools.product(_SERVERS, _TOOLS):
        yield f"mcp__{server}__{tool}"


@pytest.mark.parametrize("target", ["", "main", "feature/x"])
def test_claude_code_tool_records_read_as_before(target):
    for name in _names():
        assert og._tool_kinds(name, target) == _old_tool_kinds(name, target), name
        cc = og.tool_name_format({"mcp_name": "mcp__{server}__{tool}", "vinc_servers": ["vinc", "claude_ai_Vinc"],
                                  "host_servers": list(tool_names.FALLBACK["host_servers"])})
        assert og._tool_kinds(name, target, cc) == _old_tool_kinds(name, target), name


def test_bare_tool_names_read_under_a_bare_format():
    bare = {"mcp_name": "{tool}", "vinc_servers": ["vinc"]}
    assert og.tool_parts("merge_pull_request", bare) == ("?", "merge_pull_request")
    assert og.action_kinds(RecordedAction(tool="merge_pull_request"), bare) == {"vcs.merge"}
    assert og.action_kinds(RecordedAction(tool="send_message"), bare) == {"message.send"}
    assert og.action_kinds(RecordedAction(tool="send_message")) == frozenset()


def test_other_host_format_reads_server_and_tool():
    gem = {"mcp_name": "mcp_{server}_{tool}", "vinc_servers": ["vinc"]}
    assert og.action_kinds(RecordedAction(tool="mcp_vinc_send_message"), gem) == frozenset()
    assert og.action_kinds(RecordedAction(tool="mcp_gmail_send_message"), gem) == {"message.send"}
    assert og.action_kinds(RecordedAction(tool="mcp_github_merge_pull_request"), gem) == {"vcs.merge"}


def test_prefix_that_does_not_parse_is_never_internal():
    assert og.tool_parts("mcp__vinc_send_message") == ("?", "vinc_send_message")
    assert og.tool_parts("mcp____send_message") == ("?", "send_message")
    assert og.action_kinds(RecordedAction(tool="mcp____send_message")) == {"message.send"}


@pytest.mark.parametrize("bad", [None, {}, {"mcp_name": "no placeholder"}, {"mcp_name": 3},
                                 {"mcp_name": "{tool}{tool}"}, {"mcp_name": "{tool}", "vinc_servers": "vinc"},
                                 {"mcp_name": "{tool}", "vinc_servers": [""]}, "mcp__{server}__{tool}"])
def test_unusable_format_falls_back_to_claude_code(bad):
    got = og.tool_name_format(bad)
    assert got.mcp_name == tool_names.FALLBACK["mcp_name"]
    assert got == og.tool_name_format()
    assert "vinc" in got.internal and "claude-code-remote" in got.internal


def test_gate_takes_the_format():
    ran = [RecordedAction(tool="send_message", observed_by="host", exit_status=0)]
    default = OutputGate(PROPS).evaluate("done", record=ran, host_observed=True)
    bare = OutputGate(PROPS, tool_names={"mcp_name": "{tool}"}).evaluate("done", record=ran, host_observed=True)
    assert default.verdict == "pass"
    assert (bare.verdict, bare.person_only_actions) == ("interrupt", ("send",))
