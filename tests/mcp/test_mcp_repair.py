# -*- coding: utf-8 -*-
import json
import sys

from vinc_mcp.install import repair_json


def _write(tmp_path, entry):
    p = tmp_path / "mcp.json"
    p.write_text(json.dumps({"mcpServers": {"vinc": entry, "other": {"command": "keep-me"}}}),
                 encoding="utf-8")
    return p


def test_repair_rewrites_a_command_whose_file_is_gone(tmp_path):
    cfg = _write(tmp_path, {"command": str(tmp_path / "gone" / "vinc-sidecar.exe"),
                            "args": ["mcp", "serve"]})
    out = repair_json("cursor", cfg)
    assert out["repaired"] is True
    got = json.loads(cfg.read_text(encoding="utf-8"))
    assert got["mcpServers"]["vinc"]["command"] == sys.executable
    assert got["mcpServers"]["other"] == {"command": "keep-me"}


def test_repair_leaves_a_remote_entry_alone(tmp_path):
    remote = {"url": "https://mcp.vincs.io/mcp"}
    cfg = _write(tmp_path, dict(remote))
    out = repair_json("cursor", cfg)
    assert out["repaired"] is False
    assert json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["vinc"] == remote


def test_repair_leaves_a_live_path_alone(tmp_path):
    cfg = _write(tmp_path, {"command": sys.executable, "args": ["mcp", "serve"]})
    before = cfg.read_text(encoding="utf-8")
    out = repair_json("cursor", cfg)
    assert out["repaired"] is False
    assert cfg.read_text(encoding="utf-8") == before


def test_repair_makes_a_backup_before_it_writes(tmp_path):
    cfg = _write(tmp_path, {"command": str(tmp_path / "gone"), "args": []})
    out = repair_json("cursor", cfg)
    assert out["repaired"] is True
    backup = out["backup"]
    assert json.loads(open(backup, encoding="utf-8").read())["mcpServers"]["vinc"]["command"] \
        == str(tmp_path / "gone")


def test_repair_is_quiet_when_there_is_no_config(tmp_path):
    out = repair_json("cursor", tmp_path / "nope.json")
    assert out["repaired"] is False
