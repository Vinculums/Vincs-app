import json
from pathlib import Path

import pytest

from api import fragment, procedures, roles
from test_decision_type import _fresh_store, _restore

ROOT = Path(__file__).resolve().parents[2]
OWNER = 'user:u1'
PACK = ROOT / 'starter-packs/agents/default-agents.json'


@pytest.fixture(params=[False, True], ids=['plain', 'namespaced'])
def app(request, monkeypatch):
    from api.auth import SessionAuth
    from api.server import VincApp
    from store.config import load_config
    monkeypatch.setenv('VINC_PK_NAMESPACED', 'on' if request.param else 'off')
    st, previous = _fresh_store()
    doc = json.loads(PACK.read_text(encoding='utf-8'))
    fragment.merge_fragment({'owner': OWNER, **doc['fragment']}, store=st)
    a = VincApp(load_config(), store=st, auth=SessionAuth('t'))
    try:
        yield a
    finally:
        a.close()
        st.close()
        _restore(previous)


def _pages(read, key, params):
    out, offset = [], 0
    while True:
        status, got = read({**params, 'offset': offset})
        assert status == 200 and got['executed']
        out += got[key]
        if got['next_offset'] is None:
            return out
        assert got['next_offset'] > offset
        offset = got['next_offset']


def test_a_roles_list_without_limit_is_one_capped_page_and_paging_gets_all(app, monkeypatch):
    _, every = app.read_roles({'owner': OWNER, 'limit': '1000'})
    assert every['next_offset'] is None and every['count'] > 2
    monkeypatch.setattr(roles, 'LIST_DEFAULT_LIMIT', 2)
    status, first = app.read_roles({'owner': OWNER})
    assert status == 200 and first['count'] == 2 and first['next_offset'] == 2
    paged = _pages(app.read_roles, 'roles', {'owner': OWNER})
    assert [r['id'] for r in paged] == [r['id'] for r in every['roles']]


def test_a_procedures_list_without_limit_is_one_capped_page_and_paging_gets_all(app, monkeypatch):
    _, every = app.read_procedures({'owner': OWNER, 'limit': '1000'})
    assert every['next_offset'] is None and every['count'] > 1
    monkeypatch.setattr(procedures, 'DEFAULT_PAGE', 1)
    status, first = app.read_procedures({'owner': OWNER})
    assert status == 200 and first['count'] == 1 and first['next_offset'] == 1
    paged = _pages(app.read_procedures, 'procedures', {'owner': OWNER})
    assert [p['id'] for p in paged] == [p['id'] for p in every['procedures']]


@pytest.mark.parametrize('limit', ['0', '1001', 'x'])
def test_a_limit_outside_the_cap_is_refused(app, limit):
    assert app.read_roles({'owner': OWNER, 'limit': limit})[0] == 400
    assert app.read_procedures({'owner': OWNER, 'limit': limit})[0] == 400
    assert app.read_policies({'owner': OWNER, 'limit': limit})[0] == 400


def test_the_export_roster_has_every_role_title_across_pages(app, monkeypatch):
    _, every = app.read_roles({'owner': OWNER, 'limit': '1000'})
    want = [r['title'] for r in every['roles'] if r.get('title')]
    monkeypatch.setattr(roles, 'LIST_MAX_LIMIT', 2)
    assert app._roster(OWNER) == want
