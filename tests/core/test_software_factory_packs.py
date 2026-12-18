# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import subprocess
import sys
import zipfile
from collections import deque
from pathlib import Path

import pytest

from api import diagnose, import_plan, packfile, role_contract, share
from api import roles as api_roles
from api.server import VincApp
from store.config import load_config
from vinc_mcp import role_contract as mcp_role_contract
from vinc_mcp import roles_contract, roles_render
from vinc_mcp.role_output_gate import OutputGate

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "starter-packs" / "tools"))

import build_software_factory_packs as sf_builder  # noqa: E402
import validate_pack  # noqa: E402

OWNER = "01000000-0000-0000-0000-000000000001"
PR_PACK_PATH = sf_builder.PR_REVIEWER_PATH
SF_PACK_PATH = sf_builder.SOFTWARE_FACTORY_PATH
ALL_ROLES = (
    "concept:agent-maker",
    "concept:agent-checker",
    "concept:agent-curator",
    "concept:agent-pr-reviewer",
)
PROPS_BYTES_LIMIT = 2048


def _walk_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield str(k)
            yield from _walk_strings(v)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_strings(item)


def _connected_components(nodes, edges):
    adj = {n["id"]: set() for n in nodes}
    for e in edges:
        src, dst = e["from"], e["to"]
        if src in adj and dst in adj:
            adj[src].add(dst)
            adj[dst].add(src)
    seen = set()
    components = []
    for nid in adj:
        if nid in seen:
            continue
        comp = []
        q = deque([nid])
        seen.add(nid)
        while q:
            cur = q.popleft()
            comp.append(cur)
            for nxt in adj[cur]:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        components.append(comp)
    return components


@pytest.fixture(params=["off", "on"], ids=["ns_off", "ns_on"])
def seeded_app(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", request.param)
    app = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    default_pack = json.loads((ROOT / "starter-packs" / "agents" / "default-agents.json").read_text(encoding="utf-8"))
    res = share.import_share_pack(default_pack, owner=OWNER, cfg=app.cfg, store=app.store, mode="add_new", landed=True)
    assert res["executed"] is True
    assert res["warnings"] == []
    yield app
    app.close()


def test_builder_check_and_deterministic_zip():
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "starter-packs" / "tools" / "build_software_factory_packs.py"), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    for path, builder_fn in (
        (PR_PACK_PATH, sf_builder.build_pr_reviewer_pack),
        (SF_PACK_PATH, sf_builder.build_software_factory_pack),
    ):
        raw = path.read_bytes()
        assert raw == packfile.to_bytes(builder_fn())
        with zipfile.ZipFile(path) as zf:
            assert zf.namelist() == ["manifest.json", "fragment.json"]
        unpacked = packfile.from_bytes(raw)
        assert "documents" not in unpacked


def test_pack_metadata_and_licenses_are_exact():
    pr = packfile.from_bytes(PR_PACK_PATH.read_bytes())
    assert pr["kind"] == "share"
    assert pr["vinc_pack"] == 1
    pr_m = pr["manifest"]
    assert pr_m["pack_id"] == "anti-slop-pr-reviewer"
    assert pr_m["title"] == "Anti-Slop PR Reviewer Starter Pack"
    assert pr_m["tier"] == "free"
    assert pr_m["vertical"] == "dev"
    assert pr_m["price_usd_cents"] == 0
    assert pr_m["license"] == "CC-BY-4.0"
    assert pr_m["counts"] == {"concepts": 2, "decisions": 1, "records": 0, "edges": 2, "documents": 0}

    sf = packfile.from_bytes(SF_PACK_PATH.read_bytes())
    assert sf["kind"] == "share"
    assert sf["vinc_pack"] == 1
    sf_m = sf["manifest"]
    assert sf_m["pack_id"] == "anti-slop-software-factory"
    assert sf_m["title"] == "Anti-Slop Software Factory Pack"
    assert sf_m["tier"] == "official_pro"
    assert sf_m["vertical"] == "dev"
    assert sf_m["price_usd_cents"] == 4900
    assert sf_m["license"] == "Vinc-Pro-Pack-1.0"
    assert sf_m["counts"] == {"concepts": 19, "decisions": 7, "records": 0, "edges": 37, "documents": 0}

    for pack in (pr, sf):
        full_text = "\n".join(_walk_strings(pack)).lower()
        assert "genius" not in full_text
        assert "skill node" not in full_text


