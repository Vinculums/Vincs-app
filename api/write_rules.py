from __future__ import annotations

import json
import re
import sys

from store import domain_hierarchy, path_index, pkns
from store.embedded_schema import AUTO_ORIGIN_PREFIX
from store.querybase import DOC_MIRROR_PREFIX

from . import edge_routing, space_policy, space_profile

R2, R3 = "R2", "R3"

ALGO_RELS = ("RELATED_TO", "PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM", "ABOUT",
             "ATTACHES_TO")

UNCONNECTED_TYPES = ("concept",)

_OWNED_TABLES = (("Concept", "concept_id"), ("Decision", "decision_id"), ("Record", "record_id"))

UNCONNECTED_LIMIT = 10

SUGGEST_TOP = 3

EVIDENCE_HEAD = 200

_RULE_POLICY = {R2: space_policy.AUTO_R2_SOURCE_NAMES_DOC, R3: space_policy.AUTO_R3_ADDENDUM_UNTIED}

_ADDENDUM_RE = re.compile(r"^Addendum (\d+) to (\S+)")
_AMENDS_RE = re.compile(r"\bamends addend(?:um|a) (\d+(?:(?:,? and |, )\d+)*)")
_ID_TAIL = ".,:;)!?\"'"
_ID_CHAR = re.compile(r"[A-Za-z0-9_-]")
_FRONT_MATTER_RE = re.compile(r"\A---[ \t]*\n.*?\n---[ \t]*(?:\n|\Z)", re.S)
_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$", re.M)

SAME_TITLE_EVIDENCE = "same title"

SMALL_SPACE = 12

TIE_HINT_IDS = 3

TIE_HINT_MAX = 400

TIE_KINDS = ("record", "concept")


def code_path_refusal(label: str, nid: str, props) -> str:
    if label not in ("Record", "Decision") or not isinstance(props, dict):
        return ""
    if not path_index.about_code(props) or path_index.subjects(props):
        return ""
    return (f"node refused (id={nid}): a {label.lower()} about code needs the file it governs; "
            "send props.subject_path as repo:path, or a code_ref that names one")


def origin(rule: str) -> str:
    return AUTO_ORIGIN_PREFIX + rule


def evidence(rule: str, text: str) -> str:
    return f"auto({rule}): {text}"


def is_auto(edge_origin) -> bool:
    return isinstance(edge_origin, str) and edge_origin.startswith(AUTO_ORIGIN_PREFIX)


def _addendum(title: str) -> tuple[str, str] | None:
    m = _ADDENDUM_RE.match(title or "")
    if not m:
        return None
    parent = m.group(2).rstrip(_ID_TAIL)
    return (m.group(1), parent) if parent else None


def addendum_targets(title: str, titles: dict[str, str]) -> tuple[list[str], list[str]]:
    head = _addendum(title)
    if head is None:
        return [], []
    _num, parent = head
    am = _AMENDS_RE.search(title)
    if not am:
        return [parent], []
    found, missing = [], []
    for n in re.findall(r"\d+", am.group(1)):
        hits = sorted(d for d, t in titles.items() if _addendum(t) == (n, parent))
        if hits:
            found.append(hits[0])
        else:
            missing.append(f"addendum {n} to {parent}")
    return found, missing


def _whole_at(text: str, i: int, n: int) -> bool:
    before = text[i - 1] if i else ""
    if before and (_ID_CHAR.match(before) or before == "."):
        return False
    after = text[i + n:i + n + 2]
    if after[:1] and _ID_CHAR.match(after[:1]):
        return False
    if after[:1] == "." and len(after) > 1 and (_ID_CHAR.match(after[1]) or after[1] == "."):
        return False
    return True


def named_doc(text: str, doc_ids) -> str:
    if not isinstance(text, str) or not text:
        return ""
    for d in sorted({d for d in doc_ids if d}, key=lambda d: (-len(d), d)):
        start = 0
        while (i := text.find(d, start)) >= 0:
            if _whole_at(text, i, len(d)):
                return d
            start = i + 1
    return ""


def _doc_titles(store, owner: str) -> dict[str, str]:
    rows = store.run("MATCH (d:_DocMeta) WHERE d.owner_id = $o RETURN d.doc_id AS id, d.title AS t",
                     {"o": owner}) or []
    return {str(r["id"]): str(r.get("t") or "") for r in rows if r.get("id")}


