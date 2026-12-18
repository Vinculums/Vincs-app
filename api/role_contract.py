# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import re

from engines.domain_hierarchy import normalize
from store import hub_contract, querybase
from vinc_mcp import role_contract as output_contract
from api.role_policy_contract import OUTPUT_KINDS, check as check_policy

TOPICS = hub_contract.ROLE_TOPICS
DOMAIN = hub_contract.ROLE_DOMAIN
ID_PREFIX = hub_contract.ROLE_ID_PREFIX
ROSTER_CONCEPT = hub_contract.ROLE_ROSTER_CONCEPT
DEFAULTS_CONCEPT = hub_contract.ROLE_DEFAULTS_CONCEPT
HOST_PREFIX = hub_contract.ROLE_HOST_PREFIX

TIERS = ("orchestrate", "execute", "verify", "deliver", "knowledge")
RUNGS = ("strongest", "strong", "fast", "cheapest")
REQUIRED = ("mission", "tier", "rung", "never", "person_only")
LIST_KEYS = ("never", "person_only", "never_checks", "reads", "gates", "repos", "paths", "tools",
             "disallowed_tools", "writes_graph")
TITLE_PREFIX = "agent role:"
PROCEDURE_PREFIX = "concept:procedure-"
POLICY_PREFIX = "decision:policy-"
VOCABULARY_ID = "concept:action-vocabulary"
JOB_KINDS = ("development", "planning", "design_system", "hardware", "agent_harness", "logs")
SHARED_KEYS = frozenset({"reads", "gates", "never", "person_only", "never_checks", "capabilities",
                         "disallowed_tools", "writes_graph", "repos", "paths", "test_command", "surfaces",
                         "vocabulary", "ends_when", "inputs", "output", "source", "active", "status",
                         "starter"})
ROSTER_KEYS = ("active", "status")
LIFECYCLE_KEYS = frozenset({"valid_until"})
ROLE_KEYS = SHARED_KEYS | LIFECYCLE_KEYS | frozenset(REQUIRED) | frozenset(hub_contract.ROLE_POLICY_KEYS) | frozenset({
    "procedures", "tools", "isolation", "effort", "notes", "delegate_rung", "team", "team_role", "job_title", "job_kind",
    "headings", "pre_merge_check", "speaks_to_the_person", "verify", "fix_rule", "trap_note", "engine_note",
    "baseline_note", "claim_note", "tool_note", "enforcement_note", "session_close",
    "community_source", "shared_snapshot"})
PROCEDURE_KEYS = SHARED_KEYS | frozenset({"kind", "agent", "description", "writes", "read_budget",
                                          "runs_on", "code_ref", "steps"})
STEP_CHARS = hub_contract.PROCEDURE_STEP_CHARS
STEPS_BYTES = hub_contract.SHELL_STEPS_BYTES
RETIRED_KEYS = {
    "tool": "retired: name the tool in inputs, which the export renders",
    "runs": "retired: state a run limit in a policy rule's limits, or in the mission",
}
RETIRED_TOOL_KEYS = {
    "disallowed_tools": "name what the role may not do in capabilities.deny, such as github.pr.merge",
    "tool_servers": "map host servers to capability families on the device; capabilities.deny names the families",
}
OUTPUT_SENTENCE = 1000
HEADINGS = ("reads", "gates")
POLICY_RULE_KEYS = ("applies_to", "forbid", "ask_first", "require", "limits", "route",
                    "valid_from", "valid_until", "capabilities", "disallowed_tools")
WIDENING = ("allow", "permit", "grant", "unforbid", "remove", "widen", "lift", "override")
POLICY_SCOPE_KINDS = ("space", "agents")
POLICY_LIMIT_DEFAULTS = {"tool_calls": 1000, "model_calls": 200, "tokens": 5_000_000,
                         "cost_usd": 100.0, "wall_seconds": 86_400}

REQUIRED_GATE_ITEMS = tuple({"id": kind, "check": {"type": kind}, "on_fail": on_fail}
                            for kind, on_fail in output_contract.REQUIRED_GATES.items())
