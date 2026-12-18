from __future__ import annotations

from store import pkns

from . import GENERAL, usable

TAG = "applied-by-template:"


def tag(template_id: str) -> str:
    return TAG + template_id


def tagged(nodes: list[dict], template_id: str) -> list[dict]:
    mark = tag(template_id)
    return [{**{k: v for k, v in n.items() if k != "created"},
             "tags": [*[t for t in n.get("tags") or [] if t != mark], mark]} for n in nodes]


def applied(store, owner: str) -> list[dict]:
    rows = store.run(f"MATCH (c:Concept) WHERE c.owner_id = $o AND ANY(t IN c.tags WHERE t STARTS WITH '{TAG}') "
                     "RETURN c.concept_id AS id, c.domain AS domain, c.tags AS tags, c.created AS created",
                     {"o": owner}) or []
    return [{"id": pkns.strip(r.get("id") or ""), "domain": r.get("domain") or "",
             "created": str(r.get("created") or ""),
             "templates": sorted(t[len(TAG):] for t in r.get("tags") or [] if str(t).startswith(TAG))}
            for r in rows]


def newest(rows: list[dict]) -> str | None:
    last: dict[str, str] = {}
    for row in rows:
        for t in row["templates"]:
            if usable(t) and t != GENERAL:
                last[t] = max(last.get(t, ""), row["created"])
    return max(last, key=lambda t: (last[t], t)) if last else None


def applied_template(store, owner: str) -> str | None:
    return newest(applied(store, owner))
