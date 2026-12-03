"""Preview JPGs served from another host when settings.previews_url is set."""

import pytest

pytest.importorskip('flask')

import settings
from app import app
from osprey import files

REMOTE = 'https://iiif.example.org/image_previews'


@pytest.fixture
def local(monkeypatch, tmp_path):
    """No previews_url; static/ is an empty temp dir, so nothing exists on disk."""
    monkeypatch.delattr(settings, 'previews_url', raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def remote(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'previews_url', REMOTE, raising=False)
    monkeypatch.chdir(tmp_path)  # nothing on disk: remote paths must not depend on it


def _src(path):
    with app.test_request_context():
        return files.preview_src(path)


def test_local_behaviour_unchanged(local):
    assert files.static_preview_path(7, 42) == 'na_160.png'
    assert files.resolve_static_preview_fallback(7, 42) is None
    assert files.sysadmin_download_paths(7, 42, file_name='img001') == {'800': None, 'full': None}
    assert _src('image_previews/folder7/160/42.jpg') == '/static/image_previews/folder7/160/42.jpg'


@pytest.mark.parametrize('url', [REMOTE, REMOTE + '/'])
def test_remote_sized_previews(monkeypatch, remote, url):
    monkeypatch.setattr(settings, 'previews_url', url)
    path = files.static_preview_path(7, 42)
    assert path == 'image_previews/folder7/160/42.jpg'
    assert _src(path) == REMOTE + '/folder7/160/42.jpg'


def test_remote_other_sizes_use_800(remote):
    # The worker only writes 160 and 800 px previews
    assert files.static_preview_path(7, 42, size='600') == 'image_previews/folder7/800/42.jpg'
    assert files.resolve_static_preview_fallback(7, 42) == 'image_previews/folder7/800/42.jpg'


def test_remote_transcription_layout(remote):
    assert files.static_preview_path(7, 42, transcription=True) == 'image_previews/7/160/42.jpg'


def test_remote_fullsize_uses_file_name_quoted(remote):
    path = files.static_fullsize_path(7, 42, file_name='img 001#a')
    assert path == 'image_previews/folder7/img 001#a.jpg'
    assert _src(path) == REMOTE + '/folder7/img%20001%23a.jpg'
    assert files.sysadmin_download_paths(7, 42, file_name='img 001#a') == {
        '800': 'image_previews/folder7/800/42.jpg',
        'full': 'image_previews/folder7/img 001#a.jpg',
    }


def test_remote_fullsize_without_file_name_falls_back_to_id(remote):
    assert files.static_fullsize_path(7, 42) == 'image_previews/folder7/42.jpg'


def test_attach_preview_paths_passes_file_name(remote):
    details = files.attach_preview_paths({'folder_id': 7, 'file_name': 'img001'}, 42)
    assert details['fullsize_img_path'] == 'image_previews/folder7/img001.jpg'
    assert details['preview_img_path_600'] == 'image_previews/folder7/800/42.jpg'


def test_placeholders_stay_local(remote):
    assert _src('na_160.png') == '/static/na_160.png'


def test_preview_route_redirects_to_remote(remote):
    app.config['TESTING'] = True
    resp = app.test_client().get('/preview/7/42/')
    assert resp.status_code == 302
    assert resp.headers['Location'] == REMOTE + '/folder7/160/42.jpg'
