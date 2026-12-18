# -*- coding: utf-8 -*-
from __future__ import annotations

from .encoding import serialize_result  # noqa: F401
from .roles_render import (TOPICS, DOMAIN, ID_PREFIX, ROSTER_CONCEPT, is_role_id, adapter_for, disallowed, notes, effort, DEFAULT_HOST,
                           _field, _enforced, _servers, _agent_layer, _builtins, _note_lines,  # noqa: F401
                           _order, _NOTE, _LABEL_PREFIX, works_with, build_payload, _bullets,
                           _gate_bullets, POLICY_KEYS, _policy_sections,
                           _enforced_budget, _budget_lines, SURFACE_FROM_PROCEDURE, _surface_lines,
                           _procedure_lines, _step_blocks, _tier_rung, render_shell, stamp_source, SOURCE_STAMP, _SOURCE_AFTER, render_community_export, render_codex, host_file_fields, _toml, render_cursor, cursor_front, render_antigravity, _yaml, _YAML_RAW,
                           AGENTS_MD_ROUTER_MAX_BYTES, _router_cell, _router_rows, render_agents_md_router,
                           ROLE_EXPORT_FORMATS, MCP_URL, SHARE_PACK_VERSION, _Fixed, _export_body,
                           _REASONS, _nest, _fragment_lines, _host_enforcement, _mcp_url, _mcp_entries, _tail, _BOUNDARY,
                           _fence, space_of, _node_call, _header, _unapplied_limits, HEADINGS, JOB_HEADINGS,
                           headings, _GATE_LIMITS, _surface_text, _flat, advisory_lines, _one_line,
                           review_block_lines, _step_text)
from .roles_contract import (_owner_of, CONTRACT_FIELDS, _PIN_HASH, CONTRACT_CAP, contract_hash,  # noqa: F401
                             _pin_error, contract, render_role_export, render_team_export, step_entries, _fit_steps, _SHORT_RENDERED, _grokbot_role)
from .roles_mcp import (SKILLS_EXTENSION, SKILL_PAGE, _SKILL_URI, skill_uri, _skill_slug, _frontmatter,  # noqa: F401
                        _skill_file, _skill_entry, _skill_page, list_skills, get_skill,
                        list_skill_resources, read_skill_resource, PROMPT_ARGUMENTS, _FOCUS_ITEMS,
                        _LOOKS_LIKE_ID, list_prompts, discover_roles, get_prompt, _focus_block,
                        _degraded_note)
