"""Pregame score regressors, chronological evaluation and a separate frozen ledger."""
import argparse
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import gzip
import hashlib
from io import BytesIO
from itertools import groupby
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import PoissonRegressor, Ridge
from sklearn.impute import SimpleImputer
from sklearn.multioutput import MultiOutputRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_performance import metrics, total_measures, intervals, nhl_rate_metrics, nhl_joint_metrics, score_quality
from goal_live import live_score, train_remaining
from goal_features import WINDOW, MIN_SAMPLES, FEATURE_NAMES, score_features, final_scores, score_day, nhl_season_masks
from nhl_distribution import score_distribution
from sports import SPORTS, SportsHub, selection, validate_day
from update_data import PROJECT_DIR, atomic_json
from team_strength import TeamStrengthModel, sequence_predictions, tune as tune_team_strength, uses_team_strength

ROOT = PROJECT_DIR / 'data' / 'goals'
# Declared before testing; these hit rates are never labelled exact-score accuracy.
TOLERANCE = {'nhl': 1, 'football': 1, 'basketball': 10, 'rugby': 7,
             'tennis': 1, 'volleyball': 1, 'table-tennis': 1}
UNITS = {sport: 'sets' if sport in ('tennis', 'volleyball', 'table-tennis') else
         'points' if sport in ('basketball', 'rugby') else 'goals' for sport in SPORTS}
POLICY = 'prior_day_score_35_v2'
NHL_GOAL_PERFORMANCE_START = '2026-11-02'


def model_policy(sport):
    if sport in ('tennis', 'volleyball', 'table-tennis'):
        return 'verified_set_format_score_35_v3'
    return 'nhl_league_day_score_35_v3' if sport == 'nhl' else POLICY


def eligible(games):
    result, seen = [], {}
    for game in games:
        if game.get('state') != 'OFF' or not game.get('model_eligible', True) or game.get('result_type') in ('retired', 'no_play', 'unverified'):
            continue
        moment = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
        if moment.tzinfo is None or str(game['home']) == str(game['away']):
            raise ValueError('Score history needs distinct participants and timezone-aware starts.')
        scores = [game[side + '_score'] for side in ('home', 'away')]
        if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value)
               or value < 0 or value != int(value) for value in scores):
            raise ValueError('Score history contains an invalid final score.')
        key = str(game['game_id'])
        signature = (game['home'], game['away'], moment.isoformat(), *scores)
        if key in seen:
            if seen[key] != signature:
                raise ValueError('Conflicting historical scores for one game.')
            continue
        seen[key] = signature
        result.append({**game, 'start_time_utc': moment.astimezone(timezone.utc).isoformat()})
    return sorted(result, key=lambda game: (game['start_time_utc'], str(game['game_id'])))


def baseline(values):
    return np.column_stack(((values[:, 0] + values[:, 5]) / 2,
                            (values[:, 4] + values[:, 1]) / 2))


def estimate(model, values):
    if isinstance(model, dict):
        model = model['pregame']
    if isinstance(model, TeamStrengthModel):
        raise TypeError('Team-strength releases forecast from their frozen history, not feature rows.')
    result = np.maximum(0, baseline(values) if model is None else model.predict(values))
    if result.shape != (len(values), 2) or not np.isfinite(result).all():
        raise RuntimeError('Score model returned invalid predictions.')
    return result


