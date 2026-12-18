from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from api import graphmd, guide, routes, space_policy, space_profile, space_shape, space_templates
from api.server import VincApp
from store.config import load_config
from vinc_mcp import role_contract, tools
from vinc_mcp.bridge import Bridge

OWNER = "user:job-template"
ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "starter-packs" / "agents" / "default-agents.json"
LANGS = ("en", "ko")
JOBS = [tid for tid in space_templates.TEMPLATES if tid != space_templates.GENERAL]


class SpaceBridge(Bridge):
    def __init__(self, app):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=OWNER)
        self.app = app

    def request(self, method, path, params=None, body=None, timeout=60, **_kw):
        code, res = routes.dispatch(self.app, method, path, dict(params or {}) if method == "GET" else (body or {}))
        assert code == 200, (path, res)
        return res


@pytest.fixture
def space(tmp_path, monkeypatch):
    monkeypatch.delenv(space_templates.DRAFT_ENV, raising=False)
    space_policy._CACHE.clear()
    app = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    pack = json.loads(PACK.read_text(encoding="utf-8"))
    code, res = routes.dispatch(app, "POST", "/ingest/pack", {"owner": OWNER, "pack": pack})
    assert code == 200 and res["executed"] and not res.get("partial"), res
    yield app, SpaceBridge(app)
    app.close()


def apply(app, template, lang="en"):
    code, res = routes.dispatch(app, "POST", "/template/apply", {"owner": OWNER, "template": template, "lang": lang})
    assert code == 200 and res["executed"] is True, res
    return res


def served(app, lang):
    code, out = routes.dispatch(app, "GET", "/conventions", {"owner": OWNER, "lang": lang})
    assert code == 200 and out["executed"] is True, out
    return out["text"]


def write(bridge, payload):
    return tools.call("vinc_ingest", copy.deepcopy(payload), bridge, forced_owner=OWNER, hub=True)


def assert_clean(reply):
    assert reply.get("executed") is True, reply
    assert (reply.get("warnings") or []) == [], reply
    assert not reply.get("partial") and not reply.get("unconnected") and not reply.get("error"), reply


def docs_of(template):
    return [(f"{t['name']}.first-note", f"First note on {t['name']}") for t in template["topics"]]


@pytest.mark.parametrize("tid", JOBS)
class TestEveryJobTemplate:
    def test_it_has_no_problem_and_ships_final(self, tid):
        template = space_templates.TEMPLATES[tid]
        assert space_templates.problems(template) == []
        assert template["draft"] is False and space_templates.usable(tid)
        assert tid in [t["id"] for t in space_templates.listing()]

    def test_its_job_text_is_at_most_400_bytes_in_both_languages(self, tid):
        for lang in LANGS:
            assert 0 < len(space_templates.TEMPLATES[tid]["job"][lang].encode()) <= space_templates.JOB_BYTES

    def test_its_profiles_keep_four_keys_under_2_kb_and_only_warn(self, tid):
        for node in space_templates.TEMPLATES[tid]["profiles"]:
            props = node["props"]
            assert set(props) <= set(space_templates.PROFILE_KEYS)
            assert len(json.dumps(props, ensure_ascii=False).encode()) <= space_templates.PROFILE_BYTES
            assert set((props.get("lint") or {}).values()) <= {"warn"}
            assert set(props.get("lint") or {}) <= set(space_shape.RULES)
            assert space_profile.written_hits(node) == []

    def test_its_procedure_gates_are_valid_role_gates(self, tid):
        for node in (space_templates.TEMPLATES[tid].get("procedure") or {}).get("nodes", []):
            assert role_contract.gate_problems(node["props"].get("gates") or []) == []

    @pytest.mark.parametrize("lang", LANGS)
    def test_it_adds_at_most_680_bytes_and_serves_at_most_13000(self, space, tid, lang):
        app, _ = space
        base = len(served(app, lang).encode())
        res = apply(app, tid, lang)
        assert res["graph_md"] == "created"
        text = served(app, lang)
        assert len(text.encode()) <= space_templates.SERVED_BYTES, len(text.encode())
        assert len(text.encode()) - base <= space_templates.TEMPLATE_BYTES, len(text.encode()) - base
        assert graphmd.template_of(text) == tid
        assert space_templates.job_block(tid, lang) in text
        checked = graphmd.check(text, store=app.store, owner=OWNER)
        assert (checked["blocks"], checked["fixes"]) == (0, 0), checked["findings"]

    def test_the_guide_payloads_and_a_topic_document_give_no_warning(self, space, tid):
        app, bridge = space
        template = space_templates.TEMPLATES[tid]
        apply(app, tid)
        assert_clean(write(bridge, guide.FIRST_RECORD))
        assert_clean(write(bridge, guide.FIRST_DECISION))
        for doc_id, title in docs_of(template):
            code, res = routes.dispatch(app, "POST", "/doc/put", {
                "owner": OWNER, "id": doc_id, "title": title, "text": f"# {title}\n\nThe first note.\n"})
            assert code == 200 and res["executed"] is True, res
            assert not [w for w in res.get("warnings") or [] if w.startswith("[")], res

    def test_it_leaves_the_person_policy_off(self, space, tid):
        app, _ = space
        apply(app, tid)
        assert space_policy.read(app.store, OWNER)[space_policy.DECISIONS_NEED_PERSON_SOURCE] is False

    def test_a_second_apply_creates_nothing(self, space, tid):
        app, _ = space
        first = apply(app, tid)
        again = apply(app, tid)
        assert again["created"] == [] and again["graph_md"] == "exists"
        assert {s["id"] for s in again["skipped"]} >= set(first["created"])


