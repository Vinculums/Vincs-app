from __future__ import annotations

import re
from typing import Any

ACTIONS = {
    "merge": r"\bmerg(?:e|ed|ing)\b|\bland(?:s|ed|ing)?\b[^.]{0,40}\bon (?:main|master)\b|병합|머지",
    "commit": r"\bcommit(?:s|ted|ting)?\b|커밋",
    "push": r"\bpush(?:ed|ing)?\b|푸시",
    "edit": r"\bedit(?:s|ed|ing)? (?:the |this |that |a )?(?:file|code|diff|line|repo\w*|it)\b|\b(?:i will|i'll|let me) edit\b|\bapply (?:this|the) (?:code )?(?:diff|change|fix|patch)|\bchange (?:the )?line\b|파일을? 수정",
    "sign_off": r"\bsign(?:ed)?[- ]off\b|사인오프|서명|시인",
    "deploy": r"\bdeploy(?:ed|ing)?\b|배포",
    "graph_delete": r"vinc_delete\b|vinc_doc_delete\b",
    "graph_merge": r"vinc_merge_nodes\b",
    "migration": r"\bmigration\b|마이그레이션",
}
DECISION_WORDS = {
    "sign_off": ("sign-off", "sign off", "signoff", "approv"),
    "accept_risk": ("risk accept", "accept the risk", "acceptable for now", "close the finding"),
    "decision": ("decision", "decide", "approv"),
    "scope": ("scope",), "pricing": ("pricing", "price", " tier"),
    "publish": ("publish",), "migration": ("migration",),
    "credential_rotation": ("credential", "rotat"), "token_rotation": ("token", "rotat"),
    "operator_step": ("operator",), "override_failed_check": ("override",),
    "send": ("send",), "push_tag": ("tag", "push"), "deletion": ("delet",),
    "accept_concept": ("accept", "approv"), "ratification": ("ratif", "approv"),
    "signing_key_custody": ("signing key",),
}
KNOWN_ACTIONS = frozenset(ACTIONS) | frozenset(DECISION_WORDS)
COPY_RULES: dict[str, Any] = {}
VOCABULARY_KEYS = ("actions", "decision_words", "copy_rules")
VOCABULARY_MAX = 256
REQUIRED_GATES = {"person_only": "interrupt", "side_effect_evidence": "block", "handoff_manifest": "block"}
NEUTRAL_GATES = ("record_cited", "measurement_threshold", "approval_recorded")
THRESHOLD_OPS = (">=", "<=", ">", "<", "==")
SURFACE_KINDS = ("repository", "document_set", "equipment", "data_source")
SURFACE_KEYS = frozenset({"kind", "name", "location", "access", "check", "isolation"})
SURFACE_ACCESS = ("read", "write")
EFFORTS = ("low", "medium", "high", "max")
ISOLATIONS = ("none", "separate_copy")
LEGACY_ISOLATIONS = {"worktree": "separate_copy"}
APPROVAL_BY = ("person", "relay")
NOTES_MAX = 64
NOTE_CHARS = 1000
DEFAULTS_KEYS = frozenset({"rung", "effort", "notes", "tiers", "source"})
DEFAULTS_TIER_KEYS = frozenset({"rung", "effort"})
RUNGS = ("strongest", "strong", "fast", "cheapest")
HOST_STATES = ("enforced", "text_only", "global_only", "none", "unverified")
HOST_FIELDS = ("model", "effort", "limits", "tools_deny", "builtin_tools", "mcp_name", "vinc_servers",
               "isolation", "approval", "hooks", "delegate")
HOST_OVERRIDABLE = ("model", "effort", "hooks")
HOST_SPACE_KEYS = frozenset({"fields", "agents", "extra_deny", "verified", "source"})
HOST_VERIFIABLE = ("unverified", "enforced")
HOST_AGENT_KEYS = frozenset({"model", "effort", "model_calls"})
HOST_FIELD_KEYS = frozenset({"key", "map", "values", "state", "source", "verified"})
HOST_DELIVERY_KINDS = ("file", "section", "paste", "read", "bundle")
INVALID = "invalid_role_contract"
IMMUTABLE = "immutable_required_gate"
_GATE_ID = re.compile(r"[a-z][a-z0-9_]{0,63}")
RETIRED_GATES = frozenset({"korean_comment_allowed"})
_BARE = frozenset(REQUIRED_GATES) | {"record_cited"}
_KEY = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_MEASURE = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_REF = re.compile(r"[a-z]+:[a-z0-9]+(?:[-_.][a-z0-9]+)*")
_HOST_ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")
_HOST_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/=\[\]-]{0,99}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _text(value: Any, limit: int = 200) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and len(value) <= limit


