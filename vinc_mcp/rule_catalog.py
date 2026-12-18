from __future__ import annotations

import copy
from typing import Any, Iterable

from . import capability_maps as cm
from . import role_contract

HOWS = ("act", "act_and_report", "ask_first", "person_only", "forbid", "text", "check")
VERDICTS = ("deny", "approve", "allow")
FIELDS = ("capabilities", "act_policy", "person_only", "never_checks", "never", "disallowed_tools", "gates")
BLOCKED = ("tool_closed", "text_only", "text_only_unverified")
PERSON_KEYS = frozenset({"action", "reason", "approval"})

_ENTRIES = (
    ("merge", "Merge a pull request", "merge", ("github.pr.merge",), ()),
    ("push", "Push to a branch", "push", (), ()),
    ("commit", "Commit", "commit", (), ()),
    ("edit", "Edit files", "edit", ("fs.write",), ()),
    ("deploy", "Deploy", "deploy", (), ()),
    ("sign_off", "Sign off", "sign_off", (), ()),
    ("graph_delete", "Delete from the graph", "graph_delete", ("vinc.delete",),
     ("vinc_delete", "vinc_delete_edge", "vinc_doc_delete")),
    ("graph_merge", "Merge graph nodes", "graph_merge", (), ("vinc_merge_nodes",)),
    ("graph_write", "Write to the graph", None, ("vinc.write",), ()),
    ("delegate", "Call another agent", None, ("agent.delegate",), ()),
    ("shell", "Run shell commands", None, ("shell.exec",), ()),
    ("send", "Send mail or messages", "send", ("slack.message.send",), ()),
    ("migration", "Run a migration on live data", "migration", (), ()),
    ("publish", "Publish a release or a package", "publish", (), ()),
    ("push_tag", "Push a release tag", "push_tag", (), ()),
    ("deletion", "Delete or replace", "deletion", (), ()),
)


def _entry(eid: str, label: str, action: str | None, caps: Iterable[str], tools: Iterable[str]) -> dict:
    return {"id": eid, "label": label, "action": action, "capabilities": list(caps), "tools": list(tools)}


def catalog(props: Any = None) -> list[dict]:
    out = [_entry(*e) for e in _ENTRIES]
    named = {e["action"] for e in out}
    acts, words, _rules = role_contract.vocabulary(props if isinstance(props, dict) else {})
    for action in sorted((set(acts) | set(words)) - named):
        out.append(_entry(action, action.replace("_", " ").capitalize(), action, (), ()))
    return out


def _index(entries: list[dict]) -> tuple[dict, dict, dict, dict]:
    by_id = {e["id"]: e for e in entries}
    by_action = {e["action"]: e["id"] for e in entries if e["action"]}
    by_cap = {c: e["id"] for e in entries for c in e["capabilities"]}
    by_tool = {t: e["id"] for e in entries for t in e["tools"]}
    return by_id, by_action, by_cap, by_tool


def _how(line: dict) -> str:
    if line.get("person"):
        return "person_only"
    act = line.get("act")
    if act in ("act", "act_and_report", "ask_first"):
        return act
    if act == "never":
        return "forbid"
    verdict = line.get("verdict")
    if verdict == "approve":
        return "ask_first"
    if verdict == "allow":
        return "act"
    return "forbid"


def _kept_add(kept: dict, field: str, item: Any, key: str | None = None) -> None:
    if key is None:
        kept.setdefault(field, []).append(item)
    else:
        kept.setdefault(field, {}).setdefault(key, []).append(item)


