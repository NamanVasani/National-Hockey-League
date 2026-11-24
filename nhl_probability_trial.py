"""Freeze near-start forecasts, official input evidence and a separate probability trial."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.special import logsumexp
from scipy.stats import poisson
from threadpoolctl import threadpool_limits

from nhl_distribution import score_distribution, summarize_grid
from update_data import atomic_json

WINDOWS = {'60_minutes': (45, 60), '15_minutes': (5, 15)}
TRIAL_FILE = 'probability-trial.json'
REPORT_FILE = 'probability-progress.json'
SOURCE_FILES = ('nhl_probability_trial.py', 'nhl_joint_calibration.py', 'nhl_distribution.py')


def source_fingerprints():
    return {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in SOURCE_FILES}


def candidate_distribution(rates, point, coefficients):
    from nhl_joint_calibration import JointCalibration, patterns, context
    model = JointCalibration(); model.coefficients = np.asarray(coefficients, dtype=float)
    if model.coefficients.shape != (9,) or not np.isfinite(model.coefficients).all() or (abs(model.coefficients) > 3).any():
        raise ValueError('Invalid frozen probability correction.')
    with threadpool_limits(limits=1):
        values, scores, base, omitted = model.grid([rates])
        features = patterns(scores)
        adjustment = (features*model.coefficients[:6]).sum(axis=1)
        adjustment += (features[:, [5, 1, 4]]*(context(values)[0]*model.coefficients[6:])).sum(axis=1)
        logits = base[0] + adjustment
        mass = np.exp(logits-logsumexp(logits))
    axis = np.arange(int(scores.max())+1)
    grid = np.zeros((len(axis), len(axis))); grid[scores[:, 0], scores[:, 1]] = mass
    summary = summarize_grid(axis, axis, grid, point, omitted, 'frozen_joint_patterns_v1')
    summary['log_normalizer'] = float(logsumexp(logits))
    return summary


def load_protocol(root):
    path = Path(root) / TRIAL_FILE
    if not path.is_file():
        return None
    raw = path.read_bytes(); protocol = json.loads(raw)
    expected = path.with_suffix('.json.sha256').read_text().strip()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Probability trial protocol failed its checksum.')
    if protocol['code_sha256'] != source_fingerprints():
        raise ValueError('Probability trial implementation changed; a new declared trial is required.')
    return {**protocol, 'sha256': expected}


def capture(service, game, now=None):
    """A new ledger, never an update to the original first-capture score pick."""
    now = now or datetime.now(timezone.utc)
    if (game['state'] not in ('FUT', 'PRE') or game.get('time_confirmed') is False
            or not game.get('model_eligible', True)):
        return
    start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
    if start.tzinfo is None or now.tzinfo is None:
        raise ValueError('Near-start forecasts require timezone-aware timestamps.')
    minutes = (start-now).total_seconds()/60
    horizon = next((key for key, (low, high) in WINDOWS.items() if low < minutes <= high), None)
    if not horizon:
        return
    protocol = load_protocol(service.root)
    if not protocol or now < datetime.fromisoformat(protocol['declared_at']):
        return
    with service.ledger() as connection:
        if connection.execute('SELECT 1 FROM score_horizons WHERE game_id=? AND horizon=?',
                              (str(game['game_id']), horizon)).fetchone():
            return
    prediction = service.predict('nhl', 'nhl', str(game['home']), str(game['away']),
        game['start_time_utc'][:10], game.get('neutral'), fixture=game)
    if (prediction.get('model_policy'), prediction.get('model_name')) != (protocol['model_policy'], protocol['model_name']):
        return
    if min(prediction.get('samples', {}).values(), default=0) < 30:
        return
    import auth
    distribution = score_distribution(prediction['expected'], prediction['score'])
    corrected = candidate_distribution(prediction['expected'], prediction['score'], protocol['coefficients'])
    evidence = auth.pregame_evidence(game, datetime.now(timezone.utc))
    payload = {**prediction, 'input_evidence': evidence, 'distribution': distribution,
               'candidate_distribution': corrected, 'probability_protocol_sha256': protocol['sha256'],
               'probability_coefficients': protocol['coefficients'], 'horizon': horizon}
    with service.ledger() as connection:
        connection.execute('BEGIN IMMEDIATE')
        observed = datetime.now(timezone.utc)
        # Recheck after inference and lock acquisition, including the lower window boundary.
        if not WINDOWS[horizon][0] < (start-observed).total_seconds()/60 <= WINDOWS[horizon][1]:
            return
        if evidence['status'] == 'confirmed' and (observed-datetime.fromisoformat(evidence['captured_at'])).total_seconds() > 300:
            payload['input_evidence'] = {'status': 'unavailable', 'used_by_model': False, 'reason': 'Roster observation expired before forecast commit.'}
        connection.execute('INSERT OR IGNORE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,NULL)',
            ('nhl', 'nhl', str(game['game_id']), horizon, observed.isoformat(), start.isoformat(),
             protocol['sha256'], json.dumps(payload, allow_nan=False)))
        if datetime.now(timezone.utc) >= start:
            connection.rollback()


def resolve(connection, games):
    rows = connection.execute('SELECT game_id,horizon,start_time,captured_at,payload,actual FROM score_horizons').fetchall()
    by_id = {str(game['game_id']): game for game in games}
    for row in rows:
        game = by_id.get(row['game_id'])
        if game is None:
            continue
        if row['actual'] and isinstance(json.loads(row['actual']), dict):
            continue
        prediction = json.loads(row['payload'])
        start = datetime.fromisoformat(row['start_time'])
        captured = datetime.fromisoformat(row['captured_at'])
        invalid = ((str(game['home']), str(game['away'])) != (prediction['home'], prediction['away'])
                   or not game.get('model_eligible', True) or game['state'] in ('CANCELLED', 'DELAYED')
                   or game.get('result_type') in ('retired', 'no_play', 'unverified') or captured >= start)
        if game.get('history_only'):
            from goal_features import score_day
            invalid |= score_day(game, 'nhl').isoformat() != prediction['feature_date']
        else:
            invalid |= datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00')) != start
        actual = {'excluded': 'Fixture or timing changed.'} if invalid else (
            [game['home_score'], game['away_score']] if game['state'] == 'OFF' else None)
        if actual is not None:
            if isinstance(actual, list) and (any(type(x) is not int or x < 0 for x in actual) or actual[0] == actual[1]):
                raise ValueError('Cannot resolve a horizon forecast with an invalid NHL final.')
            connection.execute('UPDATE score_horizons SET actual=? WHERE game_id=? AND horizon=?',
                               (json.dumps(actual), row['game_id'], row['horizon']))


def reliability(probability, observed):
    probability, observed = np.asarray(probability), np.asarray(observed)
    if not len(probability):
        return {'samples': 0, 'bins': []}
    indices = np.minimum((probability*10).astype(int), 9)
    bins = [{'from': i/10, 'to': (i+1)/10, 'samples': int((indices == i).sum()),
             'estimated': float(probability[indices == i].mean()), 'observed': float(observed[indices == i].mean())}
            for i in range(10) if (indices == i).any()]
    return {'samples': len(probability), 'brier': float(np.mean((probability-observed)**2)), 'bins': bins,
            'mean_probability': float(probability.mean()), 'observed_frequency': float(observed.mean())}


def diagnostics(rows, candidate=False):
    key = 'candidate_distribution' if candidate else 'distribution'
    probabilities = {event: [] for event in ('exact_score', 'five_plus', 'shutout', 'seven_plus')}
    outcomes = {event: [] for event in probabilities}; covered = []
    likelihood, team_brier = [], []
    from goal_performance import nhl_joint_probabilities
    from nhl_joint_calibration import patterns, context
    for row in rows:
        prediction, actual = json.loads(row['payload']), json.loads(row['actual'])
        distribution = prediction[key]
        probabilities['exact_score'].append(distribution['point_probability'])
        outcomes['exact_score'].append(prediction['score'] == actual)
        probabilities['seven_plus'].append(distribution['total_goals']['seven_plus_probability'])
        outcomes['seven_plus'].append(sum(actual) >= 7)
        for side, result in zip(('home', 'away'), actual):
            values = distribution['team_goals'][side]
            probabilities['five_plus'].append(values['five_plus_probability']); outcomes['five_plus'].append(result >= 5)
            probabilities['shutout'].append(values['shutout_probability']); outcomes['shutout'].append(result == 0)
            covered.append(values['range'][0] <= result <= values['range'][1])
        if candidate:
            coefficients = np.asarray(prediction['probability_coefficients'])
            features = patterns([actual])[0]; covariates = context(np.asarray([prediction['expected']]))[0]
            adjustment = float((features*coefficients[:6]).sum() +
                               (covariates*features[[5, 1, 4]]*coefficients[6:]).sum())
            log_probability = (poisson.logpmf(actual, np.maximum(prediction['expected'], 1e-8)).sum()
                               + adjustment-distribution['log_normalizer'])
        else:
            chance = nhl_joint_probabilities([prediction['expected']], [actual])[0]
            log_probability = np.log(max(chance, np.finfo(float).tiny))
        if not np.isfinite(log_probability):
            raise ValueError('A frozen probability forecast produced a non-finite likelihood.')
        likelihood.append(float(-log_probability))
        team_brier.append(float(np.mean((np.asarray(probabilities['five_plus'][-2:])-(np.asarray(actual) >= 5))**2)))
    return {'games': len(rows), 'joint_log_loss': float(np.mean(likelihood)) if rows else None,
            'per_game_log_loss': likelihood, 'per_game_five_plus_brier': team_brier,
            'team_range_coverage': float(np.mean(covered)) if rows else None,
            'events': {event: reliability(probabilities[event], outcomes[event]) for event in probabilities}}


def progress(service):
    protocol = load_protocol(service.root)
    if not protocol:
        return {'state': 'protocol_not_declared'}
    with service.ledger() as connection:
        rows = [dict(row) for row in connection.execute('SELECT * FROM score_horizons ORDER BY start_time,game_id,horizon')]
        point_rows = [dict(row) for row in connection.execute('SELECT * FROM score_picks WHERE sport=? AND competition=?', ('nhl', 'nhl'))]
    result = {'created_at': datetime.now(timezone.utc).isoformat(), 'protocol_sha256': protocol['sha256'],
              'state': 'collecting', 'auto_promotion': False, 'cohorts': {},
              'note': 'Probabilities remain unverified. The fixed near-start cohort is separate from the first-capture score trial. '
                      'Official lineup evidence is collected but is not yet an input to either score model.'}
    point_protocol = service.root.parent / 'evaluations/goal_prospective_protocol.json'
    if point_protocol.is_file():
        from check_goal_predictions import frozen_records
        result['point_score_trial'] = frozen_records(point_rows, json.loads(point_protocol.read_text()))['declared_trial']
    for horizon in WINDOWS:
        cohort = [row for row in rows if row['horizon'] == horizon and row['protocol_sha256'] == protocol['sha256']]
        excluded = [row for row in cohort if row['actual'] and isinstance(json.loads(row['actual']), dict)]
        eligible = [row for row in cohort if row not in excluded][:protocol['matches']]
        settled = [row for row in eligible if row['actual']]
        reference, candidate = diagnostics(settled), diagnostics(settled, True)
        summary = {'recorded': len(cohort), 'excluded': len(excluded), 'target_games': protocol['matches'],
                   'captured': len(eligible), 'settled': len(settled), 'pending': len(eligible)-len(settled),
                   'confirmed_lineup_games': sum(json.loads(row['payload'])['input_evidence']['status'] == 'confirmed' for row in eligible),
                   'reference': reference, 'candidate': candidate, 'ready_for_fixed_review': len(settled) == protocol['matches']}
        if horizon == protocol['primary_horizon'] and summary['ready_for_fixed_review']:
            days = np.array([json.loads(row['payload'])['feature_date'] for row in settled], dtype='datetime64[D]').astype(int)//7
            groups, inverse = np.unique(days, return_inverse=True); counts = np.bincount(inverse)
            sampled = np.random.default_rng(42).integers(len(groups), size=(2000, len(groups)))
            intervals = {}
            for metric in ('per_game_log_loss', 'per_game_five_plus_brier'):
                difference = np.asarray(candidate[metric])-np.asarray(reference[metric])
                totals = np.bincount(inverse, weights=difference)
                # Two co-primary proper losses; family-adjusted 97.5% intervals, lower is better.
                bootstrap = totals[sampled].sum(axis=1)/counts[sampled].sum(axis=1)
                intervals[metric] = np.quantile(bootstrap, [.0125, .9875]).tolist()
            result['fixed_review'] = {'intervals': intervals, 'calendar_weeks': len(groups),
                'supports_probability_improvement': bool(len(groups) >= 8 and all(interval[1] < 0 for interval in intervals.values())),
                'auto_promotion': False}
            result['state'] = 'fixed_review_ready'
        for metrics in (reference, candidate):
            metrics.pop('per_game_log_loss'); metrics.pop('per_game_five_plus_brier')
        result['cohorts'][horizon] = summary
    atomic_json(result, service.root / REPORT_FILE)
    return result


def declare(service):
    """One fixed historical candidate, never chosen from the prospective outcomes."""
    if (service.root / TRIAL_FILE).exists():
        return load_protocol(service.root)
    from goal_features import MIN_SAMPLES, score_day, score_features
    from goal_prediction import eligible
    from nhl_joint_calibration import JointCalibration
    from research_goal_prediction import candidates, fit_predict
    from update_data import current_season
    model, report, history, _ = service.load('nhl', 'nhl')
    values, actual, games, _ = score_features(eligible(history), 'nhl')
    seasons = np.array([game['season'] for game in games]); days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    earlier = sorted(season for season in set(seasons[supported]) if season < current_season())[-3:]
    if len(earlier) != 3:
        raise ValueError('Need three completed earlier seasons for the fixed probability candidate.')
    rates, targets = [], []
    with threadpool_limits(limits=1):
        for season in earlier:
            testing = supported & (seasons == season)
            rates.append(fit_predict(candidates(model['pregame'])['incumbent'], values, actual, days,
                                     supported & (seasons < season), testing))
            targets.append(actual[testing])
        calibration = JointCalibration().fit(np.concatenate(rates), np.concatenate(targets))
    protocol = {'declared_at': datetime.now(timezone.utc).isoformat(), 'version': 'nhl_near_start_probability_v1',
                'model_policy': report['policy'], 'model_name': report['name'], 'source_release': report['version'],
                'calibration_seasons': [int(season) for season in earlier], 'alpha': calibration.alpha,
                'coefficients': calibration.coefficients.tolist(), 'matches': 500, 'primary_horizon': '15_minutes',
                'code_sha256': source_fingerprints(),
                'training_predictions_sha256': hashlib.sha256(np.concatenate(rates).astype('<f8').tobytes() +
                    np.concatenate(targets).astype('<f8').tobytes()).hexdigest(),
                'windows_minutes': WINDOWS, 'point_forecast_changed': False, 'auto_promotion': False,
                'selection': 'First 500 eligible games by verified scheduled start and game ID after declaration. '
                    'No post-start captures, backfill or protocol changes. Timing/identity changes and cancellations excluded. '
                    'Frozen earlier-season correction; no prospective fitting. Co-primary joint log loss and five-plus Brier. '
                    'Calendar-week bootstrap 2000 seed42, family-adjusted 97.5% intervals must both be strictly below zero; '
                    'at least eight calendar-week clusters. No early promotion. 60-minute cohort is descriptive only.',
                'historical_reuse': 'Earlier historical research was revisited; this is a new prospective probability trial, not a blind historical test.'}
    path = service.root / TRIAL_FILE
    atomic_json(protocol, path)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest()+'\n')
    path.with_suffix('.json.sha256').chmod(0o600)
    return load_protocol(service.root)


if __name__ == '__main__':
    import argparse
    from goal_prediction import GoalPrediction
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--declare', action='store_true')
    args = parser.parse_args(); service = GoalPrediction()
    if args.declare:
        print(json.dumps(declare(service), indent=2))
    print(json.dumps(progress(service), indent=2))
