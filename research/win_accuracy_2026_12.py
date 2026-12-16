"""December 2026 NHL winner-accuracy study: why picks fail, and honest walk-forward tries to improve them.

Protocol (no leakage; asserted in code):
  * Walk-forward over five held-out seasons, 2021-22 .. 2025-26. For held-out season S every model is fitted
    only on regular-season games of seasons before S, then scored once on S.
  * Anything tuned (logistic C, boosting settings, calibrators, ensemble choice) is chosen on season S-1 with a
    model fitted on seasons before S-1 ("inner validation"). Season S never chooses anything.
  * Every input for a game uses only games that finished before it (production features + the
    research/win_feature_families.py families, which shift every team series by one game).
  * The current season 2026-27 to date is reported separately as an extra unseen check (models fit on <= 2025-26).
  * Production = the live estimator (clone of the active bundle's model) refit the same way on the same inputs.
  * Adoption rule, fixed before looking at held-out results: a candidate replaces production only if, pooled over
    the five held-out seasons, it has HIGHER accuracy AND LOWER log loss, AND it is not worse on accuracy in a
    majority (>= 3 of 5) of the seasons. It must also be usable live (no "actual starter" oracle).

Run:  .venv/bin/python research/win_accuracy_2026_12.py
Writes docs/win_accuracy_2026_12.json (numbers used by docs/WIN_MODEL_DIAGNOSIS_2026_12.md).
"""
import json
import sqlite3
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import NHL  # noqa: E402
import win_feature_families as wf  # noqa: E402

HELD_OUT = [20212022, 20222023, 20232024, 20242025, 20252026]
CURRENT = 20262027
LIVE_START = '2026-10-08'
C_GRID = [0.003, 0.01, 0.03, 0.1, 1.0]
HGB_GRID = [(7, 0.03, 200), (15, 0.03, 200), (15, 0.05, 300), (31, 0.03, 300)]
OUT = ROOT / 'docs' / 'win_accuracy_2026_12.json'


# ----------------------------------------------------------------------------------------------- data
def active_release():
    pointer = json.loads((ROOT / 'data' / 'active_model.json').read_text())
    return ROOT / pointer['data_dir'], ROOT / pointer['model']


def build():
    data_dir, model_path = active_release()
    game, teams_stats, goalie_stats, _ = NHL.load_and_clean(data_dir)
    ts = NHL.build_team_features(game, teams_stats)
    data, base = NHL.model_inputs(NHL.assemble_dataset(game, ts, NHL.build_goalie_features(game, goalie_stats)))
    data, families = wf.add_families(data, game, teams_stats, goalie_stats)
    family_cols = sorted({c for cols in families.values() for c in cols})
    # Early-season / first-meeting gaps have no prior value: a neutral 0 difference (decided before testing).
    data[family_cols] = data[family_cols].astype(float).fillna(0.0)
    # Diagnosis-only columns (never model inputs).
    # How the game ended: the official feed's settled_in (only stored from 2026-27 on), else the outcome text.
    settled = teams_stats.drop_duplicates('game_id').set_index('game_id')['settled_in'].reindex(data.game_id)
    outcome = game.set_index('game_id')['outcome'].reindex(data.game_id).fillna('')
    parsed = np.where(outcome.str.contains(' OT'), 'OT', np.where(outcome.str.contains(' SO'), 'SO',
                      np.where(outcome.str.contains(' REG'), 'REG', 'unknown')))
    data['decided_in'] = np.where(settled.isin(['REG', 'OT', 'SO']).to_numpy(), settled.to_numpy(), parsed)
    data = data.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)
    for side in ('home', 'away'):
        key = data[side + '_team_id'].astype(str) + '_' + data.season.astype(str)
        data[side + '_games_played'] = data.groupby(key).cumcount()  # only counts as home/away side; see below
    # Season games played per team (either side), prior to this game.
    long = pd.concat([data[['game_id', 'season', 'date_time_GMT', 'home_team_id']].rename(columns={'home_team_id': 'team'}),
                      data[['game_id', 'season', 'date_time_GMT', 'away_team_id']].rename(columns={'away_team_id': 'team'})])
    long = long.sort_values(['date_time_GMT', 'game_id'])
    long['gp'] = long.groupby(['team', 'season']).cumcount()
    gp = long.set_index(['game_id', 'team'])['gp']
    data['home_gp'] = gp.reindex(pd.MultiIndex.from_arrays([data.game_id, data.home_team_id])).to_numpy()
    data['away_gp'] = gp.reindex(pd.MultiIndex.from_arrays([data.game_id, data.away_team_id])).to_numpy()
    data = data.drop(columns=['home_games_played', 'away_games_played'])
    return data, base, families, model_path


