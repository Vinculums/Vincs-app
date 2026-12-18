from __future__ import annotations

import copy
import json

from .starter_history import HISTORY

PACK_TITLE = "Default Agents"

SEEDED_MISSIONS = {
    "concept:agent-maker": (
        "Do the work in one context: read the procedure the task needs by address, work inside what that "
        "procedure declares, and leave one result the Checker can verify. One loop; add a second agent only "
        "for an independent check."),
    "concept:agent-checker": (
        "Check finished work without the Maker's context: read the result and its acceptance criteria, run "
        "the checks, read the change adversarially, and return a verdict that names every failing check. "
        "Read and run; never edit; failures go back to the Maker."),
    "concept:agent-steward": (
        "Keep the graph honest: conventions, duplicates and topics. Propose merges and retopics with "
        "evidence, and never apply them."),
    "concept:agent-researcher": (
        "Measured research that ends in a document, its concepts and an episode. Assemble the material a "
        "decision needs, and never take the decision."),
    "concept:agent-reviewer": (
        "Check every claim against the graph and label it cited, assumed or unsourced. Never edit."),
    "concept:agent-curator": (
        "Take documents in: store the source with vinc_doc_put, preview extraction, link mentions, and "
        "propose one topic per document."),
}

CURRENT_MISSIONS = {
    "concept:agent-curator": (
        "Write the record region of a report into the graph so that it matches GRAPH.md and the procedure "
        "record-in-the-graph, then read it back."),
}

SEEDED_DESCRIPTIONS = {
    "concept:procedure-keep-the-graph-honest": (
        "Keep the graph honest: conventions, duplicates and topics. Propose merges and retopics with "
        "evidence, never apply them. Use when the graph needs tidying."),
    "concept:procedure-research-from-measurement": (
        "Research a question and end in a document, its concepts and an episode. Never take the decision. "
        "Use when a question needs sources read and compared."),
    "concept:procedure-curate-documents": (
        "Take documents in and propose one topic for each with evidence. Use when new material arrives."),
    "concept:procedure-review-claims": (
        "Label every claim in a result as cited, assumed or unsourced and never edit. Use for every check "
        "the Checker runs."),
}

CURRENT_DESCRIPTIONS = {
    "concept:procedure-record-in-the-graph": (
        "Turn the record region of a report into nodes and edges that follow GRAPH.md, whoever writes them: "
        "search first, give every write a source, read back what was stored. Use whenever the graph is "
        "written."),
}

SEEDED_TITLES = {
    "concept:agent-maker": "Maker",
    "concept:agent-checker": "Checker",
    "concept:procedure-keep-the-graph-honest": "Keep the graph honest (Maker procedure)",
    "concept:procedure-research-from-measurement": "Research from measurement (Maker procedure)",
    "concept:procedure-curate-documents": "Curate documents (Maker procedure)",
    "concept:procedure-review-claims": "Review claims (Checker procedure)",
    "concept:agent-steward": "Graph steward",
    "concept:agent-researcher": "Research analyst",
    "concept:agent-reviewer": "Claim reviewer",
    "concept:agent-curator": "Document curator",
}

CURRENT_TITLES = {
    "concept:agent-curator": "Curator",
    "concept:procedure-record-in-the-graph": "Record in the graph (Curator procedure)",
    "concept:procedure-keep-the-graph-honest": "Keep the graph honest (Curator procedure)",
    "concept:procedure-curate-documents": "Curate documents (Curator procedure)",
}

IDS = (tuple(SEEDED_MISSIONS) + tuple(i for i in CURRENT_DESCRIPTIONS if i not in SEEDED_DESCRIPTIONS)
       + tuple(SEEDED_DESCRIPTIONS))


def _same(a, b) -> bool:
    return isinstance(a, str) and isinstance(b, str) and " ".join(a.split()) == " ".join(b.split())


def is_procedure(nid: str, props: dict) -> bool:
    return nid.startswith("concept:procedure-") or (isinstance(props, dict) and props.get("kind") == "procedure")


