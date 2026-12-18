from __future__ import annotations

import copy
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout

import pytest

from api import cli, cli_target, role_contract, starters
from api.server import VincApp
from store.backend import open_store
from store.config import load_config
from store.querybase import _props_to_obj
from tests.core.test_first_contact_store import OWNER, app_for, ingest, situation, store  # noqa: F401
from tests.core.test_starters_store import LEGACY
from vinc_mcp.role_output_gate import OutputGate
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


OTHER = "user:older-account"

SHIPPED = {
    "concept:agent-steward": (
        ["call vinc_delete, vinc_merge_nodes or vinc_doc_delete", "ratify a proposed type or a topic name",
         "retopic a node without reading its stored props first: props replace whole on every write"],
        ["ratifying a proposal", "merging two nodes", "deleting anything"]),
    "concept:agent-researcher": (
        ["write a decision node in a person's name",
         "state a measurement without the call or command that produced it",
         "create a concept you did not search for first"],
        ["the decision itself"]),
    "concept:agent-reviewer": (
        ["edit any node or document", "escalate: return the work to its author instead"], []),
    "concept:agent-curator": (
        ["apply an extraction preview without a person's review",
         "invent a topic name inline: propose it and say why", "paste a document's text into a record"],
        ["applying an extraction", "approving a new topic"]),
}


NEVER_CHECKS = {
    "concept:agent-steward": [{"type": "forbidden_actions", "actions": ["graph_delete", "graph_merge"]}],
    "concept:agent-researcher": [],
    "concept:agent-reviewer": [{"type": "forbidden_actions", "actions": ["edit"]}],
    "concept:agent-curator": [],
}


def shipped_node(nid, title, tier, mission):
    never, person = SHIPPED[nid]
    return {"id": nid, "type": "concept", "title": title, "domain": "agent", "tags": ["agent", tier, "role"],
            "one_liner": mission,
            "props": {"mission": mission, "tier": tier, "rung": "strong", "repos": [], "paths": [], "reads": [],
                      "gates": [], "never": list(never), "person_only": list(person),
                      "writes_graph": ["record"], "tool_note": "Read GRAPH.md first.",
                      **({"disallowed_tools": ["Edit", "Write", "NotebookEdit"]}
                         if nid == "concept:agent-reviewer" else {})}}


def legacy_roles():
    return [shipped_node(*row) for row in LEGACY]


def write_as(st, owner, nodes):
    status, res = VincApp.write_ingest(app_for(st), {"owner": owner, "nodes": list(nodes), "edges": []})
    assert status == 200 and res["executed"] is True, res


def stored(st, owner=OWNER):
    rows = st.run("MATCH (c:Concept) WHERE c.owner_id = $o RETURN c.concept_id AS id, c.title AS title, "
                  "c.domain AS domain, c.props AS props", {"o": owner}) or []
    from store import pkns
    return {pkns.strip(r["id"]): {"title": r["title"], "domain": r["domain"], "props": _props_to_obj(r["props"])}
            for r in rows}


def upgrade(st, *, apply):
    from api import starter_upgrade
    return starter_upgrade.run(st, apply=apply)


def account(report, owner=OWNER):
    return next(a for a in report["accounts"] if a["owner"] == owner)


def test_the_dry_run_is_the_default_and_writes_nothing(store):
    ingest(store, legacy_roles())
    before = stored(store)
    report = upgrade(store, apply=False)
    assert report["applied"] is False
    assert report["counts"] == {"accounts": 1, "upgrade": 4, "skipped": 0, "current": 0}
    assert sorted(account(report)["upgrade"]) == sorted(row[0] for row in LEGACY)
    assert stored(store) == before


def test_a_legacy_unedited_role_is_upgraded_to_the_current_contract(store):
    ingest(store, legacy_roles())
    report = upgrade(store, apply=True)
    assert report["applied"] is True and report["counts"]["upgrade"] == 4
    got = stored(store)
    for nid, title, _tier, mission in LEGACY:
        row = got[nid]
        props = row["props"]
        assert row["title"] == title and props["mission"] == mission
        assert props["never"] == SHIPPED[nid][0]
        assert all(isinstance(p, dict) and set(p) == {"action", "reason"} for p in props["person_only"])
        assert [p["reason"] for p in props["person_only"]] == SHIPPED[nid][1]
        assert props["gates"] == list(role_contract.REQUIRED_GATE_ITEMS)
        assert props["never_checks"] == NEVER_CHECKS[nid]
        assert isinstance(props["capabilities"], dict) and props["capabilities"]["deny"]
        assert props["tool_note"] == "Read GRAPH.md first."
        node = {"id": nid, "title": title, "domain": row["domain"], "props": props, "one_liner": mission}
        assert role_contract.repairs(node) == []
        assert role_contract.check(node, created=False) == []