# -------------------------------------------------------------------------------------------- models
def logistic(c):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=3000))


def hgb(leaves, lr, iters):
    return HistGradientBoostingClassifier(max_leaf_nodes=leaves, learning_rate=lr, max_iter=iters,
                                          min_samples_leaf=60, l2_regularization=5.0, random_state=42)


def fit_predict(template, train, test, cols):
    model = clone(template).fit(train[cols], train.home_win)
    return model.predict_proba(test[cols])[:, 1]


def clip(p):
    return np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)


def ece(y, p, bins=10):
    y, p = np.asarray(y, float), np.asarray(p, float)
    edges = np.linspace(0, 1, bins + 1)
    index = np.clip(np.digitize(p, edges) - 1, 0, bins - 1)
    return float(sum(abs(y[index == b].mean() - p[index == b].mean()) * (index == b).mean()
                     for b in range(bins) if (index == b).any()))


def summary(y, p):
    y, p = np.asarray(y, int), clip(p)
    hit = (p >= .5) == y.astype(bool)
    conf = np.maximum(p, 1 - p)
    out = {'games': int(len(y)), 'accuracy': round(float(hit.mean()), 4),
           'log_loss': round(float(log_loss(y, p, labels=[0, 1])), 4),
           'brier': round(float(brier_score_loss(y, p)), 4), 'calibration_error': round(ece(y, p), 4),
           'auc': round(float(roc_auc_score(y, p)), 4) if len(set(y)) > 1 else None}
    for level in (.6, .65):
        m = conf >= level
        out[f'confident_{int(level * 100)}'] = {'games': int(m.sum()), 'coverage': round(float(m.mean()), 4),
                                                'accuracy': round(float(hit[m].mean()), 4) if m.any() else None}
    return out


def paired(y, p_a, p_b, n=2000, seed=0):
    """Bootstrap 95% range for (A - B) accuracy and log loss on the same games."""
    rng = np.random.default_rng(seed)
    y = np.asarray(y, float)
    def parts(p):
        p = clip(p)
        return ((p >= .5) == y.astype(bool)).astype(float), -(y * np.log(p) + (1 - y) * np.log(1 - p))
    ha, la = parts(p_a)
    hb, lb = parts(p_b)
    dh, dl = ha - hb, la - lb
    idx = rng.integers(0, len(y), (n, len(y)))
    ci = lambda v: [round(float(x), 4) for x in np.percentile(v[idx].mean(axis=1), [2.5, 97.5])]
    return {'accuracy_diff': round(float(dh.mean()), 4), 'accuracy_diff_ci95': ci(dh),
            'log_loss_diff': round(float(dl.mean()), 4), 'log_loss_diff_ci95': ci(dl)}


def wilson(k, n, z=1.96):
    if not n:
        return [None, None]
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return [round(float(c - h), 4), round(float(c + h), 4)]


# ------------------------------------------------------------------------------------- walk-forward
def split(data, season):
    train, test = data[data.season < season], data[data.season == season]
    assert len(train) and len(test) and train.date_time_GMT.max() < test.date_time_GMT.min()
    assert set(train.season).isdisjoint({season})
    return train, test


def tuned_logistic(data, season, cols):
    """Pick C on inner validation season S-1 (fit < S-1), then refit on < S and predict S."""
    inner_train, inner_valid = split(data, season - 10001)
    losses = {c: log_loss(inner_valid.home_win, clip(fit_predict(logistic(c), inner_train, inner_valid, cols)))
              for c in C_GRID}
    best = min(losses, key=losses.get)
    train, test = split(data, season)
    return fit_predict(logistic(best), train, test, cols), {'C': best}


