"""recalculate_project_stats: folders recounted first, missing rows created, bad expressions skip only their stat."""

from unittest.mock import patch

import pytest

from osprey.services import folder_stats


def _run(object_query='count(f.file_name)', other_calc=None, transcription=0, folder_ids=(), folder_fail=(),
         status=None):
    writes = []
    recounted = []

    def recount(project_id, folder_id, transcription):
        recounted.append(folder_id)
        writes.append(f'recount folder {folder_id}')
        if folder_id in folder_fail:
            raise RuntimeError('boom')
        return {'folder_id': folder_id, 'no_files_total': 1}

    def run_query(query, *args, **kwargs):
        if 'project_object_query' in query:
            return [{'project_object_query': object_query}]
        if 'other_stat_calc' in query:
            return [{'other_stat_calc': other_calc}]
        raise AssertionError(query)

    def insert(query, *args, **kwargs):
        writes.append(' '.join(query.split()))
        return True

    listing = [{'folder_id': f} for f in folder_ids]
    with patch.object(folder_stats, 'run_query', side_effect=run_query), \
            patch.object(folder_stats, 'query_database_insert', side_effect=insert), \
            patch.object(folder_stats, 'recalculate_folder_stats', side_effect=recount), \
            patch.object(folder_stats.folder_service, 'list_folder_ids_for_project',
                         return_value=listing) as lister:
        try:
            result = folder_stats.recalculate_project_stats(101, transcription, status=status)
        except ValueError as err:
            return writes, str(err)
    lister.assert_called_once_with(101, transcription, status=status)
    _run.result = result
    return writes, None


def _sets(writes, column):
    return [w for w in writes if f'SET p.{column} =' in w]


def test_creates_missing_row_before_updating():
    writes, err = _run()
    assert err is None
    assert writes[0].startswith('INSERT IGNORE INTO projects_stats (project_id)')
    assert _sets(writes, 'images_taken') and _sets(writes, 'objects_digitized')
    assert 's.project_ok = fol.project_ok' in writes[-1]


@pytest.mark.parametrize('object_query', [None, '', 'count(f.file_name); drop table files'])
def test_bad_object_query_still_updates_images_and_rollup(object_query):
    writes, err = _run(object_query=object_query)
    assert err == 'Invalid project_object_query'
    assert _sets(writes, 'images_taken')
    assert not _sets(writes, 'objects_digitized')
    assert 's.project_ok = fol.project_ok' in writes[-1]


def test_bad_other_stat_calc_skips_only_other_stat():
    writes, err = _run(other_calc='sleep(10); select 1')
    assert err == 'Invalid other_stat_calc'
    assert _sets(writes, 'objects_digitized')
    assert not _sets(writes, 'other_stat')
    assert 's.project_ok = fol.project_ok' in writes[-1]


def test_other_stat_and_transcription_tables():
    writes, err = _run(other_calc='count(distinct f.file_name)', transcription=1)
    assert err is None
    assert 'count(distinct f.file_name) as value' in _sets(writes, 'other_stat')[0]
    assert all('transcription_files' in w for w in writes if 'with data as' in w)
    assert 'FROM transcription_folders' in writes[-1]


def test_folders_recounted_before_project_rollup():
    writes, err = _run(folder_ids=(7, 8), status=0)
    assert err is None
    assert writes[:2] == ['recount folder 7', 'recount folder 8']
    assert [r['folder_id'] for r in _run.result] == [7, 8]
    assert 's.project_ok = fol.project_ok' in writes[-1]


def test_failed_folder_does_not_stop_others_or_rollup():
    writes, err = _run(folder_ids=(7, 8, 9), folder_fail=(8,))
    assert err is None
    assert [w for w in writes if w.startswith('recount')] == ['recount folder 7', 'recount folder 8',
                                                               'recount folder 9']
    assert _run.result[1] == {'folder_id': 8, 'error': 'recount failed'}
    assert 's.project_ok = fol.project_ok' in writes[-1]


KEY = '11111111-2222-3333-4444-555555556789'


@pytest.fixture()
def client():
    pytest.importorskip('flask_wtf')
    from app import app
    app.config['TESTING'] = True
    app.config['WTF_CSRF_ENABLED'] = False
    return app.test_client()


def _worker_stats(client, folder_results=None, error=None):
    from unittest.mock import MagicMock
    from api.routes import worker
    recalc = MagicMock(return_value=folder_results or [], side_effect=error)
    rq = MagicMock(return_value=[{'project_id': 101, 'transcription': 0}])
    with patch.object(worker, 'validate_api_key', return_value=(True, True)), \
            patch.object(worker, 'run_query', rq), \
            patch.object(worker, 'query_database_insert', return_value=True), \
            patch.object(worker.folder_stats_service, 'recalculate_folder_stats') as folder_recalc, \
            patch.object(worker.folder_stats_service, 'recalculate_project_stats', recalc):
        resp = client.post('/api/update/ento', data=dict(api_key=KEY, type='folder', property='stats', value='0',
                                                         folder_id='9876'))
    folder_recalc.assert_not_called()  # the project recount covers this folder
    recalc.assert_called_once_with(101, 0)
    return resp


def test_worker_stats_recounts_project(client):
    resp = _worker_stats(client, [{'folder_id': 9876, 'no_files_total': 3}, {'folder_id': 1, 'error': 'x'}])
    assert resp.status_code == 200


def test_worker_stats_reports_own_folder_failure(client):
    resp = _worker_stats(client, [{'folder_id': 9876, 'error': 'recount failed'}])
    assert resp.status_code == 500


def test_worker_stats_reports_bad_expression(client):
    resp = _worker_stats(client, error=ValueError('Invalid project_object_query'))
    assert resp.status_code == 400
    assert resp.get_json() == {'error': 'Invalid project_object_query'}


def test_bulk_recalculate_route_uses_project_recount(client):
    from api.routes import projects
    folders = [{'folder_id': 7, 'no_files_total': 2}]
    with patch.object(projects, 'validate_api_key', return_value=(True, True)), \
            patch.object(projects.project_service, 'get_project_row',
                         return_value=[{'project_id': 101, 'transcription': 0}]), \
            patch.object(projects.folder_stats_service, 'recalculate_project_stats',
                         return_value=folders) as recalc:
        resp = client.post('/api/projects/ento/recalculate-stats', data={'api_key': KEY, 'status': '0'})
    assert resp.status_code == 200
    recalc.assert_called_once_with(101, 0, status=0)
    body = resp.get_json()
    assert body['folders_processed'] == 1 and body['folders'] == folders