def train(games, sport, live_snapshots=None, incumbent=None, competition=None):
    games = eligible(games)
    if sport == 'nhl' and any(game['start_time_utc'][:10] >= '2005-10-01' and
            game['home_score'] == game['away_score'] for game in games):
        raise ValueError('Modern NHL final scores cannot be tied; normalize verified shootout results first.')
    if len(games) < 100:
        raise RuntimeError('At least 100 verified completed matches are required for score evaluation.')
    values, actual, games, _ = score_features(games, sport)
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    low_history = int((~supported).sum())
    format_known = np.array([type(game.get('best_of')) is int and game['best_of'] in
                            ((3, 5) if sport == 'tennis' else (3, 5, 7)) for game in games])
    if sport in ('tennis', 'table-tennis'):
        supported &= format_known
        if supported.sum() < 100:
            raise RuntimeError('Need 100 supported matches with a verified best-of format for set-score evaluation.')
    dates = np.array([score_day(game, sport).isoformat() for game in games])
    days = sorted(set(dates[supported]))
    if len(days) < 10 or supported.sum() < 100:
        raise RuntimeError('Insufficient history: need 100 matches with at least 30 prior matches per participant.')
    validation_day, test_day = days[int(len(days) * .6)], days[int(len(days) * .8)]
    before = (dates < validation_day) & supported
    validation = (dates >= validation_day) & (dates < test_day) & supported
    test = (dates >= test_day) & supported
    if sport == 'nhl':
        before, validation, test = nhl_season_masks(dates, supported)
        validation_day, test_day = min(dates[validation]), min(dates[test])
    if min(before.sum(), validation.sum(), test.sum()) < 10:
        raise RuntimeError('Insufficient matches in a chronological score split with 30-match support.')
    candidates = {'recent_attack_defence': None,
        'ridge': make_pipeline(SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True),
                               StandardScaler(), Ridge(alpha=10)),
        'poisson': make_pipeline(SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True),
                                 StandardScaler(), MultiOutputRegressor(PoissonRegressor(alpha=1, max_iter=1000))),
        'histogram_boosting': MultiOutputRegressor(HistGradientBoostingRegressor(
            max_iter=80, max_leaf_nodes=15, l2_regularization=10, random_state=42))}
    reference_name = 'recent_attack_defence'
    if sport == 'nhl' and incumbent is not None:
        previous = incumbent[0]
        previous = previous['pregame'] if isinstance(previous, dict) else previous
        candidates['incumbent'] = clone(previous) if previous is not None else None
        reference_name = 'incumbent'
    comparison, validation_predictions = {}, {}
    earlier = [game for game, day in zip(games, dates) if day < validation_day]
    def decode(expected, mask, history):
        formats = [game['best_of'] for game, include in zip(games, mask) if include] if sport in ('tennis', 'table-tennis') else None
        return final_scores(expected, sport, history, formats)
    with threadpool_limits(limits=1):
        for name, model in candidates.items():
            if model is not None:
                model.fit(values[before], actual[before])
            expected = estimate(model, values[validation])
            score = decode(expected, validation, earlier)
            comparison[name] = metrics(actual[validation], score, TOLERANCE[sport])
            comparison[name]['mean_estimate_mae'] = float(abs(actual[validation] - expected).mean())
            if sport == 'nhl':
                comparison[name].update(nhl_rate_metrics(actual[validation], expected))
                comparison[name].update(nhl_joint_metrics(actual[validation], expected, score))
            validation_predictions[name] = expected
        guarded = ({key: score_quality(value, comparison[reference_name]) for key, value in comparison.items()}
                   if sport == 'nhl' else {})
        choices = [key for key in comparison if not guarded or guarded[key]['accepted']]
        name = min(choices, key=lambda item: (-comparison[item]['exact_match_accuracy'],
                                                comparison[item]['mean_estimate_mae']))
        strength = uses_team_strength(sport, competition)
        if strength:
            # Owner-approved override (docs/GOALS_AND_WINNERS_2026-12.md): the team-strength model is
            # served here regardless of exact-score rank; its parameters are tuned on validation only.
            name, model = 'team_strength', tune_team_strength(games, validation)
            expected, score = sequence_predictions(model, games, validation)
            comparison[name] = metrics(actual[validation], score, TOLERANCE[sport])
            comparison[name]['mean_estimate_mae'] = float(abs(actual[validation] - expected).mean())
            validation_predictions[name] = expected
        else:
            model = candidates[name]
        radius = np.quantile(abs(actual[validation] - validation_predictions[name]), .8, axis=0, method='higher')
        fitted = (dates < test_day) & supported
        earlier = [game for game, day in zip(games, dates) if day < test_day]
        if strength:
            expected, score = sequence_predictions(model, games, test)
        else:
            if model is not None:
                model.fit(values[fitted], actual[fitted])
            expected = estimate(model, values[test])
            score = decode(expected, test, earlier)
        reference = decode(baseline(values[test]), test, earlier)
        pairs, counts = np.unique(actual[fitted], axis=0, return_counts=True)
        if sport in ('nhl', 'basketball', 'tennis', 'volleyball', 'table-tennis'):
            counts[pairs[:, 0] == pairs[:, 1]] = 0
        modal = np.tile(pairs[counts.argmax()], (test.sum(), 1))
        test_metrics = metrics(actual[test], score, TOLERANCE[sport])
        test_metrics['mean_estimate_mae'] = float(abs(actual[test] - expected).mean())
        if sport == 'nhl':
            test_metrics.update(nhl_rate_metrics(actual[test], expected))
            test_metrics.update(nhl_joint_metrics(actual[test], expected, score))
        report = {'policy': model_policy(sport), 'sport': sport, 'unit': UNITS[sport],
            'name': incumbent[1]['name'] if name == 'incumbent' else name,
            'window': WINDOW, 'minimum_samples': MIN_SAMPLES, 'feature_names': FEATURE_NAMES,
            'training_games': int(before.sum()), 'validation_games': int(validation.sum()),
            'test_games': int(test.sum()), 'historical_test_fit_games': int(fitted.sum()),
            'fitted_games': int(supported.sum()), 'history_games': len(games),
            'excluded_low_history_games': low_history,
            'excluded_unknown_format_games': int((~format_known).sum()) if sport in ('tennis', 'table-tennis') else 0,
            'validation_start': validation_day, 'validation_end': max(dates[validation]),
            'test_start': test_day, 'test_end': max(dates[test]),
            'data_start': dates[0], 'data_cutoff': dates[-1],
            'selection': ('owner-approved team-strength model (2026-12 study); parameters tuned on validation total log loss'
                          if strength else 'earlier validation exact full-match accuracy, then mean-estimate MAE'),
            'evaluation_split': 'completed NHL seasons; current season excluded' if sport == 'nhl' else 'chronological league days',
            'validation': comparison, 'test': test_metrics,
            'baseline_test': metrics(actual[test], reference, TOLERANCE[sport]),
            'constant_score_test': metrics(actual[test], modal, TOLERANCE[sport]),
            'feature_coverage': {key: float(np.isfinite(values[supported, index]).mean())
                                 for index, key in enumerate(FEATURE_NAMES)},
            'interval_radius': radius.tolist(), 'interval_nominal_coverage': .8,
            'unavailable_features': ['confirmed pregame starter', 'timestamped injuries and expected lineups',
                'current shot-quality / xG history', 'verified travel distance and venue time zones'],
            'note': 'Historical sequential evaluation; weights fixed during test. Only earlier days enter form. '
                    'Minimum 30, maximum 35 prior matches per participant. Missing measurements stay missing. '
                    'Future accuracy is unknown; prospective evidence is reported separately.'}
        if sport == 'nhl':
            report['training_source'] = ('official_nhl_api_json' if all(
                game.get('history_source') == 'official_nhl_api_json' for game in games) else 'legacy_or_mixed')
            report['quality_guard'] = {'policy': 'nhl_joint_validation_guard_v2', 'reference': reference_name,
                'selected': name, 'candidates': guarded, 'test_used_for_selection': False,
                'note': 'Candidate and incumbent architectures are refitted on the same earlier training rows. '
                        'Validation exact-score accuracy, score MAE, joint score loss and Poisson rate diagnostics must not regress. '
                        'This guard is not evidence of improved future accuracy.'}
        low, high = intervals(expected, radius)
        rows = [{key: game[key] for key in ('game_id', 'home_name', 'away_name', 'start_time_utc', 'home_score', 'away_score')}
                | {'expected': predicted.tolist(), 'score': point.tolist(),
                   'interval_low': lo.tolist(), 'interval_high': hi.tolist()}
                for game, predicted, point, lo, hi in zip(np.asarray(games, dtype=object)[test], expected, score, low, high)]
        if model is not None and not strength:
            model.fit(values[supported], actual[supported])
        if strength:
            report['team_strength'] = {'half_life': model.half_life, 'shrink': model.shrink, 'rho': model.rho}
        if sport == 'nhl':
            if live_snapshots is not None:
                live_model, report['live_model'] = train_remaining(games, values, actual, supported, BytesIO(live_snapshots))
            else:
                live_model, report['live_model'] = None, {'available': False, 'reason': 'No historical live-state file.'}
            model = {'pregame': model, 'live': live_model}
    return model, report, rows, games


