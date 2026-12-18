from __future__ import annotations

import copy
import json

from store import hub_contract, pkns
from store.querybase import _props_to_obj

from . import docstore, graphmd, starters
from .starter_upgrade import KeyModeMismatch

KIND = "starter-offer"
NEW, CURRENT, UPGRADABLE, EDITED = "new", "current", "upgradable", "edited"
CLASSES = (NEW, CURRENT, UPGRADABLE, EDITED)
UNGUARDED = "rev"
UNGUARDED_REASON = "no rev, cannot guard"
COLUMNS = ("c.owner_id AS owner, c.concept_id AS id, c.title AS title, c.domain AS domain, c.tags AS tags, "
           "c.one_liner AS one_liner, c.props AS props, c.rev AS rev")


def _tags(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return list(value) if isinstance(value, (list, tuple)) else None


def row_of(raw: dict) -> dict:
    key = raw.get("id") or ""
    return {"owner": raw.get("owner") or "", "id": pkns.strip(key), "title": raw.get("title"),
            "domain": raw.get("domain"), "tags": _tags(raw.get("tags")), "one_liner": raw.get("one_liner"),
            "props": _props_to_obj(raw.get("props")), "rev": raw.get("rev"),
            "namespaced": pkns.SEP in key}


def role_rows(store, owner: str | None = None, *, raw: bool = False) -> list[dict]:
    where = "c.domain IN $d" + (" AND c.owner_id = $o" if owner else "")
    found = store.run("MATCH (c:Concept) WHERE " + where + " RETURN " + COLUMNS,
                      {"d": list(hub_contract.ROLE_TOPICS), **({"o": owner} if owner else {})},
                      **({"raw": True} if raw else {})) or []
    return [row_of(r) for r in found]


def stored_graph_md(store, owner: str) -> tuple[str, str]:
    got = docstore.get_doc(store, docstore.resolve_conventions_doc_id(store, owner), owner=owner)
    if got.get("executed") and (got.get("text") or "").strip():
        return got["text"], got.get("content_hash") or ""
    return "", ""


def flat_of(row: dict) -> dict:
    return starters.stored_flat(row["title"], row["tags"], row["one_liner"], row["props"])


def judge(nid: str, have: dict) -> tuple[list[str], list[str]]:
    wanted = starters.current_flat(nid)
    update, edited = [], []
    for key in starters.key_names(nid):
        if not starters.pack_changes(nid, key):
            continue
        want = wanted.get(key, starters.ABSENT)
        now = have.get(key, starters.ABSENT)
        if starters.canon(now) == starters.canon(want):
            continue
        (update if starters.shipped_in(nid, key, now, have) else edited).append(key)
    return update, edited


def _reasons(nid: str, have: dict, edited: list[str]) -> tuple[str | None, dict]:
    gen = starters.came_with(nid, have)
    name = starters.GENERATIONS[gen]["name"] if gen else "the Default Agents pack"
    out = {}
    for key in edited:
        if starters.is_empty(have.get(key, starters.ABSENT)):
            out[key] = (f"{key} is absent or empty: the builds of the pack this node matches do not all ship it "
                        f"that way, so it cannot be told from a person's removal and is kept as it is")
        else:
            out[key] = (f"{key} was changed after seeding: it differs from {name}, which the rest of this "
                        f"node matches, and from every other version the pack shipped")
    return gen, out


def account_plan(rows: list[dict]) -> dict:
    stored = {r["id"]: r for r in rows if r["id"] in starters.PACK_IDS}
    nodes, seeded = [], False
    for nid in starters.PACK_IDS:
        row = stored.get(nid)
        if row is None:
            nodes.append({"id": nid, "title": starters.current_value(nid, "title"), "class": NEW, "update": [],
                          "keys": [], "reasons": {}, "reason": "", "came_with": None})
            continue
        have = flat_of(row)
        seeded = seeded or bool(starters.identity_generations(nid, have))
        update, edited = judge(nid, have)
        gen, reasons = _reasons(nid, have, edited)
        if update and type(row.get("rev")) is not int:
            edited, update = edited + [UNGUARDED], []
            reasons[UNGUARDED] = UNGUARDED_REASON
        cls = EDITED if edited else UPGRADABLE if update else CURRENT
        nodes.append({"id": nid, "title": row["title"], "class": cls, "update": update, "keys": edited,
                      "reasons": reasons, "reason": "; ".join(reasons.values()), "came_with": gen})
    counts = {c: sum(1 for n in nodes if n["class"] == c) for c in CLASSES}
    return {"seeded": seeded, "counts": counts, "nodes": nodes}


def graph_md_plan(text: str, content_hash: str) -> dict | None:
    if not text.strip():
        return None
    missing = graphmd.missing_sections(text)
    if not missing:
        return None
    return {"sections": missing, "expected_content_hash": content_hash}


def updates(plan: dict) -> int:
    return sum(1 for n in plan["nodes"] if n["class"] == UPGRADABLE or (n["class"] == EDITED and n["update"]))


def offered(plan: dict, graph_md: dict | None) -> int:
    if not plan["seeded"]:
        return 0
    return plan["counts"][NEW] + updates(plan) + (len(graph_md["sections"]) if graph_md else 0)


def situation_offer(rows: list[dict], graph_md_text: str, graph_md_hash: str = "") -> dict | None:
    plan = account_plan(rows)
    gm = graph_md_plan(graph_md_text, graph_md_hash)
    count = offered(plan, gm)
    if not count:
        return None
    parts = []
    if plan["counts"][NEW]:
        parts.append(f"{plan['counts'][NEW]} to add")
    if updates(plan):
        parts.append(f"{updates(plan)} to update")
    if gm:
        parts.append(f"{len(gm['sections'])} GRAPH.md section{'s' if len(gm['sections']) != 1 else ''} to add")
    text = (f"The current Default Agents pack and GRAPH.md have {count} change{'s' if count != 1 else ''} to offer "
            f"this space ({', '.join(parts)}). Nothing is applied until the person picks them in the app, and "
            "what they edited is never overwritten. Mention it only when the person asks about agents, roles "
            "or the setup, and do not apply it yourself.")
    return {"count": count, "text": text}


def merged_node(row: dict, entry: dict) -> dict:
    nid = row["id"]
    node = {"id": nid, "type": "concept", "title": row["title"], "domain": row["domain"]}
    props = copy.deepcopy(row["props"])
    tags, one_liner = row["tags"], row["one_liner"]
    for key in entry["update"]:
        want = starters.current_value(nid, key)
        if key == "title":
            node["title"] = want
        elif key == "tags":
            tags = None if want is starters.ABSENT else copy.deepcopy(want)
        elif key == "one_liner":
            one_liner = None if want is starters.ABSENT else want
        elif want is starters.ABSENT:
            props.pop(key[6:], None)
        else:
            props[key[6:]] = copy.deepcopy(want)
    node["props"] = props
    if tags is not None:
        node["tags"] = tags
    if one_liner is not None:
        node["one_liner"] = one_liner
    if type(row.get("rev")) is int:
        node["expected_rev"] = row["rev"]
    return node


def snapshot_of(row: dict) -> dict:
    return {"title": row["title"], "tags": copy.deepcopy(row["tags"]), "one_liner": row["one_liner"],
            "props": copy.deepcopy(row["props"])}


def new_edges(created: set[str], known: set[str]) -> list[dict]:
    return [copy.deepcopy(e) for e in starters.PACK_EDGES
            if (e["from"] in created or e["to"] in created) and e["from"] in known and e["to"] in known]


def proposal_pack(rows: list[dict], plan: dict) -> dict:
    stored = {r["id"]: r for r in rows}
    nodes = []
    for entry in plan["nodes"]:
        if entry["class"] == NEW:
            nodes.append({**starters.pack_node(entry["id"]), "create_only": True})
        else:
            nodes.append(merged_node(stored[entry["id"]], entry))
    pack = starters.pack_share()
    pack["fragment"]["nodes"] = nodes
    pack["fragment"]["edges"] = new_edges({n["id"] for n in plan["nodes"] if n["class"] == NEW}, set(starters.PACK_IDS))
    return pack


def read(store, owner: str) -> dict:
    rows = role_rows(store, owner)
    text, content_hash = stored_graph_md(store, owner)
    plan = account_plan(rows)
    gm = graph_md_plan(text, content_hash)
    count = offered(plan, gm)
    out = {"kind": KIND, "executed": True, "owner": owner, "seeded": plan["seeded"], "offered": count,
           "counts": plan["counts"], "nodes": plan["nodes"]}
    if gm:
        out["graph_md"] = {**gm, "proposed_text": graphmd.with_missing_sections(text)[0]}
    if plan["seeded"]:
        out["pack"] = proposal_pack(rows, plan)
    return out


def _selected(plan: dict, ids, include_new: bool) -> tuple[list[str], list[str]]:
    by_id = {n["id"]: n for n in plan["nodes"]}
    if ids is None:
        ups = [n["id"] for n in plan["nodes"] if n["class"] == UPGRADABLE]
        new = [n["id"] for n in plan["nodes"] if n["class"] == NEW] if include_new else []
        return ups, new
    ups = [i for i in ids if i in by_id and by_id[i]["class"] in (UPGRADABLE, EDITED) and by_id[i]["update"]]
    new = [i for i in ids if i in by_id and by_id[i]["class"] == NEW]
    return ups, new


def apply_account(store, owner: str, rows: list[dict], plan: dict, *, ids=None, include_new: bool = False) -> dict:
    from . import import_plan, share
    ups, new = _selected(plan, ids, include_new)
    out = {"replaced": [], "created": [], "refused": [], "previous": {}}
    if not ups and not new:
        return out
    stored = {r["id"]: r for r in rows}
    by_id = {n["id"]: n for n in plan["nodes"]}

    def send(nodes: list[dict], mode: str, replace_ids: list[str], edges: list[dict]) -> dict:
        pack = starters.pack_share()
        pack["fragment"] = {"nodes": nodes, "edges": edges}
        return share.import_share_pack(pack, owner=owner, store=store, mode=mode, replace_ids=replace_ids,
                                       landed=True)

    def failed(res: dict) -> bool:
        return res.get("executed") is not True or bool(res.get("error"))

    for nid in ups:
        res = send([merged_node(stored[nid], by_id[nid])], import_plan.REPLACE, [nid], [])
        if res.get("error") == "write_conflict":
            out["refused"].append({"id": nid, "error": "write_conflict", "current_rev": res.get("current_rev")})
        elif failed(res):
            raise RuntimeError(f"offer to {owner} was refused: {res.get('error')}")
        elif res.get("partial"):
            out["refused"].append({"id": nid, "error": "write_failed", "warnings": list(res.get("warnings") or [])})
        else:
            out["replaced"] += list((res.get("landed") or {}).get("replaced_ids") or [])
            out["previous"][nid] = snapshot_of(stored[nid])
    if new:
        edges = new_edges(set(new), set(stored) | set(new))
        res = send([{**starters.pack_node(i), "create_only": True} for i in new], import_plan.ADD_NEW, [], edges)
        if res.get("error") == "write_conflict":
            out["refused"].append({"id": res.get("node_id"), "error": "write_conflict",
                                   "current_rev": res.get("current_rev")})
        elif failed(res):
            raise RuntimeError(f"offer to {owner} was refused: {res.get('error')}")
        elif res.get("partial"):
            present = {r["id"] for r in role_rows(store, owner)}
            out["created"] = [i for i in new if i in present]
            warnings = list(res.get("warnings") or [])
            lost = [i for i in new if i not in present]
            out["refused"] += [{"id": i, "error": "write_failed", "warnings": warnings} for i in lost]
            if not lost:
                out["refused"].append({"id": "edges", "error": "write_failed", "warnings": warnings})
        else:
            out["created"] = list((res.get("landed") or {}).get("created_ids") or [])
    return out


def _by_owner(rows: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["owner"], []).append(row)
    return out


def run(store, *, apply: bool = False, owner: str | None = None, ids=None, include_new: bool = False) -> dict:
    rows = [r for r in role_rows(store, owner, raw=True) if r["id"] in starters.PACK_IDS]
    if any(r["namespaced"] != pkns.enabled() for r in rows):
        raise KeyModeMismatch("the store's node keys and VINC_PK_NAMESPACED disagree; set VINC_PK_NAMESPACED "
                              "to the value the hub runs with (1 for owner-namespaced keys) and run again")
    accounts = []
    for who, mine in sorted(_by_owner(rows).items()):
        plan = account_plan(mine)
        text, content_hash = stored_graph_md(store, who)
        gm = graph_md_plan(text, content_hash)
        entry = {"owner": who, "seeded": plan["seeded"], "counts": plan["counts"],
                 "offered": offered(plan, gm),
                 "nodes": [n for n in plan["nodes"] if n["class"] != CURRENT],
                 "graph_md": gm["sections"] if gm else []}
        if apply and plan["seeded"]:
            entry["written"] = apply_account(store, who, mine, plan, ids=ids, include_new=include_new)
        accounts.append(entry)
    totals = {c: sum(a["counts"][c] for a in accounts) for c in CLASSES}
    totals["accounts"] = len(accounts)
    totals["seeded"] = sum(1 for a in accounts if a["seeded"])
    totals["offered"] = sum(1 for a in accounts if a["offered"])
    totals["graph_md_sections"] = sum(len(a["graph_md"]) for a in accounts)
    return {"kind": KIND, "executed": True, "applied": bool(apply), "counts": totals,
            "accounts": accounts}