def fold(props: Any) -> dict:
    props = props if isinstance(props, dict) else {}
    entries = catalog(props)
    by_id, by_action, by_cap, by_tool = _index(entries)
    kept: dict = {}
    raw: dict = {}
    groups: dict[tuple, dict] = {}
    order: list[tuple] = []

    def group(key: tuple, label: str) -> dict:
        if key not in groups:
            groups[key] = {"what": key[0], "label": label, "action": None, "checked": False, "act": None,
                           "verdict": None, "capabilities": [], "tools": []}
            order.append(key)
        return groups[key]

    def for_action(action: str) -> dict:
        eid = by_action.get(action)
        if eid is not None:
            for key in order:
                if key[0] == eid and groups[key]["action"] == action:
                    return groups[key]
            for key in order:
                if key[0] == eid and groups[key]["action"] is None:
                    groups[key]["action"] = action
                    return groups[key]
            got = group((eid, len(order)), by_id[eid]["label"])
        else:
            got = group(("action:" + action, 0), action.replace("_", " ").capitalize())
        got["action"] = action
        return got

    person = props.get("person_only")
    if "person_only" in props and not isinstance(person, list):
        raw["person_only"] = person
    seen: set = set()
    for item in person if isinstance(person, list) else []:
        if (not isinstance(item, dict) or not set(item) <= PERSON_KEYS or not isinstance(item.get("action"), str)
                or not isinstance(item.get("reason", ""), str) or item["action"] in seen):
            _kept_add(kept, "person_only", item)
            continue
        seen.add(item["action"])
        line = for_action(item["action"])
        line["person"] = True
        line["person_keys"] = list(item)
        if "reason" in item:
            line["note"] = item["reason"]
        if "approval" in item:
            line["approval"] = item["approval"]

    checks = props.get("never_checks")
    if "never_checks" in props and not isinstance(checks, list):
        raw["never_checks"] = checks
    folded_at = None
    for i, check in enumerate(checks if isinstance(checks, list) else []):
        acts = check.get("actions") if isinstance(check, dict) else None
        if (folded_at is None and isinstance(check, dict) and set(check) == {"type", "actions"}
                and check["type"] == "forbidden_actions" and isinstance(acts, list)
                and all(isinstance(a, str) for a in acts) and len(set(acts)) == len(acts)):
            folded_at = i
            for action in acts:
                for_action(action)["checked"] = True
            continue
        _kept_add(kept, "never_checks", check)

    policy = props.get("act_policy")
    if "act_policy" in props and not isinstance(policy, dict):
        raw["act_policy"] = policy
    for action, mode in (policy.items() if isinstance(policy, dict) else ()):
        if not isinstance(mode, str):
            kept.setdefault("act_policy", {})[action] = mode
            continue
        for_action(action)["act"] = mode

    caps = props.get("capabilities")
    if "capabilities" in props and (not isinstance(caps, dict) or any(
            not isinstance(caps[v], list) for v in VERDICTS if v in caps)):
        raw["capabilities"] = caps
        caps = None
    caps = caps or {}
    cap_keys = list(caps)
    seen_caps: set = set()
    for key in cap_keys:
        if key not in VERDICTS:
            kept.setdefault("capabilities", {})[key] = copy.deepcopy(caps[key])
    for verdict in VERDICTS:
        for cap in caps.get(verdict) or []:
            if not isinstance(cap, str) or cap in seen_caps:
                _kept_add(kept, "capabilities", cap, verdict)
                continue
            seen_caps.add(cap)
            eid = by_cap.get(cap)
            target = None
            if eid is not None:
                for key in order:
                    g = groups[key]
                    if key[0] == eid and g["verdict"] in (None, verdict):
                        target = g
                        break
                if target is None:
                    target = group((eid, len(order)), by_id[eid]["label"])
            else:
                target = group(("capability:" + cap, verdict), cap)
            target["verdict"] = verdict
            target["capabilities"].append(cap)

    tools = props.get("disallowed_tools")
    if "disallowed_tools" in props and not isinstance(tools, list):
        raw["disallowed_tools"] = tools
    seen_tools: set = set()
    for tool in tools if isinstance(tools, list) else []:
        if not isinstance(tool, str) or tool in seen_tools or cm._bare_server(tool) is None:
            _kept_add(kept, "disallowed_tools", tool)
            continue
        seen_tools.add(tool)
        eid = by_tool.get(tool)
        if eid is not None:
            target = next((groups[k] for k in order if k[0] == eid), None) or group((eid, len(order)), by_id[eid]["label"])
        else:
            target = group(("tool:" + tool, 0), tool)
        target["tools"].append(tool)

    rules = []
    for key in order:
        g = groups[key]
        line = {"what": g["what"], "label": g["label"], "how": _how(g)}
        for k in ("action", "checked", "act", "verdict", "capabilities", "tools"):
            line[k] = g[k]
        for k in ("note", "approval"):
            if k in g:
                line[k] = copy.deepcopy(g[k])
        if g.get("person") and g.get("person_keys") != ["action", "reason", "approval"][:len(g["person_keys"])]:
            line["person_keys"] = g["person_keys"]
        rules.append(line)

    never = props.get("never")
    if "never" in props and not isinstance(never, list):
        raw["never"] = never
    for text in never if isinstance(never, list) else []:
        if isinstance(text, str):
            rules.append({"what": "text", "label": text, "how": "text", "text": text})
        else:
            _kept_add(kept, "never", text)

    gates = props.get("gates")
    if "gates" in props and not isinstance(gates, list):
        raw["gates"] = gates
    for gate in gates if isinstance(gates, list) else []:
        gid = gate.get("id") if isinstance(gate, dict) else None
        rules.append({"what": "gate:" + gid if isinstance(gid, str) else "gate", "label": gid if isinstance(gid, str) else "gate",
                      "how": "check", "gate": copy.deepcopy(gate)})

    out = {"rules": rules, "kept": kept}
    if raw:
        out["raw"] = copy.deepcopy(raw)
    present = [f for f in FIELDS if f in props]
    out["fields"] = present
    if isinstance(props.get("capabilities"), dict) and "capabilities" not in raw:
        out["capability_keys"] = cap_keys
    return out


