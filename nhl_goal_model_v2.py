"""NHL goal model v2 (24 Dec 2026): v1 team attack/defence Poisson + goalie form + a score chosen for the owner's rule.

What changes against nhl_goal_model.py (v1 stays untouched and loadable for rollback):
  1. Score pick: v1 published the rounded expected goals. v2 publishes the score with the highest chance of
     passing the owner's rule (the predicted winner wins AND one score is exact or both are within ±1, or both exact),
     computed from the full non-tied final-score grid.
  2. Winner consistency: when the winner model's home-win probability is given, the grid is re-weighted so its
     home-win share equals that probability, and the published score always names the same winner as the
     winner pick. A goal pick can no longer contradict the winner pick.
  3. Goalie form (optional weight): a team whose recent save % (EW, 10 games) is above its longer-run level allows
     fewer goals: opponent rate x ((1 - sv_recent) / (1 - sv_long)) ** weight. Needs shots in the history rows.
  4. Recency (half-life) is a parameter; the research script tunes it on 2024-25 only.
Rest (back-to-back) and home ice are fitted exactly as in v1, so the fitted home edge follows recent seasons.
"""
from datetime import date, timedelta
from functools import lru_cache

import numpy as np

import nhl_goal_model as v1
from score_decision import rule_success

POLICY = 'nhl_team_strength_poisson_v2_rule_pick'
MAX_PICK = 9


@lru_cache(maxsize=1)
def success_matrix():
    """S[c, x, y] = 1 if candidate score c passes the owner's rule against actual final (x, y)."""
    cands = [(h, a) for h in range(MAX_PICK + 1) for a in range(MAX_PICK + 1) if h != a]
    n = v1.MAX_GOALS + 1
    s = np.zeros((len(cands), n, n))
    for i, c in enumerate(cands):
        for x in range(n):
            for y in range(n):
                if x != y:
                    s[i, x, y] = rule_success(c, (x, y))
    return cands, s


def _day(game):
    return date.fromisoformat(game.get('game_date') or game['start_time_utc'][:10])


def goalie_form(games, as_of, short=10, long=60):
    """{team: (recent save %, longer-run save %)} from finished games before as_of with shot counts."""
    rows = [g for g in v1.finished(games) if _day(g) < as_of and g.get('home_shots') and g.get('away_shots')]
    per = {}
    for g in rows:
        per.setdefault(str(g['home']), []).append((g['away_score'], g['away_shots']))
        per.setdefault(str(g['away']), []).append((g['home_score'], g['home_shots']))
    out = {}
    for team, seq in per.items():
        ga = np.array([s[0] for s in seq], float); sa = np.array([s[1] for s in seq], float)
        def ew(hl):
            w = np.power(.5, np.arange(len(seq))[::-1] / hl)
            return 1 - (w @ ga) / max(w @ sa, 1.)
        out[team] = (ew(short), ew(long))
    return out


def fit(games, as_of, half_life=v1.HALF_LIFE_DAYS, goalie_weight=0.0):
    params = v1.fit(games, as_of, half_life=half_life)
    params.update(policy=POLICY, goalie_weight=float(goalie_weight))
    params['goalie_form'] = goalie_form(games, as_of) if goalie_weight else {}
    last = {}
    for g in v1.finished(games):
        if _day(g) < as_of:
            for side in ('home', 'away'):
                last[str(g[side])] = _day(g).isoformat()
    params['last_played'] = last
    return params


def expected_goals(params, game):
    day = _day(game)
    last = params.get('last_played', {})
    b2b = [1.0 if last.get(str(game[s])) == (day - timedelta(days=1)).isoformat() else 0.0 for s in ('home', 'away')]
    rates = v1.rates(params, game['home'], game['away'], *b2b)
    w, form = params.get('goalie_weight', 0.0), params.get('goalie_form', {})
    if w and form:
        for i, defender in ((0, str(game['away'])), (1, str(game['home']))):
            if defender in form:
                recent, longer = form[defender]
                rates[i] *= ((1 - recent) / max(1 - longer, 1e-3)) ** w
    return rates, b2b


def choose(mass, home_win_probability=None, rule_pick=True):
    mass = np.asarray(mass, float).copy()
    home_part = np.tril(mass, -1).sum()
    side = None
    if home_win_probability is not None:
        p = float(np.clip(home_win_probability, .02, .98))
        lower = np.tril(np.ones_like(mass), -1).astype(bool)
        mass[lower] *= p / max(home_part, 1e-9)
        mass[~lower] *= (1 - p) / max(1 - home_part, 1e-9)
        side = 'home' if p >= .5 else 'away'
    cands, s = success_matrix()
    if rule_pick:
        value = (s * mass[None]).sum(axis=(1, 2))
    else:
        axis = np.arange(mass.shape[0]); means = np.array([mass.sum(1) @ axis, mass.sum(0) @ axis])
        value = -np.array([abs(h - means[0]) + abs(a - means[1]) for h, a in cands])
    allowed = np.array([side is None or (side == 'home') == (h > a) for h, a in cands])
    best = int(np.argmax(np.where(allowed, value, -np.inf)))
    return list(cands[best]), float((s[best] * mass).sum()), mass


def forecast(params, game, history_rest=None, home_win_probability=None, rule_pick=True):
    rates, b2b = expected_goals(params, game)
    grid = v1.final_grid(rates)
    score, rule_chance, mass = choose(grid, home_win_probability, rule_pick)
    home_win = float(np.tril(mass, -1).sum())
    return {'score': score, 'expected': [float(v) for v in rates], 'owner_rule_probability': rule_chance,
            'exact_match_probability': float(mass[tuple(score)]), 'home_win_probability': home_win,
            'away_win_probability': 1 - home_win, 'back_to_back': b2b, 'goal_model_policy': POLICY,
            'goal_model_as_of': params['as_of'], 'winner_probability_used': home_win_probability}