def _mirror_domain(store, owner: str, logical: str) -> str | None:
    rows = store.run("MATCH (n:Concept) WHERE n.concept_id = $id RETURN n.domain AS d",
                     {"id": pkns.key(owner, logical)}) or []
    return str(rows[0].get("d") or "") if rows else None


def _incident(store, owner: str, ids: list[str]) -> list[dict]:
    from .neighbors import node_edges
    out: list[dict] = []
    for i in range(0, len(ids), 100):
        res = node_edges(nodes=ids[i:i + 100], owner=owner, dir="both", limit=5000, store=store)
        if res.get("executed"):
            out += res.get("edges") or []
    return [e for e in out if e.get("type") in ALGO_RELS]


def _tied(store, owner: str, a: str, b: str) -> bool:
    return any({e.get("from"), e.get("to")} == {a, b} for e in _incident(store, owner, [a]))


def _apply(store, rule: str, edge: dict, types: dict[str, str], warnings: list[str], *,
           owner: str, owner_explicit: bool = True, born=None, changed=None) -> dict:
    row = {"rule": rule, "from": edge["from"], "to": edge["to"], "type": edge["type"],
           "evidence": edge["evidence"], "origin": origin(rule)}
    if edge["from"] == edge["to"]:
        return {**row, "state": "skipped_self"}
    if _tied(store, owner, edge["from"], edge["to"]):
        return {**row, "state": "already_tied"}
    if not space_policy.read(store, owner)[_RULE_POLICY[rule]]:
        return {**row, "state": "suggested"}
    from . import fragment
    r = fragment._merge_edge(store, {**edge, "origin": origin(rule)}, types, warnings, owner=owner,
                             owner_explicit=owner_explicit, born=born, changed=changed,
                             keep_origin=True)
    return {**row, "state": "written" if r == "created" else "skipped"}


def decision_rules(store, types: dict[str, str], warnings: list[str], *, owner: str,
                   owner_explicit: bool, born=None, changed=None) -> dict:
    out: dict = {"auto_rules": []}
    decisions = [nid for nid, t in types.items() if t == "decision"]
    if not decisions:
        return out
    try:
        from .docstore import mirror_id
        doc_ids = list(_doc_titles(store, owner))
        for nid in decisions:
            props = space_policy.stored_props(store, owner, nid) or {}
            source = props.get("source")
            doc = named_doc(source, doc_ids)
            if not doc:
                continue
            mirror = mirror_id(doc)
            if _mirror_domain(store, owner, mirror) is None:
                warnings.append(f"{nid}: props.source names {doc} but {mirror} does not exist, "
                                f"so no about edge was written ({R2})")
                continue
            edge = {"from": nid, "to": mirror, "type": "about",
                    "evidence": evidence(R2, f'props.source names {doc}: '
                                             f'"{source[:EVIDENCE_HEAD]}"')}
            out["auto_rules"].append(_apply(
                store, R2, edge, {nid: "decision", mirror: "concept"}, warnings, owner=owner,
                owner_explicit=owner_explicit, born=born, changed=changed))
    except Exception as exc:
        print(f"[write_rules] R2 not applied: {exc}", file=sys.stderr)
    return out


def first_heading(text) -> str:
    if not isinstance(text, str):
        return ""
    m = _HEADING_RE.search(_FRONT_MATTER_RE.sub("", text, count=1))
    return m.group(1).strip() if m else ""


def _ties(store, owner: str, nid: str, titles=()) -> list[dict]:
    if not nid.startswith("concept:"):
        return []
    try:
        from .ties import suggest_ties
        res = suggest_ties(owner=owner, node=nid, limit=SUGGEST_TOP, store=store,
                           titles=[t for t in titles if t])
    except Exception:
        return []
    keep = ("id", "title", "score", "reason", "title_match")
    return [{k: s[k] for k in keep if k in s} for s in (res.get("suggestions") or [])[:SUGGEST_TOP]]


