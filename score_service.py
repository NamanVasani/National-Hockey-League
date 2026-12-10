"""Score-model extensions that live OUTSIDE the fingerprinted NHL sources.

`goal_prediction.py` and `goal_performance.py` are fingerprinted by the permanent NHL fixed pair
(`nhl_fixed_pair.SOURCES` / `data/goals/fixed-pair.json`). Editing them withholds every NHL fixed-pair
forecast, so later non-NHL features are added here instead:

* the owner-approved team-strength score model for the Champions League (2026-12 study), and
* graded-only total-score measures on the score performance page.

NHL behaviour is untouched: for every sport/competition outside `TEAM_STRENGTH_COMPETITIONS` the pinned
`goal_prediction.train` / `GoalPrediction` code runs unchanged.
"""
from datetime import datetime, timezone
import gzip
import hashlib
import json
import logging
import uuid

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

import goal_prediction as pinned
from goal_features import MIN_SAMPLES, WINDOW, final_scores, score_day, score_features
from goal_performance import intervals, metrics
from goal_prediction import GoalPrediction, TOLERANCE, UNITS, baseline, eligible
from score_totals import total_measures
from sports import validate_day
from team_strength import TeamStrengthModel, sequence_predictions, tune as tune_team_strength, uses_team_strength
from update_data import PROJECT_DIR, atomic_json


def _strength_masks(games, sport):
    """The same chronological split as pinned `train` (non-NHL, non-set sports)."""
    values, actual, games, _ = score_features(games, sport)
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    dates = np.array([score_day(game, sport).isoformat() for game in games])
    days = sorted(set(dates[supported]))
    validation_day, test_day = days[int(len(days) * .6)], days[int(len(days) * .8)]
    validation = (dates >= validation_day) & (dates < test_day) & supported
    test = (dates >= test_day) & supported
    return games, actual, validation, test


def train(games, sport, live_snapshots=None, incumbent=None, competition=None):
    """Pinned `goal_prediction.train`, plus the team-strength override for allow-listed competitions."""
    if sport == 'nhl':
        return pinned.train(games, sport, live_snapshots, incumbent=incumbent)
    model, report, rows, ordered = pinned.train(games, sport, live_snapshots)
    if not uses_team_strength(sport, competition):
        return model, report, rows, ordered
    # Owner-approved override (docs/GOALS_AND_WINNERS_2026-12.md): the team-strength model is served here
    # regardless of exact-score rank; its parameters are tuned on validation only.
    games, actual, validation, test = _strength_masks(eligible(games), sport)
    with threadpool_limits(limits=1):
        model = tune_team_strength(games, validation)
        expected, score = sequence_predictions(model, games, validation)
        comparison = report['validation']
        comparison['team_strength'] = metrics(actual[validation], score, TOLERANCE[sport])
        comparison['team_strength']['mean_estimate_mae'] = float(abs(actual[validation] - expected).mean())
        radius = np.quantile(abs(actual[validation] - expected), .8, axis=0, method='higher')
        expected, score = sequence_predictions(model, games, test)
    test_metrics = metrics(actual[test], score, TOLERANCE[sport])
    test_metrics['mean_estimate_mae'] = float(abs(actual[test] - expected).mean())
    report.update(name='team_strength', validation=comparison, test=test_metrics, interval_radius=radius.tolist(),
                  selection='owner-approved team-strength model (2026-12 study); parameters tuned on validation total log loss')
    low, high = intervals(expected, radius)
    rows = [{key: game[key] for key in ('game_id', 'home_name', 'away_name', 'start_time_utc', 'home_score', 'away_score')}
            | {'expected': predicted.tolist(), 'score': point.tolist(),
               'interval_low': lo.tolist(), 'interval_high': hi.tolist()}
            for game, predicted, point, lo, hi in zip(np.asarray(games, dtype=object)[test], expected, score, low, high)]
    report['team_strength'] = {'half_life': model.half_life, 'shrink': model.shrink, 'rho': model.rho}
    return model, report, rows, games


