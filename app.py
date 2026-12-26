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
import shutil
import tempfile
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

import joblib
import pandas as pd

import auth
import db_backend
from web_common import (AccountServerMixin, CommonHandler, FEED_UNAVAILABLE_MESSAGE, MAX_RATE_BUCKETS,
                        MAX_REQUEST_BYTES, OAUTH_COOKIE, PAGE_ROUTES, SESSION_COOKIE, friendly_feed_error)
from sports import selection
from goal_prediction import GoalPrediction, NHL_GOAL_PERFORMANCE_START
from score_service import ScoreService
from nhl_context_features import ServingContext, add_context, base_version, uses_context
from nhl_win_adaptive import AdaptiveServing, add_adaptive_inputs, uses_adaptive
from nhl_winner_feed import clean_history, home_time_zones, load as load_winner_feed, mark_clean, uses_clean
from sklearn.base import clone

from validate_models import write_prospective_report
from live_model import (trained_probability, completed_ids as live_completed_ids,
                        refresh_completed_games as refresh_live_model)
from NHL import (assemble_dataset, build_goalie_features, build_team_features, load_and_clean,
                 predict_matchup, train_and_evaluate, promotion_quality, recent_quality)
from update_data import (current_season, fetch_schedule, fetch_scores, fetch_standings,
                         fetch_team_schedule, fetch_season_games, validate_season,
                         update, atomic_csv, atomic_json, PREGAME_STATES)
from update_data import fetch_json, WEB_API_BASE


PROJECT_DIR = Path(__file__).resolve().parent
WEB_DIR = PROJECT_DIR / 'web'
MAX_FUTURE_DAYS = 365
SCHEDULE_CACHE_SECONDS = 60
LIVE_CACHE_SECONDS = 15
HISTORY_CACHE_SECONDS = 300
LEARNING_RETRY_SECONDS = 600
FINAL_STATES = {'OFF', 'FINAL'}
NHL_TIMEZONE = ZoneInfo('America/New_York')


LEARNING_HISTORY = None  # default: PROJECT_DIR/data/operations/learning_history.jsonl (resolved at call time)
KEEP_RELEASES = 14


def record_learning(quality, learned, game_count, data_cutoff, path=None):
    """Append one plain record per retraining attempt (kept or rejected) for the site to show."""
    path = Path(path or LEARNING_HISTORY or PROJECT_DIR / 'data' / 'operations' / 'learning_history.jsonl')
    recent = quality.get('recent') or {}
    entry = {'at': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'accepted': bool(quality['accepted']),
             'new_games': len(learned), 'total_games': int(game_count), 'data_cutoff': data_cutoff,
             'recent_games': recent.get('games'), 'recent_checked': bool(recent.get('checked')),
             'recent_accuracy': (recent.get('measurements') or {}).get('candidate', {}).get('accuracy'),
             'recent_current_accuracy': (recent.get('measurements') or {}).get('incumbent', {}).get('accuracy'),
             'recent_always_home_accuracy': (recent.get('measurements') or {}).get('always_home', {}).get('accuracy'),
             'last_season_accuracy': (quality.get('measurements') or {}).get('candidate', {}).get('accuracy')}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry) + '\n')
    return entry


def learning_history(limit=30, path=None):
    path = Path(path or LEARNING_HISTORY or PROJECT_DIR / 'data' / 'operations' / 'learning_history.jsonl')
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8').splitlines()[-limit:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows[::-1]


def prune_releases(parent, keep, limit=KEEP_RELEASES):
    """Delete old model releases beyond the newest `limit`, never the active or previous one."""
    keep = {Path(item).resolve() for item in keep}
    releases = sorted((item for item in Path(parent).iterdir() if item.is_dir() and item.name[:8].isdigit()),
                      key=lambda item: item.name, reverse=True)
    removed = []
    for item in releases[limit:]:
        if item.resolve() not in keep:
            shutil.rmtree(item, ignore_errors=True)
            removed.append(item.name)
    return removed


def current_game_day(now=None):
    """NHL fixture dates use Eastern time, not the viewer's or UTC calendar day."""
    return (now or datetime.now(timezone.utc)).astimezone(NHL_TIMEZONE).date()


def final_game_winner(game):
    """Never settle a pick from missing, tied or invalid official final scores."""
    if game.get('gameState') not in FINAL_STATES:
        return None
    away, home = game['awayTeam'], game['homeTeam']
    away_score, home_score = away.get('score'), home.get('score')
    if not (_plausible_score(away_score) and _plausible_score(home_score)) or away_score == home_score:
        return None
    # Official finals include the shootout-deciding goal, so a valid final is never tied.
    return home['abbrev'] if home_score > away_score else away['abbrev']


def _plausible_score(score):
    """A real final score: a plain int (bool is rejected) between 0 and 50."""
    return isinstance(score, int) and not isinstance(score, bool) and 0 <= score <= 50


def registry_start_utc(row):
    """UTC start of a season-registry row, so pages can place the game on the viewer's date."""
    if row.get('startTimeUTC'):
        return str(row['startTimeUTC'])
    eastern = row.get('easternStartTime')
    if not eastern:
        return None
    try:
        moment = datetime.fromisoformat(str(eastern))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo('America/New_York'))
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def recorded_predictions(payload):
    """Join frozen picks onto results without recreating historical forecasts."""
    snapshots = {row['game_id']: row for row in auth.prediction_history(None)}
    games = []
    for game in payload['games']:
        snapshot = snapshots.get(game['game_id'])
        eligible = snapshot and snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance']
        result = ('not_scored' if not eligible else 'pending' if snapshot['correct'] is None else
                  'true' if snapshot['correct'] else 'false')
        games.append({**game, 'pregame': snapshot if snapshot and snapshot['captured_state'] == 'FUT' else None,
                      'pregame_result': result})
    return {**payload, 'games': games}