def same_title_edge(nid: str, ties: list[dict]) -> dict | None:
    if not nid.startswith(DOC_MIRROR_PREFIX) or not ties \
            or ties[0].get("title_match") != "exact_title":
        return None
    return {"from": nid, "to": ties[0]["id"], "type": "relates_to",
            "evidence": SAME_TITLE_EVIDENCE}


def _outside_starter_topics() -> tuple[str, dict]:
    clauses, params = [], {}
    for i, topic in enumerate(space_profile.STARTER_TOPICS):
        params[f"t{i}"], params[f"p{i}"] = topic, topic + domain_hierarchy.SEP
        clauses.append(f"NOT (coalesce(n.domain, '') = $t{i} OR coalesce(n.domain, '') STARTS WITH $p{i})")
    return " AND ".join(clauses), params


def _has_others(store, owner: str, ids: list[str]) -> bool:
    keys = pkns.keys(owner, ids)
    outside, topics = _outside_starter_topics()
    for label, pk in _OWNED_TABLES:
        if store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o AND NOT n.{pk} IN $ids AND {outside} "
                     f"RETURN n.{pk} AS id LIMIT 1", {"o": owner, "ids": keys, **topics}):
            return True
    return False


def _small_space(store, owner: str) -> bool:
    outside, topics = _outside_starter_topics()
    seen = 0
    for label, pk in _OWNED_TABLES:
        rows = store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o AND {outside} "
                         f"RETURN n.{pk} AS id LIMIT $l", {"o": owner, "l": SMALL_SPACE + 1 - seen, **topics}) or []
        seen += len(rows)
        if seen > SMALL_SPACE:
            return False
    return True


def _recent_user_nodes(store, owner: str, limit: int) -> list[dict]:
    outside, topics = _outside_starter_topics()
    rows: list[dict] = []
    for label, pk in _OWNED_TABLES:
        for r in store.run(f"MATCH (n:{label}) WHERE n.owner_id = $o AND {outside} "
                           f"RETURN n.{pk} AS id, coalesce(n.updated_at, '') AS at "
                           f"ORDER BY at DESC LIMIT $l", {"o": owner, "l": limit, **topics}) or []:
            rows.append({"id": pkns.strip(str(r.get("id") or "")), "kind": label.lower(),
                         "at": str(r.get("at") or "")})
    rows.sort(key=lambda r: (r["at"], r["id"]), reverse=True)
    return rows


def _tie_edge(earlier: dict, born: list[str], types: dict[str, str]) -> dict:
    concepts = [n for n in born if types.get(n) == "concept"]
    decisions = [n for n in born if types.get(n) == "decision"]
    if earlier["kind"] == "concept" and decisions:
        return {"from": decisions[0], "to": earlier["id"], "type": "about"}
    if earlier["kind"] == "record":
        return {"from": earlier["id"], "to": (concepts or decisions or born)[0], "type": "relates_to"}
    return {"from": (concepts or born)[0], "to": earlier["id"], "type": "relates_to"}


TIE_EXAMPLES = {
    "record": ({"from": "{id}", "to": "<new concept id>", "type": "relates_to"}, "from the record to the concept"),
    "concept": ({"from": "<new decision id>", "to": "{id}", "type": "about"}, "from the decision to the concept"),
}


def _kind_of(ref: str, kind: str, written: str) -> str:
    if ref == "{id}":
        return written
    return ref.split(" ")[1] if ref.startswith("<new ") else kind


def tie_example(nid: str, kind: str) -> tuple[dict, str] | None:
    shape = TIE_EXAMPLES.get(kind)
    if not shape:
        return None
    edge, direction = shape
    src, dst = (_kind_of(edge[k], kind, kind) for k in ("from", "to"))
    if isinstance(edge_routing.edge_route(src, dst, edge["type"]), edge_routing.EdgeRefusal):
        return None
    return {k: (v.replace("{id}", nid) if k in ("from", "to") else v) for k, v in edge.items()}, direction


def tie_hint(store, born_ids: list[str], types: dict[str, str], *, owner: str) -> dict | None:
    try:
        ids = [n for n in born_ids if types.get(n) in TIE_KINDS][:TIE_HINT_IDS]
        if not ids or not _small_space(store, owner):
            return None
        example = tie_example(ids[0], types[ids[0]])
        if not example:
            return None
        edge, direction = example
        line = (f"Stored {', '.join(ids)}. To tie your next write to it, put this edge in that same "
                f"write, {direction}: {json.dumps(edge)}. An edge may name an existing id "
                f"without listing it in nodes again.")
        return {"ids": ids, "line": line[:TIE_HINT_MAX]}
    except Exception as exc:
        print(f"[write_rules] tie hint not computed: {exc}", file=sys.stderr)
        return None


