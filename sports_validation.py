"""Forward-time selection and release checks for the non-NHL models only."""

from itertools import combinations
import math

import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, clone
from sklearn.dummy import DummyClassifier
from scipy.optimize import minimize_scalar

from model_selection import candidates, fitting_data, predicted, scores

VALIDATION_VERSION = 'forward_accuracy_guard_v5'


def temperature_scale(values, temperature):
    logits = np.log(np.clip(values, 1e-15, 1.)) / temperature
    logits -= logits.max(axis=1, keepdims=True)
    values = np.exp(logits)
    return values / values.sum(axis=1, keepdims=True)


def fit_temperature(values, labels, classes):
    if len(labels) < 100:
        return 1.
    objective = lambda value: scores(labels, temperature_scale(values, value), classes)['log_loss']
    result = minimize_scalar(objective, bounds=(.5, 5.), method='bounded')
    return float(result.x) if result.success and objective(result.x) < objective(1.) else 1.


class EloClassifier(ClassifierMixin, BaseEstimator):
    def __init__(self, outcomes=('away', 'home')):
        self.outcomes = outcomes

    def fit(self, x, y):
        self.classes_ = np.asarray(self.outcomes)
        self.draw_rate_ = (sum(np.asarray(y) == 'draw') + 1) / (len(y) + len(self.classes_)) if 'draw' in self.classes_ else 0.
        return self

    def predict_proba(self, x):
        x = np.asarray(x)
        home = 1 / (1 + np.power(10., -np.clip(x[:, 0] + .0875 * x[:, 4], -20, 20)))
        values = {'home': (1 - self.draw_rate_) * home, 'away': (1 - self.draw_rate_) * (1 - home),
                  'draw': np.full(len(x), self.draw_rate_)}
        return np.column_stack([values[key] for key in self.classes_])


def aligned_prediction(model, x, symmetric, classes):
    raw = predicted(model, x, symmetric)
    values = np.full((len(raw), len(classes)), 1e-6)
    for i, key in enumerate(model.classes_):
        values[:, list(classes).index(key)] = raw[:, i]
    return values / values.sum(axis=1, keepdims=True)


class OutcomeEnsemble(ClassifierMixin, BaseEstimator):
    def __init__(self, estimators, outcomes):
        self.estimators = estimators
        self.outcomes = outcomes

    def fit(self, x, y):
        # Preserve outcome names: Elo needs the draw label, including in sparse folds.
        self.estimators_ = [clone(model).fit(x, y) for _, model in self.estimators]
        self.classes_ = np.asarray(self.outcomes)
        return self

    def predict_proba(self, x):
        return np.mean([aligned_prediction(model, x, False, self.classes_) for model in self.estimators_], axis=0)


class OutcomeClassifier(ClassifierMixin, BaseEstimator):
    def __init__(self, estimator, outcomes, temperature=1., symmetric=False):
        self.estimator = estimator
        self.outcomes = outcomes
        self.temperature = temperature
        self.symmetric = symmetric

    def __setstate__(self, state):
        state.setdefault('temperature', 1.)
        state.setdefault('symmetric', False)
        super().__setstate__(state)

    def fit(self, x, y):
        self.estimator_ = clone(self.estimator).fit(x, y)
        self.classes_ = np.asarray(self.outcomes)
        return self

    def predict_proba(self, x):
        values = aligned_prediction(self.estimator_, x, self.symmetric, self.classes_)
        return temperature_scale(values, self.temperature)


