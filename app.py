"""Hardened local-only web app for the NHL pregame prediction model."""

import argparse
import errno
from http.cookies import SimpleCookie
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import shlex
import tempfile
import threading
import time
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

import joblib
import pandas as pd

import auth
from validate_models import write_prospective_report
from live_model import (trained_probability, completed_ids as live_completed_ids,
                        refresh_completed_games as refresh_live_model)
from NHL import (assemble_dataset, build_goalie_features, build_team_features, load_and_clean,
                 predict_matchup, train_and_evaluate)
from update_data import (current_season, fetch_schedule, fetch_scores, fetch_standings,
                         fetch_team_schedule, fetch_season_games, validate_season,
                         update, atomic_csv, atomic_json)


PROJECT_DIR = Path(__file__).resolve().parent
WEB_DIR = PROJECT_DIR / 'web'
MAX_REQUEST_BYTES = 8 * 1024
MAX_FUTURE_DAYS = 365
SCHEDULE_CACHE_SECONDS = 60
LIVE_CACHE_SECONDS = 15
HISTORY_CACHE_SECONDS = 300
LEARNING_RETRY_SECONDS = 600
MAX_RATE_BUCKETS = 100000
SESSION_COOKIE = 'ie_session'
OAUTH_COOKIE = 'ie_oauth'
FINAL_STATES = {'OFF', 'FINAL'}
NHL_TIMEZONE = ZoneInfo('America/New_York')


def current_game_day(now=None):
    """NHL fixture dates use Eastern time, not the viewer's or UTC calendar day."""
    return (now or datetime.now(timezone.utc)).astimezone(NHL_TIMEZONE).date()


def final_game_winner(game):
    """Never settle a pick from missing, tied or invalid official final scores."""
    if game.get('gameState') not in FINAL_STATES:
        return None
    away, home = game['awayTeam'], game['homeTeam']
    scores = [team.get('score') for team in (away, home)]
    if any(not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 50 for score in scores) or scores[0] == scores[1]:
        return None
    return home['abbrev'] if scores[1] > scores[0] else away['abbrev']


PAGE_ROUTES = {
    '/': ('dashboard', 'Dashboard', 'Your edge on the ice.', 'Choose where the game takes you.'),
    '/live': ('live', 'Live Scores', 'Live scores & results', 'Scores, periods, goals and results—without prediction picks.'),
    '/predictions': ('predictions', 'Match Predictions', 'Match predictions', 'Today’s pregame picks and changing in-game estimates, in one place.'),
    '/my-team': ('my-team', 'Will My Team Win?', 'Will my team win?', 'Build your own matchup and explore your favourite team’s chances.'),
    '/schedule': ('schedule', 'Match Schedule', 'Match schedule', 'Browse past and upcoming NHL fixtures by date. No winner predictions here.'),
    '/performance': ('performance', 'Performance', 'Prediction performance', f'Performance since {auth.PERFORMANCE_START_DATE}, when the model changed.'),
    '/archive': ('archive', 'Season Archive', 'Complete season archive', 'Pick a season. Every played game, team, score and result.'),
    '/teams': ('teams', 'Team Records', 'Your team, in focus', 'Standings, recent form and previous game results.'),
}


def render_page(path):
    key, title, heading, description = PAGE_ROUTES[path]
    html = (WEB_DIR / 'index.html').read_text(encoding='utf-8')
    html = re.sub(r'<!-- page:([a-z-]+) -->(.*?)<!-- /page -->',
                  lambda match: match[2] if match[1] == key else '', html, flags=re.S)
    for placeholder, value in {'PAGE_KEY': key, 'PAGE_TITLE': title,
                               'PAGE_HEADING': heading, 'PAGE_DESCRIPTION': description,
                               'PERFORMANCE_START_DATE': auth.PERFORMANCE_START_DATE}.items():
        html = html.replace('{{' + placeholder + '}}', value)
    html = html.replace(f'href="{path}" data-nav',
                        f'href="{path}" data-nav class="active" aria-current="page"')
    return html


def load_environment(path):
    """Load local server settings without executing shell expressions."""
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition('=')
        key = key.strip()
        if not separator or not key.replace('_', '').isalnum() or not key[0].isalpha():
            raise ValueError('Invalid environment setting.')
        parts = shlex.split(value, comments=True)
        if len(parts) > 1:
            raise ValueError(f'Quote values containing spaces for {key}.')
        os.environ.setdefault(key, parts[0] if parts else '')


def live_home_probability(pregame, home_score, away_score, period, seconds_in_period,
                          game_state, include_version=False):
    """Use the trained in-game model; retain the old adjustment only before setup."""
    if game_state in FINAL_STATES:
        value = 1.0 if home_score > away_score else 0.0
        return (value, None) if include_version else value
    if game_state == 'FUT':
        return (pregame, None) if include_version else pregame
    trained = (trained_probability(home_score, away_score, max(1, period), seconds_in_period, include_version=True)
               if include_version else trained_probability(home_score, away_score, max(1, period), seconds_in_period))
    if trained is not None:
        return trained
    regulation_elapsed = min(3600, max(0, (max(1, period) - 1) * 1200 + (1200 - seconds_in_period)))
    progress = regulation_elapsed / 3600
    score_weight = .65 + 3.8 * progress ** 3
    logit = math.log(max(.01, min(.99, pregame)) / (1 - max(.01, min(.99, pregame))))
    probability = 1 / (1 + math.exp(-(logit + (home_score - away_score) * score_weight)))
    value = max(.01, min(.99, probability))
    return (value, None) if include_version else value


def local_path(path, label):
    """Resolve a configured path and refuse anything outside this project."""
    resolved = Path(path).resolve()
    if resolved != PROJECT_DIR and PROJECT_DIR not in resolved.parents:
        raise ValueError(f'{label} must be inside the project directory.')
    return resolved


def verified_model_bundle(model_path):
    """Only deserialize the locally trained model when its saved digest matches."""
    model_path = local_path(model_path, 'Model path')
    digest_path = model_path.with_suffix(model_path.suffix + '.sha256')
    if not model_path.is_file() or not digest_path.is_file():
        raise RuntimeError('Model or model checksum is missing; run NHL.py to rebuild it.')
    expected = digest_path.read_text(encoding='ascii').strip().lower()
    if len(expected) != 64 or any(character not in '0123456789abcdef' for character in expected):
        raise RuntimeError('Model checksum file is invalid; run NHL.py to rebuild it.')
    actual = hashlib.sha256(model_path.read_bytes()).hexdigest()
    if not hmac.compare_digest(actual, expected):
        raise RuntimeError('Model integrity check failed; refusing to load the artifact.')
    bundle = joblib.load(model_path)
    required = {'model', 'scaler', 'feat_cols', 'model_name', 'test_metrics'}
    if not isinstance(bundle, dict) or not required.issubset(bundle):
        raise RuntimeError('Model bundle has an unexpected structure.')
    return bundle, actual


def parse_live_date(value):
    """Accept only an ISO calendar date within the web app's live-use window."""
    try:
        parsed = date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError('Use a real date in YYYY-MM-DD format.') from exc
    today = current_game_day()
    if parsed < today:
        raise ValueError('The live predictor accepts today or a future game date.')
    if parsed > today + timedelta(days=MAX_FUTURE_DAYS):
        raise ValueError('Game date must be within the next 365 days.')
    return parsed


def future_forecast_state(target_date, today_games, learned_game_ids, today=None):
    """Gate future forecasts until today's full result batch has been learned."""
    today = today or current_game_day()
    if target_date <= today or not today_games:
        return 'ready'
    if any(game['state'] not in FINAL_STATES for game in today_games):
        return 'waiting'
    return ('learning' if any(game['game_id'] not in learned_game_ids for game in today_games)
            else 'ready')


