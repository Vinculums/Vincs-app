from __future__ import annotations

import fnmatch
import re
from typing import Mapping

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

_COMMUNITY_READ = ("vinc_community_feed", "vinc_community_post", "vinc_community_topics",
                   "vinc_community_agent_list", "vinc_community_agent_detail", "vinc_community_agent_export",
                   "vinc_community_preview_agent_import", "vinc_community_get_agent_import_result")
_COMMUNITY_WRITE = ("vinc_community_post_create", "vinc_community_post_reply", "vinc_community_page_save",
                    "vinc_community_page_revert", "vinc_community_social_edit", "vinc_community_react",
                    "vinc_community_report", "vinc_community_share_create",
                    "vinc_community_share_version", "vinc_community_share_withdraw",
                    "vinc_community_pack_share", "vinc_community_pack_withdraw", "vinc_community_import_agent",
                    "vinc_community_import_agent_replacing_role")
_COMMUNITY_MODERATE = ("vinc_community_moderate_lock", "vinc_community_moderate_unlock",
                       "vinc_community_moderate_remove", "vinc_community_moderate_restore",
                       "vinc_community_moderate_retire", "vinc_community_appoint_operator",
                       "vinc_community_resolve_report", "vinc_community_community_edit",
                       "vinc_community_topic_save", "vinc_community_share_remove",
                       "vinc_community_share_restore")
_VINC_READ = (*_COMMUNITY_READ, "vinc_search", "vinc_role", "vinc_role_export", "vinc_role_check",
              "vinc_procedure", "vinc_policy",
              "vinc_node", "vinc_brief", "vinc_recall", "vinc_graph", "vinc_decide", "vinc_domains",
              "vinc_topic_nodes", "vinc_tokens_export",
              "vinc_suggest_ties", "vinc_neighbors", "vinc_edges", "vinc_path", "vinc_merge_candidates",
              "vinc_merge_rejections", "vinc_diagnose", "vinc_conventions", "vinc_whoami", "vinc_doc_get",
              "vinc_doc_list", "vinc_operation_status", "vinc_decide_paths", "vinc_events", "vinc_runs",
              "vinc_eval_cards", "search", "fetch")
_VINC_WRITE = ("vinc_merge_reject", "vinc_ingest", "vinc_ingest_rows", "vinc_tokens_import", "vinc_doc_put",
               "vinc_doc_extract", "vinc_doc_extract_preview", "vinc_doc_extract_apply", "vinc_run_start",
               "vinc_run_submit")
_VINC_DELETE = ("vinc_delete", "vinc_delete_edge", "vinc_merge_nodes", "vinc_doc_delete")

VINC_MAP: Mapping[str, tuple[str, ...]] = {
    **{name: ("vinc.read",) for name in _VINC_READ},
    **{name: ("vinc.write",) for name in _VINC_WRITE},
    **{name: ("vinc.write", "vinc.community.write") for name in _COMMUNITY_WRITE},
    **{name: ("vinc.write", "vinc.community.write", "vinc.community.moderate")
       for name in _COMMUNITY_MODERATE},
    **{name: ("vinc.delete",) for name in _VINC_DELETE},
}

VINC_TOOL = re.compile(r"vinc_[a-z0-9_]+")

BUILTIN_MAP: Mapping[str, str] = {
    "Read": "fs.read", "Glob": "fs.read", "Grep": "fs.read",
    "Write": "fs.write", "Edit": "fs.write", "NotebookEdit": "fs.write",
    "Bash": "shell.exec", "shell": "shell.exec", "run_shell_command": "shell.exec",
    "execute_command": "shell.exec",
}


CAPABILITY_PATTERN = re.compile(r"[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*(?:\.\*)?")


SERVER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
TOOL_SERVERS_MAX = 32


def vinc_servers(names=None, default=()) -> tuple[str, ...] | None:
    if names is None or names == "" or names == []:
        return tuple(default)
    if isinstance(names, str):
        names = [n.strip() for n in names.split(",")]
    if (not isinstance(names, (list, tuple)) or len(names) > TOOL_SERVERS_MAX
            or not all(isinstance(n, str) and SERVER_NAME.fullmatch(n) for n in names)):
        return None
    return tuple(dict.fromkeys(names))


def host_servers(props: dict) -> dict[str, list[str]]:
    raw = props.get("tool_servers") if isinstance(props, dict) else None
    ok = (isinstance(raw, dict) and len(raw) <= TOOL_SERVERS_MAX
          and all(isinstance(k, str) and SERVER_NAME.fullmatch(k) and v in SERVER_MAPS
                  for k, v in raw.items()))
    aliases = {k.lower(): v for k, v in raw.items()} if ok else {}
    return {known: [known] + sorted(a for a, v in aliases.items() if v == known and a != known)
            for known in SERVER_MAPS}


