# -*- coding: utf-8 -*-
from __future__ import annotations

import base64
import json
import os
from typing import Any, Callable

from store import run_review as _run_review
from store import run_state as _run_state

from .bridge import Bridge
from . import community, community_tools, events, guards

_ALLOWED_PAIRS_HINT = (
    "allowed pairs (concept and decision are interchangeable endpoints, "
    "except relates_to, which never takes a decision): "
    "supersedes = new→old of the same kind (record→record, decision→decision, "
    "concept:doc.*→concept:doc.*), with nonempty evidence; "
    "relates_to = concept→concept; "
    "prerequisite_of|derives_from|inherits_from = concept|decision → concept|decision; "
    "relates_to|derives_from = record→record, two distinct records, with nonempty evidence; "
    "returns_to = distinct role concepts, with nonempty evidence; "
    "record → concept|decision for any of those four; "
    "connects_via = bridge → concept|decision; "
    "about = episode|decision → concept|decision, decision→open-entity; "
    "any-type = open-entity↔open-entity|concept|decision (TYPED)"
)

_OPERATION_ID_HINT = (
    (
    (
    "Retry after a lost response: check vinc_operation_status, then resend identical arguments "
    "with the same operation_id; a repeat returns replayed:true. "
)
)
)
_PREVIEW_APPLY_HINT = (
    (
    "Preview first: dry_run:true writes nothing and returns preview:{...} with a preview_digest. "
    "Apply by repeating the call without dry_run, with that preview_digest; if the target "
    "changed, it is refused with error:preview_conflict. Without preview_digest the apply is "
    "unconditional. A preview that would be incomplete is refused, never truncated. "
    + _OPERATION_ID_HINT
)
)

_AS_OF_GRAPH_PROP = {"type": "string", "description": (
    "Read the graph as it held during a period: YYYY, YYYY-MM or YYYY-MM-DD. Omit for today."),
    "x-reference": (
    (
        "Read the graph as it held during a period: YYYY, YYYY-MM or YYYY-MM-DD. Hides results whose "
        "own validity interval did not overlap it (a node with no interval stays; a seed is never "
        "hidden), counted in `validity_filtered`. Omit for today's view."
    ))}
_TYPE_READ_PROPS = {
    "entity_type": {"type": "string", "description": "Only this kind of node."},
    "rel_type": {"type": "string"},
    "infer": {"type": "boolean", "description": "Add what follows from kinds; rows marked inferred."},
    "include_inferred": {"type": "boolean"},
}

_KNOWN_AT_PROP = {"type": "string", "description": (
    "Only what was recorded by a period: YYYY, YYYY-MM or YYYY-MM-DD. Omit for now."),
    "x-reference": (
    (
        "Read what the graph had recorded by a period (record time, not validity): YYYY, YYYY-MM or "
        "YYYY-MM-DD. Later nodes are hidden and counted in `known_at_filtered`; nodes with no "
        "creation time, including every Episode, are kept. Omit for now."
    ))}
_AS_OF_SEARCH_PROP = {"type": "string", "description": (
    "Read the graph as it held during a period: YYYY, YYYY-MM or YYYY-MM-DD, or 'query' to use the "
    "date written in the question. Omit for today."),
    "x-reference": (
    (
        "Read the graph as it held during a period: YYYY, YYYY-MM or YYYY-MM-DD, or 'query' to use "
        "the one date written in the question (none, or two different dates, gives today's view with "
        "time_scope.applied:false). Hidden claims are counted in `validity_filtered`. Omit for "
        "today's view."
    ))}
_AS_OF_RECALL_PROP = {"type": "string", "description": (
    "Hide episodes dated after this period: YYYY, YYYY-MM or YYYY-MM-DD. Omit for today."),
    "x-reference": (
    (
        "Hide episodes dated after this period (YYYY, YYYY-MM or YYYY-MM-DD), counted in "
        "`validity_filtered`; undated episodes stay. The filter applies to each page read, so a page "
        "can hold fewer than `limit` rows while has_more continues. Omit for today's view."
    ))}
_HISTORICAL_PROP = {"type": "boolean", "default": False, "description": (
    "Include claims that are no longer current."),
    "x-reference": (
    (
        "Include nodes whose claim is no longer current (valid_until in the past). By default they "
        "are hidden and counted in `validity_filtered`."
    ))}
_GRAPH_DETAIL_PROP = {"type": "string", "enum": ["summary", "full"], "default": "summary",
                      "description": (
    "summary (default): the seed node whole and every other node as id, label, kind, domain, "
    "degree and rev, plus valid_from and valid_until when it has them; edges without unset fields. "
    "full: every node's whole body with its layout fields.")}
_DOMAINS_DETAIL_PROP = {"type": "string", "enum": ["summary", "full"], "default": "summary",
                        "description": (
    "summary (default): each row is domain and total. full: adds the per-kind counts "
    "(concepts, decisions, records, episodes).")}
_KINDS_PROP = {"type": "array", "items": {"type": "string",
                                          "enum": ["concept", "record", "decision", "episode", "entity"]},
               "description": "Limit nodes to these kinds before ranking; document rows are not filtered."}
_RAW_PROP = {"type": "boolean", "description": (
    "true: the full result. Default leaves out empty, default and duplicated fields and healthy "
    "diagnostics."),
    "x-reference": (
    (
        "Over MCP the result is trimmed by default and sent as compact JSON. Ranking diagnostics are "
        "left out (`score` on rows and `rrf_score` on node hits stay). A `temporal` block lists only "
        "what is set: valid_from, valid_until, content_time, superseded_by and holds_in_scope when not "
        "null, supersession, supersedes and conflicts when not empty, interval_invalid when true, "
        "claim_status when the claim was assessed (none means unscoped, or unassessed on vinc_node), "
        "updated_at when set, and validity only when the dates do not give it: no validity means "
        "unknown when interval_invalid is true or neither valid_from nor valid_until is set, and "
        "current otherwise, so historical and future stay. interval_known is left out and is true "
        "when valid_from or valid_until is set and interval_invalid is not. created_at and "
        "claim_assessment_scope are left out. Search and brief leave out validity_note only when it "
        "is the fixed sentence about nodes hidden as no longer current; any other validity_note "
        "stays. Search also leaves out page, total_count_capped when false, and "
        "node_window with node_semantic when the node arm completed with nothing stale, missing or "
        "capped. Brief leaves out its flat copies of temporal fields (node.validity stays), "
        "validity_best_dropped, cite_grounds when it equals grounds, null, empty and "
        "false fields of relation items, and links.executed, offset and truncated at their defaults. "
        "vinc_node leaves out sync_seq, owner_id, tenant_id, empty fields and temporal values the "
        "node already holds; props are always whole. Neighbors leave out empty fields, rev, and on a "
        "domain listing the domain each row repeats. A trimmed search or brief result carries "
        "`omitted`, one sentence naming the kinds of key left out and the validity rule; a trimmed "
        "vinc_node result carries a shorter `omitted` (it keeps validity whenever it is known). raw:true (or \"true\") returns the result "
        "unchanged. REST v1 and the CLI always return the full result."
    ))}
_RAW_PROP_TITLES = {**_RAW_PROP, "x-reference": _RAW_PROP["x-reference"] + (
    " A title longer than 120 characters is cut to at most 120 ending in \"…\", at a word boundary "
    "when one is in its second half: neighbors row title, search node_hits title and rows "
    "doc_title; vinc_node never cuts a title and vinc_brief keeps candidate and node titles whole, "
    "so read the node for the whole title. A "
    "neighbors result with a cut title carries a short `omitted`. Search sends a row's doc_title "
    "only on the first row of each doc_id in the response and leaves out a node hit's cite_id "
    "when it equals its id (cite `id` then).")}
_RAW_PROP_BRIEF = {**_RAW_PROP, "x-reference": _RAW_PROP["x-reference"] + (
    " Brief also cuts a document or relation title longer than 120 characters the same way "
    "(quotes source, excerpts doc_title in the result and in candidate_material, links items "
    "title) and then adds \"…=cut title.\" to `omitted`; candidate titles, node.title and every "
    "cite_id stay whole. Quotes leave out widened when false. candidate_material leaves out "
    "one_liner when body_src is doc and it is exactly the text of its first excerpt, and "
    "body_cite when it is that excerpt's doc_title · section.")}

_FRAGMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "review_claims": {"type": "boolean", "default": False,
                          "description": "Opt in to a bounded comparison of explicitly keyed "
                                         "Record and Decision claims against this owner's saved "
                                         "claims. Without it only dates are checked and no "
                                         "candidates are queried. Adds lookup cost; never retires "
                                         "claims."},
        "nodes": {
            "type": "array",
            "description": "Nodes to merge by exact id. Reuse ids found with vinc_search or "
                           "vinc_recall first.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": (
                        "Merge key, type-prefixed (for example concept:margiela).")},
                    "type": {"type": "string",
                             "description": "record|concept|domain|bridge|episode|decision go to "
                                            "dedicated tables; any other type goes to the open "
                                            "Entity carrier; a new type name is active in this "
                                            "space on first use and its creation is recorded."},
                    "title": {"type": "string",
                              "description": "Required for open types (anything without a "
                                             "dedicated table)."},
                    "domain": {"type": "string",
                               "description": "Free-form domain string; not stored on open-type "
                                              "nodes. Slashes build the topic hierarchy: "
                                              "'vinc/design' files the node under 'vinc' and "
                                              "creates the chain (up to depth 8), with no edges to "
                                              "write. Case is not folded ('Design/Tokens' and "
                                              "'design/tokens' are two trees), so reuse a string "
                                              "from vinc_domains exactly."},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "date": {"type": "string",
                             "description": "Episode only: when it happened (YYYY-MM-DD). "
                                            "vinc_recall sorts by this column; a date in props "
                                            "also works through server-side promotion."},
                    "summary": {"type": "string",
                                "description": "Episode only: a one-paragraph summary, returned by "
                                               "vinc_recall."},
                    "one_liner": {"type": "string",
                                  "description": (
                                      "Concept only: the one or two sentences quoted as the "
                                      "concept's description. When the node has no one_liner key "
                                      "at all, the server promotes props.one_liner, or props.note "
                                      "when props.one_liner is missing or empty; a one_liner sent "
                                      "as null blocks that. Promotion overwrites the stored value, "
                                      "so send one_liner too when you resend props that hold a "
                                      "note. vinc_neighbors and vinc_graph return it; other kinds "
                                      "return it empty.")},
                    "content_time": {"type": "string",
                                     "description": (
                                         "Concept and record only: when the described thing "
                                         "happened (the 1905 of a note about relativity), not when "
                                         "you wrote it. Only a YYYY[-MM[-DD]] prefix is stored; "
                                         "anything else is refused with a warning and the stored "
                                         "value kept. Empty string clears it.")},
                    "valid_from": {"type": "string",
                                   "description": (
                                       "When a record's or concept's claim became true, "
                                       "YYYY[-MM[-DD]]. This is a Record and Concept column: a "
                                       "Decision keeps its interval in props.valid_from and "
                                       "props.valid_until instead, a concept:doc mirror follows its "
                                       "document, and other kinds drop this field with a warning. "
                                       "An empty string "
                                       "clears it, and omitting it on a resend keeps the stored "
                                       "value. Set it when the record states the present state of "
                                       "the product, infrastructure or a process, because default "
                                       "reads return current claims only. Empty is allowed and "
                                       "reads as current, but a record with no start cannot later "
                                       "be retired cleanly.")},
                    "valid_until": {"type": "string",
                                    "description": (
                                        "When a record's or concept's claim stopped being true (half-open), YYYY[-MM[-DD]]. "
                                        "Setting it retires the node without deleting it: resend just {id, type, valid_until}. "
                                        "An empty string clears it. Once the date has passed, vinc_search and vinc_brief leave the "
                                        "claim out by default (counted in `validity_filtered`; historical:true or as_of brings it back); "
                                        "an empty valid_from never hides anything. "
                                        "A Decision retires through props.valid_until, a document through vinc_doc_put's valid_until. "
                                        "When a claim is superseded, set this on the old node to the new one's start date and keep it.")},
                    "props": {"type": "object", "description": (
                        "Free-form properties for dedicated types (not stored on open-type nodes). "
                        "Sending props replaces the whole stored object. Three keys are reserved "
                        "on a record that states something about code: `subject_path` (repo and "
                        "file as repo:path, for example vinc:api/sync.py, since a bare path cannot "
                        "be compared across repositories; normalized on write), `measured_at` "
                        "(YYYY[-MM[-DD]], when you looked) and `measured_ref` (the branch or "
                        "commit you looked at). They let two claims about the same file be "
                        "compared. A decision may carry `subject_path` too (one repo:path or a "
                        "list) to say which code it governs; vinc_decide_paths reads it.")},
                },
                "required": ["id", "type"],
            },
        },
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                    "type": {"type": "string",
                             "description": "Edge type. The allowed endpoint pairs, including "
                                            "decision endpoints, are listed in the tool "
                                            "description; an unsupported pair is skipped with a "
                                            "warning and partial:true, not an error."},
                    "role": {"type": "string",
                             "description": "Optional CONNECTS role (connects_via only). It is "
                                            "part of the merge key, so different roles create "
                                            "parallel edges."},
                    "evidence": {"type": "string",
                                 "description": "Optional source sentence backing this relation, "
                                                "kept on concept and decision relations, about, "
                                                "and record edges (on ATTACHES_TO). supersedes and "
                                                "returns_to require it."},
                    "confidence": {"type": "number",
                                   "description": (
                                       "Optional relation confidence from 0.0 to 1.0.")},
                },
                "required": ["from", "to", "type"],
            },
        },
        "owner": {"type": "string",
                  "description": "Owner to stamp. The hosted server ignores it (your key fixes the "
                                 "owner); locally it defaults to this computer's owner."},
    },
    "required": ["nodes"],
}


_OWNER_PROP = {"owner": {
    "type": "string",
    "description": "Owner scope. The hosted server ignores it (your key fixes the owner); locally "
                   "it defaults to this computer's owner."}}


_DELETE_EDGE_TYPES = ("relates_to", "prerequisite_of", "derives_from", "inherits_from",
                      "returns_to", "about", "supersedes",
                      "RELATED_TO", "PREREQUISITE_OF", "DERIVES_FROM", "INHERITS_FROM",
                      "RETURNS_TO", "ABOUT", "SUPERSEDES", "ATTACHES_TO", "TYPED")


from .tool_handlers import (  # noqa: E402,F401
    _CITE_ORIGIN, _cite_origin, _cite_url, DECIDE_PATHS_MAX, _DEGRADED_ANSWER_NOTE, _fetch_doc_or_fail,
    GRAPH_NODE_BUDGET, _kinds_param, _mutation_options, _NODE_PREFIXES, NotFound, _owner, owner_scope,
    SEEN_ID_MAX, SEEN_MAX, SEEN_TOOLS,
    _t_brief, _t_conventions, _t_decide, _t_decide_paths, _t_delete, _t_delete_edge,
    _t_diagnose, _t_type_reason_start, _t_doc_delete, _t_doc_extract, _t_doc_extract_apply, _t_doc_extract_preview, _t_doc_get, _t_doc_list, _t_doc_put, _t_domains, _t_edges,
    _t_eval_cards, _t_events, _t_graph, _t_host_fetch, _t_host_search, _t_ingest, _t_ingest_rows, _t_merge,
    _t_merge_candidates, _t_merge_reject, _t_merge_rejections, _t_neighbors, _t_node, _t_operation_status,
    _t_path, _t_policy, _t_procedure, _t_recall, _t_role, _t_role_check, _t_role_export, _t_run_start, _t_run_submit, _t_runs,
    _t_search, _t_suggest, _t_tokens_export, _t_tokens_import, _t_topic_nodes, _t_whoami, _time_params, _UNVERIFIED_ANSWER_NOTE, _with_search_note)