_GATE_ARGS = {
    "command_success": ({"name": "command", "shape": "text", "max": 4096}, {"name": "repos", "shape": "repos"}),
    "forbidden_actions": ({"name": "actions", "shape": "actions"},),
    "rendered_copy": ({"name": "rules", "shape": "rules"},),
    "measurement_threshold": ({"name": "measure", "shape": "text", "pattern": "^[a-z][a-z0-9_.-]{0,63}$"},
                              {"name": "op", "shape": "choice", "choices": list(output_contract.THRESHOLD_OPS)},
                              {"name": "value", "shape": "number"}),
    "approval_recorded": ({"name": "step", "shape": "text", "pattern": "^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$"},),
}
GATE_KIND_ORDER = ("command_success", "forbidden_actions", "rendered_copy", *output_contract.NEUTRAL_GATES,
                   *output_contract.REQUIRED_GATES)


def gate_kinds() -> list[dict]:
    return [{"type": kind, "required": output_contract.REQUIRED_GATES.get(kind),
             "args": [dict(a, choices=list(a["choices"])) if "choices" in a else dict(a) for a in _GATE_ARGS.get(kind, ())]}
            for kind in GATE_KIND_ORDER]


EXAMPLE = (
    {"id": "concept:agent-pr-reviewer", "title": "Pull request reviewer",
     "props": {"mission": "Review a pull request and report findings.", "tier": "verify", "rung": "strong",
               "gates": list(REQUIRED_GATE_ITEMS),
               "never_checks": [{"type": "forbidden_actions", "actions": ["graph_delete"]}],
               "person_only": [{"action": "merge", "reason": "A person merges."}],
               "never": ["delete a branch or a file"],
               "procedures": ["concept:procedure-review-a-pull-request"],
               "capabilities": {"deny": ["vinc.delete"]}}},
    {"id": "concept:procedure-review-a-pull-request", "title": "Review a pull request",
     "props": {"kind": "procedure", "steps": ["Read the diff.", "Run the tests.", "Report findings with file and line."]}},
)

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ACTION = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def is_role_id(nid: str) -> bool:
    return nid.startswith(ID_PREFIX) and nid not in (ROSTER_CONCEPT, DEFAULTS_CONCEPT) and not nid.startswith(HOST_PREFIX)


def has_contract(props: dict) -> bool:
    return (isinstance(props, dict)
            and isinstance(props.get("mission"), str) and bool(props["mission"].strip())
            and props.get("tier") in TIERS and props.get("rung") in RUNGS
            and isinstance(props.get("never"), list)
            and all(isinstance(item, str) and item.strip() for item in props["never"])
            and isinstance(props.get("person_only"), list)
            and not check({"id": ID_PREFIX + "contract", "props": props}, created=True, output_gate=False))


def gated(props: dict) -> bool:
    gates = props.get("gates")
    return "never_checks" in props or (isinstance(gates, list) and any(isinstance(g, dict) for g in gates))


ROLE_ONLY_KEYS = ROLE_KEYS - SHARED_KEYS - LIFECYCLE_KEYS


def today() -> str:
    return querybase._today()


def closed(valid_until, day: str) -> bool:
    end = querybase.interval_day(valid_until)
    return bool(end) and day >= end


def is_role(nid: str, domain: str | None, props: dict, *, valid_until: str | None = None,
            day: str | None = None) -> bool:
    if (not is_role_id(nid) or not isinstance(props, dict) or props.get("active") is False
            or props.get("status") == "proposed"):
        return False
    day = day or today()
    if closed(valid_until, day) or closed(props.get("valid_until"), day):
        return False
    d = normalize(domain)
    legacy = any(d == t or d.startswith(t + "/") for t in TOPICS) and any(k in props for k in ROLE_ONLY_KEYS)
    return legacy or bool(_SLUG.fullmatch(nid[len(ID_PREFIX):]) and has_contract(props))