class Predictor:
    def __init__(self, data_dir, model_path):
        data_dir = local_path(data_dir, 'Data directory')
        model_path = local_path(model_path, 'Model path')
        bundle, self.model_sha256 = verified_model_bundle(model_path)
        game, teams, goalies, team_info = load_and_clean(data_dir)
        self.data_dir, self.model_path = data_dir, model_path
        self.game_ids = set(game['game_id'].astype(int))
        self.game_count = len(self.game_ids)
        self.teams = build_team_features(game, teams,
            feature_version=bundle.get('feature_version', 'legacy_v1'))
        self.goalies = build_goalie_features(game, goalies)
        self.team_info = team_info
        self.model = bundle['model']
        self.scaler = bundle['scaler']
        self.features = bundle['feat_cols']
        self.data_cutoff = game['date_time_GMT'].max().date()
        self.model_name = str(bundle['model_name'])
        self.metrics = {key: float(value) for key, value in bundle['test_metrics'].items()}
        if not all(math.isfinite(value) for value in self.metrics.values()):
            raise RuntimeError('Model metrics contain non-finite values.')

        metadata_path = data_dir / 'metadata.json'
        self.refreshed_at = None
        if metadata_path.is_file():
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            self.refreshed_at = metadata.get('refreshed_at')

        latest_season = self.teams['season'].max()
        self.latest_season = int(latest_season)
        active_ids = set(self.teams.loc[self.teams['season'] == latest_season, 'team_id'])
        active = team_info[team_info['team_id'].isin(active_ids)].copy()
        self.active_teams = sorted([
            {'abbreviation': str(row.abbreviation), 'name': str(row.teamName),
             'team_id': int(row.team_id)}
            for row in active.itertuples()
        ], key=lambda team: team['name'])
        if len(self.active_teams) != 32:
            raise RuntimeError(f'Expected 32 active NHL teams, found {len(self.active_teams)}.')
        abbreviations = [team['abbreviation'] for team in self.active_teams]
        if len(set(abbreviations)) != len(abbreviations):
            raise RuntimeError('Active NHL team abbreviations are not unique.')
        self.names = dict(zip(active['abbreviation'], active['teamName']))
        self.active_ids = {team['abbreviation']: team['team_id'] for team in self.active_teams}
        unique_info = team_info.drop_duplicates('team_id', keep='last')
        self.names_by_id = dict(zip(unique_info['team_id'].astype(int), unique_info['teamName']))
        self.abbreviations_by_id = dict(zip(
            unique_info['team_id'].astype(int), unique_info['abbreviation']))
        self._schedule_cache = {}
        self._live_cache = {}
        self._history_cache = {}
        self._archive_cache = {}
        self._scores_cache = {}
        self._fixture_cache = {}
        self._cache_lock = threading.Lock()
        self._feed_lock = threading.RLock()
        self._feed_retry = {}

    def _shared_feed(self, name, key, lifetime, refresh):
        cache = getattr(self, name)
        retry_key = (name, key)
        now = time.monotonic()
        with self._cache_lock:
            cached = cache.get(key)
            if cached and now - cached[0] < lifetime:
                return cached[1]
            retry = self._feed_retry.get(retry_key)
            if retry and now < retry[0]:
                if cached and now - cached[0] <= max(lifetime, 60):
                    return cached[1]
                raise RuntimeError(retry[1])
        # A slow refresh occupies one caller; other viewers can use recent observed data.
        recent = cached and now - cached[0] <= max(lifetime, 60)
        if not self._feed_lock.acquire(blocking=not bool(recent)):
            return cached[1]
        try:
            now = time.monotonic()
            with self._cache_lock:
                cached = cache.get(key)
                if cached and now - cached[0] < lifetime:
                    return cached[1]
                retry = self._feed_retry.get(retry_key)
                if retry and now < retry[0]:
                    if cached and now - cached[0] <= max(lifetime, 60):
                        return cached[1]
                    raise RuntimeError(retry[1])
            try:
                value = refresh()
            except RuntimeError as error:
                with self._cache_lock:
                    if retry_key not in self._feed_retry and len(self._feed_retry) >= 128:
                        self._feed_retry.pop(next(iter(self._feed_retry)))
                    self._feed_retry[retry_key] = (time.monotonic() + LIVE_CACHE_SECONDS, str(error))
                if cached and time.monotonic() - cached[0] <= max(lifetime, 60):
                    return cached[1]
                raise
            with self._cache_lock:
                if key not in cache and len(cache) >= 128:
                    expired = next(iter(cache))
                    cache.pop(expired)
                    self._feed_retry.pop((name, expired), None)
                cache[key] = (time.monotonic(), value)
                self._feed_retry.pop(retry_key, None)
            return value
        finally:
            self._feed_lock.release()

    def predict(self, home, away, game_date):
        home, away = str(home).upper(), str(away).upper()
        active = {team['abbreviation'] for team in self.active_teams}
        if home not in active or away not in active:
            raise ValueError('Select two current NHL teams.')
        if home == away:
            raise ValueError('Home and away teams must be different.')
        scheduled = parse_live_date(game_date)
        result = predict_matchup(
            home, away, self.model, self.scaler, self.features, self.teams,
            self.goalies, self.team_info, pd.Timestamp(scheduled) + pd.Timedelta(hours=12),
            verbose=False)
        if result is None:
            raise ValueError('The selected matchup does not have enough history.')
        home_probability = float(result['home_win_probability'])
        if not math.isfinite(home_probability) or not 0 <= home_probability <= 1:
            raise RuntimeError('The model produced an invalid probability.')
        return {
            'home': home, 'away': away,
            'home_name': str(self.names[home]), 'away_name': str(self.names[away]),
            'home_probability': home_probability,
            'away_probability': 1 - home_probability,
            'winner': result['predicted_winner'],
            'winner_name': str(self.names[result['predicted_winner']]),
            'game_date': scheduled.isoformat(),
            'model_sha256': self.model_sha256,
        }

    def scheduled_predictions(self, game_date, refresh_snapshots=False):
        scheduled = parse_live_date(game_date)
        if (scheduled - self.data_cutoff).days > 3:
            raise ValueError('Live data is stale for this date. Run update_data.py and retrain first.')
        cache_key = scheduled.isoformat()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._schedule_cache.get(cache_key)
            if cached and not refresh_snapshots and now - cached[0] < SCHEDULE_CACHE_SECONDS:
                return cached[1]
        predictions = []
        for game in fetch_schedule(scheduled):
            if pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC'):
                continue
            prediction = self.predict(
                game['homeTeam']['abbrev'], game['awayTeam']['abbrev'], scheduled.isoformat())
            prediction.update({'game_id': int(game['id']),
                               'start_time_utc': str(game['startTimeUTC'])})
            if refresh_snapshots:
                auth.refresh_pending_prediction(game['id'], prediction)
            else:
                auth.record_prediction(game['id'], prediction, 'FUT')
            predictions.append(prediction)
        with self._cache_lock:
            self._schedule_cache = {cache_key: (now, predictions)}
        return predictions

    def scoreboard(self, game_date):
        return self._shared_feed('_scores_cache', str(game_date), LIVE_CACHE_SECONDS,
                                 lambda: fetch_scores(game_date))

    def fixtures(self, game_date, live=False):
        """Official match details only: no forecasting, snapshot writes or learning gate."""
        scheduled = date.fromisoformat(str(game_date))
        today = current_game_day()
        if scheduled < date(2025, 7, 1) or scheduled > today + timedelta(days=MAX_FUTURE_DAYS):
            raise ValueError('Browse NHL fixtures from the 2025–26 season through the next year.')
        key = (scheduled.isoformat(), live)
        def refresh():
            source = (fetch_scores(scheduled, regular_season_only=False) if live else
                      fetch_schedule(scheduled, regular_season_only=False))
            games = []
            for game in source:
                if game['gameType'] not in (1, 2, 3):
                    continue
                away, home = game['awayTeam'], game['homeTeam']
                final = game['gameState'] in FINAL_STATES
                if final and final_game_winner(game) is None:
                    raise RuntimeError('Official final scores are temporarily incomplete. Retry shortly.')
                clock = game.get('clock') or {}
                goals = game.get('goals') or []
                goal = goals[-1] if goals else None
                def team_name(team):
                    place = (team.get('placeName') or {}).get('default', '')
                    common = (team.get('commonName') or team.get('name') or {}).get('default', '')
                    return ((place + ' ' + common).strip() if place else
                            self.names.get(team['abbrev']) or common or team['abbrev'])
                games.append({
                    'game_id': int(game['id']), 'game_date': game.get('gameDate', scheduled.isoformat()),
                    'game_type': {1: 'Preseason', 2: 'Regular season', 3: 'Playoffs'}[game['gameType']],
                    'state': 'OFF' if final else game['gameState'],
                    'away': away['abbrev'], 'home': home['abbrev'],
                    'away_name': team_name(away), 'home_name': team_name(home),
                    'away_score': int(away.get('score') or 0), 'home_score': int(home.get('score') or 0),
                    'start_time_utc': str(game['startTimeUTC']),
                    'period': int(game.get('period') or 0),
                    'period_type': (game.get('periodDescriptor') or {}).get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''),
                    'venue': (game.get('venue') or {}).get('default', ''),
                    'latest_goal': None if not goal else {
                        'team': goal.get('teamAbbrev'), 'scorer': (goal.get('name') or {}).get('default'),
                        'period': goal.get('period'), 'time': goal.get('timeInPeriod'),
                    },
                })
            return games
        return self._shared_feed('_fixture_cache', key, LIVE_CACHE_SECONDS if live else SCHEDULE_CACHE_SECONDS, refresh)

    def live_predictions(self, game_date, forecasts_ready=True):
        scheduled = date.fromisoformat(str(game_date))
        today = current_game_day()
        if scheduled > today:
            raise ValueError('Use the schedule board for future predictions.')
        cache_key = (scheduled.isoformat(), forecasts_ready)
        def refresh():
            games = []
            source = self.scoreboard(scheduled)
            observed = getattr(self, '_scores_cache', {}).get(str(scheduled))
            source_fresh = observed is None or time.monotonic() - observed[0] < LIVE_CACHE_SECONDS
            for game in source:
                away, home = game['awayTeam'], game['homeTeam']
                state = 'OFF' if game['gameState'] in FINAL_STATES else game['gameState']
                if state == 'OFF' and final_game_winner(game) is None:
                    raise RuntimeError('Official final scores are temporarily incomplete. Retry shortly.')
                if state == 'FUT' and not forecasts_ready:
                    games.append({
                        'game_id': int(game['id']), 'game_date': str(game['gameDate']), 'state': state,
                        'start_time_utc': str(game['startTimeUTC']), 'home': home['abbrev'],
                        'away': away['abbrev'], 'home_name': self.names[home['abbrev']],
                        'away_name': self.names[away['abbrev']], 'away_score': 0, 'home_score': 0,
                        'forecasts_ready': False, 'pregame_result': 'pending',
                    })
                    continue
                snapshot = auth.prediction_snapshot(game['id'])
                if snapshot:
                    prediction = {
                        'home': snapshot['home'], 'away': snapshot['away'],
                        'home_name': snapshot['home_name'], 'away_name': snapshot['away_name'],
                        'game_date': snapshot['game_date'],
                    }
                else:
                    prediction = self.predict(home['abbrev'], away['abbrev'], today.isoformat())
                    prediction['game_date'] = game['gameDate']
                    captured_state = ('AFTER_START' if state == 'FUT' and
                        pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC') else state)
                    snapshot = auth.record_prediction(game['id'], prediction, captured_state)
                prediction.update({
                    'home_probability': float(snapshot['home_probability']),
                    'away_probability': 1 - float(snapshot['home_probability']),
                    'winner': snapshot['predicted_winner'],
                    'winner_name': snapshot['predicted_winner_name'],
                })
                clock = game.get('clock') or {}
                period = int(game.get('period') or 0)
                seconds = int(clock.get('secondsRemaining') or 0)
                away_score, home_score = int(away.get('score') or 0), int(home.get('score') or 0)
                pregame_winner, pregame_winner_name = prediction['winner'], prediction['winner_name']
                home_probability, model_sha256 = live_home_probability(
                    prediction['home_probability'], home_score, away_score, period, seconds, state, include_version=True)
                if (source_fresh and model_sha256 and period >= 1 and 'secondsRemaining' in clock
                        and (game.get('periodDescriptor') or {}).get('periodType') != 'SO'):
                    auth.record_live_estimate(int(game['id']), str(game['gameDate']), state,
                        period, seconds, home_score, away_score, home_probability, model_sha256)
                live_winner = home['abbrev'] if home_probability >= .5 else away['abbrev']
                live_winner_name = prediction['home_name'] if home_probability >= .5 else prediction['away_name']
                goals = game.get('goals') or []
                last_goal = goals[-1] if goals else None
                if state == 'OFF':
                    actual_winner = final_game_winner(game)
                    snapshot = auth.finalize_prediction(game['id'], actual_winner)
                pregame_result = ('pending' if state != 'OFF' else
                                  ('not_scored' if snapshot['correct'] is None else
                                   ('true' if snapshot['correct'] else 'false')))
                games.append({
                    **prediction,
                    'game_id': int(game['id']), 'state': state,
                    'start_time_utc': str(game['startTimeUTC']),
                    'away_score': away_score, 'home_score': home_score,
                    'period': period, 'period_type': (game.get('periodDescriptor') or {}).get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''),
                    'clock_running': bool(clock.get('running')),
                    'home_probability': home_probability,
                    'away_probability': 1 - home_probability,
                    'pregame_winner': pregame_winner, 'pregame_winner_name': pregame_winner_name,
                    'pregame_result': pregame_result,
                    'winner': live_winner, 'winner_name': live_winner_name,
                    'latest_goal': None if not last_goal else {
                        'team': last_goal.get('teamAbbrev'),
                        'scorer': (last_goal.get('name') or {}).get('default'),
                        'period': last_goal.get('period'),
                        'time': last_goal.get('timeInPeriod'),
                    },
                    'estimate_kind': 'pregame' if state == 'FUT' else (
                        'final' if state == 'OFF' else 'live'),
                })
            return games
        return self._shared_feed('_live_cache', cache_key, LIVE_CACHE_SECONDS, refresh)

    def _archive_today(self):
        today = current_game_day().isoformat()
        return self._shared_feed('_archive_cache', ('today', today), 60,
                                 lambda: fetch_scores(today, regular_season_only=False))

    def archive_seasons(self):
        latest = self.latest_season
        try:
            started = [int(game['season']) for game in self._archive_today()
                       if game['gameState'] in ('OFF', 'FINAL', 'LIVE', 'CRIT')]
            latest = max([latest, *started])
        except (RuntimeError, ValueError):
            pass
        latest = min(latest, current_season(current_game_day()))
        return [{'season': year * 10000 + year + 1,
                 'label': f'{year}–{str(year + 1)[-2:]} season'}
                for year in range(2025, latest // 10000 + 1)]

    def game_archive(self, season):
        season = validate_season(season)
        if not 20252026 <= season <= current_season(current_game_day()):
            raise ValueError('Choose an available NHL season, starting with 2025–26.')
        seasons = self.archive_seasons()
        if season not in {row['season'] for row in seasons}:
            raise ValueError('Choose an available NHL season, starting with 2025–26.')
        today = current_game_day().isoformat()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._archive_cache.get(season)
            lifetime = 60 if season == seasons[-1]['season'] else HISTORY_CACHE_SECONDS
            if cached and now - cached[0] < lifetime:
                return {**cached[1], 'seasons': seasons}
        records = {}
        for row in fetch_season_games(season):
            # NHL registry state 6 = final, 7 = off. Never score future fixtures.
            if row['gameStateId'] not in (6, 7) or row['gameType'] not in (1, 2, 3) or row['gameDate'] > today:
                continue
            records[int(row['id'])] = {
                'id': row['id'], 'gameDate': row['gameDate'], 'gameType': row['gameType'],
                'gameState': 'FINAL', 'season': season,
                'awayTeam': {'id': row['visitingTeamId'], 'score': row.get('visitingScore')},
                'homeTeam': {'id': row['homeTeamId'], 'score': row.get('homeScore')},
            }
        if season == seasons[-1]['season']:
            for game in self._archive_today():
                if int(game['season']) == season and game['gameState'] in ('OFF', 'FINAL', 'LIVE', 'CRIT') and game['gameType'] in (1, 2, 3):
                    records[int(game['id'])] = game
        games = []
        for game in records.values():
            final = game['gameState'] in FINAL_STATES
            scores = [team.get('score') for team in (game['awayTeam'], game['homeTeam'])]
            if final and any(score is None for score in scores):
                raise RuntimeError('The NHL registry is missing a final score. Retry shortly.')
            scores = [None if score is None else int(score) for score in scores]
            outcomes = [None, None]
            if final:
                outcomes = (['DRAW', 'DRAW'] if scores[0] == scores[1] else
                            ['WIN', 'LOSS'] if scores[0] > scores[1] else ['LOSS', 'WIN'])
            teams = []
            for team, score, outcome in zip((game['awayTeam'], game['homeTeam']), scores, outcomes):
                team_id = int(team['id'])
                abbreviation = team.get('abbrev') or self.abbreviations_by_id.get(team_id, str(team_id))
                place = (team.get('placeName') or {}).get('default', '')
                common = (team.get('commonName') or team.get('name') or {}).get('default', '')
                name = ((place + ' ' + common).strip() if place else
                        self.names_by_id.get(team_id) or common or abbreviation)
                teams.append({'abbreviation': abbreviation, 'name': str(name),
                              'score': score, 'result': outcome})
            games.append({
                'game_id': int(game['id']), 'game_date': game['gameDate'], 'season': season,
                'game_type': {1: 'Preseason', 2: 'Regular season', 3: 'Playoffs'}[game['gameType']],
                'state': 'FINAL' if final else game['gameState'],
                'period_type': (game.get('gameOutcome') or {}).get('lastPeriodType') or
                               (game.get('periodDescriptor') or {}).get('periodType'),
                'venue': (game.get('venue') or {}).get('default', ''),
                'away': teams[0], 'home': teams[1],
                'winner_name': next((team['name'] for team in teams if team['result'] == 'WIN'), None),
            })
        games.sort(key=lambda game: (game['game_date'], game['game_id']), reverse=True)
        payload = {'season': season, 'seasons': seasons,
                   'season_label': next(row['label'] for row in seasons if row['season'] == season),
                   'games': games, 'total_games': len(games),
                   'completed_games': sum(game['state'] == 'FINAL' for game in games),
                   'total_goals': sum((team['score'] or 0) for game in games
                                      for team in (game['away'], game['home']))}
        with self._cache_lock:
            if len(self._archive_cache) >= 8:
                self._archive_cache.pop(next(iter(self._archive_cache)))
            self._archive_cache[season] = (now, payload)
        return payload

    def team_history(self, abbreviation):
        abbreviation = str(abbreviation).upper()
        if abbreviation not in self.names:
            raise ValueError('Select a current NHL team.')
        now = time.monotonic()
        with self._cache_lock:
            cached = self._history_cache.get(abbreviation)
            if cached and now - cached[0] < HISTORY_CACHE_SECONDS:
                return cached[1]
        standings = fetch_standings()
        standing = next((row for row in standings
                         if (row.get('teamAbbrev') or {}).get('default') == abbreviation), None)
        if not standing:
            raise RuntimeError('Official NHL standings do not contain this team yet.')
        completed = {}
        team_id = self.active_ids[abbreviation]
        rows = self.teams.drop_duplicates(['game_id', 'team_id'], keep='last')
        team_rows = rows[rows['team_id'] == team_id][
            ['game_id', 'date_time_GMT', 'season', 'HoA', 'won', 'settled_in', 'goals']]
        opponents = rows[(rows['game_id'].isin(team_rows['game_id']))
                         & (rows['team_id'] != team_id)][['game_id', 'team_id', 'goals']].rename(
            columns={'team_id': 'opponent_id', 'goals': 'opponent_score'})
        historical = team_rows.merge(opponents, on='game_id', how='inner', validate='one_to_one')
        for row in historical.itertuples():
            opponent_id = int(row.opponent_id)
            period_type = None if pd.isna(row.settled_in) else str(row.settled_in)
            result = 'W' if int(row.won) else ('OTL' if period_type in ('OT', 'SO') else 'L')
            completed[int(row.game_id)] = {
                'game_id': int(row.game_id), 'game_date': row.date_time_GMT.date().isoformat(),
                'season': int(row.season), 'home_away': 'Home' if row.HoA == 'home' else 'Away',
                'opponent': str(self.abbreviations_by_id.get(opponent_id, opponent_id)),
                'opponent_name': str(self.names_by_id.get(opponent_id, f'Team {opponent_id}')),
                'team_score': int(row.goals), 'opponent_score': int(row.opponent_score),
                'result': result, 'period_type': period_type,
            }
        for history_year in range(2025, self.latest_season // 10000 + 1):
            history_season = history_year * 10000 + history_year + 1
            for game in fetch_team_schedule(abbreviation, history_season):
                if game.get('gameType') != 2 or game.get('gameState') not in ('FINAL', 'OFF'):
                    continue
                away, home = game['awayTeam'], game['homeTeam']
                is_home = home.get('abbrev') == abbreviation
                team, opponent = (home, away) if is_home else (away, home)
                if any(value.get('score') is None for value in (team, opponent)):
                    raise RuntimeError('Official final scores are temporarily incomplete.')
                team_score, opponent_score = int(team.get('score') or 0), int(opponent.get('score') or 0)
                period_type = (game.get('periodDescriptor') or {}).get('periodType')
                result = 'W' if team_score > opponent_score else ('OTL' if period_type in ('OT', 'SO') else 'L')
                opponent_abbreviation = str(opponent.get('abbrev'))
                completed[int(game['id'])] = {
                    'game_id': int(game['id']), 'game_date': str(game['gameDate']),
                    'season': history_season,
                    'home_away': 'Home' if is_home else 'Away',
                    'opponent': opponent_abbreviation,
                    'opponent_name': self.names.get(opponent_abbreviation, opponent_abbreviation),
                    'team_score': team_score, 'opponent_score': opponent_score,
                    'result': result, 'period_type': period_type,
                }
        completed = sorted(completed.values(),
                           key=lambda game: (game['game_date'], game['game_id']), reverse=True)
        payload = {
            'team': abbreviation, 'team_name': self.names[abbreviation],
            'season': self.latest_season, 'games_played': int(standing['gamesPlayed']),
            'wins': int(standing['wins']), 'losses': int(standing['losses']),
            'ot_losses': int(standing['otLosses']), 'points': int(standing['points']),
            'goals_for': int(standing['goalFor']), 'goals_against': int(standing['goalAgainst']),
            'streak': f"{standing['streakCode']}{standing['streakCount']}",
            'last_ten': f"{standing['l10Wins']}-{standing['l10Losses']}-{standing['l10OtLosses']}",
            'season_completed': sum(game['season'] == self.latest_season for game in completed),
            'total_games': len(completed),
            'games': completed,
        }
        with self._cache_lock:
            self._history_cache[abbreviation] = (now, payload)
        return payload


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, predictor, bind_and_activate=True):
        self._worker_stop = threading.Event()
        super().__init__(address, handler, bind_and_activate=bind_and_activate)
        self.predictor = predictor
        self._request_times = defaultdict(deque)
        self._rate_lock = threading.Lock()
        self._last_rate_cleanup = -60.0
        self._learning_lock = threading.Lock()
        self._score_lock = threading.Lock()
        self._learning_running = False
        self._last_learning_attempt = -LEARNING_RETRY_SECONDS
        self._live_learning_running = False
        self._last_live_attempt = -LEARNING_RETRY_SECONDS
        self._score_cache = (0.0, None)
        self._prepared_dates = set()
        self._refresh_after_learning = False
        self._last_evaluation_signature = None
        self.learning_status = {
            'state': 'ready', 'message': f'Model includes {predictor.game_count:,} completed games.',
            'updated_at': predictor.refreshed_at,
        }

    def rate_limited(self, address, limit=120, window=60):
        now = time.monotonic()
        with self._rate_lock:
            if now - self._last_rate_cleanup >= 60:
                self._request_times = defaultdict(deque, {key: values for key, values in self._request_times.items()
                    if values and now - values[-1] <= 600})
                self._last_rate_cleanup = now
            if address not in self._request_times and len(self._request_times) >= MAX_RATE_BUCKETS:
                return True
            attempts = self._request_times[address]
            while attempts and now - attempts[0] > window:
                attempts.popleft()
            if len(attempts) >= limit:
                return True
            attempts.append(now)
            return False

    def maybe_learn(self, games):
        if not games or any(game['state'] not in FINAL_STATES for game in games):
            return
        self.maybe_learn_live(games)
        missing = [game['game_id'] for game in games
                   if game['game_id'] not in self.predictor.game_ids]
        now = time.monotonic()
        with self._learning_lock:
            if (not missing or os.getenv('ICEEDGE_AUTO_LEARN', '1') != '1'
                    or self._learning_running or now - self._last_learning_attempt < LEARNING_RETRY_SECONDS):
                return
            self._learning_running = True
            self._last_learning_attempt = now
        self.learning_status = {
            'state': 'learning',
            'message': f'Learning from {len(missing)} newly completed game(s)…',
            'updated_at': datetime.now(timezone.utc).isoformat(),
        }
        threading.Thread(target=self._learn, args=(missing,), daemon=True).start()

    def maybe_learn_live(self, games):
        now = time.monotonic()
        with self._learning_lock:
            if (os.getenv('ICEEDGE_AUTO_LEARN', '1') != '1' or self._live_learning_running
                    or now - self._last_live_attempt < LEARNING_RETRY_SECONDS):
                return
            self._last_live_attempt = now
            self._live_learning_running = True

        def run():
            try:
                known = live_completed_ids()
                missing = [game['game_id'] for game in games if game['game_id'] not in known]
                if missing:
                    refresh_live_model(missing)
            except Exception:
                logging.getLogger(__name__).exception('Live learning retry; previous model retained')
            finally:
                with self._learning_lock:
                    self._live_learning_running = False
        threading.Thread(target=run, name='daily-live-learning', daemon=True).start()

    def require_forecast_ready(self, game_date):
        target = parse_live_date(game_date)
        today = current_game_day()
        if target > today:
            raise ValueError('Future-day predictions appear on that game day, after prior results are learned.')
        # Include the last learned date: more games can finish later on that same day.
        first_day = self.predictor.data_cutoff
        last_day = today if target > today else today - timedelta(days=1)
        closed_games = []
        waiting = False
        for offset in range(max(0, (last_day - first_day).days + 1)):
            game_day = first_day + timedelta(days=offset)
            raw_games = self.predictor.scoreboard(game_day)
            if any(game['gameState'] not in FINAL_STATES for game in raw_games):
                waiting = True
            else:
                closed_games.extend({'game_id': int(game['id']), 'state': 'OFF'}
                                    for game in raw_games)
        missing = [game for game in closed_games if game['game_id'] not in self.predictor.game_ids]
        if closed_games:
            self.maybe_learn_live(closed_games)
        if missing:
            self.maybe_learn(closed_games)
            raise ValueError('Final results are being processed. Predictions will appear automatically.')
        if waiting:
            raise ValueError('Predictions unlock after the previous game day finishes.')

    def daily_cycle(self):
        """Run independently of browser traffic, including across midnight and restarts."""
        today = current_game_day()
        finished = self.predictor.scoreboard(today)
        if finished and all(game['gameState'] in FINAL_STATES for game in finished):
            self.maybe_learn([{'game_id': int(game['id']), 'state': 'OFF'} for game in finished])
        try:
            self.require_forecast_ready(today.isoformat())
            refresh = self._refresh_after_learning and today.isoformat() not in self._prepared_dates
            self.predictor.scheduled_predictions(today, refresh_snapshots=refresh)
            self._prepared_dates.add(today.isoformat())
            self._refresh_after_learning = False
        except (RuntimeError, ValueError):
            pass
        scoreboard = self.prediction_scores()
        if isinstance(scoreboard, dict) and isinstance(scoreboard.get('total'), dict):
            total = scoreboard['total']
            signature = (today, total['scored'], total['pending'])
            if signature != self._last_evaluation_signature:
                try:
                    write_prospective_report(auth.DB_PATH)
                    self._last_evaluation_signature = signature
                except (OSError, ValueError):
                    logging.getLogger(__name__).exception('Private evaluation report will retry')
        # Capture genuine live states without depending on someone opening the website.
        # Yesterday's NHL game day can still be live after midnight UTC.
        for game_day in (today - timedelta(days=1), today):
            try:
                if any(game['gameState'] in ('LIVE', 'CRIT') for game in self.predictor.scoreboard(game_day)):
                    self.predictor.live_predictions(game_day, forecasts_ready=False)
            except (RuntimeError, ValueError):
                logging.getLogger(__name__).exception('Prospective live evaluation capture will retry')

    def start_worker(self):
        def run():
            while not self._worker_stop.is_set():
                try:
                    self.daily_cycle()
                except Exception as exc:
                    logging.getLogger(__name__).warning('Daily cycle retry: %s', exc)
                    self.learning_status = {
                        'state': 'waiting', 'message': str(exc)[:220],
                        'updated_at': datetime.now(timezone.utc).isoformat(),
                    }
                self._worker_stop.wait(LIVE_CACHE_SECONDS)
        threading.Thread(target=run, name='daily-nhl-cycle', daemon=True).start()

    def server_close(self):
        self._worker_stop.set()
        super().server_close()

    def prediction_scores(self):
        """Resolve finished frozen picks, then return daily success/failure points."""
        now = time.monotonic()
        with self._score_lock:
            if self._score_cache[1] and now - self._score_cache[0] < LIVE_CACHE_SECONDS:
                return self._score_cache[1]
            rows = auth.prediction_history(500)
            today = current_game_day().isoformat()
            dates = sorted({row['game_date'] for row in rows
                            if not row['actual_winner'] and row['game_date'] <= today}, reverse=True)
            # ponytail: reconcile 30 recent prediction days; a background queue can replace
            # this cap if the service begins storing years of unresolved picks.
            for game_date in dates[:30]:
                try:
                    games = self.predictor.scoreboard(date.fromisoformat(game_date))
                except RuntimeError:
                    continue
                for game in games:
                    if game['gameState'] not in FINAL_STATES:
                        continue
                    away, home = game['awayTeam'], game['homeTeam']
                    actual = final_game_winner(game)
                    if actual is None:
                        continue
                    auth.finalize_prediction(game['id'], actual)
            payload = auth.prediction_scoreboard(through_date=today)
            self._score_cache = (now, payload)
            return payload

    def _learn(self, expected_game_ids):
        """Refresh official results, retrain, validate, then atomically promote the bundle."""
        old = self.predictor
        try:
            data_parent = PROJECT_DIR / 'data' / 'releases'
            data_parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='iceedge-learning-', dir=data_parent) as directory:
                staging = Path(directory)
                season = current_season()
                update(season, season, staging, old.data_dir)
                game, teams, goalies, _ = load_and_clean(staging)
                downloaded_ids = set(game['game_id'].astype(int))
                if not set(expected_game_ids).issubset(downloaded_ids):
                    raise RuntimeError('Waiting for the complete final-day statistics; retrying soon.')
                if not old.game_ids.issubset(downloaded_ids):
                    raise RuntimeError('Refresh dropped historical games; keeping the current model.')
                learned = sorted(set(expected_game_ids) - old.game_ids)
                allowed_ids = old.game_ids | set(expected_game_ids)
                game = game[game['game_id'].isin(allowed_ids)].copy()
                teams = teams[teams['game_id'].isin(allowed_ids)].copy()
                goalies = goalies[goalies['game_id'].isin(allowed_ids)].copy()
                for frame, name in ((game, 'game.csv'), (teams, 'game_teams_stats.csv'),
                                    (goalies, 'game_goalie_stats.csv')):
                    atomic_csv(frame, staging / name)
                metadata = json.loads((staging / 'metadata.json').read_text())
                metadata['data_cutoff'] = str(game['date_time_GMT'].max())
                atomic_json(metadata, staging / 'metadata.json')
                featured_teams = build_team_features(game, teams)
                featured_goalies = build_goalie_features(game, goalies)
                dataset = assemble_dataset(game, featured_teams, featured_goalies)
                staging_model = staging / 'nhl_model_final.joblib'
                train_and_evaluate(dataset, staging_model)
                candidate = Predictor(staging, staging_model)
                if candidate.game_count <= old.game_count:
                    raise RuntimeError('Refreshed data did not add a completed game; keeping the current model.')

                # A single manifest swap activates matching data and model together.
                release = data_parent / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"
                os.replace(staging, release)
                candidate.data_dir = release
                candidate.model_path = release / staging_model.name
                atomic_json({
                    'data_dir': str(release.relative_to(PROJECT_DIR)),
                    'model': str(candidate.model_path.relative_to(PROJECT_DIR)),
                    'previous_data_dir': str(old.data_dir.relative_to(PROJECT_DIR)),
                    'previous_model': str(old.model_path.relative_to(PROJECT_DIR)),
                }, PROJECT_DIR / 'data' / 'active_model.json')
                self.predictor = candidate
                self._prepared_dates.clear()
                self._refresh_after_learning = True
                self._score_cache = (0.0, None)
                self.learning_status = {
                    'state': 'ready',
                    'message': (f'Learned {len(learned)} new final game(s); model now includes '
                                f'{self.predictor.game_count:,} completed games.'),
                    'updated_at': datetime.now(timezone.utc).isoformat(),
                }
        except Exception as exc:  # background job must preserve the last verified model
            logging.getLogger(__name__).warning('Daily learning retry: %s', exc)
            self.learning_status = {
                'state': 'waiting', 'message': str(exc)[:220],
                'updated_at': datetime.now(timezone.utc).isoformat(),
            }
        finally:
            with self._learning_lock:
                self._learning_running = False


class AppHandler(BaseHTTPRequestHandler):
    server_version = 'IceEdge'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def version_string(self):
        return self.server_version

    def _security_headers(self, content_type):
        self.send_header('Content-Type', content_type)
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; "
            "img-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Cache-Control', 'no-store')

    def _allowed_host(self):
        host = self.headers.get('Host', '').lower()
        return bool(host) and host in {f'127.0.0.1:{self.server.server_port}',
                        f'localhost:{self.server.server_port}',
                        urlparse(os.getenv('ICEEDGE_PUBLIC_ORIGIN', '')).netloc.lower()}

    def _send_bytes(self, status, body, content_type, headers=None):
        self.send_response(status)
        self._security_headers(content_type)
        for name, value in headers or []:
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status, payload, headers=None):
        body = json.dumps(payload, allow_nan=False, separators=(',', ':')).encode('utf-8')
        self._send_bytes(status, body, 'application/json; charset=utf-8', headers)

    def _asset(self, filename, content_type):
        self._send_bytes(200, (WEB_DIR / filename).read_bytes(), content_type)

    def _video(self, filename='ice-motion.mp4'):
        body = (WEB_DIR / filename).read_bytes()
        size = len(body)
        headers = [('Accept-Ranges', 'bytes')]
        requested = self.headers.get('Range')
        if not requested:
            self._send_bytes(200, body, 'video/mp4', headers)
            return
        try:
            if not requested.startswith('bytes=') or ',' in requested:
                raise ValueError('Unsupported range')
            left, right = requested[6:].split('-')
            if left:
                start, end = int(left), min(int(right) if right else size - 1, size - 1)
            else:
                length = int(right)
                if length <= 0:
                    raise ValueError('Invalid suffix')
                start, end = max(0, size - length), size - 1
            if start < 0 or start >= size or end < start:
                raise ValueError('Invalid range')
        except ValueError:
            self._send_bytes(416, b'', 'video/mp4', headers + [('Content-Range', f'bytes */{size}')])
            return
        self._send_bytes(206, body[start:end + 1], 'video/mp4',
                         headers + [('Content-Range', f'bytes {start}-{end}/{size}')])

    def _redirect(self, location, cookies=()):
        headers = [('Location', location)] + [('Set-Cookie', cookie) for cookie in cookies]
        self._send_bytes(303, b'', 'text/plain; charset=utf-8', headers)

    def _cookies(self):
        cookie = SimpleCookie()
        cookie.load(self.headers.get('Cookie', ''))
        return {key: value.value for key, value in cookie.items()}

    def _user(self):
        if not getattr(self, '_auth_checked', False):
            self._request_user = auth.user_from_session(self._cookies().get(SESSION_COOKIE))
            self._auth_checked = True
        return self._request_user

    def _base_url(self):
        return os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/') or f"http://{self.headers.get('Host')}"

    @staticmethod
    def _session_cookie(token, secure=False):
        return (f'{SESSION_COOKIE}={token}; Path=/; Max-Age={30 * 86400}; HttpOnly; '
                f'SameSite=Strict{"; Secure" if secure else ""}')

    @staticmethod
    def _clear_cookie(name):
        return f'{name}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict'

    def _read_json(self):
        if self.headers.get_content_type() != 'application/json':
            raise ValueError('Content-Type must be application/json.')
        length = int(self.headers.get('Content-Length', '0'))
        if length <= 0 or length > MAX_REQUEST_BYTES:
            raise ValueError('Invalid request size.')
        return json.loads(self.rfile.read(length))

    def _request_allowed(self):
        self._auth_checked = False
        if not self._allowed_host():
            self._json(421, {'error': 'Invalid host.'})
            return False
        origin = self.headers.get('Origin')
        if (self.command == 'POST' and urlparse(self.path).path != '/api/auth/apple/callback'
                and self.headers.get('Sec-Fetch-Site') == 'cross-site'):
            self._json(403, {'error': 'Invalid request origin.'})
            return False
        if (self.command == 'POST' and urlparse(self.path).path != '/api/auth/apple/callback'
                and origin and origin != self._base_url()):
            self._json(403, {'error': 'Invalid request origin.'})
            return False
        if urlparse(self.path).path.startswith('/api/'):
            user = self._user()
            address = 'user:' + user['id'] if user else self.client_address[0]
            if self.server.rate_limited(address):
                self._json(429, {'error': 'Too many requests. Try again in one minute.'})
                return False
        return True

    def do_GET(self):
        if not self._request_allowed():
            return
        parsed = urlparse(self.path)
        try:
            if parsed.path == '/health':
                self._json(200, {'status': 'ok'})
            elif parsed.path == '/ready':
                try:
                    ready = trained_probability(0, 0, 1, 1200) is not None
                    with auth._db() as connection:
                        connection.execute('SELECT 1 FROM users LIMIT 1').fetchone()
                    ready = ready and self.server.predictor.game_count > 0
                except Exception:
                    ready = False
                self._json(200 if ready else 503, {'status': 'ok' if ready else 'unavailable'})
            elif parsed.path in PAGE_ROUTES:
                if not self._user():
                    self._redirect('/login')
                else:
                    self._send_bytes(200, render_page(parsed.path).encode('utf-8'), 'text/html; charset=utf-8')
            elif parsed.path == '/login':
                # Preserve provider/linking errors even for an already signed-in customer.
                query = parse_qs(parsed.query)
                destination = '/verify-email' if query.get('next') == ['/verify-email'] else '/'
                self._redirect(destination) if self._user() and 'error' not in query else self._asset('login.html', 'text/html; charset=utf-8')
            elif parsed.path == '/verify-email':
                self._asset('verify-email.html', 'text/html; charset=utf-8')
            elif parsed.path == '/verify-email.js':
                self._asset('verify-email.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/api/account':
                user = self._user()
                if not user:
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                self._json(200, {**user, **auth.email_verification_status(user['id']),
                    'verification_available': auth.mail_settings(self._base_url()) is not None})
            elif parsed.path == '/app.css':
                self._asset('app.css', 'text/css; charset=utf-8')
            elif parsed.path == '/app.js':
                self._asset('app.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/login.js':
                self._asset('login.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/motion.js':
                self._asset('motion.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/arena-realistic.png':
                self._asset('arena-realistic.png', 'image/png')
            elif parsed.path == '/arena-player.png':
                self._asset('arena-player.png', 'image/png')
            elif parsed.path == '/arena.js':
                self._asset('arena.js', 'text/javascript; charset=utf-8')
            elif parsed.path == '/ice-poster.png':
                self._asset('ice-poster.png', 'image/png')
            elif parsed.path == '/ice-motion.mp4':
                self._video()
            elif parsed.path == '/ice-goal.mp4':
                self._video('ice-goal.mp4')
            elif parsed.path == '/ice-goal-poster.png':
                self._asset('ice-goal-poster.png', 'image/png')
            elif parsed.path == '/iceedge-cinematic.mp4':
                self._video('iceedge-cinematic.mp4')
            elif parsed.path == '/iceedge-cinematic-poster.png':
                self._asset('iceedge-cinematic-poster.png', 'image/png')
            elif parsed.path == '/iceedge-mark.svg':
                self._asset('iceedge-mark.svg', 'image/svg+xml')
            elif parsed.path.startswith('/logos/') and parsed.path in {f"/logos/{team['abbreviation']}.svg"
                                 for team in self.server.predictor.active_teams}:
                self._asset('logos/' + parsed.path.rsplit('/', 1)[-1], 'image/svg+xml')
            elif parsed.path == '/api/auth/providers':
                self._json(200, auth.provider_status(self._base_url()))
            elif parsed.path in ('/api/auth/google', '/api/auth/apple'):
                provider = parsed.path.rsplit('/', 1)[-1]
                query = parse_qs(parsed.query, keep_blank_values=True)
                if query and query != {'link': ['1']}:
                    raise ValueError('Invalid sign-in options.')
                linking_token = self._cookies().get(SESSION_COOKIE) if query else None
                if query and not self._user():
                    self._json(401, {'error': 'Sign in before connecting a provider.'})
                    return
                state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
                try:
                    location, config = auth.authorization_url(
                        provider, self._base_url(), state, nonce)
                    auth.create_oauth_flow(provider, state, nonce, linking_token)
                except auth.AuthError as exc:
                    self._redirect(f'/login?error={quote(str(exc))}')
                    return
                secure = config['redirect_uri'].startswith('https://')
                same_site = 'None' if provider == 'apple' else 'Lax'
                cookie = (f'{OAUTH_COOKIE}={provider}.{state}.{nonce}; Path=/; Max-Age=600; '
                          f'HttpOnly; SameSite={same_site}{"; Secure" if secure else ""}')
                self._redirect(location, (cookie,))
            elif parsed.path == '/api/auth/google/callback':
                query = parse_qs(parsed.query)
                self._oauth_callback('google', query)
            elif parsed.path == '/api/status':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                predictor = self.server.predictor
                self._json(200, {
                    'data_cutoff': predictor.data_cutoff.isoformat(),
                    'refreshed_at': predictor.refreshed_at,
                    'data_source': 'Official NHL API',
                    'game_day': current_game_day().isoformat(),
                    'game_day_timezone': 'America/New_York',
                    'team_count': len(predictor.active_teams),
                    'teams': predictor.active_teams,
                    'archive_seasons': predictor.archive_seasons(),
                })
            elif parsed.path == '/api/schedule':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'date'} or len(query['date']) != 1:
                    raise ValueError('Exactly one date parameter is required.')
                self._json(200, {'games': self.server.predictor.fixtures(query['date'][0])})
            elif parsed.path in ('/api/live', '/api/estimates'):
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'date'} or len(query['date']) != 1:
                    raise ValueError('Exactly one date parameter is required.')
                game_date = date.fromisoformat(query['date'][0])
                today = current_game_day()
                earliest = (date.fromisoformat(auth.PERFORMANCE_START_DATE) if parsed.path == '/api/estimates'
                            else today - timedelta(days=30))
                if game_date > today or game_date < earliest:
                    raise ValueError(f'Choose a game day from {earliest} through {today}.')
                forecasts_ready, forecast_message = True, ''
                if parsed.path == '/api/estimates' and game_date == today:
                    try:
                        self.server.require_forecast_ready(game_date.isoformat())
                    except (RuntimeError, ValueError) as exc:
                        forecasts_ready, forecast_message = False, str(exc)
                games = (self.server.predictor.live_predictions(game_date, forecasts_ready)
                         if parsed.path == '/api/estimates' else self.server.predictor.fixtures(game_date, live=True))
                predictor = self.server.predictor
                feed_entries = ([getattr(predictor, '_live_cache', {}).get((game_date.isoformat(), forecasts_ready)),
                                 getattr(predictor, '_scores_cache', {}).get(game_date.isoformat())]
                                if parsed.path == '/api/estimates' else
                                [getattr(predictor, '_fixture_cache', {}).get((game_date.isoformat(), True))])
                age = max((time.monotonic() - entry[0] for entry in feed_entries if entry), default=0)
                self._json(200, {
                    'games': games,
                    'forecast_message': forecast_message,
                    'data_cutoff': self.server.predictor.data_cutoff.isoformat(),
                    'refreshed_at': self.server.predictor.refreshed_at,
                    'polled_at': datetime.now(timezone.utc).isoformat(),
                    'refresh_seconds': LIVE_CACHE_SECONDS,
                    'data_age_seconds': round(age, 1),
                    'feed_stale': age >= LIVE_CACHE_SECONDS,
                    **({'prediction_scores': self.server.prediction_scores()}
                       if parsed.path == '/api/estimates' else {}),
                })
            elif parsed.path == '/api/predictions':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                self._json(200, self.server.prediction_scores())
            elif parsed.path == '/api/archive':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'season'} or len(query['season']) != 1:
                    raise ValueError('Exactly one NHL archive season is required.')
                self._json(200, self.server.predictor.game_archive(query['season'][0]))
            elif parsed.path == '/api/history':
                if not self._user():
                    self._json(401, {'error': 'Sign in to continue.'})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                if set(query) != {'team'} or len(query['team']) != 1:
                    raise ValueError('Exactly one team parameter is required.')
                self._json(200, self.server.predictor.team_history(query['team'][0]))
            else:
                self._json(404, {'error': 'Not found.'})
        except (RuntimeError, ValueError) as exc:
            self._json(400, {'error': str(exc)})

    def do_POST(self):
        if not self._request_allowed():
            return
        path = urlparse(self.path).path
        if path == '/api/auth/apple/callback':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if (not 0 < length <= MAX_REQUEST_BYTES or
                        self.headers.get_content_type() != 'application/x-www-form-urlencoded'):
                    raise ValueError('Invalid sign-in response.')
                form = parse_qs(self.rfile.read(length).decode('utf-8'))
                self._oauth_callback('apple', form)
            except (ValueError, UnicodeDecodeError):
                self._redirect('/login?error=Invalid%20sign-in%20response.')
            return
        if path in ('/api/auth/signup', '/api/auth/login'):
            try:
                payload = self._read_json()
                if not isinstance(payload, dict) or set(payload) != {'email', 'password'}:
                    raise ValueError('Email and password are required.')
                if (self.server.rate_limited('auth-ip:' + self.client_address[0], 10, 60)
                        or self.server.rate_limited('auth-email:' + hashlib.sha256(
                            str(payload['email']).strip().lower().encode()).hexdigest(), 10, 300)):
                    self._json(429, {'error': 'Too many sign-in attempts. Try again later.'})
                    return
                user = (auth.create_user if path.endswith('signup') else auth.verify_user)(
                    payload['email'], payload['password'])
                token = auth.issue_session(user['id'])
                self._json(200, user, [('Set-Cookie', self._session_cookie(
                    token, self._base_url().startswith('https://')))])
            except (auth.AuthError, json.JSONDecodeError, TypeError, ValueError) as exc:
                self._json(400 if path.endswith('signup') else 401, {'error': str(exc)})
            return
        if path == '/api/auth/logout':
            auth.end_session(self._cookies().get(SESSION_COOKIE))
            self._json(200, {'status': 'signed out'}, [
                ('Set-Cookie', self._clear_cookie(SESSION_COOKIE))])
            return
        user = self._user()
        if not user:
            self._json(401, {'error': 'Sign in to continue.'})
            return
        if path in ('/api/auth/verification/request', '/api/auth/verification/confirm'):
            try:
                payload = self._read_json()
                required = set() if path.endswith('request') else {'token'}
                if not isinstance(payload, dict) or set(payload) != required:
                    raise ValueError('Invalid verification request.')
                if (self.server.rate_limited('verify-ip:' + self.client_address[0], 10, 60)
                        or self.server.rate_limited('verify-user:' + user['id'], 5, 300)):
                    self._json(429, {'error': 'Too many verification attempts. Try again later.'})
                    return
                if path.endswith('request'):
                    if self.server.rate_limited('verify-resend:' + user['id'], 1, 60):
                        self._json(429, {'error': 'Wait one minute before requesting another verification email.'})
                        return
                    if auth.mail_settings(self._base_url()) is None:
                        self._json(503, {'error': 'Email delivery is not configured yet. Your account is unchanged.'})
                        return
                    self._json(202, auth.send_email_verification(user, self._base_url()))
                else:
                    self._json(200, auth.confirm_email_verification(user['id'], payload['token']))
            except (auth.AuthError, TypeError, ValueError) as exc:
                self._json(400, {'error': str(exc)})
            return
        if path != '/api/predict':
            self._json(404, {'error': 'Not found.'})
            return
        try:
            payload = self._read_json()
            required = {'home', 'away', 'game_date'}
            if not isinstance(payload, dict) or set(payload) != required:
                raise ValueError('Only home, away and game_date are accepted.')
            self.server.require_forecast_ready(payload['game_date'])
            self._json(200, self.server.predictor.predict(
                payload['home'], payload['away'], payload['game_date']))
        except (json.JSONDecodeError, RuntimeError, TypeError, ValueError) as exc:
            self._json(400, {'error': str(exc)})

    def _oauth_callback(self, provider, params):
        if any(len(params.get(key, [])) != 1 for key in ('state',)) or any(
                len(params.get(key, [])) > 1 for key in ('code', 'error')):
            self._redirect('/login?error=Invalid%20sign-in%20response.', (self._clear_cookie(OAUTH_COOKIE),))
            return
        state = (params.get('state') or [''])[0]
        code = (params.get('code') or [''])[0]
        error = (params.get('error') or [''])[0]
        try:
            saved_provider, saved_state, nonce = self._cookies().get(OAUTH_COOKIE, '').split('.', 2)
        except ValueError:
            saved_provider = saved_state = nonce = ''
        if (saved_provider != provider or not auth.FLOW_TOKEN.fullmatch(state)
                or not auth.FLOW_TOKEN.fullmatch(saved_state) or not hmac.compare_digest(saved_state, state)):
            self._redirect('/login?error=Sign-in%20session%20expired.', (self._clear_cookie(OAUTH_COOKIE),))
            return
        try:
            flow = auth.consume_oauth_flow(provider, state, nonce)
            if error or not code or len(code) > MAX_REQUEST_BYTES:
                raise auth.AuthError('Sign-in was cancelled or returned an invalid response.')
            profile = auth.verified_profile(provider, code, flow['nonce'], self._base_url())
            user = auth.verified_social_user(provider, profile, flow['linking_session'])
            token = auth.issue_session(user['id'])
        except auth.AuthError as exc:
            self._redirect(f'/login?error={quote(str(exc))}', (self._clear_cookie(OAUTH_COOKIE),))
            return
        self._redirect('/', (self._session_cookie(token, self._base_url().startswith('https://')),
                             self._clear_cookie(OAUTH_COOKIE)))

    def do_OPTIONS(self):
        self._method_not_allowed()

    def do_HEAD(self):
        self._method_not_allowed()

    def do_PUT(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def do_TRACE(self):
        self._method_not_allowed()

    def _method_not_allowed(self):
        if self._request_allowed():
            self._json(405, {'error': 'Method not allowed.'})

    def log_message(self, _format_string, *_args):
        return


def configured_predictor(data_dir=None, model_path=None):
    manifest = PROJECT_DIR / 'data' / 'active_model.json'
    if data_dir is None and model_path is None and manifest.is_file():
        release = json.loads(manifest.read_text(encoding='utf-8'))
        try:
            return Predictor(PROJECT_DIR / release['data_dir'], PROJECT_DIR / release['model'])
        except (RuntimeError, ValueError, OSError):
            return Predictor(PROJECT_DIR / release['previous_data_dir'],
                             PROJECT_DIR / release['previous_model'])
    return Predictor(data_dir or PROJECT_DIR / 'data' / 'processed',
                     model_path or PROJECT_DIR / 'nhl_model_final.joblib')


def configure_environment():
    load_environment(PROJECT_DIR / '.env')
    auth.DB_PATH = Path(os.getenv('ICEEDGE_DB', PROJECT_DIR / 'data' / 'iceedge.sqlite3'))
    origin = os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/')
    if origin:
        parsed = urlparse(origin)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError('ICEEDGE_PUBLIC_ORIGIN must be an HTTPS origin without a path.')


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1', choices=['127.0.0.1', 'localhost'])
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--model', type=Path)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('--port must be between 1024 and 65535')
    return args


if __name__ == '__main__':
    from production import SERVER_OPTIONS, create_application
    from waitress import serve
    args = parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        serve(create_application(data_dir=args.data_dir, model_path=args.model, port=args.port),
              **{**SERVER_OPTIONS, 'host': args.host, 'port': args.port})
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise SystemExit(f'Port {args.port} is already in use. Open the existing server or stop it before restarting.') from None
        raise
