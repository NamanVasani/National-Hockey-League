"""December 2026 NHL score (goals) study: Poisson baselines vs team-strength models, same split as the win study.

train < 2024-25 (alpha by rolling-origin CV), select on 2024-25, test once on 2025-26. Features use only earlier
games (reuses the win study's leakage-tested families). Also summarises the live score-pick ledger for every
sport from a read-only copy. Writes docs/goal_model_study_2026_12.json.
Run:  .venv/bin/python research/goal_model_study_2026_12.py [goals sqlite copy]
"""
import json
import sqlite3
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import nbinom, poisson
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import NHL  # noqa: E402
import win_feature_families as wf  # noqa: E402
from model_study_2026_12 import CV_SEASONS, TEST, VALID  # noqa: E402

MAX_GOALS = 15


def side_frame(data, ts, side):
    """Team-level rows for one side: own attack and opponent defence (all pregame)."""
    other = 'away' if side == 'home' else 'home'
    cols = ['gf_ewm', 'ga_ewm', 'sf_ewm', 'sa_ewm', 'pp_pct20', 'pk_pct20']
    own = ts[ts.HoA == side].set_index('game_id')[cols]
    opp = ts[ts.HoA == other].set_index('game_id')[cols]
    f = pd.DataFrame(index=data.game_id)
    f['attack'], f['opp_defence'] = own.gf_ewm.reindex(f.index), opp.ga_ewm.reindex(f.index)
    f['shots_for'], f['opp_shots_against'] = own.sf_ewm.reindex(f.index), opp.sa_ewm.reindex(f.index)
    f['pp'], f['opp_pk'] = own.pp_pct20.reindex(f.index), opp.pk_pct20.reindex(f.index)
    f['opp_save'] = data.set_index('game_id')[other + '_roll_save_pct'].reindex(f.index) / 100
    f['is_home'] = 1.0 if side == 'home' else 0.0
    f['b2b'] = data.set_index('game_id')[side + '_back_to_back'].reindex(f.index)
    f['elo_edge'] = data.set_index('game_id')['diff_elo'].reindex(f.index) * (1 if side == 'home' else -1)
    return f.reset_index(drop=True)


def build():
    game, teams_stats, goalie_stats, _ = NHL.load_and_clean(ROOT / 'data/processed')
    ts_nhl = NHL.build_team_features(game, teams_stats)
    data, base = NHL.model_inputs(NHL.assemble_dataset(game, ts_nhl, NHL.build_goalie_features(game, goalie_stats)))
    data, fam = wf.add_families(data, game, teams_stats, goalie_stats)
    ts, _ = wf.team_families(wf.team_game_table(game, teams_stats))
    g = ts.groupby('team_id')
    for src, name in (('goals', 'gf_ewm'), ('goals_against', 'ga_ewm'), ('shots', 'sf_ewm'), ('shots_against', 'sa_ewm')):
        ts[name] = g[src].transform(lambda x: x.shift(1).ewm(halflife=10, min_periods=5).mean())
    goals = game.set_index('game_id')[['home_goals', 'away_goals']]
    data = data.join(goals, on='game_id')
    long = []
    for side in ('home', 'away'):
        f = side_frame(data, ts, side)
        f['goals'] = data[side + '_goals'].to_numpy()
        f['season'], f['row'] = data.season.to_numpy(), np.arange(len(data))
        long.append(f)
    long = pd.concat(long, ignore_index=True).dropna()
    complete = long.row.value_counts()
    long = long[long.row.isin(complete[complete == 2].index)]
    return data, long


def poisson_model(alpha):
    return make_pipeline(StandardScaler(), PoissonRegressor(alpha=alpha, max_iter=3000))


FEATURES = {'league_average': ['is_home'],
            'team_strength': ['is_home', 'attack', 'opp_defence'],
            'team_strength_plus': ['is_home', 'attack', 'opp_defence', 'shots_for', 'opp_shots_against', 'pp',
                                   'opp_pk', 'opp_save', 'b2b', 'elo_edge']}


def score_metrics(lam_h, lam_a, gh, ga, dispersion=None):
    """Exact-score hit, total MAE, over/under 5.5 accuracy, joint-score log loss, P(over) calibration."""
    k = np.arange(MAX_GOALS + 1)
    if dispersion:  # negative binomial with the given size parameter
        pmf = lambda lam: nbinom.pmf(k[None, :], dispersion, dispersion / (dispersion + lam[:, None]))
    else:
        pmf = lambda lam: poisson.pmf(k[None, :], lam[:, None])
    ph, pa = pmf(lam_h), pmf(lam_a)
    joint = ph[:, :, None] * pa[:, None, :]
    flat = joint.reshape(len(gh), -1).argmax(1)
    mode_h, mode_a = flat // (MAX_GOALS + 1), flat % (MAX_GOALS + 1)
    totals = k[:, None] + k[None, :]
    p_over = (joint * (totals[None] > 5.5)).sum((1, 2))
    actual_total = gh + ga
    gh_c, ga_c = np.minimum(gh, MAX_GOALS), np.minimum(ga, MAX_GOALS)
    p_actual = np.clip(joint[np.arange(len(gh)), gh_c, ga_c], 1e-12, 1)
    bins = pd.cut(p_over, [0, .4, .5, .6, 1])
    calib = pd.DataFrame({'b': bins, 'p': p_over, 'y': actual_total > 5.5}).groupby('b', observed=True).agg(
        games=('y', 'size'), predicted=('p', 'mean'), actual=('y', 'mean')).round(3).reset_index()
    calib['b'] = calib.b.astype(str)
    return {'exact_score_hit': round(float(((mode_h == gh) & (mode_a == ga)).mean()), 4),
            'total_goals_mae': round(float(np.abs(lam_h + lam_a - actual_total).mean()), 4),
            'over_under_5_5_accuracy': round(float(((p_over >= .5) == (actual_total > 5.5)).mean()), 4),
            'score_log_loss': round(float(-np.log(p_actual).mean()), 4),
            'over_5_5_calibration': calib.to_dict('records')}


