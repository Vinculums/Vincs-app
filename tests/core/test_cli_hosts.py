import json

import pytest

from api import cli_hosts
from api.cli_parser import build_parser
from vinc_mcp import roles
from vinc_mcp.roles_render import adapter_for

OWNER = "user:u1"
PROPS = {"mission": "Ship the build.", "tier": "deliver", "rung": "strong", "effort": "low",
         "budget": {"model_calls": 40}, "never": ["merge"],
         "gates": [{"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"}]}


def _got(rid, props=None):
    return {"executed": True, "found": True,
            "node": {"id": rid, "title": rid.split("-")[-1].title(), "domain": "vinc/agent/roles", "rev": 3,
                     "tags": ["agent"], "props": props or PROPS},
            "relations": [], "peers": []}


class Fake:
    def __init__(self, ids=("concept:agent-maker", "concept:agent-checker"), fail=()):
        self.ids, self.fail, self.calls = list(ids), set(fail), []

    def __call__(self, name, data):
        self.calls.append((name, data))
        if name == "vinc_role" and "role" not in data:
            return {"executed": True, "roles": [{"id": i} for i in self.ids], "next_offset": None}
        if name == "vinc_role":
            return {"kind": "role", "executed": True, "found": True, "id": data["role"],
                    "props": self.props(data["role"])}
        if name == "vinc_role_export":
            if data["format"] in self.fail:
                return {"executed": False, "error": "boom"}
            return roles.render_role_export(_got(data["role"], self.props(data["role"])), data["format"],
                                            owner=OWNER, adapter=adapter_for(data["format"]))
        if name == "vinc_node":
            return {"executed": True, "found": False}
        raise AssertionError(name)

    def props(self, rid):
        return PROPS


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_host_on_ls_off_persist_to_the_machine_config(home):
    out = cli_hosts.host_on("claude-code", [str(home / "agents")])
    assert out["executed"] and out["dirs"] == [str(home / "agents")]
    cfg = json.loads((home / ".vinc" / "hosts.json").read_text())
    assert cfg["hosts"]["claude-code"]["dirs"] == [str(home / "agents")]
    rows = {r["id"]: r for r in cli_hosts.host_list()["hosts"]}
    assert rows["claude-code"]["enabled"] and not rows["skill"]["enabled"]
    assert "gemini-cli" not in rows and all(r["available"] for r in rows.values())
    refused = cli_hosts.host_on("gemini-cli", [str(home)])
    assert refused["executed"] is False and "unknown host" in refused["error"]["message"]
    assert cli_hosts.host_off("claude-code")["changed"] is True
    assert cli_hosts.host_list()["hosts"][0]["enabled"] is False


def test_host_on_refuses_outside_home_unless_asked(home, tmp_path_factory):
    other = tmp_path_factory.mktemp("elsewhere")
    assert cli_hosts.host_on("skill", [str(other)])["executed"] is False
    assert cli_hosts.host_on("skill", [str(other)], outside_home=True)["executed"] is True
    assert cli_hosts.host_on("gpt", [str(home)])["executed"] is False
    assert cli_hosts.host_on("claude-code", None)["executed"] is False


def test_sync_with_no_host_writes_nothing_and_says_so(home):
    fake = Fake()
    out, code = cli_hosts.sync(fake)
    assert code == 0 and out["hosts"] == [] and fake.calls == []
    assert out["lines"][-1].startswith("vinc host on ")
    assert any(line.startswith("claude-code (Claude Code): off") for line in out["lines"])


def test_sync_writes_every_enabled_host_and_reports_each(home):
    cli_hosts.host_on("claude-code", [str(home / "a"), str(home / "b")])
    cli_hosts.host_on("skill", [str(home / "s")])
    cli_hosts.host_on("agents-md", [str(home / "m")])
    out, code = cli_hosts.sync(Fake())
    assert code == 0 and len(out["lines"]) == 4
    assert [r["status"] for r in out["hosts"]] == ["written"] * 4
    assert (home / "a" / "agent-maker.md").read_text().count("<!-- vinc role source: ") == 1
    assert "vinc role sync: space personal" in (home / "s" / "agent-maker" / "SKILL.md").read_text()
    assert "vinc role section: space personal, agent-checker" in (home / "m" / "AGENTS.md").read_text()
    again, code = cli_hosts.sync(Fake())
    assert [r["status"] for r in again["hosts"]] == ["unchanged"] * 4


