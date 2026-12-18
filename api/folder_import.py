from __future__ import annotations

from pathlib import Path
from typing import Any

from store import run_state

from . import docstore, fragment as frag, graph_import, vault_import
from .import_common import CallFailed

DEFAULT_LOCAL_OWNER = "tenant:local"
_RUN_STATE_NOTE = "Refused: a run record's protocol state changes only through the run protocol. Nothing was written."


def _run_state_refusal(nodes: list[dict]) -> dict | None:
    blocked = run_state.writes(nodes)
    if not blocked:
        return None
    return {
        "kind": "ingest",
        "executed": False,
        "error": "run_state_protected",
        "nodes": blocked,
        "note": _RUN_STATE_NOTE,
    }


def _has_markdown_notes(folder: Path) -> bool:
    try:
        vault = vault_import.read_vault(folder)
    except ValueError:
        return False
    return bool(vault.notes or vault.skipped)


def _try_read_graph(folder: Path) -> graph_import.SourceGraph | None:
    try:
        return graph_import.read_source(folder)
    except ValueError:
        return None


def detect_folder_mode(folder: str | Path, requested: str = "auto") -> tuple[str, list[str], graph_import.SourceGraph | None]:
    req = str(requested or "auto").strip().lower()
    if req not in ("auto", "graph", "markdown"):
        raise ValueError(f"invalid mode: {requested!r} (expected auto, graph, or markdown)")
    base = Path(folder).expanduser().resolve()
    if not base.is_dir():
        raise ValueError(f"not a directory: {folder}")
    graph = _try_read_graph(base)
    has_md = _has_markdown_notes(base)
    available: list[str] = []
    if graph is not None:
        available.append("graph")
    if has_md:
        available.append("markdown")
    if req == "graph":
        if graph is None:
            graph = graph_import.read_source(base)
        return "graph", available or ["graph"], graph
    if req == "markdown":
        return "markdown", available or ["markdown"], None
    if graph is not None:
        return "graph", available, graph
    if has_md:
        return "markdown", available, None
    raise ValueError(f"no supported graph or markdown files found in {folder}")


def _direct_store_call(app, owner: str):
    def call(name: str, data: dict) -> dict:
        if name == "vinc_doc_list":
            res = docstore.list_docs(
                app.store,
                owner=owner,
                limit=data.get("limit"),
                cursor=data.get("cursor"),
                detail=data.get("detail") or "full",
            )
            if isinstance(res, dict) and isinstance(res.get("error"), dict):
                raise CallFailed(res)
            return res
        if name == "vinc_doc_put":
            res = docstore.put_doc(
                app.store,
                owner=owner,
                text=str(data.get("text") or ""),
                doc_id=data.get("doc_id") or None,
                title=data.get("title"),
                origin=data.get("origin"),
                topic=data.get("topic") or None,
                mirror=True,
                rules=True,
            )
            if not isinstance(res, dict) or res.get("error") or res.get("executed") is False:
                raise CallFailed(res if isinstance(res, dict) else {"error": str(res)})
            return res
        if name == "vinc_ingest":
            payload = {**data, "owner": owner}
            res = frag.merge_fragment(
                payload,
                store=app.store, arrival="import",
                read_back=True,
                authored=True,
            )
            if not isinstance(res, dict) or res.get("error") or res.get("executed") is False:
                raise CallFailed(res if isinstance(res, dict) else {"error": str(res)})
            return res
        raise ValueError(f"unsupported local import call: {name}")
    return call


def _readonly_doc_list_call(app, owner: str):
    def call(name: str, data: dict) -> dict:
        if name != "vinc_doc_list":
            raise ValueError(f"read-only preview cannot call {name}")
        if app.store is None:
            return {"docs": [], "has_more": False}
        code, res = app._read(lambda r: docstore.list_docs(
            r,
            owner=owner,
            limit=data.get("limit"),
            cursor=data.get("cursor"),
            detail=data.get("detail") or "full",
        ))
        if code != 200:
            raise CallFailed(res if isinstance(res, dict) else {"error": str(res)})
        return res
    return call


