"""Train a separate in-game model from historical play-by-play, with season holdouts."""

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
from pathlib import Path
import threading

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss
from sklearn.base import clone

from update_data import atomic_csv, atomic_json, fetch_json, WEB_API_BASE, current_season

PROJECT = Path(__file__).resolve().parent
ROOT = PROJECT / 'data' / 'live'
FEATURES = ['score_diff', 'total_goals', 'seconds_left', 'overtime']
_lock = threading.Lock()
_cached = (None, None)


def features(home, away, period, remaining):
    values = [home, away, period, remaining]
    if any(not math.isfinite(float(value)) for value in values):
        raise ValueError('Live match state contains non-finite values.')
    home, away, period, remaining = map(int, values)
    if not 0 <= home <= 50 or not 0 <= away <= 50 or not 1 <= period <= 10 or not 0 <= remaining <= 1200:
        raise ValueError('Invalid live match score or clock.')
    return [home - away, home + away, max(0, (3 - period) * 1200 + remaining) if period <= 3 else 0, int(period > 3)]


def legacy_snapshots(project=PROJECT):
    games = pd.read_csv(project / 'game.csv', usecols=['game_id', 'season', 'type', 'home_goals', 'away_goals'])
    games = games.drop_duplicates('game_id')
    games = games[(games['type'] == 'R') & (games['home_goals'] != games['away_goals'])].copy()
    games['home_win'] = (games['home_goals'] > games['away_goals']).astype(int)
    ids = set(games['game_id'])
    parts = []
    columns = ['game_id', 'period', 'periodType', 'periodTime', 'goals_home', 'goals_away']
    for frame in pd.read_csv(project / 'game_plays.csv', usecols=columns, chunksize=150000):
        frame = frame[frame['game_id'].isin(ids)].copy()
        for column in ['period', 'periodTime', 'goals_home', 'goals_away']:
            frame[column] = pd.to_numeric(frame[column], errors='coerce')
        frame = frame.dropna()
        frame = frame[(frame['periodType'].isin(['REGULAR', 'OVERTIME'])) &
                      frame['period'].between(1, 5) & frame['periodTime'].between(0, 1200)]
        frame['elapsed'] = (frame['period'] - 1) * 1200 + frame['periodTime']
        frame['score_diff'] = frame['goals_home'] - frame['goals_away']
        frame['total_goals'] = frame['goals_home'] + frame['goals_away']
        frame['overtime'] = (frame['period'] > 3).astype(int)
        # No regulation-end / sudden-death winning states: these already reveal the result.
        frame = frame[((frame['period'] <= 3) & (frame['elapsed'] < 3600)) |
                      ((frame['period'] > 3) & (frame['score_diff'] == 0))]
        frame['seconds_left'] = (3600 - frame['elapsed']).clip(lower=0)
        frame['bucket'] = frame['elapsed'] // 300
        parts.append(frame.sort_values('elapsed').drop_duplicates(['game_id', 'bucket'], keep='last')[
            ['game_id', 'elapsed', 'bucket', *FEATURES]])
    if not parts:
        raise RuntimeError('No historical live states were found.')
    states = pd.concat(parts).sort_values('elapsed').drop_duplicates(['game_id', 'bucket'], keep='last')
    states = states.merge(games[['game_id', 'season', 'home_win']], on='game_id', validate='many_to_one')
    return states[['game_id', 'season', 'bucket', *FEATURES, 'home_win']].reset_index(drop=True)


