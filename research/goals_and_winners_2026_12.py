"""December 2026 goals/score audit for every sport, plus a live winner re-check.

Protocol (no leakage):
- Every team state used for a game is built only from games on EARLIER days (`sequential_states`).
- The test games are exactly the production score model's own held-out test games (the latest 20% of
  league days; NHL: the last completed season). Settings are tuned only on the validation window
  that production also uses, then scored once on test.
- Paired bootstrap (1000 resamples) gives 95% ranges for differences against production.
- Promotion rule: better held-out total-score MAE (primary) AND better total-score log loss (proper rule).

Run: .venv/bin/python research/goals_and_winners_2026_12.py DATA_COPY_DIR SPORTS_PICKS_COPY GOALS_PICKS_COPY
Writes docs/goals_and_winners_2026_12.json.  Reads only the copies passed on the command line.
"""
import json
import math
import sqlite3
import sys
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import norm, poisson

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

KIND = {'nhl': 'count', 'football': 'count', 'basketball': 'points', 'rugby': 'points',
        'tennis': 'sets', 'volleyball': 'sets'}
GRID = 13
RNG = np.random.default_rng(42)


# ---------------------------------------------------------------- sequential (leak-free) states
def day_of(game):
    return game.get('game_date') if game.get('history_only') else game['start_time_utc'][:10]


def sequential_states(games, half_life, league_window=1000):
    """For each game return the pregame state, built from games on strictly earlier days only."""
    decay = 0.5 ** (1 / half_life)
    team = defaultdict(lambda: [0.0, 0.0, 0.0])          # weighted scored, conceded, weight
    count = defaultdict(int)
    league_home, league_away = [], []
    states, pending, current = [], [], None
    for game in games:
        day = day_of(game)
        if day != current:
            for g in pending:                             # finish the previous day, then predict this one
                for side, other in (('home', 'away'), ('away', 'home')):
                    s = team[g[side]]
                    s[0] = s[0] * decay + g[side + '_score']
                    s[1] = s[1] * decay + g[other + '_score']
                    s[2] = s[2] * decay + 1
                    count[g[side]] += 1
                league_home.append(g['home_score']); league_away.append(g['away_score'])
            pending, current = [], day
        lh, la = league_home[-league_window:], league_away[-league_window:]
        mh, ma = (float(np.mean(lh)), float(np.mean(la))) if lh else (np.nan, np.nan)
        row = {'mu_home': mh, 'mu_away': ma}
        for side in ('home', 'away'):
            s = team[game[side]]
            row[side + '_n'] = count[game[side]]
            row[side + '_for'] = s[0] / s[2] if s[2] else np.nan
            row[side + '_against'] = s[1] / s[2] if s[2] else np.nan
        states.append(row)
        pending.append(game)
    return states


# ---------------------------------------------------------------- score distributions
def count_grid(lh, la, rho=0.0, no_draw=False):
    k = np.arange(GRID)
    grid = np.outer(poisson.pmf(k, lh), poisson.pmf(k, la))
    if rho:                                              # Dixon-Coles low-score correction
        grid[0, 0] *= max(1 - lh * la * rho, 1e-6); grid[0, 1] *= 1 + lh * rho
        grid[1, 0] *= 1 + la * rho; grid[1, 1] *= max(1 - rho, 1e-6)
    grid /= grid.sum()
    if no_draw:                                          # NHL: ties are decided by OT/SO (+1 goal)
        share = lh / (lh + la)
        for i in range(GRID - 1):
            tie = grid[i, i]; grid[i, i] = 0
            grid[i + 1, i] += tie * share; grid[i, i + 1] += tie * (1 - share)
        grid /= grid.sum()
    return grid


def set_distribution(p, wins):
    """Probability of each final set score for a first-to-`wins` match with per-set home win prob p."""
    out = {}
    for j in range(wins):
        c = math.comb(wins - 1 + j, j)
        out[(wins, j)] = c * p ** wins * (1 - p) ** j
        out[(j, wins)] = c * (1 - p) ** wins * p ** j
    return out


def wins_needed(game, sport):
    best = game.get('best_of')
    if type(best) is int and best in (3, 5, 7):
        return (best + 1) // 2
    return max(game['home_score'], game['away_score'])  # format is a pregame fact (event rule)