_SEEN_PROP = {"type": "array", "items": {"type": "string"}, "maxItems": SEEN_MAX, "description": (
    "Ids already in your context. A listed id comes back as one reference line, not its body."),
    "x-reference": (
    (
        "Ids you already read in this conversation. When the requested id is in this list, the answer "
        "carries seen:true and `reference`, one line `<id> | <title> | <revision>`, instead of the stored "
        "body. The revision is `rev <n>` for a node and `content_hash <hash>` for a document. Without "
        "`seen`, or with other ids in it, the answer is the same as before. The hub keeps no record of "
        "what you read: the model builds the list from its own earlier reads and sends it on each call. "
        "An id matches only when it is the same string, character for character: no trimming, no case "
        "folding, and a comma or a space is part of the id. A document read by chunk address "
        "(`guide#00002`) is the whole document `guide`, so either id in `seen` covers it; listing the "
        "chunk address does not cover a read of `guide`. Ids match in any space, so keep one list per "
        "space; the answer's `space` names where the line was read. If the revision in the line differs "
        "from the one you read, read again without `seen`. A document that failed its integrity check, "
        "an unknown id and an error always come back whole. Up to %d ids, each a string that is not "
        "blank. REST v1 takes one `seen` query parameter per id (`?seen=a&seen=b`); a comma in the "
        "value is part of the id and is never a separator." % SEEN_MAX
    ))}

DOCS_BASE = "https://vincs.io/docs/mcp/tools/"
SUMMARY_MAX = 300
DOC_EXTRACT_PREVIEW_MAX_CANDIDATES = 200
LEGACY_TOOLS = ("vinc_doc_extract",)

_PREVIEW_FIRST = "Requires preview_digest from a dry_run:true call."



def served_description(name: str) -> str:
    return _SUMMARY[name] + "\n\nDocs: " + DOCS_BASE + "#" + name