def test_one_failing_target_does_not_stop_the_others(home):
    cli_hosts.host_on("claude-code", [str(home / "a")])
    cli_hosts.host_on("skill", [str(home / "s")])
    out, code = cli_hosts.sync(Fake(fail={"claude"}))
    assert code == 1
    assert {r["host"]: r["status"] for r in out["hosts"]} == {"claude-code": "failed", "skill": "written"}
    assert len(out["lines"]) == 2 and (home / "s" / "agent-checker" / "SKILL.md").exists()


def test_sync_removes_only_its_own_stamped_files(home):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    cli_hosts.sync(Fake())
    (root / "mine.md").write_text("hand written\n")
    out, _ = cli_hosts.sync(Fake(ids=["concept:agent-maker"]))
    assert out["hosts"][0]["removed"] == 1
    assert not (root / "agent-checker.md").exists() and (root / "mine.md").exists()
    (root / "agent-maker.md").write_text("hand written\n")
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]))
    assert code == 1 and "no Vinc sync stamp" in out["hosts"][0]["error"]
    assert (root / "agent-maker.md").read_text() == "hand written\n"


def test_agents_md_keeps_text_outside_sections_and_refuses_to_touch_it(home):
    root = home / "m"
    root.mkdir()
    (root / "AGENTS.md").write_text("# Team rules\n\nBe kind.\n")
    cli_hosts.host_on("agents-md", [str(root)])
    cli_hosts.sync(Fake())
    text = (root / "AGENTS.md").read_text()
    assert text.startswith("# Team rules\n\nBe kind.\n")
    cli_hosts.sync(Fake(ids=["concept:agent-maker"]))
    text = (root / "AGENTS.md").read_text()
    assert "agent-checker" not in text and "Be kind." in text
    (root / "AGENTS.md").write_text(text + "\n## Checker (`agent-checker`)\n\nmine\n")
    before = (root / "AGENTS.md").read_text()
    out, code = cli_hosts.sync(Fake())
    assert code == 1 and "outside a marked section" in out["hosts"][0]["error"]
    assert (root / "AGENTS.md").read_text() == before
    (root / "AGENTS.md").write_text("<!-- vinc role section: space personal, agent-maker rev 1, contract hash x -->\nopen\n")
    out, code = cli_hosts.sync(Fake())
    assert code == 1 and "no end marker" in out["hosts"][0]["error"]


def test_check_reports_drift_per_host_and_writes_nothing(home):
    cli_hosts.host_on("claude-code", [str(home / "a")])
    cli_hosts.host_on("skill", [str(home / "s")])
    out, code = cli_hosts.sync(Fake(), check=True)
    assert code == 1 and [r["status"] for r in out["hosts"]] == ["stale", "stale"]
    assert not (home / "a").exists()
    cli_hosts.sync(Fake())
    out, code = cli_hosts.sync(Fake(), check=True)
    assert code == 0 and [r["status"] for r in out["hosts"]] == ["unchanged", "unchanged"]
    (home / "a" / "agent-maker.md").write_text((home / "a" / "agent-maker.md").read_text() + "x")
    out, code = cli_hosts.sync(Fake(), check=True)
    assert code == 1 and [r["status"] for r in out["hosts"]] == ["stale", "unchanged"]


def test_sync_never_writes_outside_the_configured_folder(home, tmp_path_factory):
    other = tmp_path_factory.mktemp("outside")
    cfg = home / ".vinc" / "hosts.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"version": 1, "hosts": {"claude-code": {"dirs": [str(other)]}}}))
    out, code = cli_hosts.sync(Fake())
    assert code == 1 and "outside your home" in out["hosts"][0]["error"] and not any(other.iterdir())


