# -*- coding: utf-8 -*-
from __future__ import annotations

import re

from . import guards

_CAPPED_PROXY_OPS = ("import-graph", "import-preview", "ingest-fragment", "ingest-pack")

_PROXY_OPS: dict[str, tuple[str, str | None]] = {
    "view": ("GET", "/view"), "ledger": ("GET", "/ledger"), "graph": ("GET", "/graph"),
    "recall": ("GET", "/recall"), "search": ("GET", "/search"), "brief": ("GET", "/brief"),
    "coupling": ("GET", "/coupling"), "suggest-ties": ("GET", "/suggest-ties"),
    "decide": ("GET", "/decide"), "domains": ("GET", "/domains"),
    "promote-candidates": ("GET", "/promote-candidates"),
    "learner": ("GET", "/learner"), "share": ("GET", "/share"),
    "doc": ("GET", "/doc"), "docs": ("GET", "/docs"),
    "doc-highlights": ("GET", "/doc/highlights"),
    "doc-context": ("GET", "/doc/context"),
    "node": ("GET", "/node"), "node-context": ("GET", "/node-context"),
    "operation-status": ("GET", "/operation-status"),
    "node-edges": ("GET", "/node-edges"),
    "roles": ("GET", "/roles"),
    "role-export": ("GET", "/roles/export"),
    "role-hosts": ("GET", "/roles/hosts"),
    "role-rules": ("GET", "/roles/rules"),
    "role-check": ("POST", "/roles/check"),
    "policies": ("GET", "/policies"),
    "eval-cards": ("GET", "/eval-cards"),
    "agent-writes": ("GET", "/agent-writes"),
    "community-agent-export": ("POST", "/community-agent/export"),
    "community-pack-inspect": ("POST", "/community-pack/inspect"),
    "community-agent-import-preview": ("POST", "/community-agent/import-preview"),
    "community-agent-import": ("POST", "/community-agent/import"),
    "community-agent-import-result": ("GET", "/community-agent/import-result"),
    "edge-context": ("GET", "/edge-context"),
    "ledger-drilldown": ("GET", "/ledger-drilldown"),
    "docs-in-range": ("GET", "/docs-in-range"),
    "nav-tree": ("GET", "/nav-tree"),
    "changes": ("GET", "/changes"),
    "graph-roots": ("GET", "/graph/roots"),
    "conventions": ("GET", "/conventions"),
    "templates": ("GET", "/templates"),
    "job": ("GET", None),
    "pin": ("POST", "/pin"), "tag": ("POST", "/tag"), "touch": ("POST", "/touch"),
    "activate": ("POST", "/activate"),
    "import-graph": ("POST", "/import/graph"),
    "import-preview": ("POST", "/import/preview"),
    "ingest-fragment": ("POST", "/ingest/fragment"),
    "ingest-pack": ("POST", "/ingest/pack"),
    "delete": ("POST", "/delete"), "delete-edge": ("POST", "/delete-edge"),
    "merge-nodes": ("POST", "/merge-nodes"),
    "doc-put": ("POST", "/doc/put"),
    "topic-description": ("POST", "/topic-description"),
    "conventions-build": ("POST", "/conventions/build"),
    "template-apply": ("POST", "/template/apply"),
    "doc-put-file": ("POST", "/doc/put-file"),
    "doc-extract": ("POST", "/doc/extract"),
    "doc-reembed": ("POST", "/doc/reembed"),
    "evidence-backfill": ("POST", "/evidence/backfill"),
    "doc-delete": ("POST", "/doc/delete"),
    "domain-rename": ("POST", "/domain/rename"),
    "types": ("GET", "/types"),
    "types-export": ("GET", "/types/export"),
    "types-reason": ("POST", "/types/reason"),
    "types-reason-report": ("GET", "/types/reason"),
    "types-ratify": ("POST", "/types/ratify"),
    "types-reject": ("POST", "/types/reject"),
    "types-rename": ("POST", "/types/rename"),
    "types-review": ("GET", "/types/review"),
    "types-merge": ("POST", "/types/merge"),
    "types-unmerge": ("POST", "/types/unmerge"),
}
_TYPE_OPS = frozenset({"types", "types-ratify", "types-reject", "types-rename", "types-review", "types-merge",
                       "types-unmerge"})
_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

_COMMUNITY_PROJECTOR_SUB = "account:community-projector"
_COMMUNITY_READ_OPS = frozenset({
    "view", "ledger", "graph", "recall", "search", "brief", "coupling", "suggest-ties",
    "decide", "domains", "promote-candidates", "learner", "share", "doc", "docs",
    "doc-highlights", "doc-context", "node", "node-context", "node-edges", "roles",
    "edge-context", "ledger-drilldown", "docs-in-range", "nav-tree", "changes",
    "graph-roots", "conventions",
    "community-agent-export",
    "community-pack-inspect",
})
_COMMUNITY_PROJECT_OPS = frozenset({
    "ingest-fragment", "doc-put", "conventions-build", "delete", "doc-delete", "delete-edge",
})
_COMMUNITY_PAGE_NODE_RE = re.compile(r"(?:concept|episode|record|decision):[a-z0-9][a-z0-9-]{0,79}")
_COMMUNITY_WIKI_RELS = frozenset({
    "relates_to", "related_to", "prerequisite_of", "derives_from", "inherits_from",
})
_COMMUNITY_OBJECT_UUID = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_COMMUNITY_SOCIAL_NODE_RE = re.compile(r"episode:(?:talk|lounge)-" + _COMMUNITY_OBJECT_UUID)
_COMMUNITY_SOCIAL_DOC_RE = re.compile(
    r"(?:talk|lounge)\." + _COMMUNITY_OBJECT_UUID +
    r"(?:\.comment\." + _COMMUNITY_OBJECT_UUID + r")?")