# ---------------------------------------------------------------- per-game predictive summaries
def summarise(dist_kind, sport, game, params):
    """Returns expected [h, a], point score pick, P(actual score), total pmf/logpdf, P(over line)."""
    ah, aa = game['home_score'], game['away_score']
    line = params['line']
    if dist_kind == 'count':
        grid = count_grid(*params['means'], params.get('rho', 0.0), no_draw=(sport == 'nhl'))
        h, a = np.unravel_index(grid.argmax(), grid.shape)
        totals = np.bincount(np.add.outer(np.arange(GRID), np.arange(GRID)).ravel(), grid.ravel())
        lh, la = params['means']
        p_actual = grid[min(ah, GRID - 1), min(aa, GRID - 1)]
        tot_ll = -math.log(max(totals[min(ah + aa, len(totals) - 1)], 1e-12))
        over = totals[int(math.floor(line)) + 1:].sum()
        exp = [float((grid.sum(1) * np.arange(GRID)).sum()), float((grid.sum(0) * np.arange(GRID)).sum())]
        winner_p = (np.tril(grid, -1).sum(), np.trace(grid), np.triu(grid, 1).sum())
        margin = int(h) - int(a)
        return dict(expected=exp, pick=[int(h), int(a)], score_ll=-math.log(max(p_actual, 1e-12)),
                    total_ll=tot_ll, p_over=float(over), margin=margin, winner_p=winner_p)
    if dist_kind == 'points':
        mh, ma = params['means']; sd, corr = params['sd'], params['corr']
        sd_tot = math.sqrt(sd[0] ** 2 + sd[1] ** 2 + 2 * corr * sd[0] * sd[1])
        total = mh + ma
        tot_ll = -math.log(max(norm.cdf(ah + aa + .5, total, sd_tot) - norm.cdf(ah + aa - .5, total, sd_tot), 1e-12))
        sd_diff = math.sqrt(sd[0] ** 2 + sd[1] ** 2 - 2 * corr * sd[0] * sd[1])
        # independent-in-transformed-space approximation of the integer score probability
        p_actual = ((norm.cdf(ah + .5, mh, sd[0]) - norm.cdf(ah - .5, mh, sd[0])) *
                    (norm.cdf(aa + .5, ma, sd[1]) - norm.cdf(aa - .5, ma, sd[1])))
        h, a = int(round(mh)), int(round(ma))
        if h == a and sport == 'basketball':
            h, a = (h + 1, a) if mh >= ma else (h, a + 1)
        p_home = 1 - norm.cdf(0, mh - ma, sd_diff)
        return dict(expected=[mh, ma], pick=[h, a], score_ll=-math.log(max(p_actual, 1e-12)), total_ll=tot_ll,
                    p_over=float(1 - norm.cdf(line, total, sd_tot)), margin=h - a, winner_p=(p_home, 0.0, 1 - p_home))
    p = min(max(params['p_set'], 0.02), 0.98)
    dist = set_distribution(p, wins_needed(game, sport))
    pick = max(dist, key=dist.get)
    totals = defaultdict(float)
    for (x, y), q in dist.items():
        totals[x + y] += q
    exp = [sum(q * x for (x, y), q in dist.items()), sum(q * y for (x, y), q in dist.items())]
    p_home = sum(q for (x, y), q in dist.items() if x > y)
    return dict(expected=exp, pick=list(pick), score_ll=-math.log(max(dist.get((ah, aa), 0), 1e-12)),
                total_ll=-math.log(max(totals.get(ah + aa, 0), 1e-12)),
                p_over=float(sum(q for t, q in totals.items() if t > line)), margin=pick[0] - pick[1],
                winner_p=(p_home, 0.0, 1 - p_home))


def default_line(sport, totals_before, game=None):
    if sport == 'nhl':
        return 5.5
    if sport == 'football':
        return 2.5
    if sport in ('tennis', 'volleyball'):
        return None                                      # depends on format, set per game
    return math.floor(float(np.median(totals_before))) + 0.5


def band_for(sport):
    return {'nhl': 1, 'football': 1, 'basketball': 10, 'rugby': 7, 'tennis': 0, 'volleyball': 0}[sport]


def margin_band_for(sport):
    return {'nhl': 1, 'football': 1, 'basketball': 5, 'rugby': 7, 'tennis': 0, 'volleyball': 0}[sport]


