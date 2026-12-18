import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vinc_mcp import guards, tool_handlers  # noqa: E402
from test_run_state_entrances import KEY, Hub  # noqa: E402

UUID = "01a00000-0000-7000-8000-000000000001"
TEAM = "team:" + UUID
HOST = "concept:agent-host-claude-code"
NODE = {"id": HOST, "type": "concept", "title": "Claude Code host", "domain": "agent",
        "props": {"fields": {"model": {"map": {"strong": "opus"}}}}}


class _Bridge:
    owner = TEAM

    def __init__(self):
        self.calls = []

    def request(self, method, path, **kw):
        self.calls.append((method, path))
        return {"kind": "ingest", "executed": True}


@pytest.mark.parametrize("role,refused", [("viewer", True), ("editor", True), ("admin", False), (None, True)])
def test_r4_team_space_host_writes_need_the_owner(role, refused):
    bridge = _Bridge()
    out = tool_handlers._t_ingest({"nodes": [NODE], "owner": TEAM, "_caller": {"role": role}}, bridge)
    assert (out.get("error") == guards.HOST_ADAPTER_CODE) is refused, out
    assert (bridge.calls == []) is refused


def test_r4_other_nodes_and_personal_spaces_are_untouched():
    other = {**NODE, "id": "concept:agent-maker"}
    assert guards.host_adapter_refusal([other], TEAM, "editor") is None
    assert guards.host_adapter_refusal([NODE], "user:u-1", None) is None
    assert guards.host_adapter_writes([NODE, other, "x"]) == [HOST]


class TeamHub(Hub):
    role = "editor"

    def __init__(self, data_dir):
        super().__init__(data_dir)
        self.app.verify_key = lambda key, space=None: (
            {"owner": TEAM, "member": "user:u-1", "role": self.role, "scope": "full", "plan": "pro"}
            if key == KEY else None)


@pytest.fixture
def hub(tmp_path):
    h = TeamHub(tmp_path / "data")
    try:
        yield h
    finally:
        h.close()


def test_r4_mcp_and_rest_refuse_an_editor(hub):
    status, reply = hub.post(f"/t/{UUID}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": "vinc_ingest", "arguments": {"nodes": [NODE]}}})
    out = json.loads(reply["result"]["content"][0]["text"])
    assert out["executed"] is False and out["error"] == guards.HOST_ADAPTER_CODE, out
    status, body = hub.post(f"/v1/fragments?space={UUID}", {"nodes": [NODE]})
    assert status == 403 and body["error"]["code"] == guards.HOST_ADAPTER_CODE, body


def test_r4_web_proxy_refuses_an_editor(hub):
    with pytest.raises(PermissionError):
        hub.proxy("ingest-fragment", {"nodes": [NODE], "edges": []}, typ="proxy-team",
                  graph_owner=TEAM, role="editor")


def test_r4_an_admin_writes_the_space_layer(hub):
    hub.role = "admin"
    status, reply = hub.post(f"/t/{UUID}/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                "params": {"name": "vinc_ingest", "arguments": {"nodes": [NODE]}}})
    out = json.loads(reply["result"]["content"][0]["text"])
    assert out.get("error") != guards.HOST_ADAPTER_CODE, out
    got = hub.bridge.request("GET", "/roles/hosts", params={"owner": TEAM, "host": "claude-code"})
    assert got["hosts"][0]["space"] == {"id": NODE["id"], "applied": True}, got


def _graph_payload(ns="hostx"):
    return {"action": "apply", "namespace": ns,
            "source": {"fmt": "json_nodelink", "namespace": ns, "nodes": [
                {"source_id": "n1", "source_type": "Thing", "title": "Host", "labels": ["Thing"], "tags": [],
                 "props": {"extra_deny": ["WebFetch"]}, "topic": "agent", "date": "2026-11-29", "origin": "g.json"}],
                "edges": []},
            "mapping": {"version": 1, "namespace": ns,
                        "types": {"Thing": {"target": "concept", "props": ["extra_deny"]}}, "relations": {}},
            "id_map": {"n1": NODE["id"]}}


def _space_layer(hub):
    got = hub.bridge.request("GET", "/roles/hosts", params={"owner": TEAM, "host": "claude-code"})
    return got["hosts"][0]["space"]


def test_p1_web_proxy_import_graph_refuses_an_editor(hub):
    with pytest.raises(PermissionError):
        hub.proxy("import-graph", _graph_payload(), typ="proxy-team", graph_owner=TEAM, role="editor")
    assert _space_layer(hub) is None


def test_p1_the_sidecar_refuses_a_team_host_write_that_no_admin_vouched_for(hub):
    out = hub.bridge.request("POST", "/ingest/fragment", body={"owner": TEAM, "nodes": [NODE]})
    assert any("only the owner of this space" in w for w in out.get("warnings") or []), out
    assert _space_layer(hub) is None


def test_p1_repro_import_graph_cannot_name_the_override_node(hub, monkeypatch):
    from api import role_contract
    monkeypatch.setattr(role_contract, "host_owner_refusal", lambda node, owner: None)
    out = hub.bridge.request("POST", "/import/graph", body={**_graph_payload(), "owner": TEAM})
    assert out["executed"] and out["id_map"]["n1"] != NODE["id"], out
    assert _space_layer(hub) is None
    out = hub.bridge.request("POST", "/import/graph", body={
        **_graph_payload("agent-host-claude-code"), "owner": TEAM})
    assert out["id_map"]["n1"].startswith(NODE["id"] + "."), out
    assert any("no built-in adapter" in w for w in out.get("warnings") or []), out
    assert _space_layer(hub) is None


def test_p1_an_admin_proxy_ingest_writes(hub):
    out = hub.proxy("ingest-fragment", {"nodes": [NODE], "edges": []}, typ="proxy-team",
                    graph_owner=TEAM, role="admin")
    assert out.get("executed") is not False, out
    assert _space_layer(hub) == {"id": NODE["id"], "applied": True}


def test_p1_a_client_cannot_forge_the_admin_flag(hub):
    assert guards.strip_client_authority({"_host_admin": True}) == {}
