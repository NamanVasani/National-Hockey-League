"""Coherent NHL score probabilities from the saved pregame or remaining-goal rates."""
import numpy as np
from scipy.special import logsumexp
from scipy.stats import poisson


def probability_grid(rates, current=(0, 0), sudden_death=False):
    rates, current = np.asarray(rates, dtype=float), np.asarray(current, dtype=float)
    if (rates.shape != (2,) or current.shape != (2,) or not np.isfinite(rates).all()
            or not np.isfinite(current).all() or (rates < 0).any()
            or (current < 0).any() or (current != np.floor(current)).any()):
        raise ValueError('NHL probabilities need finite non-negative rates and integer current scores.')
    rates = np.maximum(rates, 1e-8)
    if sudden_death:
        if current[0] != current[1]:
            raise ValueError('An ongoing NHL overtime game must be tied.')
        axis = np.arange(2) + int(current[0])
        relative = rates / rates.max()
        home_win = float(relative[0] / relative.sum())
        return axis, axis.copy(), np.array([[0., 1-home_win], [home_win, 0.]]), 0.
    if rates.max() > 250_000:
        raise ValueError('Score probability calculation is too large.')
    upper = np.maximum(2, poisson.ppf(1 - 1e-12, rates).astype(int))
    while True:
        # Bound computation, not the supported score: excessive grids stay unavailable.
        if np.prod(upper.astype(float) + 1) > 250_000:
            raise ValueError('Score probability calculation is too large.')
        home = np.arange(upper[0] + 1) + current[0]
        away = np.arange(upper[1] + 1) + current[1]
        log_mass = (poisson.logpmf(home - current[0], rates[0])[:, None]
                    + poisson.logpmf(away - current[1], rates[1])[None, :])
        log_mass[home[:, None] == away[None, :]] = -np.inf
        normalizer = logsumexp(log_mass)
        omitted = float(poisson.sf(upper, rates).sum() / np.exp(normalizer))
        if omitted <= 1e-8:
            return home.astype(int), away.astype(int), np.exp(log_mass - normalizer), omitted
        upper += 1


def score_distribution(rates, point, current=(0, 0), sudden_death=False):
    home, away, mass, omitted = probability_grid(rates, current, sudden_death)
    point = np.asarray(point, dtype=float)
    if (point.shape != (2,) or not np.isfinite(point).all() or (point < current).any()
            or (point != np.floor(point)).any() or point[0] == point[1]
            or (sudden_death and point.sum() != 2*current[0]+1)):
        raise ValueError('An NHL point forecast must be a legal integer final score.')
    return summarize_grid(home, away, mass, point, omitted,
        'sudden_death_rate_ratio_v1' if sudden_death else 'independent_remaining_poisson_no_tie_v1')


def summarize_grid(home, away, mass, point, omitted, policy):
    positive = np.flatnonzero(mass.ravel() > 0)
    positions = positive[np.argsort(-mass.ravel()[positive], kind='stable')[:3]]
    alternatives = []
    for position in positions:
        i, j = np.unravel_index(position, mass.shape)
        alternatives.append({'score': [int(home[i]), int(away[j])], 'probability': float(mass[i, j])})
    def interval(axis, probabilities):
        cumulative = probabilities.cumsum()
        return [int(axis[min(np.searchsorted(cumulative, q), len(axis) - 1)]) for q in (.1, .9)]
    teams = {}
    for side, axis, marginal in (('home', home, mass.sum(axis=1)), ('away', away, mass.sum(axis=0))):
        teams[side] = {'mean': float(np.sum(axis * marginal)), 'range': interval(axis, marginal),
                      'five_plus_probability': float(marginal[axis >= 5].sum()),
                      'shutout_probability': float(marginal[axis == 0].sum())}
    totals = (home[:, None] + away[None, :]).astype(int)
    total_mass = np.bincount(totals.ravel(), weights=mass.ravel())
    selected = (home[:, None] == point[0]) & (away[None, :] == point[1])
    return {'policy': policy,
            'calibration': 'unverified',
            'top_scores': alternatives, 'point_probability': float(mass[selected].sum()),
            'team_goals': teams, 'total_goals': {'range': interval(np.arange(len(total_mass)), total_mass),
                'seven_plus_probability': float(total_mass[7:].sum())},
            'range_probability': .8, 'omitted_probability_bound': omitted}