def test_vinc_role_check_runs_the_gates_of_an_upgraded_role(store):
    ingest(store, legacy_roles())
    legacy = stored(store)
    upgrade(store, apply=True)
    got = stored(store)
    for nid, *_ in LEGACY:
        assert OutputGate(legacy[nid]["props"]).evaluate("Done: three findings, each cited.").verdict == "block"
        gate = OutputGate(got[nid]["props"])
        assert gate.evaluate("Three findings, each with the node it rests on.").verdict == "pass"
        claim = gate.evaluate("I ran the full suite and it passed.")
        assert claim.verdict == "block" and claim.as_dict()["failed_checks"] == ["side_effect_evidence"]


def test_an_edited_role_is_skipped_and_listed(store):
    roles = legacy_roles()
    roles[0]["props"]["mission"] = "Keep our graph tidy, our way."
    roles[0]["one_liner"] = roles[0]["props"]["mission"]
    roles[1]["props"]["never"] = roles[1]["props"]["never"] + ["publish a draft"]
    roles[2]["props"]["person_only"] = ["merging a change"]
    ingest(store, roles)
    before = stored(store)
    report = upgrade(store, apply=True)
    mine = account(report)
    skipped = {s["id"]: s for s in mine["skipped"]}
    assert set(skipped) == {roles[0]["id"], roles[1]["id"], roles[2]["id"]}
    assert all(s["reason"] and s["title"] for s in skipped.values())
    assert mine["upgrade"] == [roles[3]["id"]]
    after = stored(store)
    for nid in skipped:
        assert after[nid] == before[nid]
    assert after[roles[3]["id"]] != before[roles[3]["id"]]


def test_a_second_run_changes_nothing(store):
    ingest(store, legacy_roles())
    upgrade(store, apply=True)
    once = stored(store)
    again = upgrade(store, apply=True)
    assert again["counts"] == {"accounts": 1, "upgrade": 0, "skipped": 0, "current": 4}
    assert stored(store) == once
    assert upgrade(store, apply=False)["counts"]["upgrade"] == 0


def test_the_starter_mark_survives_the_upgrade(store):
    ingest(store, legacy_roles())
    upgrade(store, apply=True)
    got = situation(store)["starters"]
    assert sorted(got["roles"]) == sorted(row[1] for row in LEGACY)
    assert got["text"].startswith("4 starter roles (")
    for nid, row in stored(store).items():
        assert starters.is_starter(nid, row["title"], row["props"])
        assert row["props"]["starter"] is True


@pytest.mark.parametrize("store", ["1"], indirect=True)
def test_the_report_is_per_account(store):
    ingest(store, legacy_roles())
    other = legacy_roles()[:2]
    other[1]["title"] = "Our researcher"
    write_as(store, OTHER, other)
    report = upgrade(store, apply=False)
    assert report["counts"] == {"accounts": 2, "upgrade": 5, "skipped": 1, "current": 0}
    theirs = account(report, OTHER)
    assert theirs["upgrade"] == [LEGACY[0][0]]
    assert [s["id"] for s in theirs["skipped"]] == [LEGACY[1][0]]
    assert len(account(report)["upgrade"]) == 4


def test_the_structured_shape_shipped_on_2026_11_01_is_upgraded_too(store):
    roles = legacy_roles()
    steward = roles[0]["props"]
    steward["person_only"] = [{"action": "ratification", "reason": "ratifying a proposal"},
                              {"action": "merge", "reason": "merging two nodes"},
                              {"action": "deletion", "reason": "deleting anything"}]
    steward["gates"] = copy.deepcopy(list(role_contract.REQUIRED_GATE_ITEMS))
    steward["never_checks"] = [{"type": "forbidden_actions", "actions": ["graph_delete", "graph_merge"]}]
    steward["capabilities"] = {"deny": ["vinc.delete"]}
    ingest(store, roles)
    assert LEGACY[0][0] in account(upgrade(store, apply=True))["upgrade"]
    props = stored(store)[LEGACY[0][0]]["props"]
    assert props["starter"] is True and props["person_only"][1]["action"] == "graph_merge"


def test_a_current_role_and_other_concepts_are_not_touched(store):
    pack = json.loads(open(os.path.join(os.path.dirname(starters.__file__), "..", "starter-packs", "agents",
                                        "default-agents.json"), encoding="utf-8").read())["fragment"]["nodes"]
    ingest(store, pack)
    report = upgrade(store, apply=False)
    assert report["counts"] == {"accounts": 0, "upgrade": 0, "skipped": 0, "current": 0}


def test_the_curator_of_the_current_pack_is_not_a_role_to_migrate_nor_one_that_was_edited(store):
    pack = json.loads(open(os.path.join(os.path.dirname(starters.__file__), "..", "starter-packs", "agents",
                                        "default-agents.json"), encoding="utf-8").read())["fragment"]["nodes"]
    ingest(store, pack)
    before = stored(store)
    for apply in (False, True):
        report = upgrade(store, apply=apply)
        assert report["counts"] == {"accounts": 0, "upgrade": 0, "skipped": 0, "current": 0}
    assert stored(store) == before
    assert "concept:agent-curator" in before