TOOLS: list[dict] = [
    *community_tools.TOOLS,
    {
        "name": "vinc_search",
        "summary": (
            "Search this graph's documents and nodes by keywords and meaning. Use it for 'anything about "
            "X' and to find existing ids before vinc_ingest. Rows carry excerpts; read a whole document "
            "with vinc_doc_get."),
        "annotations": {"title": "Search knowledge", "readOnlyHint": True},
        "reference": (
                (
                "Hybrid keyword and vector search over this graph's documents and nodes; use it before "
                "vinc_ingest to find ids to reuse. Returns `rows` (chunk excerpts with doc_id and cite_id) "
                "and, on the first page only, `node_hits`. Read whole documents with vinc_doc_get and cite "
                "`cite_id` (a node hit without one: cite its `id`). Page with `cursor` set to "
                "`next_cursor` while `has_more` (rows only). "
                "`node_window` and `node_semantic` appear when the node arm was not complete. `vector_note` means the meaning "
                "arm did not fully run: right after a document write the index rebuilds (`arms` is \"fts\", the "
                "call never waits, and this is benign); otherwise (a timeout, a missing index) the rows came "
                "from text matching alone, so tell the user. A backend failure returns `error`. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "known_at": _KNOWN_AT_PROP,
            "mode": {"type": "string", "enum": ["general", "current", "historical"],
                     "description": "Optional temporal mode. Omit or 'general' for the usual "
                                    "filters and ranking: expired documents (valid_until in the "
                                    "past) are hidden, while superseded documents without a past "
                                    "valid_until remain visible with their supersession metadata. "
                                    "'current' hides future, expired, and evidenced superseded "
                                    "claims and documents, keeps unknown dates, and reports "
                                    "comparable claim conflicts and evidenced supersession; it "
                                    "cannot be combined with historical:true or as_of. "
                                    "'historical' includes past claims, and as_of still selects "
                                    "overlapping intervals. Dates are metadata and never embedded. "
                                    "known_at is a creation cutoff, not a restore of earlier revisions."},
            "query": {"type": "string",
                      "description": "Keywords or a question. Matching is best in the documents' "
                                     "language; a question in another language finds less. Text in "
                                     "double quotes, identifiers, file paths and keys such as "
                                     "PROJ-123 or #42 are matched exactly as written."},
            "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            "cursor": {"type": "string",
                       "description": "Opaque next_cursor from a previous page."},
            "detail": {"type": "string", "enum": ["summary", "full"],
                       "default": "summary"},
            "historical": _HISTORICAL_PROP,
            "as_of": _AS_OF_SEARCH_PROP, "raw": _RAW_PROP_TITLES, "kinds": _KINDS_PROP,
            "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }, "required": ["query"]},
        "run": _t_search,
    },
    {
        "name": "vinc_role",
        "summary": (
            "Advanced: for teams running agent roles. "
            "Read one Agent role contract by slug (agent-<name>), bare name, title or concept id, or omit "
            "role to list the roster. Pass "
            "expected_hash to get the contract only if the role has not changed since you pinned it. It "
            "does not run the role."),
        "annotations": {"title": "Read a role contract or roster", "readOnlyHint": True},
        "reference": (
                (
                "Read one role contract, or omit `role` to list the roster with each role's tier and procedure "
                "titles (page with next_offset). A role id is concept:agent-<name>; `role` takes that id, the "
                "slug agent-<name>, the bare name or the title. A contract returns id, props, works_with, a rendered contract, rev and hash. "
                "Pass the hash as expected_hash (or the rev as expected_rev) to pin it: a changed role "
                "returns role_changed and no contract. compact=true drops evidence sentences and keeps the "
                "same hash. A contract of 10000 bytes or more returns role_contract_too_large. A name that "
                "resolves to no role returns found:false with up to 3 candidates. An exact concept:agent- id or agent- "
                "slug matches only that role; a bare name, a title or an id without agent- resolves to the one role it "
                "names and comes back with resolved_from. Inactive roles are left out. rules=true returns the rule lines "
                "and how each is blocked per host instead of the contract. "
                "Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "role": {"type": "string", "description": ("The slug is agent-<name>: pass it (agent-maker), the "
                                                        "bare name (maker), the title (Maker) or the concept:agent- "
                                                        "id. Omit role to list the roster.")},
            "expected_hash": {"type": "string", "pattern": "^[0-9a-f]{64}$",
                              "description": "Optional pin: the hash from an earlier read. A "
                                             "changed role returns role_changed and no contract."},
            "expected_rev": {"type": "integer", "minimum": 0, "maximum": 9007199254740991,
                             "description": "Optional pin on the role node's rev. A different "
                                            "rev returns role_changed and no contract."},
            "compact": {"type": "boolean",
                        "description": "Leave relation evidence sentences out, for a role over "
                                       "the read limit. Permissions are never cut."},
            "rules": {"type": "boolean",
                      "description": "Return the role's rule lines instead of the contract: each line folded "
                                     "from the stored fields, with how it is blocked per host (tool_closed, "
                                     "text_only, text_only_unverified) and whether the output gate checks it. "
                                     "Without role, the rule catalog."},
            "host": {"type": "string", "description": "With rules, one host adapter id; default every adapter."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000,
                      "description": "Optional roster page size. Follow next_offset, even after an "
                                     "empty page."},
            "offset": {"type": "integer", "minimum": 0, "maximum": 2147483647,
                       "description": "Roster candidate offset, from next_offset; default 0."},
            "owner": {"type": "string"}}, "required": []},
        "run": _t_role,
    },
    {
        "name": "vinc_role_export",
        "summary": (
            "Advanced: for teams running agent roles. "
            "Export one of your Agent roles as a file a host installs: a SKILL.md, a Claude Code agent, "
            "GPT instructions, an AGENTS.md section or router, a .vincpack, or the MCP settings for each host. It "
            "does not run the role."),
        "annotations": {"title": "Export a role for a host", "readOnlyHint": True},
        "reference": (
                (
                "Export one role as a file for an agent host: skill (SKILL.md, default), claude, gpt, "
                "agents-md, agents-md-router (a <2KB 3-tier AGENTS.md router), vincpack (base64), mcp (server settings, no key), codex (a .codex/agents TOML file), "
                "cursor (a .cursor/agents Markdown file), antigravity (an .agents/skills SKILL.md file) or grokbot. "
                "Every format but mcp carries "
                "the role's rev and hash for pinning; capability denials go into host fields where they exist "
                "and are advisory elsewhere. Returns kind role_export, filename, mime, encoding, content, "
                "content_hash, rev and hash; found:false with up to 3 candidates for a name that resolves to no role. "
                "Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "role": {"type": "string", "description": ("The slug is agent-<name>: pass it (agent-maker), the "
                                                        "bare name (maker), the title (Maker) or the concept:agent- "
                                                        "id. A miss returns up to 3 candidates; vinc_role with no "
                                                        "role lists the roster.")},
            "format": {"type": "string", "enum": ["skill", "claude", "gpt", "agents-md", "vincpack", "mcp", "codex", "cursor", "antigravity", "grokbot", "agents-md-router"],
                       "description": "The file to make; default skill."},
            "vinc_servers": {"type": "string", "maxLength": 2112,
                             "description": ("Comma-separated names the host gave the Vinc MCP server, "
                                             "case kept; the role's Vinc tool limits are written under "
                                             "each. Default vinc,claude_ai_Vinc (a local server added as "
                                             "vinc and the Claude.ai connector).")},
            "owner": {"type": "string"}}, "required": ["role"]},
        "run": _t_role_export,
    },
    {
        "name": "vinc_procedure",
        "summary": (
            "Read one procedure of the space by slug or concept id, with the policies and decisions about "
            "it, or omit procedure to list the procedures. It does not run the procedure."),
        "annotations": {"title": "Read a procedure or list them", "readOnlyHint": True},
        "reference": (
                (
                "Read one procedure (a concept:procedure- node: how one kind of work is done) by slug or "
                "exact id, or omit `procedure` to list the space's procedures (page with limit and "
                "next_offset). A procedure returns kind procedure, id, title, domain, one_liner, props, the "
                "policies about it with their rule, the other decisions about it, rev and hash. Rows in the "
                "list carry id, title, domain and one_liner. Unknown ids return found:false. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "procedure": {"type": "string", "maxLength": 200,
                          "description": "Procedure slug (build-a-package) or exact concept:procedure- id; omit to list."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000,
                      "description": "Optional list page size. Follow next_offset."},
            "offset": {"type": "integer", "minimum": 0, "maximum": 2147483647,
                       "description": "List offset, from next_offset; default 0."},
            "owner": {"type": "string"}}, "required": []},
        "run": _t_procedure,
    },
    {
        "name": "vinc_policy",
        "summary": (
            "Read one policy of the space by slug or decision id, with the procedures and agents it "
            "governs, or omit policy to list the policies. It does not apply the policy."),
        "annotations": {"title": "Read a policy or list them", "readOnlyHint": True},
        "reference": (
                (
                "Read one policy (a decision:policy- Decision the owner made, with `about` edges to what it "
                "governs) by slug or exact id, or omit `policy` to list the space's policies (page with "
                "limit and next_offset). A policy returns kind policy, id, title, domain, props (statement "
                "and the machine readable rule), governs (the ids it is about), rev and hash. Rows in the "
                "list carry id, title, domain and statement. Unknown ids return found:false. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "policy": {"type": "string", "maxLength": 200,
                       "description": "Policy slug (route-work-by-size-and-risk) or exact decision:policy- id; omit to list."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000,
                      "description": "Optional list page size. Follow next_offset."},
            "offset": {"type": "integer", "minimum": 0, "maximum": 2147483647,
                       "description": "List offset, from next_offset; default 0."},
            "owner": {"type": "string"}}, "required": []},
        "run": _t_policy,
    },
    {
        "name": "vinc_role_check",
        "summary": (
            "Advanced: for teams running agent roles. "
            "Check a finished output against a role's gates before you deliver it: pass, block, or "
            "interrupt (a person decides). Deterministic, no model. A claim that something already ran "
            "always blocks."),
        "annotations": {"title": "Check an output against a role", "readOnlyHint": True},
        "reference": (
                (
                "Check one final output against a role's structured checks before you show it or hand it off; "
                "deterministic, no model. Returns verdict (pass, block or interrupt), failed_checks, "
                "person_only_actions and evidence_sentences. block: do not deliver. interrupt: show it to the "
                "person and wait for their decision on the person_only_actions. A claim that something ran is "
                "blocked, because the tool cannot see evidence. pass grants no permission. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "role": {"type": "string", "description": ("The slug is agent-<name>: pass it (agent-maker), the bare "
                                                        "name (maker), the title (Maker) or the concept:agent- id. "
                                                        "A resolved name comes back as resolved_from.")},
            "output": {"type": "string", "maxLength": 131072,
                       "description": "The complete final output to check, at most 131072 characters."},
            "person_only_requests": {"type": "array", "description": "Optional structured requests the output makes for a person's decision; each action must be one of the role's person_only action ids.",
                                     "items": {"type": "object", "properties": {
                                         "action": {"type": "string"}, "reason": {"type": "string"}},
                                         "required": ["action", "reason"]}},
            "self_authored": {"type": "boolean", "description": "True when the output is a diff the role wrote; removed lines are then not read as proposals."},
            "owner": {"type": "string"}}, "required": ["role", "output"]},
        "run": _t_role_check,
    },
    {
        "name": "vinc_node",
        "summary": (
            "Read one node by exact id with all its stored fields, without neighbours. Use vinc_neighbors "
            "to walk relations and vinc_brief for answer material."),
        "annotations": {"title": "Read one stored node", "readOnlyHint": True},
        "reference": (
                (
                "Read one node by exact id with all its stored fields and no neighbours. Returns "
                "{kind:'node', executed, found, node}. Retired claims are included, so check "
                "valid_from/valid_until. found:false means no such id here; executed:false means the store "
                "could not be read. Use vinc_brief for answer material and vinc_neighbors for relations. "
                "Over MCP, empty fields and the temporal values already in the node are left out "
                "(interval_known is true when valid_from or valid_until is set and interval_invalid is "
                "not); raw:true returns the stored shape. With `seen`, an id you already read comes back as "
                "one reference line (id, title, rev) instead of the node. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "node_id": {"type": "string", "description": "Exact stored node id, including its type prefix."},
            "seen": _SEEN_PROP, "raw": _RAW_PROP, **_OWNER_PROP,
        }, "required": ["node_id"]},
        "run": _t_node,
    },
    {
        "name": "vinc_brief",
        "summary": (
            "Returns answer material for one question: the best matching node, its relations and passages. "
            "'choose' means candidates tied and lists them. `quotes` sentences are verbatim; a claim says no "
            "more than its quote. How-do-we answers live in vinc_procedure and vinc_policy."),
        "annotations": {"title": "Brief on a question", "readOnlyHint": True},
        "reference": (
                (
                "Turn one question into answer material in one deterministic call, instead of chaining "
                "vinc_search, vinc_graph and vinc_doc_get. A node id in the question is used directly. "
                "Returns {kind, executed, query, status, node, one_liner, excerpts, links, candidates, "
                "grounds}. status 'resolved' fills the material; 'choose' means candidates tied and lists "
                "them; a choose also carries `candidate_material` {candidate, one_liner, excerpts} "
                "for the first candidate, which is not a confirmed answer; "
                "'none' means no match, unless `unreadable` or `search_error` is present. "
                "`partial:true` means excerpts or relations are missing. Text is quoted verbatim, never "
                "generated; cite `cite_id`. A node reached by id may be historical: check node.validity "
                "before quoting it as current. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "known_at": _KNOWN_AT_PROP,
            "query": {"type": "string",
                      "description": "The question, in natural language. Matching is best in the "
                                     "documents' language; a question in another language finds less."},
            "mode": {"type": "string", "enum": ["general", "current", "historical"],
                     "description": "Temporal mode, with the same conflicts and filters as "
                                    "vinc_search (default/general keeps superseded documents "
                                    "without a past valid_until; 'current' hides evidenced "
                                    "superseded claims and documents, and abstains when current "
                                    "claim evidence conflicts or is unknown)."},
            "max_excerpts": {"type": "integer", "default": 3, "minimum": 1, "maximum": 12,
                             "description": "How many canonical document excerpts to "
                                            "attach to a resolved node."},
            "historical": _HISTORICAL_PROP,
            "as_of": _AS_OF_SEARCH_PROP, "raw": _RAW_PROP_BRIEF, "kinds": _KINDS_PROP,
            "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }, "required": ["query"]},
        "run": _t_brief,
    },
    {
        "name": "vinc_recall",
        "summary": (
            "Read the episode timeline (what happened), newest first. Use it to resume context or to check "
            "whether an event is already recorded. For 'anything about X' use vinc_search."),
        "annotations": {"title": "Recall episodes", "readOnlyHint": True},
        "reference": (
                (
                "Read the episode timeline, newest first. Returns {kind, executed, rows:[{id, title, date, "
                "owner, domain, tenant, workspace, summary, pinned, tags, access_count, last_access}], "
                "has_more, next_cursor}. Page with `cursor` set to `next_cursor` and the same arguments; a "
                "stale cursor is an error. `domain` includes its subtree. tenant, workspace, access_count and "
                "last_access are never set by vinc_ingest. Episodes only; use vinc_search for relevance "
                "search. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "as_of": _AS_OF_RECALL_PROP, "known_at": _KNOWN_AT_PROP,
            "owner": {"type": "string"},
            "domain": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
            "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 200},
            "cursor": {"type": "string",
                       "description": "Opaque next_cursor from a previous page of the same query."},
            "debug": {"type": "boolean", "default": False,
                      "description": "Include the internal query plan (Cypher and parameters) in "
                                     "the response. Off by default: it is large and exposes "
                                     "internals, so use it only to diagnose."},
        }}, "run": _t_recall,
    },
    {
        "name": "vinc_graph",
        "summary": (
            "Pull the subgraph within depth hops (default 2) of one node id, with the edges among them. "
            "Heavy: for a node's immediate links use vinc_neighbors."),
        "annotations": {"title": "Explore the graph", "readOnlyHint": True},
        "reference": (
                (
                "Pull the subgraph within `depth` hops (default 2, max 4) of one exact node id or View `url`. "
                "Returns {kind, executed, seed, depth, found, basis, nodes, edges}. By default the result "
                "carries detail:'summary': the seed node comes whole and every other node as id, label, "
                "kind, domain, degree and rev, plus valid_from and valid_until when the node has them "
                "(a Decision's come from its props; no key means no date, so the claim is open). "
                "detail:'full' returns every node's whole body. It is heavy; walk one hop "
                "at a time with vinc_neighbors. A node budget can lower the depth (`depth_note`), and a large "
                "result is shrunk, not refused (`shrunk`). When the seed has no graph neighbours but has a "
                "topic, `topic_members` {topic, rows, total, truncated, note} lists that topic's "
                "members as vinc_topic_nodes would (same ids, bounded by the node budget); they are "
                "not graph nodes and no edge joins them. A node's `rev` works as expected_rev for "
                "vinc_ingest. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "as_of": _AS_OF_GRAPH_PROP, "known_at": _KNOWN_AT_PROP,
            "seed_id": {"type": "string",
                        "description": "Exact node id. Give this or `url`."},
            "url": {"type": "string",
                    "description": "A View address copied from the app, whole or just the "
                                   "#view/... fragment: a node (#view/trace/<id>), a node read "
                                   "with a document (#view/read/<node>[/<doc>]), a topic lens "
                                   "(#view/<a,b>), an id set (#view/ids/<a,b,c>) or a document "
                                   "(#view/doc/<id>). A topic scope may come first: "
                                   "#view/<topic>/trace/<id>, #view/<topic>/doc/<id> and "
                                   "#view/<topic>/read/<node>/<doc> name the same targets, and the "
                                   "node is the seed. An optional /d<n> depth is allowed; a trailing "
                                   "/as/<viewpoint> is ignored. seed_id wins over the url's seed, "
                                   "and an explicit depth over its /d<n>. The address names the "
                                   "space it was copied in (?space=personal or a team id), and the "
                                   "call goes there, so leave `space` out; an explicit `space` "
                                   "wins. A local-only connection refuses an address copied from "
                                   "the account graph."},
            "depth": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
            "detail": _GRAPH_DETAIL_PROP,
            "review_mirror": {"type": "boolean", "default": False,
                              "description": "Only for a single concept:doc.<doc_id> seed: add a "
                                             "bounded, read-only mirror_review provenance block. "
                                             "No source text, repairs or inferred census. A "
                                             "missing or unreadable seed gets the ordinary "
                                             "not-found answer."},
            "select": {"type": "string", "enum": ["layers", "prize"], "default": "layers",
                       "description": "How to fill the node budget when the depth reaches more "
                                      "concepts than it allows; both modes keep the seed plus that "
                                      "many concepts, with what is attached to them on top. "
                                      "'layers' (default) lowers the depth until every concept "
                                      "within it fits, so 'every node within N hops' stays true. "
                                      "'prize' keeps the requested depth and keeps the connected "
                                      "set of concepts (linked to the seed through other concepts) "
                                      "with the most ppr, so a far but central concept can beat a "
                                      "near but peripheral one; concepts reached only through "
                                      "records, episodes, bridges, decisions or topics are left "
                                      "out. `selection` reports how many were ranked and kept. "
                                      "'prize' falls back to 'layers', and says so, for a decision "
                                      "seed, above 600 reachable concepts, or when the ranked "
                                      "concepts already fit. With 'prize' every node also carries "
                                      "`ppr_recent` (ppr mixed with a 90-day recency half-life "
                                      "from the newest node in the result)."},
            "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }}, "run": _t_graph,
    },
    {
        "name": "vinc_decide",
        "summary": (
            "Gather the evidence for a decision on one topic (an exact concept, decision or record id or "
            "title): related nodes, "
            "edges and the conflicts between them. It never picks a side. Use it before recording a "
            "decision."),
        "annotations": {"title": "Decision support", "readOnlyHint": True},
        "reference": (
                (
                "Gather the nodes, edges and conflicts around a topic before a decision. Returns {kind, "
                "executed, topic, depth, found, nodes, edges, conflicts, cross_domain}. A conflict is "
                "opposite_direction (flow both ways between two nodes; derives_from and inherits_from "
                "read reversed), cycle (three or more nodes in a loop, with nodes and members), "
                "duplicate_decision_title or decisions_on_same_subject, in that order; decisions whose "
                "props.valid_until has passed are left out and counted in retired_decisions_excluded. "
                "Domain crossings go to cross_domain. It never picks a side. `topic` must be an exact id or full title; a miss "
                "returns found:false with candidates, so use vinc_search first. A record topic walks "
                "only the records it relates to or derives from (and supersedes), plus what they attach "
                "to. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "topic": {"type": "string"},
            "depth": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
            "owner": {"type": "string"},
        }, "required": ["topic"]}, "run": _t_decide,
    },
    {
        "name": "vinc_domains",
        "summary": (
            "List the topics (domains) in this graph with node counts (detail:'full' adds counts per "
            "kind). Reuse an existing domain string when you write; case matters."),
        "annotations": {"title": "List domains", "readOnlyHint": True},
        "reference": (
                (
                "List this graph's domains with node counts. Returns {kind, executed, rows}, largest "
                "first. By default the result carries detail:'summary' and each row is domain and total; "
                "detail:'full' adds the per-kind counts. Nodes "
                "with no domain share a '(none)' row. Domains are flat, case-sensitive strings, "
                "so reuse an existing one before writing; walk the hierarchy with "
                "vinc_neighbors('domain:<name>'). Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "detail": _DOMAINS_DETAIL_PROP,
            "owner": {"type": "string"},
            "debug": {"type": "boolean", "default": False,
                      "description": "Include the internal query plan (Cypher and parameters) in "
                                     "the response. Off by default."},
        }}, "run": _t_domains,
    },
    {
        "name": "vinc_topic_nodes",
        "summary": (
            "List the nodes under a topic path (with ids, kinds, titles and domains), optionally "
            "filtered by kind, optionally with each node's props. Use vinc_domains first to see "
            "topic names and counts; `unfiled:true` lists the nodes with no topic."),
        "annotations": {"title": "List nodes in a topic", "readOnlyHint": True},
        "reference": (
            "List nodes filed under a topic path in this graph. By default includes the topic and "
            "its subtopics (`exact:true` limits to the exact topic path). Optionally filter by "
            "`kind` (concept, episode, record, decision, entity). Returns {kind, executed, topic, "
            "exact, rows:[{id, kind, title, domain}], total, offset, truncated, next_offset}. "
            "Set `unfiled:true` and omit `topic` to list the nodes that have no topic, the ones "
            "vinc_domains counts in its '(none)' row; the result then carries `unfiled:true` and an "
            "empty `topic`. '(none)' itself is not a topic path. "
            "Set `props:true` to add `props`, `one_liner`, `valid_from` and `valid_until` to every "
            "row of the page, so one paged read returns the stored values without a vinc_node call "
            "per node; props are read for the returned page only, and `one_liner` and the dates are "
            "empty for kinds that do not carry them. "
            "Excludes topic description mirrors consistently with vinc_domains. Page with `offset` "
            "set to `next_offset` while `truncated` is true. Use vinc_domains for topic counts "
            "across the graph and vinc_neighbors for relations. Read-only."
        ),
        "inputSchema": {"type": "object", "properties": {
            "topic": {"type": "string",
                      "description": ("Topic path to list (for example 'vinc/design'). Required "
                                      "unless unfiled is true.")},
            "unfiled": {"type": "boolean", "default": False,
                        "description": ("List the nodes with no topic (the '(none)' row of "
                                        "vinc_domains) instead of a topic path. Omit topic.")},
            "kind": {"type": "string",
                     "enum": ["concept", "episode", "record", "decision", "entity"],
                     "description": "Optional node kind filter."},
            "exact": {"type": "boolean", "default": False,
                      "description": "Only nodes directly on this topic; by default includes subtopics."},
            "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000,
                      "description": "Page size, 1 to 1000. Follow next_offset while truncated."},
            "offset": {"type": "integer", "default": 0, "minimum": 0, "maximum": 2147483647,
                       "description": "List offset, from next_offset; default 0."},
            "props": {"type": "boolean", "default": False,
                      "description": "Add props, one_liner, valid_from and valid_until to each row "
                                     "of the page. Off by default."},
            "owner": {"type": "string"},
        }}, "run": _t_topic_nodes,
    },
    {
        "name": "vinc_tokens_export",
        "summary": (
            "Rebuild the DTCG design token files of a topic from its nodes: the resolver and each token "
            "file as {name, text}, to write to a folder or compare with the files in your repository."),
        "annotations": {"title": "Export design tokens as DTCG files", "readOnlyHint": True},
        "reference": (
            "Rebuild the W3C Design Tokens files that a topic holds, one JSON text per file. Vinc supports a subset "
            "of DTCG 2025.10: Format values with curly-brace aliases, and Resolver sets, modifiers with contexts, "
            "default and resolutionOrder; features outside that subset are refused when the files are imported. The topic holds one token set: a root concept that "
            "keeps the resolver, each file's structure and its source sha256, and one concept per token path "
            "(props.dtcg) with its value for every context. Returns {kind, executed, topic, set, "
            "files:[{name, text}], sources:[{name, sha256}], tokens, missing, stale, warnings}; the resolver "
            "file comes first and the texts are 2-space JSON whose parsed values and key order equal the files "
            "that were imported. The graph is a read-only mirror: the token files in your repository stay the "
            "source of truth, and `vinc topic export --dtcg --topic T --check DIR` compares a folder with "
            "this answer and exits 1 naming each token that drifted. `missing` lists a token a file still "
            "lists but the topic no longer holds; `stale` lists token concepts no file lists. Errors: "
            "no_token_set when the topic holds no set, ambiguous_token_set when it holds more than one, "
            "inconsistent_token_set when stored token data is malformed, too_many_tokens above 20000 nodes. "
            "Read-only."
        ),
        "inputSchema": {"type": "object", "properties": {
            "topic": {"type": "string",
                      "description": "Topic path that holds the token set (for example 'sprout/design/tokens'); "
                                     "subtopics are not read."},
            "owner": {"type": "string"},
        }, "required": ["topic"]}, "run": _t_tokens_export,
    },
    {
        "name": "vinc_suggest_ties",
        "summary": (
            "Suggest concepts a node should probably link to, from a matching title, shared tags, domain "
            "and neighbours (no model). It never writes: create a tie the person approves with vinc_ingest."),
        "annotations": {"title": "Suggest links", "readOnlyHint": True},
        "reference": (
                (
                "Suggest concepts this node should probably link to, from a matching title, shared tags, "
                "domain and neighbours, never by a model. Returns {kind, executed, node, suggestions, total, "
                "truncated, formula}, best first: a title match comes first and carries `title_match`; each "
                "suggestion's `signals` explain its score. A merge pair rejected with vinc_merge_reject gets "
                "no title score. It never writes: the person "
                "decides and vinc_ingest creates the edge. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "node": {"type": "string"},
            "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 50},
            "owner": {"type": "string"},
        }, "required": ["node"]}, "run": _t_suggest,
    },
    {
        "name": "vinc_neighbors",
        "summary": (
            "List one node's direct relations (one hop) in both directions: the cheap way to walk the "
            "graph step by step. A domain:<name> address lists that topic's children and nodes."),
        "annotations": {"title": "Observe a node's neighbors", "readOnlyHint": True},
        "reference": (
                (
                "Observe one node's direct relations, the cheap way to walk the graph one hop at a time. "
                "Returns {neighbors, by_rel, count}. Relations are visible from BOTH ends: concepts and "
                "decisions show their attached records, episodes and bridges, and those show what they attach "
                "to; a record also shows the records it relates to, derives from or supersedes, so count:0 "
                "means no relations. domain:<name> returns child topics and the nodes filed "
                "under it. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "as_of": _AS_OF_GRAPH_PROP, "known_at": _KNOWN_AT_PROP,
            "node": {"type": "string", "description": "Exact node id to observe (e.g. "
                                                      "concept:duality, record:pricing-note), "
                                                      "or a topic address (e.g. domain:vinc)."},
            "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 500,
                      "description": "Max neighbors returned. If cut, `neighbors_truncated` is true."},
            "raw": _RAW_PROP_TITLES, "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }, "required": ["node"]}, "run": _t_neighbors,
    },
    {
        "name": "vinc_edges",
        "summary": (
            "List directed edges for one node, up to 100 nodes, or all TYPED "
            "edges of one rel_type across the space."),
        "annotations": {"title": "Read directed incident edges", "readOnlyHint": True},
        "reference": (
                (
                "Read the stored directed edges of one node (`node`), up to 100 (`nodes`), or all TYPED "
                "edges of one `rel_type` across the space (omit `node` and `nodes`, page with `offset` "
                "and `next_offset`), without node payloads. Returns edges with from, to, type, evidence, "
                "confidence and derived, plus `count` and `edges_truncated`. `subtype` holds the authored "
                "type on TYPED and ATTACHES_TO edges. Structural edges are included for node reads. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "node": {"type": "string", "description": "Exact node id or domain:<name>."},
            "nodes": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 100},
            "type": {"type": "string"},
            "dir": {"type": "string", "enum": ["out", "in", "both"], "default": "both"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 500},
            "offset": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 0,
                       "description": "Page offset; follow next_offset."},
            "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }}, "run": _t_edges,
    },
    {
        "name": "vinc_path",
        "summary": (
            "Find the shortest relation paths between two concepts, decisions or open entities "
            "(concept relations and TYPED edges), or between two records (record relations). "
            "Episodes, bridges and domains are refused. "
            "weight='confidence' prefers the best-supported chain."),
        "annotations": {"title": "Shortest path between nodes", "readOnlyHint": True},
        "reference": (
                (
                "Find the shortest relation paths between two concept, decision or open entity ids "
                "across concept relations and TYPED edges, or between two record ids across "
                "relates_to, derives_from and supersedes (a record's attachments are not path edges); "
                "episodes, bridges and domains are refused. Returns {found, length, weight, paths:[{ids, titles, length, cost}], count}. "
                "weight 'hops' (default) returns all shortest paths; 'confidence' returns the "
                "best-supported chain (cost = 1 - confidence), which may be longer. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "as_of": _AS_OF_GRAPH_PROP, "known_at": _KNOWN_AT_PROP,
            "a": {"type": "string", "description": "Exact source concept, decision, open entity or record id."},
            "b": {"type": "string", "description": "Exact target concept, decision, open entity or record id."},
            "max_depth": {"type": "integer", "default": 6, "minimum": 1, "maximum": 8,
                          "description": "Max path length in hops."},
            "weight": {"type": "string", "enum": ["hops", "confidence"], "default": "hops",
                       "description": "Distance measure: edge count, or evidence strength."},
            "owner": {"type": "string"}, **_TYPE_READ_PROPS,
        }, "required": ["a", "b"]}, "run": _t_path,
    },
    {
        "name": "vinc_merge_candidates",
        "summary": (
            "Suggest pairs of concepts that may be duplicates, by title similarity. It never merges: fold "
            "a real duplicate with vinc_merge_nodes, or record a distinct pair with vinc_merge_reject."),
        "annotations": {"title": "Suggest merge candidates", "readOnlyHint": True},
        "reference": (
                (
                "Suggest concept pairs that may be duplicates, by title similarity. Returns {candidates, "
                "count, total, suppressed}. Document mirrors and pairs rejected with vinc_merge_reject are "
                "left out and counted in `suppressed`. It never merges: use vinc_merge_nodes for a real "
                "duplicate or vinc_merge_reject for a distinct pair. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
            "include_structural": {"type": "boolean", "default": False,
                                   "description": (
                                       "Also return the pairs left out because one side is a "
                                       "concept:doc.* mirror.")},
            "min_score": {"type": "number", "default": 0.6, "minimum": 0.0, "maximum": 1.0,
                          "description": "Token-Jaccard threshold (0-1) for token_overlap pairs."},
            "owner": {"type": "string"},
        }}, "run": _t_merge_candidates,
    },
    {
        "name": "vinc_merge_reject",
        "summary": (
            "Record that two concepts are not duplicates, so vinc_merge_candidates stops proposing the "
            "pair. Reversible with undo:true."),
        "tier": "editor",
        "annotations": {"title": "Reject a merge pair", "readOnlyHint": False,
                              "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Record that two concepts are not duplicates, so vinc_merge_candidates stops proposing the "
                "pair; undo:true forgets it. Returns {kind, executed, a_id, b_id, undo, pair_key, count}. "
                + _OPERATION_ID_HINT
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "a": {"type": "string", "description": "Exact id of one concept."},
            "b": {"type": "string", "description": "Exact id of the other concept."},
            "note": {"type": "string",
                     "description": "Why the two are distinct, kept for the next reviewer."},
            "undo": {"type": "boolean", "default": False,
                     "description": "Forget a previous rejection instead of recording one."},
            **_OWNER_PROP,
        }, "required": ["a", "b"]}, "run": _t_merge_reject,
    },
    {
        "name": "vinc_merge_rejections",
        "summary": (
            "List the concept pairs marked as not duplicates, with their notes. Read it before reviewing "
            "merge candidates."),
        "annotations": {"title": "List rejected merge pairs", "readOnlyHint": True},
        "reference": (
                (
                "List the concept pairs rejected as non-duplicates, with their notes. Returns {kind, "
                "executed, rejections:[{a_id, b_id, note, rejected_at}], count}. Undo one with "
                "vinc_merge_reject and undo:true. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "owner": {"type": "string"},
        }}, "run": _t_merge_rejections,
    },
    {
        "name": "vinc_diagnose",
        "summary": (
            "Diagnose the graph's structure: islands and orphans (components), clusters (communities), a "
            "concept's cluster (community_context), stale record claims (claims) or topic roots "
            "(domain_roots) or stored edges that break a schema axiom (axioms) or entities. Changes nothing."),
        "annotations": {"title": "Diagnose graph structure", "readOnlyHint": True},
        "reference": (
                (
                "Diagnose this graph's structure, deterministically. kind components (default): islands and "
                "orphans to link (see vinc_suggest_ties), over concepts, decisions and entities with their "
                "typed edges. communities: Leiden clusters with quality numbers. "
                "community_context (needs `node`): that concept's cluster with representative excerpts. "
                "claims: record `conflicts` about one file, `unanchored` records that name a file but have no "
                "props.subject_path, and `stale` records whose file changed after measurement or "
                "props.reviewed_at; props.claim_kind:'result' records are skipped and counted in "
                "results_excluded. domain_roots: a topic root census. axioms: stored edges that break an edge "
                "axiom of the schema file (self or mutual SUPERSEDES, RELATED_TO stored both ways, a "
                "Domain or Path with two parents), with node ids; it never blocks a write. type_reasoning: the "
                "space's last offline type reasoning report, or a note that none exists yet. entities: every Entity "
                "of the space as {id, type, title, edges} sorted by id, with total_count and by_type; "
                "`member_limit` is the page size and `cursor` set to `next_cursor` reads the next page while "
                "`has_more`; the cursor is an offset, not a snapshot, so entities added or removed between "
                "pages can shift results; edges counts each TYPED edge once per end, so a self-loop counts "
                "twice. Results are prompts, not verdicts. "
                "`member_limit` (default 50) caps lists; counts stay true and a cut list carries "
                "members_truncated:true. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["components", "communities", "community_context", "claims", "domain_roots", "axioms",
                                                       "type_reasoning", "entities"],
                     "description": "components (default) | community_context needs `node` | "
                                    "type_reasoning: last offline type reasoning report | "
                                    "entities: each Entity with its edge count, paged."},
            "node": {"type": "string",
                     "description": "Seed concept id. Required for, and only used by, "
                                    "kind='community_context'."},
            "member_limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 1000,
                             "description": "Most member ids listed per group. `size` stays the "
                                            "true total, and a cut list carries "
                                            "members_truncated:true."},
            "cursor": {"type": "string",
                       "description": "entities: the next_cursor; not a snapshot"},
            "owner": {"type": "string"},
        }}, "run": _t_diagnose,
    },
    {
        "name": "vinc_conventions",
        "summary": (
            "Returns this graph's GRAPH.md (node kinds, relations, domains, house rules), the rules that "
            "writes follow, and which graph and scope writes go to."),
        "annotations": {"title": "Read the graph conventions", "readOnlyHint": True},
        "reference": (
                (
                "Read this graph's house style (GRAPH.md, or a default) before your first write in a session: "
                "node kinds, relations, domains, the type vocabulary and the Roles section. The "
                "domain list and vocabulary are recomputed on every call; a new type is active on first use and its creation is recorded. "
                "Pass `topic` to add that topic's profile section (at most 40 lines: its subjects, predicates, "
                "valid_from meaning, deciders, document pattern and lint); without `topic` there is no profile section. "
                "Pass `types` (list, owl or shacl) with an optional `as_of` day to read the active "
                "and ended types and relations, or their data-layer export, instead of GRAPH.md. "
                "Returns that text with `owner` and `scope` (personal, team, community or unscoped). Hosted "
                "writes go to your personal graph unless you pass `space`; a team address "
                "(/t/<team-uuid>/mcp) pins the session to that team."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "owner": {"type": "string"},
            "lang": {"type": "string", "enum": ["en", "ko"], "description": "Default template language."},
            "topic": {"type": "string", "description": "A topic path such as research/eval; adds its profile section."},
            "types": {"type": "string", "enum": ["list", "owl", "shacl"],
                      "description": "Read types and relations (list) or their OWL/SHACL export instead."},
            "as_of": {"type": "string", "description": "YYYY-MM-DD for types."},
        }},
        "run": _t_conventions,
    },
    {
        "name": "vinc_whoami",
        "summary": (
            "Returns which graph this connection acts on, what it holds and its starter content, the "
            "connection's access (read-only key, full key or OAuth), and the reachable spaces with your "
            "role in each."),
        "annotations": {"title": "Which graph am I in", "readOnlyHint": True},
        "reference": (
                (
                "Which graph am I connected to, and which others can I reach? Returns {owner, scope, label, "
                "access, role, situation, spaces, spaces_source, communities, communities_source}. `access` "
                "says how this connection is authorized (connection: read_only_key, full_key, oauth or token), "
                "whether it can write here (can_write) and a plain sentence to relay. `role` is your role in "
                "the team or community this call addressed. `situation.role_topics` counts the nodes in the topics reserved for agent roles and procedures, which `top_domains` leaves out on purpose. `situation.counts` holds concepts, records, decisions, episodes and entities; `situation.entity_types` counts entities per type. `situation.types` counts active and new types. `situation.starters` names the example roles and "
                "procedures the graph was seeded with; they are safe to remove or adapt. Hosted, it also says "
                "how many tool calls each space has used and has left today. `spaces` lists personal plus your teams, "
                "each with the `id` to pass as `space` and your role (viewer, editor or admin). Omitting "
                "`space` acts on your personal graph. spaces_source 'unavailable' means the team lookup "
                "failed, not that you have no teams. On the hosted service `quota` shows each space's shared "
                "daily call allowance (per UTC day). Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "owner": {"type": "string"},
            "types_review": {"type": "boolean", "description": "list new types"},
        }},
        "run": _t_whoami,
    },
    {
        "name": "vinc_ingest",
        "summary": (
            "Write nodes and edges in one call, merged by exact id. Search first (vinc_search) and reuse "
            "ids; read vinc_conventions before your first write; props_patch changes some props. A "
            "Decision needs an about edge to what it decides, in the same call; send suggested_edges "
            "as is. Skips are in warnings."),
        "tier": "editor",
        "annotations": {"title": "Save to the graph", "readOnlyHint": False,
                        "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Merge an authored fragment of nodes and edges into this graph by exact id. The daily limit "
                "counts calls, not nodes, so send one piece of work in one call; reuse ids from vinc_search, "
                "and read vinc_conventions once per session first. For documents, follow the "
                "build-graph-from-documents prompt. Types record, concept, domain, bridge, episode and "
                "decision have their own tables; any other type becomes an open Entity (keeping "
                "title, domain, tags and props) listed in "
                "proposed_types; a type or relation name is active on first use and its creation is recorded. "
                "Type findings carry `repairs` whose action names keep their old values: propose_type means "
                "write that type or relation again in a form the checks accept, or record it as a Record; "
                "ratify_in_app means a person handles it in the app. Edges: "
                + _ALLOWED_PAIRS_HINT
                + ". An edge may name an existing node by its id; do not list that node again in `nodes` just to "
                "attach the edge. Invalid nodes and edges, and ids another account owns (`id_conflicts`), are skipped and "
                "reported in `warnings` with partial:true; partial means a node, an edge or a value you sent "
                "was not stored. Advice where everything you sent was stored (a subject_path repository new to this graph, a decision "
                "without about) comes in `warnings` without partial; for a decision without about, "
                "`suggested_edges` holds a ready edges item when a concept in the call or its topic fits. A node "
                "whose domain is a topic new to this graph returns `topic_hints`, the nearest existing topics, and "
                "a new concept or decision whose title matches an existing one of its kind returns "
                "`possible_duplicates` (at most 20 checked per call); both are advice in `warnings` and never "
                "block the write. A role write "
                "(concept:agent-) returns `role_repairs`, concrete fixes against the role contract, and `next`, "
                "which says to read it back with vinc_role and check it with vinc_role_check. A space whose concept:space-policy sets "
                "props.decisions_need_person_source true skips a decision that lacks props.decided_by (a person or "
                "the owner) and props.source (what they said), with a warning and partial:true; other kinds are "
                "unaffected. Returns `stored`, each node as saved, to compare "
                "with what you sent. props replaces the whole object; props_patch with expected_rev merges. "
                "create_only:true and expected_rev guard against overwriting: a failed condition refuses the "
                "whole fragment with error:write_conflict and current_rev. "
                + _OPERATION_ID_HINT
            )
            ),
        "inputSchema": _FRAGMENT_SCHEMA,
        "run": _t_ingest,
    },
    {
        "name": "vinc_ingest_rows",
        "summary": (
            "Write the rows of a CSV or NDJSON file as Records, or typed Entities, through a column map, in one call. "
            "A bad row refuses the whole file unless on_bad_row is skip; dry_run checks without writing."),
        "tier": "editor",
        "annotations": {"title": "Save rows as Records", "readOnlyHint": False,
                        "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
            "Turn each row of a CSV file (UTF-8, with header) or NDJSON file (one JSON object per line, "
            "JSON types kept) into one "
            "Record, merged by exact id like vinc_ingest. Send the file's text unchanged in `text` and a `map`: id, title and topic are templates (required; "
            "{column} inserts a value, {_line} the line number; id starts with record:); props maps each "
            "key to a column name, {column, type: string|number|integer|boolean|json, required}, "
            "{const} or {template}, and an object of such entries nests; valid_from, valid_until and "
            "content_time name a column or {column, truncate: \"day\"} that keeps the leading YYYY-MM-DD; "
            "map.type writes Entities of that type instead (id needs a fixed prefix such as entity:); a "
            "new type is active on first use, and align (needs type) strict "
            "refuses a near-miss name. "
            "tags is a list of templates; links is a list of {type, to, evidence} templates with type "
            "relates_to, derives_from, prerequisite_of, inherits_from or supersedes (a link is skipped "
            "when to renders empty or names a column that is empty or missing in that row; supersedes "
            "and record to record links need evidence). A Record cannot be about a "
            "node: a map with about is refused with invalid_map. fragment holds static nodes and edges "
            "written in the same call. A bad "
            "row is a missing column, a value that is not its type, a date that is not YYYY[-MM[-DD]], an "
            "empty or invalid id, or an id used twice. With on_bad_row refuse (the default) any bad row "
            "writes nothing and returns error:bad_rows with rows.rejected, up to 50 {line, column, "
            "reason}; with skip the good rows are written and the answer has partial:true. A map error "
            "is refused first. One call takes at most 5000 rows, 20000 nodes and edges "
            "and 4 MiB of text, and counts as one call against the daily limit; a larger file is "
            "refused with too_many_rows or text_too_large, not split. dry_run:true converts and returns "
            "the row report and the first 20 nodes without writing. Returns what vinc_ingest returns, "
            "plus rows:{total, written, rejected, rejected_count}. create_only:true refuses the whole file with "
            "error:write_conflict when a Record id already exists. "
            + _OPERATION_ID_HINT
        ),
        "inputSchema": {"type": "object", "properties": {
            "format": {"type": "string", "enum": ["csv", "ndjson"], "description": "The file's format."},
            "text": {"type": "string", "description": "The file's contents, unchanged."},
            "map": {"type": "object", "description": (
                "Column map: id, title, topic, type, align, props, valid_from, valid_until, "
                "content_time, tags, links and fragment.")},
            "delimiter": {"type": "string", "description": "CSV only: one delimiter character (default ,)."},
            "on_bad_row": {"type": "string", "enum": ["refuse", "skip"], "default": "refuse",
                           "description": "refuse writes nothing when a row is bad; skip writes the good rows."},
            "review_claims": {"type": "boolean", "default": False, "description":
                "Opt in to a bounded comparison of the Records' keyed claims against saved claims."},
            "dry_run": {"type": "boolean", "default": False, "description":
                "Convert and report the rows and the first 20 nodes without writing."},
            "owner": {"type": "string", "description": (
                "Owner to stamp. The hosted server ignores it; locally it defaults to this "
                "computer's owner.")},
        }, "required": ["format", "text", "map"]},
        "run": _t_ingest_rows,
    },
    {
        "name": "vinc_tokens_import",
        "summary": (
            "Write the DTCG design token files of a project into a topic as one token set, one concept per "
            "token. A first import only creates; update refreshes the read-only mirror from the files; "
            "dry_run reports without writing."),
        "tier": "editor",
        "annotations": {"title": "Import design tokens from DTCG files", "readOnlyHint": False,
                        "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
            "Write a design token set from W3C Design Tokens files into one topic. Send the resolver file and "
            "every token file it references as {name, text}, text unchanged. Vinc supports a subset of DTCG "
            "2025.10: Format values with curly-brace aliases, and Resolver sets, modifiers with contexts, "
            "default and resolutionOrder. Anything else is refused by name with its file and line "
            "(unsupported_dtcg_feature, unsupported_resolver_feature, invalid_dtcg, dtcg_too_large) and nothing "
            "is written. The topic gets one root concept (the resolver, each file's structure and sha256) and one "
            "concept per token path that holds every context (props.dtcg, props.code_ref); each alias becomes one "
            "derives_from edge. The files stay the source of truth and the graph is a read-only mirror: "
            "vinc_ingest and vinc_merge_nodes refuse with token_mirror_read_only any change to props.dtcg or "
            "props.code_ref of a token node, while its other props stay editable. A first import only creates "
            "and refuses with token_set_exists or token_exists when the topic or an id is taken. update:true "
            "refreshes the mirror: it replaces only props.dtcg and props.code_ref, keeps every other prop, adds "
            "new tokens and alias edges, prunes the alias edges an earlier import made that the files no longer "
            "have, and returns `changed` (token, fields, before and after) with a `next` hint; it never records "
            "a Decision. A token the files no longer have is listed in `missing` and kept; retire_missing:true "
            "ends its validity today. dry_run:true reads the topic and reports what would happen without "
            "writing. Returns {kind, executed, topic, set, mode, tokens:{in_file, created, changed, unchanged, "
            "missing, retired, restored}, edges:{created, updated, unchanged, kept, pruned}, sources, changed, "
            "missing, warnings, next}. One call takes at most 4 MiB of file text and 15000 nodes and edges, "
            "and counts as one call against the daily limit. "
            + _OPERATION_ID_HINT
        ),
        "inputSchema": {"type": "object", "properties": {
            "files": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
                "name": {"type": "string", "description":
                    "Relative path as the resolver references it, for example tokens/base.tokens.json."},
                "text": {"type": "string", "description": "The file's contents, unchanged."}},
                "required": ["name", "text"]},
                "description": "The resolver file and every token file it references."},
            "entry": {"type": "string", "default": "resolver.json", "description":
                "The name of the resolver file among files."},
            "topic": {"type": "string", "description":
                "Topic path that holds the token set (for example 'sprout/design/tokens')."},
            "prefix": {"type": "string", "description":
                "Id prefix of the set root and its tokens (concept:<prefix>.<path>). Defaults from the topic."},
            "update": {"type": "boolean", "default": False, "description":
                "Refresh an existing set from the files instead of creating it."},
            "retire_missing": {"type": "boolean", "default": False, "description":
                "With update: end the validity today of stored tokens the files no longer have."},
            "dry_run": {"type": "boolean", "default": False, "description":
                "Report what would be created, changed and pruned without writing."},
            "owner": {"type": "string", "description": (
                "Owner to stamp. The hosted server ignores it; locally it defaults to this "
                "computer's owner.")},
        }, "required": ["files", "topic"]},
        "run": _t_tokens_import,
    },
    {
        "name": "vinc_delete",
        "summary": (
            "Irreversibly delete one node and all its edges by exact id. " + _PREVIEW_FIRST),
        "annotations": {"title": "Delete a node (irreversible)", "readOnlyHint": False,
                        "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Irreversibly delete one node and all its edges by exact type-prefixed id; an unknown prefix "
                "returns found:false. Check its relations with vinc_neighbors first. "
                + _PREVIEW_APPLY_HINT
                + "deleted.edges is counted after the fact. Applied, returns {executed, found, deleted:{node, "
                "edges}}."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "node_id": {"type": "string",
                        "description": "Exact type-prefixed node id to delete (e.g. concept:ipaas)."},
            "stray_type": {"type": "string",
                           "enum": ["concept", "episode", "record", "decision", "bridge", "entity"],
                           "description": "Delete only the copy of this id stored under another "
                                          "type. The row the prefix names stays, and no tombstone "
                                          "is written."},
            "dry_run": {"type": "boolean", "default": False,
                        "description": "Return a complete, bounded preview without changing "
                                       "anything. Over-budget or inaccessible targets are refused; "
                                       "preview_digest binds the later apply to this state."},
            **_OWNER_PROP,
        }, "required": ["node_id"]},
        "run": _t_delete,
    },
    {
        "name": "vinc_delete_edge",
        "summary": (
            "Irreversibly delete one relationship between two nodes; the nodes stay. " + _PREVIEW_FIRST),
        "annotations": {"title": "Delete a relationship (irreversible)",
                             "readOnlyHint": False, "destructiveHint": True, "openWorldHint": False,
                             "idempotentHint": True},
        "reference": (
                (
                "Delete one relationship between two nodes; the nodes stay. Accepts relates_to, "
                "prerequisite_of, derives_from, inherits_from, returns_to, about, supersedes, "
                "ATTACHES_TO, and TYPED (or their uppercase physical names); for TYPED edges pass "
                "type='TYPED' with an optional subtype (omit subtype to delete every TYPED edge "
                "between the pair). CONNECTS edges cannot be deleted here. From a record, relates_to and "
                "derives_from delete the record-to-record relation when the target is a record, and the "
                "attachment when it is a concept or decision. relates_to is undirected, "
                "so both directions go. Irreversible (a tombstone keeps sync from restoring it); "
                "re-create it with vinc_ingest. "
                + _PREVIEW_APPLY_HINT
                + "An empty preview.deleted_edges means no such edge. Applied, returns {executed, found, "
                "deleted:{edges}}."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "from_id": {"type": "string", "description": "Exact source node id (e.g. concept:a, episode:s1)."},
            "to_id": {"type": "string", "description": "Exact target node id (e.g. concept:b)."},
            "type": {"type": "string", "enum": list(_DELETE_EDGE_TYPES),
                     "description": "The relation type to delete, as the authored name (relates_to) or the "
                                    "physical name vinc_edges returns (RELATED_TO, ATTACHES_TO, TYPED). "
                                    "For TYPED edges, pass type='TYPED' and optional subtype."},
            "subtype": {"type": "string",
                        "description": "Optional authored subtype when deleting a TYPED (or ATTACHES_TO) "
                                       "edge (e.g. researches). Omit to delete every edge of that carrier "
                                       "between from_id and to_id."},
            **_OWNER_PROP,
        }, "required": ["from_id", "to_id", "type"]},
        "run": _t_delete_edge,
    },
    {
        "name": "vinc_merge_nodes",
        "summary": (
            "Irreversibly fold one concept into another: drop_id's edges move to keep_id and drop_id is "
            "deleted. If the two are distinct, use vinc_merge_reject instead. " + _PREVIEW_FIRST),
        "annotations": {"title": "Merge two concepts (irreversible)",
                             "readOnlyHint": False, "destructiveHint": True, "openWorldHint": False,
                             "idempotentHint": False},
        "reference": (
                (
                "Irreversibly merge two concepts: move drop_id's edges onto keep_id, then delete drop_id with "
                "its title and props. Read drop_id's title back to the person first. If the pair is not a "
                "duplicate, use the reversible vinc_merge_reject instead. "
                + _PREVIEW_APPLY_HINT
                + "When preview.apply_supported is false, the apply is refused with "
                "error:preview_apply_not_supported. Applied, returns {executed, found, repointed, skipped, "
                "dropped}."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "keep_id": {"type": "string", "description": "Concept id to keep (survivor)."},
            "drop_id": {"type": "string", "description": "Concept id to merge in and delete."},
            **_OWNER_PROP,
        }, "required": ["keep_id", "drop_id"]},
        "run": _t_merge,
    },
    {
        "name": "vinc_doc_put",
        "summary": (
            "Store a document or edit one in place by doc_id; the stored text is the document. Pass the "
            "content_hash you read as expected_content_hash so you never overwrite a newer edit."),
        "tier": "editor",
        "annotations": {"title": "Save or edit a document", "readOnlyHint": False,
                         "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Store or edit a document's canonical text. Omit doc_id to create; pass it to edit in place. "
                "Returns {doc_id, created, chunks, replaced, content_hash, skipped, title, warnings}; "
                "`created` tells a new document from an edit. A doc_id: line in the body is not the store id. "
                "A new document tied to nothing gets `suggested_edges` when a concept has its title: send "
                "that edges item to vinc_ingest as is. Pass `topic` to set the subject. expected_content_hash or create_only:true refuse a "
                "conflicting write with error:write_conflict and current_content_hash. Next, follow the "
                "build-graph-from-documents prompt. "
                + _OPERATION_ID_HINT
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "content_time": {"type": "string", "description": (
                "When the thing the document describes happened (the 1905 of a note about "
                "relativity), as opposed to when it was written: YYYY, YYYY-MM or YYYY-MM-DD. Omit "
                "to keep the stored value; an empty string clears it. vinc_doc_get returns it, and "
                "vinc_doc_extract_apply carries it onto derived concepts that have none.")},
            "valid_from": {"type": "string", "description": (
                "When the document's content became true, YYYY[-MM[-DD]]. Omit to keep the "
                "stored value; empty string clears it.")},
            "valid_until": {"type": "string", "description": (
                "When the document stopped being true (half-open), YYYY[-MM[-DD]]. Setting it "
                "retires the document without deleting it: its chunks leave the default "
                "vinc_search and come back with historical:true or an as_of period it held in. "
                "Omit to keep; empty string clears it. A metadata-only change does not rewrite the "
                "text.")},
            "superseded_by": {"type": "string", "description": (
                "doc_id of the document that replaced this one. Omit to keep; empty clears.")},
            "text": {"type": "string", "description": "Full document text (the canonical content)."},
            "doc_id": {"type": "string", "description": "Existing doc to edit; omit to create."},
            "title": {"type": "string", "description": (
                "Document title. Omit it to keep the current title (it does not default to empty); "
                "pass \"\" only to clear it. A title: line in the body is never read.")},
            "origin": {"type": "string", "description": "Provenance label only (not a join key). Omit to preserve the existing origin; pass an empty string to clear it. A metadata-only change does not rewrite document text."},
            "topic": {"type": "string", "description": (
                "The topic this document is about, as a domain path (for example "
                "vinc/infra/deploy). It is recorded on the document's concept:doc.<id> node and "
                "takes precedence over the topic inferred from the body. Omit to keep the current "
                "topic; \"\" does not clear it.")},
        }, "required": ["text"]},
        "run": _t_doc_put,
    },
    {
        "name": "vinc_doc_extract_preview",
        "summary": (
            "Propose concepts from a stored document's headings, or from given candidates. Writes nothing. "
            "Needs a full-access key."),
        "annotations": {"title": "Preview concepts from a document", "readOnlyHint": True,
                        "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
        "tier": "editor",
        "reference": (
            "Propose concept nodes from a stored document without writing anything. Default candidates "
            "come from headings (section number removed, one_liner taken from the first sentence below), "
            "or pass your own `candidates`. The argument size is bounded and calls are rate limited per "
            "owner. Returns {executed, doc_id, candidates, applied, mentions}; applied is empty."),
        "inputSchema": {"type": "object", "properties": {
            "doc_id": {"type": "string", "description": "Exact id of a document you own."},
            "candidates": {"type": "array", "maxItems": DOC_EXTRACT_PREVIEW_MAX_CANDIDATES,
                           "description": "Optional candidates to propose instead of the headings.",
                           "items": {"type": "object", "properties": {
                               "title": {"type": "string"},
                               "one_liner": {"type": "string"},
                           }, "required": ["title"]}},
            **_OWNER_PROP,
        }, "required": ["doc_id"]},
        "run": _t_doc_extract_preview,
    },
    {
        "name": "vinc_doc_extract_apply",
        "summary": (
            "Create the missing concepts (status proposed) from a stored document's headings, or your own "
            "candidates, and link them to the document. Existing concepts are never changed."),
        "annotations": {"title": "Derive concepts from a document", "readOnlyHint": False,
                        "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
        "reference": (
            "Write concept nodes with status 'proposed' under the document's topic and relink MENTIONS; "
            "existing concepts are never overwritten. Default candidates come from headings, or pass your "
            "own `candidates` in one call (see the build-graph-from-documents prompt; only title and "
            "one_liner are read). "
            "Returns {executed, doc_id, candidates, applied, mentions}. " + _OPERATION_ID_HINT),
        "inputSchema": {"type": "object", "properties": {
            "doc_id": {"type": "string", "description": "Exact id of a document you own."},
            "candidates": {"type": "array", "description": "Optional candidates to write instead of the headings.",
                           "items": {"type": "object", "properties": {
                               "title": {"type": "string"},
                               "one_liner": {"type": "string"},
                           }, "required": ["title"]}},
            **_OWNER_PROP,
        }, "required": ["doc_id"]},
        "run": _t_doc_extract_apply,
    },
    {
        "name": "vinc_doc_get",
        "summary": (
            "Read a document's full text by doc_id, with its content_hash and an integrity flag "
            "(verified)."),
        "annotations": {"title": "Read a document (canonical text)", "readOnlyHint": True},
        "reference": (
                (
                "Rebuild a document's canonical text from its chunks. Returns {text, title, verified, chunks, "
                "updated_at}. verified:false means the text may be incomplete; say so. executed:false with "
                "chunks unequal to chunk_count means a write is in progress; read again shortly. With `seen`, "
                "a document you already read comes back as one reference line (doc_id, title, content_hash) "
                "instead of its text. Read-only."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "doc_id": {"type": "string"},
            "seen": _SEEN_PROP,
        }, "required": ["doc_id"]},
        "run": _t_doc_get,
    },
    {
        "name": "vinc_doc_list",
        "summary": (
            "List documents, newest first, with doc_id and title. Read one with vinc_doc_get."),
        "annotations": {"title": "List documents", "readOnlyHint": True},
        "reference": (
                "List this owner's documents, newest first, with doc_id, title, updated_at and chunks "
                "(detail:'full' adds topics at a scan cost). Page with `cursor` set to `next_cursor` while "
                "`has_more`. Read one with vinc_doc_get. Read-only."
            ),
        "inputSchema": {"type": "object", "properties": {
            "owner": {"type": "string"},
            "limit": {"type": "integer", "default": 30, "minimum": 1, "maximum": 200},
            "cursor": {"type": "string",
                       "description": "Opaque next_cursor from a previous page."},
            "detail": {"type": "string", "enum": ["summary", "full"], "default": "summary"},
        }},
        "run": _t_doc_list,
    },
    {
        "name": "vinc_doc_delete",
        "summary": (
            "Irreversibly delete a document by doc_id; its concept mirror stays. " + _PREVIEW_FIRST),
        "annotations": {"title": "Delete a document (irreversible)", "readOnlyHint": False,
                            "destructiveHint": True, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Irreversibly delete a document's chunks and identity, also on synced devices. Confirm the "
                "doc_id with vinc_doc_list and read it with vinc_doc_get first. The concept:doc.<doc_id> "
                "mirror node is kept. "
                + _PREVIEW_APPLY_HINT
                + "Quote the preview's title and excerpt back before applying. Applied, returns {executed, "
                "deleted_chunks, deleted_meta}."
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "doc_id": {"type": "string"},
        }, "required": ["doc_id"]},
        "run": _t_doc_delete,
    },
]