def outcome(h, a):
    return 0 if h > a else 1 if h == a else 2


def per_game_metrics(sport, game, s, line):
    ah, aa = game['home_score'], game['away_score']
    total = ah + aa
    exp_total = s['expected'][0] + s['expected'][1]
    out = {'exact': float(s['pick'] == [ah, aa]),
           'total_abs_error': abs(total - exp_total),
           'total_within_band': float(abs(total - round(exp_total)) <= band_for(sport)),
           'over_under_correct': float((s['p_over'] > .5) == (total > line)),
           'winner_and_margin': float(outcome(*s['pick']) == outcome(ah, aa) and
                                      abs((ah - aa) - s['margin']) <= margin_band_for(sport)),
           'score_log_loss': s['score_ll'], 'total_log_loss': s['total_ll']}
    if sport == 'basketball':
        out['total_within_5'] = float(abs(total - exp_total) <= 5)
    return out


def aggregate(rows):
    keys = rows[0].keys()
    return {k: round(float(np.mean([r[k] for r in rows])), 4) for k in keys} | {'games': len(rows)}


def paired_ci(a, b, key):
    a, b = np.array([r[key] for r in a]), np.array([r[key] for r in b])
    diffs = [(a[i] - b[i]).mean() for i in (RNG.integers(0, len(a), len(a)) for _ in range(1000))]
    return [round(float(np.quantile(diffs, .025)), 4), round(float(np.quantile(diffs, .975)), 4)]


# ---------------------------------------------------------------- candidate model families
def strength_means(sport, st, k, neutral=False):
    mu_h, mu_a = st['mu_home'], st['mu_away']
    if neutral:
        mu_h = mu_a = (mu_h + mu_a) / 2
    mu = (st['mu_home'] + st['mu_away']) / 2

    def shrink(value, n):
        return 1.0 if not np.isfinite(value) else (n * value / mu + k) / (n + k)
    if KIND[sport] == 'count':
        lh = mu_h * shrink(st['home_for'], st['home_n']) * shrink(st['away_against'], st['away_n'])
        la = mu_a * shrink(st['away_for'], st['away_n']) * shrink(st['home_against'], st['home_n'])
        return [max(lh, .05), max(la, .05)]

    def dev(value, n):
        return 0.0 if not np.isfinite(value) else n / (n + k) * (value - mu)
    return [mu_h + dev(st['home_for'], st['home_n']) + dev(st['away_against'], st['away_n']),
            mu_a + dev(st['away_for'], st['away_n']) + dev(st['home_against'], st['home_n'])]


def set_share(st, side, k):
    """Shrunk share of sets won (scored / (scored + conceded)) from earlier days."""
    f, a, n = st[side + '_for'], st[side + '_against'], st[side + '_n']
    if not np.isfinite(f) or f + a == 0:
        return 0.5
    return (n * f / (f + a) + k * 0.5) / (n + k)


def fit_set_link(games, states, k, mask):
    """Logistic link from the set-share gap to the per-set home win probability (earlier rows only)."""
    from sklearn.linear_model import LogisticRegression
    x, y, w = [], [], []
    for g, st, m in zip(games, states, mask):
        if not m:
            continue
        gap = math.log(set_share(st, 'home', k) / (1 - set_share(st, 'home', k))) - \
            math.log(set_share(st, 'away', k) / (1 - set_share(st, 'away', k)))
        for won, n in ((1, g['home_score']), (0, g['away_score'])):
            if n:
                x.append([gap]); y.append(won); w.append(n)
    model = LogisticRegression(C=10).fit(np.array(x), np.array(y), sample_weight=np.array(w))
    return model


def p_set_from(model, st, k):
    gap = math.log(set_share(st, 'home', k) / (1 - set_share(st, 'home', k))) - \
        math.log(set_share(st, 'away', k) / (1 - set_share(st, 'away', k)))
    return float(model.predict_proba([[gap]])[0, 1])


def points_noise(games, means, mask):
    res = np.array([[g['home_score'] - m[0], g['away_score'] - m[1]] for g, m, ok in zip(games, means, mask) if ok])
    return res.std(axis=0).tolist(), float(np.corrcoef(res.T)[0, 1])