def preview_folder(app, body: dict) -> tuple[int, dict]:
    raw_path = body.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return 400, {"executed": False, "error": "missing field: path"}
    owner = str(body.get("owner") or DEFAULT_LOCAL_OWNER)
    namespace = body.get("namespace") if isinstance(body.get("namespace"), str) else None
    try:
        mode, available, graph = detect_folder_mode(raw_path, body.get("mode") or "auto")
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}

    if mode == "graph":
        assert graph is not None
        draft = graph_import.draft_mapping(graph, namespace=namespace)
        notices: list[dict] = []
        if getattr(app, "store", None) is not None:
            draft, notices = graph_import.keep_earlier_concepts(
                graph, draft, graph_import.store_concept_lookup(app.store, owner))
        raw_mapping = body.get("mapping")
        try:
            chosen = graph_import.validate_mapping(raw_mapping) if raw_mapping is not None else draft
            plan = graph_import.plan_import(graph, chosen)
        except ValueError as exc:
            return 400, {"executed": False, "error": str(exc)}
        return 200, {
            "executed": True,
            "notices": notices if raw_mapping is None else [],
            "mode": "graph",
            "available_modes": available,
            "folder": str(graph.root),
            "format": graph.fmt,
            "namespace": plan.mapping.get("namespace"),
            "draft_mapping": draft,
            "mapping": plan.mapping,
            "counts": plan.counts,
            "unmapped": plan.unmapped,
            "refused_edges": plan.refused_edges,
            "dropped_fields": plan.dropped_fields,
            "edge_losses": plan.edge_losses,
            "duplicates": plan.duplicates,
            "dangling_edges": plan.dangling_edges,
            "back_columns": plan.back_columns,
            "skipped_files": list(graph.skipped_files),
        }

    try:
        vault = vault_import.read_vault(raw_path)
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}
    report = vault_import.run(vault, _readonly_doc_list_call(app, owner), dry_run=True, target="local")
    return 200, {
        "executed": True,
        "mode": "markdown",
        "available_modes": available,
        "folder": str(vault.root),
        "notes": report["notes"],
        "links": report["links"],
        "edges": report["edges"],
        "warning": report["warning"],
    }


def apply_folder(app, body: dict) -> tuple[int, dict]:
    raw_path = body.get("path")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return 400, {"executed": False, "error": "missing field: path"}
    owner = str(body.get("owner") or DEFAULT_LOCAL_OWNER)
    namespace = body.get("namespace") if isinstance(body.get("namespace"), str) else None
    try:
        mode, _available, graph = detect_folder_mode(raw_path, body.get("mode") or "auto")
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}

    if mode == "graph":
        assert graph is not None
        raw_mapping = body.get("mapping")
        try:
            mapping = (graph_import.validate_mapping(raw_mapping)
                       if raw_mapping is not None
                       else graph_import.draft_mapping(graph, namespace=namespace))
            checked_plan = graph_import.plan_import(graph, mapping)
        except ValueError as exc:
            return 400, {"executed": False, "error": str(exc)}
        refusal = _run_state_refusal(checked_plan.nodes)
        if refusal is not None:
            return 200, refusal

        def _run_graph(job) -> dict:
            def on_progress(phase: str, done: int, total: int) -> None:
                job.progress = {"phase": phase, "done": done, "total": total}
            on_progress("plan", 0, 1)
            report = graph_import.run(
                graph,
                mapping,
                _direct_store_call(app, owner),
                dry_run=False,
                target="local",
                on_progress=on_progress,
                earlier_concepts=(graph_import.store_concept_lookup(app.store, owner)
                                  if raw_mapping is None else None),
            )
            app._graph_results.clear_owner(owner)
            return report

        job = app.jobs.submit("import:folder:graph", _run_graph, with_job=True)
        return 202, job.to_dict()

    try:
        vault = vault_import.read_vault(raw_path)
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}

    def _run_markdown(job) -> dict:
        def on_progress(phase: str, done: int, total: int) -> None:
            job.progress = {"phase": phase, "done": done, "total": total}
        on_progress("scan", 0, len(vault.notes))
        report = vault_import.run(
            vault,
            _direct_store_call(app, owner),
            dry_run=False,
            target="local",
            on_progress=on_progress,
        )
        app._graph_results.clear_owner(owner)
        return report

    job = app.jobs.submit("import:folder:markdown", _run_markdown, with_job=True)
    return 202, job.to_dict()