def _generations(nid: str) -> tuple[str, tuple, tuple]:
    kind = "mission" if nid in SEEDED_MISSIONS or nid in CURRENT_MISSIONS else "description"
    seeded, current = ((SEEDED_MISSIONS, CURRENT_MISSIONS) if kind == "mission"
                       else (SEEDED_DESCRIPTIONS, CURRENT_DESCRIPTIONS))
    earlier = (SEEDED_TITLES.get(nid), seeded.get(nid))
    return kind, earlier, (CURRENT_TITLES.get(nid, earlier[0]), current.get(nid, earlier[1]))


def _matches(nid: str, title, props, *, earlier: bool, current: bool) -> bool:
    if not isinstance(props, dict):
        return False
    kind, before, now = _generations(nid)
    wanted = ([before] if earlier else []) + ([now] if current else [])
    return any(_same(title, t) and _same(props.get(kind), text) for t, text in wanted)


def is_earlier_starter(nid: str, title, props) -> bool:
    return _matches(nid, title, props, earlier=True, current=False)


def is_later_starter(nid: str, title, props) -> bool:
    return _matches(nid, title, props, earlier=False, current=True) and not is_earlier_starter(nid, title, props)


def is_starter(nid: str, title, props) -> bool:
    return _matches(nid, title, props, earlier=True, current=True)


def _names(titles: list[str]) -> str:
    return ", ".join(titles)


def summary(rows: list[dict]) -> dict | None:
    roles, procedures, ids = [], [], []
    for row in rows:
        nid, props = row.get("id") or "", row.get("props")
        if not is_starter(nid, row.get("title"), props):
            continue
        ids.append(nid)
        (procedures if is_procedure(nid, props) else roles).append(row.get("title") or nid)
    if not ids:
        return None
    parts = []
    if roles:
        parts.append(f"{len(roles)} starter role{'s' if len(roles) != 1 else ''} ({_names(roles)})")
    if procedures:
        parts.append(f"{len(procedures)} starter procedure{'s' if len(procedures) != 1 else ''} "
                     f"({_names(procedures)})")
    text = (" and ".join(parts) + " came with this graph from the " + PACK_TITLE + " pack. They are "
            "examples, not the person's own work: safe to remove or adapt. Mention them only when the "
            "person asks about agents or roles, and read one with vinc_role or vinc_node before you explain it.")
    return {"roles": roles, "procedures": procedures, "ids": ids, "text": text}


class _Absent:
    def __repr__(self) -> str:
        return "ABSENT"


ABSENT = _Absent()
CURRENT = HISTORY["generations"][-1]["id"]
GENERATIONS = {g["id"]: g for g in HISTORY["generations"]}
BUILD_GENERATION = {b: g["id"] for g in HISTORY["generations"] for b in g["builds"]}
PACK_IDS = tuple(HISTORY["pack"]["order"])
PACK_EDGES = HISTORY["pack"]["edges"]
UNMARKED_BUILD = "2a6d82ec"
UNMARKED_KEY = "props.starter"


def canon(value) -> str:
    if value is ABSENT:
        return "<absent>"
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def key_names(nid: str) -> list[str]:
    node = HISTORY["nodes"][nid]
    return ["title", "tags", "one_liner"] + ["props." + k for k in sorted(node["props"])]


def key_entries(nid: str, key: str) -> list[dict]:
    node = HISTORY["nodes"][nid]
    return node["props"][key[6:]] if key.startswith("props.") else node[key]


def _entry_value(entry: dict):
    return ABSENT if entry.get("absent") else entry["value"]


def pack_changes(nid: str, key: str) -> bool:
    return len({canon(_entry_value(e)) for e in key_entries(nid, key)}) > 1


def is_empty(value) -> bool:
    return value is ABSENT or value is None or (isinstance(value, (str, list, dict)) and not value)


def build_value(nid: str, key: str, build: str):
    for entry in key_entries(nid, key):
        if build in entry["builds"]:
            return _entry_value(entry)
    return None


