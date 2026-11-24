"""Isolated NHL score research; never activate a release or edit saved forecasts."""
from datetime import datetime, timezone
import json

import numpy as np
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor, Ridge
from sklearn.multioutput import MultiOutputRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_features import FEATURE_NAMES, MIN_SAMPLES, final_scores, score_day, score_features
from goal_performance import metrics, nhl_rate_metrics, nhl_joint_metrics, score_quality
from goal_prediction import GoalPrediction, baseline, eligible, estimate
from update_data import PROJECT_DIR, atomic_json, current_season

OUTPUT = PROJECT_DIR / 'data/evaluations/goal_score_research.json'


def candidates(incumbent):
    def linear(model):
        return make_pipeline(SimpleImputer(strategy='median', add_indicator=True, keep_empty_features=True),
                             StandardScaler(), model)
    all_features = np.arange(len(FEATURE_NAMES))
    form = np.array([i for i, name in enumerate(FEATURE_NAMES)
                     if i < 10 or any(part in name for part in ('weighted_goals', 'venue_goals', 'elo'))])
    stable = np.array([i for i, name in enumerate(FEATURE_NAMES)
                       if not any(name.endswith('_' + stat) for stat in ('hits', 'blocked', 'giveaways', 'takeaways'))])
    # Each tuple declares estimator, input columns, training days and weight half-life.
    return {
        'incumbent': (incumbent, all_features, None, None),
        'recent_attack_defence': (None, all_features, None, None),
        'ridge_recent_four_years': (linear(Ridge(alpha=10)), all_features, 1461, None),
        'ridge_two_year_half_life': (linear(Ridge(alpha=10)), all_features, None, 730),
        'poisson': (linear(MultiOutputRegressor(PoissonRegressor(alpha=1, max_iter=1000))), all_features, None, None),
        'poisson_two_year_half_life': (linear(MultiOutputRegressor(PoissonRegressor(alpha=1, max_iter=1000))), all_features, None, 730),
        'poisson_boosting': (MultiOutputRegressor(HistGradientBoostingRegressor(loss='poisson',
            max_iter=80, max_leaf_nodes=15, min_samples_leaf=50, l2_regularization=10,
            early_stopping=False, random_state=42)), all_features, None, None),
        'form_and_elo_ridge': (linear(Ridge(alpha=10)), form, None, None),
        'ridge_without_changed_statistics': (linear(Ridge(alpha=10)), stable, None, None),
    }


def fit_predict(spec, values, actual, days, training, testing):
    template, columns, window, half_life = spec
    if not training.any() or not testing.any() or days[training].max() >= days[testing].min():
        raise ValueError('Every training observation must precede the evaluated period.')
    if template is None:
        return baseline(values[testing])
    cutoff = days[testing].min()
    if window is not None:
        training = training & ((cutoff - days).astype(int) <= window)
    if training.sum() < 100:
        raise ValueError('Need at least 100 supported training matches.')
    model = clone(template)
    options = {}
    if half_life is not None:
        weights = .5 ** ((cutoff - days[training]).astype(int) / half_life)
        name = model.steps[-1][0] + '__sample_weight' if hasattr(model, 'steps') else 'sample_weight'
        options[name] = weights
    model.fit(values[training][:, columns], actual[training], **options)
    return estimate(model, values[testing][:, columns])


def scorecard(actual, expected):
    score = final_scores(expected, 'nhl')
    result = metrics(actual, score, 1)
    result['mean_estimate_mae'] = float(abs(actual - expected).mean())
    result.update(nhl_rate_metrics(actual, expected))
    result.update(nhl_joint_metrics(actual, expected, score))
    result['three_two_pair_rate'] = float(np.isin(score, [2, 3]).all(axis=1).mean())
    return result


