# -*- coding: utf-8 -*-
from __future__ import annotations

from store.run_state import CODE, props_of, run_id, writes

__all__ = ["CODE", "props_of", "push", "run_id", "writes"]


def push(bridge, owner: str, bundle) -> dict:
    return bridge.request("POST", "/sync/apply-delta", body={
        "owner": owner, "bundle": bundle if isinstance(bundle, dict) else {}})
