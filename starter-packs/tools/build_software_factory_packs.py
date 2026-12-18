# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from api import packfile  # noqa: E402

OUT_DIR = ROOT / "starter-packs" / "agents"
PR_REVIEWER_PATH = OUT_DIR / "anti-slop-pr-reviewer.vincpack"
SOFTWARE_FACTORY_PATH = OUT_DIR / "anti-slop-software-factory.vincpack"
CREATED_AT = "2026-12-18T00:00:00Z"
PACK_SOURCE = "Vinc official pack v1"
VALID_FROM = "2026-12-13"
PROPS_MAX_BYTES = 2048

FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("fh_cli", re.compile(r"\bfh\b", re.IGNORECASE)),
    ("fh_state", re.compile(r"\.local/state/fh", re.IGNORECASE)),
    ("defect_cover", re.compile(r"defect_cover\.py", re.IGNORECASE)),
    ("merge_chain", re.compile(r"merge_chain\.py", re.IGNORECASE)),
    ("home_tilde_dev", re.compile(r"~/dev/")),
    ("home_abs", re.compile(r"/home/")),
    ("lbug_ext", re.compile(r"VINC_LBUG_EXT_DIR")),
    ("weg", re.compile(r"\bweg\b", re.IGNORECASE)),
    ("peele", re.compile(r"\bpeele\b", re.IGNORECASE)),
    ("key_agent", re.compile(r"\bKey\b")),
    ("maru", re.compile(r"\bmaru\b", re.IGNORECASE)),
    ("vin_issue", re.compile(r"VIN-\d+")),
    ("decisis", re.compile(r"\bdecisis\b", re.IGNORECASE)),
    ("genius", re.compile(r"\bgenius\b", re.IGNORECASE)),
    ("skill_node", re.compile(r"\bskill\s+nodes?\b", re.IGNORECASE)),
    ("vinclog", re.compile(r"\bvinclog\b", re.IGNORECASE)),
    ("em_dash", re.compile(r"\u2014")),
)

