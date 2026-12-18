from __future__ import annotations

import json

from vinc_mcp import tools

from .cli_target import describe_space, describe_target, lookup_space_name, resolve_space
from .cli_tools import confirm, tool_request
from .remote_client import RemoteFailure, api_key, call
from .cli_output import usage_error


def _space_description(space: str) -> str:
    if space == "personal":
        return describe_space(space)
    name = None
    if api_key():
        try:
            name = lookup_space_name(call("vinc_whoami", {}, space="personal"), space)
        except (RemoteFailure, ValueError, OSError):
            name = None
    return describe_space(space, space_name=name)


def run(args, *, space: str) -> tuple[dict | None, int | None]:
    try:
        name, data, destructive = tool_request(args)
    except (ValueError, json.JSONDecodeError) as exc:
        return None, usage_error(str(exc))
    explicit_space = getattr(args, "space", None)
    resolved_space = (resolve_space(explicit_space, data)
                      if (explicit_space or data.get("space"))
                      else (space or resolve_space(None, data)))
    if destructive and not data.get("dry_run") and not confirm(
            args, destructive,
            target=describe_target("account"),
            space=lambda: _space_description(resolved_space)):
        return None, usage_error("confirmation required; pass --yes")
    try:
        tools.validate_args(name, data)
    except tools.InvalidArgument as exc:
        return None, usage_error(str(exc))
    try:
        return call(name, data, space=resolved_space), None
    except RemoteFailure as exc:
        return exc.result, exc.exit_code
    except ValueError as exc:
        return None, usage_error(str(exc))
