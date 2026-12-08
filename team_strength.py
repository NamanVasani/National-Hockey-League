"""Team-strength Poisson / Dixon-Coles score model for football competitions.

Copied (count-score part only) from research/goals_and_winners_2026_12.py, where it
passed the December 2026 study for the Champions League only: held-out total-goals
MAE 1.71 -> 1.56 (paired CI -0.22 to -0.07), total log loss better with CI below zero,
over/under 2.5 56.5% -> 60.2%. See docs/GOALS_AND_WINNERS_2026-12.md.
"""
import math
from collections import defaultdict

import numpy as np
from scipy.stats import poisson

# Owner-approved switch (2026-12). Only competitions listed here use this model;
# every other competition keeps exact-score selection among the usual candidates.
TEAM_STRENGTH_COMPETITIONS = {('football', 'uefa.champions')}
GRID = 13
HALF_LIVES, SHRINKS, RHOS = (5, 10, 20, 40), (2, 5, 10, 20), (0.0, -0.15, -0.1, -0.05, 0.05)


def uses_team_strength(sport, competition):
    return (sport, competition) in TEAM_STRENGTH_COMPETITIONS


def day_of(game):
    return game.get('game_date') if game.get('history_only') else game['start_time_utc'][:10]


def sequential_states(games, half_life, league_window=1000):
    """Pregame state for each game, built from games on strictly earlier days only."""
    decay = 0.5 ** (1 / half_life)
    team = defaultdict(lambda: [0.0, 0.0, 0.0])
    count = defaultdict(int)
    league_home, league_away = [], []
    states, pending, current = [], [], None
    for game in games:
        day = day_of(game)
        if day != current:
            for g in pending:
                for side, other in (('home', 'away'), ('away', 'home')):
                    s = team[str(g[side])]
                    s[0] = s[0] * decay + g[side + '_score']
                    s[1] = s[1] * decay + g[other + '_score']
                    s[2] = s[2] * decay + 1
                    count[str(g[side])] += 1
                league_home.append(g['home_score']); league_away.append(g['away_score'])
            pending, current = [], day
        lh, la = league_home[-league_window:], league_away[-league_window:]
        row = {'mu_home': float(np.mean(lh)) if lh else np.nan, 'mu_away': float(np.mean(la)) if la else np.nan}
        for side in ('home', 'away'):
            s = team[str(game[side])]
            row[side + '_n'] = count[str(game[side])]
            row[side + '_for'] = s[0] / s[2] if s[2] else np.nan
            row[side + '_against'] = s[1] / s[2] if s[2] else np.nan
        states.append(row)
        pending.append(game)
    return states


def strength_means(st, k, neutral=False):
    if not np.isfinite(st['mu_home']):
        return [1.0, 1.0]
    mu_h, mu_a = st['mu_home'], st['mu_away']
    mu = (mu_h + mu_a) / 2
    if neutral:
        mu_h = mu_a = mu

    def shrink(value, n):
        return 1.0 if not np.isfinite(value) else (n * value / mu + k) / (n + k)
    return [max(mu_h * shrink(st['home_for'], st['home_n']) * shrink(st['away_against'], st['away_n']), .05),
            max(mu_a * shrink(st['away_for'], st['away_n']) * shrink(st['home_against'], st['home_n']), .05)]


def count_grid(lh, la, rho=0.0):
    k = np.arange(GRID)
    grid = np.outer(poisson.pmf(k, lh), poisson.pmf(k, la))
    if rho:
        grid[0, 0] *= max(1 - lh * la * rho, 1e-6); grid[0, 1] *= 1 + lh * rho
        grid[1, 0] *= 1 + la * rho; grid[1, 1] *= max(1 - rho, 1e-6)
    return grid / grid.sum()


def summarise(means, rho, actual=None):
    """Expected goals, modal score pick and (with an actual score) total/score log loss."""
    grid = count_grid(*means, rho)
    h, a = np.unravel_index(grid.argmax(), grid.shape)
    out = {'expected': [float((grid.sum(1) * np.arange(GRID)).sum()), float((grid.sum(0) * np.arange(GRID)).sum())],
           'pick': [int(h), int(a)]}
    if actual is not None:
        ah, aa = (min(int(v), GRID - 1) for v in actual)
        totals = np.bincount(np.add.outer(np.arange(GRID), np.arange(GRID)).ravel(), grid.ravel())
        out['total_ll'] = -math.log(max(totals[min(ah + aa, len(totals) - 1)], 1e-12))
        out['score_ll'] = -math.log(max(grid[ah, aa], 1e-12))
    return out


class TeamStrengthModel:
    """Fitted parameters only; strengths are rebuilt from the release's frozen history."""
    name = 'team_strength'

    def __init__(self, half_life, shrink, rho):
        self.half_life, self.shrink, self.rho = half_life, shrink, rho

    def forecast(self, history, home, away, day, neutral=False):
        target = {'home': str(home), 'away': str(away), 'start_time_utc': day + 'T12:00:00+00:00',
                  'home_score': 0, 'away_score': 0}
        earlier = [g for g in history if day_of(g) < day]
        state = sequential_states(earlier + [target], self.half_life)[-1]
        return summarise(strength_means(state, self.shrink, bool(neutral)), self.rho)


def tune(games, valid_mask):
    """Pick (half-life, shrink, rho) on validation by total log loss, then score log loss."""
    best = None
    for h in HALF_LIVES:
        states = sequential_states(games, h)
        for k in SHRINKS:
            means = [strength_means(st, k, bool(g.get('neutral'))) for g, st in zip(games, states)]
            for rho in RHOS:
                rows = [summarise(means[i], rho, (games[i]['home_score'], games[i]['away_score']))
                        for i in np.flatnonzero(valid_mask)]
                key = (float(np.mean([r['total_ll'] for r in rows])), float(np.mean([r['score_ll'] for r in rows])))
                if best is None or key < best[0]:
                    best = key, (h, k, rho)
    return TeamStrengthModel(*best[1])


def sequence_predictions(model, games, mask):
    states = sequential_states(games, model.half_life)
    rows = [summarise(strength_means(states[i], model.shrink, bool(games[i].get('neutral'))), model.rho)
            for i in np.flatnonzero(mask)]
    return np.array([r['expected'] for r in rows]).reshape(-1, 2), np.array([r['pick'] for r in rows], dtype=int).reshape(-1, 2)