def test_resolve_prints_model_effort_and_limits_per_host(home):
    out, code = cli_hosts.resolve(Fake(), "agent-maker", ["claude-code", "no-such-host"])
    assert code == 0
    row = out["hosts"]["claude-code"]
    assert (row["model"], row["effort"], row["limits"]) == ("opus", "low", {"model_calls": 40})
    assert row["host_fields"] == {"model_calls": "maxTurns"}
    assert out["hosts"]["no-such-host"] == {"available": False}


def test_resolve_applies_the_space_agent_override():
    adapter = {**adapter_for("claude"), "agents": {"concept:agent-maker": {"model": "sonnet", "model_calls": 9}}}
    row = cli_hosts.resolved(PROPS, "concept:agent-maker", adapter, None)
    assert row["model"] == "sonnet" and row["limits"] == {"model_calls": 9}


def test_migrate_dry_run_lists_changes_and_writes_nothing(home):
    old = {**PROPS, "isolation": "worktree", "model": "opus",
           "gates": PROPS["gates"] + [{"id": "k", "check": {"type": "korean_comment_allowed"}, "on_fail": "block"}]}

    class Old(Fake):
        def props(self, rid):
            return old if rid.endswith("maker") else PROPS
    fake = Old()
    out, code = cli_hosts.migrate(fake, None, dry_run=True)
    assert code == 0 and out["written"] is False
    changes = {r["id"]: [c["field"] for c in r["changes"]] for r in out["roles"]}
    assert changes == {"concept:agent-maker": ["isolation", "gates[1]", "model"], "concept:agent-checker": []}
    assert all(name in ("vinc_role",) for name, _ in fake.calls)
    assert cli_hosts.migrate(fake, None, dry_run=False)[1] == 2


def test_parser_knows_the_new_commands():
    ap = build_parser()
    assert ap.parse_args(["host", "on", "claude-code", "--dir", "x", "--dir", "y"]).dir == ["x", "y"]
    assert ap.parse_args(["role", "sync", "--check"]).check is True
    assert ap.parse_args(["role", "resolve", "agent-maker", "--host", "claude-code"]).host == ["claude-code"]
    assert ap.parse_args(["role", "migrate", "--dry-run"]).dry_run is True


def _roles(answer):
    class Broken(Fake):
        def __call__(self, name, data):
            if name == "vinc_role" and "role" not in data:
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return super().__call__(name, data)
    return Broken()


@pytest.mark.parametrize("answer", [{"error": {"code": "timeout", "message": "upstream timeout"}},
                                    {"executed": True}, {"executed": "yes", "roles": []}, None,
                                    TimeoutError("slow")])
def test_d1_a_failed_role_read_fails_the_target_and_deletes_nothing(home, answer):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    cli_hosts.sync(Fake(), space="s1")
    before = sorted(p.name for p in root.iterdir())
    out, code = cli_hosts.sync(_roles(answer), space="s1")
    assert code == 1 and out["hosts"][0]["status"] == "failed"
    assert sorted(p.name for p in root.iterdir()) == before


def test_d1_an_empty_roster_or_a_mass_removal_is_held_without_prune(home):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    cli_hosts.sync(Fake(ids=["concept:agent-a", "concept:agent-b", "concept:agent-c"]), space="s1")
    out, code = cli_hosts.sync(Fake(ids=[]), space="s1")
    assert code == 1 and len(out["hosts"][0]["held"]) == 3 and len(list(root.iterdir())) == 3
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-a"]), space="s1")
    assert code == 1 and len(list(root.iterdir())) == 3
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-a"]), space="s1", prune=True)
    assert code == 0 and [p.name for p in root.iterdir()] == ["agent-a.md"]


def test_d1_only_stamps_of_the_same_space_are_own(home):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    cli_hosts.sync(Fake(), space="s1")
    legacy = root / "agent-old.md"
    legacy.write_text("<!-- vinc role source: rev 1, contract hash abc -->\nold\n")
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="s2")
    assert code == 1 and "from space s2" in out["hosts"][0]["error"]
    assert len(list(root.iterdir())) == 3
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="s1")
    assert code == 0 and str(legacy) in out["hosts"][0]["kept"] and legacy.exists()
    assert not (root / "agent-checker.md").exists()