def tuned_hgb(data, season, cols):
    inner_train, inner_valid = split(data, season - 10001)
    losses = {g: log_loss(inner_valid.home_win, clip(fit_predict(hgb(*g), inner_train, inner_valid, cols)))
              for g in HGB_GRID}
    best = min(losses, key=losses.get)
    train, test = split(data, season)
    return fit_predict(hgb(*best), train, test, cols), {'leaves_lr_iters': list(best)}


def calibrated(template, data, season, cols, kind):
    """Calibrator fitted on S-1 predictions of a model trained < S-1; applied to the model trained < S."""
    inner_train, inner_valid = split(data, season - 10001)
    p_inner = clip(fit_predict(template, inner_train, inner_valid, cols))
    train, test = split(data, season)
    p = clip(fit_predict(template, train, test, cols))
    if kind == 'platt':
        logit = lambda q: np.log(q / (1 - q)).reshape(-1, 1)
        cal = LogisticRegression(C=1e6).fit(logit(p_inner), inner_valid.home_win)
        return cal.predict_proba(logit(p))[:, 1]
    iso = IsotonicRegression(out_of_bounds='clip', y_min=.02, y_max=.98).fit(p_inner, inner_valid.home_win)
    return iso.predict(p)


def candidates(production, base, families):
    deploy = ['rest_travel', 'goalie_team', 'elo_variants', 'shots', 'standings']
    every = base + [c for name in deploy for c in families[name]]
    return {
        'production': ('template', production, base, True),
        'prod + rest & travel': ('template', production, base + families['rest_travel'], True),
        'prod + goalie quality (last starter GSAx, team save %)': ('template', production, base + families['goalie_team'], True),
        'prod + margin Elo': ('template', production, base + families['elo_variants'], True),
        'prod + recent shot share': ('template', production, base + families['shots'], True),
        'prod + standings': ('template', production, base + families['standings'], True),
        'prod + all usable families': ('template', production, every, True),
        'logistic (tuned C), production inputs only': ('logistic', None, base, True),
        'logistic (tuned C), all usable families': ('logistic', None, every, True),
        'boosting (tuned), all usable families': ('hgb', None, every, True),
        'production + Platt calibration': ('platt', production, base, True),
        'production + isotonic calibration': ('isotonic', production, base, True),
        'ensemble: production + tuned logistic (all families)': ('ensemble', production, every, True),
        'margin Elo only (logistic: home ice + margin Elo)': ('logistic_fixed', logistic(1.0), ['diff_margin_elo'], True),
        'confirmed starting goalie (actual starter, upper bound)': (
            'template', production, base + families['goalie_team'] + families['goalie_oracle'], False),
    }


def predict(kind, template, cols, data, season, base):
    train, test = split(data, season)
    if kind in ('template', 'logistic_fixed'):
        return fit_predict(template, train, test, cols), {}
    if kind == 'logistic':
        return tuned_logistic(data, season, cols)
    if kind == 'hgb':
        return tuned_hgb(data, season, cols)
    if kind in ('platt', 'isotonic'):
        return calibrated(template, data, season, cols, kind), {}
    if kind == 'ensemble':
        p_prod = fit_predict(template, train, test, base)
        p_log, info = tuned_logistic(data, season, cols)
        return (p_prod + p_log) / 2, info
    raise ValueError(kind)


# ----------------------------------------------------------------------------------------- diagnosis
def breakdown(frame, column, order=None):
    rows = []
    for value, group in frame.groupby(column, observed=True):
        hit = group.hit.astype(int)
        lo, hi = wilson(int(hit.sum()), len(hit))
        rows.append({'group': str(value), 'games': int(len(group)), 'share': round(len(group) / len(frame), 4),
                     'accuracy': round(float(hit.mean()), 4), 'ci95': [lo, hi],
                     'mean_confidence': round(float(group.conf.mean()), 4)})
    if order:
        rows.sort(key=lambda r: order.index(r['group']) if r['group'] in order else 99)
    return rows


