# -*- coding: utf-8 -*-
from __future__ import annotations

import datetime as _dt
import itertools
import json
import math
import os
import re

from store.config import StoreConfig, load_config
from store.backend import open_store
from store import pkns
from store.embedded_schema import wiki_pairs_open
from store.envflag import truthy
from engines import domain_hierarchy

from . import graphmd
from vinc_rag import excerpt as _excerpt
from vinc_rag import retrieval as _retrieval

from store.querybase import (  # noqa: E402,F401  (재수출)
    QueryPlan,
    _KO_SUFFIXES,
    _MON,
    _MONTHS,
    _Q_TIME,
    _SCOPE_VALUE,
    _STOP_TOKENS,
    _VALIDITY_EMPTY,
    _classify_chunk_error,
    _pad_date,
    _props_to_obj,
    _strip_ko_suffix,
    _today,
    _validity_cols,
    domain_counts_plan,
    domain_names,
    domain_names_plan,
    domain_subtree_where,
    domains as _domain_rows,
    execute,
    holds_during,
    normalize_query_tokens,
    query_time,
    resolve_as_of,
    time_scope,
    validity_state,
)
from vinc_rag.retrieval import (  # noqa: E402,F401  (재수출)
    CHUNK_RRF_K,
    NODE_SCAN_CAP,
    PREF_WEIGHTS,
    RECALL_ORDER,
    SEARCH_POOL_CAP,
    UNSTAMPED_RUNTIME_NOTE,
    _ARM_LABEL,
    _FIELD_RANK,
    _FTS_REMNANT,
    _ID_PREFIX_TOKENS,
    _RUNTIME_STAMP_OWNERS,
    _SEM_GAP,
    _UnscopedChunkSearch,
    _VECTOR_WIDTH_MISMATCH,
    _attach_doc_titles,
    _chunk_arms,
    _chunk_count,
    _domains_for_ids,
    _encoder_runtime_warning,
    _fuse_node_hits,
    _graph_arm_search,
    _id_token,
    _node_fallback_search,
    _recall_fingerprint,
    _recall_refusal,
    _row_validity,
    _stored_runtimes,
    _summary_row,
    _validity_for_ids,
    _visible,
    cursor_decode,
    cursor_encode,
    query_fingerprint,
    recall,
    recall_plan,
    rrf_fuse,
    score_preference,
)

from .query_base import (  # noqa: E402,F401  (재수출)
    BASIS_CONTENT,
    BASIS_RECORDED,
    SYNC_EDGE_RELS,
    WIKI_EDGE_RELS,
    _CC_RELS,
    _CONCEPT_READ_PATTERN,
    _DIRECTED_RELS,
    _FRAGMENT_EDGE_TO_REL,
    _GRAPH_READ_PAIRS,
    _OWNER_SCOPED_LABELS,
    _RECORD_RELS,
    _REVERSED_RELS,
    _SEED_TABLES,
    _SEMANTIC_LABELS,
    _SEMANTIC_PK,
    _SYNCED_EDGE_RELS,
    _WIKI_READ_PAIRS,
    _bridge_owner_pred,
    _derive_sync_edge_rels,
    _edge_cost,
    _graph_read_pairs,
    _seed_table,
    _stamp_validity,
    _store_scope,
    _stored_column,
    _topic_description_mirrors_by_domain,
    _track_cols,
    _wiki_read_pairs,
    domains,
    near_nodes,
    node,
    node_plan,
    normalize_domains,
)

from .graph_layout import (  # noqa: E402,F401  (재수출)
    LAYOUTS,
    _Branch,
    _CONE0,
    _CONE_MAX,
    _CONE_MIN,
    _LAYOUT_ALIAS,
    _R_BRANCH,
    _R_LEAF,
    _arc_gap,
    _build_tree,
    _cluster,
    _common_prefix,
    _dedupe_planar,
    _domain_order,
    _domain_path,
    _global_hub,
    _global_rank,
    _mean_angle,
    _ordered_children,
    _shared_prefix,
    _shell,
    layout_positions,
)