def choose(actual, predictions, days=None):
    reports = {name: scorecard(actual, expected) for name, expected in predictions.items()}
    reference = reports['incumbent']
    qualifying = [name for name, report in reports.items() if score_quality(report, reference)['accepted']]
    name = min(qualifying, key=lambda key: (-reports[key]['exact_match_accuracy'], reports[key]['mae'], key))
    prior = (final_scores(predictions['incumbent'], 'nhl') == actual).all(axis=1)
    differences = np.array([(final_scores(expected, 'nhl') == actual).all(axis=1).astype(int) - prior
                            for expected in predictions.values()])
    # Calendar-week clusters preserve within-game and nearby-date dependence.
    groups = np.arange(len(actual)) if days is None else np.asarray(days, dtype='datetime64[D]').astype(int) // 7
    unique, inverse = np.unique(groups, return_inverse=True)
    counts = np.bincount(inverse)
    totals = np.array([np.bincount(inverse, weights=row) for row in differences])
    rng = np.random.default_rng(42)
    bootstrap = []
    for _ in range(2000):
        sampled = rng.integers(len(unique), size=len(unique))
        bootstrap.append(totals[:, sampled].sum(axis=1) / counts[sampled].sum())
    bootstrap = np.asarray(bootstrap)
    alpha = .05 / max(1, len(predictions) - 1)
    adjusted = np.quantile(bootstrap, [alpha / 2, 1 - alpha / 2], axis=0).T
    index = list(predictions).index(name)
    interval = np.quantile(bootstrap[:, index], [.025, .975]).tolist()
    sensitivity = {}
    for allowance in (0., .005, .01):
        allowed = [key for key, report in reports.items()
                   if report['exact_match_accuracy'] >= reference['exact_match_accuracy'] and
                   all(report[field] <= reference[field] * (1 + allowance) + 1e-12
                       for field in ('mae', 'poisson_deviance', 'five_plus_brier'))]
        sensitivity[str(allowance)] = min(allowed, key=lambda key: (-reports[key]['exact_match_accuracy'], reports[key]['mae'], key))
    return name, reports, {'validation_accuracy_gain': float(differences[index].mean()),
                          'bootstrap_95_percent_interval': interval,
                          'family_adjusted_interval': adjusted[index].tolist(),
                          'candidate_family_intervals': {key: adjusted[i].tolist() for i, key in enumerate(predictions)},
                          'resampling': 'calendar_week_clusters' if days is not None else 'whole_match',
                          'clusters': len(unique), 'bootstrap_repetitions': 2000,
                          'guard_sensitivity_relative_allowance': sensitivity,
                          'validation_supports_replacement': bool(name != 'incumbent' and adjusted[index, 0] > 0),
                          'policy': 'No worse validation score MAE, Poisson deviance or five-plus Brier; '
                                    'then exact-match accuracy; positive calendar-week interval with '
                                    'Bonferroni adjustment across the declared candidates required. '
                                    'Sensitivity tolerances are diagnostic and never change promotion policy.'}


def evaluate(games, incumbent):
    games = eligible(games)
    values, actual, games, _ = score_features(games, 'nhl')
    if any(game['season'] >= 20052006 and game['home_score'] == game['away_score'] for game in games):
        raise ValueError('Modern NHL completed scores must not be tied.')
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    seasons = np.array([game['season'] for game in games])
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    complete = sorted(season for season in set(seasons[supported]) if season < current_season())
    if len(complete) < 4:
        raise ValueError('Need four completed supported seasons for validation and a later test.')
    validation_seasons, test_season = complete[-4:-1], complete[-1]
    specs = candidates(incumbent)
    predicted = {name: [] for name in specs}
    targets, folds, validation_days = [], [], []
    with threadpool_limits(limits=1):
        for season in validation_seasons:
            training, validation = supported & (seasons < season), supported & (seasons == season)
            for name, spec in specs.items():
                predicted[name].append(fit_predict(spec, values, actual, days, training, validation))
            targets.append(actual[validation])
            validation_days.append(days[validation])
            folds.append({'season': int(season), 'training_games': int(training.sum()),
                          'validation_games': int(validation.sum())})
        actual_validation = np.concatenate(targets)
        predicted = {name: np.concatenate(rows) for name, rows in predicted.items()}
        selected, validation, gate = choose(actual_validation, predicted, np.concatenate(validation_days))
        training, testing = supported & (seasons < test_season), supported & (seasons == test_season)
        # Selection and its gate are frozen before looking at the final test outcomes.
        test = {name: scorecard(actual[testing], fit_predict(specs[name], values, actual, days, training, testing))
                for name in dict.fromkeys(('incumbent', 'recent_attack_defence', selected))}
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'sport': 'nhl', 'folds': folds,
            'declared_candidates': list(specs), 'validation': validation, 'selected': selected,
            'quality_gate': gate, 'test_season': int(test_season), 'test': test,
            'test_used_for_selection': False, 'active_release_changed': False,
            'note': 'Revisited historical research, not a new blind trial or future accuracy guarantee. '
                    'Only prior league days enter features; 30–35 prior matches per participant. '
                    'Five-plus probabilities are independent Poisson diagnostics, not a calibrated joint score model.'}


def main():
    service = GoalPrediction()
    manifest = service.directory('nhl', 'nhl') / 'active.json'
    original = manifest.read_bytes()
    model, metadata, history, _ = service.load('nhl', 'nhl')
    result = evaluate(history, model['pregame'] if isinstance(model, dict) else model)
    result.update(source_release=metadata['version'], history_sha256=metadata['history_sha256'],
                  data_cutoff=metadata['data_cutoff'])
    if manifest.read_bytes() != original:
        raise RuntimeError('The active release changed during research; rerun on one snapshot.')
    atomic_json(result, OUTPUT)
    print(json.dumps({'report': str(OUTPUT), 'selected': result['selected'],
                      'quality_gate': result['quality_gate'], 'test': result['test']}, indent=2))


if __name__ == '__main__':
    main()