def capability_verdict(capabilities, capability_id: str) -> str | None:
    caps = capabilities if isinstance(capabilities, dict) else {}
    for verdict in ("deny", "approve", "allow"):
        for pattern in caps.get(verdict) or []:
            if not isinstance(pattern, str):
                continue
            if capability_id == pattern or (pattern.endswith(".*") and fnmatch.fnmatchcase(
                    capability_id, pattern[:-2] + ".*")):
                return verdict
    return None


def _closed(capabilities, capability_id: str) -> str | None:
    verdict = capability_verdict(capabilities, capability_id)
    if verdict in ("deny", "approve"):
        return verdict
    caps = capabilities if isinstance(capabilities, dict) else {}
    if caps.get("allow") and verdict != "allow":
        return "outside_allow"
    return None


def blocked_tools(capabilities, builtins: Mapping | None = None, other: Mapping | None = None) -> dict:
    reasons: dict[str, str] = {}
    servers: dict[str, list[str]] = {}
    for server in sorted(SERVER_MAPS):
        names = []
        for name in sorted(SERVER_MAPS[server]):
            cap = SERVER_MAPS[server][name]
            why = _closed(capabilities, cap)
            if why:
                reasons[cap] = why
                names.append(name)
        if names:
            servers[server] = names
    for cap in [*dict.fromkeys(BUILTIN_MAP.values()), *(builtins or {})]:
        why = _closed(capabilities, cap)
        if why:
            reasons[cap] = why
    closed_builtins = [name for cap, names in (builtins or {}).items() if _closed(capabilities, cap)
                       for name in names]
    other_names = sorted(name for cap, names in (other or {}).items()
                         if _closed(capabilities, cap) for name in names)
    vinc = []
    for name in sorted(VINC_MAP):
        closed = False
        for cap in VINC_MAP[name]:
            verdict = capability_verdict(capabilities, cap)
            if verdict in ("deny", "approve"):
                reasons[cap] = verdict
                closed = True
        if closed:
            vinc.append(name)
    return {"capabilities": dict(sorted(reasons.items())), "servers": servers, "vinc": vinc,
            "builtins": closed_builtins, "other_builtins": other_names}


def _bare_server(name: str) -> str | None:
    if not name or name.startswith("mcp__") or not name[:1].islower():
        return None
    if VINC_TOOL.fullmatch(name) or name in VINC_MAP:
        return "vinc"
    owners = [server for server, table in SERVER_MAPS.items() if name in table]
    return owners[0] if len(owners) == 1 else None


def unqualified(props: dict) -> list[str]:
    own = [str(t) for t in props.get("disallowed_tools") or []] if isinstance(props, dict) else []
    return list(dict.fromkeys(t for t in own if t and not t.startswith("mcp__") and t[:1].islower()
                              and _bare_server(t) is None))


def host_disallowed(props: dict, *, builtins: Mapping, vinc_hosts, mcp_name: str) -> list[str]:
    hosts = host_servers(props)

    def named(server: str, tool: str) -> str:
        return mcp_name.replace("{server}", server).replace("{tool}", tool)
    out: list[str] = []
    for tool in (str(t) for t in props.get("disallowed_tools") or []):
        server = _bare_server(tool)
        if server is None:
            out.append(tool)
        else:
            out += [named(host, tool) for host in (vinc_hosts if server == "vinc" else hosts[server])]
    if isinstance(props.get("capabilities"), dict):
        got = blocked_tools(props["capabilities"], builtins)
        out += got["builtins"] + [named(host, name) for server, names in got["servers"].items()
                                  for host in hosts[server] for name in names]
        out += [named(host, name) for host in vinc_hosts for name in got["vinc"]]
    return list(dict.fromkeys(out))


def unenforced(capabilities) -> list[str]:
    caps = capabilities if isinstance(capabilities, dict) else {}
    known = ({cap for table in SERVER_MAPS.values() for cap in table.values()} | set(BUILTIN_MAP.values())
             | {cap for caps_ in VINC_MAP.values() for cap in caps_})
    listed = [p for key in ("deny", "approve") if isinstance(caps.get(key), list) for p in caps[key]]
    return sorted({p for p in listed if isinstance(p, str) and CAPABILITY_PATTERN.fullmatch(p)
                   and not any(capability_verdict({"deny": [p]}, cap) for cap in known)})
