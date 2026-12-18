from __future__ import annotations

import os
import re
from typing import Mapping

VOCABULARY_VERSION = "1"

CAPABILITIES: Mapping[str, str] = {
    "vinc.read": "read the Vinc graph: search, brief, nodes, documents",
    "vinc.write": "write to the Vinc graph: ingest, documents, records",
    "vinc.delete": "delete or merge in the Vinc graph",
    "vinc.community.write": "write in a public community: posts, pages, reactions, reports, shares and agent imports",
    "vinc.community.moderate": "moderate a public community: lock, remove, restore, retire, reports, operators, topics and settings",
    "github.repo.read": "read files, commits, branches, tags, releases and repository metadata",
    "github.issue.read": "read and search issues",
    "github.pr.read": "read and search pull requests",
    "github.actions.read": "read workflow runs, jobs and their logs",
    "github.issue.write": "open, edit or comment on issues",
    "github.pr.write": "open, edit, review or comment on pull requests",
    "github.pr.merge": "merge a pull request or turn on auto-merge",
    "github.repo.write": "push commits, create or delete files and branches, create repositories",
    "github.actions.run": "trigger or rerun a workflow",
    "linear.read": "read issues, projects, documents and comments",
    "linear.issue.write": "create or update issues",
    "linear.comment.write": "create, edit or delete comments",
    "linear.project.write": "create or update projects, documents and milestones",
    "slack.read": "read channels, threads and users",
    "slack.message.send": "post a message, a reply or a reaction",
    "fs.read": "read files and list directories",
    "fs.write": "write, edit, move files or create directories",
    "shell.exec": "run a shell command",
    "agent.delegate": "start or hand work to another agent",
}

FAMILIES = tuple(sorted({cap.split(".", 1)[0] for cap in CAPABILITIES}))

_GITHUB_REPO_READ = ("get_file_contents", "search_code", "search_repositories", "search_users",
                     "list_branches", "list_commits", "get_commit", "list_tags", "get_tag",
                     "list_releases", "get_latest_release", "get_release_by_tag", "get_me",
                     "get_label", "list_repository_collaborators")

SERVER_MAPS: Mapping[str, Mapping[str, str]] = {
    "github": {
        **{name: "github.repo.read" for name in _GITHUB_REPO_READ},
        **{name: "github.issue.read" for name in ("list_issues", "search_issues", "issue_read",
                                                   "list_issue_types")},
        **{name: "github.pr.read" for name in ("list_pull_requests", "search_pull_requests",
                                                "pull_request_read")},
        **{name: "github.actions.read" for name in ("actions_list", "actions_get",
                                                     "get_job_logs")},
        **{name: "github.issue.write" for name in ("issue_write", "add_issue_comment",
                                                    "sub_issue_write", "update_issue_comment")},
        **{name: "github.pr.write" for name in (
            "create_pull_request", "update_pull_request", "pull_request_review_write",
            "add_comment_to_pending_review", "add_reply_to_pull_request_comment",
            "request_copilot_review", "update_pull_request_branch", "resolve_review_thread",
            "unresolve_review_thread")},
        **{name: "github.pr.merge" for name in ("merge_pull_request", "enable_pr_auto_merge")},
        **{name: "github.repo.write" for name in ("create_or_update_file", "push_files",
                                                   "create_branch", "delete_file",
                                                   "fork_repository", "create_repository")},
        "actions_run_trigger": "github.actions.run",
    },
    "linear": {
        **{name: "linear.read" for name in (
            "list_issues", "get_issue", "list_comments", "list_projects", "get_project",
            "list_teams", "get_team", "list_users", "get_user", "list_documents", "get_document",
            "list_issue_labels", "list_issue_statuses", "list_cycles", "list_milestones",
            "search_documentation")},
        "save_issue": "linear.issue.write",
        **{name: "linear.comment.write" for name in ("save_comment", "delete_comment")},
        **{name: "linear.project.write" for name in ("save_project", "save_document",
                                                      "save_milestone")},
    },
    "slack": {
        **{name: "slack.read" for name in ("slack_list_channels", "slack_get_channel_history",
                                            "slack_get_thread_replies", "slack_get_users",
                                            "slack_get_user_profile")},
        **{name: "slack.message.send" for name in ("slack_post_message", "slack_reply_to_thread",
                                                    "slack_add_reaction")},
    },
    "filesystem": {
        **{name: "fs.read" for name in ("read_file", "read_text_file", "read_media_file",
                                         "read_multiple_files", "list_directory",
                                         "list_directory_with_sizes", "directory_tree",
                                         "search_files", "get_file_info",
                                         "list_allowed_directories")},
        **{name: "fs.write" for name in ("write_file", "edit_file", "create_directory",
                                          "move_file")},
    },
}

BUILTIN_MAP: Mapping[str, str] = {
    "Read": "fs.read", "Glob": "fs.read", "Grep": "fs.read",
    "Write": "fs.write", "Edit": "fs.write", "NotebookEdit": "fs.write",
    "Bash": "shell.exec", "shell": "shell.exec", "run_shell_command": "shell.exec",
    "execute_command": "shell.exec",
}


def _unambiguous() -> dict[str, str]:
    seen: dict[str, set[str]] = {}
    for table in SERVER_MAPS.values():
        for name, cap in table.items():
            seen.setdefault(name, set()).add(cap)
    out = {name: next(iter(caps)) for name, caps in seen.items() if len(caps) == 1}
    out.update(BUILTIN_MAP)
    return out


BARE_MAP: Mapping[str, str] = _unambiguous()


SERVER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
TOOL_SERVERS_MAX = 32
TOOL_SERVERS_ENV = "VINC_TOOL_SERVERS"


def parse_tool_servers(value) -> dict[str, str] | None:
    if not isinstance(value, Mapping) or len(value) > TOOL_SERVERS_MAX:
        return None
    out: dict[str, str] = {}
    for name, known in value.items():
        if (not isinstance(name, str) or not SERVER_NAME.fullmatch(name)
                or not isinstance(known, str) or known not in SERVER_MAPS):
            return None
        out[name.lower()] = known
    return out


def env_tool_servers() -> dict[str, str]:
    raw = os.environ.get(TOOL_SERVERS_ENV, "").strip()
    if not raw:
        return {}
    pairs = {}
    for item in raw.split(","):
        name, sep, known = item.strip().partition("=")
        if not sep:
            raise ValueError(item)
        pairs[name.strip()] = known.strip()
    got = parse_tool_servers(pairs)
    if got is None:
        raise ValueError(raw)
    return got


def default_capability(tool_name: str | None,
                       servers: Mapping[str, str] | None = None) -> str | None:
    if not isinstance(tool_name, str) or not tool_name:
        return None
    if tool_name.startswith("mcp__"):
        server, sep, name = tool_name[len("mcp__"):].partition("__")
        if sep:
            server = server.lower()
            return SERVER_MAPS.get((servers or {}).get(server, server), {}).get(name)
    return BARE_MAP.get(tool_name)


def is_known(capability_id: str) -> bool:
    if capability_id.endswith(".*"):
        stem = capability_id[:-2] + "."
        return any(cap.startswith(stem) for cap in CAPABILITIES)
    return capability_id in CAPABILITIES