_OPERATION_ID_PROP = {"type": "string", "format": "uuid", "description":
    "A fresh UUID; makes a retry after a lost response safe. Check vinc_operation_status first.",
    "x-reference":
    (
        "A fresh lowercase UUID for one logical write. After a lost response, check "
        "vinc_operation_status, then retry with the same id and identical arguments; a changed body "
        "conflicts. At most 5000 receipts are kept per owner."
    )}
_PREVIEW_DIGEST_PROP = {"type": "string", "description":
    "Digest from this operation's complete dry_run. Apply refuses if affected state or scope changed."}
_CREATE_ONLY_PROP = {"type": "boolean", "default": False, "description":
    "Refuse an identity that already exists, before any change. Omit for the usual upsert."}
_HASH_PROP = {"type": "string", "description":
    "Content hash read from vinc_doc_get. A different current hash refuses before mutation; "
    "empty string requires an absent document."}
_FRAGMENT_SCHEMA["properties"]["create_only"] = _CREATE_ONLY_PROP
next(t for t in TOOLS if t["name"] == "vinc_ingest_rows")["inputSchema"]["properties"]["create_only"] = _CREATE_ONLY_PROP
_FRAGMENT_SCHEMA["properties"]["operation_id"] = _OPERATION_ID_PROP
_FRAGMENT_SCHEMA["properties"]["nodes"]["items"]["properties"].update({
    "expected_rev": {"type": "integer", "minimum": 0, "description":
        "Revision from vinc_node. Mismatch refuses the whole fragment before any mutation."},
    "create_only": _CREATE_ONLY_PROP,
    "props_patch": {"type": "object", "description":
        "JSON Merge Patch on the stored props; requires expected_rev and cannot be sent with "
        "props. null removes a key, objects merge, arrays replace."},
})
for _tool in TOOLS:
    _name = _tool["name"]
    if _name in {"vinc_ingest", "vinc_ingest_rows", "vinc_tokens_import", "vinc_delete", "vinc_delete_edge", "vinc_merge_nodes", "vinc_merge_reject",
                 "vinc_doc_put", "vinc_doc_delete", "vinc_doc_extract_apply"}:
        _tool["inputSchema"]["properties"]["operation_id"] = _OPERATION_ID_PROP
    if _name in {"vinc_delete", "vinc_delete_edge", "vinc_merge_nodes", "vinc_doc_delete"}:
        _tool["inputSchema"]["properties"].update({"preview_digest": _PREVIEW_DIGEST_PROP,
            "dry_run": {"type": "boolean", "default": False, "description":
                "Return a complete preview without changing anything.", "x-reference":
                "Return a complete, bounded preview without changing anything. Over-budget or "
                "inaccessible targets are refused; preview_digest binds the later apply to this "
                "state."}})
    if _name == "vinc_doc_put":
        _tool["inputSchema"]["properties"].update({"expected_content_hash": _HASH_PROP,
                                                   "create_only": _CREATE_ONLY_PROP})
