"""Score metrics: exact results, declared tolerances, and calibrated ranges."""
import numpy as np
from scipy.stats import poisson
from scipy.special import i0e, ive
from sklearn.metrics import mean_poisson_deviance


def nhl_match_success(actual, predicted):
    """Exact pair, or one exact side and the other at most one goal away."""
    actual, predicted = np.asarray(actual, dtype=float), np.asarray(predicted, dtype=float)
    if (actual.shape != predicted.shape or actual.ndim != 2 or actual.shape[1] != 2
            or not actual.size or any(not np.isfinite(v).all() or (v < 0).any()
            or (v != np.floor(v)).any() for v in (actual, predicted))):
        raise ValueError('Match success requires non-negative integer score pairs.')
    error = abs(actual - predicted)
    exact = (error == 0).all(axis=1)
    combined = (error == 0).any(axis=1) & (error <= 1).all(axis=1)
    return {'games': len(actual), 'exact_correct': int(exact.sum()),
            'near_correct': int((combined & ~exact).sum()), 'missed': int((~combined).sum()),
            'exact_accuracy': float(exact.mean()), 'combined_accuracy': float(combined.mean()),
            'target_met_historically': bool(combined.mean() >= .65),
            'five_hour_prospective_verified': False}


def nhl_rate_metrics(actual, expected):
    actual, expected = np.asarray(actual), np.asarray(expected)
    if (actual.shape != expected.shape or actual.ndim != 2 or actual.shape[1] != 2 or not actual.size
            or not np.isfinite(actual).all() or not np.isfinite(expected).all()
            or (actual < 0).any() or (actual != np.floor(actual)).any() or (expected < 0).any()):
        raise ValueError('NHL rate metrics require non-negative integer outcomes and finite non-negative rates.')
    chance = poisson.sf(4, expected)
    return {'poisson_deviance': float(mean_poisson_deviance(actual.ravel(), np.maximum(expected.ravel(), 1e-8))),
            'five_plus_brier': float(np.mean((chance - (actual >= 5)) ** 2)),
            'mean_five_plus_probability': float(chance.mean()),
            'observed_five_plus_rate': float((actual >= 5).mean())}


def score_quality(candidate, reference):
    errors = ('mae', 'poisson_deviance', 'five_plus_brier', 'joint_log_loss')
    if any(not np.isfinite(row[key]) for row in (candidate, reference) for key in (*errors, 'exact_match_accuracy')):
        raise ValueError('Score quality comparisons require finite validation metrics.')
    checks = {key: candidate[key] <= reference[key] for key in errors}
    checks['exact_match_accuracy'] = candidate['exact_match_accuracy'] >= reference['exact_match_accuracy']
    return {'accepted': bool(all(checks.values())), 'checks': {key: bool(value) for key, value in checks.items()}}


def nhl_joint_probabilities(expected, scores):
    """Independent final-goal Poissons conditioned on a non-tied NHL final."""
    expected, scores = np.asarray(expected, dtype=float), np.asarray(scores, dtype=float)
    nhl_rate_metrics(scores, expected)
    if (scores[:, 0] == scores[:, 1]).any():
        raise ValueError('A modern NHL final cannot be tied.')
    rates = np.maximum(expected, 1e-8)
    roots = np.sqrt(rates)
    tie = np.exp(-np.square(roots[:, 0] - roots[:, 1])) * i0e(2 * roots.prod(axis=1))
    normalizer = 1 - tie
    log_probability = poisson.logpmf(scores, rates).sum(axis=1) - np.log(normalizer)
    return np.exp(log_probability)


def nhl_joint_metrics(actual, expected, predicted):
    actual, expected, predicted = np.asarray(actual), np.asarray(expected), np.asarray(predicted)
    probability = nhl_joint_probabilities(expected, actual)
    selected = nhl_joint_probabilities(expected, predicted)
    correct = (actual == predicted).all(axis=1)
    residuals = actual - expected
    correlation = (float(np.corrcoef(residuals.T)[0, 1])
                   if (residuals.std(axis=0) > 0).all() else None)
    return {'joint_log_loss': float(-np.log(np.maximum(probability, np.finfo(float).tiny)).mean()),
            'chosen_score_mean_probability': float(selected.mean()),
            'chosen_score_observed_frequency': float(correct.mean()),
            'chosen_score_brier': float(np.mean((selected - correct) ** 2)),
            'residual_home_away_correlation': correlation,
            'probability_policy': 'Independent Poisson final goals conditioned on no tie; '
                                  'not a regulation/overtime generative model.'}


