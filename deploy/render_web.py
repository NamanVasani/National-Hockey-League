"""Slim hosted web server for Render's free plan (512 MB): accounts + pages + JSON, no models.

Sign-in, sign-up, sessions, password recovery, email verification and admin account tools run the same shared
code as the local app (web_common.CommonHandler, auth.py, Postgres via DATABASE_URL). Every prediction page and
JSON answer is read from the web_snapshots table, which GitHub Actions fills by asking the full app
(deploy/publish.py). Nothing here imports pandas, scikit-learn or model files.

    DATABASE_URL=postgresql://... ICEEDGE_HOST=0.0.0.0 PORT=10000 python deploy/render_web.py
"""
from datetime import date, datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import auth  # noqa: E402
import db_backend  # noqa: E402
import page_render  # noqa: E402
import web_snapshots  # noqa: E402
from web_common import (HOME_PAGE, PAGE_ROUTES, AccountServerMixin, CommonHandler, WSGIAdapter,  # noqa: E402
                        hosted_options, wsgi_application)

NHL_TIMEZONE = ZoneInfo('America/New_York')
LIVE_CACHE_SECONDS = 15
STALE_AFTER_SECONDS = 3 * 3600  # /ready fails when Actions has not published for 3 hours
NOT_READY = 'This view is being prepared online. Try again in a few minutes.'
OUT_OF_WINDOW = 'This day is not available in the online app yet. Choose a nearer date.'


def current_game_day(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(NHL_TIMEZONE).date()


class SnapshotCache:
    """Tiny in-memory cache so a page burst does not query Postgres for the same answer repeatedly."""

    def __init__(self, seconds=20, limit=256):
        self.seconds, self.limit, self.items, self.lock = seconds, limit, {}, threading.Lock()

    def get(self, key):
        now = time.monotonic()
        with self.lock:
            hit = self.items.get(key)
            if hit and now - hit[0] < self.seconds:
                return hit[1]
        value = web_snapshots.fetch(key)
        with self.lock:
            if len(self.items) >= self.limit:
                self.items.clear()
            self.items[key] = (now, value)
        return value


class LiveScores:
    """Fresh scores for display only (21 Dec): the published copy is up to ~35 min old, so for today's and
    yesterday's NHL dates the server asks the free public NHL score feed itself (60 s cache, 4 s timeout).
    It only fills score/state/period/clock of games that are not final in the copy; predictions, picks,
    results and anything recorded are never touched. Any failure falls back to the published copy."""
    URL = 'https://api-web.nhle.com/v1/score/{day}'

    def __init__(self, seconds=60, timeout=4, opener=None):
        self.seconds, self.timeout, self.items, self.lock = seconds, timeout, {}, threading.Lock()
        self.opener = opener or self._open

    def _open(self, url):
        with urlopen(Request(url, headers={'User-Agent': 'IceEdge/1.0'}), timeout=self.timeout) as response:
            return json.loads(response.read(2_000_000))

    def get(self, day):
        now = time.monotonic()
        with self.lock:
            hit = self.items.get(day)
            if hit and now - hit[0] < self.seconds:
                return hit[1], hit[2]
        try:
            games = {}
            for game in self.opener(self.URL.format(day=day)).get('games', []):
                clock, period = game.get('clock') or {}, game.get('periodDescriptor') or {}
                games[int(game['id'])] = {
                    'state': game['gameState'], 'away_score': int((game.get('awayTeam') or {}).get('score') or 0),
                    'home_score': int((game.get('homeTeam') or {}).get('score') or 0),
                    'period': period.get('number'), 'period_type': period.get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''), 'in_intermission': bool(clock.get('inIntermission'))}
        except Exception as exc:  # network, timeout, bad JSON: keep the published copy
            logging.getLogger(__name__).warning('Live score check skipped: %s', type(exc).__name__)
            games = None
        checked = datetime.now(timezone.utc)
        with self.lock:
            if len(self.items) > 8:
                self.items.clear()
            self.items[day] = (now, games, checked)
        return games, checked

    @staticmethod
    def overlay(payload, games, checked):
        """Copy fresh display fields onto games that are still open in the published copy."""
        if not games:
            return False
        changed = False
        for game in payload.get('games') or []:
            fresh = games.get(game.get('game_id'))
            if not fresh or game.get('state') in ('OFF', 'FINAL') or fresh['state'] in ('FUT', 'PRE') and game.get('state') not in ('FUT', 'PRE'):
                continue
            state = 'OFF' if fresh['state'] in ('OFF', 'FINAL') else fresh['state']
            game.update({key: fresh[key] for key in ('away_score', 'home_score', 'period', 'period_type', 'clock')})
            game['state'] = state
            changed = True
        payload['scores_checked_at'] = checked.isoformat()
        return changed


