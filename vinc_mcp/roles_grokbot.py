from __future__ import annotations

import datetime
import json
import re

GROKBOT_VERSION = 1
FILENAME = "grokbot.json"
COMPANION = "grokbot.md"
_NUMBER = re.compile(r"^\s*\d+[.)]\s+")
_TIER = {"execute": "so you make the work and another role checks it",
         "verify": "so you check work another role made"}
_CAPS = {"fs.write": "writing files", "shell.exec": "running shell commands",
         "github.pr.merge": "merging pull requests", "vinc.community.write": "writing to the community",
         "agent.delegate": "delegating to another agent", "vinc.write": "writing in Vinc",
         "vinc.delete": "deleting in Vinc"}
_CHECKER = ("As a checker: read only the work you were handed, not the conversation of the role that made it. "
            "Do not edit the work. Work that the same seat wrote and approved has not been checked, so never "
            "check work you wrote.")
_ADVISORY = ("Grok Bot itself holds outgoing mail and messages for a person's approval. The other rules here "
             "are instructions you follow, not settings the host enforces: if a step would need one, stop and "
             "ask the owner.")


def today() -> str:
    return datetime.date.today().isoformat()


def strip_number(step) -> str:
    return _NUMBER.sub("", " ".join(str(step).split()), count=1)


def _slug(pid: str) -> str:
    tail = pid.split(":", 1)[-1]
    for prefix in ("procedure-", "policy-"):
        if tail.startswith(prefix):
            return tail[len(prefix):]
    return tail


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _caps(caps) -> list[str]:
    if not isinstance(caps, dict):
        return []
    names = [str(c) for key in ("deny", "approve") for c in caps.get(key) or [] if isinstance(c, str)]
    out, seen = [], set()
    for name in names:
        if name in ("vinc.write", "vinc.delete") and {"vinc.write", "vinc.delete"} <= set(names):
            phrase = "writing or deleting in Vinc"
        else:
            phrase = _CAPS.get(name, name)
        if phrase not in seen:
            seen.add(phrase)
            out.append(phrase)
    return out


def _output(value) -> str:
    if isinstance(value, dict):
        kind, says = str(value.get("kind") or "").strip(), " ".join(str(value.get("says") or "").split())
        says = says[:1].upper() + says[1:]
        return f"a {kind}. {says}".strip() if kind else says
    text = " ".join(str(value or "").split())
    return text[:1].lower() + text[1:]


def _budget(budget) -> list[str]:
    if not isinstance(budget, dict):
        return []
    return [f"at most {v} {str(k).replace('_', ' ')} per task" for k, v in budget.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)]


def _handoff(role: dict, team: list[str]) -> list[str]:
    wired = role.get("works_with") or {}
    rows = [(label, [p for p in wired.get(key) or [] if isinstance(p, str)])
            for key, label in (("hands_to", "Hands off to"), ("receives_from", "Receives work from"),
                               ("works_beside", "Works beside"), ("returns_to", "Returns rejected work to"),
                               ("receives_returns_from", "Receives returned work from"))]
    lines = [f"- {label}: {', '.join(str(n) for n in names)}" for label, names in rows if names]
    if lines:
        return ["Handoff:", *lines]
    own = str(role.get("title") or "")
    others = sorted({t for t in team if t and t != own}, key=len, reverse=True)
    if not others:
        return []
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in others) + r")\b")
    mask = re.compile(r"\b" + re.escape(own) + r"\b") if own else None
    for proc in role.get("procedures") or []:
        steps = [strip_number(s) for s in proc.get("steps") or [] if isinstance(s, str)]
        named = [s for s in steps if pattern.search(mask.sub("", s) if mask else s)]
        if named:
            return [f"Handoff (from the procedure {proc.get('title') or proc['id']}):", *(f"- {s}" for s in named)]
    return []


def _pin(rid: str, space: str, hash: str) -> str:
    return (f"Before any task, call vinc_role with role {rid}, space {space} and expected_hash {hash}. "
            "If it answers role_changed, read the role again without the hash and follow the new contract; "
            "this text is then out of date.")