def _sentence(value, limit: int = OUTPUT_SENTENCE) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def contract_key_warnings(nid: str, props: dict, known: frozenset[str], what: str) -> list[str]:
    out = []
    for key in sorted(props):
        if key in RETIRED_KEYS:
            out.append(f"{what} {nid}: {key} is {RETIRED_KEYS[key]}")
        elif key not in known:
            out.append(f"{what} {nid}: {key} is not a key any reader of the {what} contract knows; "
                       f"it is stored and nothing reads it")
    if "ends_when" in props and not _sentence(props["ends_when"]):
        out.append(f"{what} {nid}: ends_when must be one sentence that says when the work is done")
    if "inputs" in props and (not isinstance(props["inputs"], list) or not all(_sentence(i, 500) for i in props["inputs"])):
        out.append(f"{what} {nid}: inputs must be a list of node ids or short sentences")
    if "output" in props:
        value = props["output"]
        if isinstance(value, dict):
            kind_ok = value.get("kind") in OUTPUT_KINDS
            if set(value) - {"kind", "says"} or not kind_ok or not _sentence(value.get("says")):
                out.append(f"{what} {nid}: output must be a sentence, or kind (an output kind) and says (a sentence)")
        elif not _sentence(value):
            out.append(f"{what} {nid}: output must be a sentence, or kind (an output kind) and says (a sentence)")
    if "source" in props and not _sentence(props["source"]):
        out.append(f"{what} {nid}: source must be a nonempty string naming who decided and when")
    out += [f"{what} {nid}: {p}" for p in output_contract.surface_problems(props.get("surfaces"))]
    out += [f"{what} {nid}: {p}" for p in output_contract.vocabulary_problems(props.get("vocabulary"))]
    return out


def _widens(key) -> bool:
    return isinstance(key, str) and re.split(r"_|(?<=[a-z])(?=[A-Z])", key)[0].lower() in WIDENING


def _widening(rule, at: str) -> list[str]:
    if not isinstance(rule, dict):
        return []
    out = [f"{at}.{k}" for k in rule if _widens(k)]
    caps = rule.get("capabilities")
    if isinstance(caps, dict):
        out += [f"{at}.capabilities.{k}" for k in caps if _widens(k)]
    return out


def steps_of(props) -> list[str]:
    steps = props.get("steps") if isinstance(props, dict) else None
    return [s.strip() for s in steps if isinstance(s, str) and s.strip()] if isinstance(steps, list) else []


def step_warnings(nid: str, props: dict) -> list[str]:
    if "steps" not in props:
        return []
    steps = props["steps"]
    if not isinstance(steps, list) or not all(isinstance(s, str) and s.strip() for s in steps):
        return [f"procedure {nid}: steps must be a list of short imperative sentences, one string per step, "
                f"in the order they run"]
    out = [f"procedure {nid}: step {i} has {len(s)} characters; keep each step to {STEP_CHARS} or fewer"
           for i, s in enumerate(steps, 1) if len(s.strip()) > STEP_CHARS]
    size = sum(len(s.encode("utf-8")) for s in steps_of(props))
    if size > STEPS_BYTES:
        out.append(f"procedure {nid}: its steps take {size} bytes, over the {STEPS_BYTES} a role file carries; "
                   f"the export keeps the pointer line for this procedure instead of its steps")
    return out


def _stored(props) -> dict:
    if isinstance(props, str):
        try:
            props = json.loads(props)
        except ValueError:
            return {}
    return props if isinstance(props, dict) else {}


def retired_tool_key_refusals(node: dict, stored_props=None) -> list[str]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not isinstance(props, dict):
        return []
    stored = _stored(stored_props)
    what = ("procedure" if nid.startswith(PROCEDURE_PREFIX) else "policy" if nid.startswith(POLICY_PREFIX)
            else "role" if is_role_id(nid) else None)
    if what is None:
        return []
    if what == "policy":
        rule, kept = props.get("rule"), stored.get("rule")
        pairs = [("rule.disallowed_tools", rule.get("disallowed_tools") if isinstance(rule, dict) else None,
                  kept.get("disallowed_tools") if isinstance(kept, dict) else None)]
        keys = {"rule.disallowed_tools": "disallowed_tools"}
    else:
        pairs = [(k, props.get(k), stored.get(k)) for k in RETIRED_TOOL_KEYS if not (what == "procedure" and k == "tool_servers")]
        keys = {k: k for k in RETIRED_TOOL_KEYS}
    return [f"{what} {nid}: refused, {at} is retired and takes no new values; "
            f"{RETIRED_TOOL_KEYS[keys[at]]}. A stored value still reads; set it to null to remove it"
            for at, value, kept in pairs if value is not None and value != kept]


