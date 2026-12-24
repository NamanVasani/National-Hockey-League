"""Isolated regressions for match polling, database reads and feed contention."""
from concurrent.futures import ThreadPoolExecutor
import errno
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import runpy
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import app
import auth
from production import WSGIHandler
import production


def predictor():
    value = object.__new__(app.Predictor)
    value._cache_lock = threading.Lock()
    value._feed_lock = app.defaultdict(threading.RLock)
    value._feed_retry = {}
    value._scores_cache = {}
    return value


def check_admission_and_failed_start():
    service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
        SimpleNamespace(game_count=1, refreshed_at=None), False)
    try:
        assert all(not service.rate_limited(f'viewer-{i}') for i in range(20000))
        assert len(service._request_times) == 20000
        for _ in range(120):
            service.rate_limited('limited-viewer')
        assert service.rate_limited('limited-viewer')
    finally:
        service.server_close()
    with patch.object(app.LocalServer, 'server_bind', side_effect=OSError(errno.EADDRINUSE, 'in use')):
        try:
            app.LocalServer(('127.0.0.1', 8000), app.AppHandler, None)
        except OSError as error:
            assert error.errno == errno.EADDRINUSE
        else:
            raise AssertionError('Occupied port was accepted')


def check_read_during_write():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        def initialize(_):
            with auth._db() as connection:
                assert connection.execute('PRAGMA user_version').fetchone()[0] == auth.DB_SCHEMA_VERSION
                assert connection.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(initialize, range(8)))
        assert auth.DB_PATH.stat().st_mode & 0o777 == 0o600
        user = auth.create_user('capacity@example.test', 'Isolated-test-password9')
        token = auth.issue_session(user['id'])
        with sqlite3.connect(auth.DB_PATH) as writer, ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute('UPDATE users SET email = ? WHERE id = ?', ('uncommitted@example.test', user['id']))
            task = pool.submit(auth.user_from_session, token)
            try:
                assert task.result(timeout=1)['email'] == 'capacity@example.test'
            finally:
                writer.rollback()
        auth.end_session(token)
        assert auth.user_from_session(token) is None


def check_shared_feed():
    value = predictor()
    gate = threading.Barrier(8)
    def fetch(_):
        time.sleep(.03)
        return [{'id': 1}]
    def request(_):
        gate.wait(timeout=5)
        return value.scoreboard('2026-10-13')
    with patch.object(app, 'fetch_scores', side_effect=fetch) as source, ThreadPoolExecutor(max_workers=8) as pool:
        assert all(result == [{'id': 1}] for result in pool.map(request, range(8)))
        assert source.call_count == 1
    old, new = [{'id': 1}], [{'id': 2}]
    started, release = threading.Event(), threading.Event()
    def slow(_):
        started.set()
        assert release.wait(timeout=5)
        return new
    value._scores_cache['2026-10-13'] = (time.monotonic() - 16, old)
    with patch.object(app, 'fetch_scores', side_effect=slow) as source, ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(value.scoreboard, '2026-10-13')
        assert started.wait(timeout=5)
        try:
            assert pool.submit(value.scoreboard, '2026-10-13').result(timeout=1) is old
            with patch.object(app, 'fetch_scores', return_value=[{'id': 3}]) as current:
                assert pool.submit(value.scoreboard, '2026-10-14').result(timeout=1) == [{'id': 3}]
                current.assert_called_once_with('2026-10-14')
        finally:
            release.set()
        assert first.result(timeout=5) is new and source.call_count == 1
    with patch.object(app.time, 'monotonic', return_value=1000), \
            patch.object(app, 'fetch_scores', side_effect=RuntimeError('NHL unavailable')) as source:
        value._scores_cache['2026-10-13'] = (984, old)
        assert value.scoreboard('2026-10-13') is old
        assert value.scoreboard('2026-10-13') is old and source.call_count == 1
        assert value._scores_cache['2026-10-13'][0] == 984
    with patch.object(app.time, 'monotonic', return_value=1100), \
            patch.object(app, 'fetch_scores', side_effect=RuntimeError('NHL unavailable')):
        try:
            value.scoreboard('2026-10-13')
        except RuntimeError:
            pass
        else:
            raise AssertionError('Overly old scores were served')
    with patch.object(app, 'fetch_scores', return_value=[]):
        for index in range(150):
            value.scoreboard(str(index))
        assert len(value._scores_cache) == 128