def backtest_summary():
    """Held-out ("tested on past games") results saved by the research scripts in docs/."""
    out = {}
    try:
        goal = json.loads((PROJECT_DIR / 'docs/goal_model_backtest_2026_12.json').read_text(encoding='utf-8'))
        out['goal'] = {key: goal.get(key) for key in ('held_out', 'this_season', 'examples', 'held_out_seasons')}
    except (OSError, ValueError):
        out['goal'] = None
    try:
        win = json.loads((PROJECT_DIR / 'docs/win_accuracy_2026_12.json').read_text(encoding='utf-8'))
        chosen = win['candidates'][win['adopted']] if win.get('adopted') else win['candidates']['production']
        out['win'] = {'model': chosen['held_out'], 'this_season': chosen.get('current_season'),
                      'previous': win['candidates']['production']['held_out'],
                      'home_win_rate': win.get('diagnosis_held_out', {}).get('home_win_rate'),
                      'seasons': win.get('held_out_seasons')}
    except (OSError, ValueError, KeyError):
        out['win'] = None
    return out


def render_page(path, sport='nhl', competition=None):
    """Render one NHL page from web/index.html (IceEdge is NHL-only since 2026-12-16)."""
    selection(sport, competition)  # only the NHL is accepted
    key, title, heading, description = PAGE_ROUTES[path]
    html = (WEB_DIR / 'index.html').read_text(encoding='utf-8')
    fixed_goals = key in ('goal-prediction', 'goal-performance') and (PROJECT_DIR/'data/goals/fixed-pair.json').is_file()
    if fixed_goals:
        from nhl_fixed_pair import page_html
        html = re.sub(r'<!-- page:' + key + r' -->(.*?)<!-- /page -->',
                      lambda match: '<!-- page:' + key + ' -->' + page_html() + '<!-- /page -->', html, flags=re.S)
        heading, description = ('Goal predictions' if key == 'goal-prediction' else 'Goal prediction performance'), (
            'Predicted final scores from each team’s recent attack and defence.' if key == 'goal-prediction'
            else 'How the saved final-score predictions turned out.')
        # The date card (theme.js) replaces the old day buttons; the retired model's results are no longer shown.
        html = re.sub(r'\s*<button id="fixed-(?:prev|today|next)"[^>]*>.*?</button>', '', html)
        html = re.sub(r'\s*<details><summary>Previous frozen trial</summary><div id="fixed-history"></div></details>', '', html)
        html = html.replace('<span>NHL game day · New York</span>', '<span>Game day</span>')
    html = re.sub(r'<!-- page:([a-z-]+) -->(.*?)<!-- /page -->',
                  lambda match: match[2] if match[1] == key else '', html, flags=re.S)
    for placeholder, value in {'PAGE_KEY': key, 'PAGE_TITLE': title,
                               'PAGE_HEADING': heading, 'PAGE_DESCRIPTION': description,
                               'PERFORMANCE_START_DATE': auth.PERFORMANCE_START_DATE}.items():
        html = html.replace('{{' + placeholder + '}}', value)
    html = html.replace(f'href="{path}" data-nav',
                        f'href="{path}" data-nav class="active" aria-current="page"')
    html = html.replace('{{SPORT}}', 'nhl').replace('{{COMPETITION}}', 'nhl')
    if key == 'account':
        html = html.replace('<a href="/account">', '<a href="/account" aria-current="page">', 1)
    if key in ('schedule', 'live', 'account'):
        # No probabilities on these pages, so no probability disclaimer and no model-update line (review 26 Dec).
        html = html.replace('<span id="refresh-status">Awaiting data sync</span>', '<span id="refresh-status" hidden></span>')
        html = html.replace('<span>Probabilities are estimates, not betting advice.</span>', '')
    html = html.replace('/app.js?v=multisport-2', '/app.js?v=cleanup-1')  # NHL game centre
    if key in ('goal-prediction', 'goal-performance'):
        if key == 'goal-performance':
            html = html.replace('<option value="pregame">Before the match</option><option value="live">First live forecast</option>',
                '<option value="goal-count" selected>Archived whole-goal estimates</option>')
            html = html.replace('data-page="goal-performance"',
                f'data-page="goal-performance" data-goal-tracking-start="{NHL_GOAL_PERFORMANCE_START}"')
            html = html.replace('aria-label="Goal performance match day" required',
                f'aria-label="Goal performance match day" min="{NHL_GOAL_PERFORMANCE_START}" required')
            html = html.replace('Historical model check', 'Exact-score policy and archived results')
            html = html.replace('Exact-score results for pregame and genuinely observed live forecasts.',
                'Strict exact-score model status and preserved earlier goal-count results.')
        html = html.replace('Live goal & point predictions', 'Live goal predictions')
        html = html.replace('<p class="archive-intro">',
            '<section id="goal-trial" class="daily-score-wrap" aria-label="Experimental five-hour trial" aria-live="polite"></section><p class="archive-intro">', 1)
        html = html.replace('Your teams. One predicted final score. Follow live matches as the score changes.',
            'Exact-score forecasts require verified player inputs and a validated model.')
        html = html.replace('Integer final-score predictions for actual fixtures, updated with the live game.',
            'Verified player inputs, exact-score probability and expected goal error.')
        html = re.sub(r'<script src="/app\.js[^"\s]*" defer></script>',
                      '<script src="/goal-app.js?v=19" defer></script>', html)
        html = html.replace('/sports.css?v=1', '/sports.css?v=7').replace('/sports.css?v=5', '/sports.css?v=7').replace('/sports.css?v=6', '/sports.css?v=7')
        html = html.replace('<span>Match day</span>', '<span>Your date</span>')  # theme.js adds the zone, e.g. India time
    if fixed_goals:
        html = html.replace('/goal-app.js?v=19', '/fixed-goals.js?v=3')
    if key == 'goal-performance':
        html = html.replace('</body>', '<script src="/backtest.js?v=3" defer></script></body>', 1)
    if key == 'performance' or (key == 'goal-prediction' and not fixed_goals):
        html = re.sub(r'<p class="page-intro">.*?</p>', '', html, flags=re.S)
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
        version = bundle.get('feature_version', 'legacy_v1')
        winner_feed = None
        if uses_clean(version):  # clean_v1 bundles only: winner-only corrected copy (shootouts, venue time zones)
            winner_feed = load_winner_feed(PROJECT_DIR / 'data')
            game = clean_history(game, winner_feed)
        self.home_prior = float(teams.loc[teams['HoA'] == 'home', 'won'].mean())
        self.data_dir, self.model_path = data_dir, model_path
        self.game_ids = set(game['game_id'].astype(int))
        self.game_count = len(self.game_ids)
        self.teams = build_team_features(game, teams, feature_version=base_version(version))
        self.goalies = build_goalie_features(game, goalies)
        # Context inputs (rest/travel, goalie quality, margin Elo, shot share, standings) for bundles trained with them.
        self.context = ServingContext(game, teams, goalies) if uses_context(version) else None
        if self.context is not None and winner_feed is not None:
            self.context.venue_time_zones = home_time_zones(game, winner_feed)
        # NEW winner inputs (docs/MODEL_FIX_2026_12.md) for bundles trained with them (model version adaptive_v1).
        self.adaptive = AdaptiveServing(game, teams) if uses_adaptive(version) else None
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
        self._feed_lock = defaultdict(threading.RLock)
        self._feed_retry = {}
        self._input_checked = {}
        self._input_failures = set()
        self._quality_checked = None
        self.data_quality_status = None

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
        # A slow historical feed must not block a different date's live refresh.
        with self._cache_lock:
            feed_lock = self._feed_lock[retry_key]
        recent = cached and now - cached[0] <= max(lifetime, 60)
        if not feed_lock.acquire(blocking=not bool(recent)):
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
            feed_lock.release()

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
            verbose=False, context=self.context, adaptive=self.adaptive)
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

    @staticmethod
    def _pick_uses_older_model(game_id, prediction):
        """True when an unplayed saved pick came from an earlier model/data release.

        The in-memory "refresh after learning" flag is lost on a restart or when a
        capture attempt fails on a flaky network, which left some picks frozen with
        inputs that were missing the teams' latest games. Comparing the saved model
        checksum with the live one is stateless, so those picks still get re-made
        before puck drop. Settled or started games are never touched.
        """
        current = prediction.get('model_sha256')
        saved = auth.prediction_snapshot(game_id)
        return bool(current and saved and saved['captured_state'] == 'FUT'
                    and saved['actual_winner'] is None and saved['model_sha256'] != current)

    def scheduled_predictions(self, game_date, refresh_snapshots=False):
        scheduled = parse_live_date(game_date)
        cache_key = scheduled.isoformat()
        now = time.monotonic()
        with self._cache_lock:
            cached = self._schedule_cache.get(cache_key)
            if cached and not refresh_snapshots and now - cached[0] < SCHEDULE_CACHE_SECONDS:
                return cached[1]
        predictions = []
        failed = False
        for game in fetch_schedule(scheduled):
            if pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC'):
                continue
            auth.record_reference(game['id'], {'start_time_utc': game['startTimeUTC']},
                                  self.home_prior, 'fixed_home_prior_v1')
            try:
                prediction = self.predict(
                    game['homeTeam']['abbrev'], game['awayTeam']['abbrev'], scheduled.isoformat())
            except (RuntimeError, ValueError):
                failed = True
                logging.getLogger(__name__).exception('Pregame prediction for %s will retry', game['id'])
                continue
            prediction.update({'game_id': int(game['id']),
                               'start_time_utc': str(game['startTimeUTC'])})
            # Inference can cross puck drop; never freeze or refresh a pick after start.
            if pd.Timestamp(game['startTimeUTC']) <= pd.Timestamp.now(tz='UTC'):
                continue
            if refresh_snapshots or self._pick_uses_older_model(game['id'], prediction):
                auth.refresh_pending_prediction(game['id'], prediction)
            else:
                auth.record_prediction(game['id'], prediction, 'FUT')
            predictions.append(prediction)
        with self._cache_lock:
            self._schedule_cache = {} if failed else {cache_key: (now, predictions)}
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
                schedule_confirmed = game.get('gameScheduleState', 'OK') == 'OK'
                def team_name(team):
                    place = (team.get('placeName') or {}).get('default', '')
                    common = (team.get('commonName') or team.get('name') or {}).get('default', '')
                    return ((place + ' ' + common).strip() if place else
                            self.names.get(team['abbrev']) or common or team['abbrev'])
                games.append({
                    'game_id': int(game['id']), 'game_date': game.get('gameDate', scheduled.isoformat()),
                    'game_type': {1: 'Preseason', 2: 'Regular season', 3: 'Playoffs'}[game['gameType']],
                    'state': 'OFF' if final else game['gameState'],
                    'time_confirmed': schedule_confirmed, 'model_eligible': schedule_confirmed,
                    'exclusion_reason': None if schedule_confirmed else 'Official schedule is postponed or unconfirmed.',
                    'away': away['abbrev'], 'home': home['abbrev'],
                    'away_name': team_name(away), 'home_name': team_name(home),
                    'away_score': int(away.get('score') or 0), 'home_score': int(home.get('score') or 0),
                    'start_time_utc': str(game['startTimeUTC']),
                    'season': int(game['season']) if game.get('season') is not None else current_season(scheduled),
                    'neutral': game.get('neutralSite') if isinstance(game.get('neutralSite'), bool) else None,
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

    def fixtures_with_freshness(self, game_date):
        games = self.fixtures(game_date, live=True)
        key = (str(game_date), True)
        with self._cache_lock:
            cached = self._fixture_cache.get(key)
            pending = (self._feed_lock[('_fixture_cache', key)]
                       if cached and time.monotonic()-cached[0] >= LIVE_CACHE_SECONDS else None)
        if pending is not None:
            # Capture checks must await an in-flight refresh, not its older UI fallback.
            with pending:
                pass
            games = self.fixtures(game_date, live=True)
        with self._cache_lock:
            cached = self._fixture_cache.get(key)
            stale = cached is None or time.monotonic() - cached[0] >= LIVE_CACHE_SECONDS
        return games, stale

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
                state = ('OFF' if game['gameState'] in FINAL_STATES else
                         'FUT' if game['gameState'] in PREGAME_STATES else game['gameState'])
                if state == 'OFF' and final_game_winner(game) is None:
                    raise RuntimeError('Official final scores are temporarily incomplete. Retry shortly.')
                snapshot = auth.prediction_snapshot(game['id'])
                prediction_error = ''
                retryable = state == 'FUT' and pd.Timestamp(game['startTimeUTC']) > pd.Timestamp.now(tz='UTC')
                if not snapshot and forecasts_ready and retryable:
                    try:
                        prediction = self.predict(home['abbrev'], away['abbrev'], today.isoformat())
                        prediction['game_date'] = game['gameDate']
                        prediction['start_time_utc'] = game['startTimeUTC']
                        if pd.Timestamp(game['startTimeUTC']) > pd.Timestamp.now(tz='UTC'):
                            snapshot = auth.record_prediction(game['id'], prediction, 'FUT')
                        else:
                            retryable = False
                    except (RuntimeError, ValueError) as error:
                        prediction_error = str(error)
                        logging.getLogger(__name__).warning('Prediction %s unavailable: %s', game['id'], error)
                recorded = snapshot and snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance']
                if not recorded:
                    retryable = retryable and snapshot is None
                    if snapshot and state == 'OFF':
                        auth.finalize_prediction(game['id'], final_game_winner(game))
                    games.append({
                        'game_id': int(game['id']), 'game_date': str(game['gameDate']), 'state': state,
                        'start_time_utc': str(game['startTimeUTC']), 'home': home['abbrev'],
                        'away': away['abbrev'], 'home_name': self.names[home['abbrev']],
                        'away_name': self.names[away['abbrev']],
                        'away_score': int(away.get('score') or 0), 'home_score': int(home.get('score') or 0),
                        'forecasts_ready': False, 'pregame_recorded': False,
                        'prediction_retryable': bool(retryable),
                        'prediction_error': prediction_error or ('Pregame forecast is being prepared; automatic retry is active.'
                            if retryable else 'No pregame prediction was recorded before start. Official results are retained for learning.'),
                        'pregame_result': 'pending' if retryable else 'not_scored',
                    })
                    continue
                prediction = {
                    'home': snapshot['home'], 'away': snapshot['away'],
                    'home_name': snapshot['home_name'], 'away_name': snapshot['away_name'],
                    'game_date': snapshot['game_date'],
                }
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
                    'pregame_recorded': snapshot['captured_state'] == 'FUT' and not snapshot['excluded_from_performance'],
                    'start_time_utc': str(game['startTimeUTC']),
                    'away_score': away_score, 'home_score': home_score,
                    'period': period, 'period_type': (game.get('periodDescriptor') or {}).get('periodType'),
                    'clock': str(clock.get('timeRemaining') or ''),
                    'clock_running': bool(clock.get('running')),
                    'home_probability': home_probability,
                    'away_probability': 1 - home_probability,
                    'pregame_winner': pregame_winner, 'pregame_winner_name': pregame_winner_name,
                    'pregame_home_probability': prediction['home_probability'],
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

    def prediction_coverage(self, game_date, observed_games=None):
        """Check the ledger against the schedule, independently of the score feed."""
        fixtures = [game for game in self.fixtures(game_date) if game['game_type'] == 'Regular season']
        snapshots = {row['game_id']: row for row in auth.prediction_history(None)}
        missing, retrying, unscored = [], [], []
        now = pd.Timestamp.now(tz='UTC')
        for game in fixtures:
            row = snapshots.get(game['game_id'])
            if row and row['captured_state'] == 'FUT' and not row['excluded_from_performance']:
                continue
            missing.append(game['game_id'])
            upcoming = game['state'] in PREGAME_STATES and pd.Timestamp(game['start_time_utc']) > now
            (retrying if upcoming and row is None else unscored).append(game['game_id'])
        observed = None if observed_games is None else {row['game_id'] for row in observed_games}
        entry = self._fixture_cache.get((str(game_date), False))
        age = time.monotonic() - entry[0] if entry else 0
        return {'scheduled': len(fixtures), 'predicted': len(fixtures) - len(missing),
                'schedule_age_seconds': round(age, 1), 'schedule_stale': age >= SCHEDULE_CACHE_SECONDS,
                'missing_game_ids': missing, 'retrying_game_ids': retrying,
                'unscored_game_ids': unscored,
                'missing_score_feed_game_ids': [] if observed is None else
                    [game['game_id'] for game in fixtures if game['game_id'] not in observed],
                'source': f'https://api-web.nhle.com/v1/schedule/{game_date}'}

    def collect_pregame_inputs(self):
        """Preserve timestamped official inputs for future feature validation."""
        if self._quality_checked != self.model_sha256:
            from data_quality import report
            quality = report(*load_and_clean(self.data_dir))
            atomic_json(quality, PROJECT_DIR / 'data' / 'evaluations' / 'data_quality.json')
            self.data_quality_status = {'status': quality['status'], 'identity_flags': quality['identity_flags'],
                                       'distribution_alerts': quality['distribution_alerts']}
            self._quality_checked = self.model_sha256
        today = current_game_day()
        observed = 0
        fixtures = [game for day in (today, today + timedelta(days=1)) for game in self.fixtures(day)
                    if game['game_type'] == 'Regular season' and game['state'] in PREGAME_STATES
                    and game.get('model_eligible', True) and game.get('time_confirmed') is not False]
        active = {game['game_id'] for game in fixtures}
        self._input_checked = {key: checked for key, checked in self._input_checked.items() if key[0] in active}
        self._input_failures = {key for key in self._input_failures if key[0] in active}
        for game in fixtures:
            if pd.Timestamp(game['start_time_utc']) <= pd.Timestamp.now(tz='UTC'):
                continue
            for source in ('landing', 'boxscore'):
                key = (game['game_id'], source)
                if time.monotonic() - self._input_checked.get(key, -300) < 60:
                    continue
                self._input_checked[key] = time.monotonic()
                try:
                    payload = fetch_json(f'{WEB_API_BASE}/gamecenter/{game["game_id"]}/{source}', timeout=10)
                    auth.record_pregame_inputs(game['game_id'], source, payload)
                    self._input_failures.discard(key)
                    observed += 1
                except (RuntimeError, ValueError) as error:
                    self._input_failures.add(key)
                    logging.getLogger(__name__).warning('Pregame inputs %s/%s will retry: %s', game['game_id'], source, error)
            minutes = (pd.Timestamp(game['start_time_utc']) - pd.Timestamp.now(tz='UTC')).total_seconds() / 60
            key = (game['game_id'], 'roster')
            if 0 < minutes <= 90 and time.monotonic() - self._input_checked.get(key, -300) >= 60:
                self._input_checked[key] = time.monotonic()
                unavailable = {'id': int(game['game_id']), 'startTimeUTC': game['start_time_utc'],
                    'gameState': game['state'], 'home': str(game['home']), 'away': str(game['away']),
                    'game_date': game['game_date'], 'html': None}
                try:
                    from nhl_pregame import fetch_roster
                    payload = fetch_roster(game)
                    auth.record_pregame_inputs(game['game_id'], 'roster', payload or unavailable)
                    self._input_failures.discard(key)
                    if payload is not None:
                        observed += 1
                except (RuntimeError, ValueError) as error:
                    auth.record_pregame_inputs(game['game_id'], 'roster', unavailable)
                    self._input_failures.add(key)
                    logging.getLogger(__name__).warning('Official lineup %s will retry: %s', game['game_id'], error)
        return {'observed': observed, 'failed_game_ids': sorted({key[0] for key in self._input_failures}),
                'goalie_confirmation': 'Official roster starter markers, observed before start, are archived when available. '
                    'Goalie leaders are not confirmed starters. New lineup inputs are not yet used by the score model.'}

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
                'startTimeUTC': registry_start_utc(row),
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
                'start_time_utc': game.get('startTimeUTC') or None,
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
                'start_time_utc': (pd.Timestamp(row.date_time_GMT).tz_localize('UTC') if pd.Timestamp(row.date_time_GMT).tzinfo is None
                                   else pd.Timestamp(row.date_time_GMT)).isoformat(),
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
                    'start_time_utc': game.get('startTimeUTC') or None,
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


class LocalServer(AccountServerMixin, ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, predictor, bind_and_activate=True):
        self._worker_stop = threading.Event()
        self.init_accounts()
        super().__init__(address, handler, bind_and_activate=bind_and_activate)
        self.predictor = predictor
        from score_decision import decision_goal_prediction
        # NHL goal picks pass through unchanged (see score_decision.py); IceEdge is NHL-only since 2026-12-16.
        self.goals = decision_goal_prediction(ScoreService)(None, lambda: self.predictor)
        from nhl_fixed_pair import FixedPair
        self.fixed_pair = FixedPair(self.goals)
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
        self._worker_threads = {}
        self._capture_checked = None
        self._capture_status = {}
        self._results_checked = None
        self._results_error = False
        self._inputs_checked, self._inputs_error = None, False
        self.input_status = {'state': 'waiting'}
        self.learning_status = {
            'state': 'ready', 'message': f'Model includes {predictor.game_count:,} completed games.',
            'updated_at': predictor.refreshed_at,
        }

    def max_rate_buckets(self):
        return MAX_RATE_BUCKETS  # read from app at call time (tests patch app.MAX_RATE_BUCKETS)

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
            try:
                raw_games = self.predictor.scoreboard(game_day)
            except RuntimeError:
                return f'Results check delayed. Picks use the verified model through {self.predictor.data_cutoff}.'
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
            return f'Results are being learned. Picks use the verified model through {self.predictor.data_cutoff}.'
        if waiting:
            return f'Previous games are unfinished. Picks use the verified model through {self.predictor.data_cutoff}.'
        return ''

    def capture_cycle(self):
        """Keep capture independent of slow result downloads and research jobs."""
        today = current_game_day()
        capture_failed = False
        status = {}
        # Save tomorrow's early starts privately before result downloads or retraining.
        for game_day in (today, today + timedelta(days=1)):
            try:
                refresh = self._refresh_after_learning and game_day.isoformat() not in self._prepared_dates
                self.predictor.scheduled_predictions(game_day, refresh_snapshots=refresh)
                self._prepared_dates.add(game_day.isoformat())
                status[str(game_day)] = self.predictor.prediction_coverage(game_day)
                if status[str(game_day)]['missing_game_ids']:
                    logging.getLogger(__name__).error('Missing pregame picks: %s', status[str(game_day)]['missing_game_ids'])
            except (RuntimeError, ValueError) as error:
                capture_failed = True
                status[str(game_day)] = {'error': str(error)[:220]}
                logging.getLogger(__name__).warning('Pregame capture for %s will retry: %s', game_day, error)
        self._capture_status = status
        self._capture_checked = time.monotonic()
        if not capture_failed:
            self._refresh_after_learning = False

    def daily_cycle(self, capture=True):
        """Run independently of browser traffic, including across midnight and restarts."""
        today = current_game_day()
        if capture:
            self.capture_cycle()
        self._results_error = False
        try:
            finished = self.predictor.scoreboard(today)
        except RuntimeError as error:
            self._results_error = True
            logging.getLogger(__name__).warning('Results feed will retry: %s', error)
            finished = []
        if finished and all(game['gameState'] in FINAL_STATES for game in finished):
            self.maybe_learn([{'game_id': int(game['id']), 'state': 'OFF'} for game in finished])
        try:
            message = self.require_forecast_ready(today.isoformat())
            self._results_error = self._results_error or message.startswith('Results check delayed')
        except (RuntimeError, ValueError) as error:
            self._results_error = True
            logging.getLogger(__name__).warning('Learning check will retry; retaining verified model: %s', error)
        self._results_checked = time.monotonic()
        scoreboard = self.prediction_scores()
        if isinstance(scoreboard, dict) and isinstance(scoreboard.get('total'), dict):
            total = scoreboard['total']
            signature = (today, total['scored'], total['pending'])
            if signature != self._last_evaluation_signature:
                try:
                    write_prospective_report(prospective_database())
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
        if self.fixed_pair.enabled:
            try:  # daily refit of the NHL goal model (also runs from the sleep catch-up via daily_cycle)
                self.fixed_pair.goal_model()
            except (OSError, RuntimeError, ValueError) as error:
                logging.getLogger(__name__).warning('Goal model refit will retry: %s', error)

    def start_worker(self):
        if self.fixed_pair.enabled:
            worker = threading.Thread(target=self.fixed_pair.cycle, args=(self._worker_stop,), name='nhl-fixed-pair', daemon=True)
            self._worker_threads['fixed-pair'] = worker
            worker.start()
        def inputs():
            self.input_status = self.predictor.collect_pregame_inputs()
            self._inputs_error = bool(self.input_status.get('failed_game_ids'))
            from nhl_starter_model import refresh_current
            self.input_status['starter_statistics'] = refresh_current(self.goals.root/'starters')
        def run(name, cycle):
            while not self._worker_stop.is_set():
                try:
                    cycle()
                except Exception as exc:
                    logging.getLogger(__name__).warning('%s cycle retry: %s', name, exc)
                    if name == 'results':
                        self.learning_status = {
                            'state': 'waiting', 'message': str(exc)[:220],
                            'updated_at': datetime.now(timezone.utc).isoformat(),
                        }
                    elif name == 'inputs':
                        self._inputs_error = True
                        self.input_status = {'state': 'waiting', 'message': str(exc)[:220]}
                finally:
                    if name == 'inputs':
                        self._inputs_checked = time.monotonic()
                self._worker_stop.wait(LIVE_CACHE_SECONDS)
        for name, cycle in (('capture', self.capture_cycle), ('results', lambda: self.daily_cycle(capture=False)),
                            ('inputs', inputs)):
            worker = threading.Thread(target=run, args=(name, cycle), name=f'nhl-{name}', daemon=True)
            self._worker_threads[name] = worker
            worker.start()
        from catchup import CatchUp
        if getattr(self, 'catchup', None) is None:
            self.catchup = CatchUp(self, PROJECT_DIR / 'data' / 'operations')
        worker = threading.Thread(target=self.catchup.loop, args=(self._worker_stop,), name='nhl-catchup', daemon=True)
        self._worker_threads['catchup'] = worker
        worker.start()
        for name, target in (('goals', self.goals.cycle), ('goals-training', self.goals.training_cycle)):
            worker = threading.Thread(target=target, args=(self._worker_stop,), name=name, daemon=True)
            self._worker_threads[name] = worker
            worker.start()

    def operational_status(self):
        now = time.monotonic()
        issues = []
        if 'fixed-pair' in self._worker_threads:
            if not self._worker_threads['fixed-pair'].is_alive():
                issues.append('fixed_pair_worker_stopped')
            if self.fixed_pair.checked is None or now-self.fixed_pair.checked > 300:
                issues.append('fixed_pair_check_overdue')
            if self.fixed_pair.error:
                issues.append('fixed_pair_failed')
        for name in ('capture', 'results', 'inputs', 'goals', 'goals-training'):
            worker = self._worker_threads.get(name)
            if worker is None or not worker.is_alive():
                issues.append(f'{name}_worker_stopped')
        for name, checked in (('capture', self._capture_checked), ('results', self._results_checked),
                              ('inputs', self._inputs_checked)):
            if checked is None or now - checked > 300:
                issues.append(f'{name}_check_overdue')
        if self.goals._cycle_checked is None or now - self.goals._cycle_checked > 300:
            issues.append('goals_check_overdue')
        if self.goals._cycle_error:
            issues.append('goals_cycle_failed')
        if self.goals._training_checked is None or now - self.goals._training_checked > 300:
            issues.append('goals_training_check_overdue')
        if self.goals._training_error:
            issues.append('goals_training_failed')
        exact=getattr(self.goals,'_exact',None)
        qualification = (exact.qualification_status() if exact is not None else
                         {'qualified_model_active':False, 'model_state':'not_started',
                          'model_error':'Exact-score model checks have not started.'})
        if exact is not None:
            if not exact.checked or now-exact.checked>300:
                issues.append('exact_telemetry_overdue')
            elif exact.status.get('state')=='failed':
                issues.append('exact_telemetry_failed')
        if qualification['model_state']=='invalid_forecasts_withheld':
            issues.append('exact_model_invalid')
        expected = {str(current_game_day()), str(current_game_day() + timedelta(days=1))}
        if self._results_error:
            issues.append('results_feed_unavailable')
        if self._inputs_error:
            issues.append('pregame_inputs_unavailable')
        if set(self._capture_status) != expected:
            issues.append('schedule_check_overdue')
        for day, coverage in self._capture_status.items():
            if coverage.get('error'):
                issues.append(f'schedule_unavailable:{day}')
            elif coverage['missing_game_ids']:
                issues.append(f'missing_pregame_picks:{day}')
            elif coverage.get('schedule_stale'):
                issues.append(f'schedule_feed_stale:{day}')
        score_status = [{'sport': sport, 'competition': competition,
                         'status': 'failed' if value['error'] else 'overdue' if now - value['checked'] > 300 else 'ok'}
                        for (sport, competition), value in self.goals._capture_status.copy().items()]
        return {'status': 'degraded' if issues else 'ok', 'issues': issues, 'goal_competitions': score_status,
                'nhl_goal_error': self.goals._cycle_error,
                'nhl_training_error': self.goals._training_error,
                'fixed_pair_error': self.fixed_pair.error,
                'exact_telemetry':exact.status if exact is not None else {'state':'not_started'},
                'exact_forecasts':{**qualification,
                    'note':'Healthy service status does not imply that an exact-score model or fixture has passed its forecast gate.'},
                'model_data_age_days': (current_game_day() - self.predictor.data_cutoff).days}

    def server_close(self):
        self._worker_stop.set()
        self._mail_pool.shutdown(wait=False, cancel_futures=True)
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
            payload['scope'] = 'All recorded model versions'
            digest = getattr(self.predictor, 'model_sha256', None)
            if digest:
                payload['current_model'] = {'model_sha256': digest,
                    **auth.prediction_scoreboard(through_date=today, model_sha256=digest)['total']}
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
                incumbent = verified_model_bundle(old.model_path)[0]
                if uses_clean(incumbent.get('feature_version')):
                    # clean_v1: retrain on the same winner-only corrected copy the server predicts from.
                    game = clean_history(game, load_winner_feed(PROJECT_DIR / 'data'))
                    featured_teams = build_team_features(game, teams)
                    featured_goalies = build_goalie_features(game, goalies)
                    dataset = mark_clean(assemble_dataset(game, featured_teams, featured_goalies))
                if uses_context(incumbent.get('feature_version')):
                    # Same context inputs as the current model (docs/WIN_MODEL_DIAGNOSIS_2026_12.md).
                    dataset = add_context(dataset, game, teams, goalies)
                if uses_adaptive(incumbent.get('feature_version')):
                    # NEW winner recipe: refit the same fixed recipe (inputs, C, season weights) on the new games;
                    # promotion_quality/recent_quality below still gate it against the current model.
                    dataset = add_adaptive_inputs(dataset, game, teams)
                    train_and_evaluate(dataset, staging_model, template=clone(incumbent['model']))
                else:
                    train_and_evaluate(dataset, staging_model, incumbent=incumbent)
                candidate = Predictor(staging, staging_model)
                if candidate.game_count <= old.game_count:
                    raise RuntimeError('Refreshed data did not add a completed game; keeping the current model.')
                candidate_bundle = verified_model_bundle(staging_model)[0]
                quality = promotion_quality(dataset, candidate_bundle, incumbent)
                if quality['accepted']:
                    quality['recent'] = recent_quality(dataset, candidate_bundle, incumbent)
                    quality['accepted'] = bool(quality['recent']['accepted'])
                atomic_json(quality, staging / 'promotion.json')
                record_learning(quality, learned, candidate.game_count, str(game['date_time_GMT'].max())[:10])
                if not quality['accepted']:
                    review = data_parent / f'rejected-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}'
                    os.replace(staging, review)
                    raise RuntimeError('The updated model was not better on recent games, so the current model was kept.')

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
                prune_releases(data_parent, keep={release, old.data_dir})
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


class AppHandler(CommonHandler):
    """The full local app: shared plumbing from web_common plus the prediction routes."""

    def _active_teams(self):
        return self.server.predictor.active_teams

    def _admin_summary(self):
        import admin
        return admin.summary(self.server)

    def _predict(self):
        try:
            payload = self._read_json()
            required = {'home', 'away', 'game_date'}
            if not isinstance(payload, dict) or set(payload) != required:
                raise ValueError('Only home, away and game_date are accepted.')
            message = self.server.require_forecast_ready(payload['game_date'])
            result = self.server.predictor.predict(payload['home'], payload['away'], payload['game_date'])
            self._json(200, {**result, 'forecast_message': message})
        except (json.JSONDecodeError, RuntimeError, TypeError, ValueError) as exc:
            self._json(400, {'error': friendly_feed_error(exc)})

    def _app_get(self, parsed):
        if parsed.path == '/ready':
            operations = self.server.operational_status()
            try:
                ready = trained_probability(0, 0, 1, 1200) is not None
                with auth._db() as connection:
                    connection.execute('SELECT 1 FROM users LIMIT 1').fetchone()
                ready = ready and self.server.predictor.game_count > 0 and operations['status'] == 'ok'
            except Exception:
                ready = False
            self._json(200 if ready else 503, {**operations, 'status': 'ok' if ready else 'unavailable'})
        elif parsed.path in PAGE_ROUTES:
            if not self._user():
                self._redirect('/login')
            else:
                query = parse_qs(parsed.query)
                sport, competition = query.get('sport', ['nhl'])[0], query.get('competition', [None])[0]
                if sport != 'nhl' or competition not in (None, 'nhl', 'auto'):
                    # Old links to removed sports (or mistyped ones) open the NHL page (NHL-only since 2026-12-16).
                    self._redirect('/' if sport != 'nhl' else parsed.path)
                    return True
                self._send_bytes(200, render_page(parsed.path).encode('utf-8'), 'text/html; charset=utf-8')
        elif parsed.path == '/api/backtest':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            self._json(200, backtest_summary())
        elif parsed.path == '/api/goals':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            query = parse_qs(parsed.query, keep_blank_values=True)
            if any(len(values) != 1 for values in query.values()):
                raise ValueError('Duplicate score request parameter.')
            sport, competition = query.get('sport', ['nhl'])[0], query.get('competition', [None])[0]
            _, competition = selection(sport, competition)  # only 'nhl' is accepted
            action = query.get('action', ['status'])[0]
            allowed = {'status': set(), 'performance': set(), 'board': {'date'}}
            if action == 'performance' and 'date' in query:
                allowed['performance'] = {'date'}
            if action not in allowed or set(query) - {'sport', 'competition', 'action'} != allowed[action]:
                raise ValueError('Invalid score request parameters.')
            if sport == 'nhl' and self.server.fixed_pair.enabled:
                day = query.get('date', [str(current_game_day())])[0]
                date.fromisoformat(day)
                from nhl_five_hour import progress as frozen_progress
                games, stale = self.server.predictor.fixtures_with_freshness(day)
                import nhl_goal_tolerance
                import nhl_goal_display
                fixed = nhl_goal_display.progress(self.server.fixed_pair, day)
                if fixed:
                    fixed['within_one'] = nhl_goal_tolerance.progress(self.server.goals, fixed['release'])
                    import nhl_goal_rule
                    fixed['user_rule'] = nhl_goal_rule.performance(self.server.goals, fixed['release'], day)
                result = {'fixed_pair': fixed, 'games': games,
                          'feed_stale': stale, 'five_hour_trial': frozen_progress(self.server.goals),
                          'refresh_seconds': 15}
            elif action == 'status':
                result = self.server.goals.status(sport, competition)
            elif action == 'performance':
                result = self.server.goals.performance(sport, competition, query.get('date', [None])[0])
                import score_tolerance
                result['within_tolerance'] = score_tolerance.progress(self.server.goals.ledger, sport, competition)
            elif action == 'board':
                result = self.server.goals.board(sport, competition, query['date'][0])
            self._json(200, result)
        elif parsed.path == '/api/model-info':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            bundle, digest = verified_model_bundle(self.server.predictor.model_path)
            comparison = bundle.get('comparison') or {}
            self._json(200, {'name': 'NHL', 'source': 'Official NHL API',
                'data_cutoff': self.server.predictor.data_cutoff.isoformat(),
                'completed_games': self.server.predictor.game_count,
                'input_collection': self.server.input_status,
                'goal_probability_validation': self.server.goals.probability_status,
                'selected_goal_model': __import__('nhl_goal_display').progress(self.server.fixed_pair) if self.server.fixed_pair.enabled else None,
                'starter_validation': self.server.goals.starter_status,
                'goalie_features': 'Last known starter history; upcoming starter confirmation is not established.',
                'data_quality': self.server.predictor.data_quality_status,
                'learning': {**self.server.learning_status, 'history': learning_history(),
                             'catchup': (self.server.catchup.history(5)
                                         if getattr(self.server, 'catchup', None) else [])},
                'live_record': (lambda board: board.get('total') if isinstance(board, dict) else None)(self.server.prediction_scores()),
                'model': {'name': bundle['model_name'], 'version': digest,
                    'trained_games': bundle.get('training_games') or (int(bundle['scaler'].n_samples_seen_) if bundle.get('scaler') else None),
                    'trained_through': bundle.get('trained_through'), 'target': 'Regular-season home-team win, including overtime and shootouts',
                    'features': bundle['feat_cols'], 'comparison': bundle.get('comparison'), 'report': {'test_accuracy': bundle['test_metrics']['accuracy'],
                        'test_log_loss': bundle['test_metrics']['log_loss'], 'test_season': bundle['test_season'],
                        'test_games': comparison.get('test_games'),
                        'baseline_accuracy': comparison.get('baseline_test', {}).get('accuracy'),
                        'note': 'Historical evaluation of the selected configuration; not prospective accuracy.'}}})
        elif parsed.path == '/api/status':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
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
                return True
            query = parse_qs(parsed.query, keep_blank_values=True)
            if set(query) != {'date'} or len(query['date']) != 1:
                raise ValueError('Exactly one date parameter is required.')
            self._json(200, {'games': self.server.predictor.fixtures(query['date'][0])})
        elif parsed.path in ('/api/live', '/api/estimates'):
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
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
                    forecast_message = self.server.require_forecast_ready(game_date.isoformat())
                except (RuntimeError, ValueError) as exc:
                    forecast_message = f'Learning check delayed. Using the last verified model: {exc}'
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
                **({'coverage': predictor.prediction_coverage(game_date, games)}
                   if parsed.path == '/api/estimates' else {}),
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
                return True
            self._json(200, self.server.prediction_scores())
        elif parsed.path == '/api/archive':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            query = parse_qs(parsed.query, keep_blank_values=True)
            if set(query) != {'season'} or len(query['season']) != 1:
                raise ValueError('Exactly one NHL archive season is required.')
            self._json(200, recorded_predictions(self.server.predictor.game_archive(query['season'][0])))
        elif parsed.path == '/api/history':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            query = parse_qs(parsed.query, keep_blank_values=True)
            if set(query) != {'team'} or len(query['team']) != 1:
                raise ValueError('Exactly one team parameter is required.')
            self._json(200, recorded_predictions(self.server.predictor.team_history(query['team'][0])))
        elif parsed.path == '/api/nhl/standings':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            if parsed.query:
                raise ValueError('Standings take no parameters.')
            if getattr(self.server, 'nhl_standings', None) is None:
                from nhl_game_centre import Standings
                self.server.nhl_standings = Standings()
            self._json(200, self.server.nhl_standings.get(current_game_day().isoformat()))
        elif parsed.path == '/api/nhl/game-centre':
            if not self._user():
                self._json(401, {'error': 'Sign in to continue.'})
                return True
            query = parse_qs(parsed.query, keep_blank_values=True)
            if set(query) != {'game'} or len(query['game']) != 1:
                raise ValueError('Exactly one game parameter is required.')
            if getattr(self.server, 'game_centre', None) is None:
                from nhl_game_centre import GameCentre
                self.server.game_centre = GameCentre()
            self._json(200, self.server.game_centre.get(query['game'][0]))
        else:
            return False
        return True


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


def prospective_database():
    """SQLite path for the private prospective report; with Postgres, a fresh private SQLite export."""
    if not db_backend.using_postgres():
        return auth.DB_PATH
    target = PROJECT_DIR / 'data' / 'operations' / 'accounts-export.sqlite3'
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    target.unlink(missing_ok=True)
    return db_backend.export_to_sqlite(target)


def configure_environment():
    load_environment(PROJECT_DIR / '.env')
    auth.DB_PATH = Path(os.getenv('ICEEDGE_DB', PROJECT_DIR / 'data' / 'iceedge.sqlite3'))
    origin = os.getenv('ICEEDGE_PUBLIC_ORIGIN', '').rstrip('/')
    if origin:
        parsed = urlparse(origin)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.path or parsed.query or parsed.fragment):
            raise ValueError('ICEEDGE_PUBLIC_ORIGIN must be an HTTPS origin without a path.')
    if auth.production_mode() and not origin:
        raise ValueError('ICEEDGE_ENV=production needs ICEEDGE_PUBLIC_ORIGIN (https://...) for secure cookies.')
    auth.bootstrap_admin()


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
    import sys
    from catchup import keep_awake_enabled
    if keep_awake_enabled() and sys.platform == 'darwin' and Path('/usr/bin/caffeinate').is_file():
        # Opt-in only (ICEEDGE_KEEP_AWAKE=1). By default the Mac may sleep; catchup.py redoes missed
        # work on wake and marks games that started while asleep as missed (never back-filled).
        import subprocess
        subprocess.Popen(['/usr/bin/caffeinate', '-is', '-w', str(os.getpid())],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        serve(create_application(data_dir=args.data_dir, model_path=args.model, port=args.port),
              **{**SERVER_OPTIONS, 'host': args.host, 'port': args.port})
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise SystemExit(f'Port {args.port} is already in use. Open the existing server or stop it before restarting.') from None
        raise
