from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from api import cli, cli_hosts, fragment, packfile
from api.auth import SessionAuth
from api.cli import _write_role_export
from api.cli_parser import build_parser
from api.cli_tools import tool_request
from api.server import VincApp
from store.backend import open_store
from store.config import load_config
from test_decision_type import _fresh_store, _restore
from test_role_export import OWNER, TEAM, got, with_caps, with_procedure
from vinc_mcp import host_adapters, role_contract, roles, roles_grokbot, roles_render, tools
from vinc_mcp.bridge import DEFAULT_OWNER

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "role_exports"
PACK = ROOT / "starter-packs" / "agents" / "default-agents.json"


def _ws_roles():
    return json.loads((FIX / "workspace-roles.json").read_text(encoding="utf-8"))


def test_format_and_adapter_are_registered():
    assert "agents-md-router" in roles_render.ROLE_EXPORT_FORMATS
    assert host_adapters.FORMAT_HOSTS["agents-md-router"] == "agents-md-router"
    adapter = host_adapters.builtin("agents-md-router")
    assert adapter is not None
    assert role_contract.host_adapter_problems(adapter) == []
    assert adapter["delivery"] == {"kind": "read", "format": "agents-md-router", "file": "AGENTS.md"}


def test_router_renders_all_three_tiers_under_2kb_with_space_pin_and_record_block():
    ws = _ws_roles()
    roster = [
        {"id": ws[k]["node"]["id"], "title": ws[k]["node"]["title"],
         "tier": ws[k]["node"]["props"]["tier"], "mission": ws[k]["node"]["props"]["mission"]}
        for k in ("agent-maker", "agent-checker", "agent-curator")
    ]
    out = roles.render_role_export(ws["agent-maker"], "agents-md-router", owner=f"team:{TEAM}", roster=roster)
    assert out["executed"] is True
    assert out["kind"] == "role_export"
    assert out["format"] == "agents-md-router"
    assert out["filename"] == "AGENTS.md"
    assert out["mime"] == "text/markdown; charset=utf-8"
    assert out["encoding"] == "utf8"
    text = out["content"]
    raw = text.encode("utf-8")
    assert len(raw) < 2048

    assert "CLAUDE.md" in text and "@AGENTS.md" in text
    assert f'space="{TEAM}"' in text
    assert "vinc_decide_paths" in text and "vinc_brief" in text
    assert "| `agent-maker` |" in text
    assert "| `agent-checker` |" in text
    assert "| `agent-curator` |" in text
    assert "```record\n" in text
    assert "NOT `` ```json ``" in text

    assert f'vinc_role(role="agent-maker", expected_hash="{out["hash"]}", space="{TEAM}")' in text
    assert "SKILL.md" in text and ".claude/agents" in text
    assert "vinc_procedure" in text and "3,000-byte" in text

    assert "read-only" in text and "write" in text
    assert "PreToolUse" in text and "vinc role sync" in text
    assert "vinc_role_check" in text and "decisis check" in text

    again = roles.render_role_export(ws["agent-maker"], "agents-md-router", owner=f"team:{TEAM}", roster=roster)
    assert again["content"] == text and again["content_hash"] == out["content_hash"]


def test_personal_space_uses_placeholder_and_stays_under_2kb():
    out = roles.render_role_export(got(), "agents-md-router", owner=OWNER)
    text = out["content"]
    assert len(text.encode("utf-8")) < 2048
    assert 'space="<SPACE_UUID>"' in text
    assert f'expected_hash="{out["hash"]}"' in text
    assert "| `agent-release` |" in text
    assert "| `agent-qa` |" in text


def test_community_space_pins_community_id():
    space = "community:0191f0aa-7777-7abc-8def-0123456789ab"
    out = roles.render_role_export(got(), "agents-md-router", owner=space)
    text = out["content"]
    assert len(text.encode("utf-8")) < 2048
    assert f'space="{space}"' in text


def test_large_multibyte_roster_caps_strictly_below_2048_bytes():
    roster = [
        {"id": f"concept:agent-role-{i:02d}", "title": f"역할 {i}", "tier": "execute",
         "mission": "긴 한국어 설명과 파이프 | 그리고 백틱 ` 문자가 섞인 미션 텍스트 " * 2}
        for i in range(40)
    ]
    out = roles.render_role_export(got(), "agents-md-router", owner=f"team:{TEAM}", roster=roster)
    text = out["content"]
    assert len(text.encode("utf-8")) < 2048
    assert "more via `vinc_role`" in text
    assert "```record\n" in text and "vinc_role_check" in text and "decisis check" in text


