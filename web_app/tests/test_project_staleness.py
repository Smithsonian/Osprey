"""project_staleness: limits, queries, and the sysadmin card/badge (sysadmin only)."""

from unittest.mock import patch

import pytest

import settings
from osprey.services import project_staleness as ps


def test_default_hours_from_settings(monkeypatch):
    monkeypatch.setattr(settings, 'project_stale_hours', 12, raising=False)
    assert ps.default_hours() == 12


@pytest.mark.parametrize('value', ['x', None, -5])
def test_default_hours_falls_back_on_bad_value(monkeypatch, value):
    monkeypatch.setattr(settings, 'project_stale_hours', value, raising=False)
    assert ps.default_hours() == ps.DEFAULT_STALE_HOURS


def test_default_hours_when_setting_missing(monkeypatch):
    monkeypatch.delattr(settings, 'project_stale_hours', raising=False)
    assert ps.default_hours() == ps.DEFAULT_STALE_HOURS


def test_stale_projects_queries_and_shape(monkeypatch):
    monkeypatch.setattr(settings, 'project_stale_hours', 48, raising=False)
    rows = [{'project_id': 1, 'project_alias': 'a', 'project_title': 'A',
             'last_update': None, 'limit_hours': 48, 'hours_since': None}]
    with patch.object(ps, 'run_query', side_effect=[rows, [{'n': 5}]]) as rq:
        result = ps.stale_projects()
    assert result == {'projects': rows, 'watched': 5, 'default_hours': 48,
                      'setting': 'stale_alert_hours'}
    stale_sql, params = rq.call_args_list[0].args
    assert params == {'default_hours': 48, 'setting': 'stale_alert_hours'}
    # Only Ongoing, listed projects; 0 turns a project off; never-updated counts as stale.
    assert "project_status = 'Ongoing'" in stale_sql
    assert 'skip_project IS NOT True' in stale_sql
    assert 'w.limit_hours > 0' in stale_sql
    assert 'w.last_update IS NULL' in stale_sql
    assert 'NOW() - INTERVAL w.limit_hours HOUR' in stale_sql
    watched_sql = rq.call_args_list[1].args[0]
    assert 'w.limit_hours > 0' in watched_sql and 'last_update' not in watched_sql.split('WHERE w.')[-1]


def test_stale_count():
    ps.cache.delete_memoized(ps.stale_count)
    with patch.object(ps, 'run_query', return_value=[{'n': 3}]):
        assert ps.stale_count() == 3
    ps.cache.delete_memoized(ps.stale_count)


# ---- sysadmin pages ------------------------------------------------------

flask = pytest.importorskip('flask')
pytest.importorskip('flask_login')
pytest.importorskip('flask_wtf')

from app import app  # noqa: E402
from tests.test_sysadmin_view import STATUS  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    monkeypatch.setattr(app, 'secret_key', 'test-only-not-a-secret')
    monkeypatch.setattr('app.run_query', lambda q, p=None: [
        {'username': 'alice', 'user_id': 101, 'user_active': 1, 'full_name': 'Alice'}])
    monkeypatch.setattr(settings, 'site_net', 'internal')
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['_user_id'] = 'alice'
        sess['_fresh'] = True
    return c


def _status(stale):
    return dict(STATUS, stale_projects=stale)


def _get(client, status, count=0, is_admin=True, url='/sysadmin/'):
    with patch('web.sysadmin.user_perms', return_value=is_admin), \
            patch('web.sysadmin.system_status.collect', return_value=status), \
            patch('web.sysadmin.project_staleness.stale_count', return_value=count):
        return client.get(url)


STALE = {'ok': True, 'data': {
    'projects': [
        {'project_id': 7, 'project_alias': 'bees', 'project_title': 'Bee <drawers>',
         'last_update': '2026-11-20 10:00:00', 'limit_hours': 72, 'hours_since': 260},
        {'project_id': 8, 'project_alias': None, 'project_title': None,
         'last_update': None, 'limit_hours': 24, 'hours_since': None}],
    'watched': 10, 'default_hours': 72, 'setting': 'stale_alert_hours'}}


def test_status_lists_stale_projects_and_badge(client):
    response = _get(client, _status(STALE), count=2)
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'Project updates' in body
    assert '2 of 10 watched projects' in body
    assert '/dashboard/bees' in body
    assert 'Bee &lt;drawers&gt;' in body
    assert 'never' in body
    assert 'badge bg-danger' in body


def test_status_all_ok_has_no_badge(client):
    ok = {'ok': True, 'data': dict(STALE['data'], projects=[])}
    body = _get(client, _status(ok), count=0).get_data(as_text=True)
    assert 'All 10 watched projects updated within their limit' in body
    assert 'projects with no recent updates' not in body


def test_status_card_section_error(client):
    err = {'ok': False, 'error': 'RuntimeError: db down'}
    body = _get(client, _status(err)).get_data(as_text=True)
    assert 'Unavailable: RuntimeError: db down' in body


def test_badge_failure_does_not_break_page(client):
    with patch('web.sysadmin.user_perms', return_value=True), \
            patch('web.sysadmin.system_status.collect', return_value=_status(STALE)), \
            patch('web.sysadmin.project_staleness.stale_count', side_effect=RuntimeError('db')):
        response = client.get('/sysadmin/')
    assert response.status_code == 200


def test_badge_shows_on_other_sysadmin_pages(client, monkeypatch):
    monkeypatch.setattr('osprey.services.sysadmin_data.kiosks',
                        lambda: {'table_present': True, 'days': 30, 'machines': [],
                                 'configured_not_seen': []})
    body = _get(client, None, count=4, url='/sysadmin/kiosks/').get_data(as_text=True)
    assert '4<span class="visually-hidden"> projects with no recent updates' in body


def test_non_sysadmin_never_sees_it(client):
    response = _get(client, _status(STALE), count=2, is_admin=False)
    assert response.status_code == 302
    assert response.headers['Location'].endswith('/home/')