def expand(line: dict, props: Any = None) -> dict:
    if not isinstance(line, dict) or line.get("how") not in HOWS:
        raise ValueError("a rule line needs how, one of " + ", ".join(HOWS))
    how = line["how"]
    out = dict(line)
    if how in ("text", "check"):
        return out
    by_id = {e["id"]: e for e in catalog(props)}
    what = line.get("what")
    entry = by_id.get(what) if isinstance(what, str) else None
    if entry is None and isinstance(what, str) and what.startswith("action:"):
        entry = _entry(what, what, what[len("action:"):], (), ())
    if entry is None and isinstance(what, str) and what.startswith("capability:"):
        entry = _entry(what, what, None, (what[len("capability:"):],), ())
    if entry is None and isinstance(what, str) and what.startswith("tool:"):
        entry = _entry(what, what, None, (), (what[len("tool:"):],))
    if entry is None:
        raise ValueError(f"rule line {what!r} names nothing in the rule catalog")
    acts = role_contract.vocabulary(props if isinstance(props, dict) else {})[0]
    action = out.setdefault("action", entry["action"])
    out.setdefault("label", entry["label"])
    out.setdefault("tools", list(entry["tools"]) if how in ("forbid", "person_only") else [])
    defaults = {"act": ("allow", "act"), "act_and_report": ("allow", "act_and_report"),
                "ask_first": ("approve", "ask_first"), "person_only": ("deny", "never"), "forbid": ("deny", "never")}
    verdict, mode = defaults[how]
    if "verdict" not in out:
        out["verdict"] = verdict if entry["capabilities"] and verdict != "allow" else None
    out.setdefault("capabilities", list(entry["capabilities"]) if out["verdict"] else [])
    out.setdefault("act", mode if action else None)
    out.setdefault("checked", bool(action) and how in ("forbid", "person_only") and action in acts)
    if how == "person_only" and not action:
        raise ValueError(f"rule line {what!r} is person_only but names no action")
    return out


def _same(a: Any, b: Any) -> bool:
    return type(a) is type(b) and a == b


def _ordered(base: Any, items: list) -> list:
    if not isinstance(base, list):
        return list(items)
    pool = list(items)
    out = []
    for b in base:
        for i, x in enumerate(pool):
            if _same(x, b):
                out.append(b)
                pool.pop(i)
                break
    return out + pool


