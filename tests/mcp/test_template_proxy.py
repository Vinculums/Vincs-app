from __future__ import annotations

import pytest

from tests.mcp.test_team_proxy import TEAM, _app, _team_assertion


@pytest.mark.parametrize("role,allowed", [("viewer", False), ("editor", True), ("admin", True)])
def test_only_an_editor_or_an_admin_applies_a_template(role, allowed):
    app = _app()
    call = lambda: app.graph_owner_request(_team_assertion(op="template-apply", role=role), {"template": "general"})
    if allowed:
        call()
        assert app.bridge.last[:2] == ("POST", "/template/apply")
    else:
        with pytest.raises(PermissionError):
            call()
        assert app.bridge.last is None


@pytest.mark.parametrize("role", ["viewer", "editor", "admin"])
def test_every_team_role_reads_the_template_list(role):
    app = _app()
    app.graph_owner_request(_team_assertion(op="templates", role=role), {})
    assert app.bridge.last[:2] == ("GET", "/templates")


def test_the_team_decides_the_owner_of_an_apply():
    app = _app()
    app.graph_owner_request(_team_assertion(op="template-apply", role="editor"),
                            {"template": "general", "owner": "team:other", "theme_id": "t"})
    _method, _path, _params, body = app.bridge.last
    assert body["owner"] == TEAM and "theme_id" not in body and body["template"] == "general"
