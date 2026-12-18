from __future__ import annotations

import copy
import datetime

from store import hub_contract, pkns, validity
from store.querybase import _props_to_obj

from . import role_contract, starters

KIND = "migrate-starter-roles"

SHIPPED_NEVER = {
    "concept:agent-steward": (
        "call vinc_delete, vinc_merge_nodes or vinc_doc_delete",
        "ratify a proposed type or a topic name",
        "retopic a node without reading its stored props first: props replace whole on every write"),
    "concept:agent-researcher": (
        "write a decision node in a person's name",
        "state a measurement without the call or command that produced it",
        "create a concept you did not search for first"),
    "concept:agent-reviewer": (
        "edit any node or document",
        "escalate: return the work to its author instead"),
    "concept:agent-curator": (
        "apply an extraction preview without a person's review",
        "invent a topic name inline: propose it and say why",
        "paste a document's text into a record"),
}


def _person(*pairs) -> list[dict]:
    return [{"action": action, "reason": reason} for action, reason in pairs]


def _forbid(*actions) -> list[dict]:
    return [{"type": "forbidden_actions", "actions": list(actions)}]


UPGRADES = {
    "concept:agent-steward": {
        "person_only": _person(("ratification", "ratifying a proposal"), ("graph_merge", "merging two nodes"),
                               ("deletion", "deleting anything")),
        "never_checks": _forbid("graph_delete", "graph_merge"),
        "capabilities": {"deny": ["vinc.delete"]},
    },
    "concept:agent-researcher": {
        "person_only": _person(("decision", "the decision itself")),
        "never_checks": [],
        "capabilities": {"deny": ["vinc.delete"]},
    },
    "concept:agent-reviewer": {
        "person_only": [],
        "never_checks": _forbid("edit"),
        "capabilities": {"deny": ["fs.write", "vinc.write"]},
    },
    "concept:agent-curator": {
        "person_only": _person(("accept_concept", "applying an extraction"),
                               ("ratification", "approving a new topic")),
        "never_checks": [],
        "capabilities": {"deny": ["vinc.delete"]},
    },
}

IDS = tuple(UPGRADES)


def contract(nid: str) -> dict:
    return {**copy.deepcopy(UPGRADES[nid]), "gates": copy.deepcopy(list(role_contract.REQUIRED_GATE_ITEMS)),
            "starter": True}


def _words(text) -> str:
    return " ".join(text.split()) if isinstance(text, str) else text


ABSENT = "<absent>"
REPLACED = ("person_only", "gates", "never_checks", "capabilities", "disallowed_tools", "starter")

SHIPPED_STRUCTURED = {
    "concept:agent-steward": (_person(("ratification", "ratifying a proposal"), ("merge", "merging two nodes"),
                                      ("deletion", "deleting anything")),
                              _forbid("graph_delete", "graph_merge"), {"deny": ["vinc.delete"]}, ABSENT),
    "concept:agent-researcher": (_person(("decision", "the decision itself")), [], ABSENT, ABSENT),
    "concept:agent-reviewer": ([], _forbid("edit"), {"deny": ["fs.write", "vinc.write"]},
                               ["Edit", "Write", "NotebookEdit"]),
    "concept:agent-curator": (_person(("accept_concept", "applying an extraction"),
                                      ("ratification", "approving a new topic")), [], ABSENT, ABSENT),
}


def shipped_shapes(nid: str) -> list[dict]:
    person, checks, caps, tools = SHIPPED_STRUCTURED[nid]
    texts = [p["reason"] for p in person]
    base = {"person_only": texts, "gates": [], "never_checks": ABSENT, "capabilities": ABSENT,
            "disallowed_tools": tools, "starter": ABSENT}
    shapes = [base, {**base, "capabilities": caps},
              {**base, "person_only": person, "gates": list(role_contract.REQUIRED_GATE_ITEMS),
               "never_checks": checks, "capabilities": caps}]
    out = []
    for shape in shapes:
        if shape not in out:
            out.append(copy.deepcopy(shape))
    return out


def _shape(props: dict) -> dict:
    out = {k: props.get(k, ABSENT) for k in REPLACED}
    person = out["person_only"]
    if isinstance(person, list):
        out["person_only"] = [_words(p) if isinstance(p, str)
                              else {**p, "reason": _words(p["reason"])} if isinstance(p, dict) and "reason" in p
                              else p for p in person]
    return out


FIRST_TITLES = {nid: "Agent role: " + nid.removeprefix("concept:agent-") for nid in UPGRADES}


