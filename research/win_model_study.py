"""Honest, reproducible study: do extra pregame features beat the production NHL win model?

Protocol (strictly chronological, no shuffling):
  train  = every regular season before VALIDATION_SEASON
  select = VALIDATION_SEASON (model choice only)
  test   = TEST_SEASON (touched once, after selection; refit on train+validation)
Baselines: home team always wins, training home-win rate, pregame Elo (fixed formula and a
logistic fit on Elo difference). The live production ensemble is re-fitted with the same
protocol (clone of the deployed estimator, fit on train+validation) so every model is scored on
identical test games, with paired bootstrap 95% intervals for accuracy differences.
Writes docs/model_study.json. Run:  .venv/bin/python research/win_model_study.py
"""
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore', category=RuntimeWarning, message='.*encountered in matmul')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import NHL  # noqa: E402

VALIDATION_SEASON, TEST_SEASON = 20242025, 20252026
MOV_K, SEASON_CARRY = 6.0, 0.7


def margin_elo(team_games):
    """Elo with goal-margin multiplier and 30% regression to the mean between seasons."""
    ratings, last_season, pre = {}, {}, {}
    for game_id, pair in team_games.sort_values(['date_time_GMT', 'game_id']).groupby('game_id', sort=False):
        if len(pair) != 2:
            continue
        home, away = pair[pair.HoA == 'home'].iloc[0], pair[pair.HoA == 'away'].iloc[0]
        for row in (home, away):
            team = row.team_id
            if last_season.get(team) not in (None, row.season):
                ratings[team] = 1500 + SEASON_CARRY * (ratings[team] - 1500)
            last_season[team] = row.season
        h, a = ratings.get(home.team_id, 1500.0), ratings.get(away.team_id, 1500.0)
        pre[game_id] = h - a
        expected = 1 / (1 + 10 ** (-(h + NHL.ELO_HOME_ADVANTAGE - a) / 400))
        margin = abs(home.goals - away.goals)
        result = 1.0 if home.won else 0.0
        change = MOV_K * np.log1p(max(margin, 1)) * (result - expected) * 2
        ratings[home.team_id], ratings[away.team_id] = h + change, a - change
    return pd.Series(pre, name='diff_margin_elo')


def extra_team_features(teams_stats):
    ts = teams_stats.copy()
    opponent = ts[['game_id', 'team_id', 'goals', 'shots']].rename(
        columns={'team_id': 'opp_id', 'goals': 'goals_against', 'shots': 'shots_against'})
    ts = ts.merge(opponent, on='game_id')
    ts = ts[ts.team_id != ts.opp_id].sort_values(['team_id', 'date_time_GMT'])
    ts['goal_diff'] = ts.goals - ts.goals_against
    ts['shot_diff'] = ts.shots - ts.shots_against
    group = ts.groupby('team_id')
    for col in ('goal_diff', 'shot_diff'):
        ts[f'roll_{col}'] = group[col].transform(lambda x: x.shift(1).rolling(10, min_periods=3).mean())
        ts[f'ewm_{col}'] = group[col].transform(lambda x: x.shift(1).ewm(halflife=8, min_periods=3).mean())
    ts['season_goal_diff'] = ts.groupby(['team_id', 'season'])['goal_diff'].transform(
        lambda x: x.shift(1).expanding(min_periods=1).mean()).fillna(0)
    ts['back_to_back'] = (ts.days_rest <= 1.1).astype(int)
    ts['venue_win_pct'] = ts.groupby(['team_id', 'season', 'HoA'])['won'].transform(
        lambda x: x.shift(1).expanding(min_periods=1).mean()).fillna(0.5)
    return ts


def build():
    game, teams_stats, goalie_stats, _ = NHL.load_and_clean(ROOT / 'data/processed')
    ts = NHL.build_team_features(game, teams_stats)
    data, base_cols = NHL.model_inputs(NHL.assemble_dataset(game, ts, NHL.build_goalie_features(game, goalie_stats)))
    extra = extra_team_features(ts)
    cols = ['roll_goal_diff', 'ewm_goal_diff', 'roll_shot_diff', 'ewm_shot_diff', 'season_goal_diff',
            'back_to_back', 'venue_win_pct']
    for side in ('home', 'away'):
        part = extra[extra.HoA == side][['game_id'] + cols].add_prefix(side + '_').rename(columns={side + '_game_id': 'game_id'})
        data = data.merge(part, on='game_id', how='left')
    for col in cols:
        data[f'diff_{col}'] = data[f'home_{col}'] - data[f'away_{col}']
    data = data.merge(margin_elo(ts).rename_axis('game_id').reset_index(), on='game_id', how='left')
    new_cols = [f'diff_{c}' for c in cols] + ['home_back_to_back', 'away_back_to_back', 'diff_margin_elo']
    data = data.dropna(subset=base_cols + new_cols).reset_index(drop=True)
    return data, base_cols, new_cols


