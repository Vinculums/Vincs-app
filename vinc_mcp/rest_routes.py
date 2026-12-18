from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
from urllib.parse import unquote


@lru_cache(maxsize=None)
def _pattern(path: str) -> re.Pattern:
    def capture(match):
        field = match.group(1)
        value = ".+?" if field == "id" and path.startswith("/v1/nodes/") else "[^/]+"
        return f"(?P<{field}>{value})"
    return re.compile(re.sub(r"\{([a-z_]+)\}", capture, path))


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    tool: str
    query: tuple[str, ...] = ()
    body: tuple[str, ...] = ()
    path_args: tuple[tuple[str, str], ...] = ()
    success: int = 200
    repeatable: tuple[str, ...] = ()

    def match(self, method: str, path: str) -> dict[str, str] | None:
        if method != self.method:
            return None
        found = _pattern(self.path).fullmatch(path)
        return {key: unquote(value) for key, value in found.groupdict().items()} if found else None


_TYPE_READ_QUERY = ("entity_type", "rel_type", "infer", "include_inferred")


READ_ROUTES = (
    Route("POST", "/v1/community/read", "community_read", body=("action", "payload")),
    Route("GET", "/v1/operations/{operation_id}", "vinc_operation_status",
          path_args=(("operation_id", "operation_id"),)),
    Route("GET", "/v1/roles", "vinc_role", query=("limit", "offset", "rules", "host")),
    Route("GET", "/v1/roles/{id}", "vinc_role", query=("expected_hash", "expected_rev", "compact", "rules", "host"),
          path_args=(("id", "role"),)),
    Route("GET", "/v1/roles/{id}/export", "vinc_role_export", query=("format", "vinc_servers"),
          path_args=(("id", "role"),)),
    Route("GET", "/v1/roles/{id}/eval-cards", "vinc_eval_cards", query=("limit",),
          path_args=(("id", "role"),)),
    Route("POST", "/v1/roles/{id}/check", "vinc_role_check",
          body=("output", "person_only_requests", "self_authored"), path_args=(("id", "role"),)),
    Route("GET", "/v1/procedures", "vinc_procedure", query=("limit", "offset")),
    Route("GET", "/v1/procedures/{id}", "vinc_procedure", path_args=(("id", "procedure"),)),
    Route("GET", "/v1/policies", "vinc_policy", query=("limit", "offset")),
    Route("GET", "/v1/policies/{id}", "vinc_policy", path_args=(("id", "policy"),)),
    Route("GET", "/v1/me", "vinc_whoami", query=("types_review",)),
    Route("GET", "/v1/conventions", "vinc_conventions", query=("lang", "topic", "types", "as_of")),
    Route("GET", "/v1/domains", "vinc_domains", query=("detail",)),
    Route("GET", "/v1/topics/nodes", "vinc_topic_nodes",
          query=("topic", "kind", "exact", "limit", "offset", "props", "unfiled")),
    Route("GET", "/v1/topics/tokens", "vinc_tokens_export", query=("topic",)),
    Route("POST", "/v1/search", "vinc_search",
          body=("query", "limit", "cursor", "detail", "historical", "as_of", "known_at", "mode", "kinds",
                "raw", *_TYPE_READ_QUERY)),
    Route("POST", "/v1/brief", "vinc_brief",
          body=("query", "max_excerpts", "historical", "as_of", "known_at", "mode", "kinds",
                "raw", *_TYPE_READ_QUERY)),
    Route("GET", "/v1/nodes/{id}", "vinc_node", query=("seen", "raw"), repeatable=("seen",),
          path_args=(("id", "node_id"),)),
    Route("GET", "/v1/nodes/{id}/neighbors", "vinc_neighbors",
          query=("limit", "as_of", "known_at", "raw", *_TYPE_READ_QUERY), path_args=(("id", "node"),)),
    Route("GET", "/v1/edges", "vinc_edges",
          query=("type", "dir", "limit", "offset", *_TYPE_READ_QUERY)),
    Route("GET", "/v1/nodes/{id}/edges", "vinc_edges",
          query=("type", "dir", "limit", "offset", *_TYPE_READ_QUERY), path_args=(("id", "node"),)),
    Route("POST", "/v1/edges/query", "vinc_edges",
          body=("nodes", "type", "dir", "limit", "offset", *_TYPE_READ_QUERY)),
    Route("GET", "/v1/nodes/{id}/graph", "vinc_graph",
          query=("depth", "detail", "select", "review_mirror", "as_of", "known_at", *_TYPE_READ_QUERY),
          path_args=(("id", "seed_id"),)),
    Route("POST", "/v1/graph", "vinc_graph",
          body=("seed_id", "url", "depth", "detail", "select", "review_mirror", "as_of", "known_at",
                *_TYPE_READ_QUERY)),
    Route("GET", "/v1/nodes/{id}/tie-suggestions", "vinc_suggest_ties",
          query=("limit",), path_args=(("id", "node"),)),
    Route("GET", "/v1/path", "vinc_path",
          query=("a", "b", "max_depth", "weight", "as_of", "known_at", *_TYPE_READ_QUERY)),
    Route("GET", "/v1/episodes", "vinc_recall",
          query=("domain", "tags", "limit", "cursor", "as_of", "known_at")),
    Route("GET", "/v1/decide", "vinc_decide", query=("topic", "depth")),
    Route("POST", "/v1/decide/paths", "vinc_decide_paths", body=("paths", "member_limit")),
    Route("GET", "/v1/diagnose", "vinc_diagnose",
          query=("kind", "node", "member_limit", "cursor")),
    Route("GET", "/v1/merge-candidates", "vinc_merge_candidates",
          query=("limit", "include_structural", "min_score")),
    Route("GET", "/v1/merge-rejections", "vinc_merge_rejections"),
    Route("GET", "/v1/documents", "vinc_doc_list",
          query=("limit", "cursor", "detail")),
    Route("GET", "/v1/documents/{doc_id}", "vinc_doc_get", query=("seen",), repeatable=("seen",),
          path_args=(("doc_id", "doc_id"),)),
    Route("GET", "/v1/events", "vinc_events", query=("since", "role", "kinds", "limit")),
    Route("GET", "/v1/runs", "vinc_runs", query=("cited", "role", "flagged", "limit")),
    Route("GET", "/v1/runs/{run}", "vinc_runs", path_args=(("run", "run"),)),
)