from .graph_edit import (  # noqa: E402,F401  (재수출)
    _NODE_PK,
    _OWNER_STAT_LABELS,
    _OWNER_STAT_NODE_KEYS,
    _TYPED_DELETE_PAIRS,
    _delete_preview_edges,
    _drop_node_identifiers,
    _drop_node_shadows,
    _purge_labels,
    _purge_sync_base,
    _purge_sync_meta,
    _resolve_delete_edge,
    _write_edge_tombstone,
    _write_tombstone,
    delete_edge,
    delete_node,
    merge_nodes,
    owner_stats,
    purge_owner,
    rename_domain,
    sync_edge_spec,
)

from .graph_rank import (  # noqa: E402,F401  (재수출)
    PPR_DEFAULT_WEIGHT,
    PPR_EDGE_WEIGHTS,
    PPR_RECENCY_HALF_LIFE_DAYS,
    PPR_RECENCY_WEIGHT,
    PRIZE_REACH_CAP,
    _node_date,
    _prize_pick,
    attach_ppr,
    concept_edge_ids_plan,
    ppr_recent,
    ppr_scores,
    prize_subgraph,
)

from .graph_read import (  # noqa: E402,F401  (재수출)
    _GRAPH_AXIS_PLANS,
    _GRAPH_READ_PLANS,
    _SEED_FIELDS,
    TOPIC_MEMBERS_LIMIT,
    _apply_basis,
    _derive_bridge_domains,
    _ledger_ego_ids,
    _mark_topic_descriptions,
    _normalize_topic_arg,
    _normalize_topic_kind,
    _order_graph_result,
    _seed_topic_members,
    _topic_node_tables,
    _topic_nodes_exclude,
    _topic_nodes_failed,
    _topic_nodes_where,
    bridge_coupling_plan,
    bridge_rows_plan,
    bridge_ties_plan,
    concept_domains_plan,
    coupling,
    decision_relation_rows_plan,
    decision_rows_plan,
    decision_seed_rows_plan,
    direct_coupling_plan,
    domain_ties_plan,
    domains_plan,
    entity_rows_for_ids_plan,
    entity_subgraph_ids_plan,
    episode_rows_plan,
    graph,
    graph_plan,
    graph_preview,
    graph_rows_for_ids_plan,
    ledger_link_plan,
    ledger_origin_plan,
    record_relation_rows_plan,
    record_rows_plan,
    record_subgraph_ids_plan,
    seed_lookup_plan,
    shape_graph,
    subgraph_hops_plan,
    subgraph_ids_plan,
    topic_nodes,
    topic_nodes_count_plan,
    topic_nodes_plan,
    topic_nodes_props_plan,
    typed_relation_rows_plan,
    view_l0,
)

from .neighbors import (  # noqa: E402,F401  (재수출)
    _ATTACH_AXIS,
    _TYPED_TARGETS,
    _attach_reverse_cypher,
    _domain_neighbors,
    _row_to_edge,
    _space_typed_edges,
    _typed_neighbors_cypher,
    entity_neighbors_plan,
    neighbors,
    neighbors_plan,
    node_attachments_plan,
    node_edges,
    record_relations_plan,
    semantic_typed_neighbors_plan,
)

from .paths import (  # noqa: E402,F401  (재수출)
    PATH_LIMIT,
    PATH_TIE_EPS,
    WEIGHT_CONFIDENCE,
    WEIGHT_HOPS,
    _NON_CONCEPT_PREFIXES,
    _NON_PATH_PREFIXES,
    _concept_only_refusal,
    _node_seq,
    _probe_node,
    _record_pair_refusal,
    _same_endpoint_path,
    _unknown_node_refusal,
    _weighted_shortest_path,
    path_candidates_plan,
    shortest_path,
    shortest_path_plan,
    weighted_paths,
)

from .node_read import (  # noqa: E402,F401  (재수출)
    _NODE_LINKS_CAP,
    _NODE_SOURCES_CAP,
    _cite_doc_rows,
    _conf,
    _doc_cite_ids,
    _domain_context,
    _drop_unstarted_episodes,
    _entity_context,
    _entity_links,
    _episode_links,
    _node_context,
    _node_links,
    _owner_fts_ids,
    _record_links,
    _window,
    node_context,
    search,
)

