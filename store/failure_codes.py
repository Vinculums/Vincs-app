# -*- coding: utf-8 -*-
from __future__ import annotations

__all__ = [
    "KEY", "NOT_FOUND", "INVALID", "UNAVAILABLE", "ALL",
    "DOCUMENT_NOT_FOUND", "NO_REACHABLE_STORE", "OWNER_REQUIRED", "ROLE_REQUIRED",
    "DISTINCT_NODE_IDS_REQUIRED", "INVALID_ROLE_PAGINATION", "INVALID_PATHS", "INVALID_EDGES_QUERY",
    "INVALID_VALIDITY_DATE", "MERGE_PAIR_NOT_CONCEPTS", "MERGE_PAIR_SAME_NODE",
    "UNSUPPORTED_EDGE_TYPE", "SIDECAR_SERVER_ERROR", "SIDECAR_WRITE_UNCONFIRMED",
]

KEY = "error_code"

DOCUMENT_NOT_FOUND = "document_not_found"
NO_REACHABLE_STORE = "no_reachable_store"
OWNER_REQUIRED = "owner_required"
ROLE_REQUIRED = "role_required"
DISTINCT_NODE_IDS_REQUIRED = "distinct_node_ids_required"
INVALID_ROLE_PAGINATION = "invalid_role_pagination"
INVALID_PATHS = "invalid_paths"
INVALID_EDGES_QUERY = "invalid_edges_query"
INVALID_VALIDITY_DATE = "invalid_validity_date"
MERGE_PAIR_NOT_CONCEPTS = "merge_pair_not_concepts"
MERGE_PAIR_SAME_NODE = "merge_pair_same_node"
UNSUPPORTED_EDGE_TYPE = "unsupported_edge_type"
SIDECAR_SERVER_ERROR = "sidecar_server_error"
SIDECAR_WRITE_UNCONFIRMED = "sidecar_write_unconfirmed"

NOT_FOUND = frozenset({DOCUMENT_NOT_FOUND})

INVALID = frozenset({
    OWNER_REQUIRED, ROLE_REQUIRED, DISTINCT_NODE_IDS_REQUIRED, INVALID_ROLE_PAGINATION,
    INVALID_PATHS, INVALID_EDGES_QUERY, INVALID_VALIDITY_DATE,
    "invalid_dry_run", "invalid_preview_digest", "invalid_expected_content_hash",
    "invalid_operation_id", "invalid_role_pin", "output_required",
    "task_required", "invalid_run_state",
})

UNAVAILABLE = frozenset({
    NO_REACHABLE_STORE, "write_precondition_unavailable", "receipt_read_unavailable",
    "receipt_capacity_unavailable", "run_not_saved",
})

ALL = NOT_FOUND | INVALID | UNAVAILABLE