def test_team_export_renders_multi_role_router_without_leaking_secrets():
    ws = _ws_roles()
    secret = "sk-live-0123456789abcdef"
    gots = []
    for k in ("agent-maker", "agent-checker", "agent-curator"):
        item = copy.deepcopy(ws[k])
        item["node"]["body"] = "PRIVATE BODY " + secret
        item["node"]["props"]["source"] = "secret source " + secret
        item["rendered"] = "PRIVATE RENDERED " + secret
        gots.append(item)
    out = roles.render_team_export(gots, owner=f"team:{TEAM}", format="agents-md-router")
    assert out["executed"] is True and out["format"] == "agents-md-router"
    assert out["filename"] == "AGENTS.md"
    assert out["ids"] == ["concept:agent-maker", "concept:agent-checker", "concept:agent-curator"]
    text = out["content"]
    assert len(text.encode("utf-8")) < 2048
    assert secret not in text and "PRIVATE BODY" not in text and "PRIVATE RENDERED" not in text
    for slug in ("agent-maker", "agent-checker", "agent-curator"):
        assert f"| `{slug}` |" in text


def test_cli_mcp_and_rest_routes_support_agents_md_router(tmp_path):
    ap = build_parser()
    parsed = ap.parse_args(["role", "export", "agent-maker", "--format", "agents-md-router"])
    assert tool_request(parsed) == ("vinc_role_export", {"role": "agent-maker", "format": "agents-md-router"}, None)
    by_host = ap.parse_args(["role", "export", "agent-maker", "--host", "agents-md-router"])
    assert tool_request(by_host) == ("vinc_role_export", {"role": "agent-maker", "format": "agents-md-router"}, None)
    team_args = ap.parse_args(["role", "export", "--roles", "agent-maker,agent-checker", "--format", "agents-md-router"])
    assert tool_request(team_args) == (
        "vinc_role_export", {"role": "agent-maker,agent-checker", "format": "agents-md-router"}, None
    )

    spec = next(t for t in tools.TOOLS if t["name"] == "vinc_role_export")
    assert "agents-md-router" in spec["inputSchema"]["properties"]["format"]["enum"]

    class Bridge:
        owner = f"team:{TEAM}"

        def __init__(self):
            self.calls = []

        def request(self, method, path, params=None, **_kwargs):
            self.calls.append((method, path, params))
            if params.get("roles"):
                return roles.render_team_export([got(), with_procedure()], owner=params["owner"],
                                                format=params["format"])
            return roles.render_role_export(got(), params["format"], owner=params["owner"],
                                            pack_encoder=packfile.to_bytes)

    bridge = Bridge()
    res = tools.call("vinc_role_export", {"role": "agent-release", "format": "agents-md-router"}, bridge)
    assert res["filename"] == "AGENTS.md" and len(res["content"].encode("utf-8")) < 2048
    assert bridge.calls[-1] == ("GET", "/roles/export", {
        "owner": f"team:{TEAM}", "format": "agents-md-router", "role": "agent-release"
    })
    team_res = tools.call(
        "vinc_role_export", {"role": "agent-maker,agent-checker", "format": "agents-md-router"}, bridge
    )
    assert team_res["filename"] == "AGENTS.md" and len(team_res["content"].encode("utf-8")) < 2048
    assert bridge.calls[-1] == ("GET", "/roles/export", {
        "owner": f"team:{TEAM}", "format": "agents-md-router", "roles": "agent-maker,agent-checker"
    })

    written = _write_role_export(res, str(tmp_path))
    assert written["executed"] is True and (tmp_path / "AGENTS.md").read_text(encoding="utf-8") == res["content"]

    sys.path.insert(0, str(ROOT / "tests" / "mcp"))
    from test_rest_v1 import Server
    srv = Server(scope="read")
    srv.bridge.request = bridge.request
    try:
        status, _headers, body = srv.request("GET", "/v1/roles/agent-release/export?format=agents-md-router")
        assert status == 200 and body["filename"] == "AGENTS.md"
        assert len(body["content"].encode("utf-8")) < 2048
        assert "```record\n" in body["content"]
    finally:
        srv.close()


