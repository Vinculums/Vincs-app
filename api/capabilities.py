from __future__ import annotations

import re

VOCABULARY_VERSION = "1"

CAPABILITIES = frozenset({
    "vinc.read", "vinc.write", "vinc.delete",
    "vinc.community.write", "vinc.community.moderate",
    "github.repo.read", "github.issue.read", "github.pr.read", "github.actions.read",
    "github.issue.write", "github.pr.write", "github.pr.merge", "github.repo.write",
    "github.actions.run",
    "linear.read", "linear.issue.write", "linear.comment.write", "linear.project.write",
    "slack.read", "slack.message.send",
    "fs.read", "fs.write",
    "shell.exec",
    "agent.delegate",
})

FAMILIES = tuple(sorted({cap.split(".", 1)[0] for cap in CAPABILITIES}))

TOOL_SERVERS = ("filesystem", "github", "linear", "slack")
SERVER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
TOOL_SERVERS_MAX = 32


def tool_servers_ok(value: object) -> bool:
    return (isinstance(value, dict) and len(value) <= TOOL_SERVERS_MAX
            and all(isinstance(k, str) and SERVER_NAME.fullmatch(k) and v in TOOL_SERVERS
                    for k, v in value.items()))


def is_known(capability_id: str) -> bool:
    if capability_id.endswith(".*"):
        stem = capability_id[:-2] + "."
        return any(cap.startswith(stem) for cap in CAPABILITIES)
    return capability_id in CAPABILITIES


def unknown_in_families(ids) -> list[str]:
    return sorted({c for c in ids if isinstance(c, str) and c.split(".", 1)[0] in FAMILIES
                   and not is_known(c)})
