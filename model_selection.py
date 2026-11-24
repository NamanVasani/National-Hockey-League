"""Select individual models and equal-weight ensembles on earlier validation only."""

from itertools import combinations
import warnings

import numpy as np
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import GradientBoostingClassifier, HistGradientBoostingClassifier, VotingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


def candidates():
    models = [(f'logistic_C{c}', make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=2000)))
              for c in (.01, .1, 1.)]
    models += [(f'boosting_depth{depth}', GradientBoostingClassifier(n_estimators=100, max_depth=depth,
                learning_rate=.05, min_samples_leaf=15, random_state=42)) for depth in (2, 3)]
    models += [(f'histogram_leaves{leaves}', HistGradientBoostingClassifier(max_iter=100,
                max_leaf_nodes=leaves, min_samples_leaf=25, l2_regularization=5,
                early_stopping=False, random_state=42)) for leaves in (7, 15)]
    return models


def fitting_data(x, y, symmetric=False):
    x, y = np.asarray(x), np.asarray(y)
    if symmetric:
        if not set(y).issubset({'home', 'away'}):
            raise ValueError('Individual-sport training requires a verified winner for every match.')
        y_swapped = np.where(y == 'home', 'away', 'home')
        return np.concatenate([x, -x]), np.concatenate([y, y_swapped])
    return x, y


def predicted(model, x, symmetric=False):
    x = np.asarray(x)
    if not np.isfinite(x).all():
        raise ValueError('Prediction features must be finite.')
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
        values = model.predict_proba(x)
        if symmetric:
            values = (values + model.predict_proba(-x)[:, ::-1]) / 2
    if not np.isfinite(values).all() or (values < 0).any() or not np.allclose(values.sum(axis=1), 1):
        raise ValueError('Model returned invalid probabilities.')
    return values


def scores(y, p, classes):
    encoded = (np.asarray(y)[:, None] == np.asarray(classes)[None, :]).astype(float)
    winners = (p[:, 1] >= .5).astype(int) if np.array_equal(classes, [0, 1]) else np.asarray(classes)[p.argmax(axis=1)]
    return {'accuracy': float(accuracy_score(y, winners)),
            'log_loss': float(log_loss(y, p, labels=classes)),
            'brier_multiclass': float(np.mean(np.sum((p - encoded) ** 2, axis=1)))}


def select_models(x_train, y_train, x_validation, y_validation, x_test, y_test, *, symmetric=False, incumbent=None):
    """Freeze selection before evaluating any candidate on the later test period."""
    arrays = [np.asarray(x) for x in (x_train, x_validation, x_test)]
    labels = [np.asarray(y) for y in (y_train, y_validation, y_test)]
    if any(not len(x) or not np.isfinite(x).all() for x in arrays):
        raise ValueError('Training, validation and test each require finite observations.')
    classes = np.unique(labels[0])
    if len(classes) < 2 or any(not set(y).issubset(set(classes)) for y in labels[1:]):
        raise ValueError('Earlier training history must contain every evaluated outcome.')
    train_x, train_y = fitting_data(arrays[0], labels[0], symmetric)
    declared = candidates()
    validation, training, individual = [], [], []
    for name, template in declared:
        model = clone(template).fit(train_x, train_y)
        validation.append(predicted(model, arrays[1], symmetric))
        training.append(predicted(model, arrays[0], symmetric))
        individual.append({'model': name, 'training': scores(labels[0], training[-1], classes),
                           'validation': scores(labels[1], validation[-1], classes)})
    configurations = []
    for size in range(1, len(declared) + 1):
        for members in combinations(range(len(declared)), size):
            p = np.mean([validation[i] for i in members], axis=0)
            configurations.append({'members': [declared[i][0] for i in members],
                                   'indices': members, 'validation': scores(labels[1], p, classes)})
    # A constant prior is an honest fallback if none of the learned configurations improves it.
    prior = DummyClassifier(strategy='prior').fit(train_x, train_y)
    prior_loss = scores(labels[1], predicted(prior, arrays[1], symmetric), classes)['log_loss']
    best = min(configurations, key=lambda item: (item['validation']['log_loss'], len(item['members']), item['members']))
    selected = tuple(best['members']) if best['validation']['log_loss'] < prior_loss else ('prior',)
    selected_loss = min(best['validation']['log_loss'], prior_loss)
    guard = None
    if incumbent is not None:
        reference = clone(incumbent).fit(train_x, train_y)
        reference_score = scores(labels[1], predicted(reference, arrays[1], symmetric), classes)
        candidate_score = (best['validation'] if selected != ('prior',) else
                           scores(labels[1], predicted(prior, arrays[1], symmetric), classes))
        checks = {'accuracy': candidate_score['accuracy'] >= reference_score['accuracy'],
                  **{key: candidate_score[key] <= reference_score[key] + 1e-12
                     for key in ('log_loss', 'brier_multiclass')}}
        guard = {'accepted': bool(all(checks.values())), 'checks': checks,
                 'candidate_validation': candidate_score, 'incumbent_validation': reference_score,
                 'test_used_for_selection': False}
        if not guard['accepted']:
            selected, selected_loss = ('incumbent',), reference_score['log_loss']
    # Test predictions are computed only after the selected member names are fixed.
    refit_x, refit_y = fitting_data(np.concatenate(arrays[:2]), np.concatenate(labels[:2]), symmetric)
    tests = []
    for _, template in declared:
        model = clone(template).fit(refit_x, refit_y)
        tests.append(predicted(model, arrays[2], symmetric))
    refit_prior = DummyClassifier(strategy='prior').fit(refit_x, refit_y)
    baseline_test = scores(labels[2], predicted(refit_prior, arrays[2], symmetric), classes)
    for item in configurations:
        item['test'] = scores(labels[2], np.mean([tests[i] for i in item.pop('indices')], axis=0), classes)
    if selected == ('incumbent',):
        refit = clone(incumbent).fit(refit_x, refit_y)
        selected_test = scores(labels[2], predicted(refit, arrays[2], symmetric), classes)
    else:
        selected_test = baseline_test if selected == ('prior',) else next(item['test'] for item in configurations if tuple(item['members']) == selected)
    templates = dict(declared)
    if selected == ('incumbent',):
        estimator = clone(incumbent)
    elif selected == ('prior',):
        estimator = DummyClassifier(strategy='prior')
    elif len(selected) == 1:
        estimator = clone(templates[selected[0]])
    else:
        estimator = VotingClassifier(estimators=[(name.replace('.', '_'), clone(templates[name]))
                                     for name in selected], voting='soft', n_jobs=1)
    report = {'selection_metric': 'earlier_validation_log_loss', 'selected_members': list(selected),
              'selected_validation_log_loss': selected_loss, 'test_did_not_select_model': True,
              'individual_models': individual, 'configurations': configurations,
              'individual_count': len(declared), 'ensemble_count': len(configurations) - len(declared),
              'selected_test': selected_test, 'baseline_test': baseline_test,
              'training_games': len(arrays[0]), 'validation_games': len(arrays[1]), 'test_games': len(arrays[2]),
              'note': 'Chronological historical comparisons; selected on earlier validation, not test outcomes. Repeated historical inspection is not fresh prospective evidence.'}
    if guard is not None:
        report['incumbent_guard'] = guard
    return estimator, report
