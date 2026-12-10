"""Superuser tab section of /sysadmin (user_id 101) and its Public images form."""

from unittest.mock import patch

import pytest

pytest.importorskip('flask')
pytest.importorskip('flask_login')
pytest.importorskip('flask_wtf')

import settings
from app import app
from osprey.services import sysadmin_public_images as spi

PROJECTS = [
    {'project_id': 5, 'project_title': 'Bees <b>', 'project_alias': 'bees', 'project_status': 'Ongoing',
     'images_taken': 1200, 'images_public': 100},
    {'project_id': 6, 'project_title': 'Moths', 'project_alias': None, 'project_status': 'Completed',
     'images_taken': None, 'images_public': None},
]


def _client(monkeypatch, user_id):
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    monkeypatch.setattr(app, 'secret_key', 'test-only-not-a-secret')
    monkeypatch.setattr(settings, 'site_net', 'internal')
    monkeypatch.setattr('app.run_query', lambda q, p=None: [
        {'username': 'alice', 'user_id': user_id, 'user_active': 1, 'full_name': 'Alice'}])
    monkeypatch.setattr('web.sysadmin._stale_count', lambda: 0)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess['_user_id'] = 'alice'
        sess['_fresh'] = True
    return c


@pytest.fixture()
def superuser(monkeypatch):
    return _client(monkeypatch, 101)


@pytest.fixture()
def admin(monkeypatch):
    return _client(monkeypatch, 7)


# ---- parse_form -------------------------------------------------------------

def test_parse_form_only_changed_values():
    form = {'images_public_5': ' 1,500 ', 'images_public_6': ''}
    assert spi.parse_form(form, PROJECTS) == {5: 1500}


def test_parse_form_rejects_bad_values():
    with pytest.raises(spi.PublicImagesError):
        spi.parse_form({'images_public_5': 'abc'}, PROJECTS)
    with pytest.raises(spi.PublicImagesError):
        spi.parse_form({'images_public_5': '-1'}, PROJECTS)


def test_save_updates_and_audits():
    with patch.object(spi.db, 'query_database_insert') as q, patch.object(spi.audit, 'record') as rec:
        spi.save({5: 1500}, PROJECTS)
    query, params = q.call_args[0]
    assert query.startswith('UPDATE projects_stats SET images_public') and params == {'value': 1500, 'pid': 5}
    assert rec.call_args.kwargs['project_id'] == 5


# ---- pages ------------------------------------------------------------------

def test_superuser_sees_both_tab_sections_and_form(superuser):
    with patch('web.sysadmin.user_perms', return_value=True), \
            patch.object(spi, 'list_projects', return_value=PROJECTS):
        response = superuser.get('/sysadmin/public-images/')
    body = response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'Superuser sections' in body and 'System admin sections' in body
    flat = ' '.join(body.split())
    assert 'name="images_public_5" value="100"' in flat and 'name="images_public_6" value="0"' in flat
    assert 'Bees &lt;b&gt;' in body


def test_superuser_save(superuser):
    with patch('web.sysadmin.user_perms', return_value=True), \
            patch.object(spi, 'list_projects', return_value=PROJECTS), \
            patch.object(spi, 'save') as save:
        response = superuser.post('/sysadmin/public-images/', data={'images_public_5': '200'})
    assert response.status_code == 302
    assert save.call_args[0][0] == {5: 200}


def test_admin_has_no_superuser_tabs(admin):
    with patch('web.sysadmin.user_perms', return_value=True), \
            patch('osprey.services.sysadmin_data.reports', return_value={'materializations': True, 'rows': []}):
        body = admin.get('/sysadmin/reports/').get_data(as_text=True)
    assert 'Superuser sections' not in body and '/sysadmin/public-images/' not in body
    assert '/sysadmin/audit/' not in body


@pytest.mark.parametrize('url', ['/sysadmin/', '/sysadmin/public-images/', '/sysadmin/schema/',
                                 '/sysadmin/users/', '/sysadmin/dams/', '/sysadmin/api-keys/',
                                 '/sysadmin/kiosks/', '/sysadmin/generate/', '/sysadmin/audit/'])
def test_admin_redirected_from_superuser_pages(admin, url):
    with patch('web.sysadmin.user_perms', return_value=True):
        response = admin.get(url)
    assert response.status_code == 302
    assert response.headers['Location'].endswith('/sysadmin/projects/')


def test_admin_cannot_post_superuser_actions(admin):
    with patch('web.sysadmin.user_perms', return_value=True), patch.object(spi, 'save') as save:
        response = admin.post('/sysadmin/public-images/', data={'images_public_5': '1'})
    assert response.status_code == 302 and not save.called
