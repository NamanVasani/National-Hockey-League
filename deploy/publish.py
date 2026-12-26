"""Ask the full app for every page and JSON answer the site shows, and save the exact bytes to Postgres.

Runs inside GitHub Actions (deploy/actions_job.py) after the pipeline step. Requests go through the real
AppHandler code (production.WSGIHandler) as a signed-in reader, so the stored answers are byte-for-byte what the
local app returns. deploy/render_web.py serves them.

Scope 'full' (daily) covers every day/team/season window; 'recent' (every ~30 min) refreshes only what changes
during a game day. Both always refresh today's 'Will my team win?' table (all 32 x 31 home/away matchups).
"""
from datetime import date, timedelta
import io
import json
import logging
import sys
from pathlib import Path
from urllib.parse import urlencode

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import auth  # noqa: E402
import web_snapshots  # noqa: E402

LOG = logging.getLogger('publish')
READER = {'id': 'snapshot-reader', 'email': 'snapshot-reader@iceedge.invalid'}
LIVE_DAYS = 30          # /api/live accepts today-30 .. today (same rule as app.py)
SCHEDULE_PAST, SCHEDULE_AHEAD = 30, 60
GAME_CENTRE_PAST = 7
# Prefixes a full run owns: keys under them that leave the windows are deleted.
OWNED = ('GET /', 'GOALS ', 'PREDICT ')


def _handler_class():
    from production import WSGIHandler

    class Reader(WSGIHandler):
        def _user(self):  # a signed-in reader without touching the accounts table
            return READER
    return Reader


def request(service, path, query=None, method='GET', body=None):
    """Run one request through the real handler; returns (status, content_type, body bytes)."""
    handler = _handler_class()
    raw = json.dumps(body).encode() if body is not None else b''
    environ = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'QUERY_STRING': urlencode(query or {}),
               'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': f'127.0.0.1:{service.server_port}',
               'wsgi.input': io.BytesIO(raw)}
    if body is not None:
        environ.update(CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(raw)))
    response = handler(environ, service)
    content_type = dict(response.response_headers).get('Content-Type', 'application/octet-stream')
    return int(response.status.split()[0]), content_type, response.body


def _days(first, last):
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def collect(service, scope='recent', today=None):
    """Return the snapshot rows and the set of keys a full run keeps."""
    from app import PAGE_ROUTES, current_game_day
    from goal_prediction import NHL_GOAL_PERFORMANCE_START
    service.rate_limited = lambda *args, **kwargs: False  # one reader makes ~1,500 requests
    today = today or current_game_day()
    rows = []

    def get(path, query=None, key=None):
        status, content_type, body = request(service, path, query)
        rows.append((key or web_snapshots.key_for(path, urlencode(query or {})), status, content_type, body))
        return status, body

    full = scope == 'full'
    for path in PAGE_ROUTES:
        get(path)
    for path in ('/api/status', '/api/model-info', '/api/predictions', '/api/backtest', '/api/nhl/standings'):
        get(path)
    rows.append(('GET /api/admin/summary', 200, 'application/json; charset=utf-8',
                 json.dumps(_admin_summary(service), allow_nan=False, separators=(',', ':')).encode()))
    status = json.loads(rows[len(PAGE_ROUTES)][3])
    teams = [team['abbreviation'] for team in status.get('teams', [])]

    recent = today - timedelta(days=2)
    performance_start = date.fromisoformat(auth.PERFORMANCE_START_DATE)
    for day in _days(performance_start if full else max(recent, performance_start), today):
        get('/api/estimates', {'date': day.isoformat()})
    game_ids = set()
    for day in _days(today - timedelta(days=LIVE_DAYS if full else 2), today):
        code, body = get('/api/live', {'date': day.isoformat()})
        if code == 200 and day >= today - timedelta(days=GAME_CENTRE_PAST):
            game_ids.update(game['game_id'] for game in json.loads(body)['games'])
    for day in _days(today - timedelta(days=SCHEDULE_PAST if full else 1),
                     today + timedelta(days=SCHEDULE_AHEAD if full else 2)):
        code, body = get('/api/schedule', {'date': day.isoformat()})
        if code == 200 and day <= today + timedelta(days=1):
            game_ids.update(game['game_id'] for game in json.loads(body)['games'])
    goal_start = date.fromisoformat(NHL_GOAL_PERFORMANCE_START)
    # Every run refreshes all goal days: it takes ~5 s for the season so far, and a rule or release change must not
    # leave older days on the old numbers until the next daily run (26 Dec 2026).
    for day in _days(goal_start, today + timedelta(days=1)):
        LOG.info('goals board %s', day)
        get('/api/goals', {'sport': 'nhl', 'competition': 'nhl', 'action': 'board', 'date': day.isoformat()},
            key=f'GOALS {day.isoformat()}')
    # Game centre pages are slow NHL downloads (3 per game); fetch a few at once like several visitors would.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        for key, (code, content_type, body) in zip(
                [web_snapshots.key_for('/api/nhl/game-centre', urlencode({'game': str(g)})) for g in sorted(game_ids)],
                pool.map(lambda g: request(service, '/api/nhl/game-centre', {'game': str(g)}), sorted(game_ids))):
            rows.append((key, code, content_type, body))
    if full:
        for season in status.get('archive_seasons', []):
            get('/api/archive', {'season': str(season['season'])})
        for team in teams:
            get('/api/history', {'team': team})
    for home in teams:
        for away in teams:
            if home != away:
                code, content_type, body = request(service, '/api/predict', method='POST',
                                                   body={'home': home, 'away': away, 'game_date': today.isoformat()})
                rows.append((f'PREDICT {today.isoformat()} {home} {away}', code, content_type, body))
    keep = {row[0] for row in rows} if full else None
    return rows, keep


def _admin_summary(service):
    import admin
    return admin.summary(service)


def publish(service, scope='recent', today=None):
    rows, keep = collect(service, scope, today)
    counts = web_snapshots.store(rows, OWNED if keep is not None else (), keep)
    LOG.info('published %s rows: %s', len(rows), counts)
    return {**counts, 'rows': len(rows)}