def _merge_plan(store, owner: str | None, plan: graph_import.Plan, max_domains: int | None) -> dict:
    refusal = _run_state_refusal(plan.nodes)
    if refusal is not None:
        return refusal
    nodes_created = 0
    nodes_matched = 0
    edges_created = 0
    edges_unchanged = 0
    edges_skipped_dup = 0
    warnings: list[str] = []

    def _apply_step(payload: dict) -> dict:
        res = frag.merge_fragment(
            payload,
            store=store, arrival="import",
            max_domains=max_domains,
            read_back=True,
            authored=True,
        )
        if not isinstance(res, dict) or res.get("error") or res.get("executed") is False:
            return res if isinstance(res, dict) else {"executed": False, "error": str(res)}
        return res

    if plan.nodes:
        r_nodes = _apply_step({"owner": owner, "nodes": plan.nodes, "edges": []})
        if r_nodes.get("error") or r_nodes.get("executed") is False:
            return r_nodes
        nm = (r_nodes.get("merged") or {}).get("nodes") or {}
        nodes_created += int(nm.get("created") or 0)
        nodes_matched += int(nm.get("matched") or 0)
        warnings.extend(str(w) for w in (r_nodes.get("warnings") or []))

    std_edges = [e for e in plan.edges if e.get("type") in graph_import.VINC_EDGES]
    typed_edges = [e for e in plan.edges if e.get("type") not in graph_import.VINC_EDGES]

    if std_edges:
        r_edges = _apply_step({"owner": owner, "nodes": [], "edges": std_edges})
        if r_edges.get("error") or r_edges.get("executed") is False:
            return r_edges
        em = (r_edges.get("merged") or {}).get("edges") or {}
        same = int(em.get("unchanged") or 0)
        edges_created += max(0, int(em.get("created") or 0) - same)
        edges_unchanged += same
        edges_skipped_dup += int(em.get("skipped_duplicate") or 0)
        warnings.extend(str(w) for w in (r_edges.get("warnings") or []))

    if typed_edges:
        r_typed = _apply_step({"owner": owner, "nodes": [], "edges": typed_edges})
        if r_typed.get("error") or r_typed.get("executed") is False:
            return r_typed
        em = (r_typed.get("merged") or {}).get("edges") or {}
        same = int(em.get("unchanged") or 0)
        edges_created += int(em.get("created") or 0)
        edges_unchanged += same
        edges_skipped_dup += int(em.get("skipped_duplicate") or 0)
        warnings.extend(str(w) for w in (r_typed.get("warnings") or []))

    return {
        "executed": True,
        "applied": True,
        "action": "apply",
        "namespace": plan.mapping.get("namespace"),
        "counts": plan.counts,
        "merged": {
            "nodes": {"created": nodes_created, "matched": nodes_matched},
            "edges": {
                "created": edges_created,
                "unchanged": edges_unchanged,
                "skipped_duplicate": edges_skipped_dup,
            },
        },
        "refused_edges": plan.refused_edges,
        "dropped_fields": plan.dropped_fields,
        "id_map": plan.id_map,
        "kind_map": plan.kind_map,
        "warnings": warnings[:30],
    }


def _dict_str_str(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    return {str(k): str(v) for k, v in raw.items()}


def import_graph(app, body: dict, *, max_domains: int | None = None) -> tuple[int, dict]:
    action = str(body.get("action") or "").strip().lower()
    if action not in ("plan", "apply"):
        return 400, {"executed": False, "error": "action must be 'plan' or 'apply'"}
    namespace = body.get("namespace") if isinstance(body.get("namespace"), str) else None
    try:
        graph = graph_import.source_from_dict(body.get("source"), namespace=namespace)
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}

    draft = graph_import.draft_mapping(graph, namespace=namespace)
    notices: list[dict] = []
    if getattr(app, "store", None) is not None:
        draft, notices = graph_import.keep_earlier_concepts(
            graph, draft, graph_import.store_concept_lookup(app.store, body.get("owner") or None))
    raw_mapping = body.get("mapping")
    try:
        chosen = graph_import.validate_mapping(raw_mapping) if raw_mapping is not None else draft
        plan = graph_import.plan_import(
            graph,
            chosen,
            id_map=_dict_str_str(body.get("id_map")),
            kind_map=_dict_str_str(body.get("kind_map")),
            title_map=_dict_str_str(body.get("title_map")),
        )
    except ValueError as exc:
        return 400, {"executed": False, "error": str(exc)}

    if action == "plan":
        return 200, {
            "executed": True,
            "applied": False,
            "action": "plan",
            "notices": notices if raw_mapping is None else [],
            "format": graph.fmt,
            "namespace": plan.mapping.get("namespace"),
            "draft_mapping": draft,
            "mapping": plan.mapping,
            "counts": plan.counts,
            "unmapped": plan.unmapped,
            "refused_edges": plan.refused_edges,
            "dropped_fields": plan.dropped_fields,
            "edge_losses": plan.edge_losses,
            "duplicates": plan.duplicates,
            "dangling_edges": plan.dangling_edges,
            "back_columns": plan.back_columns,
            "id_map": plan.id_map,
            "kind_map": plan.kind_map,
            "warning": None,
        }

    refusal = _run_state_refusal(plan.nodes)
    if refusal is not None:
        return 200, refusal

    owner = body.get("owner") or None
    res = app._run_mutation(
        "import:graph",
        body,
        lambda: _merge_plan(app.store, owner, plan, max_domains),
    )
    if isinstance(res, dict) and res.get("executed") is not False:
        res.setdefault("format", graph.fmt)
    return 200, res