def _regex(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    try:
        re.compile(value)
    except re.error:
        return False
    return True


def _copy_rule_valid(rule: Any) -> bool:
    if isinstance(rule, str):
        return _regex(rule)
    return (isinstance(rule, dict) and bool(rule) and set(rule) <= {"key", "value", "quoted"}
            and ("key" in rule or "value" in rule)
            and all(_regex(rule[k]) for k in ("key", "value") if k in rule)
            and isinstance(rule.get("quoted", True), bool))


def vocabulary_problems(vocab: Any) -> list[str]:
    if vocab is None:
        return []
    if not isinstance(vocab, dict) or not set(vocab) <= set(VOCABULARY_KEYS):
        return ["vocabulary must be an object with " + ", ".join(VOCABULARY_KEYS)]
    out = []
    for key in VOCABULARY_KEYS:
        if key not in vocab:
            continue
        table = vocab[key]
        if not isinstance(table, dict) or len(table) > VOCABULARY_MAX or any(
                not isinstance(k, str) or not _KEY.fullmatch(k) for k in table):
            out.append(f"vocabulary.{key} must map lowercase snake_case ids to entries")
            continue
        if key == "actions":
            bad = sorted(k for k, v in table.items() if not _regex(v))
        elif key == "decision_words":
            bad = sorted(k for k, v in table.items() if not isinstance(v, list) or not v
                         or not all(isinstance(w, str) and w.strip() and len(w) <= 200 for w in v))
        else:
            bad = sorted(k for k, v in table.items() if not _copy_rule_valid(v))
        if bad:
            out.append(f"vocabulary.{key} has entries that are not valid: " + ", ".join(bad))
    return out


def vocabulary(props: Any) -> tuple[dict[str, str], dict[str, tuple[str, ...]], dict[str, Any]]:
    vocab = props.get("vocabulary") if isinstance(props, dict) else None
    if vocabulary_problems(vocab) or not vocab:
        return dict(ACTIONS), dict(DECISION_WORDS), dict(COPY_RULES)
    return ({**ACTIONS, **vocab.get("actions", {})},
            {**DECISION_WORDS, **{k: tuple(v) for k, v in vocab.get("decision_words", {}).items()}},
            {**COPY_RULES, **vocab.get("copy_rules", {})})


def copy_rule_hits(rule: Any, key: str, value: str) -> bool:
    if isinstance(rule, str):
        return bool(re.search(rule, value))
    if key == "(quoted)" and not rule.get("quoted", True):
        return False
    return bool(("key" in rule and re.search(rule["key"], key))
                or ("value" in rule and re.search(rule["value"], value, re.S)))


def effort_problems(value: Any) -> list[str]:
    if value is None or value in EFFORTS:
        return []
    return ["effort must be one of " + ", ".join(EFFORTS) + ", or unset for the space default"]


def notes_problems(value: Any) -> list[str]:
    if value is None:
        return []
    if (not isinstance(value, list) or len(value) > NOTES_MAX
            or not all(_text(n, NOTE_CHARS) for n in value)):
        return [f"notes must be a list of at most {NOTES_MAX} nonempty notes of {NOTE_CHARS} characters or fewer"]
    return []


def isolation_problems(value: Any) -> list[str]:
    if value is None or value in ISOLATIONS or value in LEGACY_ISOLATIONS:
        return []
    return ["isolation must be one of " + ", ".join(ISOLATIONS)]


def isolation(props: Any) -> str | None:
    value = props.get("isolation") if isinstance(props, dict) else None
    if value in ISOLATIONS:
        return value
    return LEGACY_ISOLATIONS.get(value) if isinstance(value, str) else None


def approval_problems(value: Any) -> list[str]:
    if (isinstance(value, dict) and set(value) == {"by", "ref"} and value["by"] in APPROVAL_BY
            and isinstance(value["ref"], str) and len(value["ref"]) <= 200 and _REF.fullmatch(value["ref"])):
        return []
    return ["approval must be an object with by (" + " or ".join(APPROVAL_BY)
            + ") and ref (the node id that records the approval mode)"]


def field_problems(props: Any) -> list[str]:
    if not isinstance(props, dict):
        return []
    return (effort_problems(props.get("effort")) + notes_problems(props.get("notes"))
            + isolation_problems(props.get("isolation")))


def defaults_problems(props: Any) -> list[str]:
    if not isinstance(props, dict):
        return ["agent defaults must be an object"]
    out = []
    unknown = sorted(set(props) - DEFAULTS_KEYS)
    if unknown:
        out.append("agent defaults carry keys no reader knows: " + ", ".join(unknown))
    if "rung" in props and props["rung"] not in RUNGS:
        out.append("agent defaults rung must be one of " + ", ".join(RUNGS))
    out += ["agent defaults " + p for p in effort_problems(props.get("effort")) + notes_problems(props.get("notes"))]
    tiers = props.get("tiers")
    if tiers is not None and (not isinstance(tiers, dict) or not all(
            isinstance(k, str) and _KEY.fullmatch(k) and isinstance(v, dict) and set(v) <= DEFAULTS_TIER_KEYS
            and v.get("rung", RUNGS[0]) in RUNGS and not effort_problems(v.get("effort"))
            for k, v in tiers.items())):
        out.append("agent defaults tiers must map a tier to rung and effort")
    return out


def defaults_for(defaults: Any, tier: Any) -> dict[str, Any]:
    if not isinstance(defaults, dict) or defaults_problems(defaults):
        return {}
    out = {k: defaults[k] for k in ("rung", "effort") if defaults.get(k) is not None}
    tiers = defaults.get("tiers") or {}
    if isinstance(tier, str) and isinstance(tiers.get(tier), dict):
        out.update({k: v for k, v in tiers[tier].items() if v is not None})
    return out


def effective(props: Any, defaults: Any = None) -> dict[str, Any]:
    own = props if isinstance(props, dict) else {}
    base = defaults_for(defaults, own.get("tier"))
    out: dict[str, Any] = {}
    for key, ok in (("rung", lambda v: v in RUNGS), ("effort", lambda v: v in EFFORTS)):
        if ok(own.get(key)):
            out[key], out[key + "_from"] = own[key], "agent"
        elif key in base:
            out[key], out[key + "_from"] = base[key], "defaults"
    return out


def host_field_problems(name: str, field: Any) -> list[str]:
    at = f"fields.{name}"
    if not isinstance(field, dict):
        return [f"{at} must be an object"]
    out = []
    unknown = sorted(set(field) - HOST_FIELD_KEYS)
    if unknown:
        out.append(f"{at} carries keys no reader knows: " + ", ".join(unknown))
    state = field.get("state")
    if state not in HOST_STATES:
        out.append(f"{at}.state must be one of " + ", ".join(HOST_STATES))
    if field.get("key") is not None and not _text(field["key"], 100):
        out.append(f"{at}.key must be a field name or null")
    if state in ("enforced", "global_only", "none") and not _text(field.get("source"), 300):
        out.append(f"{at}.source must name the docs URL or command that shows the state {state}")
    verified = field.get("verified")
    if verified is not None and not (isinstance(verified, str) and _DAY.fullmatch(verified)):
        out.append(f"{at}.verified must be a YYYY-MM-DD date or null")
    if state in ("enforced", "global_only") and verified is None:
        out.append(f"{at}.verified must date the check behind the state {state}")
    if state == "unverified" and verified is not None:
        out.append(f"{at}.verified must be null while the state is unverified")
    values = field.get("values")
    if values is not None and (not isinstance(values, list) or not all(
            isinstance(v, str) and _HOST_VALUE.fullmatch(v) for v in values)):
        out.append(f"{at}.values must list the host values the field accepts")
    return out


HOST_FRAGMENT_KEYS = frozenset({"title", "file", "note", "deny"})
HOST_FRAGMENT_FORMS = ("json", "yaml_per_server")
_CONFIG_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def _config_path(value: Any) -> bool:
    return (isinstance(value, list) and 0 < len(value) <= 8
            and all(isinstance(k, str) and _CONFIG_KEY.fullmatch(k) for k in value))


def host_fragment_problems(fragments: Any) -> list[str]:
    if not isinstance(fragments, list) or len(fragments) > 8:
        return ["fragments must be a list of at most 8 config fragments"]
    out = []
    for i, frag in enumerate(fragments):
        at = f"fragments[{i}]"
        if not isinstance(frag, dict):
            out.append(f"{at} must be an object")
            continue
        unknown = sorted(set(frag) - HOST_FRAGMENT_KEYS)
        if unknown:
            out.append(f"{at} carries keys no reader knows: " + ", ".join(unknown))
        if not _text(frag.get("title"), 80):
            out.append(f"{at}.title must be a short section title")
        if not _text(frag.get("file"), 200):
            out.append(f"{at}.file must name the host's config file")
        if not _text(frag.get("note"), 400):
            out.append(f"{at}.note must say where the fragment goes")
        deny = frag.get("deny")
        if not isinstance(deny, dict) or deny.get("form") not in HOST_FRAGMENT_FORMS:
            out.append(f"{at}.deny.form must be one of " + ", ".join(HOST_FRAGMENT_FORMS))
            continue
        allowed = {"form", "path"} | ({"root"} if deny["form"] == "yaml_per_server" else set())
        if set(deny) - allowed:
            out.append(f"{at}.deny carries keys no reader knows: " + ", ".join(sorted(set(deny) - allowed)))
        if not _config_path(deny.get("path")):
            out.append(f"{at}.deny.path must list config keys")
        if deny["form"] == "yaml_per_server" and not (
                isinstance(deny.get("root"), str) and _CONFIG_KEY.fullmatch(deny["root"])):
            out.append(f"{at}.deny.root must be the config key that holds the servers")
    return out


def host_adapter_problems(adapter: Any) -> list[str]:
    if not isinstance(adapter, dict):
        return ["a host adapter must be an object"]
    out = []
    unknown = sorted(set(adapter) - {"id", "label", "delivery", "fields", "fragments"})
    if unknown:
        out.append("a host adapter carries keys no reader knows: " + ", ".join(unknown))
    if "fragments" in adapter:
        out += host_fragment_problems(adapter["fragments"])
    if not (isinstance(adapter.get("id"), str) and _HOST_ID.fullmatch(adapter["id"])):
        out.append("id must be lowercase letters, digits and hyphens")
    if not _text(adapter.get("label"), 80):
        out.append("label must be a short name")
    delivery = adapter.get("delivery")
    if not isinstance(delivery, dict) or delivery.get("kind") not in HOST_DELIVERY_KINDS:
        out.append("delivery.kind must be one of " + ", ".join(HOST_DELIVERY_KINDS))
    fields = adapter.get("fields")
    if not isinstance(fields, dict) or set(fields) != set(HOST_FIELDS):
        out.append("fields must hold exactly " + ", ".join(HOST_FIELDS))
        return out
    for name in HOST_FIELDS:
        out += host_field_problems(name, fields[name])
    return out


def _host_map_problems(name: str, value: Any, builtin: dict) -> list[str]:
    at = f"fields.{name}.map"
    allowed = {"model": RUNGS, "effort": EFFORTS}.get(name)
    if not isinstance(value, dict) or not value:
        return [f"{at} must be a nonempty object"]
    out = []
    if allowed is not None and set(value) - set(allowed):
        out.append(f"{at} keys must be among " + ", ".join(allowed))
    if name == "hooks":
        base = builtin.get("map") if isinstance(builtin.get("map"), dict) else {}
        if set(value) - set(base) or not all(isinstance(v, bool) for v in value.values()):
            out.append(f"{at} may only switch the hook choices the built-in adapter offers: "
                       + (", ".join(sorted(base)) or "none"))
        return out
    if not all(isinstance(v, str) and _HOST_VALUE.fullmatch(v) for v in value.values()):
        out.append(f"{at} values must be host names of 100 characters or fewer, with no spaces")
    accepted = builtin.get("values")
    if isinstance(accepted, list) and not set(value.values()) <= set(accepted):
        out.append(f"{at} values must be among the host values " + ", ".join(accepted))
    return out


def host_override_problems(props: Any, builtin: Any) -> list[str]:
    if not isinstance(props, dict):
        return ["a host adapter override must be an object"]
    if not isinstance(builtin, dict):
        return ["no built-in adapter has this id, so the override has nothing to override"]
    out = []
    unknown = sorted(set(props) - HOST_SPACE_KEYS)
    if unknown:
        out.append("a host adapter override carries keys no reader knows: " + ", ".join(unknown))
    fields = props.get("fields")
    if fields is not None:
        if not isinstance(fields, dict):
            out.append("fields must be an object")
        else:
            for name, field in fields.items():
                base = builtin["fields"].get(name) if isinstance(builtin.get("fields"), dict) else None
                if name not in HOST_OVERRIDABLE or not isinstance(base, dict):
                    out.append(f"fields.{name} is set by the release, not the space; the space sets "
                               + ", ".join(HOST_OVERRIDABLE))
                elif base.get("state") == "none":
                    out.append(f"fields.{name}: the host has no such field, so there is nothing to map")
                elif not isinstance(field, dict) or set(field) != {"map"}:
                    out.append(f"fields.{name} may only set map")
                else:
                    out += _host_map_problems(name, field["map"], base)
    agents = props.get("agents")
    if agents is not None:
        model_values = builtin["fields"]["model"].get("values") if isinstance(builtin.get("fields"), dict) else None
        if not isinstance(agents, dict) or not all(
                isinstance(k, str) and _REF.fullmatch(k) and k.startswith("concept:agent-")
                and isinstance(v, dict) and v and set(v) <= HOST_AGENT_KEYS
                and (v.get("model") is None or (isinstance(v["model"], str) and _HOST_VALUE.fullmatch(v["model"])
                                                and (not isinstance(model_values, list) or v["model"] in model_values)))
                and not effort_problems(v.get("effort"))
                and (v.get("model_calls") is None or (type(v["model_calls"]) is int and v["model_calls"] > 0))
                for k, v in agents.items()):
            out.append("agents must map an agent id to model, effort (" + ", ".join(EFFORTS)
                       + ") and a positive model_calls")
    deny = props.get("extra_deny")
    if deny is not None and (not isinstance(deny, list) or len(deny) > 256 or not all(
            isinstance(t, str) and _HOST_VALUE.fullmatch(t) for t in deny)):
        out.append("extra_deny must be a list of host tool names")
    verified = props.get("verified")
    if verified is not None:
        base_fields = builtin.get("fields") if isinstance(builtin.get("fields"), dict) else {}
        if not isinstance(verified, dict):
            out.append("verified must map a field name to the YYYY-MM-DD date of a real run")
        else:
            for name, day in verified.items():
                base = base_fields.get(name)
                if not isinstance(base, dict) or base.get("state") not in HOST_VERIFIABLE:
                    out.append(f"verified.{name}: only a field the host has and Vinc writes can be verified; "
                               "those are " + ", ".join(n for n in HOST_FIELDS if isinstance(base_fields.get(n), dict)
                                                        and base_fields[n].get("state") in HOST_VERIFIABLE))
                elif not (isinstance(day, str) and _DAY.fullmatch(day)):
                    out.append(f"verified.{name} must be a YYYY-MM-DD date")
    if "source" in props and not _text(props["source"], 300):
        out.append("source must be a short text")
    return out


def host_resolves_as(field: Any) -> str:
    state = field.get("state") if isinstance(field, dict) else None
    if state == "none":
        return state
    if state in ("enforced", "global_only") and field.get("verified"):
        return state
    return "text_only"


def surface_problems(surfaces: Any) -> list[str]:
    if surfaces is None:
        return []
    if not isinstance(surfaces, list) or len(surfaces) > 64:
        return ["surfaces must be a list of at most 64 work surface objects"]
    out = []
    for i, s in enumerate(surfaces):
        at = f"surfaces[{i}]"
        if not isinstance(s, dict) or not set(s) <= SURFACE_KEYS:
            out.append(f"{at} must be an object with only " + ", ".join(sorted(SURFACE_KEYS)))
            continue
        if s.get("kind") not in SURFACE_KINDS:
            out.append(f"{at}.kind must be one of " + ", ".join(SURFACE_KINDS))
        if not _text(s.get("name")):
            out.append(f"{at}.name must be a nonempty name")
        if not _text(s.get("location"), 1000):
            out.append(f"{at}.location must say where the surface is")
        if "access" in s and s["access"] not in SURFACE_ACCESS:
            out.append(f"{at}.access must be read or write")
        for key in ("check", "isolation"):
            if key in s and not _text(s[key], 4096):
                out.append(f"{at}.{key} must be a nonempty string")
    return out


def surfaces(props: Any) -> list[dict[str, Any]]:
    if not isinstance(props, dict):
        return []
    declared = props.get("surfaces")
    out = [dict(s) for s in declared] if isinstance(declared, list) and not surface_problems(declared) else []
    named = {s["name"] for s in out if s.get("kind") == "repository"}
    repos = props.get("repos") if repos_valid(props.get("repos")) else None
    tc = props.get("test_command")
    paths = props.get("paths") if isinstance(props.get("paths"), list) else []
    for repo in repos or []:
        if repo in named:
            continue
        entry: dict[str, Any] = {"kind": "repository", "name": repo, "location": repo, "access": "write"}
        command = tc.get(repo) if isinstance(tc, dict) else tc if isinstance(tc, str) and len(repos) == 1 else None
        if isinstance(command, str) and command.strip():
            entry["check"] = command
        if paths and len(repos) == 1:
            entry["paths"] = list(paths)
        out.append(entry)
    return out


def repositories(props: Any) -> frozenset[str] | None:
    names = {s["name"] for s in surfaces(props) if s.get("kind") == "repository"}
    return frozenset(names) if names else None


def repos_valid(repos: Any) -> bool:
    return repos is None or (isinstance(repos, list) and len(repos) <= 64
                             and all(isinstance(r, str) and bool(r.strip()) and r == r.strip()
                                     and len(r) <= 200 for r in repos))


def check_valid(check: Any, allowed: frozenset[str] | None = None, props: Any = None) -> bool:
    if not isinstance(check, dict) or not isinstance(check.get("type"), str):
        return False
    kind = check["type"]
    if kind in _BARE:
        return set(check) == {"type"}
    if kind == "command_success":
        repos = check.get("repos")
        return (set(check) == {"type", "command", "repos"} and isinstance(check["command"], str)
                and bool(check["command"].strip()) and len(check["command"]) <= 4096
                and isinstance(repos, list) and bool(repos)
                and all(_text(r) and (allowed is None or r in allowed) for r in repos)
                and len(set(repos)) == len(repos))
    if kind == "measurement_threshold":
        value = check.get("value")
        return (set(check) == {"type", "measure", "op", "value"} and isinstance(check["measure"], str)
                and bool(_MEASURE.fullmatch(check["measure"])) and check["op"] in THRESHOLD_OPS
                and isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
                and abs(value) != float("inf"))
    if kind == "approval_recorded":
        return (set(check) == {"type", "step"} and isinstance(check["step"], str)
                and bool(_KEY.fullmatch(check["step"])))
    if kind in {"forbidden_actions", "rendered_copy"}:
        acts, _words, rules = vocabulary(props)
        key, allowed = (("actions", frozenset(acts)) if kind == "forbidden_actions"
                        else ("rules", frozenset(rules)))
        items = check.get(key)
        return (set(check) == {"type", key} and isinstance(items, list) and bool(items)
                and all(isinstance(x, str) and x in allowed for x in items)
                and len(set(items)) == len(items))
    return False


def retired(check: Any) -> bool:
    return isinstance(check, dict) and isinstance(check.get("type"), str) and check["type"] in RETIRED_GATES


def without_retired(props: Any) -> Any:
    if not isinstance(props, dict):
        return props
    out = dict(props)
    if isinstance(out.get("gates"), list):
        out["gates"] = [g for g in out["gates"] if not (isinstance(g, dict) and retired(g.get("check")))]
    if isinstance(out.get("never_checks"), list):
        out["never_checks"] = [c for c in out["never_checks"] if not retired(c)]
    return out


def gate_problems(gates: Any, field: str = "gates", allowed: frozenset[str] | None = None,
                  props: Any = None) -> list[tuple[str, str, str]]:
    if not isinstance(gates, list):
        return [(INVALID, field, "must be a list of id, check and on_fail objects")]
    out = []
    if len(gates) > 64:
        out.append((INVALID, field, "holds more than 64 gates"))
    for i, gate in enumerate(gates):
        at = f"{field}[{i}]"
        if not isinstance(gate, dict) or set(gate) != {"id", "check", "on_fail"}:
            out.append((INVALID, at, "must be an object with exactly id, check and on_fail"))
            continue
        if not isinstance(gate["id"], str) or not _GATE_ID.fullmatch(gate["id"]):
            out.append((INVALID, at + ".id", "must be lowercase letters, digits and underscores, starting with a letter"))
        if gate["on_fail"] not in ("block", "interrupt"):
            out.append((INVALID, at + ".on_fail", "must be block or interrupt"))
        if retired(gate["check"]):
            out.append((INVALID, at + ".check", f"{gate['check']['type']} is a retired gate kind; remove it"))
        elif not check_valid(gate["check"], allowed, props):
            out.append((INVALID, at + ".check", "is not a known typed condition"))
    ids = [g["id"] for g in gates if isinstance(g, dict) and isinstance(g.get("id"), str)]
    if not out and len(set(ids)) != len(ids):
        out.append((INVALID, field, "repeats a gate id"))
    return out


def problems(props: Any) -> list[tuple[str, str, str]]:
    if not isinstance(props, dict):
        return [(INVALID, "props", "must be an object")]
    gates, never, person = props.get("gates"), props.get("never_checks"), props.get("person_only")
    allowed = repositories(props)
    out = gate_problems(gates, allowed=allowed, props=props)
    if not repos_valid(props.get("repos")):
        out.append((INVALID, "repos", "must be a list of repository names"))
    out += [(INVALID, "surfaces", p) for p in surface_problems(props.get("surfaces"))]
    out += [(INVALID, "vocabulary", p) for p in vocabulary_problems(props.get("vocabulary"))]
    out += [(INVALID, p.split(" ", 1)[0], p.split(" ", 1)[1]) for p in field_problems(props)]
    acts, words, _rules = vocabulary(props)
    known = frozenset(acts) | frozenset(words)
    if not isinstance(never, list):
        out.append((INVALID, "never_checks", "must be a list of typed conditions"))
    else:
        out += [(INVALID, f"never_checks[{i}]", f"{item['type']} is a retired gate kind; remove it" if retired(item)
                 else "is not a known typed condition")
                for i, item in enumerate(never) if not check_valid(item, allowed, props)]
    if not isinstance(person, list):
        out.append((INVALID, "person_only", "must be a list of action and reason objects"))
    else:
        for i, item in enumerate(person):
            at = f"person_only[{i}]"
            if not isinstance(item, dict) or not {"action", "reason"} <= set(item) <= {"action", "reason", "approval"}:
                out.append((INVALID, at, "must be an object with action, reason and an optional approval, not a string"))
                continue
            if "approval" in item:
                out += [(INVALID, at + ".approval", p.split(" ", 1)[1]) for p in approval_problems(item["approval"])]
            if not isinstance(item["action"], str) or item["action"] not in known:
                out.append((INVALID, at + ".action", f"{item['action']!r} is not an action the gate knows"))
            if not isinstance(item["reason"], str) or not item["reason"].strip():
                out.append((INVALID, at + ".reason", "must be a nonempty string"))
    if out:
        return out
    present = {g["check"]["type"] for g in gates}
    missing = [kind for kind in REQUIRED_GATES if kind not in present]
    if missing:
        out.append((IMMUTABLE, "gates", "is missing the required checks " + ", ".join(missing)))
    out += [(IMMUTABLE, f"gates[{i}].on_fail", f"must be {REQUIRED_GATES[g['check']['type']]} for a {g['check']['type']} check")
            for i, g in enumerate(gates)
            if g["check"]["type"] in REQUIRED_GATES and g["on_fail"] != REQUIRED_GATES[g["check"]["type"]]]
    seen: set[str] = set()
    for i, item in enumerate(person):
        if item["action"] in seen:
            out.append((IMMUTABLE, f"person_only[{i}].action", f"repeats the action {item['action']}"))
        seen.add(item["action"])
    return out


def describe(problem: tuple[str, str, str]) -> str:
    return f"{problem[1]}: {problem[2]}"
