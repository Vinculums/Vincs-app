from __future__ import annotations

from engines import domain_hierarchy
from store.querybase import DOC_MIRROR_PREFIX

from . import graphmd, guide, space_profile, starter_offer, starters, topic_description
from .space_templates import provenance
from .query_base import _topic_description_mirrors_by_domain, domains

KINDS = (("concepts", "concepts"), ("records", "records"), ("decisions", "decisions"),
         ("episodes", "episodes"), ("entities", "entities"))
TOP_DOMAINS = 3


def _mirrors_by_domain(store, owner: str) -> dict[str, int]:
    rows = store.run("MATCH (c:Concept) WHERE c.owner_id = $o AND c.concept_id CONTAINS $p "
                     "RETURN c.domain AS d, count(*) AS n", {"o": owner, "p": DOC_MIRROR_PREFIX}) or []
    out: dict[str, int] = {}
    for r in rows:
        dom = r.get("d") or "(none)"
        out[dom] = out.get(dom, 0) + int(r.get("n") or 0)
    for dom in (_topic_description_mirrors_by_domain(owner, store=store) or {}).values():
        dom = dom or "(none)"
        out[dom] = max(0, out.get(dom, 0) - 1)
    return out


def _documents(store, owner: str) -> int:
    rows = store.run("MATCH (d:_DocMeta) WHERE d.owner_id = $o RETURN d.doc_id AS id, d.origin AS origin",
                     {"o": owner}) or []
    return sum(1 for r in rows if not graphmd.is_conventions_doc_id(r.get("id") or "")
               and r.get("origin") != topic_description.ORIGIN)


def _template_nodes(store, owner: str) -> tuple[int, str | None]:
    rows = provenance.applied(store, owner)
    return (sum(1 for row in rows if not space_profile.is_profile_topic(row["domain"])),
            provenance.newest(rows))


def _starters(rows: list[dict]) -> dict | None:
    order = {nid: i for i, nid in enumerate(starters.IDS)}
    found = [{"id": r["id"], "title": r["title"], "props": r["props"]} for r in rows]
    found.sort(key=lambda r: (order.get(r["id"], len(order)), r["id"]))
    return starters.summary(found)


def first_actions(counts: dict, documents: int, top: list[dict], graph_md: str,
                  starter_count: int = 0) -> list[str]:
    if counts.get("concepts", 0) <= starter_count and not documents and not any(
            v for k, v in counts.items() if k != "concepts"):
        save = ("Save something worth keeping that the person tells you: a note or a decision with "
                "vinc_ingest, or a document with vinc_doc_put.")
        if starter_count:
            return [save, "Nothing here is the person's own yet. Read vinc_conventions before the first write; "
                          "later, ask about what was saved with vinc_brief or vinc_search."]
        return [save, "Read vinc_conventions first; it says how this graph is organized."]
    topic = top[0]["domain"] if top else ""
    ask = (f"Ask about what is here, for example the topic {topic}, with vinc_brief."
           if topic else "Ask about what is here with vinc_brief or vinc_search.")
    if graph_md == "default":
        second = ("This graph uses the default GRAPH.md: read vinc_conventions and save your own "
                  "house rules when the person wants them.")
    elif not counts.get("decisions"):
        second = ("Record decisions as Decision nodes with an about edge to what they decide "
                  "(vinc_ingest).")
    elif documents:
        second = "Browse the documents with vinc_doc_list."
    else:
        second = "See every topic with vinc_domains."
    return [ask, second]


def guide_stage(*, decisions: int, nodes: int, documents: int) -> str | None:
    if decisions:
        return None
    return "decide" if nodes + documents else "first"


def entity_type_counts(store, owner: str) -> dict[str, int]:
    rows = store.run("MATCH (e:Entity) WHERE e.owner_id = $o RETURN e.type AS t, count(*) AS n",
                     {"o": owner}) or []
    out: dict[str, int] = {}
    for r in rows:
        t = str(r.get("t") or "")
        out[t] = out.get(t, 0) + int(r.get("n") or 0)
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def type_counts(store, owner: str) -> dict:
    from . import type_contract
    try:
        vocab = type_contract.load(store, owner)
    except Exception:
        return {"active": 0, "new": 0, "ratified": 0, "proposed": 0}
    ids = [n for n in vocab.props if type_contract.is_vocab_id(n)]
    ratified = sum(1 for n in ids if n in vocab.ratified)
    from . import type_review
    try:
        proposed = type_review.count(store, owner)
    except Exception:
        proposed = len(ids) - ratified
    return {"active": ratified, "new": proposed, "ratified": ratified, "proposed": proposed}


def situation(*, owner: str, store) -> dict:
    res = domains(owner=owner, store=store)
    if not res.get("executed"):
        return {"kind": "situation", "executed": False, "error": res.get("error") or "no reachable store"}
    mirrors = _mirrors_by_domain(store, owner)
    counts = {out: 0 for out, _ in KINDS}
    sized, reserved = [], []
    total = profiles = 0
    for row in res.get("rows") or []:
        total += int(row.get("total") or 0)
        for out, col in KINDS:
            counts[out] += int(row.get(col) or 0)
        dom = row.get("domain") or "(none)"
        nodes = int(row.get("total") or 0) - mirrors.get(dom, 0)
        if space_profile.is_profile_topic(dom):
            profiles += max(0, nodes)
        if dom != "(none)" and nodes > 0:
            (reserved if domain_hierarchy.is_reserved(dom) else sized).append({"domain": dom, "nodes": nodes})
    counts["concepts"] = max(0, counts["concepts"] - sum(mirrors.values()))
    sized.sort(key=lambda r: (-r["nodes"], r["domain"]))
    reserved.sort(key=lambda r: (-r["nodes"], r["domain"]))
    top = sized[:TOP_DOMAINS]
    documents = _documents(store, owner)
    graph_md_text, graph_md_hash = starter_offer.stored_graph_md(store, owner)
    graph_md = "own" if graph_md_text else "default"
    applied, template = _template_nodes(store, owner)
    role_rows = starter_offer.role_rows(store, owner)
    seeded = _starters(role_rows)
    out = {"kind": "situation", "executed": True, "counts": counts, "documents": documents,
           "top_domains": top, "role_topics": reserved, "graph_md": graph_md,
           "first_actions": first_actions(
               {**counts, "concepts": max(0, counts["concepts"] - profiles - applied)}, documents,
               [r for r in sized if not space_profile.is_profile_topic(r["domain"])][:TOP_DOMAINS],
               graph_md, len(seeded["ids"]) if seeded else 0)}
    out["types"] = type_counts(store, owner)
    out["entity_types"] = entity_type_counts(store, owner)
    if template:
        out["template"] = template
    if seeded:
        out["starters"] = seeded
    stage = guide_stage(decisions=counts["decisions"], documents=documents,
                        nodes=max(0, total - sum(mirrors.values()) - profiles - applied
                                  - (len(seeded["ids"]) if seeded else 0)))
    if stage:
        out["guide"] = guide.brief(stage)
    offer = starter_offer.situation_offer(role_rows, graph_md_text, graph_md_hash)
    if offer:
        out["offer"] = offer
    return out