def _island_target(store, owner: str, born: list[str], types: dict[str, str]) -> dict | None:
    group = set(born)
    if not _small_space(store, owner):
        return None
    for r in _recent_user_nodes(store, owner, len(group) + 1):
        if r["id"] not in group and r["kind"] in TIE_KINDS:
            edge = _tie_edge(r, born, types)
            kinds = {r["id"]: r["kind"], **types}
            if isinstance(edge_routing.edge_route(kinds.get(edge["from"], ""), kinds.get(edge["to"], ""),
                                                  edge["type"]), edge_routing.EdgeRefusal):
                return None
            return {"id": r["id"], "edge": edge}
    return None


def _unconnected_warning(nid: str, ties: list[dict], ready: dict | None = None) -> str:
    names = ", ".join(t.get("id", "") for t in ties) or "none found"
    line = (f"{nid} is not connected to anything: no {', '.join(r.lower() for r in ALGO_RELS)} "
            f"edge. Nothing extra was written. Top ties from vinc_suggest_ties: {names}")
    if ready:
        line += (f". {ready['to']} has the same title; send this edges item as is "
                 f"(also in suggested_edges): {json.dumps(ready)}")
    return line


def warn_unconnected(store, born_ids: list[str], types: dict[str, str], warnings: list[str],
                     rules: dict, *, owner: str) -> None:
    try:
        born = [n for n in born_ids if types.get(n) in ("concept", "decision", "record")]
        from .type_contract import starter_ids
        starters = starter_ids(store, owner, born)
        born = [n for n in born if n not in starters]
        if not born or not _has_others(store, owner, born):
            return
        edges = _incident(store, owner, born)
        touched: dict[str, set[str]] = {n: set() for n in born}
        for e in edges:
            for a, b in ((e.get("from"), e.get("to")), (e.get("to"), e.get("from"))):
                if a in touched:
                    touched[a].add(b)
        rows = []
        alone = [n for n in born if not touched[n] and types.get(n) in UNCONNECTED_TYPES]
        for nid in alone[:UNCONNECTED_LIMIT]:
            ties = _ties(store, owner, nid)
            warnings.append(_unconnected_warning(nid, ties))
            rows.append({"id": nid, "suggest_ties": ties})
        if len(alone) > UNCONNECTED_LIMIT:
            rest = alone[UNCONNECTED_LIMIT:]
            warnings.append(f"{len(rest)} more new nodes are not connected to anything: "
                            f"{', '.join(rest[:20])}{' ...' if len(rest) > 20 else ''}")
            rows += [{"id": nid, "suggest_ties": []} for nid in rest]
        group = set(born)
        if len(born) > 1 and all(touched.values()) and all(t <= group for t in touched.values()):
            line = (f"the {len(born)} nodes this write created connect only to each other, "
                    f"so they form an island: tie one of them to an existing node")
            target = _island_target(store, owner, born, types)
            if target:
                line += (f"; likely {target['id']}, the node written just before: send this edges "
                         f"item as is: {json.dumps(target['edge'])}")
            warnings.append(line)
            rows.append({"batch": sorted(born),
                         "suggest_ties": [{"id": target["id"], "reason": "written_before",
                                           "edge": target["edge"]}] if target else []})
        if rows:
            rules["unconnected"] = rows
    except Exception as exc:
        print(f"[write_rules] R4 not checked: {exc}", file=sys.stderr)


def _mention_topic(store, owner: str, doc_id: str, mirror: str) -> dict | None:
    rows = store.run("MATCH (ch:Chunk)-[:MENTIONS]->(c:Concept) WHERE ch.doc_id = $d AND "
                     "ch.owner_id = $o AND c.owner_id = $o AND c.concept_id <> $m "
                     "RETURN c.domain AS domain, count(*) AS n",
                     {"d": pkns.key(owner, doc_id), "o": owner, "m": pkns.key(owner, mirror)}) or []
    tally: dict[str, int] = {}
    for r in rows:
        dom = str(r.get("domain") or "").strip()
        if dom:
            tally[dom] = tally.get(dom, 0) + int(r.get("n") or 0)
    if not tally:
        return None
    dom, n = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[0]
    return {"topic": dom, "basis": "mentions", "mentions": n, "applied": False}