from .brief import (  # noqa: E402,F401  (재수출)
    RankOverride,
    _BRIEF_BODY_KEYS,
    _BRIEF_CANDIDATES,
    _BRIEF_CHOOSE_EXCERPTS,
    _BRIEF_FALLTHROUGH,
    _BRIEF_ID_ASCII_RE,
    _BRIEF_ID_RE,
    _BRIEF_NOT_OPEN,
    _BRIEF_OPEN_ID_RE,
    _BRIEF_QUOTES_N,
    _BRIEF_QUOTE_POOL,
    _BRIEF_RESOLVE_N,
    _BRIEF_RULES,
    _BRIEF_SEMANTIC_NONE_DISTANCE,
    _BRIEF_FORCE_ROWS,
    _BRIEF_FORCE_TYPES,
    _BRIEF_TOP_K,
    _BRIEF_TYPE_CONCEPTS,
    _BRIEF_TYPE_DECISION_READS,
    _BriefRule,
    _HANGUL,
    _RANK_FN,
    _SEM_PROMOTE,
    _SEM_PROMOTE_XLANG,
    _STRICT_MARGIN,
    _V3_MU,
    _V3_SD,
    _V3_T,
    _V3_W,
    _append_partial,
    _brief_answer,
    _brief_attach_section,
    _brief_body,
    _brief_by_id,
    _brief_candidate_material,
    _brief_candidate_rows,
    _brief_current_uncertain,
    _brief_decision_holds,
    _brief_decisions_in_force,
    _brief_entity_ids,
    _brief_excerpt_kept,
    _brief_force_rows,
    _brief_force_rule,
    _brief_force_same_rule,
    _brief_force_text,
    _brief_link_order,
    _brief_expose_n,
    _brief_finish_choose,
    _brief_finish_resolved,
    _brief_grounds,
    _brief_hidden_ties,
    _brief_holds,
    _brief_int,
    _brief_known,
    _brief_learned_features,
    _brief_list_rank,
    _brief_material,
    _brief_mirror_text,
    _brief_node_quotes,
    _brief_norm,
    _brief_pick_chunk,
    _brief_query_ids,
    _brief_quote_pool,
    _brief_rank,
    _brief_rank_path,
    _brief_resolve,
    _brief_resolve_by_production,
    _brief_resolve_by_v3,
    _brief_resolve_v3,
    _brief_rule,
    _brief_rule_in_force,
    _brief_scope_material,
    _brief_section,
    _brief_semantic_none,
    _brief_semantic_tie_clear,
    _brief_token_decisive,
    _brief_type_context,
    _brief_v3_features,
    _brief_v3_p,
    _brief_v3_prod_head,
    _brief_xlang_lead,
    brief,
    brief_knobs,
    brief_reads_by_id,
    retrieval_switches,
)

from .nav import (  # noqa: E402,F401  (재수출)
    _DEPTH_CAP,
    _EDGE_CTX_TYPES,
    _LEDGER_MARKS,
    _TREE_KIND_LABEL,
    _TREE_PK,
    _concept_in_mark,
    _domain_depths,
    _ledger_by_concept,
    _ledger_classify,
    docs_in_range,
    edge_context,
    ledger,
    ledger_drilldown,
    nav_tree,
)

from .merge_candidates import (  # noqa: E402,F401  (재수출)
    _MERGE_TOKEN_RE,
    _is_structural_nonduplicate,
    _merge_rejection_rows,
    _norm_title,
    _rejected_set,
    _structural_role,
    list_merge_rejections,
    merge_candidates,
    merge_candidates_detail,
    pair_score,
    reject_merge_pair,
    rejection_pair_key,
    suggest_merge_candidates,
)