def _is_any_shipped(nid: str, key: str, value) -> bool:
    want = canon(value)
    return any(canon(_entry_value(e)) == want for e in key_entries(nid, key))


def consistent_builds(nid: str, key: str, have: dict) -> list[str]:
    out = []
    for build in BUILD_GENERATION:
        if build_value(nid, key, build) is None:
            continue
        for other in key_names(nid):
            if other == key:
                continue
            now = have.get(other, ABSENT)
            if canon(build_value(nid, other, build)) != canon(now) and _is_any_shipped(nid, other, now):
                break
        else:
            out.append(build)
    return out


def matches_unmarked_build(nid: str, have: dict) -> bool:
    if build_value(nid, "title", UNMARKED_BUILD) is None:
        return False
    names = set(key_names(nid))
    return set(have) <= names and all(
        canon(build_value(nid, k, UNMARKED_BUILD)) == canon(have.get(k, ABSENT)) for k in names)


def shipped_in(nid: str, key: str, value, have: dict | None = None) -> list[str]:
    want = canon(value)
    found = [e for e in key_entries(nid, key) if canon(_entry_value(e)) == want]
    if have is None or not is_empty(value):
        return [g for e in found for g in e["in"]]
    if key == UNMARKED_KEY and value is ABSENT and matches_unmarked_build(nid, have):
        return [BUILD_GENERATION[UNMARKED_BUILD]]
    builds = consistent_builds(nid, key, have)
    if not builds or any(canon(build_value(nid, key, b)) != want for b in builds):
        return []
    return list(dict.fromkeys(BUILD_GENERATION[b] for b in builds))


def generation_value(nid: str, key: str, generation: str):
    for entry in key_entries(nid, key):
        if generation in entry["in"]:
            return _entry_value(entry)
    return None


def current_value(nid: str, key: str):
    got = generation_value(nid, key, CURRENT)
    return ABSENT if got is None else got


def current_flat(nid: str) -> dict:
    out = {}
    for key in key_names(nid):
        value = current_value(nid, key)
        if value is not ABSENT:
            out[key] = copy.deepcopy(value)
    return out


def stored_flat(title, tags, one_liner, props) -> dict:
    out = {"title": title if title is not None else ABSENT, "tags": tags if tags is not None else ABSENT,
           "one_liner": one_liner if one_liner is not None else ABSENT}
    for k, v in (props if isinstance(props, dict) else {}).items():
        out["props." + k] = v
    return {k: v for k, v in out.items() if v is not ABSENT}


def pack_node(nid: str) -> dict:
    flat = current_flat(nid)
    props = {k[6:]: v for k, v in flat.items() if k.startswith("props.")}
    return {"id": nid, "type": HISTORY["pack"]["types"][nid], "title": flat["title"],
            "domain": HISTORY["pack"]["domains"][nid], "tags": flat["tags"], "one_liner": flat["one_liner"],
            "props": props}


def pack_share() -> dict:
    meta = HISTORY["pack"]
    return {"vinc_pack": meta["vinc_pack"], "kind": meta["kind"], "manifest": copy.deepcopy(meta["manifest"]),
            "fragment": {"nodes": [pack_node(n) for n in PACK_IDS], "edges": copy.deepcopy(meta["edges"])},
            "documents": []}


def identity_keys(nid: str) -> tuple[str, str]:
    return ("title", "props.mission" if nid.startswith("concept:agent-") else "props.description")


def identity_generations(nid: str, have: dict) -> set[str]:
    if nid not in HISTORY["nodes"]:
        return set()
    out = None
    for key in identity_keys(nid):
        got = set(shipped_in(nid, key, have.get(key, ABSENT)))
        out = got if out is None else out & got
    return out or set()


def came_with(nid: str, have: dict) -> str | None:
    best, best_score = None, 0
    for gen in GENERATIONS:
        score = 0
        for key in key_names(nid):
            want = canon(have.get(key, ABSENT))
            if any(gen in e["in"] and canon(_entry_value(e)) == want for e in key_entries(nid, key)):
                score += 1
        if score and score >= best_score:
            best, best_score = gen, score
    return best