def description(role: dict, space: str, team: list[str]) -> str:
    props, rid, title = role["props"], role["id"], role["title"]
    tier = str(props.get("tier") or "")
    who = (f"You are the {title} role from Vinc (role {rid}, rev {role['rev']}, contract hash {role['hash']}, "
           f"space {space}).")
    if tier:
        who += f" Tier: {tier}" + (f", {_TIER[tier]}." if tier in _TIER else ".")
    if props.get("rung"):
        who += f" Model rung: {props['rung']}."
    parts = [_pin(rid, space, role["hash"]), who]
    if props.get("mission"):
        parts.append("Mission: " + " ".join(str(props["mission"]).split()))
    reads = [str(r) for r in props.get("reads") or [] if isinstance(r, str)]
    if reads:
        parts.append("Before working, read these Vinc documents with vinc_doc_get: " + ", ".join(reads)
                     + ". They are the reference; do not rely on memory for what they say.")
    if tier == "verify":
        parts.append(_CHECKER)
    never = [" ".join(str(n).split()) for n in props.get("never") or [] if isinstance(n, str)]
    if never:
        parts.append("Never:\n" + "\n".join(f"- {n}" for n in never))
    held = [f"- {p['action']}: {' '.join(str(p.get('reason') or '').split())}".rstrip(": ")
            for p in props.get("person_only") or [] if isinstance(p, dict) and p.get("action")]
    if held:
        parts.append("Only the owner does these. Stop and hand them to the owner:\n" + "\n".join(held))
    caps = _caps(props.get("capabilities"))
    parts.append(_ADVISORY + (" The role also closes these capabilities: " + ", ".join(caps) + "." if caps else ""))
    if props.get("output"):
        parts.append("Output: " + _output(props["output"]))
    handoff = _handoff(role, team)
    if handoff:
        parts.append("\n".join(handoff))
    budget = _budget(props.get("budget"))
    if budget:
        parts.append("Budget: " + _join(budget) + ".")
    return "\n\n".join(parts)


def _memory(role: dict, space: str, day: str, where: str) -> list[dict]:
    rows = [f"This agent works in the Vinc {where} {space}.",
            f"The live contract is Vinc role {role['id']}; the pinned hash is {role['hash']}."]
    rows += [f"The Vinc document {r} is a reference for this role; read it with vinc_doc_get, do not remember it."
             for r in role["props"].get("reads") or [] if isinstance(r, str)]
    out = [{"content": c, "kind": "profile", "createdAt": day} for c in rows]
    return out + [{"content": f"Exported from Vinc role rev {role['rev']} on {day}.", "kind": "log", "createdAt": day}]


def _skills(role: dict, space: str) -> list[dict]:
    rid, hash = role["id"], role["hash"]
    out = [{"name": "read-live-vinc-contract",
            "description": "Use at the start of every task to confirm this agent's Vinc role has not changed.",
            "content": ("# Read the live Vinc contract\n\n"
                        f"1. Call vinc_role with role {rid}, space {space} and expected_hash {hash}.\n"
                        "2. If it returns the contract, continue.\n"
                        "3. If it returns role_changed, read the role again without expected_hash, follow the "
                        "new contract for this task, and tell the owner the export is out of date.")}]
    for proc in role.get("procedures") or []:
        if not isinstance(proc, dict) or not proc.get("id"):
            continue
        title = " ".join(str(proc.get("title") or proc["id"]).split())
        steps = [strip_number(s) for s in proc.get("steps") or [] if isinstance(s, str)]
        body = (f"# {title}\n\nSource: Vinc procedure {proc['id']}. Read the latest version with vinc_procedure "
                "before you start; the summary below may be out of date.")
        if steps:
            body += "\n\nSummary of the flow:\n" + "\n".join(f"- {s}" for s in steps)
        out.append(_skill(proc, title, body, "procedure"))
    for pol in role.get("policies") or []:
        if not isinstance(pol, dict) or not pol.get("id"):
            continue
        title = " ".join(str(pol.get("title") or pol["id"]).split())
        body = (f"# {title}\n\nSource: Vinc policy {pol['id']}. Read the latest version with vinc_policy before "
                "you start; the rule below may be out of date.")
        if pol.get("rule"):
            body += "\n\nRule: " + json.dumps(pol["rule"], sort_keys=True, ensure_ascii=False)
        out.append(_skill(pol, title, body, "policy"))
    return _unique(out)


