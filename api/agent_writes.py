# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime
import re

from store import pkns, validity
from store.embedded_schema import EDGE_BIRTH_RELS, EDGE_EVIDENCE_RELS

from . import events, query as q, readkit

DEFAULT_DAYS = 14
MAX_DAYS = 60
MAX_ITEMS = 500
NO_SOURCE = "none"
_NODE_TABLES = (("Concept", "concept_id"), ("Record", "record_id"), ("Decision", "decision_id"),
                ("Episode", "episode_id"))
_RUN_TOKEN = re.compile(r"^(?:episode:run-|run[:_-])\S+$", re.I)
_SHRED_MIN = 8


def clamp_days(value) -> int:
    if value in (None, ""):
        return DEFAULT_DAYS
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError("invalid_days: expected an integer") from None
    if not 1 <= n <= MAX_DAYS:
        raise ValueError(f"invalid_days: expected 1..{MAX_DAYS}")
    return n


def _since(days: int, now: datetime.datetime | None = None) -> str:
    at = (now or datetime.datetime.now(datetime.timezone.utc)) - datetime.timedelta(days=days)
    return at.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def shredded(props: dict) -> bool:
    for v in props.values():
        if isinstance(v, list) and len(v) >= _SHRED_MIN and all(isinstance(x, str) and len(x) == 1 for x in v):
            return True
    return False


def evidence_check(rel: str, ev: str, needs: bool) -> str | None:
    text = (ev or "").strip()
    if not text:
        return "evidence_missing" if needs else None
    return "evidence_is_an_id" if not re.search(r"\s", text) else None


def _needs_evidence(rel: str, src: str, dst: str) -> bool:
    return rel == "ABOUT" or "Record" in (src, dst)


def scan(store, *, owner: str, days: int = DEFAULT_DAYS, now: datetime.datetime | None = None) -> dict:
    base = {"kind": "agent_writes", "executed": False}
    if not owner:
        return {**base, "error": "owner is required"}
    since = _since(days, now)
    try:
        nodes = _recent_nodes(store, owner, since)
        rels = _recent_relations(store, owner, since)
    except readkit.StoreFailed as exc:
        return {**base, "error": str(exc)}
    source_of: dict[str, str] = {}
    items: list[dict] = []
    for r in rels:
        token = (r["evidence"] or "").strip()
        src = token if _RUN_TOKEN.match(token) else NO_SOURCE
        check = evidence_check(r["type"], r["evidence"], r["needs"])
        items.append({"kind": "relation", "id": f'{r["from"]}|{r["type"]}|{r["to"]}', "type": r["type"],
                      "from": r["from"], "to": r["to"], "title": r["to_title"] or r["to"],
                      "at": r["at"], "checks": [check] if check else [], "source": src})
        if src != NO_SOURCE:
            for end in (r["from"], r["to"]):
                source_of.setdefault(end, src)
    for n in nodes:
        checks = []
        if n["kind"] == "decision" and not str(n["props"].get("valid_from") or "").strip():
            checks.append("decision_without_start")
        if shredded(n["props"]):
            checks.append("props_shredded")
        items.append({"kind": "node", "id": n["id"], "node_kind": n["kind"], "title": n["title"] or n["id"],
                      "at": n["at"], "checks": checks, "source": source_of.get(n["id"], NO_SOURCE)})
    items.sort(key=lambda i: (i["at"], i["id"]), reverse=True)
    truncated = len(items) > MAX_ITEMS
    items = items[:MAX_ITEMS]
    groups: dict[str, dict] = {}
    for it in items:
        g = groups.setdefault(it["source"], {"source": {"key": it["source"],
            "kind": "none" if it["source"] == NO_SOURCE else "run"}, "items": [], "open": 0})
        g["items"].append({k: v for k, v in it.items() if k != "source"})
        g["open"] += 1 if it["checks"] else 0
    ordered = sorted(groups.values(), key=lambda g: (g["source"]["kind"] == "none", -len(g["items"]),
                                                     g["source"]["key"]))
    return {"kind": "agent_writes", "executed": True, "since": since, "days": days,
            "groups": ordered, "total": len(items), "truncated": truncated}


def _recent_nodes(store, owner: str, since: str) -> list[dict]:
    out: list[dict] = []
    for label, pk in _NODE_TABLES:
        extra = ", " + validity.decision_expr("n") if label == "Decision" else ""
        rows = readkit.run_plan(q.QueryPlan(
            f"agent_writes_{label}",
            f"MATCH (n:{label}) WHERE n.owner_id = $owner AND n.updated_at >= $since "
            f"RETURN n.{pk} AS id, n.title AS title, n.props AS props, n.updated_at AS at{extra}",
            {"owner": owner, "since": since}), store)
        for row in rows:
            nid = pkns.strip(row["id"])
            if nid.startswith(events.RUN_PREFIX):
                continue
            props = (validity.merge_props(row.get("props"), row.get("_vf"), row.get("_vu"))
                     if label == "Decision" else readkit.props(row.get("props")))
            out.append({"id": nid, "kind": label.lower(), "title": readkit.title(row.get("title")),
                        "props": props, "at": str(row.get("at") or "")})
    return out


def _recent_relations(store, owner: str, since: str) -> list[dict]:
    out: list[dict] = []
    for rel, pairs in q.SYNC_EDGE_RELS.items():
        if rel not in EDGE_BIRTH_RELS:
            continue
        has_ev = rel in EDGE_EVIDENCE_RELS
        for src, spk, dst, dpk in pairs:
            ev = "r.evidence" if has_ev else "''"
            rows = readkit.run_plan(q.QueryPlan(
                f"agent_writes_{rel}_{src}_{dst}",
                f"MATCH (a:{src})-[r:{rel}]->(b:{dst}) WHERE a.owner_id = $owner AND r.created >= $since "
                f"RETURN a.{spk} AS s, b.{dpk} AS t, b.title AS tt, {ev} AS ev, r.created AS at",
                {"owner": owner, "since": since}), store)
            for row in rows:
                out.append({"type": rel, "from": pkns.strip(row["s"]), "to": pkns.strip(row["t"]),
                            "to_title": readkit.title(row.get("tt")), "evidence": str(row.get("ev") or ""),
                            "at": str(row.get("at") or ""), "needs": has_ev and _needs_evidence(rel, src, dst)})
    return out