class GoalPrediction:
    def __init__(self, hub=None, nhl_predictor=None, root=ROOT):
        self.hub, self.nhl_predictor, self.root = hub or SportsHub(), nhl_predictor, Path(root)
        self._locks, self._cache, self._checked = defaultdict(threading.RLock), {}, {}
        self._fit_locks = defaultdict(threading.Lock)
        self._schema_lock = threading.Lock()
        self._cycle_checked, self._cycle_error = None, None
        self._training_checked, self._training_error = None, None
        self._capture_status, self._training_errors = {}, {}
        self._probability_checked = 0
        self.probability_status = {'state': 'waiting'}
        self.starter_status = {'state': 'not_trained'}

    def directory(self, sport, competition):
        selection(sport, competition)
        return self.root / sport / competition

    def history(self, sport, competition):
        if sport != 'nhl':
            return self.hub.history(sport, competition)
        from nhl_goal_history import history
        return history(self.root / 'api-history')

    def fit(self, sport, competition, games=None):
        with self._fit_locks[(sport, competition)], threadpool_limits(limits=1):
            today = datetime.now(ZoneInfo('America/New_York') if sport == 'nhl' else timezone.utc).date()
            games = eligible(self.history(sport, competition) if games is None else games)
            games = [game for game in games if score_day(game, sport) < today]
            path = PROJECT_DIR / 'data/live/snapshots.csv'
            snapshots = path.read_bytes() if sport == 'nhl' and path.is_file() else None
            snapshot_hash = hashlib.sha256(snapshots).hexdigest() if snapshots is not None else None
            inputs = model_policy(sport) + ':integer_ranges_v1:' + json.dumps(games, sort_keys=True)
            if sport == 'nhl':
                inputs += ':nhl_completed_seasons_v2:nhl_joint_validation_guard_v2:conditional_live_joint_v3:live_snapshots:' + str(snapshot_hash)
            if uses_team_strength(sport, competition):
                inputs += ':team_strength_v1'
            signature = hashlib.sha256(inputs.encode()).hexdigest()
            try:
                current = self.load(sport, competition)
            except (OSError, RuntimeError, ValueError) as exc:
                logging.getLogger(__name__).warning('Rebuilding unreadable score model %s/%s: %s', sport, competition, exc)
                current = None
            if current and current[1].get('input_sha256') == signature:
                return current[1]
            model, report, predictions, games = train(games, sport, snapshots, incumbent=current) if sport == 'nhl' else train(games, sport, snapshots, competition=competition)
            version = uuid.uuid4().hex
            output = self.directory(sport, competition) / 'releases' / version
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
            output.mkdir(parents=True, mode=0o700)
            joblib.dump(model, output / 'model.joblib')
            (output / 'model.joblib').chmod(0o600)
            inputs = gzip.compress(json.dumps(games, separators=(',', ':')).encode(), mtime=0)
            (output / 'history.json.gz').write_bytes(inputs)
            if snapshots is not None:
                (output / 'live-snapshots.csv.gz').write_bytes(gzip.compress(snapshots, mtime=0))
            report['live_snapshot_sha256'] = snapshot_hash
            report.update(version=version, competition=competition, input_sha256=signature,
                          artifact_sha256=hashlib.sha256((output / 'model.joblib').read_bytes()).hexdigest(),
                          history_sha256=hashlib.sha256(inputs).hexdigest(), created_at=datetime.now(timezone.utc).isoformat())
            atomic_json(report, output / 'report.json')
            (output / 'test-predictions.json.gz').write_bytes(gzip.compress(json.dumps(predictions).encode(), mtime=0))
            features = score_features(games, sport)[3]
            with self._locks[(sport, competition)]:
                atomic_json({'release': version, 'report_sha256': hashlib.sha256((output / 'report.json').read_bytes()).hexdigest()},
                            self.directory(sport, competition) / 'active.json')
                self._cache[(sport, competition)] = model, report, games, features
            return report

    def load(self, sport, competition):
        directory = self.directory(sport, competition)
        manifest = directory / 'active.json'
        if not manifest.is_file():
            return None
        pointer = json.loads(manifest.read_text())
        if not isinstance(pointer, dict):
            raise RuntimeError('Invalid score model manifest.')
        version = pointer.get('release')
        if not isinstance(version, str) or not re.fullmatch(r'[a-f0-9]{32}', version):
            raise RuntimeError('Invalid score model release.')
        digest = pointer.get('report_sha256')
        if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest):
            raise RuntimeError('Invalid score report checksum.')
        with self._locks[(sport, competition)]:
            release = directory / 'releases' / version
            raw = (release / 'report.json').read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise RuntimeError('Score report integrity check failed.')
            report = json.loads(raw)
            if not isinstance(report, dict):
                raise RuntimeError('Invalid score model report.')
            if (report.get('version') != version or report.get('sport') != sport
                    or report.get('competition') != competition):
                raise RuntimeError('Score model does not match this competition or feature policy.')
            if not isinstance(report.get('policy'), str):
                raise RuntimeError('Invalid score model feature policy.')
            if report['policy'] != model_policy(sport):
                return None
            for field in ('input_sha256', 'artifact_sha256', 'history_sha256'):
                value = report.get(field)
                if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{64}', value):
                    raise RuntimeError(f'Invalid score model checksum: {field}.')
            cached = self._cache.get((sport, competition))
            if cached and cached[1]['version'] == version:
                if cached[1] != report:
                    raise RuntimeError('Score release changed after loading.')
                return cached
            for filename, field in (('model.joblib', 'artifact_sha256'), ('history.json.gz', 'history_sha256')):
                if hashlib.sha256((release / filename).read_bytes()).hexdigest() != report[field]:
                    raise RuntimeError('Score model integrity check failed.')
            history = json.loads(gzip.decompress((release / 'history.json.gz').read_bytes()))
            cached = joblib.load(release / 'model.joblib'), report, history, score_features(history, sport)[3]
            self._cache[(sport, competition)] = cached
            return cached

    def predict(self, sport, competition, home, away, day, neutral=None, fixture=None):
        if sport == 'nhl':
            if not fixture or (str(fixture.get('home')),str(fixture.get('away'))) != (home,away):
                raise ValueError('NHL exact-score inference requires a verified fixture and fresh official telemetry.')
            return self.exact_engine().forecast(fixture)
        return self._predict_reference(sport,competition,home,away,day,neutral,fixture)

    def _predict_reference(self, sport, competition, home, away, day, neutral=None, fixture=None):
        """Legacy rate control for offline comparisons; never an NHL website fallback."""
        day = validate_day(day)
        fixture = fixture or {}
        feature_day = score_day(fixture, sport).isoformat() if fixture.get('start_time_utc') else day
        today = datetime.now(ZoneInfo('America/New_York') if sport == 'nhl' else timezone.utc).date().isoformat()
        if feature_day < today or home == away:
            raise ValueError('Choose distinct participants and today or a future date.')
        loaded = self.load(sport, competition)
        if loaded is None:
            raise RuntimeError('No score model meeting the 30-match minimum is available for this competition. '
                               'Training needs at least 100 supported matches; older ten-match models are not served.')
        model, report, history, features = loaded
        if report['data_cutoff'] >= feature_day:
            raise ValueError('The score model includes results too recent for this forecast date.')
        known = {str(game[side]): game[side + '_name'] for game in history for side in ('home', 'away')}
        if home not in known or away not in known:
            raise ValueError('Both participants need historical scores in this competition.')
        season = fixture.get('season', ((int(feature_day[:4]) if int(feature_day[5:7]) >= 7 else int(feature_day[:4]) - 1) * 10001 + 1)
                             if sport == 'nhl' else int(feature_day[:4]))
        values, samples = features({'home': home, 'away': away, 'start_time_utc': day + 'T12:00:00+00:00',
            'game_date': feature_day,
            'season': season, 'neutral': True if sport in ('tennis', 'table-tennis') else neutral,
            'venue_utc_offset': fixture.get('venue_utc_offset', np.nan)})
        if min(samples.values()) < MIN_SAMPLES:
            raise ValueError(f'Insufficient history: need at least {MIN_SAMPLES} prior matches per participant; '
                             f'home has {samples["home"]}, away has {samples["away"]}.')
        if isinstance(model, TeamStrengthModel):
            forecast = model.forecast(history, home, away, feature_day, neutral)
            expected, score = np.asarray(forecast['expected']), forecast['pick']
        else:
            with threadpool_limits(limits=1):
                expected = estimate(model, np.asarray([values]))[0]
            score = final_scores([expected], sport, history, fixture.get('best_of'))[0].tolist()
        prior = baseline(np.asarray([values]))[0]
        return {'home': home, 'away': away, 'home_name': known[home], 'away_name': known[away],
                'date': day, 'feature_date': feature_day, 'expected': expected.tolist(), 'rounded': np.floor(expected + .5).astype(int).tolist(),
                'score': score, 'kind': 'pregame',
                'best_of': fixture.get('best_of'),
                'unit': UNITS[sport], 'samples': samples, 'window': WINDOW, 'model_version': report['version'],
                'model_policy': report['policy'], 'model_name': report['name'],
                'data_cutoff': report['data_cutoff'], 'tolerance': TOLERANCE[sport],
                'minimum_samples': MIN_SAMPLES, 'limited_history': False,
                'prior_rate': prior.tolist(),
                'baseline_score': final_scores([prior], sport, history, fixture.get('best_of'))[0].tolist(),
                'baseline_policy': 'prior_attack_defence_legal_v1',
                'unavailable_features': report.get('unavailable_features', []),
                'history_stats_samples': {'home': int(values[10 + 26]), 'away': int(values[10 + 27 + 26])}}

    @contextmanager
    def ledger(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.root.chmod(0o700)
        connection = sqlite3.connect(self.root / 'predictions.sqlite3', timeout=15)
        try:
            (self.root / 'predictions.sqlite3').chmod(0o600)
            connection.row_factory = sqlite3.Row
            if connection.execute('PRAGMA user_version').fetchone()[0] < 2:
                with self._schema_lock:
                    if connection.execute('PRAGMA user_version').fetchone()[0] < 2:
                        connection.execute('PRAGMA journal_mode = WAL')
                        with connection:
                            connection.execute('BEGIN IMMEDIATE')
                            connection.execute('''CREATE TABLE IF NOT EXISTS score_picks (
                                sport TEXT, competition TEXT, game_id TEXT, captured_at TEXT, start_time TEXT,
                                payload TEXT NOT NULL, actual TEXT, PRIMARY KEY(sport,competition,game_id))''')
                            connection.execute('''CREATE TABLE IF NOT EXISTS score_live (
                                sport TEXT, competition TEXT, game_id TEXT, captured_at TEXT, start_time TEXT,
                                payload TEXT NOT NULL, actual TEXT, PRIMARY KEY(sport,competition,game_id))''')
                            connection.execute('''CREATE TABLE IF NOT EXISTS score_pick_revisions (
                                sport TEXT, competition TEXT, game_id TEXT, captured_at TEXT, start_time TEXT,
                                payload TEXT NOT NULL, actual TEXT, superseded_at TEXT NOT NULL)''')
                            connection.execute('''CREATE TABLE IF NOT EXISTS score_horizons (
                                sport TEXT, competition TEXT, game_id TEXT, horizon TEXT,
                                captured_at TEXT NOT NULL, start_time TEXT NOT NULL,
                                protocol_sha256 TEXT NOT NULL, payload TEXT NOT NULL, actual TEXT,
                                PRIMARY KEY(sport,competition,game_id,horizon))''')
                            connection.execute('PRAGMA user_version = 2')
            with connection:
                yield connection
        finally:
            connection.close()

    def record(self, sport, competition, games):
        with self.ledger() as connection:
            if sport == 'nhl':
                from nhl_probability_trial import resolve
                resolve(connection, games)
            existing = {row['game_id']: row for row in connection.execute(
                'SELECT * FROM score_picks WHERE sport=? AND competition=?', (sport, competition))}
            observed = {row['game_id']: row for row in connection.execute(
                'SELECT * FROM score_live WHERE sport=? AND competition=?', (sport, competition))}
        for game in games:
            old = existing.get(str(game['game_id']))
            invalid = (not game.get('model_eligible', True) or game.get('result_type') in ('retired', 'no_play', 'unverified')
                       or game['state'] in ('CANCELLED', 'DELAYED'))
            live = observed.get(str(game['game_id']))
            def timing_changed(row, payload, is_live=False):
                recorded_start = datetime.fromisoformat(row['start_time'].replace('Z', '+00:00'))
                captured = datetime.fromisoformat(row['captured_at'])
                if game.get('history_only') and sport == 'nhl':
                    from zoneinfo import ZoneInfo
                    # Statistics dates identify the league day; noon is never a fixture start.
                    day_changed = recorded_start.astimezone(ZoneInfo('America/New_York')).date().isoformat() != game['game_date']
                    return day_changed or (captured < recorded_start if is_live else captured >= recorded_start)
                incoming = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
                return incoming.date().isoformat() != payload['date'] or (captured < incoming if is_live else captured >= incoming)
            if live:
                payload = json.loads(live['payload'])
                changed = ((game['home'], game['away']) != (payload['home'], payload['away'])
                           or timing_changed(live, payload, True))
                actual = ({'excluded': 'Interrupted or changed fixture.'} if invalid or changed else
                          [game['home_score'], game['away_score']] if game['state'] == 'OFF' else None)
                if actual is not None:
                    with self.ledger() as connection:
                        connection.execute('UPDATE score_live SET actual=? WHERE sport=? AND competition=? AND game_id=?',
                                           (json.dumps(actual), sport, competition, str(game['game_id'])))
            if old and invalid:
                with self.ledger() as connection:
                    connection.execute('UPDATE score_picks SET actual=? WHERE sport=? AND competition=? AND game_id=?',
                        (json.dumps({'excluded': game.get('exclusion_reason', 'Interrupted or unplayed fixture.')}),
                         sport, competition, str(game['game_id'])))
            if invalid:
                continue
            if old:
                pick = json.loads(old['payload'])
                changed = (game['home'], game['away']) != (pick['home'], pick['away'])
                start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
                if changed or timing_changed(old, pick):
                    with self.ledger() as connection:
                        connection.execute('UPDATE score_picks SET actual=? WHERE sport=? AND competition=? AND game_id=?',
                            (json.dumps({'excluded': 'Fixture participants, date or pregame timing changed.'}),
                             sport, competition, str(game['game_id'])))
                    continue
                if (old['actual'] is None and game['state'] in ('FUT', 'PRE') and not game.get('history_only')
                        and min(start, datetime.fromisoformat(old['start_time'].replace('Z', '+00:00'))) > datetime.now(timezone.utc)
                        and min(pick.get('samples', {}).values(), default=0) < MIN_SAMPLES):
                    replacement = self.predict(sport, competition, str(game['home']), str(game['away']),
                        game['start_time_utc'][:10], game.get('neutral'), fixture=game)
                    with self.ledger() as connection:
                        connection.execute('BEGIN IMMEDIATE')
                        now = datetime.now(timezone.utc)
                        if min(start, datetime.fromisoformat(old['start_time'].replace('Z', '+00:00'))) <= now:
                            continue
                        args = (sport, competition, str(game['game_id']), old['payload'])
                        connection.execute('INSERT INTO score_pick_revisions SELECT *,? FROM score_picks '
                            'WHERE sport=? AND competition=? AND game_id=? AND payload=? AND actual IS NULL', (now.isoformat(), *args))
                        connection.execute('UPDATE score_picks SET captured_at=?,start_time=?,payload=?,actual=NULL '
                            'WHERE sport=? AND competition=? AND game_id=? AND payload=? AND actual IS NULL',
                            (now.isoformat(), start.isoformat(), json.dumps(replacement), *args))
                        if min(start, datetime.fromisoformat(old['start_time'].replace('Z', '+00:00'))) <= datetime.now(timezone.utc):
                            connection.rollback()
                    continue
                if game['state'] == 'OFF':
                    actual = json.dumps([game['home_score'], game['away_score']])
                    with self.ledger() as connection:
                        connection.execute('UPDATE score_picks SET actual=? WHERE sport=? AND competition=? AND game_id=?',
                                           (actual, sport, competition, str(game['game_id'])))
                continue
            if game['state'] not in ('FUT', 'PRE') or game.get('time_confirmed') is False:
                continue
            start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
            if start <= datetime.now(timezone.utc):
                continue
            prediction = self.predict(sport, competition, str(game['home']), str(game['away']),
                                      game['start_time_utc'][:10], game.get('neutral'), fixture=game)
            with self.ledger() as connection:
                connection.execute('BEGIN IMMEDIATE')
                now = datetime.now(timezone.utc)
                if start <= now:
                    continue
                connection.execute('INSERT OR IGNORE INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                                   (sport, competition, str(game['game_id']), now.isoformat(), start.isoformat(), json.dumps(prediction)))
                if start <= datetime.now(timezone.utc):
                    connection.rollback()

    def record_goal_count(self, game, prediction):
        start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
        if start.tzinfo is None:
            raise ValueError('Goal-count tracking requires a timezone-aware start.')
        if (game['state'] not in ('FUT', 'PRE') or game.get('time_confirmed') is False
                or not game.get('model_eligible', True) or start <= datetime.now(timezone.utc)):
            return None
        score = prediction['goal_count_estimate']
        if (len(score) != 2 or any(type(value) is not int or value < 0 for value in score) or score[0] == score[1]):
            raise ValueError('Goal-count tracking requires legal whole-number final goals.')
        key = ('nhl', 'nhl', str(game['game_id']), 'goal_count_first')
        with self.ledger() as connection:
            row = connection.execute('SELECT payload,captured_at,actual FROM score_horizons WHERE sport=? AND competition=? AND game_id=? AND horizon=?', key).fetchone()
            if row is None:
                digest = hashlib.sha256(Path(__file__).with_name('nhl_goal_decisions.py').read_bytes()).hexdigest()
                payload = {**prediction, 'score': score, 'most_likely_score': prediction['score'],
                           'feature_date': prediction.get('feature_date') or score_day(game, 'nhl').isoformat(),
                           'decision_policy': 'minimum_absolute_error_v1', 'decision_code_sha256': digest}
                # The old point probability describes the mode, not this goal-count score.
                payload.pop('score_distribution', None)
                connection.execute('BEGIN IMMEDIATE')
                observed = datetime.now(timezone.utc)
                if observed >= start:
                    return None
                connection.execute('INSERT OR IGNORE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,NULL)',
                    (*key, observed.isoformat(), start.isoformat(), digest, json.dumps(payload, allow_nan=False)))
                if datetime.now(timezone.utc) >= start:
                    connection.rollback()
                    return None
                row = connection.execute('SELECT payload,captured_at,actual FROM score_horizons WHERE sport=? AND competition=? AND game_id=? AND horizon=?', key).fetchone()
        if row['actual'] is not None:
            raise ValueError('The whole-goal tracking record is already settled or excluded.')
        return {'score': json.loads(row['payload'])['score'], 'captured_at': row['captured_at']}

    def performance(self, sport, competition, day=None):
        from zoneinfo import ZoneInfo
        if day is not None:
            day = validate_day(day)
        zone = ZoneInfo('America/New_York') if sport == 'nhl' else timezone.utc
        def game_day(row):
            return datetime.fromisoformat(row['start_time'].replace('Z', '+00:00')).astimezone(zone).date().isoformat()
        def record(row, kind):
            payload = json.loads(row['payload'])
            score = payload.get('score') or np.floor(np.asarray(payload['expected']) + .5).astype(int).tolist()
            actual = json.loads(row['actual']) if row['actual'] else None
            result = ('pending' if actual is None else 'excluded' if isinstance(actual, dict)
                      else 'correct' if score == actual else 'missed')
            return {**payload, 'score': score, 'actual': actual, 'result': result, 'kind': kind,
                    'game_id': row['game_id'], 'game_day': game_day(row),
                    'start_time_utc': row['start_time'], 'captured_at': row['captured_at']}
        def summary(rows):
            results = [row['result'] for row in rows]
            counts = {key: results.count(key) for key in ('correct', 'missed', 'pending', 'excluded')}
            scored = counts['correct'] + counts['missed']
            return {**counts, 'recorded': len(rows), 'accuracy': counts['correct'] / scored if scored else None}
        loaded = self.load(sport, competition)
        with self.ledger() as connection:
            records = connection.execute('SELECT * FROM score_picks WHERE sport=? AND competition=? ORDER BY start_time DESC',
                                         (sport, competition)).fetchall()
            live = connection.execute('SELECT * FROM score_live WHERE sport=? AND competition=? ORDER BY start_time DESC',
                                      (sport, competition)).fetchall()
            count_records = connection.execute('SELECT * FROM score_horizons WHERE sport=? AND competition=? AND horizon=? ORDER BY start_time DESC',
                (sport, competition, 'goal_count_first')).fetchall() if sport == 'nhl' else []
            exact_records = connection.execute('SELECT * FROM score_horizons WHERE sport=? AND competition=? AND horizon=? ORDER BY start_time DESC',
                (sport, competition, 'strict_exact_first_v1')).fetchall() if sport == 'nhl' else []
        pregame_rows = [record(row, 'pregame') for row in records]
        live_rows = [record(row, 'live') for row in live]
        count_rows = [record(row, 'goal-count') for row in count_records if game_day(row) >= NHL_GOAL_PERFORMANCE_START]
        exact_rows = [record(row,'strict-exact') for row in exact_records]
        exact_overall=summary(exact_rows)
        if day is not None: exact_rows=[row for row in exact_rows if row['game_day']==day]
        overall_summary, live_overall_summary, count_overall = summary(pregame_rows), summary(live_rows), summary(count_rows)
        # Separate total-score measures over all graded original pregame picks (excluded/pending never count).
        overall_totals = total_measures(sport, competition, [(row.get('expected', row['score']), row['actual']) for row in pregame_rows
                                                             if row['result'] in ('correct', 'missed')])
        days = [{'date': date, **summary([row for row in pregame_rows if row['game_day'] == date])}
                for date in sorted({row['game_day'] for row in pregame_rows}, reverse=True)]
        live_days = [{'date': date, **summary([row for row in live_rows if row['game_day'] == date])}
                     for date in sorted({row['game_day'] for row in live_rows}, reverse=True)]
        count_days = [{'date': date, **summary([row for row in count_rows if row['game_day'] == date])}
                      for date in sorted({row['game_day'] for row in count_rows}, reverse=True)]
        if day is not None:
            records = [row for row in records if game_day(row) == day]
            live = [row for row in live if game_day(row) == day]
            pregame_rows = [row for row in pregame_rows if row['game_day'] == day]
            live_rows = [row for row in live_rows if row['game_day'] == day]
            count_rows = [row for row in count_rows if row['game_day'] == day]
        settled = [row for row in records if row['actual'] is not None and isinstance(json.loads(row['actual']), list)]
        excluded = sum(row['actual'] is not None and isinstance(json.loads(row['actual']), dict) for row in records)
        actual = [json.loads(row['actual']) for row in settled]
        predicted = [json.loads(row['payload']).get('score') or
                     np.floor(np.asarray(json.loads(row['payload'])['expected']) + .5).astype(int).tolist()
                     for row in settled]
        live_settled = [row for row in live if row['actual'] is not None and isinstance(json.loads(row['actual']), list)]
        live_metrics = metrics([json.loads(row['actual']) for row in live_settled],
                               [json.loads(row['payload'])['score'] for row in live_settled], 0) if live_settled else None
        def cohorts(rows):
            versions = defaultdict(list)
            for row in rows:
                versions[(row.get('model_version', 'unknown'), row.get('pregame_model_version'),
                          row.get('live_model_version'))].append(row)
            return [{'model_version': key[0], 'pregame_model_version': key[1], 'live_model_version': key[2],
                     **summary(group)} for key, group in versions.items()]
        from nhl_five_hour import progress as five_hour_progress
        return {'report': loaded[1] if loaded else None, 'date': day, 'days': days, 'live_days': live_days,
                'five_hour_trial': five_hour_progress(self) if sport == 'nhl' else None,
                'strict_exact': {'summary':summary(exact_rows),'overall_summary':exact_overall,'recent':exact_rows,
                    'status':self.exact_engine().status,'note':'New exact-score policy; older goal-count records remain archived below. No unqualified model is served.'} if sport=='nhl' else None,
                'overall_summary': overall_summary, 'live_overall_summary': live_overall_summary,
                'goal_count': {'tracking_start': NHL_GOAL_PERFORMANCE_START, 'summary': summary(count_rows), 'overall_summary': count_overall,
                    'recent': count_rows if day is not None else count_rows[:100], 'days': count_days, 'models': cohorts(count_rows)},
                'probability_validation': self.probability_status if sport == 'nhl' else None,
                'starter_validation': self.starter_status if sport == 'nhl' else None,
                'models': cohorts(pregame_rows), 'live_models': cohorts(live_rows),
                'evidence_note': 'Daily totals can include multiple model releases; the model breakdown keeps their results separate. '
                    'Older live records without separate release fields retain their original attribution; it has not been reconstructed. '
                    'Small settled samples do not establish future accuracy.',
                'summary': summary(pregame_rows), 'live_summary': summary(live_rows), 'prospective': {
                    'recorded': len(records), 'settled': len(settled), 'pending': len(records) - len(settled) - excluded, 'excluded': excluded,
                    'metrics': metrics(actual, predicted, TOLERANCE[sport]) if settled else None},
                'live': {'recorded': len(live), 'settled': len(live_settled), 'metrics': live_metrics,
                         'note': 'First genuinely observed live score forecast per game. Game stages differ; final scores are never counted as forecasts.'},
                'totals': overall_totals,
                'recent': pregame_rows if day is not None else pregame_rows[:100],
                'live_recent': live_rows if day is not None else live_rows[:100]}

    def status(self, sport, competition):
        loaded = self.load(sport, competition)
        history = loaded[2] if loaded else []
        people = {str(game[side]): game[side + '_name'] for game in history for side in ('home', 'away')}
        return {'report': loaded[1] if loaded else None, 'unit': UNITS[sport],
                **({'forecast_policy':'nhl_strict_exact_v1','reference_report_only':True,
                    **self.exact_engine().qualification_status()} if sport=='nhl' else {}),
                'window': WINDOW, 'minimum_samples': MIN_SAMPLES,
                'participants': [{'id': identity, 'name': name} for identity, name in sorted(people.items(), key=lambda item: item[1])],
                'live_schedule_connected': sport != 'table-tennis'}

    def board(self, sport, competition, day):
        validate_day(day)
        if sport == 'nhl':
            return self._exact_board(day)
        if sport == 'table-tennis':
            return {'games': [], 'note': 'WTT archives are connected; verified live/upcoming fixtures are unavailable.', 'refresh_seconds': 15}
        if sport == 'nhl':
            games, stale = self.nhl_predictor().fixtures_with_freshness(day)
        else:
            games, stale = self.hub.board(sport, competition, day)
        if sport == 'nhl':
            games = [game for game in games if game['game_type'] == 'Regular season']
        errors = []
        for game in games:
            try:
                if not stale:
                    self.record(sport, competition, [game])
                    if sport == 'nhl':
                        from nhl_probability_trial import capture
                        capture(self, game)
                        try:
                            from nhl_starter_model import capture_shadow
                            capture_shadow(self, game)
                        except (OSError, RuntimeError, ValueError) as exc:
                            self.starter_status = {'state': 'waiting', 'message': str(exc)[:200]}
                            logging.getLogger(__name__).warning('Starter shadow forecast will retry: %s', exc)
            except (RuntimeError, ValueError) as exc:
                errors.append(str(exc))
        with self.ledger() as connection:
            picks = {row['game_id']: dict(row) for row in connection.execute(
                'SELECT game_id,payload,captured_at,actual FROM score_picks WHERE sport=? AND competition=?', (sport, competition))}
        board = []
        for game in games:
            saved = picks.get(str(game['game_id']))
            prediction, error = json.loads(saved['payload']) if saved else None, None
            current_estimate, current_estimate_error = None, None
            state = game['state']
            if prediction:
                start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
                if ((game['home'], game['away']) != (prediction['home'], prediction['away'])
                        or prediction['date'] != start.date().isoformat()):
                    prediction = None
            try:
                if stale:
                    prediction = None
                    raise ValueError('Feed delayed; waiting for fresh match data.')
                if not game.get('model_eligible', True):
                    prediction = None
                    raise ValueError(game.get('exclusion_reason', 'This fixture is outside the score model.'))
                if sport == 'tennis' and state in ('FUT', 'PRE', 'LIVE', 'CRIT'):
                    if type(game.get('best_of')) is not int or game['best_of'] not in (3, 5):
                        raise ValueError('Waiting for a verified best-of match format.')
                    if prediction and prediction.get('best_of') != game['best_of']:
                        raise ValueError('The saved forecast did not verify this match format.')
                actual = json.loads(saved['actual']) if saved and saved['actual'] else None
                if state in ('FUT', 'PRE') and isinstance(actual, dict):
                    raise ValueError('Saved forecast excluded: ' + actual.get('excluded', 'Fixture changed.'))
                if prediction and state in ('FUT', 'PRE'):
                    if datetime.fromisoformat(saved['captured_at'].replace('Z', '+00:00')) >= datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00')):
                        raise ValueError('Saved forecast was not captured before the verified match start.')
                if state in ('LIVE', 'CRIT'):
                    if datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00')) > datetime.now(timezone.utc):
                        raise ValueError('Waiting for a confirmed match start.')
                    loaded = self.load(sport, competition)
                    if not loaded:
                        raise RuntimeError('No loadable score model is available for this live forecast.')
                    if isinstance(actual, dict):
                        prediction = None
                    if prediction is None or min(prediction.get('samples', {}).values(), default=0) < MIN_SAMPLES:
                        if loaded[1]['data_cutoff'] >= score_day(game, sport).isoformat():
                            raise ValueError('No model from before this match is available.')
                        prediction = self.predict(sport, competition, str(game['home']), str(game['away']),
                            datetime.now(timezone.utc).date().isoformat(), game.get('neutral'), fixture=game)
                    learned = loaded[0].get('live') if isinstance(loaded[0], dict) else None
                    prediction = live_score(game, sport, competition, prediction, loaded[2], learned, loaded[1]['version'])
                    prediction['date'] = game['start_time_utc'][:10]
                    with self.ledger() as connection:
                        connection.execute('INSERT OR IGNORE INTO score_live VALUES (?,?,?,?,?,?,NULL)',
                            (sport, competition, str(game['game_id']), datetime.now(timezone.utc).isoformat(),
                             game['start_time_utc'], json.dumps(prediction)))
                elif state not in ('FUT', 'PRE'):
                    prediction = None
                if prediction and min(prediction.get('samples', {}).values(), default=0) < MIN_SAMPLES:
                    raise ValueError('The saved legacy forecast has fewer than 30 matches per participant; waiting for a supported new forecast.')
                if prediction:
                    integer_score = prediction.get('score') or np.floor(np.asarray(prediction['expected']) + .5).astype(int).tolist()
                    if sport == 'nhl':
                        if prediction.get('kind') != 'live':
                            import auth
                            try:
                                prediction['pregame_evidence'] = auth.pregame_evidence(game)
                            except ValueError as exc:
                                prediction['pregame_evidence'] = {'status': 'unavailable', 'used_by_model': False}
                                logging.getLogger(__name__).warning('Roster evidence withheld: %s', exc)
                        live = prediction.get('kind') == 'live'
                        rates = prediction.get('remaining_expected' if live else 'expected')
                        if rates is not None:
                            try:
                                prediction['score_distribution'] = score_distribution(rates, integer_score,
                                    prediction['current_score'] if live else (0, 0),
                                    sudden_death=live and prediction.get('score_phase') == 'overtime')
                            except ValueError:
                                prediction['score_distribution'] = None
                        if prediction.get('expected') is not None:
                            prediction['estimated_goals'] = ((np.asarray(prediction['current_score']) + np.asarray(rates)).tolist()
                                if live else prediction['expected'])
                        if (state in ('FUT', 'PRE') and game.get('time_confirmed') is not False
                                and start > datetime.now(timezone.utc)):
                            try:
                                fresh = self.predict(sport, competition, str(game['home']), str(game['away']),
                                    game['start_time_utc'][:10], game.get('neutral'), fixture=game)
                                from nhl_goal_decisions import goal_decisions
                                fresh['goal_count_estimate'] = goal_decisions(fresh['expected'])['minimum_absolute_error']
                                fresh['score_distribution'] = score_distribution(fresh['expected'], fresh['score'])
                                fresh['estimated_goals'] = fresh.pop('expected')
                                fresh['computed_at'] = datetime.now(timezone.utc).isoformat()
                                fresh['pregame_evidence'] = prediction.get('pregame_evidence')
                                fresh = {key:value for key,value in fresh.items()
                                         if key not in ('interval_low', 'interval_high', 'rounded', 'tolerance')}
                                if datetime.fromisoformat(fresh['computed_at']) < start:
                                    fresh['tracking_pick'] = self.record_goal_count(game, fresh)
                                    if fresh['tracking_pick'] is not None and datetime.now(timezone.utc) < start:
                                        current_estimate = fresh
                            except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                                current_estimate_error = str(exc)
                    prediction = {key: value for key, value in prediction.items()
                                  if key not in ('expected', 'interval_low', 'interval_high', 'rounded', 'tolerance')}
                    prediction['score'] = integer_score
                    prediction.setdefault('kind', 'pregame')
                    if prediction['kind'] == 'pregame':
                        prediction['captured_at'] = saved['captured_at']
            except (RuntimeError, ValueError) as exc:
                prediction, error = None, str(exc)
            board.append({**game, 'score_prediction': prediction, 'score_error': error,
                          'current_estimate': current_estimate, 'current_estimate_error': current_estimate_error})
        board.sort(key=lambda game: (0 if game['state'] in ('LIVE', 'CRIT') else 2 if game['state'] == 'OFF' else 1,
                                     game['start_time_utc']))
        return {'games': board, 'note': '; '.join(dict.fromkeys(errors)), 'feed_stale': stale,
                'polled_at': datetime.now(timezone.utc).isoformat(), 'refresh_seconds': 15}

    def exact_engine(self):
        if not hasattr(self,'_exact'):
            from nhl_exact import ExactEngine
            with self._schema_lock:
                if not hasattr(self,'_exact'): self._exact=ExactEngine(self)
        return self._exact

    def _exact_board(self,day):
        games,stale=self.nhl_predictor().fixtures_with_freshness(day)
        games=[g for g in games if g['game_type']=='Regular season']; board=[]
        # Settlement stays available even when telemetry or the new model blocks inference.
        if not stale:
            self.record('nhl','nhl',[g for g in games if g['state'] not in ('FUT','PRE')])
        from nhl_five_hour import observe, progress as five_hour_progress
        observe(self, games, stale)
        trial = five_hour_progress(self)
        trial_records = {str(row['game_id']): row for row in trial.get('records', [])}
        with self.ledger() as connection:
            records = connection.execute('SELECT game_id,captured_at,start_time,payload,actual FROM score_horizons WHERE sport=? AND competition=? AND horizon=?',
                                         ('nhl', 'nhl', 'goal_count_first')).fetchall()
        archived = {}
        for row in records:
            payload = json.loads(row['payload'])
            score = payload.get('score')
            if (isinstance(score, list) and len(score) == 2 and all(type(value) is int and value >= 0 for value in score)
                    and datetime.fromisoformat(row['captured_at'].replace('Z', '+00:00')) < datetime.fromisoformat(row['start_time'].replace('Z', '+00:00'))
                    and not isinstance(json.loads(row['actual']) if row['actual'] else None, dict)):
                archived[row['game_id']] = {**payload, 'captured_at': row['captured_at'], 'archived': True}
        for game in games:
            prediction,error=None,None
            try:
                if stale: raise ValueError('Feed delayed; waiting for fresh match data.')
                if game['state'] in ('LIVE','CRIT'):
                    raise ValueError('Live score inference is withheld until a separate state-aware model is validated.')
                if game['state'] in ('FUT','PRE'):
                    if datetime.fromisoformat(game['start_time_utc'].replace('Z','+00:00'))<=datetime.now(timezone.utc):
                        raise ValueError('The verified start has passed; no pregame forecast is reconstructed.')
                    prediction=self.predict('nhl','nhl',str(game['home']),str(game['away']),day,fixture=game)
                    start=datetime.fromisoformat(game['start_time_utc'].replace('Z','+00:00'))
                    with self.ledger() as c:
                        c.execute('BEGIN IMMEDIATE'); now=datetime.now(timezone.utc)
                        if now>=start: raise ValueError('Inference completed after the verified start.')
                        gate=self.exact_engine().telemetry.preflight(game)
                        if not gate['passed'] or gate['sources']!=prediction['telemetry_sources']:
                            raise ValueError('Telemetry expired or changed while waiting for the forecast write lock.')
                        c.execute('INSERT OR IGNORE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,NULL)',
                            ('nhl','nhl',str(game['game_id']),'strict_exact_first_v1',now.isoformat(),start.isoformat(),
                             prediction['model_version'],json.dumps(prediction,allow_nan=False)))
                        first=c.execute('SELECT * FROM score_horizons WHERE sport=? AND competition=? AND game_id=? AND horizon=?',
                            ('nhl','nhl',str(game['game_id']),'strict_exact_first_v1')).fetchone()
                        if (first['actual'] is not None or datetime.fromisoformat(first['start_time'])!=start):
                            raise ValueError('The original exact-score tracking record is settled, excluded or rescheduled.')
                        prediction['tracking_pick']={'score':json.loads(first['payload'])['score'],'captured_at':first['captured_at']}
                        if datetime.now(timezone.utc)>=start:
                            c.rollback(); raise ValueError('Forecast commit crossed the verified start.')
            except (ValueError,RuntimeError,OSError,sqlite3.Error) as exc:
                prediction=None; error=str(exc)
            board.append({**game,'score_prediction':prediction,'score_error':error,
                          'five_hour_prediction':trial_records.get(str(game['game_id'])),
                          'archived_goal_prediction':archived.get(str(game['game_id'])),
                          'current_estimate':None,'current_estimate_error':None})
        qualification=self.exact_engine().qualification_status()
        try:
            reference = self.load('nhl', 'nhl')
        except (OSError, RuntimeError, ValueError):
            reference = None
        report = reference[1] if reference else {}
        training_check = ({'source': report['training_source'], 'games': report['history_games'],
            'test_games': report['test_games'], 'exact_accuracy': report['test']['exact_match_accuracy'],
            'data_cutoff': report['data_cutoff'], 'reference_only': True}
            if report.get('training_source') == 'official_nhl_api_json' else None)
        return {'games':board,'feed_stale':stale,'refresh_seconds':15,**qualification,
                'five_hour_trial': trial,
                'training_check': training_check,
                'note':('No qualified player-aware exact-score model is active; strict forecasts are withheld. ' if not qualification['qualified_model_active'] else '')+
                    'Exact-score forecasts require fresh confirmed starters and scratches and verified player features. Earlier saved goal estimates are labelled archived on their game cards; they are not new strict-model forecasts.'}

    def training_cycle(self, stop):
        while not stop.is_set():
            for sport, config in SPORTS.items():
                for competition, _ in config['competitions']:
                    if stop.is_set():
                        return
                    key = sport, competition
                    if datetime.now(timezone.utc).timestamp() - self._checked.get(key, 0) <= 3600:
                        continue
                    try:
                        history = self.history(sport, competition)
                        self.record(sport, competition, history)
                        self.fit(sport, competition, history)
                        self._training_errors.pop(key, None)
                        if sport == 'nhl':
                            self._training_error = None
                            if self.nhl_predictor is not None:
                                from nhl_exact import collect_history
                                today=datetime.now(ZoneInfo('America/New_York')).date()
                                fixtures=[g for d in (today,today+timedelta(days=1)) for g in self.nhl_predictor().fixtures(d)
                                          if g['game_type']=='Regular season' and g['state'] in ('FUT','PRE')]
                                collect_history(self,fixtures,self.exact_engine().root)
                        self._checked[key] = datetime.now(timezone.utc).timestamp()
                    except Exception as exc:
                        self._training_errors[key] = str(exc)
                        if sport == 'nhl':
                            self._training_error = str(exc)
                        logging.getLogger(__name__).warning('Score training %s/%s retry: %s', sport, competition, exc)
                    finally:
                        self._training_checked = time.monotonic()
            self._training_checked = time.monotonic()
            stop.wait(60)

    def cycle(self, stop, other_sports=False):
        while not stop.is_set():
            for sport, config in SPORTS.items():
                if (sport != 'nhl') != other_sports:
                    continue
                for competition, _ in config['competitions']:
                    if stop.is_set():
                        return
                    error = None
                    try:
                        if sport != 'table-tennis':
                            if sport == 'nhl' and self.nhl_predictor is not None:
                                from nhl_five_hour import poll as poll_five_hour
                                try: poll_five_hour(self)
                                except Exception as exc:
                                    error=str(exc)
                                    logging.getLogger(__name__).warning('Five-hour trial will retry: %s',exc)
                                try: self.exact_engine().cycle()
                                except Exception as exc:
                                    error=str(exc)
                                    logging.getLogger(__name__).warning('Exact telemetry recovery will retry: %s',exc)
                            today = datetime.now(timezone.utc).date()
                            # NHL fixtures follow the league's game-day clock.
                            if sport == 'nhl':
                                from zoneinfo import ZoneInfo
                                today = datetime.now(ZoneInfo('America/New_York')).date()
                            delayed = False
                            for day in (today, today + timedelta(days=1)):
                                try:
                                    board = self.board(sport, competition, day.isoformat())
                                    delayed |= bool(board.get('feed_stale'))
                                except Exception as exc:
                                    error = str(exc)
                            if delayed:
                                raise RuntimeError('Score feed is delayed.')
                            if sport == 'nhl' and time.monotonic() - self._probability_checked >= 60:
                                from nhl_probability_trial import progress
                                self.probability_status = progress(self)
                                self.probability_status.update(state='suspended_by_strict_exact_policy',
                                    note='Original protocol and records are preserved. New inference uses a separate gated exact-score policy; this older cohort is not repurposed.')
                                atomic_json(self.probability_status,self.root/'probability-progress.json')
                                from nhl_starter_model import progress as starter_progress
                                self.starter_status = starter_progress(self)
                                self.starter_status.update(state='suspended_by_strict_exact_policy',
                                    note='The failed historical starter candidate remains inactive; its original records and protocol are preserved.')
                                atomic_json(self.starter_status,self.root/'starter-progress.json')
                                self._probability_checked = time.monotonic()
                    except Exception as exc:
                        error = str(exc)
                    finally:
                        self._capture_status[(sport, competition)] = {'checked': time.monotonic(), 'error': error}
                        if sport == 'nhl':
                            self._cycle_error = error
                        if error:
                            logging.getLogger(__name__).warning('Score capture %s/%s retry: %s', sport, competition, error)
                        if sport == 'nhl':
                            self._cycle_checked = time.monotonic()
            stop.wait(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sport', choices=SPORTS, default='nhl')
    parser.add_argument('--competition')
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()
    service, reports = GoalPrediction(), []
    targets = [(sport, code) for sport, config in SPORTS.items() for code, _ in config['competitions']] if args.all else [
        (args.sport, selection(args.sport, args.competition)[1])]
    for sport, competition in targets:
        try:
            report = service.fit(sport, competition)
            reports.append(report)
            score = report['test']
            print(f'{sport}/{competition}: {score["games"]} test games; exact per-side {score["exact_team_accuracy"]:.2%}; '
                  f'within ±{score["tolerance"]} {report["unit"]} {score["within_tolerance_accuracy"]:.2%}; MAE {score["mae"]:.3f}', flush=True)
        except (RuntimeError, ValueError, OSError) as exc:
            reports.append({'sport': sport, 'competition': competition, 'error': str(exc)})
            print(f'{sport}/{competition}: {exc}', flush=True)
    atomic_json(reports, ROOT / 'evaluation.json')
    if any('error' in report for report in reports):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
