"""Data-feed fix evaluation (26 Dec 2026): live adaptive_v1 vs the same recipe retrained on the CLEAN winner feed.

Protocol (same as research/win_tune_2026_12.py of PR #44, strict walk-forward, daily refit, no leakage):
  * every model is refit each game day on games from EARLIER days only, then predicts that day;
  * selection season 2024-25 (reported, chooses nothing here: the recipe is fixed = adaptive_v1, C=0.03,
    season half-life 4); test seasons 2025-26 and 2026-27 to date;
  * "adaptive_v1 (live)": trained on today's stored rows (shootout fast Elo = 0, no venue time zones) and fed the
    values the live server computes; "clean_v1": the identical recipe, trained AND fed from
    nhl_winner_feed.clean_history (shootout winner +1 goal, real venue UTC offsets).
Ship rule: clean_v1 must beat live on BOTH test seasons in accuracy AND log loss, with the 95% bootstrap range of the
log-loss gain above 0, otherwise the switch stays off.

Run:  .venv/bin/python research/data_feed_eval_2026_12.py --data DATA_ROOT [--out docs/data_feed_eval_2026_12.json]
DATA_ROOT holds active_model.json, the release it points to and winner_feed/game_winner_feed.csv.
"""
import argparse
import json
import sys
import time
import warnings
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import NHL  # noqa: E402
import nhl_context_features as cf  # noqa: E402
import nhl_win_adaptive as wa  # noqa: E402
import nhl_winner_feed as wf  # noqa: E402

TUNE, TESTS = 20242025, (20252026, 20262027)
BANDS = [(.5, .55), (.55, .6), (.6, .65), (.65, 1.01)]


def build_rows(game, teams, goalies):
    base = NHL.assemble_dataset(game, NHL.build_team_features(game, teams), NHL.build_goalie_features(game, goalies))
    ctx = cf.add_context(base, game, teams, goalies)
    rows, _ = NHL.model_inputs(ctx)
    rows = wa.add_adaptive(rows, game, teams, goalies)
    rows = rows.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)
    rows['day'] = pd.to_datetime(rows.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    return rows[rows.season >= 20092010].reset_index(drop=True)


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



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--out', type=Path, default=ROOT / 'docs' / 'data_feed_eval_2026_12.json')
    ap.add_argument('--jobs', type=int, default=6)
    args = ap.parse_args()
    t0 = time.time()
    pointer = json.loads((args.data / 'active_model.json').read_text())
    game, teams, goalies, _ = NHL.load_and_clean(args.data / pointer['data_dir'].replace('data/', '', 1))
    bundle = joblib.load(args.data / pointer['model'].replace('data/', '', 1))  # our own trained bundle
    cols = list(bundle['feat_cols']) + wa.ALL_COLUMNS
    feed = wf.load(args.data)
    clean_game = wf.clean_history(game, feed)
    leaky = build_rows(game, teams, goalies)
    served = leaky.copy()
    served['diff_elo_fast'] = live_fast_elo_pregame(game, served)
    clean = build_rows(clean_game, teams, goalies).set_index('game_id').loc[leaky.game_id].reset_index()
    assert (clean.home_win.to_numpy() == leaky.home_win.to_numpy()).all()
    print('rows', len(leaky), 'built', round(time.time() - t0), 's', clean_game.attrs, flush=True)
    recent = clean.season >= 20202021
    res = {'protocol': __doc__, 'data_last_day': str(leaky.day.max()), 'feed': clean_game.attrs,
           'inputs_changed_since_2020': {c: round(float((clean.loc[recent, c] != served.loc[recent, c]).mean()), 4)
                                         for c in cols}, 'seasons': {}}
    model = Model(cols, 'lr', .03, 4.)
    jobs = [(name, s) for s in (TUNE,) + TESTS for name in ('live', 'clean')]
    outs = Parallel(n_jobs=args.jobs)(delayed(walk)(leaky if n == 'live' else clean, model, s, 1,
                                                    served if n == 'live' else clean) for n, s in jobs)
    probs = dict(zip(jobs, outs))
    for s in (TUNE,) + TESTS:
        y = leaky.loc[probs[('live', s)].index, 'home_win']
        res['seasons'][str(s)] = {'role': 'selection (reported only)' if s == TUNE else 'test',
                                  'adaptive_v1 (live)': metrics(y, probs[('live', s)]),
                                  'clean_v1': metrics(y, probs[('clean', s)]),
                                  'clean_vs_live': bootstrap(y, probs[('clean', s)], probs[('live', s)])}
        r = res['seasons'][str(s)]
        print(s, 'live', r['adaptive_v1 (live)']['accuracy'], r['adaptive_v1 (live)']['log_loss'], 'clean',
              r['clean_v1']['accuracy'], r['clean_v1']['log_loss'], r['clean_vs_live'], flush=True)
    tests = [res['seasons'][str(s)]['clean_vs_live'] for s in TESTS]
    res['ship'] = bool(all(t['accuracy_gain'] > 0 and t['log_loss_gain'] > 0 and t['log_loss_gain_ci95'][0] > 0
                           for t in tests))
    args.out.write_text(json.dumps(res, indent=1, default=str))
    print('ship', res['ship'], 'wrote', args.out, round(time.time() - t0), 's')


if __name__ == '__main__':
    main()
