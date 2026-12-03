"""The IIIF (Cantaloupe) base URL comes from settings.iiif_url."""

import pytest

import settings
from osprey import files


@pytest.fixture
def iiif_file(monkeypatch, tmp_path):
    (tmp_path / 'folder7').mkdir()
    (tmp_path / 'folder7' / 'img001.jpg').write_bytes(b'')
    monkeypatch.setattr(settings, 'iiif_enabled', True, raising=False)
    monkeypatch.setattr(settings, 'iiif_path', str(tmp_path), raising=False)
    monkeypatch.setattr(files, '_dzi_available', lambda *a, **k: False)


def _iiif_image():
    viewer = files.resolve_image_viewer(7, 1, 'img001')
    assert viewer['zoom_exists'] == 2
    return viewer['iiif_image']


def test_default_matches_previous_hardcoded_path(monkeypatch, iiif_file):
    monkeypatch.delattr(settings, 'iiif_url', raising=False)
    assert _iiif_image() == '/iiif/3/folder7__img001/info.json'


def test_full_url_and_trailing_slash(monkeypatch, iiif_file):
    monkeypatch.setattr(settings, 'iiif_url', 'https://iiif.example.org/iiif/2/', raising=False)
    assert _iiif_image() == 'https://iiif.example.org/iiif/2/folder7__img001/info.json'


@pytest.fixture
def no_local_file(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'iiif_enabled', True, raising=False)
    monkeypatch.setattr(settings, 'iiif_path', str(tmp_path), raising=False)
    monkeypatch.setattr(files, '_dzi_available', lambda *a, **k: False)


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError('not json')
        return self._body


def _remote_no_path_check(monkeypatch, response):
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(settings, 'iiif_url', 'https://iiif.example.org/iiif/3', raising=False)
    monkeypatch.setattr(settings, 'iiif_check_path', False, raising=False)
    monkeypatch.setattr(files.requests, 'get', fake_get)
    return calls


def test_remote_url_checks_info_json_when_path_check_disabled(monkeypatch, no_local_file):
    calls = _remote_no_path_check(monkeypatch, _Resp(200, {'id': 'x'}))
    assert _iiif_image() == 'https://iiif.example.org/iiif/3/folder7__img001/info.json'
    assert calls == ['https://iiif.example.org/iiif/3/folder7__img001/info.json']


@pytest.mark.parametrize('response', [
    _Resp(404, {'error': 'not found'}),
    _Resp(200, None),
    files.requests.ConnectionError('down'),
])
def test_remote_url_bad_info_json_means_no_iiif(monkeypatch, no_local_file, response):
    _remote_no_path_check(monkeypatch, response)
    viewer = files.resolve_image_viewer(7, 1, 'img001')
    assert viewer['zoom_exists'] == 0 and viewer['iiif_image'] is None


def test_remote_url_still_checks_by_default(monkeypatch, no_local_file):
    monkeypatch.setattr(settings, 'iiif_url', 'https://iiif.example.org/iiif/3', raising=False)
    monkeypatch.delattr(settings, 'iiif_check_path', raising=False)
    viewer = files.resolve_image_viewer(7, 1, 'img001')
    assert viewer['zoom_exists'] == 0 and viewer['iiif_image'] is None


def test_local_url_ignores_disabled_check(monkeypatch, no_local_file):
    monkeypatch.setattr(settings, 'iiif_url', '/iiif/3', raising=False)
    monkeypatch.setattr(settings, 'iiif_check_path', False, raising=False)
    viewer = files.resolve_image_viewer(7, 1, 'img001')
    assert viewer['zoom_exists'] == 0 and viewer['iiif_image'] is None