WRITE_ROUTES = (
    Route("POST", "/v1/runs", "vinc_run_start",
          body=("role", "task", "subject", "run_id", "host", "model_family"),
          success=201),
    Route("POST", "/v1/runs/{run}/steps", "vinc_run_submit",
          body=("output", "answer", "abandon", "owner_close", "close_reason",
                "person_only_requests", "cited_ids", "usage",
                "capabilities_used", "actions_run", "host_record", "expires_in_s", "verdict",
                "verdict_note", "host", "model_family", "trace_ref"),
          path_args=(("run", "run"),)),
    Route("POST", "/v1/types/reason", "vinc_type_reason_start", body=("max_nodes", "max_seconds"),
          success=202),
    Route("POST", "/v1/community", "community_write", body=("action", "payload", "client_name")),
    Route("POST", "/v1/merge-rejections", "vinc_merge_reject",
          body=("a", "b", "note", "undo", "operation_id")),
    Route("POST", "/v1/fragments", "vinc_ingest", body=("nodes", "edges", "review_claims", "create_only", "operation_id")),
    Route("POST", "/v1/records/rows", "vinc_ingest_rows",
          body=("format", "text", "map", "delimiter", "create_only", "review_claims", "on_bad_row", "dry_run",
                "operation_id")),
    Route("POST", "/v1/topics/tokens", "vinc_tokens_import",
          body=("files", "entry", "topic", "prefix", "update", "retire_missing", "dry_run", "operation_id")),
    Route("POST", "/v1/nodes/merge", "vinc_merge_nodes",
          body=("keep_id", "drop_id", "dry_run", "preview_digest", "operation_id")),
    Route("DELETE", "/v1/nodes/{id}", "vinc_delete",
          query=("dry_run", "stray_type", "preview_digest", "operation_id"), path_args=(("id", "node_id"),)),
    Route("DELETE", "/v1/edges", "vinc_delete_edge",
          query=("from_id", "to_id", "type", "subtype", "dry_run", "preview_digest", "operation_id")),
    Route("PUT", "/v1/documents/{doc_id}", "vinc_doc_put",
          body=("text", "title", "origin", "topic", "content_time", "valid_from", "valid_until", "superseded_by", "expected_content_hash", "create_only", "operation_id"),
          path_args=(("doc_id", "doc_id"),)),
    Route("POST", "/v1/documents", "vinc_doc_put",
          body=("text", "title", "origin", "topic", "content_time", "valid_from", "valid_until",
                "superseded_by", "expected_content_hash", "create_only", "operation_id"), success=201),
    Route("DELETE", "/v1/documents/{doc_id}", "vinc_doc_delete",
          query=("dry_run", "preview_digest", "operation_id"),
          path_args=(("doc_id", "doc_id"),)),
    Route("POST", "/v1/documents/{doc_id}/extract", "vinc_doc_extract",
          body=("apply", "candidates", "operation_id"), path_args=(("doc_id", "doc_id"),)),
)
ROUTES = READ_ROUTES + WRITE_ROUTES
HOST_EXCLUSIONS = frozenset({"search", "fetch"})


DOC_EXTRACT_SPLIT = {False: "vinc_doc_extract_preview", True: "vinc_doc_extract_apply"}


def tool_for(route: Route, args: dict) -> tuple[str, dict]:
    if route.tool != "vinc_doc_extract":
        return route.tool, args
    rest = {key: value for key, value in args.items() if key != "apply"}
    if not args.get("apply"):
        rest.pop("operation_id", None)
    return DOC_EXTRACT_SPLIT[bool(args.get("apply"))], rest


def find_route(method: str, path: str) -> tuple[Route, dict[str, str]] | None:
    for route in sorted(ROUTES, key=lambda r: len(re.sub(r"\{[^}]+\}", "", r.path)),
                        reverse=True):
        fields = route.match(method, path)
        if fields is not None:
            return route, fields
    return None


def allowed_methods(path: str) -> set[str]:
    return {route.method for route in ROUTES if route.match(route.method, path) is not None}