def nhl_live_metrics(actual, remaining, current, overtime, weights=None):
    """Score remaining-goal forecasts conditional on the observed score and phase."""
    from goal_features import final_scores
    actual, remaining, current = [np.asarray(v, dtype=float) for v in (actual, remaining, current)]
    nhl_rate_metrics(actual, remaining)
    overtime = np.asarray(overtime)
    if (current.shape != actual.shape or not np.isfinite(current).all() or (current < 0).any()
            or (current != np.floor(current)).any() or (actual < current).any()
            or (actual[:, 0] == actual[:, 1]).any() or overtime.shape != (len(actual),)
            or not np.isin(overtime, [0, 1]).all()):
        raise ValueError('Live metrics require valid observed scores and overtime flags.')
    ot = overtime.astype(bool)
    if ((current[ot, 0] != current[ot, 1]).any()
            or (actual[ot].sum(axis=1) != current[ot].sum(axis=1) + 1).any()):
        raise ValueError('NHL overtime must start tied and finish with exactly one deciding goal.')
    rates = np.maximum(remaining, 1e-8)
    difference = current[:, 1] - current[:, 0]
    roots = np.sqrt(rates)
    with np.errstate(divide='ignore'):
        log_tie = (-np.square(roots[:, 0]-roots[:, 1]) + difference/2*np.log(rates[:, 0]/rates[:, 1])
                   + np.log(ive(abs(difference), 2*roots.prod(axis=1))))
    tie = np.exp(log_tie)
    log_probability = poisson.logpmf(actual-current, rates).sum(axis=1) - np.log1p(-tie)
    points = final_scores(current+remaining, 'nhl', current=current)
    home = rates[ot, 0] / rates[ot].sum(axis=1)
    points[ot] = current[ot] + np.column_stack((home > .5, home <= .5))
    log_probability[ot] = np.log(np.where(actual[ot, 0] > actual[ot, 1], home, 1-home))
    if not np.isfinite(log_probability).all():
        raise ValueError('Live score probabilities are invalid.')
    if weights is not None:
        weights = np.asarray(weights, dtype=float)
        if weights.shape != (len(actual),) or not np.isfinite(weights).all() or (weights < 0).any() or weights.sum() <= 0:
            raise ValueError('Live score weights must be finite, non-negative and have positive total.')
    return {'joint_log_loss': float(np.average(-log_probability, weights=weights)),
            'exact_match_accuracy': float(np.average((points == actual).all(axis=1), weights=weights)),
            'mae': float(np.average(abs(points-actual).mean(axis=1), weights=weights))}


def metrics(actual, predicted, tolerance, radius=None):
    actual, predicted = np.asarray(actual), np.asarray(predicted)
    if (actual.shape != predicted.shape or actual.ndim != 2 or actual.shape[1] != 2
            or not actual.size or not np.isfinite(actual).all() or not np.isfinite(predicted).all()):
        raise ValueError('Score metrics need finite pairs of actual and predicted scores.')
    rounded = np.floor(predicted + .5)
    error = abs(actual - predicted)
    hits = abs(actual - rounded) <= tolerance
    result = {'games': len(actual), 'team_scores': int(actual.size),
              'mae': float(error.mean()), 'rmse': float(np.sqrt(np.mean(error ** 2))),
              'total_mae': float(abs(actual.sum(axis=1) - predicted.sum(axis=1)).mean()),
              'exact_team_accuracy': float((actual == rounded).mean()),
              'exact_match_accuracy': float((actual == rounded).all(axis=1).mean()),
              'tolerance': tolerance, 'within_tolerance_accuracy': float(hits.mean()),
              'both_within_tolerance_accuracy': float(hits.all(axis=1).mean()),
              'exceeds_60_percent_exact': bool((actual == rounded).mean() > .6),
              'exceeds_60_percent_exact_match': bool((actual == rounded).all(axis=1).mean() > .6),
              'exceeds_60_percent_within_tolerance': bool(hits.mean() > .6)}
    if radius is not None:
        low, high = intervals(predicted, radius)
        result['interval_coverage'] = float(((actual >= low) & (actual <= high)).mean())
        result['mean_interval_width'] = float((high - low).mean())
    return result


def intervals(predicted, radius):
    rounded = np.floor(predicted + .5)
    # Keep integers inside the calibrated bounds, with at least the point estimate.
    return np.maximum(0, np.minimum(rounded, np.ceil(predicted - radius))), np.maximum(rounded, np.floor(predicted + radius))




# Declared before looking at live results (training-period medians from the Dec 2026 study).
TOTAL_LINES = {'nhl': 5.5, 'football': 2.5, 'basketball/nba': 227.5, 'basketball/wnba': 165.5}
TOTAL_BANDS = {'nhl': 1, 'football': 1, 'basketball': 10, 'rugby': 7, 'tennis': 0, 'volleyball': 0}


def total_measures(sport, competition, pairs):
    """Honest, separate total-score measures over GRADED picks only.

    pairs: (expected [home, away], actual [home, away]) for picks with a verified final score.
    Over/under uses the declared line (set sports: 2.5 sets best-of-3, 3.5 sets best-of-5).
    Exact-score accuracy is not affected.
    """
    band = TOTAL_BANDS.get(sport)
    line = TOTAL_LINES.get(f'{sport}/{competition}', TOTAL_LINES.get(sport))
    graded = within = ou = ou_right = 0
    for expected, actual in pairs:
        if not isinstance(actual, (list, tuple)) or len(actual) != 2 or band is None:
            continue
        total, predicted = sum(actual), float(sum(expected))
        graded += 1
        within += abs(total - np.floor(predicted + .5)) <= band
        game_line = 2 * max(actual) - 1.5 if sport in ('tennis', 'volleyball') else line
        if game_line is not None:
            ou += 1
            ou_right += (predicted > game_line) == (total > game_line)
    if not graded:
        return None
    return {'graded': graded, 'band': band, 'total_within': int(within), 'total_within_rate': within / graded,
            'line': line if sport not in ('tennis', 'volleyball') else 'sets', 'over_under_graded': ou,
            'over_under_correct': int(ou_right), 'over_under_rate': ou_right / ou if ou else None}
