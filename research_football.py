"""Football-only accuracy research on isolated history; never activate releases or edit picks."""

import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from itertools import groupby
import hashlib
import json
from pathlib import Path
import warnings

import joblib
import numpy as np
from scipy.sparse import coo_matrix
from scipy.stats import skellam
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression, PoissonRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from model_selection import scores
from sports import FEATURE_VERSION, SPORTS, SportsHub, feature_rows
from sports_validation import EloClassifier, aligned_prediction
from update_data import atomic_json

PROJECT = Path(__file__).resolve().parent
STUDY = PROJECT / 'data/operations/football_65_study_20261025'
CLASSES = ('away', 'draw', 'home')


def scoring_rows(games):
    """Absolute scoring rates complement differences; only previous UTC days update form."""
    goals, conceded = defaultdict(lambda: deque(maxlen=20)), defaultdict(lambda: deque(maxlen=20))
    venue_goals, venue_conceded = defaultdict(lambda: deque(maxlen=20)), defaultdict(lambda: deque(maxlen=20))
    rows = []
    mean = lambda values: float(np.mean(values)) if values else 0.
    ordered = sorted(games, key=lambda game: (game['start_time_utc'], game['game_id']))
    for _, group in groupby(ordered, key=lambda game: game['game_date']):
        batch = [game for game in group if game['state'] == 'OFF' and game.get('model_eligible', True)]
        for game in batch:
            if not game.get('_model_target', True):
                continue
            row = []
            for window in (5, 20):
                for identity in (game['home'], game['away']):
                    row.extend((mean(list(goals[identity])[-window:]), mean(list(conceded[identity])[-window:])))
            for side in ('home', 'away'):
                key = game[side], side
                row.extend((mean(venue_goals[key]), mean(venue_conceded[key])))
            row.extend((len(goals[game['home']]), len(goals[game['away']])))
            rows.append(row)
        for game in batch:
            for side, other in (('home', 'away'), ('away', 'home')):
                identity = game[side]
                goals[identity].append(game[side + '_score'])
                conceded[identity].append(game[other + '_score'])
                if not game['neutral']:
                    venue_goals[identity, side].append(game[side + '_score'])
                    venue_conceded[identity, side].append(game[other + '_score'])
    return np.asarray(rows, dtype=float)


def goal_design(games, identities):
    count = len(identities)
    rows, columns = [], []
    for index, game in enumerate(games):
        for side, other, row in (('home', 'away', 2 * index), ('away', 'home', 2 * index + 1)):
            if game[side] in identities:
                rows.append(row); columns.append(identities[game[side]])
            if game[other] in identities:
                rows.append(row); columns.append(count + identities[game[other]])
            if side == 'home' and not game['neutral']:
                rows.append(row); columns.append(2 * count)
    return coo_matrix((np.ones(len(rows)), (rows, columns)), shape=(2 * len(games), 2 * count + 1)).tocsr()


def goal_probabilities(history, fixtures, cutoff, alpha):
    # Extra-time totals cannot be used as 90-minute goal labels.
    training = [game for game in history if game['game_date'] < cutoff and game['state'] == 'OFF'
                and game.get('model_eligible', True) and game.get('period', 2) <= 2
                and not (game['winner'] == 'draw' and game['home_score'] != game['away_score'])]
    if len(training) < 30:
        raise RuntimeError('Insufficient verified regulation scores for a goal model.')
    identities = {identity: i for i, identity in enumerate(sorted({g[side] for g in training for side in ('home', 'away')}))}
    x = goal_design(training, identities)
    y = np.asarray([g[side + '_score'] for g in training for side in ('home', 'away')], dtype=float)
    age = np.asarray([(datetime.fromisoformat(cutoff) - datetime.fromisoformat(g['game_date'])).days for g in training])
    weights = np.repeat(.5 ** (age / 730), 2)
    fitted = PoissonRegressor(alpha=alpha, max_iter=500, tol=1e-7).fit(x, y, sample_weight=weights)
    rates = np.clip(fitted.predict(goal_design(fixtures, identities)).reshape(-1, 2), .05, 8.)
    home, away = rates[:, 0], rates[:, 1]
    # shortcut: Goals are independent Poisson counts; add score correlation only if forward validation supports it.
    values = np.column_stack((skellam.cdf(-1, home, away), skellam.pmf(0, home, away), skellam.sf(0, home, away)))
    assert np.isfinite(values).all() and (values >= 0).all()
    return values / values.sum(axis=1, keepdims=True)