CORE_GATES = [
    {"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
    {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "block"},
    {"id": "handoff_manifest", "check": {"type": "handoff_manifest"}, "on_fail": "block"},
]


def _role(
    nid: str,
    title: str,
    tier: str,
    rung: str,
    mission: str,
    procedures: list[str],
    deny: list[str],
    forbidden: list[str],
    never: list[str],
    person_only: list[dict[str, str]],
    budget: dict[str, int],
    *,
    writes_graph: list[str] | None = None,
    extra: dict | None = None,
) -> dict:
    props = {
        "mission": mission,
        "tier": tier,
        "rung": rung,
        "repos": [],
        "paths": [],
        "reads": [],
        "gates": list(CORE_GATES),
        "never_checks": [{"type": "forbidden_actions", "actions": forbidden}],
        "never": never,
        "person_only": person_only,
        "writes_graph": list(writes_graph or []),
        "capabilities": {"deny": deny},
        "budget": budget,
        "procedures": procedures,
        "source": PACK_SOURCE,
    }
    if extra:
        props.update(extra)
    return {
        "id": nid,
        "type": "concept",
        "title": title,
        "domain": "agent/roles",
        "tags": ["agent", tier, "role"],
        "one_liner": mission,
        "props": props,
    }


def _procedure(
    nid: str,
    title: str,
    agent_id: str,
    tag_role: str,
    description: str,
    steps: list[str],
    *,
    writes_graph: list[str] | None = None,
    writes: list[str] | None = None,
    inputs: list[str] | None = None,
    surfaces: list[dict] | None = None,
    output: dict | str | None = None,
    ends_when: str | None = None,
    extra: dict | None = None,
) -> dict:
    props: dict = {
        "kind": "procedure",
        "agent": agent_id,
        "description": description,
        "steps": steps,
        "repos": [],
        "paths": [],
        "reads": [],
        "gates": [],
        "never_checks": [],
        "never": [],
        "person_only": [],
        "writes_graph": list(writes_graph or []),
        "source": PACK_SOURCE,
    }
    if writes is not None:
        props["writes"] = writes
    if inputs is not None:
        props["inputs"] = inputs
    if surfaces is not None:
        props["surfaces"] = surfaces
    if output is not None:
        props["output"] = output
    if ends_when is not None:
        props["ends_when"] = ends_when
    if extra:
        props.update(extra)
    return {
        "id": nid,
        "type": "concept",
        "title": title,
        "domain": "agent/procedures",
        "tags": ["procedure", tag_role],
        "one_liner": description,
        "props": props,
    }


def _principle(
    nid: str,
    title: str,
    one_liner: str,
    applies_when: str,
    category: str,
    *,
    extra: dict | None = None,
) -> dict:
    props: dict = {
        "applies_when": applies_when,
        "category": category,
        "source": PACK_SOURCE,
    }
    if extra:
        props.update(extra)
    return {
        "id": nid,
        "type": "concept",
        "title": title,
        "domain": "agent/principles",
        "tags": ["principle"],
        "one_liner": one_liner,
        "props": props,
    }


def _decision(
    nid: str,
    title: str,
    domain: str,
    tags: list[str],
    statement: str,
    why: str,
    *,
    rule: dict | None = None,
    policy: str | None = None,
) -> dict:
    props: dict = {
        "decided_by": "owner",
        "valid_from": VALID_FROM,
        "statement": statement,
        "why": why,
        "source": PACK_SOURCE,
    }
    if policy is not None:
        props["kind"] = "policy"
        props["policy"] = policy
    if rule is not None:
        props["rule"] = rule
    return {
        "id": nid,
        "type": "decision",
        "title": title,
        "domain": domain,
        "tags": tags,
        "props": props,
    }


def _one_way_door_policy() -> dict:
    return _decision(
        "decision:policy-a-person-reviews-only-changes-that-cannot-be-undone",
        "Policy: a person reviews only changes that cannot be undone (one-way doors); reversible changes rely on CI, automated gates, and verification",
        "governance/policies",
        ["policy", "agent"],
        "Human review is triggered by irreversibility. A person reviews a change only when reverting it cannot undo its effects (a one-way door), such as mass emails, live data migrations, or irreversible deploys. Reversible two-way-door changes rely on CI, automated gates, and independent review. Each pull request declares 'Merge danger: one-way' or 'Merge danger: two-way'.",
        "Focusing human attention on irreversible one-way-door changes removes review bottlenecks without lowering safety.",
        policy="a-person-reviews-only-changes-that-cannot-be-undone",
        rule={
            "ask_first": ["merge", "deploy", "migration", "publish", "push_tag", "send"],
            "require": [
                {"id": "person_only", "check": {"type": "person_only"}, "on_fail": "interrupt"},
            ],
        },
    )


def build_pr_reviewer_pack() -> dict:
    nodes = [
        _role(
            "concept:agent-pr-reviewer",
            "PR Reviewer",
            "verify",
            "strong",
            "Reviews a pull request against its acceptance criteria and repository gates, failing only for a violated acceptance row or a diff-introduced defect backed by a reproduction.",
            ["concept:procedure-review-a-pull-request"],
            ["fs.write", "github.pr.merge", "vinc.delete", "vinc.write"],
            ["edit", "merge", "graph_delete", "graph_merge"],
            [
                "edit any file, node, or document",
                "merge a pull request or push to main",
                "write directly to the graph (hand proposed writes to the Curator in a record block)",
                "fail a pull request for style opinions not stated in the acceptance criteria or gates",
                "soften or skip a failing gate to make a verdict pass",
                "call vinc_delete, vinc_merge_nodes, or vinc_doc_delete",
            ],
            [
                {"action": "merge", "reason": "a person merges a pull request"},
                {"action": "accept_risk", "reason": "a person accepts an identified risk"},
                {"action": "override_failed_check", "reason": "a person overrides a failed check"},
            ],
            {"model_calls": 30},
            extra={
                "ends_when": "a structured pass or fail review verdict with reproductions is returned",
                "output": {
                    "kind": "verdict",
                    "says": "Return pass or fail naming any violated acceptance row or reproduced diff defect.",
                },
                "tool_note": "Start with fresh context and treat author claims as unverified. Read your role and concept:procedure-review-a-pull-request before reading the diff.",
            },
        ),
        _procedure(
            "concept:procedure-review-a-pull-request",
            "Review a pull request",
            "concept:agent-pr-reviewer",
            "pr-reviewer",
            "Inspect a pull request diff, acceptance criteria, and CI checks; fail only for a violated requirement or a reproduced defect.",
            [
                "Read the issue acceptance rows and the full pull request diff against the base branch.",
                "Verify repository CI and gate checks passed on the head commit without re-running passing CI blindly.",
                "Run targeted tests or reproductions for every changed behavior and boundary condition.",
                "Check whether the PR body declares reversibility ('Merge danger: one-way' or 'Merge danger: two-way').",
                "Fail only for a violated acceptance row or a diff-introduced defect shown by a failing test or reproduction.",
                "Return pass or fail with file, line, and reproduction; put optional improvements in non-blocking notes.",
            ],
            inputs=[
                "the pull request diff and head commit",
                "the issue acceptance criteria",
                "the repository CI status",
            ],
            surfaces=[
                {
                    "kind": "repository",
                    "name": "pull_request",
                    "location": "target pull request branch and diff",
                    "access": "read",
                    "check": "repository CI and test suite",
                }
            ],
            output={
                "kind": "verdict",
                "says": "pass or fail with violated acceptance rows, reproduced defects, and non-blocking notes",
            },
            ends_when="the review verdict and defect list are returned",
        ),
        _one_way_door_policy(),
    ]
    edges = [
        {
            "from": "concept:procedure-review-a-pull-request",
            "to": "concept:agent-pr-reviewer",
            "type": "relates_to",
            "evidence": "Review a pull request is the primary procedure executed by PR Reviewer.",
        },
        {
            "from": "decision:policy-a-person-reviews-only-changes-that-cannot-be-undone",
            "to": "concept:procedure-review-a-pull-request",
            "type": "about",
            "evidence": "Pull request review checks the PR's one-way vs two-way merge danger declaration.",
        },
    ]
    return {
        "vinc_pack": 1,
        "kind": "share",
        "manifest": {
            "pack_id": "anti-slop-pr-reviewer",
            "title": "Anti-Slop PR Reviewer Starter Pack",
            "created": CREATED_AT,
            "tier": "free",
            "vertical": "dev",
            "price_usd_cents": 0,
            "license": "CC-BY-4.0",
            "scope": {"domain": "agent", "tags": [], "seed": None, "depth": None, "ids": len(nodes)},
            "counts": {
                "concepts": sum(1 for n in nodes if n["type"] == "concept"),
                "decisions": sum(1 for n in nodes if n["type"] == "decision"),
                "records": 0,
                "edges": len(edges),
                "documents": 0,
            },
            "note": "Anti-Slop PR Reviewer Starter Pack: one read-only verify role, one pull request review procedure, and the one-way-door human review policy.",
        },
        "fragment": {"nodes": nodes, "edges": edges},
    }


def build_software_factory_pack() -> dict:
    nodes = [
        _role(
            "concept:agent-maker",
            "Maker",
            "execute",
            "strong",
            "Takes one package from issue and acceptance rows to a verified draft pull request in an isolated worktree.",
            [
                "concept:procedure-investigate-a-spec",
                "concept:procedure-build-a-package",
                "concept:procedure-hunt-a-hard-bug",
            ],
            ["vinc.write", "vinc.delete", "github.pr.merge"],
            ["merge", "graph_delete", "graph_merge"],
            [
                "write directly to the graph (use a fenced record block)",
                "push to main, force push, or tag a release",
                "edit main directly instead of an isolated worktree",
                "merge a pull request or bypass failing checks",
                "widen scope past the package",
                "call vinc_delete, vinc_merge_nodes, or vinc_doc_delete",
            ],
            [
                {"action": "merge", "reason": "person merges pull requests"},
                {"action": "migration", "reason": "person approves live data migrations"},
                {"action": "push_tag", "reason": "person pushes release tags"},
                {"action": "publish", "reason": "person publishes packages"},
                {"action": "send", "reason": "person sends external alerts"},
            ],
            {"model_calls": 50},
            extra={
                "ends_when": "its draft pull request opens with green local checks",
                "output": "End with a fenced record block when proposing Curator graph updates.",
                "claim_note": "On L packages, cite each applied principle in the PR body with the decision it changed.",
            },
        ),
        _role(
            "concept:agent-checker",
            "Checker",
            "verify",
            "strong",
            "Verifies a package against acceptance rows, fails only on violated rows or diff defects, and fixes failed packages in an isolated fix worktree.",
            [
                "concept:procedure-check-a-spec",
                "concept:procedure-review-acceptance",
            ],
            ["agent.delegate", "github.pr.merge", "vinc.delete", "vinc.write"],
            ["merge", "graph_delete", "graph_merge"],
            [
                "write directly to the graph (use a fenced record block)",
                "push to main or tag a release",
                "edit outside an isolated fix worktree",
                "merge a PR or check work it produced itself",
                "add unstated criteria or soften failing checks",
            ],
            [
                {"action": "merge", "reason": "person merges pull requests"},
                {"action": "accept_risk", "reason": "person accepts identified risks"},
                {"action": "token_rotation", "reason": "person rotates credentials"},
                {"action": "signing_key_custody", "reason": "person manages signing keys"},
                {"action": "override_failed_check", "reason": "person overrides failed checks"},
            ],
            {"model_calls": 40},
            extra={
                "fix_rule": "Never return failed packages to Maker; fix failed rows in an isolated fix worktree.",
                "output": {
                    "kind": "verdict",
                    "says": "End with a fenced review block and optional fenced record block.",
                },
                "verify": "Fail L PRs that cite a principle without naming the decision it changed.",
            },
        ),
        _role(
            "concept:agent-curator",
            "Curator",
            "knowledge",
            "fast",
            "Writes every node, edge, and document in the team graph: searches first, follows vinc_conventions, requires a source for every write, and reads each write back.",
            [
                "concept:procedure-record-a-code-claim",
                "concept:procedure-record-in-the-graph",
                "concept:procedure-store-a-spec-document",
            ],
            ["fs.write", "github.pr.merge", "vinc.community.write", "vinc.community.moderate", "vinc.delete"],
            ["edit", "graph_delete", "graph_merge"],
            [
                "write any node, edge, or document without a source",
                "write a Decision that a person did not make",
                "copy a node or document from another space without attribution",
                "edit repository code or merge a pull request",
                "leave a newly created Concept disconnected as an orphan component",
            ],
            [
                {"action": "ratification", "reason": "a person ratifies a proposal, type, or topic"},
                {"action": "deletion", "reason": "a person approves deleting or superseding a claim"},
            ],
            {"model_calls": 20},
            writes_graph=["document", "concept", "record", "episode", "decision"],
            extra={
                "tool_note": "Search with vinc_search before creating any id, reuse existing topics from vinc_domains, and route operational logs to the current team space by default (or a separate log space if configured).",
            },
        ),
        _procedure(
            "concept:procedure-investigate-a-spec",
            "Investigate a spec",
            "concept:agent-maker",
            "maker",
            "Research a package before building: check issue claims against main and the graph, write a numbered-row spec, and hand it to Checker without changing code.",
            [
                "Read the issue, every node it cites (vinc_node), and path decisions governing target files (vinc_decide_paths).",
                "Verify every factual claim in the issue against main and the graph, noting mismatches with evidence.",
                "Draft a spec with current state (repo:path#symbol), design, numbered acceptance rows, verification commands, risk class, and size.",
                "Change no repository code and open no pull request; the investigation ends with the spec.",
                "Hand the spec to concept:procedure-check-a-spec; once passed, Curator stores it via concept:procedure-store-a-spec-document.",
            ],
            writes_graph=[],
            writes=[],
        ),
        _procedure(
            "concept:procedure-check-a-spec",
            "Check a spec",
            "concept:agent-checker",
            "checker",
            "Verify a spec against its issue, the graph, and the code at the named commit, returning pass or fail with a spec review block.",
            [
                "Read the spec and its issue.",
                "Read every cited graph node id; any missing id is a defect.",
                "Verify every code reference at the commit the spec names; a missing or inaccurate reference is a defect.",
                "Confirm each acceptance row names a command or test whose output decides pass or fail.",
                "Verify risk class and size against decision:policy-route-work-by-size-and-risk.",
                "Do not add unrequested requirements; return pass or fail with a spec review block.",
            ],
            writes_graph=[],
            writes=[],
        ),
        _procedure(
            "concept:procedure-build-a-package",
            "Build a package",
            "concept:agent-maker",
            "maker",
            "Implement one package on one branch in an isolated worktree and open one draft pull request after local CI checks pass.",
            [
                "Work one package on one branch inside an isolated worktree branched from fresh main.",
                "Check governing path decisions (vinc_decide_paths) before editing; stop and ask the owner if a policy conflicts.",
                "Write no unrequested comments or docstrings beyond machine pragmas.",
                "Run the project standard CI and check commands locally before opening the pull request.",
                "Keep one package assigned to one Maker and open one draft pull request.",
                "Declare 'Merge danger: one-way' or 'Merge danger: two-way' and a short change diagram in the PR body.",
            ],
            writes_graph=[],
            writes=["code", "tests"],
            extra={
                "read_budget": {"kb": 12, "nodes": 40},
                "test_command": "run the project standard CI and test command",
            },
        ),
        _procedure(
            "concept:procedure-hunt-a-hard-bug",
            "Hunt a hard bug",
            "concept:agent-maker",
            "maker",
            "Reproduce the bug first, re-check starting assumptions against logs, bisect to one root cause, write a failing regression test, then fix and verify.",
            [
                "Reproduce first with an exact command or test; if it cannot be reproduced, report that and stop.",
                "Re-check every starting claim in the issue against logs, run history, and records.",
                "Bisect commits or halve inputs until one change or input isolates the root cause.",
                "Write a regression test first and observe it fail on the unfixed code.",
                "Implement the minimal fix, verify the regression test and full suite pass, and report every disproven assumption.",
            ],
            writes_graph=[],
            writes=["none"],
        ),
        _procedure(
            "concept:procedure-review-acceptance",
            "Review acceptance",
            "concept:agent-checker",
            "checker",
            "Read the numbered acceptance rows and the diff, verify needed checks, and return pass or fix defects in an isolated fix worktree.",
            [
                "Read the numbered acceptance rows and the full PR diff.",
                "Inspect CI status on head and run only the checks needed to verify acceptance rows.",
                "Return pass, or show each defect with a concrete reproduction or failing test.",
                "On fail, fix defects in an isolated fix/ worktree with a covering test and let CI (and a fresh session for high-risk diffs) verify.",
                "Check coding standards through repository gates; log repeated review notes so they become automated gates.",
            ],
            writes_graph=[],
            writes=[],
            extra={"read_budget": {"kb": 12, "nodes": 40}},
        ),
        _procedure(
            "concept:procedure-record-a-code-claim",
            "Record a code claim",
            "concept:agent-curator",
            "curator",
            "Write verifiable code claims using props.subject_path on Records and Decisions, props.code_ref on Concepts, and Vinc-Node commit trailers.",
            [
                "Keep source files free of graph node ids and unrequested comments.",
                "Store props.code_ref as repo:path or repo:path#symbol on Concepts about code.",
                "Store props.subject_path as repo:path (or directory prefix ending in '/') on governing Records and Decisions.",
                "Reference governing decisions from commits using a Vinc-Node: decision:<id> trailer.",
                "Keep node props compact under 2 KB, storing long prose in documents and recording measured_at and measured_ref.",
            ],
            writes_graph=["record", "decision", "concept"],
            writes=["props.subject_path on Records and Decisions", "props.code_ref on Concepts"],
        ),
        _procedure(
            "concept:procedure-record-in-the-graph",
            "Record in the graph",
            "concept:agent-curator",
            "curator",
            "Turn report record blocks into sourced graph nodes and connected edges matching vinc_conventions, then verify with vinc_diagnose and read-back.",
            [
                "Read vinc_conventions first and follow its rules for ids, topics, decisions, and temporal validity.",
                "Search with vinc_search before creating any id and compare existing nodes to avoid duplicates or collisions.",
                "Connect every new Concept to an existing node with an evidenced edge (relates_to, derives_from, inherits_from, or prerequisite_of).",
                "Pass a topic from vinc_domains to vinc_doc_put and link governed Decisions to the document mirror via about edges.",
                "Set props.subject_path on governing Records or Decisions after package merges.",
                "Run vinc_diagnose and read back every written id to confirm zero orphans and zero warnings.",
            ],
            writes_graph=["concept", "decision", "record", "episode"],
            writes=["any curated team topic"],
            extra={"read_budget": {"kb": 12, "nodes": 40}},
        ),
        _procedure(
            "concept:procedure-store-a-spec-document",
            "Store a spec document",
            "concept:agent-curator",
            "curator",
            "Store an approved spec as a graph document with its mirror linked to the decisions and concepts it governs.",
            [
                "Store only specs that passed concept:procedure-check-a-spec, citing the issue and review verdict as source.",
                "Search for an earlier spec on the subject and add an evidenced supersedes edge if replacing one.",
                "Call vinc_doc_put with doc_id <top-level-topic>.<slug>, topic, and valid_from.",
                "Link governed Decisions to concept:doc.<doc_id> with about edges and link the mirror to the target Concept via relates_to.",
                "Run vinc_diagnose and read back the stored document and edges.",
            ],
            writes_graph=["document", "concept", "decision"],
            writes=["validated spec documents"],
        ),
        _decision(
            "decision:policy-route-work-by-size-and-risk",
            "Policy: route every package by size and risk class (S direct, M worker and CI, L or high-risk class gets an independent reviewer)",
            "governance/policies",
            ["policy", "agent"],
            "Before implementation starts, route each package by size and risk. S: direct session edit verified by CI. M: one Maker opens a draft PR verified by CI. L: one Maker and one Checker. High-risk classes (parsing or gate logic; security or external send; data, schema, or migration; cross-repository contract) always require an independent Checker review regardless of size. At most three packages run concurrently.",
            "Matching verification depth to blast radius keeps low-risk changes fast while catching subtle defects in high-risk paths.",
            policy="route-work-by-size-and-risk",
            rule={
                "route": {
                    "S": "direct by session with CI",
                    "M": "one Maker and CI",
                    "L": "one Maker and one Checker",
                    "risk_class": "Checker required for parsing_or_gate_logic, security_or_external_send, data_schema_or_migration, or cross_repo_contract",
                },
                "applies_to": ["concept:agent-maker", "concept:agent-checker"],
            },
        ),
        _decision(
            "decision:policy-review-scope-and-stop-rule",
            "Policy: Checker fails only for a violated acceptance row or reproduced diff defect; at most one full review and one fix re-check",
            "governance/policies",
            ["policy", "agent"],
            "A Checker may read the whole repository and run targeted tests, but fails a package only for a violated numbered acceptance row or a diff-introduced defect backed by a reproduction or failing test. Style observations stay non-blocking notes. At most one full review and one narrow re-check run per package; unresolvable failures escalate to the owner.",
            "Bounding review criteria and retry count prevents endless review churn and subjective blocking.",
            policy="review-scope-and-stop-rule",
            rule={
                "forbid": ["merge"],
                "require": [
                    {"id": "side_effect_evidence", "check": {"type": "side_effect_evidence"}, "on_fail": "block"},
                ],
                "applies_to": ["concept:procedure-review-acceptance"],
            },
        ),
        _decision(
            "decision:policy-checker-fixes-a-failed-package-itself-and-continues",
            "Policy: Checker fixes a failed package itself in an isolated fix worktree instead of bouncing it back to Maker",
            "governance/policies",
            ["policy", "agent"],
            "When a Checker fails a package, it does not return the package to the Maker. The Checker fixes the failed rows itself in an isolated fix worktree and adds a covering test; CI verifies the fix. For the four high-risk classes, a fresh Checker session inspects the fix diff once before merge.",
            "Direct reviewer fixes in an isolated copy eliminate Maker-Checker ping-pong and preserve defect context.",
            policy="checker-fixes-a-failed-package-itself-and-continues",
            rule={
                "forbid": ["merge", "deploy"],
                "ask_first": ["migration", "send"],
                "route": {
                    "failed_non_risk": "Checker fixes in isolated fix worktree and CI verifies",
                    "failed_risk_class": "Checker fixes in isolated fix worktree, CI runs, and a fresh Checker checks the fix diff once",
                },
                "applies_to": ["concept:agent-checker", "concept:procedure-review-acceptance"],
            },
        ),
        _one_way_door_policy(),
        _decision(
            "decision:policy-only-the-curator-writes-the-team-graph",
            "Policy: only the Curator writes to the shared team graph; other roles emit proposed writes in fenced record blocks",
            "governance/policies",
            ["policy", "agent"],
            "Every write to the shared team graph goes through the Curator (or session hooks for automated run telemetry). Builder and reviewer roles write nothing directly to the graph and instead emit proposed nodes and edges in a fenced record block at the end of their report; operational logs stay in the current team space by default or an optional separate log space if configured.",
            "Centralizing graph writes through one sourced curator prevents duplicate nodes, orphan components, and schema drift.",
            policy="only-the-curator-writes-the-team-graph",
            rule={
                "forbid": ["graph_delete", "graph_merge"],
                "capabilities": {
                    "deny": ["vinc.delete", "vinc.community.write", "vinc.community.moderate"],
                },
                "applies_to": ["concept:agent-curator", "concept:procedure-record-in-the-graph"],
            },
        ),
        _principle(
            "concept:principle-prove-it-works",
            "Prove It Works",
            "Verify against the real artifact, not a proxy, self-report, or compilation alone; script the check when possible.",
            "After completing a task, before declaring done.",
            "verification",
        ),
        _principle(
            "concept:principle-sequence-work-into-verifiable-units",
            "Sequence work into verifiable units",
            "Break work into small units that each end in a checkable state, verify each before the next, and stack delivery so it proves itself.",
            "Multi-step work such as sweeps, migrations, or runs of edits, and when stacking commits and PRs.",
            "verification",
        ),
        _principle(
            "concept:principle-build-the-lever",
            "Build the Lever",
            "When work is not trivial, build the script, generator, or check that performs or proves it so reviewers can rerun the artifact.",
            "Any non-trivial work: repeatable edits, migrations, analyses, or checks.",
            "core",
            extra={"test": "If cited on non-trivial work, the diff contains a reusable script, generator, or automated check."},
        ),
        _principle(
            "concept:principle-test-behavior-not-implementation",
            "Test Behavior, Not Implementation",
            "Assert what callers observe so tests fail when behavior breaks and survive internal refactors.",
            "Whenever writing, updating, or reviewing a test.",
            "verification",
            extra={
                "false_test_types": [
                    "Re-asserting constants defined by the module under test.",
                    "Pinning internal structure, private names, or source text instead of observable behavior.",
                    "Over-mocking so the test passes even when real behavior breaks.",
                ],
                "test": "Break the behavior: does the test fail? Refactor internals keeping behavior: does it still pass?",
            },
        ),
        _principle(
            "concept:principle-fix-root-causes",
            "Fix Root Causes",
            "Fix the first place the system went wrong, not where the symptom surfaced; a guard is a fix only for a legitimate state.",
            "Debugging.",
            "verification",
            extra={"test": "If a workaround needs a paragraph of justification, fix the upstream cause instead."},
        ),
        _principle(
            "concept:principle-encode-lessons-in-structure",
            "Encode Lessons in Structure",
            "Turn a repeated instruction or review correction into a lint, flag, runtime check, or gate script instead of more prose.",
            "When writing the same instruction a second time or spotting a recurring review note.",
            "meta",
            extra={"coding_standards": "Enforce standards via automated gates and reviewer checks; promote repeated review notes into gates."},
        ),
        _principle(
            "concept:principle-guard-the-context-window",
            "Guard the Context Window",
            "Route bulk exploration to subagents and keep concise summaries, not raw payloads, in the main context; size phases and cap scope.",
            "When context fills with large outputs, long files, repeated reads, or wide fan-out planning.",
            "delegation",
        ),
        _principle(
            "concept:principle-subtract-before-you-add",
            "Subtract Before You Add",
            "Remove dead code, redundant validators, and stubs first, then build on the simpler base.",
            "Sequencing an addition, refactor, or rewrite.",
            "core",
        ),
        _decision(
            "decision:every-package-applies-its-triggered-principles",
            "Every package applies Prove It Works, Sequence work into verifiable units, Build the Lever, Test Behavior Not Implementation, Fix Root Causes, and Encode Lessons in Structure",
            "agent/principles",
            ["principle"],
            "Every package triggers concept:principle-prove-it-works, concept:principle-sequence-work-into-verifiable-units, concept:principle-build-the-lever, concept:principle-test-behavior-not-implementation, concept:principle-fix-root-causes, and concept:principle-encode-lessons-in-structure; context-window and subtraction principles apply whenever their applies_when condition matches.",
            "Fixing the baseline set of engineering principles per package turns abstract guidance into concrete steps during Build a package.",
        ),
        _decision(
            "decision:roles-name-applied-principles-with-the-decision-each-changed",
            "On an L package the Maker names applied principles with the decision each changed, and the Checker fails a citation with no decision",
            "agent/principles",
            ["principle"],
            "On an L package the Maker names applied principles with the decision each changed, and the Checker fails a citation with no decision behind it.",
            "A principle cited without a concrete design or code decision it changed was not applied.",
        ),
    ]

    edges = [
        {"from": "concept:procedure-investigate-a-spec", "to": "concept:agent-maker", "type": "relates_to", "evidence": "Maker runs Investigate a spec before building complex changes."},
        {"from": "concept:procedure-build-a-package", "to": "concept:agent-maker", "type": "relates_to", "evidence": "Maker executes Build a package to open a verified draft PR."},
        {"from": "concept:procedure-hunt-a-hard-bug", "to": "concept:agent-maker", "type": "relates_to", "evidence": "Maker executes Hunt a hard bug to isolate and fix regressions."},
        {"from": "concept:procedure-check-a-spec", "to": "concept:agent-checker", "type": "relates_to", "evidence": "Checker verifies specs via Check a spec."},
        {"from": "concept:procedure-review-acceptance", "to": "concept:agent-checker", "type": "relates_to", "evidence": "Checker executes Review acceptance on draft pull requests."},
        {"from": "concept:procedure-record-a-code-claim", "to": "concept:agent-curator", "type": "relates_to", "evidence": "Curator follows Record a code claim when anchoring claims to files."},
        {"from": "concept:procedure-record-in-the-graph", "to": "concept:agent-curator", "type": "relates_to", "evidence": "Curator executes Record in the graph on every write."},
        {"from": "concept:procedure-store-a-spec-document", "to": "concept:agent-curator", "type": "relates_to", "evidence": "Curator persists verified specs using Store a spec document."},
        {"from": "concept:agent-maker", "to": "concept:agent-checker", "type": "prerequisite_of", "evidence": "Maker hands off a draft pull request to Checker for independent verification."},
        {"from": "concept:agent-checker", "to": "concept:agent-curator", "type": "prerequisite_of", "evidence": "Checker hands verified findings and proposed record items to Curator."},
        {"from": "concept:procedure-investigate-a-spec", "to": "concept:procedure-check-a-spec", "type": "prerequisite_of", "evidence": "A spec is investigated and drafted before Checker verifies it."},
        {"from": "concept:procedure-check-a-spec", "to": "concept:procedure-store-a-spec-document", "type": "prerequisite_of", "evidence": "A spec passes Check a spec before Curator stores it as a document."},
        {"from": "decision:policy-route-work-by-size-and-risk", "to": "concept:agent-maker", "type": "about", "evidence": "Size and risk routing determines when Maker builds a package."},
        {"from": "decision:policy-route-work-by-size-and-risk", "to": "concept:agent-checker", "type": "about", "evidence": "Size and risk routing determines when Checker reviews a package."},
        {"from": "decision:policy-review-scope-and-stop-rule", "to": "concept:procedure-review-acceptance", "type": "about", "evidence": "Review acceptance applies the review scope and stop rule."},
        {"from": "decision:policy-checker-fixes-a-failed-package-itself-and-continues", "to": "concept:agent-checker", "type": "about", "evidence": "Checker owns fixing failed acceptance rows in an isolated fix worktree."},
        {"from": "decision:policy-checker-fixes-a-failed-package-itself-and-continues", "to": "concept:procedure-review-acceptance", "type": "about", "evidence": "Review acceptance routes failures directly to Checker's fix copy."},
        {"from": "decision:policy-a-person-reviews-only-changes-that-cannot-be-undone", "to": "concept:procedure-build-a-package", "type": "about", "evidence": "Build a package declares one-way or two-way merge danger in every PR body."},
        {"from": "decision:policy-only-the-curator-writes-the-team-graph", "to": "concept:agent-curator", "type": "about", "evidence": "Curator is the designated writer for the team graph."},
        {"from": "decision:policy-only-the-curator-writes-the-team-graph", "to": "concept:procedure-record-in-the-graph", "type": "about", "evidence": "Record in the graph enforces sourced writes into the team graph."},
        {"from": "concept:principle-prove-it-works", "to": "concept:procedure-build-a-package", "type": "relates_to", "evidence": "Build a package requires local verification of the real artifact before PR creation."},
        {"from": "concept:principle-sequence-work-into-verifiable-units", "to": "concept:procedure-build-a-package", "type": "relates_to", "evidence": "Build a package scopes one verifiable package per branch and worktree."},
        {"from": "concept:principle-build-the-lever", "to": "concept:procedure-build-a-package", "type": "relates_to", "evidence": "Non-trivial package builds produce repeatable scripts, generators, or checks."},
        {"from": "concept:principle-test-behavior-not-implementation", "to": "concept:procedure-review-acceptance", "type": "relates_to", "evidence": "Acceptance review requires behavioral tests that fail when behavior breaks."},
        {"from": "concept:principle-fix-root-causes", "to": "concept:procedure-hunt-a-hard-bug", "type": "relates_to", "evidence": "Hunt a hard bug isolates the first wrong state rather than patching symptoms."},
        {"from": "concept:principle-encode-lessons-in-structure", "to": "concept:procedure-review-acceptance", "type": "relates_to", "evidence": "Review acceptance promotes recurring review findings into automated gates."},
        {"from": "concept:principle-guard-the-context-window", "to": "concept:procedure-investigate-a-spec", "type": "relates_to", "evidence": "Investigate a spec bounds read scope and summarizes findings cleanly."},
        {"from": "concept:principle-subtract-before-you-add", "to": "concept:procedure-build-a-package", "type": "relates_to", "evidence": "Build a package clears dead code and redundant checks before adding complexity."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:procedure-build-a-package", "type": "about", "evidence": "Build a package applies the triggered set of engineering principles."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-prove-it-works", "type": "about", "evidence": "Prove It Works is triggered on every package."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-sequence-work-into-verifiable-units", "type": "about", "evidence": "Sequence work into verifiable units is triggered on every package."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-build-the-lever", "type": "about", "evidence": "Build the Lever is triggered on every package."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-test-behavior-not-implementation", "type": "about", "evidence": "Test Behavior Not Implementation is triggered on every package."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-fix-root-causes", "type": "about", "evidence": "Fix Root Causes is triggered on every package."},
        {"from": "decision:every-package-applies-its-triggered-principles", "to": "concept:principle-encode-lessons-in-structure", "type": "about", "evidence": "Encode Lessons in Structure is triggered on every package."},
        {"from": "decision:roles-name-applied-principles-with-the-decision-each-changed", "to": "concept:agent-maker", "type": "about", "evidence": "Maker names each applied principle and the decision it changed on L packages."},
        {"from": "decision:roles-name-applied-principles-with-the-decision-each-changed", "to": "concept:agent-checker", "type": "about", "evidence": "Checker verifies that every cited principle changed a concrete decision."},
    ]

    return {
        "vinc_pack": 1,
        "kind": "share",
        "manifest": {
            "pack_id": "anti-slop-software-factory",
            "title": "Anti-Slop Software Factory Pack",
            "created": CREATED_AT,
            "tier": "official_pro",
            "vertical": "dev",
            "price_usd_cents": 4900,
            "license": "Vinc-Pro-Pack-1.0",
            "scope": {"domain": "agent", "tags": [], "seed": None, "depth": None, "ids": len(nodes)},
            "counts": {
                "concepts": sum(1 for n in nodes if n["type"] == "concept"),
                "decisions": sum(1 for n in nodes if n["type"] == "decision"),
                "records": 0,
                "edges": len(edges),
                "documents": 0,
            },
            "note": "Anti-Slop Software Factory Pack: Maker, Checker, and Curator roles with 8 software-factory procedures, 5 governance policies, 8 engineering principles, and 2 principle-trigger decisions.",
        },
        "fragment": {"nodes": nodes, "edges": edges},
    }


def _find_forbidden(obj) -> list[tuple[str, str]]:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    hits: list[tuple[str, str]] = []
    for label, rx in FORBIDDEN_PATTERNS:
        m = rx.search(blob)
        if m:
            hits.append((label, m.group(0)))
    return hits


def validate_built_pack(pack: dict, expected_nodes: int) -> list[str]:
    errors: list[str] = []
    nodes = (pack.get("fragment") or {}).get("nodes") or []
    edges = (pack.get("fragment") or {}).get("edges") or []
    if len(nodes) != expected_nodes:
        errors.append(f"expected {expected_nodes} nodes, got {len(nodes)}")
    for n in nodes:
        props = n.get("props") or {}
        size = len(json.dumps(props, ensure_ascii=False, sort_keys=True).encode("utf-8"))
        if size > PROPS_MAX_BYTES:
            errors.append(f"{n['id']}: props is {size} bytes (> {PROPS_MAX_BYTES})")
        if props.get("source") != PACK_SOURCE:
            errors.append(f"{n['id']}: source != {PACK_SOURCE!r}")
        if n.get("type") == "decision" and not props.get("valid_from"):
            errors.append(f"{n['id']}: decision missing props.valid_from")
    hits = _find_forbidden(pack)
    for label, match in hits:
        errors.append(f"forbidden pattern {label}: {match!r}")
    adj: dict[str, set[str]] = {n["id"]: set() for n in nodes}
    for e in edges:
        s, t = e["from"], e["to"]
        if s in adj and t in adj:
            adj[s].add(t)
            adj[t].add(s)
    if nodes:
        seen = set()
        stack = [nodes[0]["id"]]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(adj[cur] - seen)
        if len(seen) != len(nodes):
            errors.append(f"not 1 connected component: reached {len(seen)} of {len(nodes)}")
    return errors


def pack_specs() -> list[tuple[Path, dict, int]]:
    return [
        (PR_REVIEWER_PATH, build_pr_reviewer_pack(), 3),
        (SOFTWARE_FACTORY_PATH, build_software_factory_pack(), 26),
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build deterministic Anti-Slop Software Factory .vincpack archives.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    drift = 0
    for path, pack, expected_nodes in pack_specs():
        errors = validate_built_pack(pack, expected_nodes)
        if errors:
            for err in errors:
                print(f"[ERROR] {path.name}: {err}", file=sys.stderr)
            return 1
        expected_bytes = packfile.to_bytes(pack)
        if args.write:
            path.write_bytes(expected_bytes)
            print(f"[WRITE] {path.relative_to(ROOT)} ({len(expected_bytes)} bytes, {expected_nodes} nodes)")
            continue
        if not path.is_file():
            print(f"[DRIFT] missing {path.relative_to(ROOT)}", file=sys.stderr)
            drift += 1
            continue
        actual_bytes = path.read_bytes()
        if actual_bytes != expected_bytes or packfile.from_bytes(actual_bytes) != packfile.from_bytes(expected_bytes):
            print(f"[DRIFT] {path.relative_to(ROOT)} differs from builder output", file=sys.stderr)
            drift += 1
        else:
            print(f"[OK] {path.relative_to(ROOT)} ({len(actual_bytes)} bytes, {expected_nodes} nodes)")
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main())