def modern_snapshots(payload):
    if payload.get('gameState') not in ('OFF', 'FINAL') or payload.get('gameType') != 2:
        raise ValueError('Only finished regular-season games can train the live model.')
    home, away = payload['homeTeam']['score'], payload['awayTeam']['score']
    if home == away:
        raise ValueError('Final match outcome is missing.')
    scores = [0, 0]  # only advance from events known at that point, never from final totals
    rows = {}
    for play in sorted(payload['plays'], key=lambda item: item['sortOrder']):
        descriptor = play['periodDescriptor']
        period = int(descriptor['number'])
        if descriptor['periodType'] == 'SO':
            continue
        minute, second = map(int, play['timeInPeriod'].split(':'))
        elapsed = (period - 1) * 1200 + minute * 60 + second
        details = play.get('details') or {}
        if play['typeDescKey'] == 'goal':
            if 'homeScore' not in details or 'awayScore' not in details:
                raise RuntimeError('Play-by-play goal scores are missing.')
            scores = [int(details['homeScore']), int(details['awayScore'])]
        if (period <= 3 and elapsed >= 3600) or (period > 3 and scores[0] != scores[1]):
            continue
        bucket = elapsed // 300
        state = features(scores[0], scores[1], period, 1200 - minute * 60 - second)
        rows[bucket] = {'game_id': int(payload['id']), 'season': int(payload['season']), 'bucket': bucket,
                        **dict(zip(FEATURES, state)), 'home_win': int(home > away)}
    if len(rows) < 6:
        raise RuntimeError('Play-by-play is incomplete; leave the existing live model active.')
    return pd.DataFrame(rows.values())


def weights(frame):
    # Equal total contribution per match, despite different event/snapshot counts.
    result = 1 / frame.groupby('game_id')['game_id'].transform('size')
    return result / result.mean()


def metrics(frame, probabilities):
    w = weights(frame)
    bins = np.minimum((np.asarray(probabilities) * 10).astype(int), 9)
    calibration = sum(float(w[bins == bucket].sum() / w.sum()) * abs(
        np.average(frame.loc[bins == bucket, 'home_win'], weights=w[bins == bucket]) -
        np.average(np.asarray(probabilities)[bins == bucket], weights=w[bins == bucket]))
        for bucket in np.unique(bins))
    return {'games': int(frame['game_id'].nunique()), 'states': len(frame),
            'accuracy': float(accuracy_score(frame['home_win'], probabilities >= .5, sample_weight=w)),
            'log_loss': float(log_loss(frame['home_win'], probabilities, sample_weight=w)),
            'calibration_error': float(calibration),
            'brier': float(brier_score_loss(frame['home_win'], probabilities, sample_weight=w))}


def baseline(frame, prior):
    progress = 1 - frame['seconds_left'].to_numpy() / 3600
    logits = math.log(prior / (1 - prior)) + frame['score_diff'].to_numpy() * (.65 + 3.8 * progress ** 3)
    return np.clip(1 / (1 + np.exp(-logits)), .005, .995)


