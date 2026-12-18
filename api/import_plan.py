from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from . import docstore as ds
from . import fragment as frag
from . import space_policy
from .mutation_contract import MutationConflict, _waiting_card, _whole_run_props
from store import pkns, run_state

ADD_NEW, REPLACE = "add_new", "replace"
MODES = (ADD_NEW, REPLACE)
DEFAULT_PACK_MODE = ADD_NEW
LIST_CAP = 200
MAX_IDS = frag.BATCH_MAX_ITEMS
MAX_FILES = 2000
PREVIEW_NOW = "1970-01-01T00:00:00.000Z"


class ImportRequestError(ValueError):
    pass


def digest(pack) -> str:
    return hashlib.sha256(json.dumps(pack, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def pack_mode(body: dict, *, default: str = DEFAULT_PACK_MODE) -> tuple[str, list[str] | None]:
    raw = body.get("import_mode")
    mode = default if raw is None else raw
    if mode not in MODES:
        raise ImportRequestError("invalid_import_mode")
    ids = body.get("replace_ids")
    if ids is None:
        return mode, None
    if mode != REPLACE:
        raise ImportRequestError("replace_ids_need_replace_mode")
    if not isinstance(ids, list) or len(ids) > MAX_IDS or not all(isinstance(i, str) for i in ids):
        raise ImportRequestError("invalid_replace_ids")
    return mode, ids


def cli_mode(args) -> str:
    return REPLACE if getattr(args, "replace", False) else DEFAULT_PACK_MODE


def _id_list(raw, error: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_IDS or not all(isinstance(i, str) for i in raw):
        raise ImportRequestError(error)
    return [i.strip() for i in raw if i.strip()]


@dataclass
class Plan:
    owner: str
    nodes: list = field(default_factory=list)
    edges: list = field(default_factory=list)
    documents: list = field(default_factory=list)
    refusal: dict | None = None


def _run_state_reason(store, node: dict, owner: str) -> str | None:
    try:
        _whole_run_props(store, [node], owner)
        _waiting_card(store, [node], owner)
    except MutationConflict as exc:
        return "run_state_protected" if exc.result.get("error") == run_state.CODE else "invalid"
    return None


def _classify_nodes(store, nodes: list, edges: list, *, owner: str, owner_explicit: bool,
                    authored: bool) -> list:
    need_person = authored and space_policy.read(store, owner)[space_policy.DECISIONS_NEED_PERSON_SOURCE]
    good = [n for n in nodes if isinstance(n, dict)]
    ceilings = frag._policy_ceilings(store, good, [e for e in edges if isinstance(e, dict)], owner)
    default_day = frag._kind_default_day(authored=authored, owner=owner)
    out = []
    for n in nodes:
        if not isinstance(n, dict):
            out.append((n, None, "skipped", "invalid"))
            continue
        reason = _run_state_reason(store, n, owner)
        if reason:
            out.append((n, None, "skipped", reason))
            continue
        if need_person and (n.get("type") or "").strip() == "decision" \
                and space_policy.refusal(store, n, owner):
            out.append((n, None, "skipped", "refused"))
            continue
        planned = frag.plan_node(store, n, owner, owner_explicit=owner_explicit,
                                 default_day=default_day, now=PREVIEW_NOW,
                                 policy_budget=ceilings.get((n.get("id") or "").strip()))
        if planned.skip:
            out.append((n, planned, "skipped", planned.skip))
        elif not planned.matched:
            out.append((n, planned, "new", ""))
        elif planned.changed_fields():
            out.append((n, planned, "changed", ""))
        else:
            out.append((n, planned, "skipped", "exists"))
    return out


def _file_state(store, owner: str, entry) -> tuple[str, str, str]:
    if not isinstance(entry, dict) or not isinstance(entry.get("origin"), str) or not entry["origin"]:
        return "skipped", "invalid", ""
    rows = store.run("MATCH (m:_DocMeta) WHERE m.owner_id = $o AND m.origin = $origin "
                     "RETURN m.doc_id AS doc_id, m.content_hash AS h LIMIT 1",
                     {"o": owner, "origin": entry["origin"]})
    if not rows:
        return "new", "", ""
    doc_id = pkns.strip(rows[0].get("doc_id") or "")
    if entry.get("content_hash") and entry["content_hash"] == rows[0].get("h"):
        return "skipped", "exists", doc_id
    return "changed", "", doc_id


def _pack_doc_state(store, owner: str, doc) -> tuple[str, str, str]:
    if not isinstance(doc, dict) or not isinstance(doc.get("text") or "", str):
        return "skipped", "invalid", ""
    doc_id = ds.make_doc_id(owner, ds._sha(doc.get("text") or ""), doc.get("title") or "",
                            doc.get("origin") or "")
    meta = ds.doc_meta(store, doc_id, owner=owner)
    if meta is None:
        return "new", "", doc_id
    if meta.get("owner_id") != owner:
        return "skipped", "owner_conflict", doc_id
    return "skipped", "exists", doc_id


def _selected(state: str, reason: str, ident: str, mode: str, wanted: set | None) -> bool:
    if state == "new":
        return True
    return (mode == REPLACE and (state == "changed" or reason == "exists")
            and (wanted is None or ident in wanted))


def classify(store, fragment: dict, *, owner: str, owner_explicit: bool = True,
             authored: bool = False, declared_ids=(), documents=(), files=(),
             max_domains: int | None = None, mode: str = ADD_NEW,
             replace_ids=None) -> Plan:
    nodes = list(fragment.get("nodes") or [])
    edges = list(fragment.get("edges") or [])
    plan = Plan(owner=owner)
    plan.nodes = _classify_nodes(store, nodes, edges, owner=owner,
                                 owner_explicit=owner_explicit, authored=authored)
    types = {p.nid: p.ntype for _n, p, _s, _r in plan.nodes if p is not None and not p.skip}
    fresh = {p.nid for _n, p, s, _r in plan.nodes if s == "new"}
    declared = {(n.get("id") or "").strip() for n in nodes if isinstance(n, dict)}
    for nid in declared_ids:
        if nid in types or nid in declared:
            continue
        found = frag._resolve_endpoint_type(store, nid, owner=owner, osc=owner_explicit)
        if not found:
            types[nid] = nid.partition(":")[0]
            fresh.add(nid)
    for e in edges:
        state, reason = frag.edge_state(store, e, types, owner=owner, owner_explicit=owner_explicit,
                                        declared=declared, fresh=fresh)
        plan.edges.append((e, "skipped", "exists") if state == "exists" else (e, state, reason))
    for d in documents:
        plan.documents.append((d, *_pack_doc_state(store, owner, d)))
    for f in files:
        plan.documents.append((f, *_file_state(store, owner, f)))
    if max_domains is not None and owner_explicit:
        wanted = set(replace_ids) if replace_ids is not None else None
        landing = [n for n, p, s, r in plan.nodes
                   if p is not None and not p.skip and _selected(s, r, p.nid, mode, wanted)]
        denial = frag._domain_gate(landing, store=store, owner=owner, max_domains=max_domains)
        if denial:
            _refuse(plan, denial, "topic_limit")
    return plan


def select(plan: Plan, *, mode: str, replace_ids=None) -> tuple[list, list]:
    wanted = set(replace_ids) if replace_ids is not None else None
    nodes = [n for n, p, s, r in plan.nodes
             if p is not None and not p.skip and _selected(s, r, p.nid, mode, wanted)]
    edges = [e for e, s, r in plan.edges if _selected(s, r, frag.edge_key(e), mode, wanted)]
    return nodes, edges


def _replaced(plan: Plan, mode: str, replace_ids) -> tuple[list[str], int]:
    if mode != REPLACE:
        return [], 0
    wanted = set(replace_ids) if replace_ids is not None else None
    ids = [p.nid for _n, p, s, _r in plan.nodes
           if s == "changed" and (wanted is None or p.nid in wanted)]
    edges = sum(1 for e, s, _r in plan.edges
                if s == "changed" and (wanted is None or frag.edge_key(e) in wanted))
    return ids, edges


def landed(plan: Plan, *, mode: str, replace_ids=None, documents: dict | None = None) -> dict:
    created = [p.nid for _n, p, s, _r in plan.nodes if s == "new"]
    replaced, e_replaced = _replaced(plan, mode, replace_ids)
    e_created = sum(1 for _e, s, _r in plan.edges if s == "new")
    docs = documents or {"created": 0, "replaced": 0, "skipped": 0}
    skipped = (len(plan.nodes) - len(created) - len(replaced)
               + len(plan.edges) - e_created - e_replaced + docs["skipped"])
    return {"created_ids": created, "replaced_ids": replaced, "skipped": skipped,
            "nodes": {"created": len(created), "replaced": len(replaced),
                      "skipped": len(plan.nodes) - len(created) - len(replaced)},
            "edges": {"created": e_created, "replaced": e_replaced,
                      "skipped": len(plan.edges) - e_created - e_replaced},
            "documents": docs}


def _node_kind(node, planned) -> str:
    if planned is not None and planned.ntype:
        return planned.ntype
    return str(node.get("type") or "") if isinstance(node, dict) else ""


def _node_id(node, planned) -> str:
    if planned is not None:
        return planned.nid
    return str(node.get("id") or "") if isinstance(node, dict) else ""


def report(plan: Plan, *, kind: str) -> dict:
    counts = {s: {"nodes": 0, "edges": 0, "documents": 0} for s in ("new", "changed", "skipped")}
    lists: dict[str, list] = {"new": [], "changed": [], "skipped": []}
    for n, p, s, r in plan.nodes:
        counts[s]["nodes"] += 1
        nid, nkind = _node_id(n, p), _node_kind(n, p)
        if s == "new":
            lists[s].append({"id": nid, "kind": nkind,
                             "title": str(n.get("title") or "") if isinstance(n, dict) else ""})
        elif s == "changed":
            lists[s].append({"id": nid, "kind": nkind, "fields": p.changed_fields(),
                             "role_fields": p.role_fields()})
        else:
            lists[s].append({"id": nid, "kind": nkind, "reason": r})
    for e, s, r in plan.edges:
        counts[s]["edges"] += 1
        key = frag.edge_key(e) if isinstance(e, dict) else ""
        entry: dict = {"edge": key, "kind": "edge"}
        if s == "changed":
            entry["fields"] = ["evidence"]
        if s == "skipped":
            entry["reason"] = r
        lists[s].append(entry)
    for d, s, r, doc_id in plan.documents:
        counts[s]["documents"] += 1
        entry = {"id": doc_id, "kind": "document",
                 "title": str(d.get("title") or "") if isinstance(d, dict) else ""}
        if s == "changed":
            entry["fields"] = ["text"]
        if s == "skipped":
            entry["reason"] = r
        lists[s].append(entry)
    truncated = any(len(v) > LIST_CAP for v in lists.values())
    out = {"executed": True, "kind": "import_preview", "source": kind, "target": plan.owner,
           "counts": counts, **{k: v[:LIST_CAP] for k, v in lists.items()}, "truncated": truncated}
    if plan.refusal:
        out["refused"] = plan.refusal
    return out


def _authored_refusal(store, nodes: list, edges: list, owner: str) -> dict | None:
    from . import belief_contract
    from .package_contract import validate_nodes
    from .spec_contract import validate_nodes as validate_spec_nodes
    denial = validate_nodes(nodes, store=store, owner=owner)
    if denial:
        return {"error": "invalid_package", "note": denial}
    denial = validate_spec_nodes(nodes, store=store, owner=owner)
    if denial:
        return {"error": "invalid_spec_record", "note": denial}
    try:
        belief_contract.prepare(nodes, edges, store=store, owner=owner)
    except belief_contract.InvalidBelief as exc:
        return {"error": "invalid_belief", "note": str(exc)}
    return None


def _refuse(plan: Plan, refusal: dict, reason: str) -> None:
    plan.refusal = refusal
    plan.nodes = [(n, p, "skipped", reason) if s in ("new", "changed") else (n, p, s, r)
                  for n, p, s, r in plan.nodes]
    plan.edges = [(e, "skipped", reason) if s in ("new", "changed") else (e, s, r)
                  for e, s, r in plan.edges]


def preview(store, body: dict, *, owner: str, max_domains: int | None = None) -> dict:
    from . import share
    base = {"executed": False, "kind": "import_preview"}
    pack, fragment = body.get("pack"), body.get("fragment")
    if pack is not None and fragment is not None:
        return {**base, "error": "pack_or_fragment"}
    try:
        mode, replace_ids = pack_mode(body, default=ADD_NEW)
        declared_ids = _id_list(body.get("declared_ids"), "invalid_declared_ids")
        files = body.get("docs") or []
        if not isinstance(files, list) or len(files) > MAX_FILES:
            raise ImportRequestError("invalid_docs")
    except ImportRequestError as exc:
        return {**base, "error": str(exc)}
    documents: list = []
    source = "documents"
    if pack is not None:
        if not isinstance(pack, dict) or pack.get("vinc_pack") != share.PACK_VERSION:
            return {**base, "error": "unsupported_pack"}
        fragment = pack.get("fragment") or {}
        documents = pack.get("documents") or []
        source = "pack"
    elif fragment is not None:
        source = "fragment"
    fragment = fragment if isinstance(fragment, dict) else {}
    if not isinstance(documents, list):
        return {**base, "error": "unsupported_pack"}
    if frag._item_count(fragment) > frag.BATCH_MAX_ITEMS:
        return {**base, "error": "too_big", "limit": frag.BATCH_MAX_ITEMS}
    plan = classify(store, fragment, owner=owner, authored=source == "fragment",
                    declared_ids=declared_ids, documents=documents, files=files,
                    max_domains=max_domains, mode=mode, replace_ids=replace_ids)
    if source == "fragment" and not plan.refusal:
        nodes, edges = select(plan, mode=mode, replace_ids=replace_ids)
        refusal = _authored_refusal(store, nodes, edges, owner)
        if refusal:
            _refuse(plan, refusal, "refused")
    return report(plan, kind=source)