class TestPlanningAndDesign:
    def test_the_planning_profile_comes_before_the_design_profile(self):
        ids = [p["id"] for p in space_templates.TEMPLATES["planning"]["profiles"]]
        assert ids == ["concept:profile-planning", "concept:profile-design"]

    def test_planning_has_no_data_so_it_turns_no_rule_on(self):
        props = space_templates.TEMPLATES["planning"]["profiles"][0]["props"]
        assert props == {"applies_to": "planning", "lint": {}}

    def test_its_one_procedure_is_a_review_gated_on_a_recorded_approval(self):
        nodes = space_templates.TEMPLATES["planning"]["procedure"]["nodes"]
        assert len(nodes) == 1 and nodes[0]["props"]["agent"] == "concept:agent-checker"
        assert [g["check"]["type"] for g in nodes[0]["props"]["gates"]] == ["approval_recorded"]


RUNNING = {
    "research": {"applies_to": "research", "doc_pattern": "research.<slug>",
                 "time_basis": "the day the measurement was made (props.measured_at), or for a Decision the day "
                               "the owner decided"},
    "marketing": {"applies_to": "marketing", "doc_pattern": "marketing.<slug>",
                  "time_basis": "the day the owner decided, or for a Record the day its evidence was collected, "
                                "not the source's publication date and not a campaign start"},
}


class TestResearchMarketingAndOperations:
    @pytest.mark.parametrize("tid", ["research", "marketing"])
    def test_the_running_profile_values_are_carried_over_and_s5_is_off(self, tid):
        (node,) = space_templates.TEMPLATES[tid]["profiles"]
        assert node["id"] == f"concept:profile-{tid}"
        assert node["props"] == {**RUNNING[tid], "lint": {}}

    def test_operations_is_a_topic_with_no_profile(self):
        template = space_templates.TEMPLATES["marketing"]
        assert [t["name"] for t in template["topics"]] == ["marketing", "operations"]
        assert all(p["props"]["applies_to"] != "operations" for p in template["profiles"])


class TestSoftwareDevelopment:
    def test_it_declares_the_four_topics_and_no_profile(self):
        template = space_templates.TEMPLATES["software"]
        assert [t["name"] for t in template["topics"]] == ["product", "engineering", "platform", "governance"]
        assert template["profiles"] == []

    def test_the_provenance_rules_are_general(self):
        template = space_templates.TEMPLATES["software"]
        text = json.dumps(template, ensure_ascii=False)
        assert "Vinc-Node" not in text and "decisis" not in text.lower()
        steps = " ".join(template["procedure"]["nodes"][0]["props"]["steps"])
        for key in ("subject_path", "code_ref", "measured_at", "measured_ref", "reviewed_at"):
            assert key in steps
        assert "concept:procedure-record-a-code-claim" in template["section"]["en"]["lines"][0]