def train(frame, root=ROOT, promote=True):
    if frame[FEATURES + ['home_win', 'season']].isna().any().any():
        raise ValueError('Training states contain missing values.')
    if not np.isfinite(frame[FEATURES].to_numpy()).all() or set(frame['home_win']) != {0, 1}:
        raise ValueError('Training states or outcome labels are invalid.')
    counts = frame.groupby('season')['game_id'].nunique()
    eligible = sorted(counts[(counts >= 20) & (counts.index < current_season())].index)
    if len(eligible) < 3:
        raise RuntimeError('At least three seasons are required for leakage-safe live model evaluation.')
    validation_season, test_season = eligible[-2:]
    training = frame[frame['season'] < validation_season]
    validation = frame[frame['season'] == validation_season]
    test = frame[frame['season'] == test_season]
    if not len(training) or set(training['game_id']) & set(test['game_id']):
        raise ValueError('Invalid or overlapping season splits.')
    if frame.groupby('game_id').season.nunique().gt(1).any() or frame.groupby('game_id').home_win.nunique().gt(1).any():
        raise ValueError('Each live game requires one season and one final outcome.')
    best = None
    for leaves in (7, 15):
        candidate = HistGradientBoostingClassifier(max_iter=120, max_leaf_nodes=leaves,
            min_samples_leaf=80, l2_regularization=5, early_stopping=False, random_state=42)
        candidate.fit(training[FEATURES], training['home_win'], sample_weight=weights(training))
        loss = metrics(validation, candidate.predict_proba(validation[FEATURES])[:, 1])['log_loss']
        if best is None or loss < best[0]:
            best = (loss, leaves, candidate)
    prior_validation = float(training.drop_duplicates('game_id').home_win.mean())
    baseline_validation = metrics(validation, baseline(validation, prior_validation))
    incumbent_loss = None
    incumbent_metrics = None
    incumbent_calibration = .10
    manifest = root / 'active.json'
    if manifest.is_file():
        reference = json.loads(manifest.read_text())
        path = (root / reference['model']).resolve()
        if root.resolve() not in path.parents:
            raise ValueError('Incumbent live model path escapes its private directory.')
        expected = path.with_suffix('.joblib.sha256').read_text().strip()
        if not hmac.compare_digest(expected, hashlib.sha256(path.read_bytes()).hexdigest()):
            raise RuntimeError('Incumbent live model integrity check failed.')
        incumbent = joblib.load(path)
        if incumbent['features'] != FEATURES:
            raise ValueError('Live promotion requires a reviewed feature-schema migration.')
        comparison = clone(incumbent['model']).fit(training[FEATURES], training.home_win, sample_weight=weights(training))
        incumbent_metrics = metrics(validation, comparison.predict_proba(validation[FEATURES])[:, 1])
        incumbent_loss = incumbent_metrics['log_loss']
        incumbent_calibration = incumbent_metrics['calibration_error']
    validation_metrics = metrics(validation, best[2].predict_proba(validation[FEATURES])[:, 1])
    quality = {'policy': 'chronological_live_validation_v2', 'validation_log_loss': best[0],
               'baseline_log_loss': baseline_validation['log_loss'], 'incumbent_log_loss': incumbent_loss,
               'max_log_loss_regression': 0., 'test_used_for_promotion': False}
    quality['validation_calibration_error'] = validation_metrics['calibration_error']
    references = [baseline_validation] + ([incumbent_metrics] if incumbent_metrics is not None else [])
    quality['checks'] = {key: validation_metrics[key] <= min(row[key] for row in references) + 1e-12
                         for key in ('log_loss', 'brier')}
    quality['checks']['accuracy'] = validation_metrics['accuracy'] >= max(row['accuracy'] for row in references)
    quality['checks']['calibration'] = validation_metrics['calibration_error'] <= min(.10, incumbent_calibration + .02)
    quality['accepted'] = bool(all(quality['checks'].values()))
    # Test is evaluated once after validation-only model selection.
    fitted = frame[frame['season'] < test_season]
    model = HistGradientBoostingClassifier(max_iter=120, max_leaf_nodes=best[1],
        min_samples_leaf=80, l2_regularization=5, early_stopping=False, random_state=42)
    model.fit(fitted[FEATURES], fitted['home_win'], sample_weight=weights(fitted))
    probabilities = model.predict_proba(test[FEATURES])[:, 1]
    prior = float(fitted.drop_duplicates('game_id')['home_win'].mean())
    report = {'validation_season': int(validation_season), 'test_season': int(test_season),
              'test': metrics(test, probabilities), 'baseline_test': metrics(test, baseline(test, prior)),
              'note': 'In-game state metrics, not pregame accuracy. Final states excluded; games split by season.',
              'training_games': int(frame['game_id'].nunique()),
              'created_at': datetime.now(timezone.utc).isoformat()}
    report['promotion'] = quality
    report['by_elapsed_minutes'] = {}
    for low, high in ((0, 20), (20, 40), (40, 60)):
        mask = test['seconds_left'].between(3600 - high * 60 + 1, 3600 - low * 60)
        if mask.any():
            report['by_elapsed_minutes'][f'{low}-{high}'] = metrics(test[mask], probabilities[mask])
    model.fit(frame[FEATURES], frame['home_win'], sample_weight=weights(frame))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    release = root / 'releases' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    release.mkdir(parents=True, mode=0o700)
    artifact = release / 'live_model.joblib'
    report['activated'] = bool(promote and quality['accepted'])
    joblib.dump({'model': model, 'features': FEATURES, 'report': report}, artifact)
    artifact.chmod(0o600)
    artifact.with_suffix('.joblib.sha256').write_text(hashlib.sha256(artifact.read_bytes()).hexdigest())
    old = json.loads((root / 'active.json').read_text()) if (root / 'active.json').is_file() else {}
    atomic_json(report, release / 'evaluation.json')
    if report['activated']:
        atomic_json({'model': str(artifact.relative_to(root)), 'previous_model': old.get('model'),
                     'game_ids': sorted(map(int, frame['game_id'].unique()))}, root / 'active.json')
    return report