from .diagnose import (  # noqa: E402,F401  (재수출)
    ALGO_REL_TABLES,
    COMMUNITY_REPRESENTATIVE_CAP,
    MEMBER_LIMIT_DEFAULT,
    MEMBER_LIMIT_MAX,
    _CLAIM_TEXT_KEYS,
    _LOUVAIN_LABELS,
    _NOT_A_SUBJECT,
    _PATH_TOKEN,
    _SHA,
    _URLISH,
    _algo_graph,
    _ambiguous_algo_ids,
    _clamp_limit,
    _entity_edge_counts,
    _owner_concept_ids,
    _path_covers,
    _path_hint,
    _retired_claim,
    _run_algo,
    _stale_claims,
    _topic_description_mirrors,
    claim_diagnosis,
    communities,
    community_context,
    component_diagnosis,
    _axiom_ends,
    _axiom_match,
    _decision_about_entity_count,
    _axiom_scope,
    axiom_diagnosis,
    domain_root_diagnosis,
    entity_list,
)

from .decide_read import (  # noqa: E402,F401  (재수출)
    DECIDE_PATHS_MAX,
    _CONFLICT_CAP,
    _DECISION_COLS,
    _RECORD_COLS,
    _GATE_MATCH_ORDER,
    _current_decisions,
    _decide_conflicts,
    _flow_conflicts,
    _gate_candidates,
    _gate_related_decisions,
    _gate_subjects,
    _gate_validity,
    _shortest_cycle,
    _strongly_connected,
    decide,
    decide_paths,
    decide_topic_resolve_plan,
    decisions_about_plan,
)

from .ties import (  # noqa: E402,F401  (재수출)
    TIE_SCORE_FORMULA,
    _TIE_DOMAIN_W,
    _TIE_LINK_CAP,
    _TIE_LINK_W,
    _TIE_TAG_MAX,
    _TIE_TITLE_W,
    _tag_weights,
    _title_match,
    bridge_neighbors_plan,
    concept_meta_plan,
    suggest_ties,
)


def decide_plan(topic: str, *, depth: int = 2, owner: str | None = None) -> QueryPlan:
    depth = max(1, min(int(depth), 4))
    params = {"topic": topic, "tkey": pkns.key(owner, topic)}
    from store.embedded_contract import native_traversal
    prefix, hop = native_traversal(None, depth, "trail")
    cypher = (
        "MATCH (n) WHERE n.concept_id = $tkey OR n.bridge_id = $tkey "
        "OR n.title = $topic "
        f"MATCH path = {prefix}(n){hop}(m) "
        "RETURN n, relationships(path) AS rels, m "
        "LIMIT 100"
    )
    return QueryPlan("decide", cypher, params, note="policy/concept relation traversal",
                     display_only=True)


def learner_model_plan(*, owner: str) -> QueryPlan:
    cypher = (
        "MATCH (p:LearnerPattern) WHERE p.owner_id = $owner "
        "RETURN p.code AS code, p.name AS name, p.description AS description, "
        "p.domain AS domain, p.observations AS observations "
        "ORDER BY p.code"
    )
    return QueryPlan("learner_model", cypher, {"owner": owner}, note="personal learning-method model")


def learner_model(*, owner: str, cfg=None, store=None) -> dict:
    return execute(learner_model_plan(owner=owner), cfg, store=store)


def promote_candidates_plan(*, owner: str, min_access: int = 3) -> QueryPlan:
    cypher = (
        "MATCH (e:Episode) WHERE e.owner_id = $owner "
        "AND coalesce(e.pinned, false) = false "
        "AND (coalesce(e.access_count, 0) >= $min_access OR size(coalesce(e.tags, [])) >= 2) "
        "RETURN e.episode_id AS id, e.title AS title, e.domain AS domain, "
        "coalesce(e.access_count, 0) AS access_count, coalesce(e.tags, []) AS tags, "
        "e.last_access AS last_access "
        "ORDER BY access_count DESC LIMIT 20"
    )
    return QueryPlan("promote_candidates", cypher,
                     {"owner": owner, "min_access": int(min_access)},
                     note="pin candidates from measured signals (read-only)")


def promote_candidates(*, owner: str, min_access: int = 3, cfg=None, store=None) -> dict:
    return execute(promote_candidates_plan(owner=owner, min_access=min_access), cfg, store=store)
