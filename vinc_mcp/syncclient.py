# -*- coding: utf-8 -*-
from __future__ import annotations

import json

from . import hubhttp

DEFAULT_URL = "https://mcp.vincs.io"
TIMEOUT = 120.0


class SyncError(RuntimeError):
    pass


HANDLES = {"handles": ["clock_skew", "entity"]}


def _post(base: str, path: str, token: str, payload: dict, *, timeout: float) -> dict:
    try:
        return hubhttp.post_json(base.rstrip("/") + path, token=token, payload=payload,
                                 timeout=timeout)
    except hubhttp.HubHTTPError as e:
        if e.status is None:
            raise SyncError(f"remote {path} unreachable: {type(e.cause).__name__}") from None
        detail = ""
        try:
            detail = json.loads(e.body).get("error", "")
        except Exception:
            pass
        if e.status == 401:
            raise SyncError("unauthorized — 계정 키(vinc_sk_…)가 없거나 폐기됨") from None
        raise SyncError(f"remote {path} failed ({e.status}) {detail}".strip()) from None
    except Exception as e:
        raise SyncError(f"remote {path} unreachable: {type(e).__name__}") from None


def _push_body(chunk: dict) -> dict:
    return {"bundle": {**chunk, **HANDLES}}


def push_bytes(chunk: dict) -> int:
    return len(hubhttp.encode_json(_push_body(chunk)))


def push(bundle_chunks: list[dict], *, token: str, base: str = DEFAULT_URL,
         timeout: float = TIMEOUT) -> dict:
    applied = skipped = edges = kept_deleted = 0
    warnings: list[str] = []
    refused: list = []
    for i, ch in enumerate(bundle_chunks):
        out = _post(base, "/sync/push", token, _push_body(ch), timeout=timeout)
        if not out.get("executed"):
            if out.get("full_resync"):
                return out
            raise SyncError(f"chunk {i + 1}/{len(bundle_chunks)} rejected: "
                            f"{out.get('note') or out.get('error') or 'unknown'}")
        applied += int(out.get("applied") or 0)
        skipped += int(out.get("skipped_stale") or 0)
        edges += int(out.get("edges") or 0)
        kept_deleted += int(out.get("kept_deleted") or 0)
        warnings += out.get("warnings") or []
        refused += [r for r in out.get("clock_skew") or [] if r not in refused]
    merged = {"executed": True, "chunks": len(bundle_chunks), "applied": applied,
              "skipped_stale": skipped, "edges": edges, "kept_deleted": kept_deleted,
              "warnings": warnings}
    if refused:
        merged["clock_skew"] = refused
    return merged


def pull(*, since: int, token: str, base: str = DEFAULT_URL,
         timeout: float = TIMEOUT, everything: bool = False, only: str = "") -> dict:
    payload: dict = {"since": int(since), **HANDLES}
    if everything:
        payload["all"] = True
    if only:
        payload["only"] = only
    out = _post(base, "/sync/pull", token, payload, timeout=timeout)
    if not out.get("executed"):
        raise SyncError(out.get("note") or out.get("error") or "pull failed")
    return out


def docs_pull(*, since: int, token: str, base: str = DEFAULT_URL,
              timeout: float = TIMEOUT, everything: bool = False) -> dict:
    payload: dict = {"since": int(since)}
    if everything:
        payload["all"] = True
    out = _post(base, "/sync/docs-pull", token, payload, timeout=timeout)
    if out.get("error"):
        raise SyncError(str(out["error"]))
    return out


def _docs_push_body(payload: dict) -> dict:
    return {"payload": {**payload, **HANDLES}}


def docs_push_bytes(payload: dict) -> int:
    return len(hubhttp.encode_json(_docs_push_body(payload)))


def docs_push(payload: dict, *, token: str, base: str = DEFAULT_URL,
              timeout: float = TIMEOUT) -> dict:
    out = _post(base, "/sync/docs-push", token, _docs_push_body(payload), timeout=timeout)
    if out.get("error"):
        raise SyncError(str(out["error"]))
    return out