def metrics(y, p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return {'accuracy': round(float(accuracy_score(y, p >= .5)), 4), 'log_loss': round(float(log_loss(y, p, labels=[0, 1])), 4),
            'brier': round(float(brier_score_loss(y, p)), 4),
            'roc_auc': round(float(roc_auc_score(y, p)), 4) if len(set(y)) > 1 else None}


def live_production_bundle():
    pointer = json.loads((ROOT / 'data' / 'active_model.json').read_text())
    import joblib
    return joblib.load(ROOT / pointer['model'])


def accuracy_interval(y, p, n_boot=2000, seed=0):
    """95% bootstrap interval for accuracy (games resampled with replacement)."""
    rng = np.random.default_rng(seed)
    hits = (np.asarray(p) >= .5) == np.asarray(y).astype(bool)
    draws = rng.integers(0, len(hits), (n_boot, len(hits)))
    return [round(float(v), 4) for v in np.percentile(hits[draws].mean(axis=1), [2.5, 97.5])]


def paired_difference(y, p_a, p_b, n_boot=2000, seed=0):
    """Accuracy of A minus B on the same games, with a paired bootstrap 95% interval."""
    rng = np.random.default_rng(seed)
    y = np.asarray(y).astype(bool)
    diff = ((np.asarray(p_a) >= .5) == y).astype(float) - ((np.asarray(p_b) >= .5) == y).astype(float)
    draws = rng.integers(0, len(diff), (n_boot, len(diff)))
    low, high = np.percentile(diff[draws].mean(axis=1), [2.5, 97.5])
    return {'difference': round(float(diff.mean()), 4), 'ci95': [round(float(low), 4), round(float(high), 4)]}


def models():
    return {
        'logistic_C0.1': make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=2000)),
        'logistic_C0.01': make_pipeline(StandardScaler(), LogisticRegression(C=0.01, max_iter=2000)),
        'hist_gradient_boosting': HistGradientBoostingClassifier(max_leaf_nodes=15, learning_rate=0.05, max_iter=200,
            min_samples_leaf=40, l2_regularization=5, early_stopping=False, random_state=42),
    }


def main():
    data, base_cols, new_cols = build()
    train = data[data.season < VALIDATION_SEASON]
    valid = data[data.season == VALIDATION_SEASON]
    test = data[data.season == TEST_SEASON]
    assert train.date_time_GMT.max() < valid.date_time_GMT.min() < valid.date_time_GMT.max() < test.date_time_GMT.min()
    feature_sets = {'production_features': base_cols, 'production_plus_new': base_cols + new_cols}
    selection = []
    for fs_name, cols in feature_sets.items():
        for name, template in models().items():
            p = clone(template).fit(train[cols], train.home_win).predict_proba(valid[cols])[:, 1]
            selection.append({'features': fs_name, 'model': name, 'validation': metrics(valid.home_win, p)})
    best = {}
    for fs_name in feature_sets:
        rows = [r for r in selection if r['features'] == fs_name]
        best[fs_name] = min(rows, key=lambda r: r['validation']['log_loss'])
    refit = pd.concat([train, valid])
    test_results, test_probs = {}, {}
    for fs_name, row in best.items():
        cols = feature_sets[fs_name]
        model = clone(models()[row['model']]).fit(refit[cols], refit.home_win)
        test_probs[fs_name] = model.predict_proba(test[cols])[:, 1]
        test_results[fs_name] = {'model': row['model'], **metrics(test.home_win, test_probs[fs_name])}
    bundle = live_production_bundle()
    assert list(bundle['feat_cols']) == list(base_cols), 'study features differ from the live model'
    production = clone(bundle['model']).fit(refit[base_cols], refit.home_win)
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=RuntimeWarning)
        test_probs['production'] = production.predict_proba(test[base_cols])[:, 1]
    elo_fit = LogisticRegression().fit(refit[['diff_elo']], refit.home_win)
    test_probs['elo_logistic'] = elo_fit.predict_proba(test[['diff_elo']])[:, 1]
    test_probs['home_always'] = np.ones(len(test))
    home_rate = refit.home_win.mean()
    elo_p = 1 / (1 + 10 ** (-(test.diff_elo + NHL.ELO_HOME_ADVANTAGE) / 400))
    report = {
        'protocol': f'train < {VALIDATION_SEASON}, select on {VALIDATION_SEASON}, test once on {TEST_SEASON}',
        'games': {'train': len(train), 'validation': len(valid), 'test': len(test)},
        'baselines_test': {'home_always': {'accuracy': round(float(test.home_win.mean()), 4)},
                           'home_win_rate': metrics(test.home_win, np.full(len(test), home_rate)),
                           'elo_only': metrics(test.home_win, elo_p),
                           'elo_logistic': metrics(test.home_win, test_probs['elo_logistic'])},
        'production_ensemble_test': {'model': bundle['model_name'], **metrics(test.home_win, test_probs['production']),
            'accuracy_ci95': accuracy_interval(test.home_win, test_probs['production']),
            'bundle_reported_test_metrics': {k: round(float(v), 4) for k, v in bundle['test_metrics'].items()}},
        'paired_accuracy_differences': {
            'production_minus_home_always': paired_difference(test.home_win, test_probs['production'], test_probs['home_always']),
            'production_minus_elo_logistic': paired_difference(test.home_win, test_probs['production'], test_probs['elo_logistic']),
            'study_plus_new_minus_production': paired_difference(test.home_win, test_probs['production_plus_new'], test_probs['production'])},
        'decision': 'NOT SHIPPED: new features improve log loss/Brier/AUC but lower accuracy vs production; '
                    'the promotion policy requires no accuracy regression.',
        'selection_on_validation': selection, 'test': test_results, 'new_features': new_cols,
    }
    out = ROOT / 'docs' / 'model_study.json'
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({k: report[k] for k in ('protocol', 'games', 'baselines_test', 'production_ensemble_test', 'paired_accuracy_differences', 'test')}, indent=2))


if __name__ == '__main__':
    main()