def select_sport_models(x, y, dates, *, symmetric=False, incumbent=None, incumbent_x=None, outcomes=None):
    x, y = np.asarray(x), np.asarray(y)
    classes = np.asarray(outcomes) if outcomes else np.unique(y)
    boundaries = []
    for fraction in (.4, .53, .66, .8):
        day = dates[int(len(dates) * fraction)][:10]
        boundaries.append(next(i for i, value in enumerate(dates) if value[:10] == day))
    if boundaries[0] < 30 or any(b <= a for a, b in zip(boundaries, boundaries[1:])) or len(y) - boundaries[-1] < 10:
        raise RuntimeError('Not enough distinct match days for forward validation and a later test.')
    declared = candidates()
    templates = dict(declared)
    templates.update(prior=DummyClassifier(strategy='prior'), elo=EloClassifier(tuple(classes)))
    validation = {name: [] for name in templates}
    incumbent_p, folds = [], []
    for first, last in zip(boundaries, boundaries[1:]):
        if len(set(y[:first])) < 2:
            raise RuntimeError('Earlier training must contain multiple outcomes before forward validation.')
        tx, ty = fitting_data(x[:first], y[:first], symmetric)
        for name, template in templates.items():
            fitted = clone(template).fit(tx, ty)
            validation[name].append(aligned_prediction(fitted, x[first:last], symmetric, classes))
        if incumbent is not None:
            ix, iy = fitting_data(incumbent_x[:first], y[:first], symmetric)
            fitted = clone(incumbent).fit(ix, iy)
            incumbent_p.append(aligned_prediction(fitted, incumbent_x[first:last], symmetric, classes))
        folds.append({'training_games': first, 'validation_games': last - first,
                      'validation_start': dates[first], 'validation_end': dates[last - 1]})
    validation = {name: np.concatenate(values) for name, values in validation.items()}
    validation_y = y[boundaries[0]:boundaries[-1]]
    configurations = []
    for size in range(1, len(declared) + 1):
        for group in combinations([name for name, _ in declared], size):
            configurations.append({'members': list(group),
                                   'validation': scores(validation_y, np.mean([validation[name] for name in group], axis=0), classes)})
    # Baselines can temper the learned ensemble's confidence on sparse competitions.
    learned = min(configurations, key=lambda row: (row['validation']['log_loss'], len(row['members']), row['members']))
    for baseline in ('prior', 'elo'):
        members = learned['members'] + [baseline]
        configurations.append({'members': members,
                               'validation': scores(validation_y, np.mean([validation[name] for name in members], axis=0), classes)})
    baselines = {name: scores(validation_y, validation[name], classes) for name in ('prior', 'elo')}
    choices = configurations + [{'members': [name], 'validation': value} for name, value in baselines.items()]
    incumbent_validation = scores(validation_y, np.concatenate(incumbent_p), classes) if incumbent_p else None
    incumbent_loss = incumbent_validation['log_loss'] if incumbent_validation else None
    loss_limit = min(value['log_loss'] for value in baselines.values())
    if incumbent_loss is not None:
        loss_limit = min(loss_limit, incumbent_loss)
    eligible = [row for row in choices if row['validation']['log_loss'] <= loss_limit + 1e-9]
    # Preserve the probability guard while selecting for the requested winner accuracy.
    best = (min(eligible, key=lambda row: (-row['validation']['accuracy'], row['validation']['log_loss'],
                                          len(row['members']), row['members'])) if eligible else
            min(choices, key=lambda row: (row['validation']['log_loss'], len(row['members']), row['members'])))
    selected = best['members']
    raw_validation = np.mean([validation[name] for name in selected], axis=0)
    calibrated, offset = [], 0
    for fold in folds:
        count = fold['validation_games']
        temperature = fit_temperature(raw_validation[:offset], validation_y[:offset], classes)
        calibrated.append(temperature_scale(raw_validation[offset:offset + count], temperature))
        offset += count
    calibrated_loss = scores(validation_y, np.concatenate(calibrated), classes)['log_loss']
    apply_calibration = calibrated_loss < best['validation']['log_loss'] - 1e-9
    temperature = fit_temperature(raw_validation, validation_y, classes) if apply_calibration else 1.
    calibration = {'accepted': apply_calibration, 'temperature': temperature,
                   'raw_validation_log_loss': best['validation']['log_loss'], 'crossfit_validation_log_loss': calibrated_loss,
                   'note': 'Each validation period uses a calibrator fitted only on earlier out-of-fold predictions; at least 100 earlier observations are required.'}
    selected_loss = calibrated_loss if apply_calibration else best['validation']['log_loss']
    # The later test is reported only after selection and the promotion comparison are frozen.
    cut = boundaries[-1]
    tx, ty = fitting_data(x[:cut], y[:cut], symmetric)
    test = {name: aligned_prediction(clone(template).fit(tx, ty), x[cut:], symmetric, classes)
            for name, template in templates.items()}
    for row in configurations:
        row['test'] = scores(y[cut:], np.mean([test[name] for name in row['members']], axis=0), classes)
    selected_p = temperature_scale(np.mean([test[name] for name in selected], axis=0), temperature)
    estimator = (clone(templates[selected[0]]) if len(selected) == 1 else OutcomeEnsemble(
        estimators=[(name, clone(templates[name])) for name in selected], outcomes=tuple(classes)))
    report = {'selection_metric': 'forward_validation_accuracy_with_log_loss_guard', 'selected_members': selected,
              'selected_validation_log_loss': selected_loss, 'calibration': calibration,
              'selected_validation_accuracy': best['validation']['accuracy'],
              'incumbent_validation_accuracy': incumbent_validation['accuracy'] if incumbent_validation else None,
              'incumbent_validation_log_loss': incumbent_loss, 'validation_folds': folds,
              'incumbent_comparison': 'Incumbent configuration refitted on the same earlier folds and corrected outcome cohort.',
              'test_did_not_select_model': True,
              'individual_models': [{'model': name, 'validation': scores(validation_y, validation[name], classes)} for name, _ in declared],
              'configurations': configurations, 'individual_count': len(declared),
              'ensemble_count': len(configurations) - len(declared),
              'selected_test': scores(y[cut:], selected_p, classes),
              'baseline_test': scores(y[cut:], test['prior'], classes),
              'elo_test': scores(y[cut:], test['elo'], classes), 'baseline_validation': baselines,
              'training_games': boundaries[0], 'validation_games': cut - boundaries[0], 'test_games': len(y) - cut,
              'validation_start': dates[boundaries[0]], 'test_start': dates[cut],
              'class_test': {key: {'actual': int(sum(y[cut:] == key)),
                                   'predicted': int(sum(classes[selected_p.argmax(axis=1)] == key)),
                                   'correct': int(sum((y[cut:] == key) & (classes[selected_p.argmax(axis=1)] == key)))} for key in classes},
              'note': 'Selected on three expanding forward validation periods; later test outcomes do not select or promote. Historical results are not fresh prospective evidence.'}
    if incumbent is not None:
        ix, iy = fitting_data(incumbent_x[:cut], y[:cut], symmetric)
        incumbent_test = aligned_prediction(clone(incumbent).fit(ix, iy), incumbent_x[cut:], symmetric, classes)
        report['incumbent_test'] = scores(y[cut:], incumbent_test, classes)
        report['incumbent_class_test'] = {key: {'actual': int(sum(y[cut:] == key)),
            'predicted': int(sum(classes[incumbent_test.argmax(axis=1)] == key)),
            'correct': int(sum((y[cut:] == key) & (classes[incumbent_test.argmax(axis=1)] == key)))} for key in classes}
    return OutcomeClassifier(estimator, tuple(classes), temperature, symmetric), report


