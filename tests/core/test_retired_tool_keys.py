from __future__ import annotations

import base64
import copy

import pytest

from api import community_agents as ca, packfile, query, role_contract as rc
from api.server import VincApp
from tests.core.stored_tool_keys import stored_before_retirement
from tests.core.test_community_agents import authored
from tests.core.test_first_contact_store import OWNER, app_for, store  # noqa: F401
from tests.core.test_starter_upgrade_store import legacy_roles, stored, upgrade
from vinc_mcp import roles

ROLE = "concept:agent-tooled"
POLICY = "decision:policy-tooled"
PROCEDURE = "concept:procedure-tooled"
TOOLS = ["Edit", "Write", "mcp__github__merge_pull_request"]


def role_node(**extra):
    props = {"mission": "Do the work.", "tier": "execute", "rung": "strong", "never": ["merge"],
             "person_only": [{"action": "merge", "reason": "A person merges."}], **extra}
    return {"id": ROLE, "type": "concept", "title": "Tooled", "domain": "agent",
            "one_liner": props["mission"], "props": props}


def write(st, nodes):
    status, res = VincApp.write_ingest(app_for(st), {"owner": OWNER, "nodes": list(nodes), "edges": []})
    assert status == 200, res
    return res


def refused(res):
    return [w for w in res.get("warnings", []) if "is retired and takes no new values" in w]


def read(st, nid=ROLE):
    return query.node(nid, owner=OWNER, store=st)["node"]


def seed(st, nodes):
    with stored_before_retirement():
        res = write(st, nodes)
    assert res["executed"] and not refused(res), res


@pytest.mark.parametrize("key,value", [("disallowed_tools", TOOLS), ("tool_servers", {"gh": "github"})])
def test_a_new_value_for_a_retired_key_is_refused_and_points_to_capabilities_deny(key, value):
    said = rc.retired_tool_key_refusals(role_node(**{key: value}))
    assert len(said) == 1 and f"{key} is retired" in said[0] and "capabilities.deny" in said[0]
    assert rc.retired_tool_key_refusals(role_node(**{key: None})) == []
    assert rc.retired_tool_key_refusals(role_node(**{key: value}), {key: value}) == []
    assert rc.retired_tool_key_refusals(role_node(**{key: value}), '{"%s": null}' % key)


def test_procedures_and_policy_rules_refuse_disallowed_tools_too():
    proc = {"id": PROCEDURE, "type": "concept", "props": {"kind": "procedure", "disallowed_tools": ["Edit"]}}
    assert "procedure" in rc.retired_tool_key_refusals(proc)[0]
    policy = {"id": POLICY, "type": "decision", "props": {"rule": {"disallowed_tools": ["Edit"]}}}
    assert "rule.disallowed_tools" in rc.retired_tool_key_refusals(policy)[0]
    assert rc.retired_tool_key_refusals(policy, {"rule": {"disallowed_tools": ["Edit"]}}) == []
    assert rc.retired_tool_key_refusals({"id": "concept:other", "props": {"disallowed_tools": ["Edit"]}}) == []


@pytest.mark.parametrize("key,value", [("disallowed_tools", TOOLS), ("tool_servers", {"gh": "github"})])
def test_the_ingest_refuses_a_role_that_sets_a_retired_key(store, key, value):
    res = write(store, [role_node(**{key: value})])
    assert refused(res) and res.get("partial")
    assert not query.node(ROLE, owner=OWNER, store=store).get("node")


def test_a_stored_role_reads_patches_and_renders_the_same_and_null_removes_the_key(store):
    seed(store, [role_node(disallowed_tools=TOOLS, tool_servers={"gh": "github"})])
    node = read(store)
    assert node["props"]["disallowed_tools"] == TOOLS and node["props"]["tool_servers"] == {"gh": "github"}
    before = roles.disallowed(node["props"], roles.adapter_for())
    assert {"Edit", "Write"} <= set(before)

    res = write(store, [{"id": ROLE, "type": "concept", "expected_rev": node["rev"],
                         "props_patch": {"notes": "kept"}}])
    assert res["executed"] and not refused(res), res
    node = read(store)
    assert node["props"]["disallowed_tools"] == TOOLS
    assert roles.disallowed(node["props"], roles.adapter_for()) == before

    res = write(store, [{"id": ROLE, "type": "concept", "expected_rev": node["rev"],
                         "props_patch": {"disallowed_tools": TOOLS + ["Bash"]}}])
    assert refused(res)
    assert read(store)["props"]["disallowed_tools"] == TOOLS

    res = write(store, [{"id": ROLE, "type": "concept", "expected_rev": node["rev"],
                         "props_patch": {"disallowed_tools": None, "tool_servers": None}}])
    assert res["executed"] and not refused(res), res
    assert not {"disallowed_tools", "tool_servers"} & set(read(store)["props"])


def test_the_starter_upgrade_drops_a_stored_disallowed_tools_without_the_seeding_bypass(store):
    seed(store, legacy_roles())
    assert "disallowed_tools" in stored(store)["concept:agent-reviewer"]["props"]
    report = upgrade(store, apply=True)
    assert report
    assert all("disallowed_tools" not in row["props"] for row in stored(store).values())


def stored_share(key="disallowed_tools", value=("Edit",)):
    snapshot, source = authored()
    snapshot = copy.deepcopy(snapshot)
    snapshot["role"]["props"][key] = list(value) if isinstance(value, tuple) else value
    return snapshot, {**source, "hash": ca.digest(snapshot)}


def test_a_stored_share_that_holds_disallowed_tools_still_renders_inspects_and_exports():
    snapshot, source = stored_share()
    ca.validate(snapshot, source)
    status, out = VincApp.render_community_agent(None, {"snapshot": snapshot, "source": source, "format": "claude"})
    assert status == 200, out
    file = roles.render_community_export(snapshot, source, "vincpack", pack_encoder=packfile.to_bytes)
    inspected = ca.inspect_pack({"encoding": "base64", "content": file["content"]})
    assert inspected["executed"]
    pack = inspected["pack"]
    assert pack["fragment"]["nodes"][0]["props"]["disallowed_tools"] == ["Edit"]
    assert ca.validate_agent_file(pack) == (snapshot, source)


def test_a_shared_agent_that_carries_disallowed_tools_is_refused_on_import():
    snapshot, source = stored_share()
    with pytest.raises(ValueError, match="agent_uses_retired_tool_keys"):
        ca.validate_import(owner=OWNER, snapshot=snapshot, source=source, local=True)
    snapshot, source = stored_share("tool_servers", {"gh": "github"})
    with pytest.raises(ValueError, match="invalid_agent_props"):
        ca.validate_import(owner=OWNER, snapshot=snapshot, source=source, local=True)


def test_importing_a_stored_share_with_disallowed_tools_writes_nothing():
    snapshot, source = stored_share()
    file = roles.render_community_export(snapshot, source, "vincpack", pack_encoder=packfile.to_bytes)
    pack = packfile.from_bytes(base64.b64decode(file["content"]))
    assert ca.import_file(pack, owner=OWNER, store=None)["executed"] is False