def test_d2_a_quoted_stamp_is_not_a_stamp(home):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    cli_hosts.sync(Fake(), space="s1")
    quote = (root / "agent-maker.md").read_text().split("\n")
    line = next(x for x in quote if x.startswith("<!-- vinc role sync: "))
    notes = root / "notes.md"
    notes.write_text("# my notes\nexample:\n" + line + "\n")
    old = root / "old.md"
    old.write_text("<!-- vinc role source: rev 1, contract hash abc -->\n")
    cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="s1", prune=True)
    assert notes.exists() and old.exists()
    assert cli_hosts.stamp_of(line + "\nx") == {"space": "s1", "rev": "3", "hash": cli_hosts.stamp_of(line)["hash"]}
    assert cli_hosts.stamp_of("x " + line) is None


def test_d3_symlinks_inside_the_target_are_skipped_and_never_followed(home, tmp_path_factory):
    ext = tmp_path_factory.mktemp("external")
    root = home / "s"
    cli_hosts.host_on("skill", [str(root)])
    cli_hosts.sync(Fake(), space="s1")
    victim = ext / "SKILL.md"
    victim.write_text((root / "agent-maker" / "SKILL.md").read_text())
    (root / "linked").symlink_to(ext)
    out, code = cli_hosts.sync(Fake(), space="s1", prune=True)
    assert victim.exists() and str(root / "linked") in out["hosts"][0]["skipped"]
    target = ext / "t.txt"
    target.write_text("orig")
    (root / "agent-maker" / "SKILL.md").unlink()
    (root / "agent-maker" / "SKILL.md").symlink_to(target)
    out, code = cli_hosts.sync(Fake(), space="s1")
    assert code == 1 and "symbolic link" in out["hosts"][0]["error"] and target.read_text() == "orig"


def test_d3_a_symlinked_skill_folder_is_refused_before_writing(home, tmp_path_factory):
    ext = tmp_path_factory.mktemp("external")
    root = home / "s"
    root.mkdir()
    (root / "agent-maker").symlink_to(ext)
    cli_hosts.host_on("skill", [str(root)])
    out, code = cli_hosts.sync(Fake(), space="s1")
    assert code == 1 and not any(ext.iterdir())


def test_d4_agents_md_bytes_line_endings_and_trailing_newline_are_kept(home):
    root = home / "m"
    root.mkdir()
    f = root / "AGENTS.md"
    f.write_bytes("user text \u00e9\r\nline2".encode())
    cli_hosts.host_on("agents-md", [str(root)])
    stat = f.stat().st_mtime_ns
    out, code = cli_hosts.sync(Fake(ids=[]), space="s1")
    assert f.read_bytes() == "user text \u00e9\r\nline2".encode() and f.stat().st_mtime_ns == stat
    cli_hosts.sync(Fake(), space="s1")
    data = f.read_bytes()
    assert data.startswith("user text \u00e9\r\nline2\r\n".encode()) and not data.endswith(b"\n")
    assert b"\n" not in data.replace(b"\r\n", b"")
    stat = f.stat().st_mtime_ns
    cli_hosts.sync(Fake(), space="s1")
    assert f.read_bytes() == data and f.stat().st_mtime_ns == stat
    f.write_bytes(b"top\r\n<!-- vinc role section: space s1, x rev 1, contract hash h -->\nbody\n"
                  b"<!-- vinc role section end: space s1, x -->\r\nbottom\r\n")
    cli_hosts.sync(Fake(ids=[]), space="s1", prune=True)
    assert f.read_bytes() == b"top\r\nbottom\r\n"


def test_temp_files_are_unique_and_never_follow_a_planted_link(home, tmp_path_factory):
    victim = tmp_path_factory.mktemp("v") / "victim.txt"
    victim.write_text("orig")
    root = home / "a"
    root.mkdir()
    (root / "agent-maker.md.vinc-tmp").symlink_to(victim)
    cli_hosts.host_on("claude-code", [str(root)])
    out, code = cli_hosts.sync(Fake(), space="s1")
    assert code == 0 and victim.read_text() == "orig"
    assert not [p for p in root.iterdir() if p.name.startswith(".")]


