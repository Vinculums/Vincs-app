# -*- coding: utf-8 -*-
from __future__ import annotations

from store import run_state

CLIENT_AUTHORITY = ("owner", "theme_id", "debug", "_entitlements", "_caller", "_host_admin", "_ratify_origin")


def strip_client_authority(args: dict, *, decided: tuple[str, ...] = ()) -> dict:
    return {k: v for k, v in args.items() if k in decided or k not in CLIENT_AUTHORITY}


def run_state_writes(nodes) -> list[str]:
    return run_state.writes(nodes)


HOST_ADAPTER_CODE = "host_adapter_owner_only"


def host_adapter_writes(nodes) -> list[str]:
    from store import hub_contract
    return [str(n.get("id")).strip() for n in (nodes if isinstance(nodes, list) else [])
            if isinstance(n, dict) and str(n.get("id") or "").strip().startswith(hub_contract.ROLE_HOST_PREFIX)]


def host_adapter_refusal(nodes, owner, role) -> dict | None:
    blocked = host_adapter_writes(nodes)
    if not blocked or not str(owner or "").startswith("team:") or role == "admin":
        return None
    return {"kind": "ingest", "executed": False, "error": HOST_ADAPTER_CODE, "nodes": blocked,
            "note": ("Refused: only the owner of this space (a team admin) may change a host adapter, "
                     "because the model and effort it maps change what every agent costs. Nothing was written.")}