def procedure_check(node: dict, *, created: bool) -> tuple[list[str], list[str]]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not nid.startswith(PROCEDURE_PREFIX) or not isinstance(props, dict):
        return [], []
    out = contract_key_warnings(nid, props, PROCEDURE_KEYS, "procedure")
    budget = props.get("read_budget")
    if "read_budget" in props and (not isinstance(budget, dict) or not budget or set(budget) - {"nodes", "kb"}
                                   or any(type(v) is not int or v <= 0 for v in budget.values())):
        out.append(f"procedure {nid}: read_budget must hold nodes and kb as whole numbers above 0")
    ref = props.get("code_ref")
    if "code_ref" in props and not (isinstance(ref, str) and re.fullmatch(r"[A-Za-z0-9._-]+:[^\s:]+", ref)):
        out.append(f"procedure {nid}: code_ref must be repository:path, for example Vinc:scripts/x.py")
    out += step_warnings(nid, props)
    if "runs_on" in props and not _sentence(props["runs_on"]):
        out.append(f"procedure {nid}: runs_on must be one sentence that says when the procedure applies")
    if "gates" in props:
        out += [f"procedure {nid}: {output_contract.describe(p)}"
                for p in output_contract.gate_problems(props["gates"], allowed=output_contract.repositories(props),
                                                       props=props)]
    refused = [f"procedure {nid}: refused, a procedure only narrows its agent; {w} would widen it"
               for w in _widening({k: props[k] for k in ("capabilities",) if k in props}, "props")]
    return out, refused


def scope_problem(scope) -> str | None:
    if not isinstance(scope, dict) or scope.get("kind") not in POLICY_SCOPE_KINDS:
        return "scope must be {\"kind\": \"space\"} or {\"kind\": \"agents\", \"agents\": [agent ids]}"
    extra = set(scope) - {"kind", "agents"}
    if extra:
        return "scope carries keys no reader knows: " + ", ".join(sorted(extra))
    if scope["kind"] == "space" and scope.get("agents", []) != []:
        return "a space scope takes in every agent, so scope.agents must be empty or absent"
    if scope["kind"] == "agents":
        agents = scope.get("agents")
        if (not isinstance(agents, list) or not agents
                or not all(isinstance(a, str) and is_role_id(a) for a in agents)):
            return f"scope.agents must be a non-empty list of {ID_PREFIX} ids"
    return None


def scope_of(props) -> dict | None:
    scope = props.get("scope") if isinstance(props, dict) else None
    return scope if scope is not None and scope_problem(scope) is None else None


def scope_applies(scope, agent_id: str) -> bool:
    if scope_problem(scope) is not None:
        return False
    return scope["kind"] == "space" or agent_id in scope["agents"]


