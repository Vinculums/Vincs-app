# -*- coding: utf-8 -*-
from __future__ import annotations

from store import topic_conversion_guard

UNAUTHENTICATED_ROUTES: dict[tuple[str, str], str | None] = {
    ("GET", "/health"): None,
    ("POST", "/connect/callback"): "connect_callback",
}

GET_ROUTES: dict[str, str] = {
    "/recall": "read_recall", "/domains": "read_domains",
    "/topic-nodes": "read_topic_nodes",
    "/tokens/export": "read_tokens_export",
    "/view": "read_view", "/ledger": "read_ledger", "/share": "read_share",
    "/coupling": "read_coupling", "/promote-candidates": "read_promote",
    "/suggest-ties": "read_suggest", "/diagnose": "read_diagnose",
    "/merge-candidates": "read_merge_candidates",
    "/merge-rejections": "read_merge_rejections",
    "/neighbors": "read_neighbors", "/path": "read_path",
    "/node-edges": "read_node_edges",
    "/roles": "read_roles",
    "/roles/export": "read_role_export",
    "/roles/hosts": "read_role_hosts",
    "/roles/rules": "read_role_rules",
    "/procedures": "read_procedures",
    "/policies": "read_policies",
    "/learner": "read_learner", "/graph": "read_graph",
    "/graph/roots": "read_graph_roots",
    "/search": "read_search", "/decide": "read_decide",
    "/decide-paths": "read_decide_paths",
    "/types": "read_types", "/types/review": "read_type_review",
    "/types/export": "read_type_export", "/types/reason": "read_type_reason",
    "/doc": "read_doc", "/docs": "read_docs",
    "/conventions": "read_conventions",
    "/templates": "read_templates",
    "/nav-tree": "read_nav_tree",
    "/changes": "read_changes",
    "/diagnostics/writes": "read_write_waits",
    "/doc/highlights": "read_doc_highlights",
    "/doc/context": "read_doc_context",
    "/node": "read_node",
    "/node-context": "read_node_context",
    "/operation-status": "read_operation_status",
    "/events": "read_events",
    "/runs": "read_runs",
    "/runs/person-waits": "read_person_waits",
    "/agent-writes": "read_agent_writes",
    "/eval-cards": "read_eval_cards",
    "/community-agent/import-result": "read_community_agent_result",
    "/brief": "read_brief",
    "/edge-context": "read_edge_context",
    "/ledger-drilldown": "read_ledger_drilldown",
    "/docs-in-range": "read_docs_in_range",
    "/sync/domains": "read_sync_domains",
    "/sync/pull-delta": "read_sync_pull_delta",
    "/sync/docs-export": "read_sync_docs_export",
    "/config": "read_config", "/config/inspect": "read_config_inspect",
    "/embed/pending": "read_embed_pending",
    "/owner-stats": "read_owner_stats",
    "/situation": "read_situation",
    "/starter-offer": "read_starter_offer",
    "/connect/status": "read_connect_status",
}

GET_ROUTE_KWARGS: dict[str, dict] = {"/graph": {"wire": True}}

GET_PREFIX_ROUTES: dict[str, str] = {"/plan/": "read_plan", "/jobs/": "get_job"}

POST_ROUTES: dict[str, str] = {
    "/pin": "write_pin", "/tag": "write_tag", "/touch": "write_touch",
    "/topic-conversion": "write_topic_conversion",
    "/topic-description": "write_topic_description",
    "/activate": "write_activate", "/backup": "submit_backup",
    "/community-agent/export": "render_community_agent",
    "/roles/check": "check_role_output",
    "/community-pack/inspect": "inspect_community_pack",
    "/community-agent/import-preview": "preview_community_agent",
    "/community-agent/import": "import_community_agent",
    "/ingest": "write_ingest",
    "/import/preview": "read_import_preview",
    "/import/folder/preview": "write_import_folder_preview",
    "/import/folder/apply": "submit_import_folder_apply",
    "/import/graph": "write_import_graph",
    "/delete": "write_delete", "/delete-edge": "write_delete_edge",
    "/merge-nodes": "write_merge",
    "/merge-reject": "write_merge_reject",
    "/doc/put": "write_doc_put", "/doc/delete": "write_doc_delete",
    "/conventions/build": "write_conventions_build",
    "/template/apply": "write_template_apply",
    "/doc/put-file": "write_doc_put_file",
    "/doc/extract": "write_doc_extract",
    "/doc/reembed": "write_doc_reembed",
    "/evidence/backfill": "write_evidence_backfill",
    "/embed/apply": "write_embed_apply",
    "/node-mirror/rebuild": "write_node_mirror_rebuild",
    "/domain/rename": "write_domain_rename",
    "/types/ratify": "write_type_ratify", "/types/reject": "write_type_reject",
    "/types/rename": "write_type_rename", "/types/reason": "write_type_reason",
    "/types/merge": "write_type_merge", "/types/unmerge": "write_type_unmerge",
    "/sync/domains": "write_sync_domains",
    "/sync/apply-delta": "write_sync_apply_delta",
    "/sync/docs-apply": "write_sync_docs_apply",
    "/sync/purge-owner": "write_sync_purge_owner",
    "/sync": "submit_sync",
    "/sync/push-all": "submit_sync_push_all",
    "/sync/pull-all": "submit_sync_pull_all",
    "/config/move": "submit_config_move",
    "/config": "write_config",
    "/config/inspect-database": "write_config_inspect_database",
    "/shutdown": "write_shutdown",
    "/connect/start": "write_connect_start",
    "/space/proxy": "write_space_proxy",
}

POST_PREFIX_ROUTES: dict[str, str] = {"/ingest/": "submit_ingest"}

POST_WITHOUT_STORE = frozenset({
    "/community-agent/export",
    "/community-pack/inspect",
    "/connect/start",
    "/space/proxy",
    "/config", "/config/inspect-database",
    "/shutdown",
})


def store_unavailable() -> dict:
    out = {"error": "no reachable store", "note": "no reachable store"}
    try:
        from store.backend import last_open_error
        if last_open_error():
            out["open_error"] = last_open_error()
    except Exception:   # noqa: BLE001 — 진단이 응답을 죽이지 않는다
        pass
    return out


def route_get(app, path: str, params: dict):
    if app.store is not None and topic_conversion_guard.guard_active(app.store):
        from . import topic_conversion as conversion
        code, result = app._read(lambda r: conversion.check_read(r, params.get("owner")))
        if code != 200:
            return code, result
    name = GET_ROUTES.get(path)
    if name is not None:
        return getattr(app, name)(params, **GET_ROUTE_KWARGS.get(path, {}))
    for prefix, name in GET_PREFIX_ROUTES.items():
        if path.startswith(prefix):
            return getattr(app, name)(path[len(prefix):], params)
    return 404, {"error": f"no such route: GET {path}"}


def route_post(app, path: str, body: dict):
    name = POST_ROUTES.get(path)
    if name is not None:
        if app.store is None and path not in POST_WITHOUT_STORE:
            return 503, {"executed": False, **store_unavailable()}
        return getattr(app, name)(body)
    for prefix, name in POST_PREFIX_ROUTES.items():
        if path.startswith(prefix):
            if app.store is None:
                return 503, {"executed": False, **store_unavailable()}
            return getattr(app, name)(path[len(prefix):], body)
    return 404, {"error": f"no such route: POST {path}"}


def dispatch(app, method: str, path: str, params: dict):
    if method == "GET":
        return route_get(app, path, params)
    if method == "POST":
        return route_post(app, path, params)
    raise ValueError(f"unsupported method: {method}")
