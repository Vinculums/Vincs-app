from __future__ import annotations

import pytest


def seeds(n: int, keep: int = 1) -> list:
    return [*range(keep), *(pytest.param(s, marks=pytest.mark.slow) for s in range(keep, n))]
