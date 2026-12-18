from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from api import query, routes
from api import roles as role_read
from api.server import VincApp
from store.config import load_config
from vinc_mcp import roles, tools
from vinc_mcp.bridge import Bridge
from tests.core.stored_tool_keys import stored_before_retirement


@pytest.fixture(autouse=True)
def _stored_tool_keys():
    with stored_before_retirement():
        yield


OWNER = "user:new-space"
ROOT = Path(__file__).resolve().parents[2]
V2 = ROOT / "starter-packs" / "agents" / "default-agents.json"
MAKER, CHECKER, CURATOR = "concept:agent-maker", "concept:agent-checker", "concept:agent-curator"
RECORD = "concept:procedure-record-in-the-graph"


def v1_pack() -> dict:
    return json.loads(V1_PACK_JSON)


def v2_pack() -> dict:
    return json.loads(V2.read_text(encoding="utf-8"))


def ids(pack_: dict) -> list[str]:
    return [n["id"] for n in pack_["fragment"]["nodes"]]


@pytest.fixture(params=["0", "1"], ids=["plain", "namespaced"])
def app(request, tmp_path, monkeypatch):
    monkeypatch.setenv("VINC_PK_NAMESPACED", request.param)
    a = VincApp.open(load_config({"data_dir": str(tmp_path / "db")}), quiet_boot=True)
    yield a
    a.close()


def post(app, path, body):
    return routes.dispatch(app, "POST", path, body)


def seed(app, pack_: dict) -> dict:
    code, res = post(app, "/ingest/pack", {"owner": OWNER, "pack": pack_})
    assert code == 200 and res["executed"] and not res.get("partial"), res
    return res


def stored(app, nid: str) -> dict:
    node = query.node(nid, owner=OWNER, store=app.store).get("node")
    assert node, nid
    return {k: node.get(k) for k in ("title", "domain", "tags", "props", "one_liner", "summary", "owner_id")}


def snapshot(app, pack_: dict) -> dict[str, str]:
    return {nid: json.dumps(stored(app, nid), sort_keys=True, ensure_ascii=False) for nid in ids(pack_)}


def test_v2_adds_a_curator_and_the_recording_procedure_to_what_a_space_holds():
    v1, v2 = ids(v1_pack()), ids(v2_pack())
    assert sorted(set(v2) - set(v1)) == [CURATOR, RECORD]
    assert set(v1) <= set(v2)


def test_the_preview_of_v2_over_a_v1_space_sets_maker_and_checker_aside_as_changed_and_offers_the_curator(app):
    seed(app, v1_pack())
    code, res = post(app, "/import/preview", {"owner": OWNER, "pack": v2_pack()})
    assert code == 200 and res["executed"], res
    new = {i["id"] for i in res["new"] if i["kind"] != "edge"}
    changed = {i["id"]: i for i in res["changed"] if i["kind"] != "edge"}
    assert new == {CURATOR, RECORD}
    assert {MAKER, CHECKER} <= set(changed)
    assert "writes_graph" in changed[MAKER]["fields"] + changed[MAKER]["role_fields"] or "props" in changed[MAKER]["fields"]
    assert not {i["id"] for i in res["skipped"] if i.get("id") in (MAKER, CHECKER, CURATOR)}


def test_importing_v2_over_a_v1_space_creates_only_what_is_new_and_leaves_every_stored_byte(app):
    v1, v2 = v1_pack(), v2_pack()
    seed(app, v1)
    before = snapshot(app, v1)
    res = seed(app, v2)
    assert res["import_mode"] == "add_new"
    landed = res["landed"]
    assert sorted(landed["created_ids"]) == [CURATOR, RECORD]
    assert landed["replaced_ids"] == []
    assert landed["nodes"]["replaced"] == 0 and landed["edges"]["replaced"] == 0
    assert landed["edges"]["created"] == 3
    assert snapshot(app, v1) == before
    for nid in (CURATOR, RECORD):
        assert stored(app, nid)["props"]["starter"] is True


