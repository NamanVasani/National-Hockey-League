"""Isolated request concurrency, negative routing and basic semantic checks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import threading
from unittest.mock import Mock, patch

import app
import auth
import audit_dependencies
import pandas as pd
from production import WSGIHandler


def check_requests():
    with TemporaryDirectory() as directory, patch.object(auth, 'DB_PATH', Path(directory) / 'accounts.sqlite3'):
        user = auth.create_user('quality@example.test', 'Isolated-test-password9')
        cookie = 'ie_session=' + auth.issue_session(user['id'])
        game_day = app.current_game_day()
        predictor = SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=game_day,
            active_teams=[], archive_seasons=lambda: [], fixtures=Mock(return_value=[]))
        service = app.LocalServer(('127.0.0.1', 8000), app.AppHandler, predictor, False)
        service.server_port = 8000

        def request(index, path=None, host='127.0.0.1:8000', method='GET'):
            paths = ['/live', '/schedule', '/predictions', '/my-team', '/api/status', '/api/live?date=' + game_day.isoformat()]
            return WSGIHandler({'REQUEST_METHOD': method, 'PATH_INFO': (path or paths[index % len(paths)]).split('?')[0],
                'QUERY_STRING': (path or paths[index % len(paths)]).partition('?')[2],
                'REMOTE_ADDR': f'127.0.0.{index % 8 + 1}', 'HTTP_HOST': host, 'HTTP_COOKIE': cookie,
                'wsgi.input': BytesIO(b'')}, service)
        try:
            with ThreadPoolExecutor(max_workers=8) as executor:
                responses = list(executor.map(request, range(256)))
            assert all(response.status.startswith('200') for response in responses)
            assert all(any(name == 'Content-Security-Policy' for name, _ in response.response_headers)
                       for response in responses)
            for path in ('/.env', '/data/iceedge.sqlite3', '/nhl_model_final.joblib', '/SECURITY.md', '/../../etc/passwd',
                         '/data/evaluations/prospective_report.json', '/data/evaluations/pregame_comparison_report_f6.json'):
                assert request(0, path).status.startswith('404')
            assert request(0, '/health', host='attacker.invalid').status.startswith('421')
            assert request(0, '/health', method='PUT').status.startswith('405')
            assert request(0, '/api/schedule?date=2026-10-05&date=2026-10-06').status.startswith('400')
            for path, mime in (('/motion.js', 'text/javascript; charset=utf-8'), ('/arena-realistic.png', 'image/png'),
                               ('/arena-player.png', 'image/png'),
                               ('/arena.js', 'text/javascript; charset=utf-8'), ('/iceedge-mark.svg', 'image/svg+xml'), ('/ice-goal.mp4', 'video/mp4'),
                               ('/ice-goal-poster.png', 'image/png'), ('/iceedge-cinematic.mp4', 'video/mp4'),
                               ('/iceedge-cinematic-poster.png', 'image/png')):
                asset = request(0, path)
                assert asset.status.startswith('200') and asset.body
                assert ('Content-Type', mime) in asset.response_headers
            assert json.loads(request(0, '/api/live?date=' + game_day.isoformat()).body)['games'] == []
            for _ in range(120):
                service.rate_limited('limit-check')
            assert service.rate_limited('limit-check')
        finally:
            service.server_close()


def check_semantics():
    class Page(HTMLParser):
        def __init__(self):
            super().__init__()
            self.headings = 0
            self.label_depth = 0
            self.viewport = False
        def handle_starttag(self, tag, attributes):
            attributes = dict(attributes)
            if tag == 'h1':
                self.headings += 1
            if tag == 'label':
                self.label_depth += 1
            if tag == 'meta' and attributes.get('name') == 'viewport':
                self.viewport = 'width=device-width' in attributes['content']
            if tag in ('input', 'select'):
                assert self.label_depth or attributes.get('aria-label'), 'Unlabelled form control'
            if tag == 'img':
                assert 'alt' in attributes, 'Image lacks alternative text'
        def handle_endtag(self, tag):
            if tag == 'label':
                self.label_depth -= 1
    for html in [app.render_page(route) for route in app.PAGE_ROUTES] + [(app.WEB_DIR / name).read_text() for name in ('login.html', 'verify-email.html')]:
        page = Page()
        page.feed(html)
        assert page.headings == 1 and page.viewport
        assert 'class="skip-link"' in html
    css = (app.WEB_DIR / 'app.css').read_text()
    assert ':focus-visible' in css and 'prefers-reduced-motion:reduce' in css


def check_historical_shootout_score():
    predictor = object.__new__(app.Predictor)
    predictor._cache_lock = threading.Lock()
    predictor._feed_lock = app.defaultdict(threading.RLock)
    predictor._feed_retry = {}
    predictor._history_cache = {}
    predictor.latest_season = 20262027
    predictor.names = {'WPG': 'Winnipeg Jets', 'PIT': 'Pittsburgh Penguins'}
    predictor.names_by_id = {52: 'Winnipeg Jets', 5: 'Pittsburgh Penguins'}
    predictor.abbreviations_by_id = {52: 'WPG', 5: 'PIT'}
    predictor.active_ids = {'WPG': 52}
    predictor.teams = pd.DataFrame([{'game_id': 1, 'team_id': team, 'date_time_GMT': pd.Timestamp('2025-10-08', tz='UTC'),
        'season': 20252026, 'HoA': side, 'won': won, 'settled_in': 'SO', 'goals': 2}
        for team, side, won in ((52, 'away', True), (5, 'home', False))])
    standing = {'teamAbbrev': {'default': 'WPG'}, **dict.fromkeys([
        'gamesPlayed', 'wins', 'losses', 'otLosses', 'points', 'goalFor', 'goalAgainst', 'streakCount',
        'l10Wins', 'l10Losses', 'l10OtLosses'], 1), 'streakCode': 'W'}
    game = {'id': 1, 'gameType': 2, 'gameState': 'OFF', 'gameDate': '2025-10-08',
            'awayTeam': {'abbrev': 'WPG', 'score': 3}, 'homeTeam': {'abbrev': 'PIT', 'score': 2},
            'periodDescriptor': {'periodType': 'SO'}}
    with patch.object(app, 'fetch_standings', return_value=[standing]), \
            patch.object(app, 'fetch_team_schedule', side_effect=[[game], []]) as schedule:
        record = predictor.team_history('WPG')['games'][0]
        assert record['team_score'] == 3 and record['opponent_score'] == 2 and record['result'] == 'W'
        assert [call.args[1] for call in schedule.call_args_list] == [20252026, 20262027]


def check_dependency_scan_boundaries():
    distribution = SimpleNamespace(metadata={'Name': 'example-package'}, version='1.0')
    with patch.object(audit_dependencies.importlib.metadata, 'distributions', return_value=[distribution]), \
            patch.object(audit_dependencies, 'urlopen') as open_url:
        response = open_url.return_value.__enter__.return_value
        response.read.return_value = b'{"results":[{}]}'
        assert audit_dependencies.audit() == {'packages_checked': 1, 'findings': []}
        request = open_url.call_args.args[0]
        assert set(json.loads(request.data)) == {'queries'}
        response.read.return_value = b'{"results":[{"vulns":[{"id":"example-advisory"}]}]}'
        assert audit_dependencies.audit()['findings'][0]['id'] == 'example-advisory'
        for invalid in (b'{"results":[]}', b'{"results":[null]}', b' ' * 1_000_001):
            response.read.return_value = invalid
            try:
                audit_dependencies.audit()
                raise AssertionError('Incomplete/oversized scan was accepted')
            except RuntimeError:
                pass


if __name__ == '__main__':
    check_requests()
    check_semantics()
    check_historical_shootout_score()
    check_dependency_scan_boundaries()
    print('256 concurrent isolated requests, negative routes and basic accessibility semantics: OK')
