"""NHL goal model: time-weighted team attack/defence Poisson (Dixon-Coles style) with home ice and rest.

log(home rate) = base + home_ice + attack[home] - defence[away] + tired_own*b2b[home] + tired_opp*b2b[away]
log(away rate) = base           + attack[away] - defence[home] + tired_own*b2b[away] + tired_opp*b2b[home]

* Every past game is weighted by exp(-age / half-life), so recent form counts more than old results.
* A small ridge penalty pulls team strengths toward the league average when a team has few games.
* NHL finals cannot be tied: the tied part of the regulation grid is moved to a one-goal overtime/shootout
  win, split by the two teams' scoring rates (sudden death). Rates are rescaled so the expected final
  total still matches the fitted rates.
* The published score is the rounded expected goals per team (so it moves with the matchup); a rounded
  tie becomes the more likely one-goal result. Its honest exact-score probability is published with it.
"""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

POLICY = 'nhl_team_strength_poisson_v1'
HALF_LIFE_DAYS = 120.0
WINDOW_DAYS = 3 * 365
RIDGE = 20.0
MAX_GOALS = 15


def _day(game):
    return date.fromisoformat(game.get('game_date') or game['start_time_utc'][:10])


def finished(games):
    """Completed NHL games with whole, non-negative final scores."""
    rows = []
    for game in games:
        h, a = game.get('home_score'), game.get('away_score')
        if game.get('state', 'OFF') != 'OFF' or type(h) is not int or type(a) is not int or h < 0 or a < 0:
            continue
        rows.append(game)
    return sorted(rows, key=lambda g: (_day(g), str(g['game_id'])))


def back_to_back(games):
    """{(game_id, side): 1.0 if that team also played the previous day}."""
    last, flags = {}, {}
    for game in sorted(games, key=lambda g: (_day(g), str(g['game_id']))):
        day = _day(game)
        for side in ('home', 'away'):
            team = str(game[side])
            flags[(str(game['game_id']), side)] = 1.0 if last.get(team) == day - timedelta(days=1) else 0.0
        for side in ('home', 'away'):
            last[str(game[side])] = day
    return flags


def fit(games, as_of, half_life=HALF_LIFE_DAYS, window=WINDOW_DAYS, ridge=RIDGE, rest=None):
    """Fit on finished games strictly before `as_of` (a date). Returns a JSON-safe parameter dict."""
    rest = rest if rest is not None else back_to_back(games)
    rows = [g for g in finished(games) if as_of - timedelta(days=window) <= _day(g) < as_of]
    if len(rows) < 200:
        raise ValueError('At least 200 finished games are needed to fit the goal model.')
    teams = sorted({str(g[s]) for g in rows for s in ('home', 'away')})
    index = {team: i for i, team in enumerate(teams)}
    n = len(teams)
    hi = np.array([index[str(g['home'])] for g in rows]); ai = np.array([index[str(g['away'])] for g in rows])
    hg = np.array([g['home_score'] for g in rows], float); ag = np.array([g['away_score'] for g in rows], float)
    hb = np.array([rest.get((str(g['game_id']), 'home'), 0.) for g in rows])
    ab = np.array([rest.get((str(g['game_id']), 'away'), 0.) for g in rows])
    age = np.array([(as_of - _day(g)).days for g in rows], float)
    w = np.exp(-np.log(2) * age / half_life)

    def unpack(x):
        return x[0], x[1], x[2], x[3], x[4:4 + n], x[4 + n:]

    def objective(x):
        base, home, own, opp, att, dfn = unpack(x)
        lh = base + home + att[hi] - dfn[ai] + own * hb + opp * ab
        la = base + att[ai] - dfn[hi] + own * ab + opp * hb
        eh, ea = np.exp(lh), np.exp(la)
        loss = np.sum(w * (eh - hg * lh + ea - ag * la)) + ridge * (att @ att + dfn @ dfn)
        rh, ra = w * (eh - hg), w * (ea - ag)
        grad = np.zeros_like(x)
        grad[0] = rh.sum() + ra.sum(); grad[1] = rh.sum()
        grad[2] = (rh * hb).sum() + (ra * ab).sum(); grad[3] = (rh * ab).sum() + (ra * hb).sum()
        ga = np.bincount(hi, rh, n) + np.bincount(ai, ra, n) + 2 * ridge * att
        gd = -np.bincount(ai, rh, n) - np.bincount(hi, ra, n) + 2 * ridge * dfn
        grad[4:4 + n], grad[4 + n:] = ga, gd
        return loss, grad

    start = np.zeros(4 + 2 * n); start[0] = np.log(max((hg.mean() + ag.mean()) / 2, .1))
    result = minimize(objective, start, jac=True, method='L-BFGS-B')
    base, home, own, opp, att, dfn = unpack(result.x)
    return {'policy': POLICY, 'as_of': as_of.isoformat(), 'half_life_days': half_life, 'window_days': window,
            'ridge': ridge, 'games': len(rows), 'base': float(base), 'home_ice': float(home),
            'back_to_back_own': float(own), 'back_to_back_opponent': float(opp),
            'attack': {t: float(v) for t, v in zip(teams, att)}, 'defence': {t: float(v) for t, v in zip(teams, dfn)},
            'league_home_goals': float(np.average(hg, weights=w)), 'league_away_goals': float(np.average(ag, weights=w))}


