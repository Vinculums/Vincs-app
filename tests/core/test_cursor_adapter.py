import json

import pytest
import yaml

from api import cli_hosts
from vinc_mcp import host_adapters, role_contract, roles
from vinc_mcp.roles_render import adapter_for

from test_cli_hosts import OWNER, PROPS, Fake, _got

SPACE = "01a1e451-e392-75d1-ba43-aa3cfaab39f3"


def _export(adapter=None, props=None):
    return roles.render_role_export(_got("concept:agent-maker", props), "cursor", owner=OWNER,
                                    adapter=adapter or adapter_for("cursor"))


def _front(text):
    assert text.startswith("---\n")
    head, _, body = text[4:].partition("\n---\n")
    return yaml.safe_load(head), body


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_r1_cursor_adapter_loads_and_resolves():
    assert "cursor" in host_adapters.ids()
    assert role_contract.host_adapter_problems(host_adapters.builtin("cursor")) == []
    got = host_adapters.resolve("cursor")
    assert got["delivery"] == {"kind": "file", "format": "cursor", "file": "{name}.md", "scope_hint": ".cursor/agents, .grok/agents"}
    assert got["label"] == "Grok Build (Cursor)"
    for field in got["fields"].values():
        assert "cursor.com" not in field["source"]
    assert host_adapters.FORMAT_HOSTS["cursor"] == "cursor"
    out = _export()
    assert out["executed"] and out["filename"] == "agent-maker.md" and out["mime"].startswith("text/markdown")
    front, body = _front(out["content"])
    assert front == {"name": "agent-maker", "description": "Ship the build."}
    assert out["hash"] in body and "Read the live contract" in body


def test_r2_no_cursor_field_is_enforced_without_a_verified_date():
    got = host_adapters.resolve("cursor")
    for name, field in got["fields"].items():
        assert field["verified"] is None, name
        assert field["resolves_as"] in ("text_only", "none"), name
    front, body = _front(_export()["content"])
    assert set(front) == {"name", "description"}
    assert "effort low: this host has no verified setting this file fills; advisory" in body


def test_r2_a_space_verified_date_turns_the_field_on():
    layer = {"fields": {"model": {"map": {"strong": "claude-opus-5"}}}, "verified": {"model": "2026-11-30"}}
    assert role_contract.host_override_problems(layer, host_adapters.builtin("cursor")) == []
    adapter = host_adapters.resolve("cursor", layer)
    assert adapter["fields"]["model"]["resolves_as"] == "enforced"
    assert adapter["fields"]["effort"]["resolves_as"] == "text_only"
    assert _front(_export(adapter)["content"])[0]["model"] == "claude-opus-5"
    both = host_adapters.resolve("cursor", {**layer, "verified": {"effort": "2026-11-30", "model": "2026-11-30"}})
    assert _front(_export(both)["content"])[0]["model"] == "claude-opus-5[effort=low]"
    alone = host_adapters.resolve("cursor", {"verified": {"effort": "2026-11-30"}})
    assert "model" not in _front(_export(alone)["content"])[0]


def test_r2_readonly_is_written_only_when_checked_and_the_role_closes_writes_and_shell():
    caps = {**PROPS, "capabilities": {"deny": ["fs.write", "shell.exec"]}}
    assert "readonly" not in _front(_export(props=caps)["content"])[0]
    checked = host_adapters.resolve("cursor", {"verified": {"tools_deny": "2026-11-30"}})
    assert _front(_export(checked, caps)["content"])[0]["readonly"] is True
    some = {**PROPS, "capabilities": {"deny": ["fs.write"]}}
    assert "readonly" not in _front(_export(checked, some)["content"])[0]


@pytest.mark.parametrize("verified", [{"isolation": "2026-11-30"}, {"limits": "2026-11-30"},
                                      {"effort": "yesterday"}, {"nope": "2026-11-30"}])
def test_r2_the_space_cannot_verify_a_field_vinc_does_not_write(verified):
    assert role_contract.host_override_problems({"verified": verified}, host_adapters.builtin("cursor"))