def policy_check(node: dict, *, created: bool, budget: dict | None = None) -> tuple[list[str], list[str]]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not nid.startswith(POLICY_PREFIX) or not isinstance(props, dict):
        return [], []
    if "scope" in props and (why := scope_problem(props["scope"])):
        return [], [f"policy {nid}: refused, {why}"]
    if "rule" not in props:
        return ([f"policy {nid} has no rule; a policy with no rule narrows nothing by machine and is "
                 "advisory; say so in its statement"] if created else []), []
    rule = props["rule"]
    if not isinstance(rule, dict):
        return [], [f"policy {nid}: refused, rule must be an object of " + ", ".join(POLICY_RULE_KEYS)]
    out: list[str] = []
    refused = [f"policy {nid}: refused, a policy only narrows; {w} would widen the agent's limits"
               for w in _widening(rule, "rule")]
    if not rule:
        statement = props.get("statement")
        if not (isinstance(statement, str) and "advisory" in statement.lower()):
            out.append(f"policy {nid}: rule is empty, so the policy narrows nothing by machine; "
                       "fill forbid, ask_first, require, limits or route, or say in statement that it is advisory")
        else:
            out.append(f"policy {nid}: rule is empty; the policy is advisory")
    unknown = sorted(set(rule) - set(POLICY_RULE_KEYS))
    if unknown:
        out.append(f"policy {nid}: rule carries keys no reader knows: {', '.join(unknown)}")
    for key in ("forbid", "ask_first"):
        if key in rule and (not isinstance(rule[key], list) or not all(
                isinstance(a, str) and _ACTION.fullmatch(a) for a in rule[key])):
            refused.append(f"policy {nid}: refused, rule.{key} must be a list of action ids, lowercase words "
                           f"joined by _; accepted: {', '.join(sorted(output_contract.KNOWN_ACTIONS))}, or an "
                           f"action the space vocabulary ({VOCABULARY_ID}) declares. A dotted capability id "
                           f"such as vinc.delete goes in rule.capabilities.deny instead")
    if "require" in rule:
        refused += [f"policy {nid}: refused, rule.require {output_contract.describe(p)}"
                    for p in output_contract.gate_problems(rule["require"], "require")]
    if "limits" in rule:
        bad = check_policy({"budget": rule["limits"]})
        refused += [f"policy {nid}: refused, rule.limits uses the budget keys: {w}" for w in bad]
        ceiling = {**POLICY_LIMIT_DEFAULTS, **(budget if isinstance(budget, dict) else {})}
        if not bad and isinstance(rule["limits"], dict):
            refused += [f"policy {nid}: refused, a policy only narrows; rule.limits.{k} {v} is above {ceiling[k]}"
                        for k, v in rule["limits"].items() if k in ceiling and v > ceiling[k]]
    if "route" in rule and (not isinstance(rule["route"], dict) or not rule["route"] or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in rule["route"].items())):
        refused.append(f"policy {nid}: refused, rule.route must map a condition to a worker plan")
    if "capabilities" in rule:
        caps = rule["capabilities"]
        if not isinstance(caps, dict) or set(caps) - {"deny", "approve"}:
            refused.append(f"policy {nid}: refused, rule.capabilities may only deny or approve")
    if "applies_to" in rule and not (isinstance(rule["applies_to"], (list, str))):
        refused.append(f"policy {nid}: refused, rule.applies_to must be a procedure id list or an agent id")
    return out, refused


def vocabulary_check(node: dict) -> list[str]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if nid != VOCABULARY_ID or not isinstance(props, dict):
        return []
    unknown = sorted(set(props) - {"vocabulary", "source"})
    return ([f"space vocabulary {nid}: keys no reader knows: {', '.join(unknown)}"] if unknown else []) + [
        f"space vocabulary {nid}: {p}" for p in output_contract.vocabulary_problems(props.get("vocabulary"))]


def defaults_check(node: dict) -> list[str]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if nid != DEFAULTS_CONCEPT or props is None:
        return []
    return [f"{nid}: {p}" for p in output_contract.defaults_problems(props)]


HOST_ADMIN_FLAG = "_host_admin"


def host_owner_refusal(node: dict, owner: str) -> str | None:
    nid = str(node.get("id") or "").strip()
    if not nid.startswith(HOST_PREFIX) or not str(owner or "").startswith("team:"):
        return None
    return (f"host adapter {nid}: refused, only the owner of this space (a team admin) may change a host "
            "adapter, and this write does not come from one")


def host_check(node: dict) -> tuple[list[str], list[str]]:
    nid = str(node.get("id") or "").strip()
    if not nid.startswith(HOST_PREFIX):
        return [], []
    from vinc_mcp import host_adapters
    props = node.get("props")
    if props is None:
        return [], []
    problems = host_adapters.override_problems(nid, props)
    return [], [f"host adapter {nid}: refused, {p}" for p in problems]