def _front_matter_domain(text: str) -> str:
    from .docstore import _FM_DOC_ID_RE, _FM_DOMAIN_RE
    m = _FM_DOC_ID_RE.match(text or "")
    dm = _FM_DOMAIN_RE.search(m.group(1)) if m else None
    return dm.group(1).strip() if dm else ""


def _doc_topic(store, base: dict, *, owner: str, doc_id: str, mirror: str, text: str,
               title: str, topic, targets: list[str]) -> None:
    from . import docstore
    if topic:
        base["topic_basis"] = "authored"
        return
    current = _mirror_domain(store, owner, mirror)
    if current:
        base["topic_basis"] = "kept"
        return
    cand, basis = _front_matter_domain(text), "front_matter"
    if not cand:
        for t in targets:
            dom = _mirror_domain(store, owner, docstore.mirror_id(t))
            if dom:
                cand, basis = dom, f"addendum_target:{t}"
                break
    applied = docstore._set_authored_topic(store, doc_id, cand, owner=owner, title=title) if cand else ""
    if applied:
        base["topic"], base["topic_basis"] = applied, basis
        return
    base["topic_basis"] = "none"
    hint = _mention_topic(store, owner, doc_id, mirror)
    if hint:
        base["topic_suggestion"] = hint
    base.setdefault("warnings", []).append(
        f"{mirror} has no topic: pass topic, or put domain: in the front matter"
        + (f"; the body's mentions suggest {hint['topic']} (not applied)" if hint else ""))


def _doc_derives(store, base: dict, *, owner: str, mirror: str, title: str,
                 targets: list[str], missing: list[str]) -> None:
    from .docstore import mirror_id
    warnings = base.setdefault("warnings", [])
    for m in missing:
        warnings.append(f"{mirror}: the title amends {m}, which is not a document here, "
                        f"so no derives_from was written ({R3})")
    if not targets:
        return
    if _mirror_domain(store, owner, mirror) is None:
        warnings.append(f"{mirror} does not exist, so the addendum title was not tied ({R3})")
        return
    rows = base.setdefault("auto_rules", [])
    for t in targets:
        tm = mirror_id(t)
        if _mirror_domain(store, owner, tm) is None:
            warnings.append(f"{mirror}: the title names {t} but {tm} does not exist, "
                            f"so no derives_from was written ({R3})")
            continue
        edge = {"from": mirror, "to": tm, "type": "derives_from",
                "evidence": evidence(R3, f"Title: {title[:EVIDENCE_HEAD]}")}
        rows.append(_apply(store, R3, edge, {mirror: "concept", tm: "concept"}, warnings,
                           owner=owner))
    if not rows:
        base.pop("auto_rules")


def doc_rules(store, base: dict, *, owner: str, doc_id: str, text: str, title: str, topic,
              new: bool) -> None:
    try:
        from .docstore import mirror_id
        mirror = mirror_id(doc_id)
        titles = _doc_titles(store, owner)
        targets, missing = addendum_targets(title, titles)
        _doc_topic(store, base, owner=owner, doc_id=doc_id, mirror=mirror, text=text,
                   title=title, topic=topic, targets=targets)
        _doc_derives(store, base, owner=owner, mirror=mirror, title=title, targets=targets,
                     missing=missing)
        if new and _mirror_domain(store, owner, mirror) is not None \
                and not _incident(store, owner, [mirror]) and _has_others(store, owner, [mirror]):
            ties = _ties(store, owner, mirror, [first_heading(text)])
            ready = same_title_edge(mirror, ties)
            base.setdefault("warnings", []).append(_unconnected_warning(mirror, ties, ready))
            base["unconnected"] = [{"id": mirror, "suggest_ties": ties}]
            if ready:
                base["suggested_edges"] = [ready]
    except Exception as exc:
        print(f"[write_rules] document rules not applied ({doc_id}): {exc}", file=sys.stderr)
