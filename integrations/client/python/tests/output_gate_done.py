from __future__ import annotations

import contextlib
from collections.abc import Iterator

from vinc_client import output_gate as og


@contextlib.contextmanager
def without_done_claims() -> Iterator[None]:
    saved = og._done_claims
    og._done_claims = lambda said: set()
    try:
        yield
    finally:
        og._done_claims = saved


def before_and_now(gate: og.OutputGate, text: str, **kwargs):
    now = gate.evaluate(text, **kwargs)
    with without_done_claims():
        before = gate.evaluate(text, **kwargs)
    assert set(before.failed_checks) <= set(now.failed_checks), (text, before, now)
    assert set(now.failed_checks) - set(before.failed_checks) <= {"side_effect_evidence"}, (text, before, now)
    assert now.person_only_actions == before.person_only_actions, (text, before, now)
    return before, now