def rates(params, home, away, home_b2b=0., away_b2b=0.):
    att, dfn = params['attack'], params['defence']
    home, away = str(home), str(away)
    lh = (params['base'] + params['home_ice'] + att.get(home, 0.) - dfn.get(away, 0.)
          + params['back_to_back_own'] * home_b2b + params['back_to_back_opponent'] * away_b2b)
    la = (params['base'] + att.get(away, 0.) - dfn.get(home, 0.)
          + params['back_to_back_own'] * away_b2b + params['back_to_back_opponent'] * home_b2b)
    return np.exp([lh, la])


def _raw_grid(rh, ra):
    axis = np.arange(MAX_GOALS + 1)
    mass = np.outer(poisson.pmf(axis, rh), poisson.pmf(axis, ra))
    tie = np.diag(mass).copy(); np.fill_diagonal(mass, 0.)
    home_ot = rh / (rh + ra)
    for k in range(MAX_GOALS):
        mass[k + 1, k] += tie[k] * home_ot
        mass[k, k + 1] += tie[k] * (1 - home_ot)
    return mass / mass.sum()


def final_grid(expected):
    """Non-tied final-score grid whose expected goals per team equal `expected`."""
    target = np.maximum(np.asarray(expected, float), .05)
    current = target.copy()
    axis = np.arange(MAX_GOALS + 1)
    for _ in range(4):  # remove the extra overtime goal so the means stay honest
        mass = _raw_grid(*current)
        means = np.array([mass.sum(1) @ axis, mass.sum(0) @ axis])
        current = np.maximum(current * target / means, .05)
    return _raw_grid(*current)


def pick(mass):
    axis = np.arange(mass.shape[0])
    means = np.array([mass.sum(1) @ axis, mass.sum(0) @ axis])
    h, a = (int(v) for v in np.floor(means + .5))
    if h == a:
        options = [(h + 1, a), (h, a + 1)] + ([(h, a - 1), (h - 1, a)] if h > 0 else [])
        h, a = max(options, key=lambda c: mass[c])
    return [h, a]


def forecast(params, home, away, home_b2b=0., away_b2b=0.):
    expected = rates(params, home, away, home_b2b, away_b2b)
    mass = final_grid(expected)
    score = pick(mass)
    likely = np.unravel_index(mass.argmax(), mass.shape)
    home_win = float(np.tril(mass, -1).sum())
    top = sorted(((float(mass[i, j]), [int(i), int(j)]) for i in range(8) for j in range(8) if i != j), reverse=True)[:5]
    return {'score': score, 'expected': [float(v) for v in expected],
            'exact_match_probability': float(mass[tuple(score)]),
            'most_likely_score': [int(likely[0]), int(likely[1])], 'most_likely_probability': float(mass[likely]),
            'home_win_probability': home_win, 'away_win_probability': 1 - home_win,
            'top_scores': [{'score': s, 'probability': p} for p, s in top],
            'goal_model_policy': POLICY, 'goal_model_as_of': params['as_of']}


def probability_of(params, home, away, actual, home_b2b=0., away_b2b=0.):
    mass = final_grid(rates(params, home, away, home_b2b, away_b2b))
    h, a = actual
    return float(mass[h, a]) if max(h, a) <= MAX_GOALS else 0.


# --- daily refresh (called from the retrain / catch-up flow) -------------------------------------------
def store_path(root):
    return Path(root) / 'goal-model' / 'current.json'


def refresh(games, root, today=None):
    """Refit on all finished games before `today` and save atomically; skipped when already current."""
    today = today or date.today()
    path = store_path(root)
    rows = finished(games)
    digest = hashlib.sha256(json.dumps([[g['game_id'], g['home_score'], g['away_score']] for g in rows]).encode()).hexdigest()
    if path.is_file():
        try:
            saved = json.loads(path.read_text())
            if saved.get('history_sha256') == digest and saved.get('as_of') == today.isoformat():
                return saved
        except ValueError:
            pass
    params = fit(games, today) | {'history_sha256': digest}
    last = {}
    for game in rows:
        for side in ('home', 'away'):
            last[str(game[side])] = _day(game).isoformat()
    params['last_played'] = last
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp'); tmp.write_text(json.dumps(params)); tmp.replace(path)
    return params


def load(root):
    path = store_path(root)
    return json.loads(path.read_text()) if path.is_file() else None


def predict_game(params, game):
    """Forecast a fixture dict (home, away, game_date/start_time_utc) using saved last-played days for rest."""
    day = _day(game)
    last = params.get('last_played', {})
    b2b = [1.0 if last.get(str(game[s])) == (day - timedelta(days=1)).isoformat() else 0.0 for s in ('home', 'away')]
    return forecast(params, game['home'], game['away'], *b2b) | {'back_to_back': b2b}