def trained_probability(home, away, period, remaining, root=ROOT, include_version=False):
    global _cached
    manifest = root / 'active.json'
    if not manifest.is_file():
        return None
    stamp = (str(root), manifest.stat().st_mtime_ns)
    with _lock:
        if _cached[0] != stamp:
            reference = json.loads(manifest.read_text())
            bundle = None
            for key in ('model', 'previous_model'):
                if not reference.get(key):
                    continue
                try:
                    model_path = (root / reference[key]).resolve()
                    if root.resolve() not in model_path.parents:
                        raise RuntimeError('Live model path escapes its private directory.')
                    expected = model_path.with_suffix('.joblib.sha256').read_text().strip()
                    if not hmac.compare_digest(expected, hashlib.sha256(model_path.read_bytes()).hexdigest()):
                        raise RuntimeError('Live model integrity check failed.')
                    candidate = joblib.load(model_path)  # trusted, privately trained artifact only
                    if candidate['features'] != FEATURES:
                        raise RuntimeError('Live model feature schema mismatch.')
                    candidate['artifact_sha256'] = expected
                    bundle = candidate
                    break
                except (OSError, RuntimeError, ValueError, KeyError):
                    continue
            if bundle is None:
                raise RuntimeError('No verified live model is available.')
            _cached = (stamp, bundle)
        bundle = _cached[1]
    row = pd.DataFrame([features(home, away, period, remaining)], columns=FEATURES)
    probability = float(bundle['model'].predict_proba(row)[0, 1])
    if not math.isfinite(probability):
        raise RuntimeError('Live model returned a non-finite probability.')
    probability = max(.005, min(.995, probability))
    return (probability, bundle['artifact_sha256']) if include_version else probability


def completed_ids(root=ROOT):
    if not (root / 'active.json').is_file():
        return set()
    manifest = json.loads((root / 'active.json').read_text())
    if 'game_ids' in manifest:
        return set(manifest['game_ids'])
    return set(pd.read_csv(root / 'snapshots.csv', usecols=['game_id'])['game_id'])


def refresh_completed_games(game_ids, root=ROOT):
    states_path = root / 'snapshots.csv'
    states = pd.read_csv(states_path) if states_path.is_file() else legacy_snapshots()
    known = set(states.game_id.astype(int))
    new = [int(game) for game in game_ids if int(game) not in known]
    if not new:
        return train(states, root) if not set(map(int, game_ids)).issubset(completed_ids(root)) else None
    additions = [modern_snapshots(fetch_json(f'{WEB_API_BASE}/gamecenter/{game}/play-by-play')) for game in new]
    states = pd.concat([states, *additions], ignore_index=True).drop_duplicates(['game_id', 'bucket'], keep='last')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_csv(states, states_path)
    return train(states, root)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--train', action='store_true')
    parser.add_argument('--games', nargs='*', type=int)
    args = parser.parse_args()
    if args.games:
        print(json.dumps(refresh_completed_games(args.games), indent=2))
    elif args.train:
        states = pd.read_csv(ROOT / 'snapshots.csv') if (ROOT / 'snapshots.csv').is_file() else legacy_snapshots()
        ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_csv(states, ROOT / 'snapshots.csv')
        print(json.dumps(train(states), indent=2))
    else:
        parser.error('Use --train or --games followed by completed game IDs.')