def _first_pack(nid: str, title, props) -> bool:
    return (isinstance(props, dict) and starters._same(title, FIRST_TITLES.get(nid))
            and starters._same(props.get("mission"), starters.SEEDED_MISSIONS.get(nid)))


def edited_field(nid: str, title, props) -> str | None:
    if not (starters.is_earlier_starter(nid, title, props) or _first_pack(nid, title, props)):
        return "title or mission"
    if [_words(n) for n in props.get("never") or []] != list(SHIPPED_NEVER[nid]):
        return "never"
    have = _shape(props)
    diffs = [[k for k in REPLACED if have[k] != shape[k]] for shape in shipped_shapes(nid)]
    nearest = min(diffs, key=len)
    return " and ".join(nearest) or None


def is_current(nid: str, props: dict) -> bool:
    return all(props.get(k) == v for k, v in contract(nid).items())


def _rows(store, owner: str | None) -> list[dict]:
    where = "c.domain IN $d" + (" AND c.owner_id = $o" if owner else "")
    rows = store.run("MATCH (c:Concept) WHERE " + where + " RETURN c.owner_id AS owner, c.concept_id AS id, "
                     "c.title AS title, c.domain AS domain, c.props AS props, "
                     + validity.expr("c", "from", blank=True) + " AS valid_from",
                     {"d": list(hub_contract.ROLE_TOPICS), **({"o": owner} if owner else {})}, raw=True) or []
    out = []
    for r in rows:
        key = r.get("id") or ""
        nid = pkns.strip(key)
        title, props = r.get("title"), _props_to_obj(r.get("props"))
        if nid in UPGRADES and not starters.is_later_starter(nid, title, props):
            out.append({"owner": r.get("owner") or "", "id": nid, "title": title,
                        "domain": r.get("domain"), "props": props, "namespaced": pkns.SEP in key,
                        "valid_from": str(r.get("valid_from") or "")})
    out.sort(key=lambda r: (r["owner"], IDS.index(r["id"])))
    return out


class KeyModeMismatch(ValueError):
    pass


def plan(store, owner: str | None = None) -> list[dict]:
    accounts: dict[str, dict] = {}
    rows = _rows(store, owner)
    if any(row["namespaced"] != pkns.enabled() for row in rows):
        raise KeyModeMismatch("the store's node keys and VINC_PK_NAMESPACED disagree; set VINC_PK_NAMESPACED "
                              "to the value the hub runs with (1 for owner-namespaced keys) and run again")
    for row in rows:
        acct = accounts.setdefault(row["owner"], {"owner": row["owner"], "upgrade": [], "skipped": [],
                                                  "current": [], "_rows": []})
        if is_current(row["id"], row["props"]):
            acct["current"].append(row["id"])
            continue
        field = edited_field(row["id"], row["title"], row["props"])
        if field:
            acct["skipped"].append({"id": row["id"], "title": row["title"],
                                    "reason": f"edited: {field} differs from the pack it came with"})
        else:
            acct["upgrade"].append(row["id"])
            acct["_rows"].append(row)
    return list(accounts.values())


def upgraded_node(row: dict) -> dict:
    title = (starters.SEEDED_TITLES[row["id"]] if _first_pack(row["id"], row["title"], row["props"])
             else row["title"])
    return {"id": row["id"], "type": "concept", "title": title, "domain": row["domain"],
            **({} if row.get("valid_from") else {"valid_from": datetime.date.today().isoformat()}),
            "props": {**{k: v for k, v in row["props"].items() if k != "disallowed_tools"},
                      **contract(row["id"])}}


def _write(store, owner: str, rows: list[dict]) -> None:
    from .fragment import merge_fragment
    res = merge_fragment({"owner": owner, "nodes": [upgraded_node(r) for r in rows], "edges": []},
                         store=store, read_back=True, authored=True)
    if not res.get("executed", True) or res.get("error"):
        raise RuntimeError(f"upgrade of {owner} was refused: {res.get('error')}")


def run(store, *, apply: bool = False, owner: str | None = None) -> dict:
    accounts = plan(store, owner)
    if apply:
        for acct in accounts:
            if acct["_rows"]:
                _write(store, acct["owner"], acct["_rows"])
    listed = [{k: v for k, v in a.items() if k != "_rows"} for a in accounts]
    counts = {"accounts": len(listed), "upgrade": sum(len(a["upgrade"]) for a in listed),
              "skipped": sum(len(a["skipped"]) for a in listed),
              "current": sum(len(a["current"]) for a in listed)}
    return {"kind": KIND, "executed": True, "applied": bool(apply), "counts": counts, "accounts": listed}