def diagnosis_frame(data, p):
    f = data.copy()
    f['p'] = clip(p)
    f['conf'] = np.maximum(f.p, 1 - f.p)
    f['pick_home'] = f.p >= .5
    f['hit'] = f.pick_home == f.home_win.astype(bool)
    f['confidence band'] = pd.cut(f.conf, [.5, .55, .6, .65, .7, 1.0], right=False, include_lowest=True,
                                  labels=['50-55%', '55-60%', '60-65%', '65-70%', '70%+'])
    f['picked side'] = np.where(f.pick_home, 'picked home team', 'picked away team')
    b2b_pick = np.where(f.pick_home, f.home_back_to_back, f.away_back_to_back)
    b2b_opp = np.where(f.pick_home, f.away_back_to_back, f.home_back_to_back)
    f['rest'] = np.select([(b2b_pick == 1) & (b2b_opp == 1), b2b_pick == 1, b2b_opp == 1],
                          ['both on back-to-back', 'picked team on back-to-back', 'opponent on back-to-back'],
                          'neither on back-to-back')
    # Actual starters (known only after the game; used here to EXPLAIN errors, never as an input).
    share_pick = np.where(f.pick_home, 1, -1) * f.diff_starter_share  # >0: picked team's starter is more regular
    f['starting goalie'] = np.select([share_pick <= -.3, share_pick >= .3],
                                     ['picked team started a backup-type goalie', 'opponent started a backup-type goalie'],
                                     'similar regular starters')
    gap = np.abs(f.diff_points_pct)
    f['team strength gap'] = pd.cut(gap, [-1, .05, .10, .20, 9], labels=['tiny (<0.05 pts%)', 'small (0.05-0.10)',
                                                                         'medium (0.10-0.20)', 'large (>0.20)'])
    early = np.minimum(f.home_gp, f.away_gp)
    f['season stage'] = np.select([early < 10, early < 30], ['first 10 games', 'games 10-29'], 'game 30 onward')
    f['how the game ended'] = f.decided_in.map({'REG': 'regulation', 'OT': 'overtime', 'SO': 'shootout',
                                               'unknown': 'not recorded in the feed'})
    return f


DIMENSIONS = {
    'confidence band': ['50-55%', '55-60%', '60-65%', '65-70%', '70%+'],
    'picked side': None,
    'rest': None,
    'starting goalie': None,
    'team strength gap': ['tiny (<0.05 pts%)', 'small (0.05-0.10)', 'medium (0.10-0.20)', 'large (>0.20)'],
    'season stage': ['first 10 games', 'games 10-29', 'game 30 onward'],
    'how the game ended': ['regulation', 'overtime', 'shootout'],
}


def live_picks(data):
    db = ROOT / 'data' / 'iceedge.sqlite3'
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    rows = pd.read_sql_query(
        "SELECT game_id, game_date, home_probability, correct FROM prediction_snapshots WHERE game_date >= ? "
        "AND captured_state = 'FUT' AND correct IN (0, 1) AND excluded_from_performance = 0 "
        "AND home_probability IS NOT NULL", con, params=[LIVE_START])
    con.close()
    merged = rows.merge(data, on='game_id', how='inner')
    return rows, merged


