from __future__ import annotations

from contextlib import contextmanager
from unittest import mock

import pytest

from api import role_contract


@contextmanager
def stored_before_retirement():
    with mock.patch.object(role_contract, "retired_tool_key_refusals", lambda node, stored_props=None: []):
        yield


@pytest.fixture
def stored_tool_keys():
    with stored_before_retirement():
        yield