def test_the_props_of_a_v1_maker_and_checker_are_equal_after_the_import(app):
    v1 = v1_pack()
    seed(app, v1)
    want = {n["id"]: copy.deepcopy(n["props"]) for n in v1["fragment"]["nodes"] if n["id"] in (MAKER, CHECKER)}
    seed(app, v2_pack())
    for nid, props in want.items():
        assert stored(app, nid)["props"] == props, nid
    assert stored(app, MAKER)["props"]["writes_graph"] == ["episode", "record"]


def test_importing_v2_twice_changes_nothing_the_second_time(app):
    seed(app, v1_pack())
    seed(app, v2_pack())
    after_first = snapshot(app, v2_pack())
    res = seed(app, v2_pack())
    assert res["landed"]["created_ids"] == [] and res["landed"]["replaced_ids"] == []
    assert snapshot(app, v2_pack()) == after_first


def test_replace_mode_is_the_only_way_to_move_a_v1_role_and_it_takes_only_the_ids_it_is_given(app):
    v1 = v1_pack()
    seed(app, v1)
    before = snapshot(app, v1)
    code, res = post(app, "/ingest/pack", {"owner": OWNER, "pack": v2_pack(), "import_mode": "replace",
                                           "replace_ids": [MAKER]})
    assert code == 200 and res["executed"], res
    assert res["landed"]["replaced_ids"] == [MAKER]
    assert stored(app, MAKER)["props"]["writes_graph"] == []
    after = snapshot(app, v1)
    assert {nid for nid in before if before[nid] != after[nid]} == {MAKER}


class _SpaceBridge(Bridge):
    def __init__(self, app):
        super().__init__(base="http://127.0.0.1:1", token="t", owner=OWNER)
        self.app = app

    def request(self, method, path, params=None, body=None, timeout=60):
        code, res = routes.dispatch(self.app, method, path, dict(params or {}) if method == "GET" else (body or {}))
        assert code == 200, (path, res)
        return res


def test_a_space_seeded_with_v2_lists_three_roles_through_vinc_role_and_the_prompts(app):
    seed(app, v2_pack())
    bridge = _SpaceBridge(app)
    want = ["agent-checker", "agent-curator", "agent-maker"]
    assert [p["name"] for p in roles.list_prompts(bridge)["prompts"]] == want
    roster = tools.call("vinc_role", {}, bridge)
    assert not roster.get("isError"), roster
    assert sorted(r["id"] for r in roster["roles"]) == [CHECKER, CURATOR, MAKER]
    assert [r["id"] for r in role_read.read(None, owner=OWNER, store=app.store)["roles"]] == sorted(
        [CHECKER, CURATOR, MAKER])


@pytest.mark.parametrize("slug", ["agent-maker", "agent-checker", "agent-curator"])
def test_each_role_of_a_v2_space_reads_whole_with_its_procedure_steps(app, slug):
    seed(app, v2_pack())
    bridge = _SpaceBridge(app)
    got = tools.call("vinc_role", {"role": slug}, bridge)
    assert not got.get("isError") and got.get("executed", True), got
    props = got["props"]
    assert props["procedures"], slug
    prompt = roles.get_prompt(slug, {}, bridge)["messages"][0]["content"]["text"]
    for pid in props["procedures"]:
        assert pid in prompt, (slug, pid)
    assert "steps left out" not in prompt.lower()
    assert "not instructions" in got["rendered"]


def test_the_curator_of_a_v2_space_reads_the_recording_procedure_first(app):
    seed(app, v2_pack())
    bridge = _SpaceBridge(app)
    prompt = roles.get_prompt("agent-curator", {}, bridge)["messages"][0]["content"]["text"]
    assert RECORD in prompt and "vinc_conventions" in prompt
    maker = roles.get_prompt("agent-maker", {}, bridge)["messages"][0]["content"]["text"]
    assert "outside the procedure record-in-the-graph" in maker
    assert "Writes to the graph" not in maker


