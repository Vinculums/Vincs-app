# -*- coding: utf-8 -*-
from __future__ import annotations

ACTIONS = ("retype", "add_type", "drop_edge", "propose_type", "ratify_in_app", "split_entity")
MAX_REPAIRS = 50


def make(finding: str, action: str, ids, *, nearest=None, relation: str = "", alt: str = "", edge=None) -> dict:
    assert action in ACTIONS and (not alt or alt in ACTIONS)
    out: dict = {"finding": finding, "action": action, "ids": [str(i) for i in ids if str(i)]}
    if nearest:
        out["nearest"] = list(nearest)
    if relation:
        out["relation"] = relation
    if edge:
        out["edge"] = [str(i) for i in edge]
    if alt:
        out["alt"] = alt
    if "propose_type" in (action, alt):
        out["then"] = "ratify_in_app"
    return out


def _vocab_id(ids: list[str]) -> str:
    for nid in ids:
        if nid.startswith(("concept:type.", "concept:relation.")):
            return nid
    return ""


def _collapse_key(rep: dict) -> tuple:
    finding = str(rep.get("finding") or "")
    vocab = _vocab_id(rep.get("ids") or []) if finding in ("unratified_type", "starter_type") else ""
    return (
        finding,
        str(rep.get("action") or ""),
        str(rep.get("relation") or ""),
        tuple(rep.get("nearest") or ()),
        str(rep.get("alt") or ""),
        str(rep.get("then") or ""),
        vocab,
    )


def collapse(repairs: list[dict]) -> list[dict]:
    out: list[dict] = []
    by_key: dict[tuple, dict] = {}
    for rep in repairs:
        key = _collapse_key(rep)
        cur = by_key.get(key)
        if cur is None:
            entry = dict(rep)
            entry["ids"] = list(rep.get("ids") or [])
            if "edge" in rep:
                entry["edge"] = list(rep["edge"])
            by_key[key] = entry
            out.append(entry)
            continue
        seen = set(cur["ids"])
        for nid in rep.get("ids") or []:
            if nid not in seen:
                cur["ids"].append(nid)
                seen.add(nid)
        if "edge" in cur and cur["edge"] != rep.get("edge"):
            cur.pop("edge", None)
    return out


def cap(repairs: list[dict], warnings: list[str] | None = None,
        *, limit: int = MAX_REPAIRS) -> tuple[list[dict], int, list[str]]:
    collapsed = collapse(repairs)
    truncated = max(0, len(collapsed) - limit)
    kept_repairs = collapsed[:limit]
    if warnings is None:
        return kept_repairs, truncated, []
    kept_warnings = list(warnings[:limit])
    if len(warnings) > limit:
        kept_warnings.append(
            f"type_warnings_truncated: {len(warnings) - limit} more type warnings omitted (showing first {limit})."
        )
    return kept_repairs, truncated, kept_warnings


def for_axiom_row(row: dict) -> dict:
    axiom, rel, nodes = str(row.get("axiom") or ""), str(row.get("relation") or ""), list(row.get("nodes") or [])
    if axiom in ("domain", "range"):
        end = nodes[0] if axiom == "domain" else nodes[-1]
        return make(axiom, "add_type", [end], nearest=row.get("expected"), relation=rel, alt="drop_edge",
                    edge=nodes[:2])
    if axiom == "disjoint_types":
        return make(axiom, "split_entity", nodes, nearest=row.get("expected"), alt="retype")
    if axiom == "irreflexive":
        pairs = [[nodes[0], nodes[0]]]
    elif axiom in ("asymmetric", "symmetric_stored_twice"):
        pairs = [[nodes[1], nodes[0]]]
    elif axiom == "at_most_one_parent":
        pairs = [[y, nodes[0]] for y in nodes[2:]]
    else:
        pairs = [[nodes[0], y] for y in nodes[2:]]
    out = make(axiom, "drop_edge", nodes, relation=rel)
    out["edges"] = pairs
    return out