def _person_item(line: dict) -> dict:
    keys = line.get("person_keys") or ["action", "reason", "approval"]
    item = {}
    for k in keys:
        if k == "action":
            item["action"] = line["action"]
        elif k == "reason" and "note" in line:
            item["reason"] = line["note"]
        elif k == "approval" and "approval" in line:
            item["approval"] = copy.deepcopy(line["approval"])
    for k in ("reason", "approval"):
        src = "note" if k == "reason" else "approval"
        if k not in item and src in line:
            item[k] = copy.deepcopy(line[src])
    return item


def unfold(rules: list, kept: Any = None, base: Any = None, raw: Any = None, props: Any = None) -> dict:
    if not isinstance(rules, list):
        raise ValueError("rules must be a list of rule lines")
    kept = kept if isinstance(kept, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    base = base if isinstance(base, dict) else None
    lines = [expand(r, props if props is not None else base) for r in rules]
    person, never, gates, tools, forbidden = [], [], [], [], []
    policy: dict = {}
    caps: dict = {v: [] for v in VERDICTS}
    for line in lines:
        how = line["how"]
        if how == "text":
            never.append(line["text"])
            continue
        if how == "check":
            gates.append(copy.deepcopy(line["gate"]))
            continue
        if how == "person_only":
            person.append(_person_item(line))
        if line.get("checked") and line.get("action"):
            forbidden.append(line["action"])
        if line.get("act") and line.get("action"):
            policy[line["action"]] = line["act"]
        if line.get("verdict") in VERDICTS:
            caps[line["verdict"]].extend(line.get("capabilities") or [])
        tools.extend(line.get("tools") or [])
    out: dict = {}

    def keep(field: str, value: Any, empty: bool) -> None:
        if not empty or (base is not None and field in base):
            out[field] = value

    person = _ordered(base.get("person_only") if base else None, person + list(kept.get("person_only") or []))
    keep("person_only", person, not person)

    extra_checks = list(kept.get("never_checks") or [])
    bchecks = base.get("never_checks") if base else None
    at = None
    if isinstance(bchecks, list):
        for i, c in enumerate(bchecks):
            if (isinstance(c, dict) and set(c) == {"type", "actions"} and c.get("type") == "forbidden_actions"
                    and isinstance(c.get("actions"), list)):
                at = i
                break
    acts = _ordered(bchecks[at]["actions"] if at is not None else None, forbidden)
    shape = {"type": "forbidden_actions", "actions": acts}
    if at is not None:
        shape = {k: shape[k] for k in bchecks[at]}
    folded = [shape] if acts else []
    if at is not None:
        rest = _ordered(bchecks[:at] + bchecks[at + 1:], extra_checks)
        head = [c for c in rest if any(_same(c, b) for b in bchecks[:at])]
        checks = head + folded + rest[len(head):]
    else:
        checks = folded + _ordered(bchecks, extra_checks)
    keep("never_checks", checks, not checks)

    kpolicy = kept.get("act_policy") or {}
    merged = {**policy, **kpolicy}
    bpolicy = base.get("act_policy") if base and isinstance(base.get("act_policy"), dict) else {}
    policy = {k: merged[k] for k in bpolicy if k in merged}
    policy.update({k: v for k, v in merged.items() if k not in policy})
    keep("act_policy", policy, not policy)

    kcaps = kept.get("capabilities") or {}
    bcaps = base.get("capabilities") if base and isinstance(base.get("capabilities"), dict) else {}
    built: dict = {}
    for v in VERDICTS:
        items = caps[v] + list(kcaps.get(v) or [])
        if items or v in bcaps:
            built[v] = _ordered(bcaps.get(v), items)
    for k, v in kcaps.items():
        if k not in VERDICTS:
            built[k] = copy.deepcopy(v)
    order = [k for k in bcaps if k in built] + [k for k in built if k not in bcaps]
    capabilities = {k: built[k] for k in order}
    keep("capabilities", capabilities, not capabilities)

    never = _ordered(base.get("never") if base else None, never + list(kept.get("never") or []))
    keep("never", never, not never)
    tools = _ordered(base.get("disallowed_tools") if base else None, tools + list(kept.get("disallowed_tools") or []))
    keep("disallowed_tools", tools, not tools)
    gates = _ordered(base.get("gates") if base else None, gates + list(kept.get("gates") or []))
    keep("gates", gates, not gates)
    for field, value in raw.items():
        out[field] = copy.deepcopy(value)
    return out


def apply(props: dict, view: dict) -> dict:
    fields = unfold(view.get("rules") or [], view.get("kept"), base=props, raw=view.get("raw"), props=props)
    out = {k: v for k, v in props.items() if k not in FIELDS}
    for f in FIELDS:
        if f in fields:
            out[f] = fields[f]
    return {k: out[k] for k in list(props) + [k for k in out if k not in props] if k in out}


def _matches(cap: str, known: Iterable[str]) -> bool:
    return any(cm.capability_verdict({"deny": [cap]}, k) for k in known)


def _host_maps(line: dict, adapter: dict) -> bool:
    fields = adapter.get("fields") or {}
    builtins = (fields.get("builtin_tools") or {}).get("map")
    builtins = builtins if isinstance(builtins, dict) and fields["builtin_tools"].get("resolves_as") == "enforced" else {}
    mcp = (fields.get("mcp_name") or {}).get("map")
    mcp_ok = isinstance(mcp, str) and fields["mcp_name"].get("resolves_as") == "enforced"
    servers = (fields.get("vinc_servers") or {}).get("map")
    vinc_ok = mcp_ok and isinstance(servers, list) and bool(servers)
    vinc_caps = {c for caps in cm.VINC_MAP.values() for c in caps}
    mcp_caps = {c for table in cm.SERVER_MAPS.values() for c in table.values()} - set(cm.BUILTIN_MAP.values())
    if line.get("verdict") in ("deny", "approve"):
        for cap in line.get("capabilities") or []:
            if (_matches(cap, builtins) or (mcp_ok and _matches(cap, mcp_caps))
                    or (vinc_ok and _matches(cap, vinc_caps))):
                return True
    names = {n for v in builtins.values() for n in (v if isinstance(v, list) else [v])}
    for tool in line.get("tools") or []:
        bare = cm._bare_server(tool)
        if tool in names or (bare == "vinc" and vinc_ok) or (bare not in (None, "vinc") and mcp_ok):
            return True
    return False


def _host_state(line: dict, adapter: dict) -> str:
    fields = adapter.get("fields") or {}
    deny = fields.get("tools_deny") or {}
    names = ["tools_deny"]
    if line.get("verdict") == "approve" and not line.get("tools"):
        names.append("approval")
    states = [(fields.get(n) or {}).get("state") for n in names]
    if "unverified" in states:
        return "text_only_unverified"
    approval_ok = True
    if "approval" in names:
        ap = fields.get("approval") or {}
        approval_ok = (ap.get("resolves_as") == "enforced"
                       and isinstance(ap.get("map"), dict) and ap["map"].get("ask_first") == "close_tool")
    if deny.get("resolves_as") == "enforced" and approval_ok and _host_maps(line, adapter):
        return "tool_closed"
    return "text_only"


def enforcement(line: dict, adapters: Iterable[dict]) -> dict:
    how = line.get("how")
    if how == "check":
        return {"output_check": True, "hosts": {}}
    if how in ("act", "act_and_report"):
        return {"output_check": False, "hosts": {}}
    output = bool(line.get("checked")) or how == "person_only"
    closes = bool(line.get("tools")) or (line.get("verdict") in ("deny", "approve") and bool(line.get("capabilities")))
    hosts = {}
    for adapter in adapters:
        if not closes:
            hosts[adapter["id"]] = "text_only"
        else:
            hosts[adapter["id"]] = _host_state(line, adapter)
    return {"output_check": output, "hosts": hosts}


def view(props: Any, adapters: Iterable[dict] = ()) -> dict:
    adapters = list(adapters)
    got = fold(props)
    got["enforcement"] = [enforcement(line, adapters) for line in got["rules"]]
    got["hosts"] = [{"id": a["id"], "label": a.get("label")} for a in adapters]
    got["catalog"] = catalog(props)
    got["hows"] = list(HOWS)
    return got