class SlimServer(AccountServerMixin, ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, bind_and_activate=True):
        self.init_accounts()
        self.snapshots = SnapshotCache()
        self.live_scores = LiveScores()
        super().__init__(address, handler, bind_and_activate=bind_and_activate)

    def server_close(self):
        self._mail_pool.shutdown(wait=False, cancel_futures=True)
        super().server_close()


class SlimHandler(CommonHandler):
    def _allowed_host(self):
        # Render's own health checker may use an internal host name; /health reveals nothing.
        return self.path == '/health' or super()._allowed_host()

    def _snapshot(self, key):
        return self.server.snapshots.get(key)

    def _send_snapshot(self, key, missing=NOT_READY, rewrite=None):
        hit = self._snapshot(key)
        if hit is None:
            self._json(400 if missing == OUT_OF_WINDOW else 503, {'error': missing})
            return
        status, content_type, body, captured_at = hit
        if rewrite and status == 200:
            body = rewrite(body, captured_at)
        self._send_bytes(status, body, content_type)

    def _fixed_goals(self):
        """Whether the fixed goal model is active, as last published by the full app (its file is not on this server)."""
        try:
            hit = self._snapshot(web_snapshots.key_for('/goal-prediction'))
        except Exception as exc:  # database hiccup: the page itself still opens
            logging.getLogger(__name__).warning('Goal page check skipped: %s', type(exc).__name__)
            hit = None
        return hit is None or hit[0] != 200 or b'/fixed-goals.js' in hit[2]

    def _send_page(self, path):
        fixed = path in ('/goal-prediction', '/goal-performance') and self._fixed_goals()
        self._send_bytes(200, page_render.render_page(path, fixed_goals=fixed).encode('utf-8'),
                         'text/html; charset=utf-8')

    def _status(self):
        hit = self._snapshot('GET /api/status')
        return json.loads(hit[2]) if hit and hit[0] == 200 else {}

    def _active_teams(self):
        return self._status().get('teams', [])

    def _admin_summary(self):
        hit = self._snapshot('GET /api/admin/summary')
        if hit is None:
            raise ValueError(NOT_READY)
        return json.loads(hit[2])

    def _live_fields(self, body, captured_at, game_date=None):
        # The full app reports how old its live feed is; online that is the age of the last published copy.
        payload = json.loads(body)
        age = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(captured_at)).total_seconds())
        payload.update(polled_at=datetime.now(timezone.utc).isoformat(), data_age_seconds=round(age, 1),
                       feed_stale=age >= LIVE_CACHE_SECONDS)
        live = getattr(self.server, 'live_scores', None)
        if live and game_date is not None and current_game_day() - game_date <= timedelta(days=1):
            games, checked = live.get(game_date.isoformat())
            if games is not None:
                live.overlay(payload, games, checked)
                fresh = max(0.0, (datetime.now(timezone.utc) - checked).total_seconds())
                payload.update(data_age_seconds=round(fresh, 1), feed_stale=False)
        return json.dumps(payload, allow_nan=False, separators=(',', ':')).encode('utf-8')

    def _one(self, parsed, name):
        query = parse_qs(parsed.query, keep_blank_values=True)
        if set(query) != {name} or len(query[name]) != 1:
            raise ValueError({'date': 'Exactly one date parameter is required.',
                              'season': 'Exactly one NHL archive season is required.',
                              'team': 'Exactly one team parameter is required.',
                              'game': 'Exactly one game parameter is required.'}[name])
        return query[name][0]

    def _app_get(self, parsed):
        path = parsed.path
        if path == '/ready':
            try:
                hit = self._snapshot('META published_at')
                with auth._db() as connection:
                    connection.execute('SELECT 1 FROM users LIMIT 1').fetchone()
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(hit[3])).total_seconds() if hit else None
                ready = age is not None and age < STALE_AFTER_SECONDS
            except Exception:
                ready, age = False, None
            self._json(200 if ready else 503, {'status': 'ok' if ready else 'unavailable',
                                               'published_seconds_ago': None if age is None else round(age)})
            return True
        if path == '/':
            self._redirect(HOME_PAGE if self._user() else '/login')
            return True
        if path in PAGE_ROUTES:
            if not self._user():
                self._redirect('/login')
                return True
            query = parse_qs(parsed.query)
            sport, competition = query.get('sport', ['nhl'])[0], query.get('competition', [None])[0]
            if sport != 'nhl' or competition not in (None, 'nhl', 'auto'):
                self._redirect('/' if sport != 'nhl' else path)
                return True
            self._send_page(path)
            return True
        api = {'/api/backtest', '/api/goals', '/api/model-info', '/api/status', '/api/schedule', '/api/live',
               '/api/estimates', '/api/predictions', '/api/archive', '/api/history', '/api/nhl/standings',
               '/api/nhl/game-centre'}
        if path not in api:
            return False
        if not self._user():
            self._json(401, {'error': 'Sign in to continue.'})
            return True
        if path in ('/api/backtest', '/api/model-info', '/api/status', '/api/predictions', '/api/nhl/standings'):
            if path == '/api/nhl/standings' and parsed.query:
                raise ValueError('Standings take no parameters.')
            self._send_snapshot(web_snapshots.key_for(path))
        elif path == '/api/goals':
            query = parse_qs(parsed.query, keep_blank_values=True)
            if any(len(values) != 1 for values in query.values()):
                raise ValueError('Duplicate score request parameter.')
            if query.get('sport', ['nhl'])[0] != 'nhl' or query.get('competition', [None])[0] not in (None, 'nhl'):
                raise ValueError('Only the NHL is available.')
            action = query.get('action', ['status'])[0]
            allowed = {'status': set(), 'performance': set(), 'board': {'date'}}
            if action == 'performance' and 'date' in query:
                allowed['performance'] = {'date'}
            if action not in allowed or set(query) - {'sport', 'competition', 'action'} != allowed[action]:
                raise ValueError('Invalid score request parameters.')
            day = query.get('date', [str(current_game_day())])[0]
            date.fromisoformat(day)
            # With the fixed NHL pair active, the full app answers every action with the same day board.
            self._send_snapshot(f'GOALS {day}', OUT_OF_WINDOW)
        elif path in ('/api/live', '/api/estimates'):
            game_date = date.fromisoformat(self._one(parsed, 'date'))
            today = current_game_day()
            earliest = (date.fromisoformat(auth.PERFORMANCE_START_DATE) if path == '/api/estimates'
                        else today - timedelta(days=30))
            if game_date > today or game_date < earliest:
                raise ValueError(f'Choose a game day from {earliest} through {today}.')
            self._send_snapshot(web_snapshots.key_for(path, urlencode({'date': game_date.isoformat()})),
                                rewrite=lambda body, captured: self._live_fields(body, captured, game_date))
        else:
            name = {'/api/schedule': 'date', '/api/archive': 'season', '/api/history': 'team',
                    '/api/nhl/game-centre': 'game'}[path]
            value = self._one(parsed, name)
            self._send_snapshot(web_snapshots.key_for(path, urlencode({name: value})),
                                OUT_OF_WINDOW if name in ('date', 'game') else NOT_READY)
        return True

    def _predict(self):
        try:
            payload = self._read_json()
            if not isinstance(payload, dict) or set(payload) != {'home', 'away', 'game_date'}:
                raise ValueError('Only home, away and game_date are accepted.')
            try:
                target = date.fromisoformat(str(payload['game_date']))
            except (TypeError, ValueError) as exc:
                raise ValueError('Use a real date in YYYY-MM-DD format.') from exc
            today = current_game_day()
            if target < today:
                raise ValueError('The live predictor accepts today or a future game date.')
            if target > today + timedelta(days=365):
                raise ValueError('Game date must be within the next 365 days.')
            if target > today:
                raise ValueError('Future-day predictions appear on that game day, after prior results are learned.')
            home, away = str(payload['home']).upper(), str(payload['away']).upper()
            active = {team['abbreviation'] for team in self._active_teams()}
            if home not in active or away not in active:
                raise ValueError('Select two current NHL teams.')
            if home == away:
                raise ValueError('Home and away teams must be different.')
            self._send_snapshot(f'PREDICT {target.isoformat()} {home} {away}')
        except (json.JSONDecodeError, RuntimeError, TypeError, ValueError) as exc:
            self._json(400, {'error': str(exc)})


class SlimWSGIHandler(WSGIAdapter, SlimHandler):
    """SlimHandler behind Waitress."""


def configure():
    if not db_backend.using_postgres():
        raise SystemExit('Set DATABASE_URL to the Supabase Postgres connection string (see deploy/RENDER.md).')
    origin = os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/')
    if auth.production_mode() and not origin.startswith('https://'):
        raise SystemExit('ICEEDGE_ENV=production needs ICEEDGE_PUBLIC_ORIGIN (https://...) for secure cookies.')
    auth.bootstrap_admin()


def create_application(port):
    service = SlimServer(('127.0.0.1', port), SlimHandler, bind_and_activate=False)
    service.server_port = port
    return wsgi_application(service, SlimWSGIHandler), service


def main():
    from waitress import serve
    logging.basicConfig(level=logging.INFO)
    configure()
    options = hosted_options()
    if os.getenv('PORT'):  # local runs too: never fall back to the Mac app's port 8000 when PORT is given
        options['port'] = int(os.environ['PORT'])
    if os.getenv('ICEEDGE_HOST'):
        options['threads'] = int(os.getenv('WEB_THREADS', '4'))
    application, _ = create_application(options['port'])
    serve(application, **options)


if __name__ == '__main__':
    main()
