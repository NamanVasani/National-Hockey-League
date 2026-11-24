"""Read-only regulation/overtime experiment; never promote a model or alter picks."""
import json

import numpy as np
from scipy.special import i0e
from scipy.stats import poisson
from threadpoolctl import threadpool_limits

from check_goal_predictions import CACHE, official_results
from goal_features import MIN_SAMPLES, score_features, score_day
from goal_performance import metrics, nhl_rate_metrics, score_quality
from goal_prediction import eligible
from research_goal_prediction import candidates, fit_predict, scorecard
from update_data import current_season


def probabilities(rates, scores):
    """A tied regulation score gets one deciding goal, with a fixed 50/50 split."""
    rates, scores = np.asarray(rates, dtype=float), np.asarray(scores, dtype=float)
    nhl_rate_metrics(scores, rates)
    if (scores[:, 0] == scores[:, 1]).any():
        raise ValueError('Modern final scores cannot be tied.')
    base = poisson.pmf(scores, rates).prod(axis=1)
    adjacent = abs(scores[:, 0] - scores[:, 1]) == 1
    tied = np.minimum(scores[:, 0], scores[:, 1])[:, None]
    return base + adjacent * .5 * poisson.pmf(tied, rates).prod(axis=1)


def point_scores(rates):
    result = []
    for home, away in rates:
        # Beyond both Poisson modes plus the deciding goal, every term decreases.
        limit = int(np.ceil(max(home, away))) + 2
        axis = np.arange(limit + 1)
        mass = poisson.pmf(axis, home)[:, None] * poisson.pmf(axis, away)[None, :]
        tied = np.diag(mass).copy()
        np.fill_diagonal(mass, 0)
        index = np.arange(limit)
        mass[index + 1, index] += .5 * tied[:-1]
        mass[index, index + 1] += .5 * tied[:-1]
        result.append(np.unravel_index(mass.argmax(), mass.shape))
    return np.asarray(result)


def joint_scorecard(actual, rates):
    points = point_scores(rates)
    roots = np.sqrt(rates)
    tie = np.exp(-np.square(roots[:, 0] - roots[:, 1])) * i0e(2 * roots.prod(axis=1))
    means = rates + .5 * tie[:, None]
    report = metrics(actual, points, 1)
    report.update(nhl_rate_metrics(actual, means))
    five_plus = poisson.sf(4, rates) + .5 * poisson.pmf(4, rates).prod(axis=1)[:, None]
    report.update(five_plus_brier=float(np.mean((five_plus - (actual >= 5)) ** 2)),
                  mean_five_plus_probability=float(five_plus.mean()),
                  joint_log_loss=float(-np.log(np.maximum(probabilities(rates, actual), np.finfo(float).tiny)).mean()))
    return report


def regulation_targets(games, actual, outcomes):
    targets = actual.copy()
    for index, game in enumerate(games):
        result = outcomes.get(game['game_id'])
        if result is None or result['score'] != actual[index].tolist():
            raise ValueError('Regulation targets require matching verified official results.')
        if result['settled_in'] in ('OT', 'SO') and actual[index, 0] != actual[index, 1]:
            targets[index, actual[index].argmax()] -= 1
    return targets


def reference_scorecard(actual, rates):
    report = scorecard(actual, rates)
    rates = np.maximum(rates, 1e-8)
    roots = np.sqrt(rates)
    tied = np.exp(-np.square(roots[:, 0] - roots[:, 1])) * i0e(2 * roots.prod(axis=1))
    below_five = poisson.pmf(np.arange(5)[None, :, None], rates[:, None, :]).prod(axis=2).sum(axis=1)
    tied_five_plus = np.maximum(0, tied - below_five)
    chance = np.clip((poisson.sf(4, rates) - tied_five_plus[:, None]) / (1 - tied[:, None]), 0, 1)
    report['five_plus_brier'] = float(np.mean((chance - (actual >= 5)) ** 2))
    report['mean_five_plus_probability'] = float(chance.mean())
    return report


def evaluate(games, incumbent):
    values, actual, games, _ = score_features(eligible(games), 'nhl')
    outcomes = {}
    for season in sorted({game['season'] for game in games}):
        cached = json.loads((CACHE / f'{season}.json').read_text())
        outcomes.update(official_results(cached['rows'], season))
    targets = regulation_targets(games, actual, outcomes)
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    seasons = np.array([game['season'] for game in games])
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    complete = sorted(season for season in set(seasons[supported]) if season < current_season())
    if len(complete) < 4:
        raise ValueError('Need four completed supported seasons.')
    validation, testing = complete[-4:-1], complete[-1]
    specs = candidates(incumbent)
    reg, ref, observed = [], [], []
    with threadpool_limits(limits=1):
        for season in validation:
            before, after = supported & (seasons < season), supported & (seasons == season)
            reg.append(fit_predict(specs['poisson'], values, targets, days, before, after))
            ref.append(fit_predict(specs['incumbent'], values, actual, days, before, after))
            observed.append(actual[after])
        actual_validation = np.concatenate(observed)
        candidate = joint_scorecard(actual_validation, np.concatenate(reg))
        reference = reference_scorecard(actual_validation, np.concatenate(ref))
        guard = score_quality(candidate, reference)
        guard['joint_log_loss_not_worse'] = candidate['joint_log_loss'] <= reference['joint_log_loss']
        guard['accepted'] &= guard['joint_log_loss_not_worse']
        # Guard is fixed before evaluating the later test; this script never promotes.
        before, after = supported & (seasons < testing), supported & (seasons == testing)
        candidate_test = joint_scorecard(actual[after], fit_predict(specs['poisson'], values, targets, days, before, after))
        reference_test = reference_scorecard(actual[after], fit_predict(specs['incumbent'], values, actual, days, before, after))
    return {'validation_seasons': [int(season) for season in validation], 'test_season': int(testing),
            'validation': {'regulation_overtime_poisson': candidate, 'incumbent': reference},
            'validation_guard': guard, 'test': {'regulation_overtime_poisson': candidate_test, 'incumbent': reference_test},
            'activated': False, 'test_used_for_selection': False,
            'note': 'Independent regulation goals; ties add one deciding goal with fixed 50/50 winner probability. '
                    'Official final-period labels are training targets, never pregame inputs. '
                    'Historical revisited experiment; passing these checks alone is insufficient for promotion.'}