def promotion_decision(bundle, incumbent=None):
    comparison = bundle.get('comparison', {})
    loss = comparison.get('selected_validation_log_loss')
    reasons = []
    if loss is None or not np.isfinite(loss):
        reasons.append('Missing or invalid forward validation evidence.')
    if len(comparison.get('validation_folds', [])) < 3:
        reasons.append('Three forward validation periods are required.')
    baseline_losses = [v['log_loss'] for v in comparison.get('baseline_validation', {}).values()]
    if len(baseline_losses) < 2 or any(not np.isfinite(v) for v in baseline_losses):
        reasons.append('Constant-prior and Elo validation baselines are required.')
    elif loss is not None and loss > min(baseline_losses) + 1e-9:
        reasons.append('Candidate is worse than the best validation baseline.')
    if incumbent:
        old_loss = comparison.get('incumbent_validation_log_loss')
        if old_loss is None or not np.isfinite(old_loss) or loss is None or loss > old_loss + 1e-9:
            reasons.append('Candidate did not match or improve the incumbent configuration on shared validation folds.')
        if bundle['trained_through'] < incumbent['trained_through']:
            reasons.append('Candidate training cutoff is older than the incumbent.')
        if bundle.get('validation_version') in ('forward_accuracy_blend_v4', VALIDATION_VERSION):
            accuracy, old_accuracy = comparison.get('selected_validation_accuracy'), comparison.get('incumbent_validation_accuracy')
            if any(value is None or not np.isfinite(value) or not 0 <= value <= 1 for value in (accuracy, old_accuracy)):
                reasons.append('Matched forward-validation winner accuracy is required.')
            elif accuracy < old_accuracy - 1e-12:
                reasons.append('Candidate reduces winner accuracy on the shared forward-validation cohort.')
    return {'accepted': not reasons, 'reasons': reasons,
            'validation_log_loss': loss, 'incumbent_validation_log_loss': comparison.get('incumbent_validation_log_loss'),
            'test_used_for_promotion': False}


