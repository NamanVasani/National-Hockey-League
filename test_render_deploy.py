"""Checks for the Render + GitHub Actions + Supabase deploy: snapshot store, slim web server, Actions job pieces.

Postgres checks need ICEEDGE_TEST_DATABASE_URL (a throwaway database); without it they are skipped and said so.
"""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / 'deploy'))


def check_slim_server_is_light():
    code = ('import sys; sys.path.insert(0, "deploy"); import render_web; '
            'heavy = {"pandas", "sklearn", "numpy", "scipy", "joblib", "lightgbm", "app"} & set(sys.modules); '
            'print(sorted(heavy))')
    out = subprocess.run([sys.executable, '-c', code], cwd=PROJECT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == '[]', out.stdout + out.stderr


def check_one_pass():
    import actions_job
    stop, passes = actions_job.OnePass(), []
    while not stop.is_set():
        passes.append(1)
        stop.wait(15)
    assert passes == [1]


def check_state_round_trip():
    import actions_state
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        data = root / 'data'
        (data / 'goals').mkdir(parents=True)
        (data / 'operations').mkdir()
        (data / 'goals' / 'fixed-pair.json').write_text('{}')
        with sqlite3.connect(data / 'goals' / 'predictions.sqlite3') as db:
            db.execute('CREATE TABLE t (x)')
            db.execute('INSERT INTO t VALUES (1)')
        (data / 'operations' / 'learning_history.jsonl').write_text('{"accepted": true}\n')
        (data / 'operations' / 'private.log').write_text('not shipped')
        (data / 'iceedge.sqlite3').write_text('accounts never shipped')
        manifest = actions_state.pack(data, root / 'state')
        names = {entry['path'] for entry in manifest['files']}
        assert {'goals/fixed-pair.json', 'goals/predictions.sqlite3', 'operations/learning_history.jsonl'} <= names
        assert 'iceedge.sqlite3' not in names and 'operations/private.log' not in names
        actions_state.unpack(root / 'state', root / 'restored')
        with sqlite3.connect(root / 'restored' / 'goals' / 'predictions.sqlite3') as db:
            assert db.execute('SELECT x FROM t').fetchone() == (1,)
        with open(root / 'state' / 'data.tar', 'r+b') as handle:  # a corrupted download must not unpack
            handle.seek(600)
            handle.write(b'X')
        try:
            actions_state.unpack(root / 'state', root / 'other')
            raise AssertionError('corrupted state unpacked')
        except ValueError:
            pass


def _request(application, path, method='GET', body=None, cookie=None, port=8171):
    raw = json.dumps(body).encode() if body is not None else b''
    environ = {'REQUEST_METHOD': method, 'PATH_INFO': path.split('?')[0],
               'QUERY_STRING': path.split('?', 1)[1] if '?' in path else '', 'REMOTE_ADDR': '127.0.0.1',
               'HTTP_HOST': f'127.0.0.1:{port}', 'wsgi.input': io.BytesIO(raw)}
    if body is not None:
        environ.update(CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(raw)))
    if cookie:
        environ['HTTP_COOKIE'] = cookie
    result = {}

    def start_response(status, headers):
        result.update(status=status, headers=headers)
    result['body'] = b''.join(application(environ, start_response))
    return result