def choose(validation_y, predictions):
    metrics = {name: scores(validation_y, values, CLASSES) for name, values in predictions.items()}
    selected = min(metrics, key=lambda name: (-metrics[name]['accuracy'], metrics[name]['log_loss'], name))
    return selected, metrics


def templates():
    models = {'prior': ('base', DummyClassifier(strategy='prior')), 'elo': ('base', EloClassifier(CLASSES))}
    for version in ('base', 'scoring'):
        for c in (.01, .1, 1.):
            models[f'{version}_logistic_C{c}'] = version, make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=2000))
    for leaves in (7, 15):
        models[f'scoring_histogram_{leaves}'] = 'scoring', HistGradientBoostingClassifier(
            max_iter=150, max_leaf_nodes=leaves, min_samples_leaf=25, l2_regularization=10,
            early_stopping=False, random_state=42)
    models['scoring_random_forest'] = 'scoring', RandomForestClassifier(
        n_estimators=250, max_depth=8, min_samples_leaf=10, n_jobs=1, random_state=42)
    models['scoring_extra_trees'] = 'scoring', ExtraTreesClassifier(
        n_estimators=250, max_depth=10, min_samples_leaf=10, n_jobs=1, random_state=42)
    return models


def evaluate(hub, competition):
    history, signature = hub.training_history('football', competition, hub.history('football', competition))
    today = datetime.now(timezone.utc).date().isoformat()
    history = [g for g in history if g['game_date'] < today]
    bundle = hub.model('football', competition)
    base, y, dates, _ = feature_rows(history, 'football')
    base, y = np.asarray(base), np.asarray(y)
    targets = [g for g in sorted(history, key=lambda g: (g['start_time_utc'], g['game_id']))
               if g['state'] == 'OFF' and g.get('model_eligible', True) and g.get('_model_target', True)]
    assert len(targets) == len(y) == len(base)
    extra = scoring_rows(history)
    assert len(extra) == len(base) and np.isfinite(extra).all()
    arrays = {'base': base, 'scoring': np.column_stack((base, extra)),
              'incumbent': np.asarray(feature_rows(history, 'football', bundle.get('feature_version', 'legacy_v1'))[0])}
    declared = templates()
    artifact = hub.directory('football', competition) / 'releases' / bundle['_release'] / 'model.joblib'
    assert hashlib.sha256(artifact.read_bytes()).hexdigest() == bundle['artifact_sha256']
    declared['incumbent'] = 'incumbent', joblib.load(artifact)
    boundaries = []
    for fraction in (.4, .53, .66, .8):
        day = dates[int(len(dates) * fraction)][:10]
        boundaries.append(next(i for i, value in enumerate(dates) if value[:10] == day))
    assert boundaries[0] >= 30 and all(b > a for a, b in zip(boundaries, boundaries[1:]))
    assert len(y) - boundaries[-1] >= 10
    names = list(declared) + ['goal_poisson_0.01', 'goal_poisson_0.1']
    validation = {name: [] for name in names}
    for first, last in zip(boundaries, boundaries[1:]):
        for name, (version, template) in declared.items():
            fitted = clone(template).fit(arrays[version][:first], y[:first])
            validation[name].append(aligned_prediction(fitted, arrays[version][first:last], False, CLASSES))
        for alpha in (.01, .1):
            validation[f'goal_poisson_{alpha}'].append(goal_probabilities(history, targets[first:last], dates[first][:10], alpha))
    validation = {name: np.concatenate(values) for name, values in validation.items()}
    validation_y = y[boundaries[0]:boundaries[-1]]
    # Exactly three declared blends; no search over the later test outcomes.
    validation['logistic_goal_blend'] = (validation['scoring_logistic_C0.1'] + validation['goal_poisson_0.1']) / 2
    validation['histogram_goal_blend'] = (validation['scoring_histogram_7'] + validation['goal_poisson_0.1']) / 2
    validation['incumbent_goal_blend'] = (validation['incumbent'] + validation['goal_poisson_0.1']) / 2
    selected, metrics = choose(validation_y, validation)
    cut = boundaries[-1]
    # Freeze the name before reading the later test labels for evaluation.
    test_predictions = {}
    required = {'incumbent', selected}
    blends = {'logistic_goal_blend': ('scoring_logistic_C0.1', 'goal_poisson_0.1'),
              'histogram_goal_blend': ('scoring_histogram_7', 'goal_poisson_0.1'),
              'incumbent_goal_blend': ('incumbent', 'goal_poisson_0.1')}
    if selected in blends:
        required.update(blends[selected])
    for name in required - set(blends):
        if name.startswith('goal_poisson_'):
            p = goal_probabilities(history, targets[cut:], dates[cut][:10], float(name.rsplit('_', 1)[1]))
        else:
            version, template = declared[name]
            fitted = clone(template).fit(arrays[version][:cut], y[:cut])
            p = aligned_prediction(fitted, arrays[version][cut:], False, CLASSES)
        test_predictions[name] = p
    if selected in blends:
        test_predictions[selected] = np.mean([test_predictions[name] for name in blends[selected]], axis=0)
    test = scores(y[cut:], test_predictions[selected], CLASSES)
    incumbent_test = scores(y[cut:], test_predictions['incumbent'], CLASSES)
    n, accuracy = len(y) - cut, test['accuracy']
    denominator = 1 + 1.96 ** 2 / n
    center = (accuracy + 1.96 ** 2 / (2 * n)) / denominator
    half = 1.96 * np.sqrt(accuracy * (1 - accuracy) / n + 1.96 ** 2 / (4 * n ** 2)) / denominator
    return {'competition': competition, 'name': dict(SPORTS['football']['competitions'])[competition],
            'eligible_matches': len(y), 'context_matches': len(history) - len(targets),
            'selected': selected, 'validation': metrics[selected], 'incumbent_validation': metrics['incumbent'],
            'validation_candidates': metrics, 'test': test, 'incumbent_test': incumbent_test,
            'test_matches': n, 'test_start': dates[cut], 'test_end': dates[-1],
            'accuracy_interval95': [float(max(0, center - half)), float(min(1, center + half))],
            'point_accuracy_above_65': accuracy > .65, 'lower_bound_above_65': bool(center - half > .65),
            'meets_existing_promotion_metrics': metrics[selected]['accuracy'] >= metrics['incumbent']['accuracy']
                and metrics[selected]['log_loss'] <= metrics['incumbent']['log_loss'],
            'context_signature': signature, 'source_version': bundle['version'],
            'test_used_for_selection': False, 'active_release_changed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, default=STUDY / 'sports')
    parser.add_argument('--output', type=Path, default=PROJECT / 'data/evaluations/football_accuracy_study.json')
    args = parser.parse_args()
    hub = SportsHub(args.data_root)
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'scope': 'Football only; 18 separate competition selections',
              'target': 'All eligible matches, 90-minute home win/draw/away win; no confidence filtering',
              'selection': 'Three expanding forward validation periods; maximize winner accuracy, log loss breaks ties',
              'note': 'Revisited historical evidence, not a fresh blind test. No active model or saved pick is changed.',
              'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'history_sha256': {code: hashlib.sha256((hub.directory('football', code) / 'history.json').read_bytes()).hexdigest()
                                 for code, _ in SPORTS['football']['competitions']}, 'competitions': []}
    with warnings.catch_warnings(), threadpool_limits(limits=1), ThreadPoolExecutor(max_workers=2) as pool:
        warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
        jobs = {pool.submit(evaluate, hub, competition): competition for competition, _ in SPORTS['football']['competitions']}
        for job in as_completed(jobs):
            competition = jobs[job]
            try:
                row = job.result()
            except (ValueError, RuntimeError, OSError, AssertionError) as exc:
                row = {'competition': competition, 'error': str(exc)}
            report['competitions'].append(row)
            atomic_json(report, args.output)
            print(competition, 'ERROR ' + row['error'] if 'error' in row else
                  f"{row['selected']}: validation {row['validation']['accuracy']:.1%}, later test {row['test']['accuracy']:.1%} / {row['test_matches']} matches", flush=True)
    assert len(report['competitions']) == 18 and not any('error' in row for row in report['competitions'])


if __name__ == '__main__':
    main()