TOOLS.append({"name": "vinc_operation_status",
    "summary": (
        "Read the receipt of a write by its operation_id, to see what happened after a lost response "
        "before you retry."),
    "annotations": {"title": "Check a mutation result", "readOnlyHint": True},
    "reference":
    "Read an owner-scoped write receipt by operation_id. pending means the write was accepted and is "
    "queued or running, so poll again; accepted means the outcome is unknown; "
    "committed means the graph transaction committed, not that it is durably published. An unknown "
    "or inaccessible receipt never means the write was not applied. Replayed results are "
    "historical summaries, so read the targets to verify. Read-only.",
    "inputSchema": {"type": "object", "properties": {"operation_id": _OPERATION_ID_PROP},
                    "required": ["operation_id"]}, "run": _t_operation_status})
TOOLS.append({"name": "vinc_decide_paths",
    "summary": (
        "List the current records and decisions that govern the files a change touches, given "
        "repo:path strings (vinc:api/sync.py). Deterministic, no model, read-only: it says what to "
        "read before merging, not whether the change breaks it."),
    "annotations": {"title": "Decisions that govern touched paths", "readOnlyHint": True},
    "reference":
    (
        (
        "The decision gate: for each touched repo:path (at most 200), list the current records and "
        "decisions whose props.subject_path is that path or a parent directory, plus decisions one "
        "hop away, so a reviewer reads them before merging. It never judges the change. Retired "
        "claims and props.claim_kind:'result' records are left out and counted. Returns {verdict "
        "('flag' or 'pass'), paths, counts}; `member_limit` caps each list. Read-only."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "paths": {"type": "array", "minItems": 1, "maxItems": DECIDE_PATHS_MAX,
                  "items": {"type": "string", "minLength": 1, "maxLength": 1024},
                  "description": "Touched files as repo:path, for example vinc:api/sync.py."},
        "member_limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 1000,
                         "description": "Most items listed per path; count stays the true "
                                        "total."},
        "owner": {"type": "string"},
    }, "required": ["paths"]}, "run": _t_decide_paths})