def check_postgres_store_and_slim_server(url):
    os.environ['DATABASE_URL'] = url
    import db_backend
    import web_snapshots
    import page_render
    import render_web
    with db_backend.postgres_connection() as connection:
        connection.raw.execute('DROP TABLE IF EXISTS web_snapshots, web_snapshot_runs')
        connection.raw.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE email LIKE '%@render-test.invalid')")
        connection.raw.execute("DELETE FROM users WHERE email LIKE '%@render-test.invalid'")
    today = render_web.current_game_day().isoformat()
    status = {'teams': [{'abbreviation': 'TOR'}, {'abbreviation': 'MTL'}], 'archive_seasons': []}
    live = {'games': [], 'polled_at': 'old', 'data_age_seconds': 0, 'feed_stale': False}
    rows = [('GET /', 200, 'text/html; charset=utf-8', b'<html>dashboard</html>'),
            ('GET /api/status', 200, 'application/json; charset=utf-8', json.dumps(status).encode()),
            (f'GET /api/live?date={today}', 200, 'application/json; charset=utf-8', json.dumps(live).encode()),
            (f'GOALS {today}', 200, 'application/json; charset=utf-8', b'{"games":[]}'),
            (f'PREDICT {today} TOR MTL', 200, 'application/json; charset=utf-8', b'{"winner":"TOR"}'),
            ('GET /api/schedule?date=2000-01-01', 200, 'application/json; charset=utf-8', b'{"games":[]}')]
    first = web_snapshots.store(rows)
    assert first['written'] == len(rows), first
    again = web_snapshots.store(rows, ('GET /api/schedule',), {row[0] for row in rows[:-1]})
    assert again['written'] == 0 and again['unchanged'] == len(rows) and again['deleted'] == 1, again
    assert web_snapshots.fetch('GET /api/schedule?date=2000-01-01') is None
    web_snapshots.record_run('cycle', '2026-12-16T00:00:00+00:00', again, 1.5, True)
    assert web_snapshots.size_report()['database_bytes'] > 0

    application, service = render_web.create_application(8171)
    service.live_scores = render_web.LiveScores(opener=lambda url: {'games': []})  # no network in tests
    assert _request(application, '/health')['status'].startswith('200')
    assert _request(application, '/')['status'].startswith('303')  # signed out -> /login
    assert _request(application, '/api/status')['status'].startswith('401')
    signup = _request(application, '/api/auth/signup', 'POST',
                      {'email': 'reader@render-test.invalid', 'password': 'A-long-test-password-123'})
    assert signup['status'].startswith('200'), signup
    cookie = next(value.split(';')[0] for name, value in signup['headers']
                  if name == 'Set-Cookie' and value.startswith('ie_session='))
    home = _request(application, '/', cookie=cookie)
    assert home['status'].startswith('303') and dict(home['headers'])['Location'] == '/live', home
    page = _request(application, '/live', cookie=cookie)
    assert page['status'].startswith('200') and page['body'] == page_render.render_page('/live').encode(), page['status']
    assert dict(page['headers'])['Content-Security-Policy'].startswith("default-src 'self'")
    payload = json.loads(_request(application, f'/api/live?date={today}', cookie=cookie)['body'])
    assert payload['polled_at'] != 'old' and payload['data_age_seconds'] >= 0
    assert json.loads(_request(application, f'/api/goals?sport=nhl&competition=nhl&action=board&date={today}',
                                cookie=cookie)['body']) == {'games': []}
    assert json.loads(_request(application, '/api/predict', 'POST', {'home': 'tor', 'away': 'MTL', 'game_date': today},
                               cookie)['body']) == {'winner': 'TOR'}
    future = (render_web.current_game_day() + timedelta(days=1)).isoformat()
    error = _request(application, '/api/predict', 'POST', {'home': 'TOR', 'away': 'MTL', 'game_date': future}, cookie)
    assert error['status'].startswith('400') and b'Future-day' in error['body']
    error = _request(application, '/api/predict', 'POST', {'home': 'TOR', 'away': 'XXX', 'game_date': today}, cookie)
    assert b'Select two current NHL teams.' in error['body']
    missing = _request(application, '/api/schedule?date=2099-01-01', cookie=cookie)
    assert missing['status'].startswith('400') and b'not available' in missing['body']
    # Team letters replaced the league artwork (26 Dec 2026): no logo file is served any more.
    assert _request(application, '/logos/TOR.svg', cookie=cookie)['status'].startswith('404')
    assert _request(application, '/ready')['status'].startswith('200')
    login = _request(application, '/api/auth/login', 'POST',
                     {'email': 'reader@render-test.invalid', 'password': 'wrong-password-123456'})
    assert login['status'].startswith('401')
    assert _request(application, '/', port=9999)['status'].startswith('421')  # foreign Host header
    service.server_close()


def check_live_scores_overlay():
    """Fresh NHL scores fill only display fields of open games; finals, picks and failures keep the copy."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'deploy'))
    import render_web
    calls = []
    feed = {'games': [{'id': 1, 'gameState': 'LIVE', 'awayTeam': {'score': 2}, 'homeTeam': {'score': 1},
                       'periodDescriptor': {'number': 2, 'periodType': 'REG'}, 'clock': {'timeRemaining': '05:10'}},
                      {'id': 2, 'gameState': 'OFF', 'awayTeam': {'score': 9}, 'homeTeam': {'score': 9}}]}
    scores = render_web.LiveScores(opener=lambda url: calls.append(url) or feed)
    games, checked = scores.get('2026-12-21')
    scores.get('2026-12-21')
    assert len(calls) == 1 and calls[0].endswith('/v1/score/2026-12-21')  # cached for 60 s
    payload = {'games': [{'game_id': 1, 'state': 'FUT', 'away_score': 0, 'home_score': 0, 'pregame_winner': 'TOR',
                          'pregame_result': 'pending'},
                         {'game_id': 2, 'state': 'OFF', 'away_score': 3, 'home_score': 2, 'pregame_result': 'true'}]}
    assert scores.overlay(payload, games, checked)
    live, final = payload['games']
    assert (live['state'], live['away_score'], live['home_score'], live['clock']) == ('LIVE', 2, 1, '05:10')
    assert live['pregame_winner'] == 'TOR' and live['pregame_result'] == 'pending'
    assert final == {'game_id': 2, 'state': 'OFF', 'away_score': 3, 'home_score': 2, 'pregame_result': 'true'}
    broken = render_web.LiveScores(opener=lambda url: (_ for _ in ()).throw(TimeoutError()))
    assert broken.get('2026-12-21')[0] is None
    untouched = {'games': [{'game_id': 1, 'state': 'FUT'}]}
    assert not broken.overlay(untouched, None, checked) and untouched == {'games': [{'game_id': 1, 'state': 'FUT'}]}


def main():
    check_live_scores_overlay()
    check_slim_server_is_light()
    check_one_pass()
    check_state_round_trip()
    url = os.getenv('ICEEDGE_TEST_DATABASE_URL', '')
    if url:
        check_postgres_store_and_slim_server(url)
        print('render deploy checks passed (with Postgres)')
    else:
        print('render deploy checks passed (Postgres checks skipped: set ICEEDGE_TEST_DATABASE_URL)')


if __name__ == '__main__':
    main()
