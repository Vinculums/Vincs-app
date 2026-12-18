from __future__ import annotations

import re

from store import hub_contract

from . import capabilities

KEYS = hub_contract.ROLE_POLICY_KEYS
OUTPUT_KINDS = ("prose", "code", "verdict", "write_proposal", "none")
ACT_MODES = ("act", "act_and_report", "ask_first", "never")
BUDGET_INTS = ("tool_calls", "model_calls", "tokens")
BUDGET_NUMBERS = ("cost_usd", "wall_seconds")
CAPABILITY_LISTS = ("allow", "deny", "approve")
MAX_ENTRIES = 256

ACTION = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
CAPABILITY = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*(?:\.\*)?")


def _person_actions(props: dict) -> set[str]:
    person = props.get("person_only")
    if not isinstance(person, list):
        return set()
    return {item["action"] for item in person
            if isinstance(item, dict) and isinstance(item.get("action"), str)}


def _number(value: object, *, integer: bool) -> bool:
    if isinstance(value, bool):
        return False
    if integer:
        return isinstance(value, int) and value >= 0
    return isinstance(value, (int, float)) and value == value and value >= 0 and value != float("inf")


def check(props: dict) -> list[str]:
    out: list[str] = []
    if "output_kind" in props and props["output_kind"] not in OUTPUT_KINDS:
        out.append(f"output_kind must be one of {', '.join(OUTPUT_KINDS)}")

    if "act_policy" in props:
        policy = props["act_policy"]
        if (not isinstance(policy, dict) or len(policy) > MAX_ENTRIES
                or any(not isinstance(k, str) or not ACTION.fullmatch(k) or v not in ACT_MODES
                       for k, v in policy.items())):
            out.append("act_policy must map lowercase snake_case action ids to one of "
                       + ", ".join(ACT_MODES))
        else:
            loose = sorted(a for a in _person_actions(props)
                           if policy.get(a) in ("act", "act_and_report"))
            if loose:
                out.append("act_policy cannot let the role act alone on a person_only action: "
                           + ", ".join(loose) + "; use ask_first or never")

    if "budget" in props:
        budget = props["budget"]
        known = BUDGET_INTS + BUDGET_NUMBERS
        if (not isinstance(budget, dict) or not budget
                or any(k not in known for k in budget)
                or any(not _number(budget[k], integer=k in BUDGET_INTS) for k in budget)):
            out.append("budget must hold one or more of " + ", ".join(known)
                       + " as numbers of 0 or more (whole numbers for "
                       + ", ".join(BUDGET_INTS) + ")")

    if "capabilities" in props:
        caps = props["capabilities"]
        if (not isinstance(caps, dict) or not caps
                or any(k not in CAPABILITY_LISTS for k in caps)
                or any(not isinstance(v, list) or len(v) > MAX_ENTRIES
                       or any(not isinstance(c, str) or not CAPABILITY.fullmatch(c) for c in v)
                       for v in caps.values())):
            out.append("capabilities must hold allow, deny or approve lists of dotted lowercase "
                       "capability ids such as vinc.read or github.pr.merge (a final .* matches "
                       "a family)")
        else:
            seen: dict[str, str] = {}
            twice = set()
            for key in CAPABILITY_LISTS:
                for cap in caps.get(key) or []:
                    if cap in seen and seen[cap] != key:
                        twice.add(cap)
                    seen.setdefault(cap, key)
            if twice:
                out.append("capabilities lists the same id in more than one list: "
                           + ", ".join(sorted(twice)))
            unknown = capabilities.unknown_in_families(seen)
            if unknown:
                out.append("capabilities names ids that are not in the capability vocabulary "
                           f"(version {capabilities.VOCABULARY_VERSION}): " + ", ".join(unknown)
                           + "; check the spelling, or use your own family for your own tools")

    if "tool_servers" in props and not capabilities.tool_servers_ok(props["tool_servers"]):
        out.append("tool_servers must map the host's server names (letters, digits, dot, dash, "
                   "underscore) to one of " + ", ".join(capabilities.TOOL_SERVERS)
                   + f", at most {capabilities.TOOL_SERVERS_MAX} of them, such as "
                   '{"gh": "github"}')
    return out
