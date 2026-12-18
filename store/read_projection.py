from __future__ import annotations

from typing import Any

from store.querybase import interval_of

DETAILS = ("summary", "full")
SUMMARY = "summary"
FULL = "full"
GRAPH_NODE_KEYS = ("id", "label", "kind", "domain", "degree", "rev", "ppr_recent")
DOMAIN_ROW_KEYS = ("domain", "total")


def detail_of(value: Any) -> str:
    return FULL if str(value or "").strip().lower() == FULL else SUMMARY


def _unset(value: Any) -> bool:
    return value is None or value is False or (isinstance(value, str) and value == "")


def _slim_interval(node: dict) -> dict:
    is_decision = node.get("kind") == "decision" or str(node.get("id") or "").startswith("decision:")
    pair = interval_of(node.get("props") if is_decision else node)
    return {k: v for k, v in zip(("valid_from", "valid_until"), pair) if v}


def _slim_node(node: dict) -> dict:
    return {**{k: node[k] for k in GRAPH_NODE_KEYS if k in node}, **_slim_interval(node)}


def graph_summary(out: Any) -> Any:
    if not isinstance(out, dict) or not isinstance(out.get("nodes"), list):
        return out
    if out.get("detail") == SUMMARY:
        return out
    seed = out.get("seed")
    nodes = [n if not isinstance(n, dict) or n.get("id") == seed else _slim_node(n)
             for n in out["nodes"]]
    slim = {**out, "nodes": nodes, "detail": SUMMARY}
    if isinstance(out.get("edges"), list):
        slim["edges"] = [{k: v for k, v in e.items() if not _unset(v)} if isinstance(e, dict) else e
                         for e in out["edges"]]
    return slim


def domains_summary(out: Any) -> Any:
    if not isinstance(out, dict) or not isinstance(out.get("rows"), list):
        return out
    if out.get("detail") == SUMMARY:
        return out
    rows = [{k: r[k] for k in DOMAIN_ROW_KEYS if k in r} if isinstance(r, dict) else r
            for r in out["rows"]]
    return {**out, "rows": rows, "detail": SUMMARY}


def project(kind: str, detail: Any, out: Any) -> Any:
    if detail_of(detail) == FULL:
        return out
    if kind == "graph":
        return graph_summary(out)
    if kind == "domains":
        return domains_summary(out)
    return out