def prediction_metrics(records):
    scored = [(pick, result) for pick, result in records if result in ('home', 'away', 'draw')]
    n = len(scored)
    correct = sum(pick['winner'] == result for pick, result in scored)
    accuracy = correct / n if n else None
    interval = None
    if n:
        denominator = 1 + 1.96 ** 2 / n
        center = (accuracy + 1.96 ** 2 / (2 * n)) / denominator
        half = 1.96 * math.sqrt(accuracy * (1 - accuracy) / n + 1.96 ** 2 / (4 * n ** 2)) / denominator
        interval = [max(0., center - half), min(1., center + half)]
    losses, bins, baselines = [], [], {}
    for pick, result in scored:
        probabilities = [pick.get(side + '_probability') for side in ('away', 'home')]
        if any(value is None or not math.isfinite(value) for value in probabilities):
            continue
        confidence = pick.get(pick['winner'] + '_probability', 0)
        loss = -math.log(max(1e-15, pick.get(result + '_probability', 0)))
        losses.append(loss)
        bins.append((confidence, pick['winner'] == result))
        for name, values in pick.get('baselines', {}).items():
            entry = baselines.setdefault(name, {'scored': 0, 'correct': 0, 'log_loss_total': 0., 'model_log_loss_total': 0.})
            entry['scored'] += 1
            entry['correct'] += max(values, key=values.get) == result
            entry['log_loss_total'] -= math.log(max(1e-15, values.get(result, 0)))
            entry['model_log_loss_total'] += loss
    for entry in baselines.values():
        entry['accuracy'] = entry['correct'] / entry['scored']
        entry['log_loss'] = entry.pop('log_loss_total') / entry['scored']
        entry['paired_model_log_loss'] = entry.pop('model_log_loss_total') / entry['scored']
    reliability = []
    for low, high in ((0., .5), (.5, .6), (.6, .7), (.7, .8), (.8, .9), (.9, 1.000001)):
        values = [value for value in bins if low <= value[0] < high]
        if values:
            reliability.append({'low': low, 'high': min(1., high), 'scored': len(values),
                                'mean_confidence': sum(value[0] for value in values) / len(values),
                                'accuracy': sum(value[1] for value in values) / len(values)})
    return {'scored': n, 'correct': correct, 'accuracy': accuracy, 'accuracy_interval95': interval,
            'log_loss': sum(losses) / len(losses) if losses else None, 'probability_scored': len(losses),
            'baselines': baselines, 'confidence_bins': reliability,
            'draws': {'actual': sum(result == 'draw' for _, result in scored),
                      'predicted': sum(pick['winner'] == 'draw' for pick, _ in scored),
                      'correct': sum(result == 'draw' and pick['winner'] == 'draw' for pick, result in scored)}}