def _skill(node: dict, title: str, body: str, kind: str) -> dict:
    said = [" ".join(str(node.get(k)).split()) for k in ("description", "runs_on") if node.get(k)]
    return {"name": _slug(node["id"]),
            "description": " ".join(said + ([] if said else [f"Use for the Vinc {kind} {title}."])),
            "content": body}


def _unique(skills: list[dict]) -> list[dict]:
    seen, out = set(), []
    for s in skills:
        if s["name"] not in seen:
            seen.add(s["name"])
            out.append(s)
    return out


def agent(role: dict, space: str, team: list[str], url: str, day: str, where: str = "space") -> dict:
    return {"profile": {"name": role["title"], "description": description(role, space, team)},
            "memory": _memory(role, space, day, where), "skills": _skills(role, space), "routines": [],
            "connectors": [{"kind": "custom_mcp", "name": "vinc", "url": url, "auth": "oauth"}]}


def build(roles: list[dict], space: str, url: str, day: str | None = None, where: str = "space",
          roster=None) -> dict:
    day = day or today()
    team = [r["title"] for r in roles] + [str(t) for t in roster or [] if isinstance(t, str)]
    return {"grokbot": GROKBOT_VERSION,
            "source": {"space": space, "exported": day,
                       "roles": [{"id": r["id"], "rev": r["rev"], "hash": r["hash"]} for r in roles]},
            "agents": [agent(r, space, team, url, day, where) for r in roles]}


def _fence(text: str) -> list[str]:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    tick = "`" * max(3, longest + 1)
    return [tick, text, tick]


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def install_text(setup: dict, where: str = "space") -> str:
    agents, src = setup["agents"], setup["source"]
    many = len(agents) > 1
    url = agents[0]["connectors"][0]["url"] if agents else ""
    lines = [("Create the agents below with this setup and save their skills and routines." if many else
              "Create the agent below with this setup and save its skills and routines.")
             + " Do not change the text of any field. The connection to Vinc lets each agent read its live "
             "contract; nothing here is a secret.", "",
             f"Source: Vinc {where} {src['space']}, exported {src['exported']}."]
    lines += [f"- {r['id']}, rev {r['rev']}, hash {r['hash']}" for r in src["roles"]]
    lines += ["", "## Connectors", "",
              "Add this connector first" + (", shared by every agent" if many else "") + ". Ask in Grok Bot chat "
              "to add a custom connector, then sign in with OAuth on the card that appears:",
              "- Name: vinc", f"- URL: {url}", "- Sign in with OAuth."]
    for n, a in enumerate(agents, 1):
        p = a["profile"]
        lines += ["", "---", "", f"## Agent {n}: {p['name']}", "", "### Profile", f"- Name: {p['name']}",
                  "- Description (paste as one field):", "", *_fence(p["description"]), "",
                  "### Memory (save each line as one fact)", "| content | kind | createdAt |", "|---|---|---|"]
        lines += [f"| {_cell(m['content'])} | {m['kind']} | {m['createdAt']} |" for m in a["memory"]]
        lines += ["", "### Skills (save each as a SKILL.md)"]
        for s in a["skills"]:
            text = f"---\nname: {s['name']}\ndescription: {s['description']}\n---\n{s['content']}"
            lines += ["", f"`{s['name']}/SKILL.md`", *_fence(text)]
        lines += ["", "### Routines",
                  "None. The role and its procedures set no schedule. To add one after install, tell the agent "
                  "the schedule."]
    return "\n".join(lines) + "\n"
