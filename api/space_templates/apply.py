from __future__ import annotations

from .. import docstore, graphmd, import_plan
from .. import fragment as frag
from . import GENERAL, LANGS, adds_nodes, get, known, nodes_of, provenance, stores_graph_md


class TemplateRefusal(ValueError):
    pass


def _skipped_nodes(plan) -> list[dict]:
    out = []
    for node, planned, state, reason in plan.nodes:
        if state == "new":
            continue
        nid = planned.nid if planned is not None else str(node.get("id") or "") if isinstance(node, dict) else ""
        kind = planned.ntype if planned is not None and planned.ntype else (
            str(node.get("type") or "") if isinstance(node, dict) else "")
        out.append({"id": nid, "kind": kind, "reason": reason or state})
    out += [{"id": frag.edge_key(e) if isinstance(e, dict) else "", "kind": "edge", "reason": reason or state}
            for e, state, reason in plan.edges if state != "new"]
    return out


def _graph_md(store, *, owner: str, template: str, lang: str, day: str) -> tuple[str, dict | None]:
    doc_id = docstore.resolve_conventions_doc_id(store, owner)
    if docstore.doc_meta(store, doc_id, owner=owner) is not None:
        return "exists", {"id": doc_id, "kind": "document", "reason": "exists"}
    built = graphmd.build(store, owner=owner, lang=lang, day=day, template=template)
    if not built.get("executed"):
        raise TemplateRefusal(built.get("error") or "graphmd_build_failed")
    put = docstore.put_doc(store, owner=owner, text=built["text"], doc_id=doc_id, title="GRAPH.md",
                           origin=graphmd.CONVENTIONS_ORIGIN, create_only=True)
    if put.get("error") == "write_conflict":
        return "exists", {"id": doc_id, "kind": "document", "reason": "exists"}
    if not put.get("executed"):
        raise TemplateRefusal(str(put.get("error") or "graph_md_not_written"))
    return "created", None


def _stored_lang(store, owner: str) -> str:
    got = docstore.get_doc(store, docstore.resolve_conventions_doc_id(store, owner), owner=owner)
    text = got.get("text") if got.get("executed") else None
    return graphmd._lang_of(text) if isinstance(text, str) and text.strip() else "en"


def apply(store, *, owner: str, template: str, lang: str | None = None, day: str = "") -> dict:
    if not known(template):
        raise TemplateRefusal("unknown_template")
    chosen = get(template)
    lang = lang if lang in LANGS else _stored_lang(store, owner)
    skipped: list[dict] = []
    created: list[str] = []
    if adds_nodes(chosen):
        nodes, edges = nodes_of(chosen)
        nodes = provenance.tagged(nodes, template)
        plan = import_plan.classify(store, {"nodes": nodes, "edges": edges}, owner=owner)
        picked, picked_edges = import_plan.select(plan, mode=import_plan.ADD_NEW)
        skipped += _skipped_nodes(plan)
        if picked or picked_edges:
            res = frag.merge_fragment({"owner": owner, "nodes": picked, "edges": picked_edges},
                                      store=store, authored=False,
                                      template_provenance=True)
            if res.get("executed") is not True or res.get("error"):
                raise TemplateRefusal(str(res.get("error") or "fragment_not_written"))
            created = import_plan.landed(plan, mode=import_plan.ADD_NEW)["created_ids"]
    graph_md = "none"
    if owner.startswith("team:") or (template != GENERAL and stores_graph_md(chosen)):
        graph_md, held = _graph_md(store, owner=owner, template=template, lang=lang, day=day)
        if held:
            skipped.append(held)
    return {"kind": "template.apply", "executed": True, "template": template, "lang": lang,
            "graph_md": graph_md, "created": created, "skipped": skipped}
