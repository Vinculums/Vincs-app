from __future__ import annotations

from . import community

ACCOUNT_URL = "https://vincs.io/account"

CONNECTIONS = {
    "read_only_key": ("This connection uses a read-only API key: you can read and search, and every write is "
                      "refused. To write, connect with OAuth or mint a full-access key at " + ACCOUNT_URL + "."),
    "full_key": "This connection uses a full-access API key.",
    "oauth": "This connection signed in with OAuth.",
    "token": "This connection uses the server's access token.",
}


def connection(caller) -> str | None:
    if not isinstance(caller, dict):
        return None
    source = caller.get("source")
    if caller.get("scope") != "full":
        return "read_only_key"
    if source == "apikey":
        return "full_key"
    if source == "oauth":
        return "oauth"
    if source == "static":
        return "token"
    return None


def _role_allows_write(owner: str, role: str) -> bool:
    if community.is_space(owner):
        return role == "operator"
    if owner.startswith("team:"):
        from . import tools
        return tools.role_allows(role, "vinc_ingest")
    return True


def _role_clause(owner: str, role: str, key_writes: bool) -> str:
    if community.is_space(owner):
        if role == "operator":
            return (" Your role in this community is operator: you can moderate it through the REST route POST /v1/community."
                    if key_writes else " Your role in this community is operator.")
        return (f" Your role in this community is {role or 'reader'}: you can read it, and posting or "
                "editing it is refused.")
    if owner.startswith("team:"):
        if _role_allows_write(owner, role):
            return (f" Your role in this team is {role}: you can read and write its graph."
                    if key_writes else f" Your role in this team is {role}.")
        return f" Your role in this team is {role or 'viewer'}: you can read, and writes are refused."
    return " You can read and write your personal graph." if key_writes else ""


def describe(caller, owner: str | None) -> dict | None:
    kind = connection(caller)
    if kind is None:
        return None
    owner = str(owner or "")
    role = str(caller.get("role") or "")
    key_writes = kind != "read_only_key"
    can_write = key_writes and _role_allows_write(owner, role)
    return {"connection": kind, "can_write": can_write,
            "text": CONNECTIONS[kind] + _role_clause(owner, role, key_writes)}
