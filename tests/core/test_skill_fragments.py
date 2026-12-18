import copy
import re
from pathlib import Path

from vinc_mcp import host_adapters, role_contract, roles

ROOT = Path(__file__).resolve().parents[2]
OWNER = "user:u1"


def _got(props):
    base = {"mission": "Do the work.", "tier": "execute", "rung": "strong"}
    return {"executed": True, "found": True, "relations": [], "peers": [],
            "node": {"id": "concept:agent-x", "title": "X", "domain": "agent", "rev": 1, "tags": [],
                     "props": {**base, **props}}}


def test_r1_the_skill_adapter_carries_both_fragments():
    frags = host_adapters.builtin("skill")["fragments"]
    assert [f["title"] for f in frags] == ["OpenClaw", "Hermes"]
    assert frags[0]["file"] == "~/.openclaw/openclaw.json"
    assert frags[0]["deny"] == {"form": "json", "path": ["tools", "deny"]}
    assert frags[1]["file"] == "~/.hermes/config.yaml"
    assert frags[1]["deny"] == {"form": "yaml_per_server", "root": "mcp_servers", "path": ["tools", "exclude"]}
    assert role_contract.host_adapter_problems(host_adapters.builtin("skill")) == []


def test_r1_the_enforcement_renderer_has_no_openclaw_or_hermes_literal():
    text = (ROOT / "vinc_mcp/roles_render.py").read_text(encoding="utf-8")
    start = text.index("def _nest(")
    end = text.index("def _mcp_url(")
    assert not re.search(r"openclaw|hermes|tools\.deny|tools\.exclude|mcp_servers", text[start:end], re.I)


def test_r1_the_renderer_follows_the_adapter_fragments():
    adapter = roles.adapter_for("skill")
    adapter["fragments"] = [{"title": "Other", "file": "~/.other/cfg.json", "note": "Put it in `{file}`.",
                             "deny": {"form": "json", "path": ["a", "b"]}}]
    props = {"capabilities": {"deny": ["shell.exec", "github.pr.merge"]}}
    text = roles.render_role_export(_got(props), "skill", owner=OWNER, adapter=adapter)["content"]
    assert "### Other" in text and "Put it in `~/.other/cfg.json`." in text and '"a": {' in text
    assert "OpenClaw" not in text and "Hermes" not in text


def test_r1_bad_fragments_are_refused_and_other_adapters_need_none():
    base = host_adapters.builtin("skill")
    for bad, says in ((None, "fragments must be a list"),
                      ([{"title": "X", "file": "f", "note": "n", "deny": {"form": "toml", "path": ["a"]}}], "deny.form"),
                      ([{"title": "X", "file": "f", "note": "n", "deny": {"form": "json", "path": []}}], "deny.path"),
                      ([{"title": "X", "file": "f", "note": "n", "deny": {"form": "yaml_per_server", "path": ["a"]}}],
                       "deny.root"),
                      ([{"title": "X", "file": "f", "note": "n", "deny": {"form": "json", "path": ["a"], "root": "r"}}],
                       "deny carries keys"),
                      ([{"title": "X", "file": "f", "deny": {"form": "json", "path": ["a"]}, "extra": 1}], "keys no reader")):
        adapter = copy.deepcopy(base)
        adapter["fragments"] = bad
        assert any(says in p for p in role_contract.host_adapter_problems(adapter)), (bad, says)
    for host in host_adapters.ids():
        if host != "skill":
            assert "fragments" not in host_adapters.builtin(host)
            assert "fragments" not in host_adapters.resolve(host)


def test_r3_the_client_copy_of_the_contract_matches():
    assert ((ROOT / "vinc_mcp/role_contract.py").read_bytes()
            == (ROOT / "integrations/client/python/src/vinc_client/role_contract.py").read_bytes())