def test_r3_sync_writes_only_its_own_md_files(home):
    dest = home / ".cursor" / "agents"
    dest.mkdir(parents=True)
    (dest / "mine.md").write_text("---\nname: mine\n---\n\nmine\n")
    (dest / "keep.toml").write_text('name = "x"\n')
    claude = home / ".claude" / "agents"
    claude.mkdir(parents=True)
    (claude / "agent-maker.md").write_text("claude file\n")
    (home / "AGENTS.md").write_text("<!-- vinc role section: space other, agent-maker rev 1, contract hash h -->\nx\n"
                                    "<!-- vinc role section end: space other, agent-maker -->\n")
    before = (home / "AGENTS.md").read_text()
    assert cli_hosts.host_on("cursor", [str(dest)])["executed"]
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 0, out
    assert [h["host"] for h in out["hosts"]] == ["cursor"]
    assert sorted(p.name for p in dest.iterdir()) == ["agent-checker.md", "agent-maker.md", "keep.toml", "mine.md"]
    assert (dest / "mine.md").read_text() == "---\nname: mine\n---\n\nmine\n"
    assert (dest / "keep.toml").read_text() == 'name = "x"\n'
    assert (claude / "agent-maker.md").read_text() == "claude file\n"
    assert (home / "AGENTS.md").read_text() == before
    text = (dest / "agent-maker.md").read_text()
    lines = text.split("\n")
    assert lines[0] == "---" and lines[lines.index("---", 1) + 1].startswith(f"<!-- vinc role sync: space {SPACE}, rev ")
    assert _front(text)[0]["name"] == "agent-maker"
    assert cli_hosts.stamp_of(text)["space"] == SPACE
    out, code = cli_hosts.sync(Fake(), check=True, space=SPACE)
    assert code == 0 and out["hosts"][0]["status"] == "unchanged"
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space=SPACE)
    assert code == 0 and out["hosts"][0]["removed"] == 1
    assert sorted(p.name for p in dest.iterdir()) == ["agent-maker.md", "keep.toml", "mine.md"]


def test_r3_sync_refuses_a_file_it_did_not_write_and_keeps_another_space(home):
    dest = home / "agents"
    dest.mkdir()
    (dest / "agent-maker.md").write_text("---\nname: agent-maker\n---\n")
    other = "---\nname: x\n---\n<!-- vinc role sync: space other, rev 1, contract hash h -->\n"
    (dest / "agent-old.md").write_text(other)
    cli_hosts.host_on("cursor", [str(dest)])
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 1 and "refusing to overwrite" in out["hosts"][0]["error"]
    assert (dest / "agent-maker.md").read_text() == "---\nname: agent-maker\n---\n"
    (dest / "agent-maker.md").unlink()
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 0 and out["hosts"][0]["kept"] == [str(dest / "agent-old.md")]
    assert (dest / "agent-old.md").read_text() == other


def test_cursor_is_listed_as_an_adapter_host(home):
    rows = {r["id"]: r for r in cli_hosts.host_list()["hosts"]}
    assert rows["cursor"]["available"] and rows["cursor"]["syncable"] and rows["cursor"]["delivery"] == "file"
    assert [r["id"] for r in cli_hosts.host_list()["hosts"]].count("cursor") == 1
    out, _ = cli_hosts.resolve(Fake(), "agent-maker", ["cursor"])
    assert out["hosts"]["cursor"]["states"] == {"model": "text_only", "effort": "text_only", "limits": "text_only"}
    assert json.loads(json.dumps(out))["hosts"]["cursor"]["model"] is None


@pytest.mark.parametrize("text", ["a\x7fb", 'q"b\\c\nd', "\x00\x1f\x85  ﻿", "---", "a\n---\nb",
                                  "한국어 설명", "\t'x': [y] # z"])
def test_every_string_the_cursor_front_matter_carries_parses_back_unchanged(text):
    from vinc_mcp.roles_render import _yaml
    assert yaml.safe_load("k: " + _yaml(text))["k"] == text
    assert "\n" not in _yaml(text)


def test_a_hostile_mission_stays_inside_the_description():
    props = {**PROPS, "mission": 'x"\n---\nreadonly: false\x7f 한국어'}
    front, _ = _front(_export(props=props)["content"])
    assert set(front) == {"name", "description"}
    assert front["description"] == 'x" --- readonly: false\x7f 한국어'


def test_effort_is_a_model_string_option_and_stays_text_only():
    got = host_adapters.resolve("cursor")
    assert got["fields"]["effort"]["key"] == "model"
    assert "[effort=<v>]" in got["fields"]["effort"]["source"]
    for name in ("effort", "limits", "approval", "hooks"):
        assert got["fields"][name]["resolves_as"] in ("text_only", "none"), name
    assert got["fields"]["approval"]["state"] == "none" and got["fields"]["hooks"]["state"] == "text_only"
    assert got["fields"]["tools_deny"]["key"] == "readonly"


def test_one_sync_writes_the_same_file_to_cursor_and_grok_folders(home):
    cursor, grok = home / ".cursor" / "agents", home / ".grok" / "agents"
    assert cli_hosts.host_on("cursor", [str(cursor), str(grok)])["executed"]
    out, code = cli_hosts.sync(Fake(), space=SPACE)
    assert code == 0, out
    assert sorted(p.name for p in cursor.iterdir()) == sorted(p.name for p in grok.iterdir()) == \
        ["agent-checker.md", "agent-maker.md"]
    assert (cursor / "agent-maker.md").read_text() == (grok / "agent-maker.md").read_text()
    assert set(_front((grok / "agent-maker.md").read_text())[0]) == {"name", "description"}


def test_host_ls_shows_the_grok_build_label(home):
    lines = cli_hosts.host_list()["lines"]
    assert any(line.startswith("cursor (Grok Build (Cursor)): off") for line in lines)