# ---------------------------------------------------------------------------------------------- main
def main():
    started = time.time()
    data, base, families, model_path = build()
    import joblib
    bundle = joblib.load(model_path)
    assert bundle['feat_cols'] == base, 'live model inputs differ from NHL.model_inputs'
    production = bundle['model']
    result = {'protocol': __doc__.split('Run:')[0].strip(), 'held_out_seasons': HELD_OUT,
              'current_season': CURRENT, 'live_model': bundle['model_name'],
              'data_through': str(data.date_time_GMT.max())[:10], 'games_by_season': {
                  str(s): int((data.season == s).sum()) for s in HELD_OUT + [CURRENT]}}

    held = data[data.season.isin(HELD_OUT)]
    y_held = held.home_win.to_numpy()
    current = data[data.season == CURRENT]
    predictions, current_predictions, settings = {}, {}, {}
    for name, (kind, template, cols, usable) in candidates(production, base, families).items():
        parts, info = [], []
        for season in HELD_OUT:
            p, setting = predict(kind, template, cols, data, season, base)
            parts.append(p)
            info.append({'season': season, **setting})
        predictions[name] = np.concatenate(parts)
        p_now, _ = predict(kind, template, cols, data, CURRENT, base)
        current_predictions[name] = p_now
        settings[name] = {'usable_live': usable, 'inputs': len(cols), 'settings': info}
        print(f'{name}: {summary(y_held, predictions[name])["accuracy"]}  ({time.time() - started:.0f}s)', flush=True)

    # Baselines.
    train_rate = {s: data[data.season < s].home_win.mean() for s in HELD_OUT + [CURRENT]}
    predictions['always pick the home team'] = np.concatenate([np.full((data.season == s).sum(), train_rate[s]) for s in HELD_OUT])
    current_predictions['always pick the home team'] = np.full(len(current), train_rate[CURRENT])
    elo = lambda frame: 1 / (1 + 10 ** (-(frame.diff_elo + NHL.ELO_HOME_ADVANTAGE) / 400))
    predictions['pregame Elo formula (no model)'] = elo(held).to_numpy()
    current_predictions['pregame Elo formula (no model)'] = elo(current).to_numpy()
    for name in ('always pick the home team', 'pregame Elo formula (no model)'):
        settings[name] = {'usable_live': True, 'inputs': 0, 'settings': []}

    table = {}
    for name, p in predictions.items():
        per_season = {}
        offset = 0
        for season in HELD_OUT:
            n = int((data.season == season).sum())
            per_season[str(season)] = summary(y_held[offset:offset + n], p[offset:offset + n])['accuracy']
            offset += n
        table[name] = {'held_out': summary(y_held, p), 'per_season_accuracy': per_season,
                       'current_season': summary(current.home_win, current_predictions[name]),
                       'vs_production': paired(y_held, p, predictions['production']) if name != 'production' else None,
                       **settings[name]}
    prod = table['production']
    for name, row in table.items():
        if name == 'production':
            row['adopt'] = False
            continue
        wins = sum(row['per_season_accuracy'][s] >= prod['per_season_accuracy'][s] for s in row['per_season_accuracy'])
        row['seasons_not_worse'] = int(wins)
        row['adopt'] = bool(row['usable_live'] and row['held_out']['accuracy'] > prod['held_out']['accuracy']
                            and row['held_out']['log_loss'] < prod['held_out']['log_loss'] and wins >= 3)
    result['candidates'] = table
    adopted = [n for n, r in table.items() if r.get('adopt')]
    result['adopted'] = max(adopted, key=lambda n: table[n]['held_out']['accuracy']) if adopted else None

    # Diagnosis on production's held-out walk-forward picks.
    frame = diagnosis_frame(held, predictions['production'])
    result['diagnosis_held_out'] = {dim: breakdown(frame, dim, order) for dim, order in DIMENSIONS.items()}
    now = diagnosis_frame(current, current_predictions['production'])
    result['diagnosis_current_season'] = {dim: breakdown(now, dim, order) for dim, order in DIMENSIONS.items()}
    result['diagnosis_held_out']['home_win_rate'] = round(float(held.home_win.mean()), 4)
    result['diagnosis_held_out']['picked_home_share'] = round(float(frame.pick_home.mean()), 4)
    # Diagnosis on the real frozen live picks (the Performance page's 59.8%).
    raw, live = live_picks(data)
    lf = diagnosis_frame(live, live.home_probability.to_numpy())
    agree = (lf.hit.astype(int) == live.correct).mean() if len(live) else None
    result['live_picks'] = {'settled_picks': int(len(raw)), 'joined_with_features': int(len(live)),
                            'accuracy': round(float(raw.correct.mean()), 4) if len(raw) else None,
                            'joined_accuracy_check': round(float(agree), 4) if agree is not None else None,
                            'summary': summary(live.home_win, live.home_probability) if len(live) else None,
                            'breakdown': {dim: breakdown(lf, dim, order) for dim, order in DIMENSIONS.items()}}
    result['injuries'] = ('Not measured: the project has no historical injury data (only today\'s ESPN injury list '
                          'for the game centre), so injuries cannot be tested without leaking or guessing.')
    result['closing_odds'] = ('Not compared: no free, licence-clear historical NHL closing-odds file is in the project '
                              'and none was downloaded. Public research puts the bookmaker favourite at about 58-60%.')
    result['runtime_seconds'] = round(time.time() - started)
    OUT.write_text(json.dumps(result, indent=1, default=float))
    print('adopted:', result['adopted'])
    print('wrote', OUT)


if __name__ == '__main__':
    main()
