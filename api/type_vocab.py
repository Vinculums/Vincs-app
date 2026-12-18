# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime

from store import pkns

from . import type_contract, type_ratify

STATUS_PROPOSED = "proposed"
STATUS_AUTHORED = "authored"
PROV_USER = "user"
PROPOSAL_PREFIX = "record:type-proposal-"
LOCAL_OWNER = "tenant:local"


def proposal_id(name: str, kind: str) -> str:
    return PROPOSAL_PREFIX + ("relation-" if kind == "edge" else "") + type_contract.slug(name)


def concept_id(name: str, kind: str) -> str:
    return type_contract.relation_id(name) if kind == "edge" else type_contract.type_id(name)


def decision_id(name: str, kind: str) -> str:
    return type_contract.DECISION_PREFIX + ("relation-" if kind == "edge" else "") + type_contract.slug(name)


def _rows(store, query: str, params: dict) -> list:
    return store.run(query, params) or []


def _proposals(store, owner: str) -> dict[str, dict]:
    rows = _rows(store, "MATCH (r:Record) WHERE r.owner_id = $o AND r.record_id STARTS WITH $p "
                        "RETURN r.record_id AS id, r.props AS p",
                 {"o": owner, "p": pkns.key(owner, PROPOSAL_PREFIX)})
    return {pkns.strip(str(r.get("id") or "")): type_contract._props(r.get("p")) for r in rows}


def _row(name: str, kind: str, status: str, props: dict) -> dict:
    return {"name": name, "kind": kind, "scope": str(props.get("scope") or "theme"),
            "status": status, "provenance": str(props.get("provenance") or PROV_USER)}


def graph_types(store, owner: str) -> list[dict]:
    vocab = type_contract.load(store, owner)
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for cid in sorted(vocab.ratified):
        props = vocab.props.get(cid, {})
        kind = "edge" if type_contract.is_relation_id(cid) else "node"
        prefix = type_contract.RELATION_PREFIX if kind == "edge" else type_contract.TYPE_PREFIX
        name = str(props.get("name") or cid[len(prefix):])
        out.append(_row(name, kind, STATUS_AUTHORED, props))
        seen.add((kind, name))
    for _rid, props in sorted(_proposals(store, owner).items()):
        name, kind = str(props.get("name") or ""), str(props.get("kind") or "node")
        if not name or props.get("status") != STATUS_PROPOSED or (kind, name) in seen:
            continue
        if concept_id(name, kind) in vocab.ratified:
            continue
        out.append(_row(name, kind, STATUS_PROPOSED, props))
        seen.add((kind, name))
    return out


def list_types(store, owner: str, kind: str | None = None,
               status: str | None = None) -> list[dict]:
    rows = graph_types(store, owner) if (store is not None and owner) else []
    return [r for r in rows if (kind is None or r["kind"] == kind) and (status is None or r["status"] == status)]


def _write(store, owner: str, nodes: list, edges: list, *, origin=None, host_admin: bool = False,
           read_back: bool = False, restore: tuple = ()) -> dict:
    from . import fragment as frag
    from . import role_contract
    body = {"owner": owner, "nodes": nodes, "edges": edges}
    if host_admin:
        body[role_contract.HOST_ADMIN_FLAG] = True
    return frag.merge_fragment(body, store=store, authored=True,
                               read_back=read_back, ratify_origin=origin if origin is not None else "",
                               type_restore=frozenset(restore))


def proposal_node(name: str, kind: str, *, status: str, provenance: str, day: str, extra: dict | None = None) -> dict:
    props = {"name": name, "kind": kind, "status": status, "provenance": provenance,
             "proposes": concept_id(name, kind), "source": f"type vocabulary, {day}", **(extra or {})}
    return {"id": proposal_id(name, kind), "type": "record",
            "title": f"Proposed {'relation' if kind == 'edge' else 'type'} {name}", "props": props}


