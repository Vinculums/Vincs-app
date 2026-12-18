import json
import tomllib

import pytest

from api import cli_hosts
from vinc_mcp import host_adapters, role_contract, roles
from vinc_mcp.roles_render import adapter_for

from test_cli_hosts import OWNER, PROPS, Fake, _got

SPACE = "01a1e451-e392-75d1-ba43-aa3cfaab39f3"


def _export(adapter=None, props=None):
    return roles.render_role_export(_got("concept:agent-maker", props), "codex", owner=OWNER,
                                    adapter=adapter or adapter_for("codex"))


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_r1_codex_adapter_loads_and_resolves():
    assert "codex" in host_adapters.ids()
    assert role_contract.host_adapter_problems(host_adapters.builtin("codex")) == []
    got = host_adapters.resolve("codex")
    assert got["delivery"] == {"kind": "file", "format": "codex", "file": "{name}.toml", "scope_hint": ".codex/agents"}
    assert host_adapters.FORMAT_HOSTS["codex"] == "codex"
    out = _export()
    assert out["executed"] and out["filename"] == "agent-maker.toml"
    doc = tomllib.loads(out["content"])
    assert doc["name"] == "agent-maker" and doc["description"] == "Ship the build."
    assert out["hash"] in doc["developer_instructions"] and "Read the live contract" in doc["developer_instructions"]


def test_r2_no_codex_field_is_enforced_without_a_verified_date():
    got = host_adapters.resolve("codex")
    for name, field in got["fields"].items():
        assert field["verified"] is None, name
        assert field["resolves_as"] in ("text_only", "none"), name
    doc = tomllib.loads(_export()["content"])
    assert set(doc) == {"name", "description", "developer_instructions"}
    assert "effort low: this host has no verified setting this file fills; advisory" in doc["developer_instructions"]


def test_r2_an_enforced_state_without_a_date_still_renders_as_text_only():
    assert role_contract.host_resolves_as({"state": "enforced", "verified": None}) == "text_only"
    assert role_contract.host_resolves_as({"state": "global_only", "verified": None}) == "text_only"
    assert role_contract.host_resolves_as({"state": "enforced", "verified": "2026-11-29"}) == "enforced"


def test_r2_a_space_verified_date_turns_the_field_on():
    layer = {"fields": {"model": {"map": {"strong": "gpt-x"}}}, "verified": {"effort": "2026-11-30"}}
    assert role_contract.host_override_problems(layer, host_adapters.builtin("codex")) == []
    adapter = host_adapters.resolve("codex", layer)
    assert adapter["fields"]["effort"]["resolves_as"] == "enforced"
    assert adapter["fields"]["effort"]["space_verified"] == "2026-11-30"
    assert adapter["fields"]["model"]["resolves_as"] == "text_only"
    doc = tomllib.loads(_export(adapter)["content"])
    assert doc["model_reasoning_effort"] == "low" and "model" not in doc
    both = host_adapters.resolve("codex", {**layer, "verified": {"effort": "2026-11-30", "model": "2026-11-30"}})
    assert tomllib.loads(_export(both)["content"])["model"] == "gpt-x"


@pytest.mark.parametrize("verified", [{"isolation": "2026-11-30"}, {"limits": "2026-11-30"},
                                      {"effort": "yesterday"}, {"nope": "2026-11-30"}, ["effort"]])
def test_r2_the_space_cannot_verify_a_field_vinc_does_not_write(verified):
    assert role_contract.host_override_problems({"verified": verified}, host_adapters.builtin("codex"))


def test_r2_the_client_copy_of_the_contract_is_the_same_bytes():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    assert ((root / "vinc_mcp/role_contract.py").read_bytes()
            == (root / "integrations/client/python/src/vinc_client/role_contract.py").read_bytes())


def test_r3_sync_writes_only_its_own_toml_files(home):
    dest = home / ".codex" / "agents"
    dest.mkdir(parents=True)
    (dest / "mine.toml").write_text('name = "mine"\n')
    (dest / "notes.md").write_text("# not ours\n")
    (home / "AGENTS.md").write_text("<!-- vinc role section: space other, agent-maker rev 1, contract hash h -->\nx\n"
                                    "<!-- vinc role section end: space other, agent-maker -->\n")
    assert cli_hosts.host_on("codex", [str(dest)])["executed"]
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 0, out
    assert sorted(p.name for p in dest.iterdir()) == ["agent-checker.toml", "agent-maker.toml", "mine.toml", "notes.md"]
    assert (dest / "mine.toml").read_text() == 'name = "mine"\n'
    assert (dest / "notes.md").read_text() == "# not ours\n"
    text = (dest / "agent-maker.toml").read_text()
    assert text.startswith(f"# <!-- vinc role sync: space {SPACE}, rev ")
    assert tomllib.loads(text)["name"] == "agent-maker"
    assert cli_hosts.stamp_of(text)["space"] == SPACE
    out, code = cli_hosts.sync(Fake(), check=True, space=SPACE)
    assert code == 0 and out["hosts"][0]["status"] == "unchanged"
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space=SPACE)
    assert code == 0 and out["hosts"][0]["removed"] == 1
    assert sorted(p.name for p in dest.iterdir()) == ["agent-maker.toml", "mine.toml", "notes.md"]


def test_r3_sync_refuses_a_toml_it_did_not_write_and_keeps_another_space(home):
    dest = home / "agents"
    dest.mkdir()
    (dest / "agent-maker.toml").write_text('name = "agent-maker"\n')
    other = "# <!-- vinc role sync: space other, rev 1, contract hash h -->\nname = \"x\"\n"
    (dest / "agent-old.toml").write_text(other)
    cli_hosts.host_on("codex", [str(dest)])
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 1 and "refusing to overwrite" in out["hosts"][0]["error"]
    assert (dest / "agent-maker.toml").read_text() == 'name = "agent-maker"\n'
    (dest / "agent-maker.toml").unlink()
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 0 and out["hosts"][0]["kept"] == [str(dest / "agent-old.toml")]
    assert (dest / "agent-old.toml").read_text() == other


def test_codex_is_listed_as_an_adapter_host(home):
    rows = {r["id"]: r for r in cli_hosts.host_list()["hosts"]}
    assert rows["codex"]["available"] and rows["codex"]["syncable"] and rows["codex"]["delivery"] == "file"
    assert [r["id"] for r in cli_hosts.host_list()["hosts"]].count("codex") == 1
    out, _ = cli_hosts.resolve(Fake(), "agent-maker", ["codex"])
    assert out["hosts"]["codex"]["states"] == {"model": "text_only", "effort": "text_only", "limits": "text_only"}
    assert json.loads(json.dumps(out))["hosts"]["codex"]["model"] is None


@pytest.mark.parametrize("text", ["a\x7fb", 'q"b\\c\nd', "\x00\x1f\u2028", '"""', "한국어"])
def test_every_string_the_codex_file_carries_parses_back_unchanged(text):
    from vinc_mcp.roles_render import _toml
    assert tomllib.loads("k = " + _toml(text))["k"] == text