def fit_predict(cols, alpha, train, test):
    m = poisson_model(alpha).fit(train[cols], train.goals)
    return m.predict(test[cols])


def pair(test, lam):
    t = test.assign(lam=lam)
    h, a = t[t.is_home == 1].sort_values('row'), t[t.is_home == 0].sort_values('row')
    return h.lam.to_numpy(), a.lam.to_numpy(), h.goals.to_numpy().astype(int), a.goals.to_numpy().astype(int)


def live_ledger(db):
    if not db or not Path(db).exists():
        return None
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    out = {}
    for sport, payload, actual in con.execute('SELECT sport, payload, actual FROM score_picks WHERE actual IS NOT NULL'):
        p, a = json.loads(payload), json.loads(actual)
        if not isinstance(a, list) or len(a) != 2 or not p.get('rounded'):
            continue
        r = out.setdefault(sport, {'picks': 0, 'exact': 0, 'within_tol': 0, 'total_abs_err': 0.0})
        r['picks'] += 1
        r['exact'] += p['rounded'] == a
        tol = p.get('tolerance', 0)
        r['within_tol'] += all(abs(x - y) <= tol for x, y in zip(p['rounded'], a))
        r['total_abs_err'] += abs(sum(p.get('expected', p['rounded'])) - sum(a))
    return {s: {'picks': r['picks'], 'exact_score_hit': round(r['exact'] / r['picks'], 4),
                'both_within_tolerance': round(r['within_tol'] / r['picks'], 4),
                'total_mae': round(r['total_abs_err'] / r['picks'], 3)} for s, r in out.items()}


def main(db=None):
    data, long = build()
    train, valid, test = long[long.season < VALID], long[long.season == VALID], long[long.season == TEST]
    assert train.season.max() < VALID < test.season.min()
    report = {'games': {'train': len(train) // 2, 'validation': len(valid) // 2, 'test': len(test) // 2}}
    sel = {}
    for name, cols in FEATURES.items():
        cv = {a: np.mean([score_metrics(*pair(train[train.season == s], fit_predict(cols, a, train[train.season < s], train[train.season == s])))['score_log_loss']
                          for s in CV_SEASONS]) for a in (1e-4, 1e-2, 1.)}
        alpha = min(cv, key=cv.get)
        sel[name] = {'alpha': alpha, 'validation': score_metrics(*pair(valid, fit_predict(cols, alpha, train, valid)))}
    report['selection_validation'] = sel
    best = min((n for n in FEATURES if n != 'league_average'), key=lambda n: sel[n]['validation']['score_log_loss'])
    refit = pd.concat([train, valid])
    goals = refit.goals
    report['dispersion'] = {'mean': round(float(goals.mean()), 3), 'variance': round(float(goals.var()), 3),
                            'note': 'variance ~ mean means Poisson is adequate; negative binomial adds little'}
    tests = {}
    for name in ('league_average', best):
        lam = fit_predict(FEATURES[name], sel[name]['alpha'], refit, test)
        tests[name] = score_metrics(*pair(test, lam))
        if name == best:
            size = max(5., goals.mean() ** 2 / max(goals.var() - goals.mean(), 1e-3))
            tests[name + '_negative_binomial'] = score_metrics(*pair(test, lam), dispersion=size)
    report['selected'] = best
    report['test'] = tests
    report['live_score_ledger_all_sports'] = live_ledger(db)
    report['note'] = ('The production NHL score model was evaluated by its own sequential protocol on games from '
                      '2021-12-31 (exact-match 7.3%, total MAE 1.99, constant-score baseline 6.7% / 2.00); it was not '
                      'refit on this split, so no paired comparison and no promotion is claimed.')
    out = ROOT / 'docs' / 'goal_model_study_2026_12.json'
    out.write_text(json.dumps(report, indent=2, default=float) + '\n')
    print(json.dumps({k: report[k] for k in ('games', 'selected', 'dispersion', 'live_score_ledger_all_sports')}, indent=1))
    for n, m in tests.items():
        print(n, {k: v for k, v in m.items() if k != 'over_5_5_calibration'})
    return report


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
