"""Search the <=65% non-NHL competitions in isolation using earlier validation only."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
from itertools import combinations
import json
from pathlib import Path
import shutil
from unittest.mock import patch
import warnings

import numpy as np
from sklearn.base import clone
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.kernel_approximation import RBFSampler
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from model_selection import candidates, fitting_data, scores
from sports import SPORTS, SportsHub
from sports_validation import EloClassifier, OutcomeClassifier, OutcomeEnsemble, aligned_prediction, fit_temperature, temperature_scale
from update_data import atomic_json

PROJECT = Path(__file__).resolve().parent


def accuracy_candidates():
    models = candidates()
    for depth in (10, None):
        models.append((f'extra_trees_depth{depth}', ExtraTreesClassifier(
            n_estimators=250, max_depth=depth, min_samples_leaf=10, n_jobs=1, random_state=42)))
    for depth in (8, None):
        models.append((f'random_forest_depth{depth}', RandomForestClassifier(
            n_estimators=250, max_depth=depth, min_samples_leaf=10, n_jobs=1, random_state=42)))
    for leaves in (7, 31):
        models.append((f'histogram_300_leaves{leaves}', HistGradientBoostingClassifier(
            max_iter=300, max_leaf_nodes=leaves, min_samples_leaf=25, l2_regularization=10,
            early_stopping=False, random_state=42)))
    for count in (15, 45):
        models.append((f'neighbors_{count}', make_pipeline(StandardScaler(), KNeighborsClassifier(
            n_neighbors=count, weights='distance', n_jobs=1))))
    for gamma in (.1, 1.):
        models.append((f'rbf_logistic_gamma{gamma}', make_pipeline(StandardScaler(),
            RBFSampler(gamma=gamma, n_components=256, random_state=42), LogisticRegression(C=1., max_iter=2000))))
    for layers in ((32,), (64, 32)):
        models.append(('mlp_' + '_'.join(map(str, layers)), make_pipeline(StandardScaler(), MLPClassifier(
            hidden_layer_sizes=layers, alpha=1., max_iter=300, early_stopping=False, random_state=42))))
    models += [('linear_discriminant', make_pipeline(StandardScaler(), LinearDiscriminantAnalysis(solver='lsqr', shrinkage='auto'))),
               ('gaussian_naive_bayes', make_pipeline(StandardScaler(), GaussianNB()))]
    return models


def select_accuracy_models(x, y, dates, *, symmetric=False, incumbent=None, incumbent_x=None, outcomes=None):
    x, y = np.asarray(x), np.asarray(y)
    classes = np.asarray(outcomes) if outcomes else np.unique(y)
    if len(x) != len(y) or len(dates) != len(y) or not np.isfinite(x).all():
        raise ValueError('Finite, aligned historical observations are required.')
    if list(dates) != sorted(dates):
        raise ValueError('Historical observations must be chronological.')
    boundaries = []
    for fraction in (.4, .53, .66, .8):
        day = dates[int(len(dates) * fraction)][:10]
        boundaries.append(next(i for i, value in enumerate(dates) if value[:10] == day))
    if boundaries[0] < 45 or any(b <= a for a, b in zip(boundaries, boundaries[1:])) or len(y) - boundaries[-1] < 10:
        raise RuntimeError('Insufficient history for this model search and a later test.')
    templates = dict(accuracy_candidates())
    templates.update(prior=DummyClassifier(strategy='prior'), elo=EloClassifier(tuple(classes)))
    validation = {name: [] for name in templates}
    old_predictions, folds = [], []
    for first, last in zip(boundaries, boundaries[1:]):
        tx, ty = fitting_data(x[:first], y[:first], symmetric)
        for name, template in templates.items():
            fitted = clone(template).fit(tx, ty)
            validation[name].append(aligned_prediction(fitted, x[first:last], symmetric, classes))
        if incumbent is not None:
            ix, iy = fitting_data(incumbent_x[:first], y[:first], symmetric)
            old_predictions.append(aligned_prediction(clone(incumbent).fit(ix, iy), incumbent_x[first:last], symmetric, classes))
        folds.append({'training_games': first, 'validation_games': last-first,
                      'validation_start': dates[first], 'validation_end': dates[last-1]})
    validation = {name: np.concatenate(values) for name, values in validation.items()}
    vy = y[boundaries[0]:boundaries[-1]]
    metrics = {name: scores(vy, p, classes) for name, p in validation.items()}
    rank = lambda name: (-metrics[name]['accuracy'], metrics[name]['log_loss'], name)
    # Declare the blend rule before the later test: equal pairs of the top three learned candidates.
    learned = sorted((name for name in templates if name not in ('prior', 'elo')), key=rank)[:3]
    members = {name: [name] for name in templates}
    for pair in combinations(learned, 2):
        name = ' + '.join(pair)
        members[name] = list(pair)
        validation[name] = np.mean([validation[key] for key in pair], axis=0)
        metrics[name] = scores(vy, validation[name], classes)
    calibrations = {}
    for name, raw in validation.items():
        calibrated, offset = [], 0
        for fold in folds:
            count = fold['validation_games']
            temperature = fit_temperature(raw[:offset], vy[:offset], classes)
            calibrated.append(temperature_scale(raw[offset:offset+count], temperature))
            offset += count
        crossfit = scores(vy, np.concatenate(calibrated), classes)
        accepted = crossfit['log_loss'] < metrics[name]['log_loss'] - 1e-9
        calibrations[name] = {'accepted': accepted,
                              'temperature': fit_temperature(raw, vy, classes) if accepted else 1.,
                              'raw_validation_log_loss': metrics[name]['log_loss'],
                              'crossfit_validation_log_loss': crossfit['log_loss']}
        if accepted:
            metrics[name] = crossfit
    old = scores(vy, np.concatenate(old_predictions), classes) if old_predictions else None
    highest = min(metrics, key=rank)
    if old and (-old['accuracy'], old['log_loss']) <= (-metrics[highest]['accuracy'], metrics[highest]['log_loss']):
        highest = 'incumbent'
    limit = min(metrics[name]['log_loss'] for name in ('prior', 'elo'))
    if old:
        limit = min(limit, old['log_loss'])
    eligible = [name for name in metrics if metrics[name]['log_loss'] <= limit + 1e-9
                and (old is None or metrics[name]['accuracy'] >= old['accuracy'] - 1e-12)]
    selected = min(eligible, key=rank) if eligible else min(metrics, key=rank)
    cut = boundaries[-1]
    # Freeze both finalist names and deployment eligibility before evaluating later labels.
    required = {'prior', 'elo'} | set(members[selected])
    if highest != 'incumbent':
        required.update(members[highest])
    tx, ty = fitting_data(x[:cut], y[:cut], symmetric)
    test = {name: aligned_prediction(clone(templates[name]).fit(tx, ty), x[cut:], symmetric, classes) for name in required}
    p = temperature_scale(np.mean([test[name] for name in members[selected]], axis=0), calibrations[selected]['temperature'])
    selected_test = scores(y[cut:], p, classes)
    old_test, old_class = None, None
    if incumbent is not None:
        ix, iy = fitting_data(incumbent_x[:cut], y[:cut], symmetric)
        old_p = aligned_prediction(clone(incumbent).fit(ix, iy), incumbent_x[cut:], symmetric, classes)
        old_test = scores(y[cut:], old_p, classes)
        old_class = class_scores(y[cut:], old_p, classes)
    highest_test = old_test if highest == 'incumbent' else scores(
        y[cut:], temperature_scale(np.mean([test[name] for name in members[highest]], axis=0), calibrations[highest]['temperature']), classes)
    estimator = clone(templates[selected]) if len(members[selected]) == 1 else OutcomeEnsemble(
        [(name, clone(templates[name])) for name in members[selected]], tuple(classes))
    configurations = [{'members': members[name], 'validation': value,
                       'test': selected_test if name == selected else highest_test if name == highest else None}
                      for name, value in sorted(metrics.items(), key=lambda item: rank(item[0]))]
    report = {'selection_metric': 'forward_validation_accuracy_research', 'selected_members': members[selected],
              'selected_validation_log_loss': metrics[selected]['log_loss'],
              'selected_validation_accuracy': metrics[selected]['accuracy'],
              'incumbent_validation_log_loss': old['log_loss'] if old else None,
              'incumbent_validation_accuracy': old['accuracy'] if old else None,
              'validation_folds': folds, 'baseline_validation': {name: metrics[name] for name in ('prior', 'elo')},
              'selected_test': selected_test, 'incumbent_test': old_test, 'incumbent_class_test': old_class,
              'baseline_test': scores(y[cut:], test['prior'], classes), 'elo_test': scores(y[cut:], test['elo'], classes),
              'class_test': class_scores(y[cut:], p, classes), 'configurations': configurations,
              'individual_count': len(templates), 'ensemble_count': len(metrics)-len(templates),
              'individual_models': [{'model': name, 'validation': metrics[name]} for name in templates],
              'training_games': boundaries[0], 'validation_games': cut-boundaries[0], 'test_games': len(y)-cut,
              'validation_start': dates[boundaries[0]], 'test_start': dates[cut], 'test_did_not_select_model': True,
              'calibration': calibrations[selected], 'configuration_scores_calibrated': True,
              'accuracy_search': {'highest_validation_model': highest,
                                  'highest_validation': old if highest == 'incumbent' else metrics[highest],
                                  'highest_later_test': highest_test, 'deployment_eligible': bool(eligible),
                                  'candidates_evaluated': len(metrics) + int(old is not None)},
              'note': 'Selected on three earlier forward validation periods. Only frozen finalists and baselines were evaluated later. Revisited history is not fresh prospective evidence.'}
    return OutcomeClassifier(estimator, tuple(classes), calibrations[selected]['temperature'], symmetric), report


def class_scores(y, p, classes):
    picked = classes[p.argmax(axis=1)]
    return {key: {'actual': int(sum(y == key)), 'predicted': int(sum(picked == key)),
                  'correct': int(sum((y == key) & (picked == key)))} for key in classes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=PROJECT / 'data/operations/accuracy_search_20261026')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    source, staging = SportsHub(), SportsHub(args.output / 'trial')
    targets = {}
    for sport, config in SPORTS.items():
        if sport == 'nhl':
            continue
        for competition, _ in config['competitions']:
            origin, target = source.directory(sport, competition), staging.directory(sport, competition)
            target.mkdir(parents=True, exist_ok=True)
            for name in ('history.json', 'coverage.json'):
                if (origin / name).exists():
                    shutil.copyfile(origin / name, target / name)
            bundle = source.model(sport, competition)
            if bundle['report']['test_accuracy'] > .65:
                continue
            release = target / 'releases' / bundle['_release']
            if not release.exists():
                shutil.copytree(origin / 'releases' / bundle['_release'], release)
            assert hashlib.sha256((release / 'model.joblib').read_bytes()).hexdigest() == bundle['artifact_sha256']
            atomic_json({'release': bundle['_release']}, target / 'active.json')
            targets[(sport, competition)] = bundle
    report = {'created_at': datetime.now(timezone.utc).isoformat(), 'scope': 'Current non-NHL models at or below 65%; isolated search',
              'code_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'models': []}

    def fit(item):
        sport, competition = item
        bundle = staging.fit(sport, competition)
        comparison = bundle['comparison']
        return {'sport': sport, 'competition': competition, 'source_version': targets[item]['version'],
                'candidate_version': bundle['version'], 'active_candidate_release': staging.model(sport, competition)['_release'],
                'selected_model': bundle['name'], 'promotion': bundle['promotion'],
                'validation_accuracy': comparison['selected_validation_accuracy'],
                'incumbent_validation_accuracy': comparison['incumbent_validation_accuracy'],
                'later_test': comparison['selected_test'], 'incumbent_later_test': comparison['incumbent_test'],
                'test_games': comparison['test_games'], 'search': comparison['accuracy_search']}

    warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
    with threadpool_limits(limits=1), patch('sports.select_sport_models', side_effect=select_accuracy_models), ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {pool.submit(fit, item): item for item in targets}
        for job in as_completed(jobs):
            sport, competition = jobs[job]
            try:
                row = job.result()
            except Exception as exc:
                row = {'sport': sport, 'competition': competition, 'error': str(exc)}
            report['models'].append(row)
            atomic_json(report, args.output / 'results.json')
            print(sport, competition, row.get('error') or
                  f"best {row['search']['highest_validation_model']}: validation {row['search']['highest_validation']['accuracy']:.2%}; "
                  f"later {row['search']['highest_later_test']['accuracy']:.2%}; deployable choice {row['selected_model']}", flush=True)
    assert len(report['models']) == len(targets) and not any('error' in row for row in report['models'])
    for (sport, competition), old in targets.items():
        assert source.model(sport, competition)['version'] == old['version'], 'Concurrent source change; rerun before promotion.'
    print(len(targets), 'competitions compared; source releases and frozen picks unchanged.', flush=True)


if __name__ == '__main__':
    main()