# ---------------------------------------------------------------- one competition
def study_competition(sport, competition, games):
    import goal_prediction as gp
    games = gp.eligible(games)
    _, report, rows, games = gp.train(games, sport)       # production, refit by its own protocol
    test_ids = {r['game_id'] for r in rows}
    prod_by_id = {r['game_id']: r for r in rows}
    vstart, tstart = report['validation_start'], report['test_start']
    kind = KIND[sport]
    days = [day_of(g) if sport == 'nhl' else g['start_time_utc'][:10] for g in games]
    if sport == 'nhl':
        from goal_features import score_day
        days = [score_day(g, 'nhl').isoformat() for g in games]
    train_mask = np.array([d < vstart for d in days])
    valid_mask = np.array([vstart <= d < tstart for d in days])
    before_test = np.array([d < tstart for d in days])
    test_mask = np.array([str(g['game_id']) in test_ids for g in games])
    totals_train = [g['home_score'] + g['away_score'] for g, m in zip(games, train_mask) if m]
    fixed_line = default_line(sport, totals_train)

    def line_of(g):
        if fixed_line is not None:
            return fixed_line
        return 2 * wins_needed(g, sport) - 1.5      # bo3 -> 2.5 sets, bo5 -> 3.5 sets

    def evaluate(params_fn, mask, states=None):
        out = []
        for i in np.flatnonzero(mask):
            g = games[i]
            s = summarise(kind, sport, g, {**params_fn(i), 'line': line_of(g)})
            out.append(per_game_metrics(sport, g, s, line_of(g)))
        return out

    # League-average baseline (pregame league means only)
    base_states = sequential_states(games, 10)
    base_means = [[st['mu_home'], st['mu_away']] for st in base_states]
    ok_rows = np.array([np.isfinite(m[0]) for m in base_means])
    train_mask &= ok_rows; valid_mask &= ok_rows

    def league_params(fit_mask):
        if kind == 'count':
            return lambda i: {'means': base_means[i]}
        if kind == 'points':
            sd, corr = points_noise(games, base_means, fit_mask)
            return lambda i: {'means': base_means[i], 'sd': sd, 'corr': corr}
        share = sum(g['home_score'] for g, m in zip(games, fit_mask) if m) / max(1, sum(
            g['home_score'] + g['away_score'] for g, m in zip(games, fit_mask) if m))
        return lambda i: {'p_set': share}

    # Team-strength family, tuned on validation (proper rule = total log loss, then score log loss)
    grid = [(h, k) for h in (5, 10, 20, 40) for k in (2, 5, 10, 20)]
    rhos = [0.0] + ([-0.15, -0.1, -0.05, 0.05] if sport == 'football' else [])
    cache, tuning = {}, []

    def strength_params(h, k, rho, fit_mask):
        if h not in cache:
            cache[h] = sequential_states(games, h)
        states = cache[h]
        if kind == 'sets':
            link = fit_set_link(games, states, k, fit_mask)
            return lambda i: {'p_set': p_set_from(link, states[i], k)}
        means = [strength_means(sport, st, k, bool(g.get('neutral'))) if np.isfinite(st['mu_home']) else [1, 1]
                 for g, st in zip(games, states)]
        if kind == 'count':
            return lambda i: {'means': means[i], 'rho': rho}
        sd, corr = points_noise(games, means, fit_mask)
        return lambda i: {'means': means[i], 'sd': sd, 'corr': corr}

    for h, k in grid:
        for rho in rhos:
            res = aggregate(evaluate(strength_params(h, k, rho, train_mask), valid_mask))
            tuning.append({'half_life': h, 'shrink': k, 'rho': rho, **res})
    best = min(tuning, key=lambda r: (r['total_log_loss'], r['score_log_loss']))

    # Production, expressed as a distribution so proper scores can be compared on the same games
    def prod_params_factory():
        if kind == 'points':
            # residual spread of production estimates is unknown before test; use the league baseline spread
            sd, corr = points_noise(games, base_means, before_test & ok_rows)
            return lambda i: {'means': prod_by_id[str(games[i]['game_id'])]['expected'], 'sd': sd, 'corr': corr}
        if kind == 'count':
            return lambda i: {'means': [max(v, .05) for v in prod_by_id[str(games[i]['game_id'])]['expected']]}
        def sets(i):
            e = prod_by_id[str(games[i]['game_id'])]['expected']
            return {'p_set': e[0] / max(e[0] + e[1], 1e-9)}
        return sets

    prod_fn = prod_params_factory()
    prod_rows = []
    for i in np.flatnonzero(test_mask):                  # production point pick = its served score
        g = games[i]
        s = summarise(kind, sport, g, {**prod_fn(i), 'line': line_of(g)})
        p = prod_by_id[str(g['game_id'])]
        s['expected'], s['pick'] = p['expected'], [int(v) for v in p['score']]
        s['margin'] = s['pick'][0] - s['pick'][1]
        exp_total = sum(p['expected'])
        s['p_over'] = float(exp_total > line_of(g))      # production publishes a point total only
        prod_rows.append(per_game_metrics(sport, g, s, line_of(g)))
    league_rows = evaluate(league_params(before_test & ok_rows), test_mask)
    strength_rows = evaluate(strength_params(best['half_life'], best['shrink'], best['rho'], before_test & ok_rows), test_mask)

    prod, league, strength = aggregate(prod_rows), aggregate(league_rows), aggregate(strength_rows)
    ci = {key: paired_ci(strength_rows, prod_rows, key) for key in
          ('total_abs_error', 'total_log_loss', 'score_log_loss', 'exact', 'over_under_correct', 'total_within_band')}
    promote = (strength['total_abs_error'] < prod['total_abs_error'] and
               strength['total_log_loss'] < prod['total_log_loss'] and ci['total_abs_error'][1] < 0)
    return {'sport': sport, 'competition': competition, 'kind': kind,
            'split': {'validation_start': vstart, 'test_start': tstart, 'test_games': int(test_mask.sum()),
                      'production_split': report.get('evaluation_split')},
            'production_model': report['name'], 'over_under_line': fixed_line if fixed_line is not None else 'bo3 2.5 / bo5 3.5 sets',
            'total_band': band_for(sport), 'margin_band': margin_band_for(sport),
            'test': {'production': prod, 'league_average': league, 'team_strength': strength},
            'tuning_selected': best, 'paired_ci_team_strength_minus_production': ci,
            'promotion': {'promote': bool(promote),
                          'rule': 'lower held-out total MAE (95% range below 0) AND lower total log loss'}}