@pytest.mark.parametrize("ns", ("off", "on"))
def test_sidecar_read_role_export_includes_full_space_roster(monkeypatch, ns):
    monkeypatch.setenv("VINC_PK_NAMESPACED", ns)
    st, previous = _fresh_store()
    doc = json.loads(PACK.read_text(encoding="utf-8"))
    owner = f"team:{TEAM}"
    fragment.merge_fragment({"owner": owner, **doc["fragment"]}, store=st)
    app = VincApp(load_config(), store=st, auth=SessionAuth("t"))
    try:
        code, body = app.read_role_export({"owner": owner, "role": "agent-maker", "format": "agents-md-router"})
        assert code == 200 and body["executed"] is True and body["filename"] == "AGENTS.md"
        text = body["content"]
        assert len(text.encode("utf-8")) < 2048
        for slug in ("agent-maker", "agent-checker", "agent-curator"):
            assert f"| `{slug}` |" in text
        tcode, tbody = app.read_role_export({
            "owner": owner, "roles": "agent-maker,agent-checker", "format": "agents-md-router"
        })
        assert tcode == 200 and tbody["executed"] is True and len(tbody["content"].encode("utf-8")) < 2048
        mcode, mbody = app.read_role_export({"owner": owner, "role": "agent-missing", "format": "agents-md-router"})
        assert mcode == 200 and mbody["found"] is False
    finally:
        app.close()
        st.close()
        _restore(previous)


def test_cli_hosts_treats_router_as_read_only_export(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    rows = {r["id"]: r for r in cli_hosts.host_list()["hosts"]}
    assert "agents-md-router" in rows and rows["agents-md-router"]["syncable"] is False
    refused = cli_hosts.host_on("agents-md-router", [str(tmp_path)])
    assert refused["executed"] is False and "use vinc role export" in refused["error"]["message"]


def test_cli_main_exports_and_writes_agents_md_router(tmp_path, monkeypatch):
    data_dir = tmp_path / "db"
    out_dir = tmp_path / "out"
    monkeypatch.setenv("MEMORY_DATA_DIR", str(data_dir))
    monkeypatch.setenv("VINC_PK_NAMESPACED", "off")
    cfg = load_config({"data_dir": str(data_dir), "buffer_pool_mb": 64})
    st = open_store(cfg)
    assert st is not None
    st.provision(dim=cfg.embedding_dim)
    doc = json.loads(PACK.read_text(encoding="utf-8"))
    fragment.merge_fragment({"owner": DEFAULT_OWNER, **doc["fragment"]}, store=st)
    st.close()
    code = cli.main([
        "--target", "local", "--format", "json",
        "role", "export", "agent-maker", "--format", "agents-md-router", "--out", str(out_dir),
    ])
    assert code == 0
    written = (out_dir / "AGENTS.md").read_text(encoding="utf-8")
    assert len(written.encode("utf-8")) < 2048
    assert "| `agent-maker` |" in written
    assert "| `agent-checker` |" in written
    assert "| `agent-curator` |" in written
    assert "```record\n" in written
    assert "expected_hash=" in written


def test_all_ten_existing_formats_stay_intact(monkeypatch):
    monkeypatch.setattr(roles_grokbot, "today", lambda: "2026-12-06")
    existing = ("skill", "claude", "gpt", "agents-md", "vincpack", "mcp", "codex", "cursor", "antigravity", "grokbot")
    assert set(existing) == set(roles.ROLE_EXPORT_FORMATS) - {"agents-md-router"}
    for fmt in existing:
        out = roles.render_role_export(with_caps(), fmt, owner=OWNER, pack_encoder=packfile.to_bytes)
        assert out["executed"] is True and out["format"] == fmt
    ws = _ws_roles()
    for name in ("agent-maker", "agent-checker", "agent-curator", "agent-reader"):
        for fmt in existing:
            res = roles.render_role_export(ws[name], fmt, owner=OWNER, pack_encoder=packfile.to_bytes)
            assert res["executed"] is True and res["format"] == fmt
        router = roles.render_role_export(ws[name], "agents-md-router", owner=OWNER)
        assert router["executed"] is True and len(router["content"].encode("utf-8")) < 2048
    main_snap = json.loads((FIX / "workspace-roles.main.json").read_text(encoding="utf-8"))
    assert set(main_snap) == {
        f"{name}.{fmt}"
        for name in ("agent-maker", "agent-checker", "agent-reader", "agent-curator")
        for fmt in ("claude", "agents-md")
    }
