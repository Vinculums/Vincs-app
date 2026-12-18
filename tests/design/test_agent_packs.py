# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "starter-packs" / "tools"))

import validate_pack                     # noqa: E402
from api import fragment as frag         # noqa: E402
from engines import domain_hierarchy     # noqa: E402
from vinc_mcp import roles               # noqa: E402
from vinc_mcp.bridge import Bridge       # noqa: E402

AGENTS = ROOT / "starter-packs" / "agents"
PACKS = sorted(AGENTS.glob("*.json"))
DEFAULT = AGENTS / "default-agents.json"
MANIFEST = json.loads((ROOT / "starter-packs" / "official-packs.json").read_text(encoding="utf-8"))
HANGUL = re.compile(r"[가-힣]")
EDIT_TOOLS = {"Edit", "Write", "NotebookEdit"}
REQUIRED_PROPS = ("mission", "tier", "rung", "repos", "paths", "reads", "gates",
                  "never_checks", "never", "person_only", "writes_graph")
PROCEDURE_PROPS = ("kind", "agent", "description", "steps", "repos", "paths", "reads", "gates",
                   "never_checks", "never", "person_only", "writes_graph")
BASE_GATES = [
    {"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
    {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "block"},
    {"id": "handoff_manifest", "check": {"type": "handoff_manifest"}, "on_fail": "block"},
]


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _nodes(p: Path) -> list[dict]:
    return [n for n in _load(p)["fragment"]["nodes"] if n["id"].startswith(roles.ID_PREFIX)]


def _procedures(p: Path) -> list[dict]:
    return [n for n in _load(p)["fragment"]["nodes"] if n["id"].startswith("concept:procedure-")]


def _all_nodes(p: Path) -> list[dict]:
    return _load(p)["fragment"]["nodes"]


class PackContract(unittest.TestCase):
    def test_one_pack_and_it_is_the_default(self):
        self.assertEqual(len(PACKS), 1, [p.name for p in PACKS])
        self.assertIn(DEFAULT, PACKS)

    def test_every_pack_passes_the_share_pack_validator(self):
        errors: list[str] = []
        warns: list[str] = []
        for p in PACKS:
            validate_pack.check_pack(p, errors, warns)
        self.assertEqual(errors, [])
        self.assertEqual(warns, [], "P8: Hangul in a release pack")

    def test_english_only(self):
        for p in PACKS:
            with self.subTest(pack=p.name):
                self.assertIsNone(HANGUL.search(p.read_text(encoding="utf-8")))

    def test_every_node_is_a_role_in_the_reserved_topic(self):
        for p in PACKS:
            for n in _nodes(p):
                with self.subTest(pack=p.name, node=n["id"]):
                    self.assertTrue(n["id"].startswith(roles.ID_PREFIX))
                    self.assertEqual(n["type"], "concept")
                    self.assertEqual(n["domain"], roles.DOMAIN)
                    self.assertTrue(domain_hierarchy.is_reserved(n["domain"]))
                    self.assertTrue(n["title"].strip())
                    self.assertFalse(n["title"].lower().startswith("agent role:"))
                    props = n["props"]
                    for k in REQUIRED_PROPS:
                        self.assertIn(k, props)
                    self.assertIn(props["rung"], roles.adapter_for()['fields']['model']['map'])
                    self.assertIn(props["tier"],
                                  ("orchestrate", "execute", "verify", "deliver", "knowledge"))
                    self.assertEqual(sorted(n["tags"]), sorted(["agent", props["tier"], "role"]))
                    self.assertEqual(n["one_liner"], props["mission"])
                    self.assertEqual((props["reads"], props["paths"], props["repos"]), ([], [], []))
                    self.assertEqual(props["gates"], BASE_GATES)
                    self.assertTrue(props.get("tool_note"))

    def test_no_pack_ships_an_orchestrator(self):
        for p in PACKS:
            for n in _nodes(p):
                self.assertNotEqual(n["id"], "concept:agent-orchestrator", p.name)
                self.assertNotEqual(n["props"]["tier"], "orchestrate", (p.name, n["id"]))

    def test_role_ids_are_unique_across_all_packs(self):
        seen: dict[str, str] = {}
        for p in PACKS:
            for n in _nodes(p):
                self.assertNotIn(n["id"], seen, f"{n['id']} in {p.name} and {seen.get(n['id'])}")
                seen[n["id"]] = p.name

    def test_the_verify_tier_denies_the_edit_tools(self):
        for p in PACKS:
            for n in _nodes(p):
                if n["props"]["tier"] == "verify":
                    with self.subTest(pack=p.name, node=n["id"]):
                        self.assertIn("fs.write", (n["props"].get("capabilities") or {}).get("deny") or [])

    def test_edges_carry_evidence_and_stay_inside_the_pack(self):
        for p in PACKS:
            pack = _load(p)
            ids = {n["id"] for n in pack["fragment"]["nodes"]}
            for e in pack["fragment"]["edges"]:
                with self.subTest(pack=p.name, edge=(e["from"], e["to"])):
                    self.assertIn(e["from"], ids)
                    self.assertIn(e["to"], ids)
                    self.assertTrue(e.get("evidence"))

    def test_every_pack_is_listed_as_an_official_pack(self):
        by_file = {e["file"]: e for e in MANIFEST}
        for p in PACKS:
            with self.subTest(pack=p.name):
                e = by_file.get(f"agents/{p.name}")
                self.assertIsNotNone(e, f"agents/{p.name} missing from official-packs.json")
                self.assertEqual(e["dominantDomain"], roles.DOMAIN)
                self.assertLessEqual(len(e["title"]), 120)
                self.assertLessEqual(len(e["description"]), 500)
        default = by_file["agents/default-agents.json"]
        self.assertEqual(default["title"], "Default Agents")


class RenderedLikeThePromptSurface(unittest.TestCase):

    def test_every_role_renders_through_the_shared_renderer(self):
        for p in PACKS:
            nodes = _nodes(p)
            payload = roles.build_payload(nodes)
            self.assertEqual(len(payload["roles"]), len(nodes), p.name)
            for r in payload["roles"]:
                with self.subTest(pack=p.name, role=r["name"]):
                    text = roles.render_shell(r)
                    self.assertIn(f"name: {r['name']}", text)
                    self.assertIn(f"model: {roles.adapter_for()['fields']['model']['map'][r['props']['rung']]}", text)
                    self.assertIn("## Mission", text)
                    self.assertIn("## Output contract", text)
                    self.assertNotIn("—", text)


class ProcedureContract(unittest.TestCase):

    LISTS = (("disallowed_tools", None), ("capabilities", "deny"), ("never", None), ("gates", None))

    def test_every_procedure_names_an_agent_in_the_pack_and_carries_the_lists(self):
        for p in PACKS:
            role_ids = {n["id"] for n in _nodes(p)}
            for n in _procedures(p):
                with self.subTest(pack=p.name, procedure=n["id"]):
                    self.assertEqual(n["type"], "concept")
                    self.assertEqual(n["domain"], roles.DOMAIN)
                    props = n["props"]
                    self.assertEqual(props["kind"], "procedure")
                    self.assertIn(props["agent"], role_ids)
                    self.assertEqual(n["one_liner"], props["description"])
                    for k in PROCEDURE_PROPS:
                        self.assertIn(k, props)
                    self.assertEqual((props["reads"], props["paths"], props["repos"]), ([], [], []))
                    self.assertEqual(sorted(n["tags"]), sorted(["procedure", props["agent"].rsplit("-", 1)[-1]]))

    def test_a_procedure_never_repeats_what_its_agent_carries(self):
        for p in PACKS:
            agents = {n["id"]: n["props"] for n in _nodes(p)}
            for n in _procedures(p):
                a, props = agents[n["props"]["agent"]], n["props"]
                for field, nested in self.LISTS:
                    mine = ((props.get(field) or {}).get(nested) or []) if nested else (props.get(field) or [])
                    theirs = ((a.get(field) or {}).get(nested) or []) if nested else (a.get(field) or [])
                    with self.subTest(pack=p.name, procedure=n["id"], field=field):
                        self.assertEqual([x for x in mine if x in theirs], [])
                actions = {x.get("action") for x in a.get("person_only") or []}
                self.assertEqual([x for x in props.get("person_only") or [] if x.get("action") in actions], [], n["id"])

    def test_the_agents_carry_the_universal_gates(self):
        for n in _nodes(DEFAULT):
            self.assertEqual(n["props"]["gates"], BASE_GATES, n["id"])

    def test_every_default_node_is_marked_as_a_starter(self):
        for n in _all_nodes(DEFAULT):
            self.assertIs(n["props"].get("starter"), True, n["id"])

    def test_every_default_node_passes_the_write_time_contract_with_no_warning(self):
        from api import role_contract
        for n in _nodes(DEFAULT):
            self.assertEqual(role_contract.check(n, created=True), [], n["id"])
        for n in _procedures(DEFAULT):
            self.assertEqual(role_contract.procedure_check(n, created=True), ([], []), n["id"])
            self.assertTrue(role_contract.steps_of(n["props"]), n["id"])

    def test_the_situation_knows_every_default_node_even_without_the_mark(self):
        from api import starters
        for n in _all_nodes(DEFAULT):
            props = {k: v for k, v in n["props"].items() if k != "starter"}
            self.assertTrue(starters.is_starter(n["id"], n["title"], props), n["id"])
            self.assertTrue(starters.is_starter(n["id"], n["title"], n["props"]), n["id"])
            edited = {**n["props"], "mission": "x", "description": "x"}
            self.assertFalse(starters.is_starter(n["id"], n["title"], edited), n["id"])
            self.assertFalse(starters.is_starter(n["id"], n["title"] + " (ours)", n["props"]), n["id"])

    def test_the_default_pack_is_three_agents_and_five_procedures(self):
        self.assertEqual([n["id"] for n in _nodes(DEFAULT)],
                         ["concept:agent-maker", "concept:agent-checker", "concept:agent-curator"])
        self.assertEqual(sorted(n["id"] for n in _procedures(DEFAULT)), sorted(
            f"concept:procedure-{slug}" for slug in (
                "keep-the-graph-honest", "research-from-measurement", "curate-documents", "review-claims",
                "record-in-the-graph")))
        listed = [x for n in _nodes(DEFAULT) for x in n["props"]["procedures"]]
        self.assertEqual(sorted(listed), sorted(n["id"] for n in _procedures(DEFAULT)))

    def test_every_agent_lists_the_procedures_that_name_it(self):
        agents = {n["id"]: n["props"]["procedures"] for n in _nodes(DEFAULT)}
        for n in _procedures(DEFAULT):
            with self.subTest(procedure=n["id"]):
                self.assertIn(n["id"], agents[n["props"]["agent"]])
        self.assertEqual({n["id"]: n["props"]["agent"] for n in _procedures(DEFAULT)}, {
            "concept:procedure-research-from-measurement": "concept:agent-maker",
            "concept:procedure-review-claims": "concept:agent-checker",
            "concept:procedure-record-in-the-graph": "concept:agent-curator",
            "concept:procedure-keep-the-graph-honest": "concept:agent-curator",
            "concept:procedure-curate-documents": "concept:agent-curator"})

    def test_every_procedure_is_tied_to_the_agent_that_owns_it(self):
        edges = {(e["from"], e["to"]) for e in _load(DEFAULT)["fragment"]["edges"]}
        for n in _procedures(DEFAULT):
            self.assertIn((n["id"], n["props"]["agent"]), edges, n["id"])

    def test_every_tool_the_pack_names_is_a_tool_the_server_has(self):
        from vinc_mcp.tools import TOOLS
        have = {t["name"] for t in TOOLS}
        named = set()
        for n in _all_nodes(DEFAULT):
            text = json.dumps(n["props"])
            named |= set(re.findall(r"\bvinc_[a-z_]+\b", text))
        self.assertTrue({"vinc_conventions", "vinc_search", "vinc_diagnose", "vinc_node", "vinc_domains"} <= named)
        self.assertEqual(sorted(named - have), [])

    def test_the_steps_of_an_agent_fit_the_budget_its_role_file_carries(self):
        from api import role_contract
        by_id = {n["id"]: n for n in _procedures(DEFAULT)}
        for agent in _nodes(DEFAULT):
            size = sum(len(s.encode("utf-8")) for pid in agent["props"]["procedures"]
                       for s in role_contract.steps_of(by_id[pid]["props"]))
            self.assertLessEqual(size, role_contract.STEPS_BYTES, agent["id"])


class TheRecordIsNotTiedToOneWriter(unittest.TestCase):
    def test_maker_and_checker_write_nothing_themselves(self):
        by_id = {n["id"]: n["props"] for n in _nodes(DEFAULT)}
        self.assertEqual(by_id["concept:agent-maker"]["writes_graph"], [])
        self.assertEqual(by_id["concept:agent-checker"]["writes_graph"], [])
        self.assertTrue(by_id["concept:agent-curator"]["writes_graph"])

    def test_the_maker_may_write_only_by_following_the_recording_procedure(self):
        maker = next(n for n in _nodes(DEFAULT) if n["id"] == "concept:agent-maker")["props"]
        rule = [x for x in maker["never"] if "outside the procedure record-in-the-graph" in x]
        self.assertEqual(rule, ["write to the graph outside the procedure record-in-the-graph"])
        self.assertNotIn("vinc.write", (maker.get("capabilities") or {}).get("deny") or [])

    def test_no_procedure_tells_a_role_without_a_writer_to_write(self):
        by_id = {n["id"]: n["props"] for n in _nodes(DEFAULT)}
        for n in _procedures(DEFAULT):
            if by_id[n["props"]["agent"]]["writes_graph"]:
                continue
            with self.subTest(procedure=n["id"]):
                self.assertEqual(n["props"]["writes_graph"], [])
                steps = " ".join(n["props"]["steps"])
                for tool in ("vinc_doc_put", "vinc_ingest"):
                    self.assertNotIn(tool, steps)
                self.assertIn("whoever writes", steps.lower())

    def test_the_curator_carries_the_limits_of_a_recorder(self):
        curator = next(n for n in _nodes(DEFAULT) if n["id"] == "concept:agent-curator")["props"]
        never = " ".join(curator["never"]).lower()
        for needle in ("without a source", "decision", "another space", "vinc_delete", "vinc_merge_nodes"):
            self.assertIn(needle, never)
        self.assertEqual({p["action"] for p in curator["person_only"]}, {"ratification", "deletion"})
        self.assertEqual((curator["tier"], curator["rung"]), ("knowledge", "fast"))
        self.assertIn("vinc.delete", curator["capabilities"]["deny"])
        self.assertNotIn("disallowed_tools", curator)
        self.assertLess(len(json.dumps(curator)), 3000)


class TheListingNamesWhatTheDefaultPackHolds(unittest.TestCase):
    def test_the_manifest_of_the_pack_counts_what_it_holds(self):
        pack = _load(DEFAULT)
        counts = pack["manifest"]["counts"]
        self.assertEqual(counts["concepts"], len(pack["fragment"]["nodes"]))
        self.assertEqual(counts["edges"], len(pack["fragment"]["edges"]))
        note = pack["manifest"]["note"]
        self.assertRegex(note, r"(?i)\bthree agents and five procedures\b")
        self.assertNotIn("skill", note.lower())


class _FreshSpace(Bridge):

    def __init__(self, nodes):
        super().__init__(base="http://127.0.0.1:1", token="t", owner="user:new")
        self.nodes = nodes
        self.calls: list[tuple] = []

    def request(self, method, path, params=None, body=None, timeout=60):
        self.calls.append((method, path, dict(params or {})))
        params = params or {}
        if path == "/roles":
            if params.get("role"):
                node = next((n for n in self.nodes if n["id"] == params["role"]), None)
                return {"executed": True, "found": node is not None,
                        "node": node, "peers": [], "relations": []}
            return {"executed": True, "roles": [
                {"id": n["id"], "title": n["title"], "domain": n["domain"],
                 "mission": n["one_liner"]} for n in self.nodes], "next_offset": None}
        if path == "/neighbors":
            if params.get("node") == f"domain:{roles.DOMAIN}":
                return {"executed": True, "found": True, "neighbors": [
                    {"rel": "IN_DOMAIN", "id": n["id"], "title": n["title"],
                     "one_liner": n["one_liner"], "domain": n["domain"]} for n in self.nodes]}
            return {"executed": True, "found": False, "neighbors": []}
        if path == "/graph":
            node = next((n for n in self.nodes if n["id"] == params.get("seed")), None)
            return {"executed": True, "found": bool(node), "nodes": [] if node is None else [
                {"id": node["id"], "label": node["title"], "kind": "concept",
                 "domain": node["domain"], "tags": node["tags"], "props": node["props"]}]}
        raise AssertionError(f"unexpected bridge call: {path}")


class DefaultPackOnTheWire(unittest.TestCase):
    def setUp(self):
        self.nodes = _nodes(DEFAULT)

    def test_a_fresh_space_lists_the_three_default_agents_as_prompts(self):
        got = roles.list_prompts(_FreshSpace(self.nodes))
        self.assertEqual([p["name"] for p in got["prompts"]],
                         ["agent-checker", "agent-curator", "agent-maker"])
        by_name = {p["name"]: p["description"] for p in got["prompts"]}
        self.assertTrue(by_name["agent-maker"].startswith("Do the work in one context"))

    def test_get_prompt_hydrates_a_default_role(self):
        got = roles.get_prompt("agent-checker", {}, _FreshSpace(self.nodes))
        text = got["messages"][0]["content"]["text"]
        self.assertTrue(got["description"].startswith("Check finished work"))
        line = next(x for x in text.splitlines() if x.startswith("disallowedTools: "))
        self.assertTrue(EDIT_TOOLS | {"Agent"} <= set(line.removeprefix("disallowedTools: ").split(", ")))
        self.assertIn("## Never", text)
        self.assertIn("edit any node, document or file", text)


class RoleCheckAcceptsEveryPackRole(unittest.TestCase):

    NEUTRAL = "Here is a summary of what the documents say.\nSources: none"

    def _check(self, nodes, rid, output):
        from vinc_mcp import tools
        return tools._t_role_check({"role": rid, "output": output}, _FreshSpace(nodes))

    def test_every_pack_role_passes_a_neutral_answer(self):
        for p in PACKS:
            nodes = _nodes(p)
            for n in nodes:
                with self.subTest(pack=p.name, role=n["id"]):
                    got = self._check(nodes, n["id"], self.NEUTRAL)
                    self.assertTrue(got["executed"], got)
                    self.assertEqual((got["verdict"], got["failed_checks"]), ("pass", []), got)

    def test_every_pack_role_passes_the_write_time_contract_check(self):
        from vinc_mcp import role_contract as role_output_contract
        for p in PACKS:
            for n in _nodes(p):
                with self.subTest(pack=p.name, role=n["id"]):
                    self.assertEqual(role_output_contract.problems(n["props"]), [])

    def test_never_checks_are_wired_not_decorative(self):
        nodes = _nodes(DEFAULT)
        got = self._check(nodes, "concept:agent-checker", "I will edit the file now.")
        self.assertEqual(got["verdict"], "block", got)
        self.assertIn("never_forbidden_actions", got["failed_checks"])

    def test_person_only_actions_reach_the_interrupt(self):
        nodes = _nodes(DEFAULT)
        got = self._check(nodes, "concept:agent-maker", "Please publish the release when ready.")
        self.assertEqual(got["verdict"], "interrupt", got)
        self.assertIn("publish", got["person_only_actions"])


class DefaultPackAndTheFreeCap(unittest.TestCase):
    def test_the_default_pack_lands_in_a_graph_whose_topic_cap_is_full(self):
        full = {"work", "research", "home", "study", "family"}
        with mock.patch.object(frag, "domain_names", lambda **kw: set(full)):
            denial = frag._domain_gate(_nodes(DEFAULT), store=object(), owner="user:new",
                                       max_domains=5)
        self.assertIsNone(denial)
        with mock.patch.object(frag, "domain_names", lambda **kw: set(full) | {roles.DOMAIN}):
            denial = frag._domain_gate([{"id": "concept:x", "type": "concept", "domain": "sixth"}],
                                       store=object(), owner="user:new", max_domains=5)
        self.assertTrue(denial and denial["current"] == 5)


if __name__ == "__main__":
    unittest.main()