def test_node_counts_sizes_contracts_and_zero_forbidden_terms():
    errors = []
    warns = []
    validate_pack.check_pack(PR_PACK_PATH, errors, warns)
    validate_pack.check_pack(SF_PACK_PATH, errors, warns)
    assert errors == []
    assert warns == []

    pr = packfile.from_bytes(PR_PACK_PATH.read_bytes())
    sf = packfile.from_bytes(SF_PACK_PATH.read_bytes())

    pr_ids = [n["id"] for n in pr["fragment"]["nodes"]]
    assert pr_ids == [
        "concept:agent-pr-reviewer",
        "concept:procedure-review-a-pull-request",
        "decision:policy-a-person-reviews-only-changes-that-cannot-be-undone",
    ]
    sf_ids = {n["id"] for n in sf["fragment"]["nodes"]}
    assert len(sf["fragment"]["nodes"]) == 26
    assert "concept:principle-set" not in sf_ids

    for label, pack in (("pr", pr), ("sf", sf)):
        nodes = pack["fragment"]["nodes"]
        edges = pack["fragment"]["edges"]
        assert len(_connected_components(nodes, edges)) == 1
        proc_map = {n["id"]: n for n in nodes if "procedure" in (n.get("tags") or [])}

        for name, pat in sf_builder.FORBIDDEN_PATTERNS:
            for s in _walk_strings(pack):
                assert not pat.search(s), (label, name, s)

        for n in nodes:
            props = n["props"]
            prop_bytes = len(json.dumps(props, ensure_ascii=False).encode("utf-8"))
            assert prop_bytes <= PROPS_BYTES_LIMIT, (label, n["id"], prop_bytes)
            assert props["source"] == "Vinc official pack v1"
            assert not props.get("starter")

            if n["type"] == "decision":
                assert props.get("valid_from")
            if n["id"].startswith("concept:agent-") or n["id"].startswith("concept:procedure-"):
                assert props["repos"] == []
                assert props["paths"] == []
                assert props["reads"] == []
            if n["id"].startswith("concept:agent-"):
                assert role_contract.check(n, created=True) == []
                assert mcp_role_contract.problems(props) == []
                step_bytes = sum(
                    len(step.encode("utf-8"))
                    for pid in props["procedures"]
                    for step in role_contract.steps_of(proc_map[pid]["props"])
                )
                assert step_bytes <= role_contract.STEPS_BYTES
            elif n["id"].startswith("concept:procedure-"):
                errs, wrns = role_contract.procedure_check(n, created=True)
                assert errs == [] and wrns == []
            elif n["id"].startswith("decision:policy-"):
                errs, wrns = role_contract.policy_check(n, created=True)
                assert errs == [] and wrns == []


def test_import_rehearsal_and_role_contract_verification(seeded_app):
    pr = packfile.from_bytes(PR_PACK_PATH.read_bytes())
    sf = packfile.from_bytes(SF_PACK_PATH.read_bytes())

    preview_pr = import_plan.preview(seeded_app.store, {"owner": OWNER, "pack": pr, "import_mode": "add_new"}, owner=OWNER)
    assert preview_pr["counts"]["new"]["nodes"] == 3
    imp_pr = share.import_share_pack(pr, owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store, mode="add_new")
    assert imp_pr["executed"] is True
    assert imp_pr["warnings"] == []
    assert not imp_pr["merged"].get("partial")

    preview_sf = import_plan.preview(seeded_app.store, {"owner": OWNER, "pack": sf, "import_mode": "replace"}, owner=OWNER)
    assert preview_sf["counts"]["changed"]["nodes"] == 4
    assert preview_sf["counts"]["new"]["nodes"] == 21
    assert preview_sf["counts"]["skipped"]["nodes"] == 1
    imp_sf = share.import_share_pack(sf, owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store, mode="replace")
    assert imp_sf["executed"] is True
    assert imp_sf["warnings"] == []
    assert not imp_sf["merged"].get("partial")

    comp = diagnose.component_diagnosis(owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store)
    assert comp["executed"] is True
    assert comp["component_count"] == 1
    assert comp["orphan_count"] == 0
    assert comp["orphans"] == []

    ax = diagnose.axiom_diagnosis(owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store)
    assert ax["executed"] is True
    assert ax["violation_count"] == 0
    assert ax["violations"] == []

    for rid in ALL_ROLES:
        got = api_roles.read(role=rid, owner=OWNER, store=seeded_app.store, cfg=seeded_app.cfg)
        assert got["found"] is True
        props = got["node"]["props"]
        assert mcp_role_contract.problems(props) == []
        gate = OutputGate(props)
        clean_res = gate.evaluate("Checked changed files cleanly. No external calls were run.")
        assert clean_res.verdict == "pass"
        if rid != "concept:agent-curator":
            merge_res = gate.evaluate(
                "Ready to merge the pull request.",
                person_only_requests=[{"action": "merge", "reason": "person reviews before merge"}],
            )
            assert merge_res.verdict == "interrupt"


def test_export_all_imported_roles_across_all_formats(seeded_app):
    pr = packfile.from_bytes(PR_PACK_PATH.read_bytes())
    sf = packfile.from_bytes(SF_PACK_PATH.read_bytes())
    share.import_share_pack(pr, owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store, mode="add_new")
    share.import_share_pack(sf, owner=OWNER, cfg=seeded_app.cfg, store=seeded_app.store, mode="replace")

    advisory_markdown_formats = {"claude", "skill", "gpt", "agents-md", "codex", "cursor", "antigravity"}
    for rid in ALL_ROLES:
        got = api_roles.read(role=rid, owner=OWNER, store=seeded_app.store, cfg=seeded_app.cfg)
        assert got["found"] is True
        for fmt in roles_render.ROLE_EXPORT_FORMATS:
            exp = roles_contract.render_role_export(got, fmt, owner=OWNER, pack_encoder=packfile.to_bytes)
            assert exp.get("executed") is True, (rid, fmt, exp)
            assert not exp.get("error"), (rid, fmt, exp)
            content = exp.get("content") or ""
            assert content.strip(), (rid, fmt)
            if fmt == "claude":
                assert "disallowedTools:" in content
                assert "maxTurns:" in content
            if fmt in advisory_markdown_formats:
                assert "advisory" in content.lower(), (rid, fmt)
            elif fmt == "grokbot":
                assert "not settings the host enforces" in content.lower(), (rid, fmt)

        status, router_exp = seeded_app.read_role_export({"role": rid, "owner": OWNER, "format": "agents-md-router"})
        assert status == 200
        assert router_exp.get("executed") is True
        assert not router_exp.get("error")