class ScoreService(GoalPrediction):
    """`GoalPrediction` with the Champions League team-strength model and total-score measures."""

    def fit(self, sport, competition, games=None):
        if not uses_team_strength(sport, competition):
            return super().fit(sport, competition, games)
        # Same release flow as pinned `GoalPrediction.fit` (non-NHL branch), with the team-strength signature.
        with self._fit_locks[(sport, competition)], threadpool_limits(limits=1):
            today = datetime.now(timezone.utc).date()
            games = eligible(self.history(sport, competition) if games is None else games)
            games = [game for game in games if score_day(game, sport) < today]
            inputs = pinned.model_policy(sport) + ':integer_ranges_v1:' + json.dumps(games, sort_keys=True) + ':team_strength_v1'
            signature = hashlib.sha256(inputs.encode()).hexdigest()
            try:
                current = self.load(sport, competition)
            except (OSError, RuntimeError, ValueError) as exc:
                logging.getLogger(__name__).warning('Rebuilding unreadable score model %s/%s: %s', sport, competition, exc)
                current = None
            if current and current[1].get('input_sha256') == signature:
                return current[1]
            model, report, predictions, games = train(games, sport, None, competition=competition)
            version = uuid.uuid4().hex
            output = self.directory(sport, competition) / 'releases' / version
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.root.chmod(0o700)
            output.mkdir(parents=True, mode=0o700)
            joblib.dump(model, output / 'model.joblib')
            (output / 'model.joblib').chmod(0o600)
            inputs = gzip.compress(json.dumps(games, separators=(',', ':')).encode(), mtime=0)
            (output / 'history.json.gz').write_bytes(inputs)
            report['live_snapshot_sha256'] = None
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

    def _predict_reference(self, sport, competition, home, away, day, neutral=None, fixture=None):
        loaded = self.load(sport, competition) if sport != 'nhl' else None
        if loaded is None or not isinstance(loaded[0], TeamStrengthModel):
            return super()._predict_reference(sport, competition, home, away, day, neutral, fixture)
        # Same checks as the pinned path; the pick comes from the team-strength model's frozen history.
        day = validate_day(day)
        fixture = fixture or {}
        feature_day = score_day(fixture, sport).isoformat() if fixture.get('start_time_utc') else day
        if feature_day < datetime.now(timezone.utc).date().isoformat() or home == away:
            raise ValueError('Choose distinct participants and today or a future date.')
        model, report, history, features = loaded
        if report['data_cutoff'] >= feature_day:
            raise ValueError('The score model includes results too recent for this forecast date.')
        known = {str(game[side]): game[side + '_name'] for game in history for side in ('home', 'away')}
        if home not in known or away not in known:
            raise ValueError('Both participants need historical scores in this competition.')
        values, samples = features({'home': home, 'away': away, 'start_time_utc': day + 'T12:00:00+00:00',
            'game_date': feature_day, 'season': int(feature_day[:4]), 'neutral': neutral,
            'venue_utc_offset': fixture.get('venue_utc_offset', np.nan)})
        if min(samples.values()) < MIN_SAMPLES:
            raise ValueError(f'Insufficient history: need at least {MIN_SAMPLES} prior matches per participant; '
                             f'home has {samples["home"]}, away has {samples["away"]}.')
        forecast = model.forecast(history, home, away, feature_day, neutral)
        expected, score = np.asarray(forecast['expected']), forecast['pick']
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

    def performance(self, sport, competition, day=None):
        result = super().performance(sport, competition, day)
        # Separate total-score measures over all graded original pregame picks (excluded/pending never count).
        pairs = []
        with self.ledger() as connection:
            for row in connection.execute('SELECT payload, actual FROM score_picks WHERE sport=? AND competition=?',
                                          (sport, competition)):
                actual = json.loads(row['actual']) if row['actual'] else None
                if not isinstance(actual, list):
                    continue
                payload = json.loads(row['payload'])
                score = payload.get('score') or np.floor(np.asarray(payload['expected']) + .5).astype(int).tolist()
                pairs.append((payload.get('expected', score), actual))
        result['totals'] = total_measures(sport, competition, pairs)
        return result