def check(node: dict, *, created: bool, stored_domain: str | None = None,
          output_gate: bool = True) -> list[str]:
    nid = str(node.get("id") or "").strip()
    if not is_role_id(nid):
        return []
    dom = node.get("domain")
    if dom is None:
        dom = stored_domain
    d = normalize(dom)
    root = next((t for t in TOPICS if d == t or d.startswith(t + "/")), None)
    props = node.get("props")
    if root is None and not (isinstance(props, dict) and all(k in props for k in REQUIRED)):
        return []
    out: list[str] = []
    why = "see the Roles section of vinc_conventions"

    slug = nid[len(ID_PREFIX):]
    if not _SLUG.match(slug):
        out.append(f"role id {nid}: use lowercase letters, digits and hyphens after "
                   f"'{ID_PREFIX}'; the slug is the prompt name a host shows ({why})")

    title = node.get("title")
    if isinstance(title, str) and title.strip().lower().startswith(TITLE_PREFIX):
        out.append(f"role {nid}: title '{title.strip()}' carries the 'Agent role:' prefix; "
                   f"use the job name alone; a shared prefix defeats duplicate detection "
                   f"({why})")

    props = node.get("props")
    if props is None:
        if created:
            out.append(f"role {nid} was created with no props; a role's contract lives "
                       f"in props: {', '.join(REQUIRED)} ({why})")
        return out
    if not isinstance(props, dict):
        return out
    missing = [k for k in REQUIRED if k not in props]
    if missing:
        out.append(f"role {nid}: props is missing {', '.join(missing)}; props replace "
                   f"whole, so read the stored props, merge, and resend them all ({why})")
    tier = props.get("tier")
    if tier is not None and tier not in TIERS:
        out.append(f"role {nid}: tier '{tier}' is not one of {', '.join(TIERS)} ({why})")
    rung = props.get("rung")
    if rung is not None and rung not in RUNGS:
        out.append(f"role {nid}: rung '{rung}' is not one of {', '.join(RUNGS)}; a model "
                   f"name here renders an empty model line; the ladder maps rungs to "
                   f"models ({why})")
    bad = [k for k in LIST_KEYS if k in props and not isinstance(props[k], list)]
    if bad:
        out.append(f"role {nid}: {', '.join(bad)} must be a list; a single string is "
                   f"rendered one character per bullet ({why})")
    if output_gate and gated(props):
        out.extend(f"role {nid}: the output gate refuses this role ({code}) at {field}: {reason} ({why})"
                   for code, field, reason in output_contract.problems(output_contract.without_retired(props)))
        out.extend(f"role {nid}: {key}[{i}] uses the retired gate kind {check['type']}; the output gate "
                   f"drops it, so remove it ({why})"
                   for key in ("gates", "never_checks") if isinstance(props.get(key), list)
                   for i, item in enumerate(props[key])
                   for check in [item.get("check") if key == "gates" and isinstance(item, dict) else item]
                   if output_contract.retired(check))
    if not (output_gate and gated(props)):
        out.extend(f"role {nid}: {p} ({why})" for p in output_contract.field_problems(props))
    out.extend(f"role {nid}: {warning} ({why})" for warning in check_policy(props))
    gates = props.get("gates") if isinstance(props.get("gates"), list) else []
    if output_contract.repositories(props) is None and any(
            isinstance(g, dict) and isinstance(g.get("check"), dict) and g["check"].get("type") == "command_success"
            for g in gates):
        out.append(f"role {nid}: a command_success gate names repositories but the role declares none, "
                   f"so any repository name is accepted; declare repos or a repository surface ({why})")
    out.extend(f"{w} ({why})" for w in contract_key_warnings(nid, props, ROLE_KEYS, "role"))
    if "job_kind" in props and props["job_kind"] not in JOB_KINDS:
        out.append(f"role {nid}: job_kind must be one of {', '.join(JOB_KINDS)} ({why})")
    heads = props.get("headings")
    if "headings" in props and (not isinstance(heads, dict) or set(heads) - set(HEADINGS)
                                or not all(_sentence(v, 120) for v in heads.values())):
        out.append(f"role {nid}: headings may set reads and gates to short headings ({why})")
    person = props.get("person_only")
    if isinstance(person, list):
        if any(isinstance(item, dict) for item in person):
            seen = set()
            for item in person:
                if (not isinstance(item, dict) or not {"action", "reason"} <= set(item) <= {"action", "reason", "approval"}
                        or ("approval" in item and output_contract.approval_problems(item["approval"]))
                        or not isinstance(item.get("action"), str)
                        or not _ACTION.fullmatch(item["action"])
                        or not isinstance(item.get("reason"), str) or not item["reason"].strip()
                        or item["action"] in seen):
                    out.append(f"role {nid}: structured person_only requires distinct "
                               f"action keys, nonempty reasons and a valid optional approval ({why})")
                    break
                seen.add(item["action"])
        elif any(not isinstance(item, str) or not item.strip() for item in person):
            out.append(f"role {nid}: person_only entries must be strings or structured "
                       f"action/reason objects ({why})")
    mission = props.get("mission")
    one = node.get("one_liner")
    if (isinstance(one, str) and one.strip() and isinstance(mission, str)
            and " ".join(one.split()) != " ".join(mission.split())):
        out.append(f"role {nid}: one_liner and props.mission differ; hosts show the "
                   f"first when listing roles and the second when running one ({why})")
    return out


