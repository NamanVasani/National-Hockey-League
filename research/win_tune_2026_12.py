"""Winner-model tuning study (26 Dec 2026). Goal model untouched.

Protocol (strict, no leakage):
  * Walk-forward with a DAILY refit: for every game day, models are fitted only on games from earlier days,
    then that day's games are predicted. Every input is already built from earlier games only.
  * Selection uses season 2024-25 ONLY (walk-forward inside 2024-25). Seasons 2025-26 and 2026-27-to-date are
    test seasons and choose nothing.
  * Recalibration (Platt) for a test season is fitted on the walk-forward outputs of the season before it.
  * Baselines: always-home, OLD (pre-24-Dec live recipe), adaptive_v1 (live since 24 Dec).

Run:  .venv/bin/python research/win_tune_2026_12.py [--cache PKL] [--out JSON]
"""
import argparse
import json
import pickle
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import nhl_win_adaptive as wa  # noqa: E402

TUNE, TESTS = 20242025, (20252026, 20262027)
BANDS = [(.5, .55), (.55, .6), (.6, .65), (.65, 1.01)]


# ------------------------------------------------------------------------------------------ extra inputs
def elo_table(game, k, home, carry, mov, home_win=None):
    """Pregame home-minus-away Elo (+ home edge) per game_id; ratings updated after each game.

    home: fixed Elo points, or 'season' = edge from this season's home-win rate known before that day.
    """
    g = game.drop_duplicates('game_id')
    g = g[g.game_id.isin(home_win.index)] if home_win is not None else g[g.home_goals != g.away_goals]
    g = g.sort_values(['date_time_GMT', 'game_id'])
    rates = wa.season_home_rates(game) if home == 'season' else None
    days = pd.to_datetime(g.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date.to_numpy()
    ratings, last, out = {}, {}, {}
    for (gid, s, h_id, a_id, hg, ag), day in zip(g[['game_id', 'season', 'home_team_id', 'away_team_id',
                                                    'home_goals', 'away_goals']].itertuples(index=False), days):
        for t in (h_id, a_id):
            if last.get(t) not in (None, s):
                ratings[t] = 1500 + carry * (ratings[t] - 1500)
            last[t] = s
        h, a = ratings.get(h_id, 1500.), ratings.get(a_id, 1500.)
        if rates is not None:
            r = wa.home_rate(rates, s, day)
            edge = 400 * np.log10(r / (1 - r))
        else:
            edge = home
        diff = h + edge - a
        out[gid] = diff
        exp = 1 / (1 + 10 ** (-diff / 400))
        won = float(home_win[gid]) if home_win is not None else float(hg > ag)
        mult = np.log1p(max(1, abs(hg - ag))) * 2.2 / ((diff if won else -diff) * .001 + 2.2) if mov else 1.0
        ch = k * mult * (won - exp)
        ratings[h_id], ratings[a_id] = h + ch, a - ch
    return out


def live_fast_elo_pregame(game, rows):
    """diff_elo_fast exactly as the live server computes it for an upcoming game: ratings skip shootout games
    (wa.fast_elo), but every game gets its real pregame value. Training rows from wa.add_adaptive instead hold 0 for
    shootout games -- a value that depends on the result (leak) and that the server never produces."""
    rates = wa.season_home_rates(game)
    g = game.drop_duplicates('game_id')
    g = g[g.game_id.isin(set(rows.game_id))].sort_values(['date_time_GMT', 'game_id'])
    days = pd.to_datetime(g.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date.to_numpy()
    ratings, last, out = {}, {}, {}
    for r, day in zip(g.itertuples(), days):
        for t in (r.home_team_id, r.away_team_id):
            if last.get(t) not in (None, r.season):
                ratings[t] = 1500 + wa.ELO_CARRY * (ratings[t] - 1500)
            last[t] = r.season
        h, a = ratings.get(r.home_team_id, 1500.), ratings.get(r.away_team_id, 1500.)
        out[r.game_id] = h - a
        if r.home_goals == r.away_goals:
            continue
        p = wa.home_rate(rates, r.season, day)
        exp = 1 / (1 + 10 ** (-(h + 400 * np.log10(p / (1 - p)) - a) / 400))
        ch = wa.ELO_K * np.log1p(abs(r.home_goals - r.away_goals)) * (float(r.home_goals > r.away_goals) - exp) * 2
        ratings[r.home_team_id], ratings[r.away_team_id] = h + ch, a - ch
    return rows.game_id.map(out).astype(float).fillna(0.)


def elo_logloss(rows, table, season):
    sub = rows[rows.season == season]
    d = sub.game_id.map(table).fillna(0.).to_numpy(float)
    p = 1 / (1 + 10 ** (-d / 400))
    return log_loss(sub.home_win, np.clip(p, 1e-6, 1 - 1e-6))


# ------------------------------------------------------------------------------------------------- models
class Model:
    """kind: 'lr' | 'hgb' | 'ens'; half-life in seasons for sample weights (None = equal)."""

    def __init__(self, cols, kind='lr', C=.03, half_life=4., hgb=None):
        self.cols, self.kind, self.C, self.half_life, self.hgb = cols, kind, C, half_life, hgb or {}

    def _weights(self, train):
        if not self.half_life:
            return None
        age = (train.season.max() // 10000) - (train.season // 10000)
        return np.power(.5, age.to_numpy() / self.half_life)

    def fit_predict(self, train, test):
        w = self._weights(train)
        X, y, Xt = train[self.cols].to_numpy(float), train.home_win.to_numpy(), test[self.cols].to_numpy(float)
        ps = []
        if self.kind in ('lr', 'ens'):
            m = make_pipeline(StandardScaler(), LogisticRegression(C=self.C, max_iter=3000))
            m.fit(X, y, logisticregression__sample_weight=w)
            ps.append(m.predict_proba(Xt)[:, 1])
        if self.kind in ('hgb', 'ens'):
            params = dict(max_iter=200, learning_rate=.03, max_depth=3, min_samples_leaf=200, l2_regularization=1.,
                          random_state=0)
            params.update(self.hgb)
            m = HistGradientBoostingClassifier(**params).fit(X, y, sample_weight=w)
            ps.append(m.predict_proba(Xt)[:, 1])
        return np.mean(ps, axis=0)


def walk(rows, model, season, step_days=1, test_rows=None):
    """Refit every `step_days` game days on games from earlier days only. test_rows: frame the predicted games'
    inputs come from (same index), e.g. live-served values while training uses the stored training rows."""
    test = (rows if test_rows is None else test_rows)[rows.season == season]
    days = sorted(test.day.unique())
    out = pd.Series(np.nan, index=test.index)
    for i in range(0, len(days), step_days):
        block_days = days[i:i + step_days]
        block = test[test.day.isin(block_days)]
        train = rows[rows.day < block_days[0]]
        assert train.day.max() < block.day.min()
        out.loc[block.index] = model.fit_predict(train, block)
    return out


def always_home(rows, season):
    test = rows[rows.season == season]
    out = pd.Series(np.nan, index=test.index)
    for day, block in test.groupby('day'):
        out.loc[block.index] = rows[rows.day < day].home_win.mean()
    return out


def platt(prev_p, prev_y):
    """Fit logit-space a*logit(p)+b on an EARLIER season's walk-forward outputs."""
    z = np.log(np.clip(prev_p, 1e-6, 1 - 1e-6) / (1 - np.clip(prev_p, 1e-6, 1 - 1e-6)))
    lr = LogisticRegression(C=1e6).fit(z.reshape(-1, 1), prev_y)

    def apply(p):
        zz = np.log(np.clip(p, 1e-6, 1 - 1e-6) / (1 - np.clip(p, 1e-6, 1 - 1e-6)))
        return lr.predict_proba(zz.reshape(-1, 1))[:, 1]
    return apply, (float(lr.coef_[0, 0]), float(lr.intercept_[0]))


# ------------------------------------------------------------------------------------------------ metrics
def metrics(y, p):
    y, p = np.asarray(y).astype(int), np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    pick = p >= .5
    hit = pick == y.astype(bool)
    conf = np.maximum(p, 1 - p)
    bands = {}
    for lo, hi in BANDS:
        m = (conf >= lo) & (conf < hi)
        bands[f'{int(lo*100)}-{min(int(hi*100), 100)}'] = {'games': int(m.sum()),
                                                           'accuracy': round(float(hit[m].mean()), 4) if m.any() else None}
    # calibration: 10 equal-count bins of home-win probability, expected calibration error
    order = np.argsort(p)
    ece = sum(abs(p[b].mean() - y[b].mean()) * len(b) for b in np.array_split(order, 10)) / len(p)
    return {'games': int(len(y)), 'accuracy': round(float(hit.mean()), 4), 'log_loss': round(float(log_loss(y, p, labels=[0, 1])), 4),
            'brier': round(float(brier_score_loss(y, p)), 4), 'ece': round(float(ece), 4),
            'home_pick_rate': round(float(pick.mean()), 4), 'home_win_rate': round(float(y.mean()), 4), 'bands': bands}


def bootstrap(y, p_new, p_old, n=2000, seed=0):
    """95% CI of (new - old) accuracy and (old - new) log loss, resampling games."""
    rng = np.random.default_rng(seed)
    y = np.asarray(y).astype(int)
    pn, po = np.clip(np.asarray(p_new, float), 1e-6, 1 - 1e-6), np.clip(np.asarray(p_old, float), 1e-6, 1 - 1e-6)
    hn, ho = ((pn >= .5) == y).astype(float), ((po >= .5) == y).astype(float)
    ln = -(y * np.log(pn) + (1 - y) * np.log(1 - pn))
    lo = -(y * np.log(po) + (1 - y) * np.log(1 - po))
    idx = rng.integers(0, len(y), size=(n, len(y)))
    acc = (hn[idx] - ho[idx]).mean(1)
    ll = (lo[idx] - ln[idx]).mean(1)
    q = lambda a: [round(float(np.percentile(a, 2.5)), 4), round(float(np.percentile(a, 97.5)), 4)]
    return {'accuracy_gain': round(float((hn - ho).mean()), 4), 'accuracy_gain_ci95': q(acc),
            'log_loss_gain': round(float((lo - ln).mean()), 4), 'log_loss_gain_ci95': q(ll)}


# --------------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', type=Path, required=True, help='pickle from the build step (rows, old_cols, old_C, game)')
    ap.add_argument('--out', type=Path, default=ROOT / 'docs' / 'win_tune_2026_12.json')
    ap.add_argument('--jobs', type=int, default=8)
    args = ap.parse_args()
    t0 = time.time()
    c = pickle.load(open(args.cache, 'rb'))  # our own local build cache, never downloaded data
    rows, old_cols, old_C, game = c['rows'], c['old_cols'], c['old_C'], c['game']
    adaptive_cols = old_cols + wa.ALL_COLUMNS
    leaky = rows.copy()                                   # what live adaptive_v1 is trained on
    rows = rows.copy()
    rows['diff_elo_fast'] = live_fast_elo_pregame(game, rows)  # what the live server feeds it
    so = (leaky.diff_elo_fast == 0) & (rows.diff_elo_fast != 0)
    home_win = rows.set_index('game_id').home_win
    res = {'protocol': __doc__, 'data_last_day': str(rows.day.max()), 'selection': {}, 'test': {}}

    # ---- 1. Elo grid, standalone Elo log loss on 2024-25 (selection season only)
    grid = [(k, h, cy, mv) for k in (6, 8, 10, 12, 15, 20, 25, 30) for h in (0, 25, 35, 50, 'season')
            for cy in (1., .75, .5) for mv in (0, 1)]
    tables = Parallel(n_jobs=args.jobs)(delayed(elo_table)(game, *g, home_win) for g in grid)
    scores = sorted(((elo_logloss(rows, t, TUNE), g, i) for i, (t, g) in enumerate(zip(tables, grid))), key=lambda x: x[0])
    res['selection']['elo_top5'] = [{'log_loss': round(s, 4), 'K': g[0], 'home': g[1], 'carry': g[2], 'mov': g[3]}
                                    for s, g, _ in scores[:5]]
    live_like = grid.index((20, 35, 1., 0))
    res['selection']['elo_live_settings'] = round(elo_logloss(rows, tables[live_like], TUNE), 4)
    res['leak'] = {'shootout_rows_with_zero_fast_elo': int(so.sum())}
    rows['diff_elo_tuned'] = rows.game_id.map(tables[scores[0][2]]).astype(float).fillna(0.)
    print('elo', res['selection']['elo_top5'][:3], 'live', res['selection']['elo_live_settings'], round(time.time() - t0), flush=True)

    # ---- 2. candidate models, scored by walk-forward on 2024-25 only
    tuned_cols = adaptive_cols + ['diff_elo_tuned']
    lean_cols = ['diff_elo_tuned', 'season_home_logit', 'diff_gd_ewm_season', 'diff_last10_win', 'diff_pp_ewm',
                 'diff_pk_ewm', 'diff_sv_ewm', 'diff_shot_share_ewm', 'diff_points_pct', 'diff_season_gd_pg',
                 'diff_last_gsax', 'diff_days_rest', 'diff_back_to_back', 'diff_tz_shift', 'diff_shot_share20']
    cands = {'adaptive_v1': Model(adaptive_cols, 'lr', .03, 4.), 'adaptive_v1 clean retrain': Model(adaptive_cols, 'lr', .03, 4.)}
    for C in (.003, .01, .03, .1):
        for hl in (None, 2., 4.):
            cands[f'lr_all+elo C={C} hl={hl}'] = Model(tuned_cols, 'lr', C, hl)
            cands[f'lr_lean C={C} hl={hl}'] = Model(lean_cols, 'lr', C, hl)
    for lr_ in (.03,):
        for leaf in (200, 500):
            cands[f'hgb_lean leaf={leaf}'] = Model(lean_cols, 'hgb', half_life=4., hgb={'min_samples_leaf': leaf})
            cands[f'ens_lean leaf={leaf}'] = Model(lean_cols, 'ens', .03, 4., hgb={'min_samples_leaf': leaf})
    names = list(cands)
    outs = Parallel(n_jobs=args.jobs)(delayed(walk)(leaky if n == 'adaptive_v1' else rows, cands[n], TUNE, 1,
                                                    rows) for n in names)
    y_tune = rows.loc[rows.season == TUNE, 'home_win']
    sel = {n: metrics(y_tune, o) for n, o in zip(names, outs)}
    res['selection']['candidates'] = {n: {k: sel[n][k] for k in ('accuracy', 'log_loss', 'brier', 'home_pick_rate')} for n in names}
    ranked = sorted((n for n in names if not n.startswith('adaptive_v1')), key=lambda n: sel[n]['log_loss'])
    for n in ranked[:8]:
        print(f'{n:35s} {sel[n]["accuracy"]} {sel[n]["log_loss"]} home {sel[n]["home_pick_rate"]}', flush=True)
    for n in ('adaptive_v1', 'adaptive_v1 clean retrain'):
        print(n, sel[n]['accuracy'], sel[n]['log_loss'], sel[n]['home_pick_rate'], round(time.time() - t0), flush=True)
    best = ranked[0]
    res['selection']['chosen'] = best
    # Platt on/off decided on 2024-25 too: calibrate 2024-25 with 2023-24 walk-forward outputs.
    prev_tune = walk(rows, cands[best], TUNE - 10001)
    fn, coef = platt(prev_tune.to_numpy(), rows.loc[prev_tune.index, 'home_win'].to_numpy())
    best_out = outs[names.index(best)]
    cal_ll = log_loss(y_tune, fn(best_out.to_numpy()))
    use_platt = cal_ll < sel[best]['log_loss'] - 1e-4
    res['selection']['platt'] = {'tune_log_loss_raw': sel[best]['log_loss'], 'tune_log_loss_platt': round(cal_ll, 4),
                                 'coef_from_2023_24': coef, 'use': bool(use_platt)}
    print('chosen', best, 'platt', res['selection']['platt'], flush=True)

    # ---- 3. test seasons (nothing chosen here)
    pool = {'always_home': None, 'OLD (pre-24-Dec)': Model(old_cols, 'lr', old_C, None),
            'adaptive_v1 (live)': cands['adaptive_v1'], 'adaptive_v1 clean retrain': cands['adaptive_v1 clean retrain'],
            f'NEW: {best}': cands[best]}
    probs = {}
    for season in TESTS:
        jobs = {n: m for n, m in pool.items() if m is not None}
        o = Parallel(n_jobs=args.jobs)(delayed(walk)(leaky if m is cands['adaptive_v1'] else rows, m, s, 1, rows) for m, s in
                                       [(m, season) for m in jobs.values()] + ([(cands[best], season - 10001)] if use_platt else []))
        for n, out in zip(jobs, o):
            probs[(n, season)] = out
        probs[('always_home', season)] = always_home(rows, season)
        if use_platt:
            prev = o[-1]
            fn, coef = platt(prev.to_numpy(), rows.loc[prev.index, 'home_win'].to_numpy())
            probs[(f'NEW: {best} + Platt', season)] = pd.Series(fn(probs[(f'NEW: {best}', season)].to_numpy()),
                                                              index=probs[(f'NEW: {best}', season)].index)
        y = rows.loc[rows.season == season, 'home_win']
        res['test'][str(season)] = {n: metrics(y, p) for (n, s), p in probs.items() if s == season}
        for n, m in res['test'][str(season)].items():
            print(f'{season} {n:45s} acc {m["accuracy"]} ll {m["log_loss"]} brier {m["brier"]} ece {m["ece"]} home {m["home_pick_rate"]}/{m["home_win_rate"]}', flush=True)
        live = probs[('adaptive_v1 (live)', season)]
        res['test'][str(season)]['_vs_adaptive_v1'] = {n: bootstrap(y, p, live) for (n, s), p in probs.items()
                                                      if s == season and (n.startswith('NEW') or 'clean' in n)}
        # train-vs-test gap for the chosen model (in-sample fit on all games before the season)
        train = rows[rows.season < season]
        ins = cands[best].fit_predict(train, train)
        res['test'][str(season)]['_overfit_check'] = {'train_log_loss': round(log_loss(train.home_win, ins), 4),
                                                      'train_accuracy': round(float(((ins >= .5) == train.home_win).mean()), 4)}
    args.out.write_text(json.dumps(res, indent=1, default=str))
    pd.DataFrame({f'{n}|{s}': p for (n, s), p in probs.items()}).to_csv(args.out.with_suffix('.probabilities.csv'))
    print('wrote', args.out, round(time.time() - t0), 's')


if __name__ == '__main__':
    main()