TOOLS.append({"name": "vinc_events",
    "summary": (
        "Read what changed for your Agent roles since a cursor: required reading changed, a cited "
        "claim retired, a lesson added. Pass back the returned cursor to continue."),
    "annotations": {"title": "Read change events for roles", "readOnlyHint": True},
    "reference":
    (
        (
        "Read change events after a cursor: role.reading_changed, run.citation_superseded, "
        "role.lesson_added, run.waiting, run.answered, run.person_required, run.blocked and "
        "decision.recorded. Returns {events, cursor, has_more, truncated, head}. "
        "Omit since to get only the current cursor, or pass since:'0' to start at the beginning; pass "
        "the returned cursor back while has_more. eventId is stable, so drop ids you have seen. "
        "Read-only."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "since": {"type": "string", "pattern": r"^(0|[0-9]{1,18}\.[0-9]{1,18})$",
                  "description": "The cursor a previous call returned, or 0 for the beginning; "
                                 "omit to start from now."},
        "role": {"type": "string",
                 "description": "Only events for this role (agent slug or concept:agent- id)."},
        "kinds": {"type": "array", "items": {"type": "string", "enum": list(events.KINDS)},
                  "description": "Only these event names; omit for all of them."},
        "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 500,
                  "description": "Changed rows read per source in this page."},
        "owner": {"type": "string"}}, "required": []},
    "run": _t_events})
TOOLS.append({"name": "vinc_runs",
    "summary": (
        "Advanced: for teams running agent roles. "
        "List recorded agent runs, newest first. Pass cited to see only the runs that cited one "
        "claim, with whether that claim has been retired."),
    "annotations": {"title": "List agent run records", "readOnlyHint": True},
    "reference":
    (
        (
        "List this space's agent run records, newest first. Returns {runs, total, truncated}. "
        "flagged:true keeps runs that used capabilities outside their role's policy; cited keeps runs "
        "that cite one claim and reports whether it is retired, which means those runs need "
        "re-checking. A run whose request for a person expired reads as blocked, with end_reason "
        "saying so. outcome and end_reason say how the protocol ended a run; verdict and "
        "verdict_note, when present, say what the run's own output concluded, and the title then "
        "leads with the verdict instead of success. Read-only."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "cited": {"type": "string",
                  "description": "A claim id with its type prefix: record:..., decision:... or "
                                 "doc:...; omit to list runs without filtering."},
        "role": {"type": "string",
                 "description": "Only runs of this role (agent slug or concept:agent- id)."},
        "run": {"type": "string",
                "description": "One run by its episode id or the run id you started it with; "
                               "the result then carries its full props, including a waiting "
                               "run's question."},
        "flagged": {"type": "boolean",
                    "description": "Keep only runs with capability_flags."},
        "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 200,
                  "description": "Most runs to return."},
        "owner": {"type": "string"}}, "required": []},
    "run": _t_runs})
TOOLS.append({"name": "vinc_run_start",
    "summary": (
        "Advanced: for teams running agent roles. "
        "Open a run of one Agent role. Vinc returns the first step: what to read, the role's "
        "policy and the budget left. Submit each step's output with vinc_run_submit."),
    "annotations": {"title": "Open a run of an Agent role", "readOnlyHint": False,
                       "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
    "reference":
    (
        (
        "Open a run of one Agent role; Vinc holds its state and gates while your model does the work. "
        "Returns {run, run_id, state, step, task, policy, budget_left, next}. Read policy.reads, do "
        "the task, then call vinc_run_submit. Pass your own run_id to make a retry resume the same "
        "run, and optional host and model_family to record what ran it. Vinc calls no model."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "role": {"type": "string", "description": "Agent slug or concept:agent- id."},
        "task": {"type": "string", "maxLength": 4000,
                 "description": "What this run is for, in your own words."},
        "subject": {"type": "string", "maxLength": 500,
                    "description": "What the run works on, such as a pull request URL."},
        "run_id": {"type": "string", "maxLength": 128,
                   "description": "Your own id for the run; omit to get one."},
        "host": {"type": "string", "maxLength": 120,
                 "description": "The client that runs the role, with its version."},
        "model_family": {"type": "string", "maxLength": 120,
                         "description": "The model family that runs the role, such as claude or gpt."},
        "owner": {"type": "string"}}, "required": ["role", "task"]},
    "run": _t_run_start})
_ACTION_RECORD = {"type": "array", "maxItems": 64, "items": {"type": "object", "properties": {
    "command": {"type": "string", "maxLength": 8192},
    "tool": {"type": "string", "maxLength": 512},
    "kind": {"type": "string", "enum": ["vcs.push", "vcs.protected_push", "vcs.tag_push", "vcs.merge",
                                        "ci.dispatch", "publish", "deploy", "message.send",
                                        "data.migrate", "other"]},
    "target": {"type": "string", "maxLength": 512},
    "exit_status": {"type": "integer"},
    "call_id": {"type": "string", "maxLength": 512}}, "additionalProperties": False}}
TOOLS.append({"name": "vinc_run_submit",
    "summary": (
        "Advanced: for teams running agent roles. "
        "Submit one step of a run. Vinc runs the role's gates on the output, waits at an ask-first "
        "action until you answer as your person chose, and ends the run with its record. A "
        "person-only action ends it with person_required."),
    "tier": "editor",
    "annotations": {"title": "Submit a step of a run", "readOnlyHint": False,
                        "destructiveHint": True, "openWorldHint": False, "idempotentHint": False},
    "reference":
    (
        (
        "Submit one step of a run: exactly one of output, answer (approve or decline while waiting) "
        "or abandon. Output runs the role's gates: block returns failed_checks and the run stays "
        "open; pass ends it as success. Name person_only_requests and capabilities held for approval "
        "before acting, never after. A person-only request or an interrupting gate ends the run "
        "blocked with person_required: each action a person must take, with its reason. Nothing is "
        "approved; report those actions to your person and take none of them. An ask_first action "
        "makes the run wait: answer approve or decline as your person chose. That request expires "
        "after expires_in_s (default 3600, at most 43200) and the run ends blocked. A claim that something ran is blocked, "
        "unless this step's host_record shows a call that did it with exit status 0, in the repository and on the "
        "branch, pull request or path the claim names; the result names a blocked one as claim. Say what you "
        "attempted and where it can be read instead. actions_run lists the calls the step ran (command or tool name); a "
        "merge, tag push, publish, send or migration among them is asked as well, and the output's "
        "words are still read. Each recorded call is asked in its own step: an earlier approval "
        "does not cover it. host_record carries the entries a host observer saw, signed for this "
        "run and step with a key registered for the graph; with it those actions come from the "
        "record alone and text about them is kept on the run as notes. Only the output's hash and "
        "length are stored. With the final output, "
        "verdict says what the work concluded (a verify-tier role pass, fail or blocked; any other "
        "role delivered, partial or blocked) and verdict_note names what blocked it. It is kept "
        "apart from outcome, which says how the protocol ended the run, and a step over the budget "
        "still records it. abandon with owner_close and close_reason is the space owner closing a "
        "working run whose host is gone or whose role was deleted or changed (a team space needs "
        "an admin): the role is not read, who closed it, when and why are recorded, nothing is "
        "approved, and a run waiting for an answer is refused. Optional host, model_family and "
        "trace_ref (sha256, bytes, basename-only name and optional uri) record what ran the step "
        "and point to the raw trace file without storing local paths or trace content in the graph."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "run": {"type": "string", "description": "The run id vinc_run_start returned."},
        "output": {"type": "string", "maxLength": 131072},
        "answer": {"type": "string", "enum": ["approve", "decline"],
                   "description": "Only for an ask_first decision, as the person chose."},
        "abandon": {"type": "boolean"},
        "owner_close": {"type": "boolean",
                        "description": "With abandon: the space owner closes a working run whose "
                                       "host is gone or whose role was deleted or changed."},
        "close_reason": {"type": "string", "maxLength": 2000,
                         "description": "Why the owner closes it; required with owner_close."},
        "expires_in_s": {"type": "integer", "minimum": 60, "maximum": 43200,
                         "description": "Seconds an ask_first request stays open if this step "
                                        "makes the run wait; default 3600."},
        "person_only_requests": {"type": "array", "items": {"type": "object", "properties": {
            "action": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["action", "reason"], "additionalProperties": False}},
        "cited_ids": {"type": "array", "items": {"type": "string"}},
        "capabilities_used": {"type": "array", "maxItems": 64, "items": {"type": "string"},
                              "description": "Capability ids of the tools called in this step."},
        "actions_run": {**_ACTION_RECORD,
                        "description": "The calls this step ran, one per entry: the exact shell "
                                       "command or the tool name, its target and exit status. "
                                       "They add questions; they never remove one."},
        "host_record": {"type": "object", "properties": {
            "entries": _ACTION_RECORD,
            "attestation": {"type": "string", "maxLength": 4096}},
            "required": ["entries", "attestation"], "additionalProperties": False,
            "description": "The calls a host observer saw in this step, signed with its "
                           "registered key for this run and step, with a single-use jti."},
        "usage": {"type": "object", "properties": {
            "tool_calls": {"type": "integer", "minimum": 0},
            "tokens_in": {"type": "integer", "minimum": 0},
            "tokens_out": {"type": "integer", "minimum": 0},
            "cost_usd": {"type": "number", "minimum": 0}}, "additionalProperties": False},
        "verdict": {"type": "string", "enum": list(_run_state.VERDICTS),
                    "description": "With the final output, what the work concluded: pass, fail or "
                                   "blocked for a verify-tier role, else delivered, partial or "
                                   "blocked; blocked names its cause in verdict_note."},
        "verdict_note": {"type": "string", "maxLength": _run_state.VERDICT_NOTE_MAX},
        "review": {"type": "object", "properties": {
            "package": {"type": "string", "description": "The issue key, such as PROJ-123."},
            "pr": {"type": "string", "description": "owner/repo#number or the pull request URL; "
                                                    "full and recheck name it, spec does not."},
            "spec": {"type": "string", "maxLength": _run_review.SPEC_PATH_MAX,
                     "description": "The spec file path as written, ending in .md, with no whitespace; "
                                    "a spec review names it and head instead of pr."},
            "review": {"type": "string", "enum": list(_run_review.REVIEWS)},
            "verdict": {"type": "string", "enum": list(_run_review.REVIEW_VERDICTS)},
            "defects": {"type": "array", "maxItems": _run_review.DEFECTS_MAX, "items": {
                "type": "object", "properties": {
                    "id": {"type": "string", "maxLength": 32},
                    "kind": {"type": "string", "enum": list(_run_review.DEFECT_KINDS)},
                    "repro": {"type": "string", "maxLength": _run_review.REPRO_MAX},
                    "not_testable": {"type": "string", "maxLength": _run_review.REASON_MAX}},
                "required": ["id", "kind", "repro"], "additionalProperties": False}},
            "defect_kinds": {"type": "array", "items": {"type": "string",
                                                        "enum": list(_run_review.DEFECT_KINDS)}},
            "head": {"type": "string", "pattern": "^[0-9a-fA-F]{7,40}$"},
            "covers": {"type": "object", "maxProperties": _run_review.COVERS_MAX,
                       "additionalProperties": {"type": "string"}}},
            "required": ["package", "review", "verdict"], "additionalProperties": False,
            "description": "With the final output of a verify-tier role: the package, whether "
                           "this is the full review or a recheck of a pull request (pr) or the "
                           "check of a spec (spec and head, no pr or covers), its pass or fail, "
                           "and each defect found with a short id, its kind and a reproduction "
                           "(or a one-line not_testable reason; a spec defect may name the spec "
                           "path). A fail names at least one defect and "
                           "the head sha it reviewed, a pass none; a pass after a fail pairs each "
                           "earlier defect id with its covering test in covers (path::test_name); "
                           "defect_kinds is derived."},
        "routing": {"type": "object", "properties": {
            "risk_class": {"type": "string", "enum": list(_run_review.RISK_CLASSES)},
            "ci_only": {"type": "boolean"},
            "size": {"type": "string", "enum": list(_run_review.SIZES)}},
            "required": ["risk_class", "ci_only"], "additionalProperties": False,
            "description": "With the final output: the routing class the session gave the "
                           "package at launch and whether CI was its only check."},
        "host": {"type": "string", "maxLength": 120,
                 "description": "The client that runs the role, with its version."},
        "model_family": {"type": "string", "maxLength": 120,
                         "description": "The model family that runs the role, such as claude or gpt."},
        "trace_ref": {"type": "object", "properties": {
            "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "bytes": {"type": "integer", "minimum": 0},
            "name": {"type": "string", "minLength": 1, "maxLength": 255},
            "uri": {"type": "string", "minLength": 1, "maxLength": 2048}},
            "required": ["sha256", "bytes", "name"], "additionalProperties": False,
            "description": "Address of the local raw trace file: sha256, byte count, basename-only "
                           "name (no local path) and optional uri."},
        "owner": {"type": "string"}}, "required": ["run"]},
    "run": _t_run_submit})
TOOLS.append({"name": "vinc_eval_cards",
    "summary": (
        "Advanced: for teams running agent roles. "
        "Read the evaluation cards of one Agent role: what suite it was measured on, with which "
        "model families and adapters, and the pass rates, cost per success and violation rates."),
    "annotations": {"title": "Read the evaluation cards of a role", "readOnlyHint": True},
    "reference":
    (
        (
        "Read one Agent role's evaluation cards, newest first. Returns {cards, total, truncated}; "
        "each card has its suite, results with pass_1 and pass_k rates, and current:false when "
        "superseded. Compare cards only when suite.hash, store_fingerprint and harness_version match. "
        "Read-only."
    )
    ),
    "inputSchema": {"type": "object", "properties": {
        "role": {"type": "string", "description": "Agent slug or concept:agent- id."},
        "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100,
                  "description": "Most cards to return."},
        "owner": {"type": "string"}}, "required": ["role"]},
    "run": _t_eval_cards})

HOST_TOOLS: list[dict] = [
    {
        "name": "search",
        "summary": (
            "Search the signed-in Vinc graph for documents and nodes. Read a result's full text with "
            "fetch."),
        "annotations": {"title": "Search with citable results", "readOnlyHint": True},
        "reference": "Search the signed-in Vinc graph for documents and nodes. Returns "
                       "{results:[{id, title, url}]}, at most `limit` in total across documents "
                       "and nodes. Read a result's full text with fetch. Optional temporal "
                       "arguments behave as in vinc_search. A backend failure is an explicit tool "
                       "error; `diagnostics` reports incomplete semantic retrieval. Read-only.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string",
                      "description": "What to find. Put an error message or other quoted text in "
                                     "double quotes, exactly as written; keep identifiers, file "
                                     "paths and issue keys unchanged."},
            "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 50},
            "mode": {"type": "string", "enum": ["general", "current", "historical"]},
            "historical": {"type": "boolean"},
            "as_of": _AS_OF_SEARCH_PROP,
            "known_at": _KNOWN_AT_PROP,
        }, "required": ["query"]},
        "outputSchema": {"type": "object", "properties": {
            "diagnostics": {"type": "object", "additionalProperties": True},
            "answer_note": {"type": "string"},
            "space": {"type": "object", "properties": {
                "id": {"type": "string"}, "kind": {"type": "string"}}},
            "results": {"type": "array", "items": {"type": "object", "properties": {
                "id": {"type": "string"}, "title": {"type": "string"},
                "url": {"type": "string"},
            }, "required": ["id", "title", "url"]}},
        }, "required": ["results"]},
        "run": _t_host_search,
    },
    {
        "name": "fetch",
        "summary": "Fetch the full text of a search result by its id.",
        "annotations": {"title": "Fetch a search result", "readOnlyHint": True},
        "reference": "Fetch the full text of a search result by id. Document ids start with "
                       "doc:; node ids keep their type prefix (concept:, record:, decision:, "
                       "episode:). Returns {id, title, text, url, metadata}. An id that does not "
                       "exist, or that another account owns, is a tool error, never an empty text. "
                       "Read-only.",
        "inputSchema": {"type": "object", "properties": {
            "id": {"type": "string"},
        }, "required": ["id"]},
        "outputSchema": {"type": "object", "properties": {
            "id": {"type": "string"}, "title": {"type": "string"},
            "text": {"type": "string"}, "url": {"type": "string"},
            "metadata": {"type": "object"},
            "space": {"type": "object", "properties": {
                "id": {"type": "string"}, "kind": {"type": "string"}}},
        }, "required": ["id", "title", "text", "url"]},
        "run": _t_host_fetch,
    },
]