READBACK = "read it back with vinc_role; check with vinc_role_check"
_MISNAMED = {"procedure": "procedures", "policy": None, "policies": None}
_RENAMED = {"gate": "gates", "read": "reads", "repo": "repos", "repositories": "repos", "path": "paths",
            "person": "person_only", "person_only_actions": "person_only", "never_check": "never_checks",
            "capability": "capabilities", "steps": "procedures (steps live on the concept:procedure- node)"}


def _action_for(text: str) -> str | None:
    low = text.lower()
    for action, pattern in output_contract.ACTIONS.items():
        if re.search(pattern, low):
            return action
    for action, words in output_contract.DECISION_WORDS.items():
        if any(w in low for w in words):
            return action
    return None


def repairs(node: dict) -> list[str]:
    nid = str(node.get("id") or "").strip()
    props = node.get("props")
    if not is_role_id(nid) or not isinstance(props, dict):
        return []
    out = []
    for key in sorted(props):
        if key in _MISNAMED:
            if _MISNAMED[key]:
                value = props[key] if isinstance(props[key], list) else [props[key]]
                out.append(f"role {nid}: {key} → {_MISNAMED[key]}: {json.dumps(value, ensure_ascii=False)}; "
                           f"procedures is a list of {PROCEDURE_PREFIX} ids")
            else:
                out.append(f"role {nid}: {key} is not a role key; a policy is a {POLICY_PREFIX} node with a rule "
                           "and an about edge to the role or its procedure; drop props." + key)
        elif key in _RENAMED:
            out.append(f"role {nid}: {key} → {_RENAMED[key]}")
    gates = props.get("gates") if isinstance(props.get("gates"), list) else []
    present = {g["check"].get("type") for g in gates if isinstance(g, dict) and isinstance(g.get("check"), dict)}
    missing = [g for g in REQUIRED_GATE_ITEMS if g["id"] not in present]
    if missing:
        out.append(f"role {nid}: gates missing: {', '.join(g['id'] for g in missing)}; add to gates: "
                   + json.dumps(missing))
    if "never_checks" not in props:
        out.append(f"role {nid}: never_checks missing; add never_checks: "
                   '[{"type": "forbidden_actions", "actions": ["graph_delete"]}], or [] for none')
    person = props.get("person_only")
    accepted = ", ".join(sorted(output_contract.KNOWN_ACTIONS))
    if isinstance(person, list):
        texts = [p for p in person if isinstance(p, str) and p.strip()]
        unknown = [p.get("action") for p in person if isinstance(p, dict)
                   and p.get("action") not in output_contract.KNOWN_ACTIONS]
        if texts:
            fixed = []
            for p in person:
                if isinstance(p, dict) and p.get("action") in output_contract.KNOWN_ACTIONS:
                    fixed.append(p)
                elif isinstance(p, str) and _action_for(p):
                    fixed.append({"action": _action_for(p), "reason": p})
            out.append(f"role {nid}: person_only must be {{action, reason}} with a known action id"
                       + (f": person_only: {json.dumps(fixed, ensure_ascii=False)}" if fixed else ""))
        for t in texts:
            if not _action_for(t):
                out.append(f"role {nid}: person_only entry {json.dumps(t, ensure_ascii=False)} matches no known "
                           f"action; pick one of {accepted} and write it as action, with this text as reason")
        if unknown:
            out.append(f"role {nid}: person_only action {', '.join(map(str, unknown))} is not an action id the "
                       f"gate knows; use one of {accepted}")
    return out + [f"role {nid}: {READBACK}"] if out else []