# ---------------------------------------------------------------- live ledgers (graded only)
def live_scores(goals_db, sport_lines):
    con = sqlite3.connect(goals_db)
    out = {}
    for sport, comp, payload, actual in con.execute('SELECT sport, competition, payload, actual FROM score_picks'):
        key = f'{sport}/{comp}'
        o = out.setdefault(key, {'recorded': 0, 'graded': 0, 'excluded': 0, 'pending': 0, 'rows': []})
        o['recorded'] += 1
        if actual is None:
            o['pending'] += 1; continue
        a = json.loads(actual)
        if isinstance(a, dict):
            o['excluded'] += 1; continue
        o['graded'] += 1
        p = json.loads(payload)
        pick = p.get('score') or [int(math.floor(v + .5)) for v in p['expected']]
        exp_total = sum(p['expected']); total = sum(a)
        if sport in ('tennis', 'volleyball'):
            line = 2 * max(a) - 1.5
        else:
            line = sport_lines.get(key, {'nhl': 5.5, 'football': 2.5}.get(sport))
        row = {'exact': float(list(pick) == list(a)), 'total_abs_error': abs(total - exp_total),
               'total_within_band': float(abs(total - round(exp_total)) <= band_for(sport)),
               'winner_and_margin': float(outcome(*pick) == outcome(*a) and abs((a[0] - a[1]) - (pick[0] - pick[1])) <= margin_band_for(sport))}
        if line is not None:
            row['over_under_correct'] = float((exp_total > line) == (total > line))
        if sport == 'basketball':
            row['total_within_5'] = float(abs(total - exp_total) <= 5)
        o['rows'].append(row)
    result = {}
    for key, o in out.items():
        rows = o.pop('rows')
        keys = set().union(*[r.keys() for r in rows]) if rows else set()
        o['metrics'] = {k: round(float(np.mean([r[k] for r in rows if k in r])), 4) for k in keys}
        result[key] = o
    return result