def test_names_that_differ_only_by_case_are_refused(home):
    root = home / "a"
    cli_hosts.host_on("claude-code", [str(root)])
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-x", "concept:agent-X"]), space="s1")
    assert code == 1 and "case" in out["hosts"][0]["error"] and not root.exists()
    root.mkdir()
    (root / "AGENTS.md").write_text("mine\n")

    out, code = cli_hosts.sync(Named(ids=["concept:agents"]), space="s1")
    assert code == 1 and "case-insensitive" in out["hosts"][0]["error"]
    assert (root / "AGENTS.md").read_text() == "mine\n" and not (root / "agents.md").exists()


class Named(Fake):
    def __call__(self, name, data):
        if name != "vinc_role_export":
            return super().__call__(name, data)
        got = super().__call__(name, {**data, "role": "concept:agent-x"})
        got = {**got, "id": data["role"], "filename": "agents.md" if data["format"] == "claude" else got["filename"]}
        if got.get("path"):
            got["path"] = "agents/SKILL.md"
        return got


def test_a_role_named_agents_syncs_as_its_own_file_and_section(home):
    cli_hosts.host_on("claude-code", [str(home / "a")])
    cli_hosts.host_on("skill", [str(home / "s")])
    cli_hosts.host_on("agents-md", [str(home / "m")])
    out, code = cli_hosts.sync(Named(ids=["concept:agents"]), space="s1")
    assert code == 0, out["lines"]
    assert (home / "a" / "agents.md").exists()
    assert (home / "s" / "agents" / "SKILL.md").exists()
    assert "vinc role section: space s1, agents " in (home / "m" / "AGENTS.md").read_text()


def _ids(prefix):
    return [f"concept:agent-{prefix}{i}" for i in (1, 2, 3)]


def test_d5_one_space_never_removes_another_space_sections(home):
    root = home / "m"
    cli_hosts.host_on("agents-md", [str(root)])
    cli_hosts.sync(Fake(ids=_ids("a")), space="S2")
    cli_hosts.sync(Fake(ids=_ids("b")), space="S1")
    f = root / "AGENTS.md"
    before = f.read_bytes()
    out, code = cli_hosts.sync(Fake(ids=_ids("b")), space="S1")
    assert code == 0 and f.read_bytes() == before and len(out["hosts"][0]["kept"]) == 3
    text = f.read_text()
    assert all(f"space S2, agent-a{i} " in text for i in (1, 2, 3)) and not text.startswith("\n")
    out, code = cli_hosts.sync(Fake(ids=[]), space="S1", prune=True)
    assert code == 0 and "agent-b" not in f.read_text()
    assert f.read_text() == before.decode().split("\n\n<!-- vinc role section: space S1")[0] + "\n"


def test_d5_same_name_roles_from_two_spaces_share_the_file(home):
    root = home / "m"
    cli_hosts.host_on("agents-md", [str(root)])
    cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="S1")
    cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="S2")
    text = (root / "AGENTS.md").read_text()
    assert "space S1, agent-maker " in text and "space S2, agent-maker " in text
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-maker"]), space="S1")
    assert code == 0 and out["hosts"][0]["status"] == "unchanged"


def test_d5_old_markers_without_a_space_are_kept_byte_for_byte(home):
    root = home / "m"
    root.mkdir()
    f = root / "AGENTS.md"
    old = (b"intro\n\n<!-- vinc role section: agent-maker rev 1, contract hash h -->\nold body\n"
           b"<!-- vinc role section end: agent-maker -->\n")
    f.write_bytes(old)
    cli_hosts.host_on("agents-md", [str(root)])
    out, code = cli_hosts.sync(Fake(ids=["concept:agent-checker"]), space="S1", prune=True)
    assert code == 0 and f.read_bytes().startswith(old) and out["hosts"][0]["kept"]
    out, code = cli_hosts.sync(Fake(ids=[]), space="S1", prune=True)
    assert f.read_bytes() == old