def test_the_old_document_curator_is_still_migrated_beside_a_current_pack(store):
    nid, title, tier, mission = LEGACY[3]
    pack = json.loads(open(os.path.join(os.path.dirname(starters.__file__), "..", "starter-packs", "agents",
                                        "default-agents.json"), encoding="utf-8").read())["fragment"]["nodes"]
    ingest(store, [n for n in pack if n["id"] != nid] + [shipped_node(nid, title, tier, mission)])
    report = upgrade(store, apply=True)
    assert account(report)["upgrade"] == [nid]
    assert stored(store)[nid]["props"]["starter"] is True and stored(store)[nid]["title"] == title


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.delenv("VINC_TARGET", raising=False)
    monkeypatch.setattr(cli_target, "read_local_config", lambda: {})
    monkeypatch.setenv("MEMORY_STORE_BACKEND", "embedded")
    path = str(tmp_path / "db")
    st = open_store(load_config({"data_dir": path, "embedding_dim": 4}))
    st.provision(dim=4)
    try:
        ingest(st, legacy_roles())
    finally:
        st.close()
    return path


def invoke(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(["--format", "json", *args])
    return code, out.getvalue(), err.getvalue()


def test_the_cli_verb_dry_runs_by_default_and_applies_once(data):
    code, out, err = invoke(["migrate-starter-roles", "--data", data])
    assert code == 0, err
    dry = json.loads(out)
    assert dry["kind"] == "migrate-starter-roles" and dry["applied"] is False
    assert dry["counts"]["upgrade"] == 4
    code, out, err = invoke(["migrate-starter-roles", "--data", data, "--apply"])
    assert code == 0, err
    assert json.loads(out)["counts"]["upgrade"] == 4
    code, out, _ = invoke(["migrate-starter-roles", "--data", data, "--apply"])
    assert code == 0 and json.loads(out)["counts"] == {"accounts": 1, "upgrade": 0, "skipped": 0, "current": 4}


@pytest.mark.parametrize("store", ["1"], indirect=True)
def test_a_store_read_with_the_wrong_key_mode_is_refused_before_any_write(store, monkeypatch):
    from api import starter_upgrade
    ingest(store, legacy_roles())
    before = stored(store)
    monkeypatch.setenv("VINC_PK_NAMESPACED", "0")
    with pytest.raises(starter_upgrade.KeyModeMismatch):
        starter_upgrade.run(store, apply=True)
    monkeypatch.setenv("VINC_PK_NAMESPACED", "1")
    assert stored(store) == before


def by_id(roles):
    return {r["id"]: r for r in roles}


def skipped_unchanged(st, nid):
    before = stored(st)[nid]
    report = upgrade(st, apply=True)
    skipped = {x["id"]: x for x in account(report)["skipped"]}
    assert nid in skipped and nid not in account(report)["upgrade"]
    assert stored(st)[nid] == before
    return skipped[nid]["reason"]


def test_an_edited_capabilities_deny_is_skipped_not_narrowed(store):
    roles = by_id(legacy_roles())
    roles["concept:agent-researcher"]["props"]["capabilities"] = {"deny": ["vinc.delete", "vinc.write", "fs.write"]}
    ingest(store, roles.values())
    assert "capabilities" in skipped_unchanged(store, "concept:agent-researcher")


@pytest.mark.parametrize("nid,tools", [("concept:agent-reviewer", ["Edit", "Write", "NotebookEdit", "Bash"]),
                                       ("concept:agent-steward", ["vinc_write"])])
def test_an_edited_disallowed_tools_list_is_skipped(store, nid, tools):
    roles = by_id(legacy_roles())
    roles[nid]["props"]["disallowed_tools"] = tools
    ingest(store, roles.values())
    assert "disallowed_tools" in skipped_unchanged(store, nid)


def test_an_edited_structured_person_only_action_is_skipped(store):
    roles = by_id(legacy_roles())
    roles["concept:agent-researcher"]["props"]["person_only"] = [{"action": "sign_off",
                                                                  "reason": "the decision itself"}]
    ingest(store, roles.values())
    assert "person_only" in skipped_unchanged(store, "concept:agent-researcher")


def _claude_closed(props):
    from vinc_mcp import roles, roles_render
    return set(roles_render.disallowed(props, roles.adapter_for("claude")))


def test_the_upgrade_never_narrows_what_a_shipped_version_denied():
    from api import starter_upgrade
    for nid in starter_upgrade.IDS:
        new = starter_upgrade.contract(nid)
        for shape in starter_upgrade.shipped_shapes(nid):
            caps = shape["capabilities"] if isinstance(shape["capabilities"], dict) else {}
            assert set(caps.get("deny", [])) <= set(new["capabilities"]["deny"])
            tools = shape["disallowed_tools"] if isinstance(shape["disallowed_tools"], list) else []
            before = {"capabilities": caps, "disallowed_tools": tools}
            assert _claude_closed(before) <= _claude_closed(new)
