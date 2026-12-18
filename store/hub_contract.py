from __future__ import annotations

DECIDE_PATHS_MAX = 200

EVENT_KINDS = ("role.reading_changed", "run.citation_superseded", "role.lesson_added",
               "run.waiting", "run.answered", "run.person_required", "run.blocked",
               "decision.recorded")
EVENT_RESERVED: tuple[str, ...] = ()

ROLE_TOPICS = ("agent", "vinc/agent")
ROLE_DOMAIN = ROLE_TOPICS[0]
ROLE_ID_PREFIX = "concept:agent-"
ROLE_ROSTER_CONCEPT = "concept:agent-orchestration"
ROLE_DEFAULTS_CONCEPT = "concept:agent-defaults"
ROLE_HOST_PREFIX = "concept:agent-host-"
ROLE_POLICY_KEYS = ("output_kind", "act_policy", "budget", "capabilities", "tool_servers")
PROCEDURE_STEP_CHARS = 200
SHELL_STEPS_BYTES = 3000
