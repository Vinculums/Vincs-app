import importlib
import sys
import types
from pathlib import Path

from vinc_client import capabilities, role_policy

API = Path(__file__).resolve().parents[2] / "api"


def _hub(name="role_policy_contract"):
    if "hub_api" not in sys.modules:
        package = types.ModuleType("hub_api")
        package.__path__ = [str(API)]
        sys.modules["hub_api"] = package
    return importlib.import_module(f"hub_api.{name}")


def test_the_vocabulary_is_the_same_on_both_sides():
    hub = _hub()
    for name in ("OUTPUT_KINDS", "ACT_MODES", "BUDGET_INTS", "BUDGET_NUMBERS",
                 "CAPABILITY_LISTS", "MAX_ENTRIES"):
        assert getattr(hub, name) == getattr(role_policy, name), name
    for name in ("ACTION", "CAPABILITY"):
        assert getattr(hub, name).pattern == getattr(role_policy, name).pattern, name


def test_what_the_hub_accepts_the_client_reads():
    hub = _hub()
    props = {"output_kind": "write_proposal", "act_policy": {"merge": "ask_first"},
             "budget": {"model_calls": 12, "wall_seconds": 60.5},
             "capabilities": {"allow": ["vinc.read"], "deny": ["git.push"]}}
    assert hub.check(props) == []
    policy = role_policy.RolePolicy.from_contract({"id": "concept:agent-x", "props": props})
    assert policy.act("merge") == "ask_first" and policy.capability("git.push") == "deny"


def test_the_capability_vocabulary_is_the_same_on_both_sides():
    hub = _hub("capabilities")
    maps = _mcp("capability_maps")
    assert hub.VOCABULARY_VERSION == capabilities.VOCABULARY_VERSION
    assert hub.CAPABILITIES == frozenset(capabilities.CAPABILITIES)
    assert hub.FAMILIES == capabilities.FAMILIES
    every_mapped = {cap for table in capabilities.SERVER_MAPS.values() for cap in table.values()}
    vinc_mapped = {cap for caps in maps.VINC_MAP.values() for cap in caps}
    assert every_mapped | set(capabilities.BUILTIN_MAP.values()) | vinc_mapped <= hub.CAPABILITIES
    for cap in ("vinc.community.write", "vinc.community.moderate"):
        assert cap in hub.CAPABILITIES and capabilities.CAPABILITIES[cap].strip()
    assert hub.is_known("vinc.community.*") and capabilities.is_known("vinc.community.*")


def test_the_hub_warns_on_a_typo_inside_a_known_family_only():
    hub = _hub()
    warned = hub.check({"capabilities": {"deny": ["github.pr.merg", "acme.deploy"],
                                         "approve": ["github.pr.*"]}})
    assert len(warned) == 1 and "github.pr.merg" in warned[0] and "acme" not in warned[0]


def _claude_builtins():
    import json
    adapter = json.loads((API.parent / "vinc_mcp/host_adapters/claude-code.json").read_text(encoding="utf-8"))
    return {cap: names for cap, names in adapter["fields"]["builtin_tools"]["map"].items() if cap in capabilities.BUILTIN_MAP.values()}


def _mcp(name):
    if "hub_mcp" not in sys.modules:
        package = types.ModuleType("hub_mcp")
        package.__path__ = [str(API.parent / "vinc_mcp")]
        sys.modules["hub_mcp"] = package
    return importlib.import_module(f"hub_mcp.{name}")


def test_the_run_protocol_judges_a_capability_as_the_client_does():
    protocol = _mcp("run_protocol")
    caps = {"deny": ["shell.*", "github.repo.write", "vinc.community.*"], "approve": ["github.pr.*"],
            "allow": ["github.pr.read", "vinc.read", "vinc.write"]}
    policy = role_policy.RolePolicy.from_contract({"id": "concept:agent-x",
                                                   "props": {"capabilities": caps}})
    for cap in ("shell.exec", "github.repo.write", "github.pr.merge", "github.pr.read",
                "vinc.read", "vinc.write", "vinc.community.write", "vinc.community.moderate",
                "slack.read", "shell"):
        assert protocol.capability_verdict(caps, cap) == policy.capability(cap), cap


def test_the_hub_maps_are_the_client_maps():
    maps = _mcp("capability_maps")
    assert {s: dict(t) for s, t in maps.SERVER_MAPS.items()} == \
        {s: dict(t) for s, t in capabilities.SERVER_MAPS.items()}
    assert dict(maps.BUILTIN_MAP) == dict(capabilities.BUILTIN_MAP)
    assert maps.CAPABILITY_PATTERN.pattern == _hub().CAPABILITY.pattern


def test_an_export_closes_the_tools_the_client_hides():
    from vinc_client.tool_policy import RoleToolPolicy
    maps = _mcp("capability_maps")
    for caps in ({"deny": ["github.pr.merge", "shell.*"], "approve": ["github.repo.write"]},
                 {"allow": ["vinc.read", "github.pr.read", "fs.read"], "approve": ["github.pr.write"]}):
        policy = RoleToolPolicy.from_contract({"id": "concept:agent-x", "props": {"capabilities": caps}})
        got = maps.blocked_tools(caps, _claude_builtins())
        for server, table in maps.SERVER_MAPS.items():
            for name in table:
                hidden = not policy.allows(f"mcp__{server}__{name}")
                assert hidden == (name in got["servers"].get(server, [])), (server, name)
        for name in (n for names in _claude_builtins().values() for n in names):
            assert (not policy.allows(name)) == (name in got["builtins"]), name


def test_the_hub_and_the_client_read_tool_servers_alike():
    hub, maps = _hub("capabilities"), _mcp("capability_maps")
    assert hub.TOOL_SERVERS == tuple(sorted(capabilities.SERVER_MAPS)) == tuple(sorted(maps.SERVER_MAPS))
    assert hub.SERVER_NAME.pattern == capabilities.SERVER_NAME.pattern == maps.SERVER_NAME.pattern
    assert hub.TOOL_SERVERS_MAX == capabilities.TOOL_SERVERS_MAX == maps.TOOL_SERVERS_MAX
    for value in ({"gh": "github"}, {"GH.x-1": "linear"}, {"gh": "gitlab"}, {"": "github"},
                  ["gh"], {f"s{i}": "slack" for i in range(33)}):
        assert hub.tool_servers_ok(value) == (capabilities.parse_tool_servers(value) is not None), value


def test_an_export_closes_the_aliased_tools_the_client_hides(monkeypatch):
    from vinc_client.tool_policy import RoleToolPolicy
    monkeypatch.delenv(capabilities.TOOL_SERVERS_ENV, raising=False)
    maps = _mcp("capability_maps")
    props = {"capabilities": {"deny": ["github.pr.merge", "fs.write"]},
             "tool_servers": {"gh": "github", "files": "filesystem"}}
    policy = RoleToolPolicy.from_contract({"id": "concept:agent-x", "props": props})
    closed = set(maps.host_disallowed(props, builtins=_claude_builtins(), vinc_hosts=("vinc", "claude_ai_Vinc"),
                                      mcp_name="mcp__{server}__{tool}"))
    for known, hosts in maps.host_servers(props).items():
        for host in hosts:
            for name in maps.SERVER_MAPS[known]:
                tool = f"mcp__{host}__{name}"
                assert (not policy.allows(tool)) == (tool in closed), tool