def reject(store, owner: str, name: str, kind: str, *, day: str | None = None) -> bool:
    day = day or datetime.date.today().isoformat()
    props = _proposals(store, owner).get(proposal_id(name, kind))
    if props is None:
        node = proposal_node(name, kind, status="rejected", provenance=PROV_USER, day=day)
    else:
        node = proposal_node(name, kind, status="rejected", provenance=str(props.get("provenance") or PROV_USER),
                             day=day)
    node["props"]["valid_until"] = day
    from . import type_review
    node["props"]["rejected_at"] = type_review.now()
    res = _write(store, owner, [node], [])
    from . import type_activation
    type_activation.retire(store, owner, name, kind, day=day)
    return not res.get("partial")


def ratify_concept(store, owner: str, name: str, kind: str, *, day: str | None = None) -> dict | None:
    day = day or datetime.date.today().isoformat()
    cid = concept_id(name, kind)
    if cid in type_contract.load(store, owner).props:
        return None
    return {"id": cid, "type": "concept", "title": name,
            "props": {"name": name, "definition": name, "scope": "theme",
                      "provenance": PROV_USER, "source": f"proposed type, {day}"}}


def close_proposal(store, owner: str, name: str, kind: str, *, status: str, day: str | None = None) -> None:
    day = day or datetime.date.today().isoformat()
    props = _proposals(store, owner).get(proposal_id(name, kind))
    if props is None or props.get("status") != STATUS_PROPOSED:
        return
    node = proposal_node(name, kind, status=status, provenance=str(props.get("provenance") or PROV_USER), day=day,
                         extra={"valid_until": day})
    _write(store, owner, [node], [])


def rename(store, owner: str, from_name: str, to_name: str, kind: str, *, origin, decided_by: str, why: str,
           was_proposed: bool, day: str | None = None, host_admin: bool = False) -> dict:
    day = day or datetime.date.today().isoformat()
    vocab = type_contract.load(store, owner)
    old_cid, cid = concept_id(from_name, kind), concept_id(to_name, kind)
    props = {**vocab.props.get(cid, {}), "name": to_name, "definition": to_name, "scope": "theme",
             "provenance": PROV_USER, "source": f"renamed from {from_name}, {day}"}
    earlier = [s for s in (vocab.props.get(old_cid, {}).get("synonyms") or []) if isinstance(s, str)]
    props["synonyms"] = sorted({*(props.get("synonyms") or []), *earlier, from_name} - {to_name})
    did = decision_id(to_name, kind)
    nodes = [{"id": cid, "type": "concept", "title": to_name, "props": props},
             {"id": did, "type": "decision", "title": f"Ratify {'relation' if kind == 'edge' else 'type'} {to_name}",
              "props": {"decided_by": decided_by, "why": why,
                        "source": type_ratify.person_source(decided_by, day, why),
                        "valid_from": day}}]
    edges = [{"from": did, "to": cid, "type": "about"}]
    old_did = decision_id(from_name, kind)
    if old_did != did and old_did in vocab.decisions:
        nodes.append({"id": old_did, "type": "decision", "title": f"Ratify {'relation' if kind == 'edge' else 'type'} {from_name}",
                      "props": {**vocab.decisions[old_did], "valid_until": day}})
        edges.append({"from": did, "to": old_did, "type": "supersedes", "evidence": f"renamed {from_name} to {to_name}"})
    res = _write(store, owner, nodes, edges, origin=origin, host_admin=host_admin, read_back=True)
    if res.get("partial") or not type_ratify.written(res, did):
        undo_err = None
        if cid not in vocab.props and type_ratify.written(res, cid):
            undo_err = type_ratify.undo_concept(store, owner, cid)
        reasons = [w for w in res.get("warnings") or [] if isinstance(w, str)]
        out = {**res, "executed": False, "partial": True, "error": "rename_refused", "reasons": reasons}
        if undo_err:
            reasons.append(f"undo_failed: {undo_err}")
            out["undo_failed"] = True
            out["undo_error"] = undo_err
            out["note"] = (f"the rename decision was not written and undoing {cid} failed "
                           f"({undo_err}); delete {cid} or retry rename to repair")
            out["repair_needed"] = {"action": "delete_node", "node_id": cid, "reason": undo_err}
        return out
    if was_proposed:
        close_proposal(store, owner, from_name, kind, status="renamed", day=day)
    if old_cid != cid:
        from . import type_activation
        type_activation.retire(store, owner, from_name, kind, day=day)
    return res