def check_one_poll_payload():
    day = app.current_game_day()
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        user = auth.create_user('poll@example.test', 'Isolated-test-password9')
        cookie = 'ie_session=' + auth.issue_session(user['id'])
        value = SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=day,
            prediction_coverage=lambda *args: {'scheduled': 1, 'predicted': 0},
            live_predictions=lambda *args: [{'game_id': 1}],
            _live_cache={(day.isoformat(), True): (time.monotonic() - 20, [])})
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, value, False)
        service.server_port = 8000
        service.require_forecast_ready = lambda _: None
        service.prediction_scores = lambda: {'days': [{'date': day.isoformat(), 'scored': 16}]}
        try:
            response = WSGIHandler({'REQUEST_METHOD': 'GET', 'PATH_INFO': '/api/estimates',
                'QUERY_STRING': 'date=' + day.isoformat(), 'HTTP_HOST': '127.0.0.1:8000',
                'HTTP_COOKIE': cookie, 'REMOTE_ADDR': '192.0.2.1', 'wsgi.input': BytesIO(b'')}, service)
            payload = json.loads(response.body)
            assert response.status.startswith('200')
            assert payload['prediction_scores']['days'][0]['scored'] == 16
            assert payload['feed_stale'] and payload['data_age_seconds'] >= 20
            auth.end_session(cookie.split('=', 1)[1])
            response.do_GET()
            assert response.status.startswith('401'), 'A reused handler must revalidate a revoked session'
        finally:
            service.server_close()


def check_shared_ip_viewers():
    with TemporaryDirectory() as temporary, patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'):
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler,
            SimpleNamespace(game_count=1, refreshed_at=None, active_teams=[],
                data_cutoff=app.current_game_day(), archive_seasons=lambda: []), False)
        service.server_port = 8000
        try:
            with patch.object(auth, 'user_from_session') as session:
                for index in range(200):
                    session.return_value = {'id': str(index), 'email': 'test@example.test'}
                    response = WSGIHandler({'REQUEST_METHOD': 'GET', 'PATH_INFO': '/api/status',
                        'QUERY_STRING': '', 'HTTP_HOST': '127.0.0.1:8000', 'REMOTE_ADDR': '192.0.2.1',
                        'wsgi.input': BytesIO(b'')}, service)
                    assert response.status.startswith('200')
                assert session.call_count == 200, 'Validate a session once per request'
            assert len(service._request_times) == 200
        finally:
            service.server_close()


def check_start_command():
    with patch('sys.argv', ['app.py']), patch.object(production, 'create_application', return_value='test-app') as application, \
            patch('waitress.serve') as serve, patch('logging.basicConfig') as logging_config:
        runpy.run_path('app.py', run_name='__main__')
        logging_config.assert_called_once_with(level=app.logging.INFO)
        application.assert_called_once_with(data_dir=None, model_path=None, port=8000)
        assert serve.call_args.args == ('test-app',)
        assert serve.call_args.kwargs['port'] == 8000 and serve.call_args.kwargs['connection_limit'] == 1024
        assert serve.call_args.kwargs['asyncore_use_poll'] is (sys.platform != 'darwin')


if __name__ == '__main__':
    check_admission_and_failed_start()
    check_read_during_write()
    check_shared_feed()
    check_one_poll_payload()
    check_shared_ip_viewers()
    check_start_command()
    print('20k IP admission, concurrent migrations, read/write isolation, shared refresh, stale bounds and one-poll scores: OK')