_COMMUNITY_AGENT_NODE_RE = re.compile(r"concept:agentv-" + _COMMUNITY_OBJECT_UUID + r"-[1-9][0-9]{0,15}")
_COMMUNITY_AGENT_DOC_RE = re.compile(r"agent\.(" + _COMMUNITY_OBJECT_UUID + r")\." + _COMMUNITY_OBJECT_UUID + r"\.[1-9][0-9]{0,15}")
_COMMUNITY_PACK_NODE_RE = re.compile(r"concept:pack-" + _COMMUNITY_OBJECT_UUID)
_COMMUNITY_PACK_DOC_RE = re.compile(r"pack\.(" + _COMMUNITY_OBJECT_UUID + r")\." + _COMMUNITY_OBJECT_UUID)


def _community_page_node(node) -> bool:
    return (isinstance(node, str) and bool(_COMMUNITY_PAGE_NODE_RE.fullmatch(node))
            and not node.endswith("-") and "--" not in node
            and not _COMMUNITY_SOCIAL_NODE_RE.fullmatch(node))


_EDITOR_OPS = frozenset({
    "pin", "tag", "touch", "activate",
    "import-graph", "import-preview", "ingest-fragment", "ingest-pack",
    "doc-put", "doc-put-file", "doc-extract", "doc-reembed",
    "topic-description",
    "evidence-backfill", "conventions-build", "template-apply",
})
_PURE_POST_OPS = frozenset({"community-agent-export", "community-agent-import-preview", "community-pack-inspect",
                            "role-check"})
_TEAM_REFUSED_OPS = frozenset(
    op for op in _PROXY_OPS if op.startswith("community-agent-") or op == "community-pack-inspect")
_ADMIN_OPS = frozenset({
    "delete", "delete-edge", "merge-nodes", "doc-delete", "domain-rename", "notifications",
    "types-ratify", "types-reject", "types-rename", "types-merge", "types-unmerge", "types-reason",
})
_ACCOUNT_ONLY_OPS = frozenset({"notifications"})
_TEAM_ROLES = ("viewer", "editor", "admin")


def _role_allows(role: str, op: str) -> bool:
    if role not in _TEAM_ROLES or op in _TEAM_REFUSED_OPS:
        return False
    if op in _ADMIN_OPS:
        return role == "admin"
    if op in _EDITOR_OPS:
        return role in ("editor", "admin")
    return op in _PROXY_OPS


def team_role_tiers() -> dict[str, frozenset[str]]:
    viewer = frozenset(_PROXY_OPS) - _EDITOR_OPS - _ADMIN_OPS - _TEAM_REFUSED_OPS
    return {"viewer": viewer, "editor": _EDITOR_OPS, "admin": _ADMIN_OPS}


def proxy_op(app, op: str, args: dict | None, owner: str, *, actor: str,
             plan: str | None = None, host_admin: bool = False, via: str | None = None,
             ratify_origin: str | None = None) -> dict:
    route = _PROXY_OPS.get(op)
    if route is None:
        raise ValueError(f"unsupported proxy op: {op!r}")
    method, path = route
    args = guards.strip_client_authority(dict(args or {}))

    if op in ("ingest-fragment", "ingest-pack"):
        pack = args.get("pack") if isinstance(args.get("pack"), dict) else {}
        frag = pack.get("fragment") if isinstance(pack.get("fragment"), dict) else {}
        blocked = guards.run_state_writes(args.get("nodes")) + guards.run_state_writes(frag.get("nodes"))
        if blocked:
            return {"kind": "ingest", "executed": False, "error": "run_state_protected",
                    "nodes": blocked, "note": "Refused: a run record's protocol state changes "
                    "only through the run protocol. Nothing was written."}
    if op == "job":
        jid = str(args.get("id") or "")
        if not _JOB_ID_RE.fullmatch(jid):
            raise ValueError("invalid job id")
        if not str(owner or "").strip():
            raise ValueError("invalid job owner")
        return app.bridge.request("GET", f"/jobs/{jid}", params={"owner": owner})
    if op == "activate":
        args.pop("out", None)
    if op in _TYPE_OPS:
        if not str(owner or "").strip():
            raise ValueError("invalid type review owner")
    if method == "GET":
        return app.bridge.request("GET", path, params={**args, "owner": owner})
    body = {**args, "owner": owner,
            **({"_host_admin": True} if host_admin and op in ("ingest-fragment", "types-ratify", "types-rename",
                                                         "types-merge", "types-unmerge") else {})}
    if op in ("types-ratify", "types-rename", "types-merge", "types-unmerge"):
        body["_ratify_origin"] = ratify_origin or ("app_session" if via == "session" else "account_key")
    if op in _CAPPED_PROXY_OPS and plan is not None:
        ent = app.entitlements_for(plan)
        if ent:
            body["_entitlements"] = ent
    return app.bridge.request("POST", path, body=body)