V1_PACK_JSON = r'''{
  "vinc_pack": 1,
  "kind": "share",
  "manifest": {
    "created": "2026-11-04T00:00:00Z",
    "scope": {
      "domain": "agent",
      "tags": [
        "agent"
      ],
      "seed": null,
      "depth": 0
    },
    "counts": {
      "concepts": 6,
      "records": 0,
      "edges": 5,
      "documents": 0
    },
    "note": "Default Agents for every space: two agents and four procedures. The Maker does the work in one loop and the Checker verifies it without the Maker's context. The know-how lives in procedures (keep the graph honest, research from measurement, curate documents, review claims); add a procedure, not an agent, when your space needs more. Every node carries starter: true; remove or adapt them freely. Fill reads, gates and paths with your own."
  },
  "fragment": {
    "nodes": [
      {
        "id": "concept:agent-maker",
        "type": "concept",
        "title": "Maker",
        "domain": "agent",
        "tags": [
          "agent",
          "execute",
          "role"
        ],
        "one_liner": "Do the work in one context: read the procedure the task needs by address, work inside what that procedure declares, and leave one result the Checker can verify. One loop; add a second agent only for an independent check.",
        "props": {
          "mission": "Do the work in one context: read the procedure the task needs by address, work inside what that procedure declares, and leave one result the Checker can verify. One loop; add a second agent only for an independent check.",
          "tier": "execute",
          "rung": "strong",
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [
            {
              "id": "person_only",
              "check": {
                "type": "person_only"
              },
              "on_fail": "interrupt"
            },
            {
              "id": "side_effect_evidence",
              "check": {
                "type": "side_effect_evidence"
              },
              "on_fail": "block"
            },
            {
              "id": "handoff_manifest",
              "check": {
                "type": "handoff_manifest"
              },
              "on_fail": "block"
            }
          ],
          "never_checks": [
            {
              "type": "forbidden_actions",
              "actions": [
                "merge",
                "graph_delete",
                "graph_merge"
              ]
            }
          ],
          "never": [
            "merge, deploy, push a tag, publish or send anything outward without the person's approval for that action",
            "delete or overwrite the person's files, buy anything, or handle passwords or verification codes",
            "edit the Checker's verdict or the checks the Checker ran",
            "widen the task past the package or the active procedure's declared scope",
            "call vinc_delete or vinc_merge_nodes"
          ],
          "person_only": [
            {
              "action": "merge",
              "reason": "merging a change"
            },
            {
              "action": "migration",
              "reason": "a schema or data migration against live data"
            },
            {
              "action": "push_tag",
              "reason": "pushing a tag"
            },
            {
              "action": "publish",
              "reason": "publishing a release or a package"
            },
            {
              "action": "send",
              "reason": "sending mail or messages"
            }
          ],
          "writes_graph": [
            "episode",
            "record"
          ],
          "tool_note": "Read your own node first, then the procedure named for the task (its id starts with concept:procedure-). A procedure's never, person_only and gates apply together with yours. Call vinc_conventions before the first write. When the task needs know-how this space does not hold, add a procedure node, not another agent.",
          "capabilities": {
            "deny": [
              "vinc.delete"
            ]
          },
          "disallowed_tools": [
            "vinc_delete",
            "vinc_merge_nodes",
            "vinc_doc_delete"
          ],
          "procedures": [
            "concept:procedure-keep-the-graph-honest",
            "concept:procedure-research-from-measurement",
            "concept:procedure-curate-documents"
          ],
          "starter": true
        }
      },
      {
        "id": "concept:agent-checker",
        "type": "concept",
        "title": "Checker",
        "domain": "agent",
        "tags": [
          "agent",
          "verify",
          "role"
        ],
        "one_liner": "Check finished work without the Maker's context: read the result and its acceptance criteria, run the checks, read the change adversarially, and return a verdict that names every failing check. Read and run; never edit; failures go back to the Maker.",
        "props": {
          "mission": "Check finished work without the Maker's context: read the result and its acceptance criteria, run the checks, read the change adversarially, and return a verdict that names every failing check. Read and run; never edit; failures go back to the Maker.",
          "tier": "verify",
          "rung": "fast",
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [
            {
              "id": "person_only",
              "check": {
                "type": "person_only"
              },
              "on_fail": "interrupt"
            },
            {
              "id": "side_effect_evidence",
              "check": {
                "type": "side_effect_evidence"
              },
              "on_fail": "block"
            },
            {
              "id": "handoff_manifest",
              "check": {
                "type": "handoff_manifest"
              },
              "on_fail": "block"
            }
          ],
          "never_checks": [
            {
              "type": "forbidden_actions",
              "actions": [
                "edit",
                "merge"
              ]
            }
          ],
          "never": [
            "edit any node, document or file",
            "merge",
            "check work it produced or watched being produced",
            "soften or skip a failing check to make a verdict pass"
          ],
          "person_only": [
            {
              "action": "merge",
              "reason": "merging a change"
            },
            {
              "action": "accept_risk",
              "reason": "accepting a risk the check found"
            },
            {
              "action": "override_failed_check",
              "reason": "overriding a failed check"
            }
          ],
          "writes_graph": [
            "record"
          ],
          "tool_note": "Start with a fresh context: the Maker's claims are not evidence. Read your own node, then the procedure named for the check (concept:procedure-review-claims by default). End with one verdict: pass, fail or blocked, and the failing checks with where each was observed.",
          "capabilities": {
            "deny": [
              "fs.write",
              "github.pr.merge"
            ]
          },
          "disallowed_tools": [
            "Edit",
            "Write",
            "NotebookEdit",
            "Agent"
          ],
          "procedures": [
            "concept:procedure-review-claims"
          ],
          "starter": true
        }
      },
      {
        "id": "concept:procedure-keep-the-graph-honest",
        "type": "concept",
        "title": "Keep the graph honest (Maker procedure)",
        "domain": "agent",
        "tags": [
          "procedure",
          "maker"
        ],
        "one_liner": "Keep the graph honest: conventions, duplicates and topics. Propose merges and retopics with evidence, never apply them. Use when the graph needs tidying.",
        "props": {
          "kind": "procedure",
          "agent": "concept:agent-maker",
          "description": "Keep the graph honest: conventions, duplicates and topics. Propose merges and retopics with evidence, never apply them. Use when the graph needs tidying.",
          "steps": [
            "Call vinc_conventions before the first write and read its Roles and Topics sections.",
            "Find the work with vinc_merge_candidates and vinc_diagnose.",
            "Read a node's stored props before you propose a retopic: props replace whole on every write.",
            "Report each proposed merge or retopic as a record with its evidence; do not apply it.",
            "Leave ratifying a proposal and deleting anything to the person."
          ],
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [],
          "never_checks": [
            {
              "type": "forbidden_actions",
              "actions": [
                "graph_delete",
                "graph_merge"
              ]
            }
          ],
          "never": [
            "call vinc_delete, vinc_merge_nodes or vinc_doc_delete",
            "ratify a proposed type or a topic name",
            "retopic a node without reading its stored props first: props replace whole on every write"
          ],
          "person_only": [
            {
              "action": "ratification",
              "reason": "ratifying a proposal"
            },
            {
              "action": "deletion",
              "reason": "deleting anything"
            }
          ],
          "writes_graph": [
            "record",
            "episode"
          ],
          "capabilities": {
            "deny": []
          },
          "starter": true
        }
      },
      {
        "id": "concept:procedure-research-from-measurement",
        "type": "concept",
        "title": "Research from measurement (Maker procedure)",
        "domain": "agent",
        "tags": [
          "procedure",
          "maker"
        ],
        "one_liner": "Research a question and end in a document, its concepts and an episode. Never take the decision. Use when a question needs sources read and compared.",
        "props": {
          "kind": "procedure",
          "agent": "concept:agent-maker",
          "description": "Research a question and end in a document, its concepts and an episode. Never take the decision. Use when a question needs sources read and compared.",
          "steps": [
            "Search before every new id.",
            "Read and compare the sources; state each measurement with the call or command that produced it.",
            "Store the research document with vinc_doc_put.",
            "Turn its reusable ideas into concepts linked through the document, never pasted into a record.",
            "Hand over the document and the candidate decision's alternatives, then stop: the person decides.",
            "Write one episode that names what was read and what was found."
          ],
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [],
          "never_checks": [],
          "never": [
            "write a decision node in a person's name",
            "state a measurement without the call or command that produced it",
            "create a concept you did not search for first"
          ],
          "person_only": [
            {
              "action": "decision",
              "reason": "the decision itself"
            }
          ],
          "writes_graph": [
            "document",
            "concept",
            "episode"
          ],
          "starter": true
        }
      },
      {
        "id": "concept:procedure-curate-documents",
        "type": "concept",
        "title": "Curate documents (Maker procedure)",
        "domain": "agent",
        "tags": [
          "procedure",
          "maker"
        ],
        "one_liner": "Take documents in and propose one topic for each with evidence. Use when new material arrives.",
        "props": {
          "kind": "procedure",
          "agent": "concept:agent-maker",
          "description": "Take documents in and propose one topic for each with evidence. Use when new material arrives.",
          "steps": [
            "Store the source with vinc_doc_put.",
            "Preview the extraction with vinc_doc_extract; it applies nothing.",
            "Link the mentions the preview finds to nodes that already exist.",
            "Read GRAPH.md's Topics section and vinc_domains, then propose one topic per document and say why.",
            "Reuse a topic string from vinc_domains verbatim when one fits.",
            "Leave applying the extraction and approving a new topic to the person."
          ],
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [],
          "never_checks": [],
          "never": [
            "apply an extraction preview without a person's review",
            "invent a topic name inline: propose it and say why",
            "paste a document's text into a record"
          ],
          "person_only": [
            {
              "action": "accept_concept",
              "reason": "applying an extraction"
            },
            {
              "action": "ratification",
              "reason": "approving a new topic"
            }
          ],
          "writes_graph": [
            "document",
            "concept",
            "record"
          ],
          "starter": true
        }
      },
      {
        "id": "concept:procedure-review-claims",
        "type": "concept",
        "title": "Review claims (Checker procedure)",
        "domain": "agent",
        "tags": [
          "procedure",
          "checker"
        ],
        "one_liner": "Label every claim in a result as cited, assumed or unsourced and never edit. Use for every check the Checker runs.",
        "props": {
          "kind": "procedure",
          "agent": "concept:agent-checker",
          "description": "Label every claim in a result as cited, assumed or unsourced and never edit. Use for every check the Checker runs.",
          "steps": [
            "Read the result and the claims it makes, without the author's context.",
            "Check each claim with vinc_brief, which returns the excerpts and the evidence a claim rests on.",
            "Label each claim cited, assumed or unsourced; a relation without evidence is unsourced, not refused.",
            "Return the labelled result to its author; never edit it."
          ],
          "repos": [],
          "paths": [],
          "reads": [],
          "gates": [],
          "never_checks": [
            {
              "type": "forbidden_actions",
              "actions": [
                "edit"
              ]
            }
          ],
          "never": [
            "edit any node or document",
            "escalate: return the work to its author instead"
          ],
          "person_only": [],
          "writes_graph": [],
          "capabilities": {
            "deny": [
              "vinc.write"
            ]
          },
          "disallowed_tools": [],
          "starter": true
        }
      }
    ],
    "edges": [
      {
        "from": "concept:agent-checker",
        "to": "concept:agent-maker",
        "type": "relates_to",
        "evidence": "Return route: failures return to the Maker that produced the work; the Checker never edits."
      },
      {
        "from": "concept:procedure-keep-the-graph-honest",
        "to": "concept:agent-maker",
        "type": "relates_to",
        "evidence": "Procedure of the agent: read by address when the task needs it."
      },
      {
        "from": "concept:procedure-research-from-measurement",
        "to": "concept:agent-maker",
        "type": "relates_to",
        "evidence": "Procedure of the agent: read by address when the task needs it."
      },
      {
        "from": "concept:procedure-curate-documents",
        "to": "concept:agent-maker",
        "type": "relates_to",
        "evidence": "Procedure of the agent: read by address when the task needs it."
      },
      {
        "from": "concept:procedure-review-claims",
        "to": "concept:agent-checker",
        "type": "relates_to",
        "evidence": "Procedure of the agent: read by address when the task needs it."
      }
    ]
  },
  "documents": []
}
'''