def live_winners(sports_db):
    con = sqlite3.connect(sports_db)
    out = {}
    for sport, comp, pred, result in con.execute('SELECT sport, competition, prediction, result FROM picks'):
        o = out.setdefault(f'{sport}/{comp}', {'stored': 0, 'excluded': 0, 'pending': 0, 'graded': []})
        o['stored'] += 1
        if result is None:
            o['pending'] += 1; continue
        if result == 'excluded':
            o['excluded'] += 1; continue
        p = json.loads(pred)
        probs = {'home': p.get('home_probability', 0), 'away': p.get('away_probability', 0), 'draw': p.get('draw_probability', 0) or 0}
        o['graded'].append((max(probs.values()), float(p['winner'] == result), probs.get(result, 1e-9)))
    final = {}
    for key, o in out.items():
        g = o.pop('graded')
        n = len(g)
        if not n:
            final[key] = {**o, 'graded': 0}; continue
        conf, hit, pr = map(np.array, zip(*g))
        top = np.argsort(-conf)[:max(1, int(round(n * .3)))]
        bins = np.digitize(conf, [.55, .6, .65, .7, .8])
        ece = sum(abs(conf[bins == b].mean() - hit[bins == b].mean()) * (bins == b).sum() for b in set(bins)) / n
        lo, hi = wilson(hit.sum(), n)
        final[key] = {**o, 'graded': n, 'correct': int(hit.sum()), 'accuracy': round(float(hit.mean()), 4),
                      'ci95': [lo, hi], 'naive_accuracy_all_stored': round(float(hit.sum() / (n + o['excluded'])), 4),
                      'log_loss': round(float(-np.log(np.clip(pr, 1e-9, 1)).mean()), 4),
                      'calibration_error': round(float(ece), 4), 'mean_confidence': round(float(conf.mean()), 4),
                      'top30_games': int(len(top)), 'top30_accuracy': round(float(hit[top].mean()), 4)}
    return final


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(c - h, 4), round(c + h, 4)]


def load_nhl(api_root):
    from nhl_goal_history import normalize
    rows = []
    for path in sorted((Path(api_root) / 'sources').glob('*.json')):
        rows.extend(normalize(json.loads(path.read_text())))
    return rows


def main():
    data, sports_db, goals_db = map(Path, sys.argv[1:4])
    only = sys.argv[4:] or None
    results, errors = [], {}
    targets = [('nhl', 'nhl')] + sorted((p.parent.parent.name, p.parent.name) for p in data.glob('sports/*/*/history.json')
                                       if p.parent.parent.name in KIND)
    for sport, comp in targets:
        if only and f'{sport}/{comp}' not in only and sport not in only:
            continue
        try:
            games = load_nhl(data / 'api-history') if sport == 'nhl' else json.loads((data / 'sports' / sport / comp / 'history.json').read_text())
            r = study_competition(sport, comp, games)
            results.append(r)
            t = r['test']
            print(f"{sport}/{comp}: n={r['split']['test_games']} exact P{t['production']['exact']:.3f} "
                  f"S{t['team_strength']['exact']:.3f} | MAE P{t['production']['total_abs_error']:.2f} "
                  f"S{t['team_strength']['total_abs_error']:.2f} L{t['league_average']['total_abs_error']:.2f} | O/U "
                  f"P{t['production']['over_under_correct']:.3f} S{t['team_strength']['over_under_correct']:.3f} | "
                  f"band P{t['production']['total_within_band']:.3f} S{t['team_strength']['total_within_band']:.3f} | "
                  f"LL P{t['production']['total_log_loss']:.3f} S{t['team_strength']['total_log_loss']:.3f} "
                  f"promote={r['promotion']['promote']}", flush=True)
        except Exception as exc:                          # too little data etc. is reported, not hidden
            errors[f'{sport}/{comp}'] = f'{type(exc).__name__}: {exc}'
            print(f'{sport}/{comp}: skipped ({exc})', flush=True)
    lines = {f"{r['sport']}/{r['competition']}": r['over_under_line'] for r in results
             if isinstance(r['over_under_line'], (int, float))}
    out = {'score_models': results, 'skipped': errors,
           'live_scores_graded_only': live_scores(goals_db, lines), 'live_winners_graded_only': live_winners(sports_db)}
    target = ROOT / 'docs' / ('goals_and_winners_2026_12.json' if not only else 'goals_and_winners_partial.json')
    target.write_text(json.dumps(out, indent=1, default=float))
    print('wrote', target)


if __name__ == '__main__':
    main()
