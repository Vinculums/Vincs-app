from __future__ import annotations

import contextvars
import hashlib
import sys


class VectorWidthMismatch(ValueError):
    def __init__(self, got: int, expected: int):
        self.got = int(got)
        self.expected = int(expected)
        super().__init__(
            f"query vector width {self.got} does not match stored vector width {self.expected}"
        )


_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("vinc_request_id", default="")


def set_request_id(req_id: str):
    return _request_id.set(req_id)


def reset_request_id(token) -> None:
    _request_id.reset(token)


def current_request_id() -> str:
    return _request_id.get() or "-"


def owner_hash(owner: str | None) -> str:
    if not owner:
        return "-"
    return hashlib.sha256(str(owner).encode("utf-8")).hexdigest()[:12]


def error_kind(exc: BaseException) -> str:
    if isinstance(exc, VectorWidthMismatch):
        return "vector_width_mismatch"
    return type(exc).__name__


def record_degraded(entries: list[dict], *, arm: str, error: str, detail: str = "",
                    owner: str | None = None, logged: set[tuple[str, str]] | None = None) -> None:
    item = {"arm": arm, "error": error}
    if detail:
        item["detail"] = detail[:200]
    if item not in entries:
        entries.append(item)
    key = (arm, error)
    if logged is not None:
        if key in logged:
            return
        logged.add(key)
    msg = (f"[retrieval] degraded arm={arm} error={error} owner={owner_hash(owner)} "
           f"request_id={current_request_id()}")
    if detail:
        msg += f" detail={detail[:160]}"
    print(msg, file=sys.stderr, flush=True)


def attach_degraded(target: dict, entries: list[dict]) -> None:
    if not entries:
        return
    cur = target.setdefault("degraded_arms", [])
    for item in entries:
        if item not in cur:
            cur.append(dict(item))