REST_ONLY_TOOLS: list[dict] = [
    {
        "name": "vinc_doc_extract",
        "summary": (
            "Propose concepts from a stored document's headings. apply:false (the default) writes nothing; "
            "apply:true creates the missing concepts (status proposed), or your own candidates, and links "
            "them to the document. Existing concepts are never changed or removed."),
        "annotations": {"title": "Derive concepts from a document", "readOnlyHint": False,
                             "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
        "reference": (
                (
                "Derive concept nodes from a stored document and link them with MENTIONS. apply:false "
                "(default) only proposes; apply:true writes concepts with status 'proposed' under the "
                "document's topic and never overwrites existing ones. Default candidates come from headings "
                "(section number removed, one_liner taken from the first sentence below). Or pass your own "
                "`candidates` with apply:true in one call (see the build-graph-from-documents prompt). "
                "Returns {executed, doc_id, candidates, applied, mentions}. "
                + _OPERATION_ID_HINT
            )
            ),
        "inputSchema": {"type": "object", "properties": {
            "doc_id": {"type": "string", "description": "Exact id of a document you own."},
            "apply": {"type": "boolean", "default": False,
                      "description": "false (default) proposes and writes nothing; true writes "
                                     "the concepts and relinks MENTIONS."},
            "candidates": {"type": "array", "description":
                           "Optional curated candidates to apply instead of the deterministic "
                           "extraction. Only title and one_liner are read; ids are re-derived.",
                           "items": {"type": "object", "properties": {
                               "title": {"type": "string"},
                               "one_liner": {"type": "string"},
                           }, "required": ["title"]}},
            **_OWNER_PROP,
            "operation_id": _OPERATION_ID_PROP,
        }, "required": ["doc_id"]},
        "run": _t_doc_extract,
    },
    {
        "name": "vinc_type_reason_start",
        "summary": ("Admins: start an offline type reasoning run for this space. Read its report with "
                    "vinc_diagnose kind type_reasoning."),
        "annotations": {"title": "Start a type reasoning run", "readOnlyHint": False,
                        "destructiveHint": False, "idempotentHint": False},
        "reference": ("Start one offline type reasoning run over this space's types, in the background. "
                      "Admin only. `max_nodes` and `max_seconds` cap the run. The answer says whether a run "
                      "started or one is already running; the report is read with GET /v1/diagnose?"
                      "kind=type_reasoning. Writes no graph data."),
        "tier": "admin",
        "inputSchema": {"type": "object", "properties": {
            "owner": {"type": "string"},
            "max_nodes": {"type": "integer", "minimum": 1},
            "max_seconds": {"type": "integer", "minimum": 1},
        }},
        "run": _t_type_reason_start,
    },
]

_RUNNABLE = TOOLS + HOST_TOOLS + community_tools.OPERATOR_SPECS + REST_ONLY_TOOLS
_BY_NAME = {t["name"]: t for t in _RUNNABLE}

_SUMMARY: dict[str, str] = {t["name"]: t["summary"] for t in _RUNNABLE}
_ANNOTATIONS: dict[str, dict] = {t["name"]: t["annotations"] for t in _RUNNABLE}
_TIERS: dict[str, str] = {t["name"]: t["tier"] for t in _RUNNABLE if t.get("tier")}


def _directory_annotations(ann: dict) -> dict:
    out = dict(ann)
    out.setdefault("openWorldHint", False)
    if "destructiveHint" not in out:
        out["destructiveHint"] = False if out.get("readOnlyHint") else True
    return out

_SPACE_PROP = {"space": {
    "type": "string",
    "description": "A team id or 'community:<uuid>' (vinc_whoami lists them); omit for your personal graph.",
    "x-reference": (
        "Omit (or 'personal') for your personal graph; pass a team id for that team's graph, or "
        "'community:<uuid>' for a public community (read and publish its Agents and packs with the vinc_community_* tools). vinc_whoami "
        "lists your ids; a team you are not an active member of answers as if it did not exist. "
        "Ignored at a team address (/t/<team-uuid>/mcp)."
    )}}

_ACCOUNT_ONLY_TOOLS = frozenset(community_tools.LISTED)


def _served_schema(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: _served_schema(v) for k, v in node.items() if k != "x-reference"}
    if isinstance(node, list):
        return [_served_schema(v) for v in node]
    return node


def _param_reference(schema: dict, prefix: str = "") -> list[dict]:
    out, required = [], set(schema.get("required") or [])
    for name, prop in (schema.get("properties") or {}).items():
        if not isinstance(prop, dict):
            continue
        row = {"name": prefix + name, "type": prop.get("type"), "required": name in required,
               "description": prop.get("description") or ""}
        if prop.get("x-reference"):
            row["reference"] = prop["x-reference"]
        out.append(row)
        inner = prop.get("items") if prop.get("type") == "array" else prop
        if isinstance(inner, dict) and inner.get("properties"):
            out.extend(_param_reference(inner, prefix + name + ("[]." if inner is not prop else ".")))
    return out


def reference_export(*, hub: bool = True) -> list[dict]:
    served = {s["name"]: s for s in specs(hub=hub)}
    out = []
    for t in (TOOLS + HOST_TOOLS if hub else TOOLS):
        if t["name"] not in served:
            continue
        schema = {**t["inputSchema"], "properties": {**t["inputSchema"].get("properties", {}),
                                                     **(_SPACE_PROP if hub else {})}}
        if hub:
            schema["properties"].pop("debug", None)
            schema["properties"].pop("owner", None)
        out.append({"name": t["name"], "summary": _SUMMARY[t["name"]],
                    "docs_url": DOCS_BASE + "#" + t["name"], "reference": t["reference"],
                    "annotations": served[t["name"]].get("annotations", {}),
                    "params": _param_reference(schema)})
    return out


def specs(*, hub: bool = False, rest_only: bool = False) -> list[dict]:
    out = []
    listed = TOOLS + HOST_TOOLS if hub else TOOLS
    for t in listed + (REST_ONLY_TOOLS if rest_only else []):
        if not hub and t["name"] in _ACCOUNT_ONLY_TOOLS:
            continue
        sch = _served_schema(t["inputSchema"])
        props = {**sch.get("properties", {})}
        if hub:
            props.update(_served_schema(_SPACE_PROP))
            props.pop("debug", None)
            props.pop("owner", None)
        if community_tools.is_read(t["name"]) and hub:
            props["space"] = {"type": "string", "pattern": "^community:" + community.OWNER_RE.pattern[10:] + "$",
                              "description": "The public community, as community:<uuid>. Joining "
                                             "is not required."}
            sch = {**sch, "required": list(sch.get("required", [])) + ["space"]}
        spec = {"name": t["name"], "description": served_description(t["name"]),
                "inputSchema": {**sch, "properties": props}}
        if t.get("outputSchema"):
            spec["outputSchema"] = t["outputSchema"]
        ann = _ANNOTATIONS.get(t["name"])
        if ann:
            spec["annotations"] = _directory_annotations(ann)
        out.append(spec)
    return out


TOOL_PROFILES = ("all", "read", "core")
CORE_TOOLS = frozenset({"vinc_search", "vinc_brief", "vinc_node", "vinc_neighbors",
                        "vinc_doc_get", "vinc_ingest"})


def in_profile(name: str, profile: str | None) -> bool:
    if profile is None or profile == "all":
        return True
    if profile == "read":
        return tool_tier(name) == "viewer"
    if profile == "core":
        return name in CORE_TOOLS
    raise ValueError(f"unknown tool profile {profile!r}: use one of {', '.join(TOOL_PROFILES)}")


CAPPED_TOOLS = ("vinc_ingest", "vinc_ingest_rows", "vinc_tokens_import")


from .mcp_shaping import (  # noqa: E402,F401
    _CLAIM_NOT_ASSESSED, _cursor_encode, _cut_key, cut_title, CUT_TITLE_NOTE, _ELLIPSIS, _glued, HIDDEN_NOTE,
    _is_raw, _lean_brief_quotes_and_titles, LEAN_DROP, lean_finish, _lean_links, _lean_material_body,
    _lean_node, lean_project, lean_result, _lean_temporal, _lean_titles, LEAN_TOOLS, _node_arm_healthy,
    _NODE_DROP, OMITTED_BRIEF_CUT_NOTE, OMITTED_KINDS, OMITTED_NODE_NOTE, OMITTED_NOTE, OMITTED_SEARCH_NOTE,
    _regional, _shrink_brief_result, _shrink_graph_result, _shrink_material_lists, _shrink_search_result,
    SHRINKERS, _slim_temporal, temporal_expand, _TEMPORAL_FLAT, _TEMPORAL_LISTS, _temporal_validity,
    _TEMPORAL_VALUES, TITLE_MAX, _walk_dicts, _whole_end)



class InvalidArgument(Exception):
    def __init__(self, tool: str, argument: str, *, value=None, minimum=None,
                 maximum=None, reason: str | None = None, text: str = ""):
        self.meta: dict = {"tool": tool, "argument": argument}
        if reason is not None:
            self.meta["reason"] = reason
        else:
            self.meta.update({"value": value, "minimum": minimum, "maximum": maximum})
        self.text = text
        super().__init__(text)

    def result(self) -> dict:
        return {"content": [{"type": "text", "text": self.text}], "isError": True,
                "_meta": {"vinc_invalid_argument": dict(self.meta)}}


def _as_number(v, integer: bool):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return (int(v) if v.is_integer() else None) if integer else v
    if isinstance(v, str):
        try:
            return int(v.strip()) if integer else float(v.strip())
        except ValueError:
            return None
    return None


def _cursor_shape_ok(cur) -> bool:
    if not isinstance(cur, str) or not cur:
        return False
    try:
        pad = "=" * (-len(cur) % 4)
        data = json.loads(base64.urlsafe_b64decode((cur + pad).encode("ascii")))
    except Exception:
        return False
    if not isinstance(data, dict) or data.get("v") != 1:
        return False
    off = data.get("off", 0)
    return isinstance(off, int) and not isinstance(off, bool) and off >= 0


def _invalid_cursor(tool: str, reason: str) -> InvalidArgument:
    return InvalidArgument(
        tool, "cursor", reason=reason,
        text=(f"Invalid argument: cursor for {tool} was refused ({reason}). "
              "Nothing was returned. Retry without `cursor` to start from the first page, "
              "or pass the next_cursor returned by the same call with the same arguments."))


def _check_events_args(args: dict) -> None:
    since = args.get("since")
    if since not in (None, "") and (not isinstance(since, str) or not events._CURSOR_RE.fullmatch(since)):
        raise InvalidArgument("vinc_events", "since", reason="malformed cursor",
                              text=("Invalid argument: since must be a cursor returned by "
                                    "vinc_events, or 0. Nothing was returned. Omit it to start "
                                    "from now."))
    kinds = args.get("kinds")
    if kinds is not None and (not isinstance(kinds, list)
                              or any(k not in events.KINDS for k in kinds)):
        allowed = ", ".join(events.KINDS)
        raise InvalidArgument("vinc_events", "kinds", reason=f"must be a list of: {allowed}",
                              text=(f"Invalid argument: kinds must be a list of event names "
                                    f"({allowed}). Nothing was returned."))


def _check_seen_args(name: str, args: dict) -> None:
    seen = args.get("seen")
    if seen is None:
        return
    if (not isinstance(seen, list) or len(seen) > SEEN_MAX
            or any(not isinstance(i, str) or not i.strip() or len(i) > SEEN_ID_MAX or "\x1f" in i
                   for i in seen)):
        raise InvalidArgument(
            name, "seen", reason=f"provide at most {SEEN_MAX} exact id strings",
            text=(f"Invalid argument: seen must be an array of at most {SEEN_MAX} nonblank id strings "
                  f"of at most {SEEN_ID_MAX} characters. Nothing was run. Send the ids you already read, "
                  "or leave seen out."))


def _check_runs_args(args: dict) -> None:
    cited = args.get("cited")
    if cited not in (None, "") and (not isinstance(cited, str) or ":" not in cited.strip()):
        raise InvalidArgument("vinc_runs", "cited", reason="needs a type prefix",
                              text=("Invalid argument: cited must be a graph id with its type "
                                    "prefix, such as record:x, decision:x or doc:x. Nothing was "
                                    "returned."))


def _check_run_args(name: str, args: dict) -> None:
    checks = [("model_family", _run_state.model_family)]
    if name == "vinc_run_submit":
        checks += [("host", _run_state.host), ("trace_ref", _run_state.trace_ref)]
    for field, check in checks:
        if args.get(field) is not None:
            _, problem = check(args[field])
            if problem:
                raise InvalidArgument(
                    name, field, reason=problem,
                    text=f"Invalid argument: {problem} for {name}. Nothing was run.")


def _check_community_args(name: str, args: dict) -> None:
    for key in ("action", "payload"):
        if key in args:
            raise InvalidArgument(name, key, reason="not an argument of this tool", text=(
                f"Invalid argument: {name} takes its fields directly; there is no {key} argument. "
                "Nothing was run."))
    if community_tools.is_read(name) and not community.is_space(args.get("space")):
        raise InvalidArgument(name, "space", reason="expected community:<uuid>",
                              text="Invalid argument: an explicit community:<uuid> space is required.")
    client = args.get("client_name")
    if community_tools.is_write(name) and (not isinstance(client, str) or not 1 <= len(client.strip()) <= 120
                                           or not client.isprintable()):
        raise InvalidArgument(name, "client_name", reason="expected 1..120 printable characters",
                              text="Invalid argument: client_name must be 1..120 printable characters.")
    payload = community_tools.payload_of(name, args)
    try:
        json.dumps(payload, allow_nan=False)
    except (ValueError, TypeError):
        raise InvalidArgument(name, "arguments", reason="expected finite JSON values",
                              text="Invalid argument: the arguments must be finite JSON values.") from None
    problem = community.payload_problem(community_tools.action_of(name), payload)
    if problem:
        problem = problem.replace("payload.", "")
        raise InvalidArgument(name, problem.split(" ", 1)[0], reason=problem,
                              text=f"Invalid argument: {problem} for {name}. Nothing was run.")


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def doc_extract_preview_max_bytes() -> int:
    return _env_int("VINC_DOC_EXTRACT_PREVIEW_MAX_BYTES", 65_536)


def doc_extract_preview_per_minute() -> int:
    return _env_int("VINC_DOC_EXTRACT_PREVIEW_PER_MINUTE", 30)


def _check_preview_size(name: str, args: dict) -> None:
    candidates = args.get("candidates")
    if candidates is not None and (not isinstance(candidates, list)
                                   or len(candidates) > DOC_EXTRACT_PREVIEW_MAX_CANDIDATES):
        raise InvalidArgument(
            name, "candidates", reason=f"at most {DOC_EXTRACT_PREVIEW_MAX_CANDIDATES} candidates",
            text=(f"Invalid argument: candidates must be a list of at most "
                  f"{DOC_EXTRACT_PREVIEW_MAX_CANDIDATES} items for {name}. Nothing was run."))
    size = len(json.dumps(args, ensure_ascii=False, default=str).encode("utf-8"))
    limit = doc_extract_preview_max_bytes()
    if size > limit:
        raise InvalidArgument(
            name, "candidates", reason=f"arguments are {size} bytes, over {limit}",
            text=(f"Invalid argument: the arguments of {name} are {size} bytes, over the {limit}-byte "
                  "limit. Nothing was run. Send fewer or shorter candidates."))


def validate_args(name: str, args: dict | None) -> None:
    if name in community.RETIRED_TOOLS:
        raise InvalidArgument(name, "name", reason="retired tool", text=community_tools.retired_message(name))
    tool = _BY_NAME.get(name)
    if tool is None:
        raise KeyError(f"unknown tool: {name}")
    args = args if isinstance(args, dict) else {}
    if name in community_tools.ALL:
        _check_community_args(name, args)
    if name == "vinc_edges":
        node, nodes, rel_type = args.get("node"), args.get("nodes"), args.get("rel_type")
        if node is None and nodes is None:
            if not isinstance(rel_type, str) or not rel_type.strip() or "\x1f" in rel_type:
                raise InvalidArgument(
                    name, "node/nodes", reason="provide one node, 1..100 nodes, or rel_type",
                    text="Invalid argument: provide either node or a nodes array of 1..100 exact ids, "
                         "or rel_type to list TYPED edges across the space.")
        else:
            ids = [node] if node is not None else nodes
            if ((node is not None and nodes is not None) or not isinstance(ids, list)
                    or not 1 <= len(ids) <= 100
                    or any(not isinstance(n, str) or not n.strip() or "\x1f" in n for n in ids)):
                raise InvalidArgument(
                    name, "node/nodes", reason="provide exactly one node or 1..100 ids",
                    text="Invalid argument: provide either node or a nodes array of 1..100 exact ids.")
    if name == "vinc_decide_paths":
        paths = args.get("paths")
        if (not isinstance(paths, list) or not 1 <= len(paths) <= DECIDE_PATHS_MAX
                or any(not isinstance(p, str) or not p.strip() or len(p) > 1024 for p in paths)):
            raise InvalidArgument(
                name, "paths", reason=f"provide 1..{DECIDE_PATHS_MAX} repo:path strings",
                text=(f"Invalid argument: paths must be an array of 1..{DECIDE_PATHS_MAX} "
                      "nonempty repo:path strings. Nothing was run. Split a longer list."))
    if name in SEEN_TOOLS:
        _check_seen_args(name, args)
    if name == "vinc_events":
        _check_events_args(args)
    if name == "vinc_runs":
        _check_runs_args(args)
    if name in ("vinc_run_start", "vinc_run_submit"):
        _check_run_args(name, args)
    if name == "vinc_doc_extract_preview":
        _check_preview_size(name, args)
    if name == "vinc_topic_nodes":
        topic = args.get("topic")
        unfiled = args.get("unfiled")
        if unfiled is not None and not isinstance(unfiled, bool):
            raise InvalidArgument(
                name, "unfiled", reason="must be a boolean",
                text="Invalid argument: unfiled must be true or false. Nothing was run.")
        if unfiled and topic not in (None, ""):
            raise InvalidArgument(
                name, "topic", reason="topic and unfiled together",
                text=("Invalid argument: pass either topic or unfiled:true, not both. "
                      "Nothing was run."))
        if not unfiled and topic in (None, ""):
            raise InvalidArgument(
                name, "topic", reason="missing required argument",
                text=("Invalid argument: topic is required for vinc_topic_nodes and was not given. "
                      "Nothing was run. Retry with topic set, or with unfiled:true for the nodes "
                      "with no topic."))
        if topic not in (None, ""):
            if not isinstance(topic, str) or "\x1f" in topic:
                raise InvalidArgument(
                    name, "topic", reason="must be a topic path string",
                    text="Invalid argument: topic must be a topic path string. Nothing was run.")
            norm = "/".join(p.strip() for p in topic.split("/") if p.strip())
            if not norm or norm == "(none)":
                raise InvalidArgument(
                    name, "topic", reason="must be a non-empty topic path",
                    text=("Invalid argument: topic must be a non-empty topic path (not '(none)'). "
                          "Nothing was run. Use unfiled:true for the nodes with no topic."))
    sch = tool["inputSchema"]
    props = sch.get("properties") or {}
    for req in sch.get("required", []):
        if args.get(req) in (None, ""):
            raise InvalidArgument(
                name, req, reason="missing required argument",
                text=(f"Invalid argument: {req} is required for {name} and was not given. "
                      f"Nothing was run. Retry with {req} set."))
    for key, spec in props.items():
        v = args.get(key)
        if v is None:
            continue
        typ = spec.get("type")
        if typ in ("integer", "number") and ("minimum" in spec or "maximum" in spec):
            lo, hi = spec.get("minimum"), spec.get("maximum")
            n = _as_number(v, typ == "integer")
            if n is None:
                kind = "an integer" if typ == "integer" else "a number"
                raise InvalidArgument(
                    name, key, value=v, minimum=lo, maximum=hi,
                    text=(f"Invalid argument: {key}={v!r} is not {kind} for {name}. "
                          f"Nothing was run. Retry with {key} between {lo} and {hi}."))
            if (lo is not None and n < lo) or (hi is not None and n > hi):
                more = (", and continue with next_cursor for more"
                        if key == "limit" and "cursor" in props else "")
                raise InvalidArgument(
                    name, key, value=v, minimum=lo, maximum=hi,
                    text=(f"Invalid argument: {key}={v} is outside {lo}..{hi} for {name}. "
                          f"Nothing was run. Retry with {key} between {lo} and {hi}{more}."))
        elif typ == "array" and (spec.get("items") or {}).get("enum") and (
                not isinstance(v, list) or any(x not in spec["items"]["enum"] for x in v)):
            allowed = ", ".join(spec["items"]["enum"])
            raise InvalidArgument(
                name, key, reason=f"must be a list of: {allowed}",
                text=(f"Invalid argument: {key} must be a list of: {allowed}. "
                      f"Nothing was run."))
        elif (typ == "string" and spec.get("enum") and v not in spec["enum"]
              and name not in community_tools.ALL):
            allowed = ", ".join(spec["enum"])
            raise InvalidArgument(
                name, key, reason=f"must be one of: {allowed}",
                text=(f"Invalid argument: {key}={v!r} is not accepted by {name}. "
                      f"Nothing was run. Retry with {key} set to one of: {allowed}."))
    if "cursor" in props and args.get("cursor") not in (None, "") and name not in community_tools.ALL \
            and not _cursor_shape_ok(args["cursor"]):
        raise _invalid_cursor(name, "malformed cursor")


def call(name: str, args: dict | None, bridge: Bridge,
         forced_owner: str | None = None,
         entitlements: dict | None = None,
         hub: bool = False, community_write=None, community_read=None, *, ctx=None) -> dict:
    if ctx is not None:
        if any(v is not None for v in (forced_owner, entitlements, community_write, community_read)):
            raise TypeError("pass ctx or the separate keywords, not both")
        forced_owner, entitlements = ctx.forced_owner, ctx.entitlements
        community_write, community_read = ctx.community_write, ctx.community_read
    tool = _BY_NAME.get(name)
    if tool is None:
        raise KeyError(f"unknown tool: {name}")
    effective_owner = forced_owner or (args or {}).get("owner") or getattr(bridge, "owner", None)
    if (effective_owner and effective_owner.startswith("community:")
            and tool_tier(name) != "viewer" and not community_tools.is_write(name)):
        raise PermissionError("community mutations must go through account revisions")
    args = dict(args or {})
    target = (args.pop("target", None) or "local").lower()
    space = args.pop("space", None)
    if not hub:
        if target != "local":
            raise ValueError(
                "this computer is in local mode, so this connector reads only the local store. "
                "To reach your account graph, switch the Vinc app to account mode and restart "
                "this AI host.")
        if space:
            raise ValueError(
                "local mode has no spaces: spaces live on your account graph. Switch the Vinc "
                "app to account mode and restart this AI host to use them.")
        if args.get("url"):
            from . import viewurl
            at = viewurl.space_of(str(args["url"]))
            if at and at != viewurl.LOCAL:
                raise ValueError(
                    f"that address was copied from your account graph (space {at}), and "
                    "this computer is in local mode: switch the Vinc app to account mode "
                    "and restart this AI host to read it where it lives.")
    elif target != "local":
        raise ValueError(
            "target is not available on this server: this endpoint IS the remote "
            "graph. Drop the target argument.")
    if forced_owner:
        args["owner"] = forced_owner
    args = guards.strip_client_authority(
        args, decided=("owner",) if forced_owner else ("owner", "debug"))
    if entitlements and name in CAPPED_TOOLS:
        args["_entitlements"] = dict(entitlements)
    args.pop("_principal", None)
    if name == "vinc_whoami" and ctx is not None and isinstance(ctx.caller, dict):
        args["_principal"] = ctx.caller.get("principal")
        args["_caller"] = dict(ctx.caller)
    if name == "vinc_ingest" and ctx is not None and isinstance(ctx.caller, dict):
        args["_caller"] = dict(ctx.caller)
    if name == "vinc_run_submit" and args.get("owner_close") not in (None, False):
        caller = ctx.caller if ctx is not None else None
        args["_caller"] = dict(caller) if isinstance(caller, dict) else None
    if community_tools.is_read(name) and hub:
        args["space"] = space
    if community_tools.is_write(name) and community_write is not None:
        out = community_write(community_tools.backend_args(name, args))
    elif community_tools.is_read(name) and community_read is not None:
        out = community_read({**community_tools.backend_args(name, args),
                              **({"space": space} if hub else {})})
    else:
        out = tool["run"](args, bridge)
    if args.get("cursor") and isinstance(out, dict):
        err = str(out.get("error") or "")
        if err.startswith("invalid_cursor"):
            reason = ("cursor does not belong to this query" if "different" in err
                      else "malformed cursor")
            raise _invalid_cursor(name, reason)
    return _stamp_identity(name, out, hub)


def tool_tier(name: str) -> str:
    if name in _TIERS:
        return _TIERS[name]
    a = _ANNOTATIONS.get(name)
    if not a:
        return "admin"
    if a.get("destructiveHint"):
        return "admin"
    if a.get("readOnlyHint"):
        return "viewer"
    return "editor"


_TIER_ORDER = {"viewer": 0, "editor": 1, "admin": 2}


def role_allows(role: str, tool: str) -> bool:
    have = _TIER_ORDER.get((role or "").strip())
    need = _TIER_ORDER[tool_tier(tool)]
    return have is not None and have >= need


_IDENTITY_TOOLS = frozenset({"vinc_conventions", "vinc_ingest", "vinc_doc_put"})


def _stamp_identity(name: str, out: dict, hub: bool = False) -> dict:
    if not hub and name in _IDENTITY_TOOLS and isinstance(out, dict):
        out["target"] = "local"
    return out
