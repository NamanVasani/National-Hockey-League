"""December 2026 NHL pregame win-model study (feature ablations, tuning, calibration, confidence tiers).

Protocol (chronological, no shuffling; asserted below):
  train      = regular seasons before 2024-25 (hyper-parameters by rolling-origin CV inside it)
  validation = 2024-25 (feature-family / model selection, calibrator fitting)
  test       = 2025-26 (touched once, after every choice is frozen; models refit on train+validation)
Production = clone of the live estimator refit with the same protocol (as research/win_model_study.py).
Writes docs/model_study_2026_12.json.  Run:  .venv/bin/python research/model_study_2026_12.py [live.sqlite3]
"""
import json
import sqlite3
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.calibration import CalibratedClassifierCV  # noqa: F401  (documented alternative)
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore', category=RuntimeWarning)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import NHL  # noqa: E402
import win_feature_families as wf  # noqa: E402
from win_model_study import live_production_bundle, metrics  # noqa: E402

VALID, TEST = 20242025, 20252026
CV_SEASONS = [20202021, 20212022, 20222023, 20232024]
C_GRID = [0.003, 0.01, 0.03, 0.1, 1.0]
LIVE_START = '2026-10-08'


def logistic(c):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=3000))


def hgb(leaves, lr, iters):
    return HistGradientBoostingClassifier(max_leaf_nodes=leaves, learning_rate=lr, max_iter=iters,
                                          min_samples_leaf=60, l2_regularization=5.0, random_state=42)


class MeanEnsemble:
    """Average of member probabilities (members are sklearn templates)."""
    def __init__(self, members):
        self.members = members

    def fit(self, X, y):
        self.fitted = [clone(m).fit(X, y) for m in self.members]
        return self

    def predict_proba(self, X):
        p = np.mean([m.predict_proba(X)[:, 1] for m in self.fitted], axis=0)
        return np.column_stack([1 - p, p])


def fit_predict(template, train, test, cols):
    model = template.fit(train[cols], train.home_win) if isinstance(template, MeanEnsemble) else \
        clone(template).fit(train[cols], train.home_win)
    return model.predict_proba(test[cols])[:, 1]


def rolling_origin_logloss(template, train, cols):
    """Mean log loss over rolling-origin folds: fit on seasons < s, score season s (train only)."""
    losses = []
    for s in CV_SEASONS:
        tr, va = train[train.season < s], train[train.season == s]
        losses.append(metrics(va.home_win, fit_predict(template, tr, va, cols))['log_loss'])
    return float(np.mean(losses))


def tune_logistic(train, cols):
    scores = {c: rolling_origin_logloss(logistic(c), train, cols) for c in C_GRID}
    return min(scores, key=scores.get), scores


def bootstrap(y, p_a, p_b=None, n=2000, seed=0):
    """95% bootstrap CIs for accuracy and log loss (paired difference A-B when p_b given)."""
    rng = np.random.default_rng(seed)
    y = np.asarray(y).astype(float)
    def parts(p):
        p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
        return ((p >= .5) == y.astype(bool)).astype(float), -(y * np.log(p) + (1 - y) * np.log(1 - p))
    hit_a, ll_a = parts(p_a)
    if p_b is not None:
        hit_b, ll_b = parts(p_b)
        hit_a, ll_a = hit_a - hit_b, ll_a - ll_b
    idx = rng.integers(0, len(y), (n, len(y)))
    ci = lambda v: [round(float(x), 4) for x in np.percentile(v[idx].mean(axis=1), [2.5, 97.5])]
    return {'accuracy': round(float(hit_a.mean()), 4), 'accuracy_ci95': ci(hit_a),
            'log_loss': round(float(ll_a.mean()), 4), 'log_loss_ci95': ci(ll_a)}


def confidence_tiers(y, p):
    """Accuracy by confidence bucket and for the top-k% most confident picks."""
    y, p = np.asarray(y).astype(int), np.asarray(p, float)
    conf, hit = np.maximum(p, 1 - p), ((p >= .5) == y.astype(bool))
    buckets = []
    for lo, hi in ((.5, .55), (.55, .6), (.6, .65), (.65, .7), (.7, 1.01)):
        m = (conf >= lo) & (conf < hi)
        buckets.append({'bucket': f'{int(lo*100)}-{min(int(hi*100), 100)}%', 'games': int(m.sum()),
                        'share': round(float(m.mean()), 3),
                        'accuracy': round(float(hit[m].mean()), 4) if m.any() else None,
                        'mean_confidence': round(float(conf[m].mean()), 4) if m.any() else None})
    order = np.argsort(-conf, kind='stable')
    top = []
    for k in (10, 20, 30, 50, 100):
        n = max(1, int(round(len(p) * k / 100)))
        sel = hit[order[:n]]
        lo, hi = wilson(sel.sum(), n)
        top.append({'top_percent': k, 'games': n, 'accuracy': round(float(sel.mean()), 4), 'ci95': [lo, hi],
                    'min_confidence': round(float(conf[order[n - 1]]), 4)})
    return {'buckets': buckets, 'top_k': top}


def wilson(k, n, z=1.96):
    if not n:
        return [None, None]
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * np.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return [round(float(c - h), 4), round(float(c + h), 4)]


def live_picks(path):
    con = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    rows = pd.read_sql_query("SELECT home_probability, correct FROM prediction_snapshots WHERE game_date >= ? "
                             "AND captured_state = 'FUT' AND correct IN (0, 1) AND excluded_from_performance = 0 "
                             "AND home_probability IS NOT NULL", con, params=[LIVE_START])
    p = rows.home_probability.to_numpy(float)
    y = np.where(rows.correct == 1, (p >= .5), ~(p >= .5)).astype(int)  # recover home_win from pick+correct
    return y, p


def build():
    game, teams_stats, goalie_stats, _ = NHL.load_and_clean(ROOT / 'data/processed')
    ts = NHL.build_team_features(game, teams_stats)
    data, base_cols = NHL.model_inputs(NHL.assemble_dataset(game, ts, NHL.build_goalie_features(game, goalie_stats)))
    data, families = wf.add_families(data, game, teams_stats, goalie_stats)
    every = [c for cols in families.values() for c in cols]
    data = data.dropna(subset=base_cols + every).reset_index(drop=True)
    return data, base_cols, families


def main(live_db=None):
    data, base, families = build()
    train, valid, test = data[data.season < VALID], data[data.season == VALID], data[data.season == TEST]
    assert train.date_time_GMT.max() < valid.date_time_GMT.min() <= valid.date_time_GMT.max() < test.date_time_GMT.min()
    assert set(train.season) .isdisjoint({VALID, TEST}) and len(test) > 1000

    # 1. Feature-family ablations: production features + one family at a time (logistic, C tuned on train CV).
    ablation = []
    def evaluate(name, cols, deployable=True):
        c, _ = tune_logistic(train, cols)
        p = fit_predict(logistic(c), train, valid, cols)
        row = {'feature_set': name, 'deployable': deployable, 'n_features': len(cols), 'C': c,
               'validation': metrics(valid.home_win, p)}
        ablation.append(row)
        return row
    ref = evaluate('production_features', base)
    for fam, cols in families.items():
        evaluate('+' + fam, base + cols, fam in wf.DEPLOYABLE)
    helpful = [r['feature_set'][1:] for r in ablation[1:]
               if r['deployable'] and r['validation']['log_loss'] < ref['validation']['log_loss'] - 0.0005]
    deploy_all = base + [c for f in wf.DEPLOYABLE for c in families[f]]
    deploy_helpful = base + [c for f in helpful for c in families[f]]
    evaluate('all_deployable', deploy_all)
    if helpful:
        evaluate('helpful_only(' + ','.join(helpful) + ')', deploy_helpful)
    # Compact set: strongest single signals only (fewer features = less overfit risk).
    compact = ['diff_elo', 'diff_margin_elo', 'diff_points_pct', 'diff_season_gd_pg', 'diff_shot_share20',
               'diff_gd_ewm15', 'diff_save_pct', 'diff_last_gsax', 'diff_days_rest', 'home_back_to_back', 'away_back_to_back']
    evaluate('compact', compact)
    evaluate('all_deployable+goalie_oracle (NOT deployable)', deploy_all + families['goalie_oracle'], False)

    # 2. Models on the candidate deployable feature sets; choose by validation log loss.
    cands = {'production_features': base, 'all_deployable': deploy_all, 'compact': compact}
    if helpful:
        cands['helpful_only'] = deploy_helpful
    selection = []
    for fs, cols in cands.items():
        c, cv = tune_logistic(train, cols)
        grid_hgb = {(l, lr, it): rolling_origin_logloss(hgb(l, lr, it), train, cols)
                    for l, lr, it in ((7, .03, 200), (15, .03, 200), (7, .05, 400))}
        best_hgb = min(grid_hgb, key=grid_hgb.get)
        templates = {f'logistic_C{c}': logistic(c), f'hgb_{best_hgb}': hgb(*best_hgb),
                     'ensemble_logistic+hgb': MeanEnsemble([logistic(c), hgb(*best_hgb)])}
        for name, tpl in templates.items():
            p = fit_predict(tpl, train, valid, cols)
            selection.append({'features': fs, 'model': name, 'validation': metrics(valid.home_win, p),
                              'cv_log_loss_logistic': round(cv[c], 4) if name.startswith('logistic') else None,
                              '_tpl': tpl})
    deploy_rows = [r for r in selection if r['features'] != 'production_features']
    best = min(deploy_rows, key=lambda r: r['validation']['log_loss'])

    # 3. Calibration on validation only (model fit on train), compared on validation via CV-free check.
    p_valid_best = fit_predict(best['_tpl'], train, valid, cands[best['features']])
    platt = LogisticRegression().fit(np.log(p_valid_best / (1 - p_valid_best)).reshape(-1, 1), valid.home_win)
    iso = IsotonicRegression(out_of_bounds='clip', y_min=.02, y_max=.98).fit(p_valid_best, valid.home_win)

    # 4. Test once. Refit on train+validation (same as production protocol).
    refit = pd.concat([train, valid])
    bundle = live_production_bundle()
    assert list(bundle['feat_cols']) == list(base)
    p_prod = clone(bundle['model']).fit(refit[base], refit.home_win).predict_proba(test[base])[:, 1]
    p_best = fit_predict(best['_tpl'], refit, test, cands[best['features']])
    p_train_only = fit_predict(best['_tpl'], train, test, cands[best['features']])
    logit = np.log(np.clip(p_train_only, 1e-6, 1 - 1e-6) / (1 - np.clip(p_train_only, 1e-6, 1 - 1e-6)))
    p_platt = platt.predict_proba(logit.reshape(-1, 1))[:, 1]
    p_iso = iso.predict(p_train_only)
    elo_p = 1 / (1 + 10 ** (-(test.diff_elo + NHL.ELO_HOME_ADVANTAGE) / 400))
    y = test.home_win.to_numpy()
    test_rows = {
        'home_always': {'accuracy': round(float(y.mean()), 4)},
        'elo_formula': metrics(y, elo_p),
        'production': {'model': bundle['model_name'], **metrics(y, p_prod), **{'ci': bootstrap(y, p_prod)}},
        'best_candidate': {'features': best['features'], 'model': best['model'], **metrics(y, p_best),
                           'ci': bootstrap(y, p_best)},
        'best_candidate_platt': metrics(y, p_platt),
        'best_candidate_isotonic': metrics(y, p_iso),
    }
    paired = bootstrap(y, p_best, p_prod)
    better_acc = metrics(y, p_best)['accuracy'] >= metrics(y, p_prod)['accuracy']
    better_ll = metrics(y, p_best)['log_loss'] < metrics(y, p_prod)['log_loss']
    promote = bool(better_acc and better_ll)

    tiers = {'test_production': confidence_tiers(y, p_prod), 'test_best_candidate': confidence_tiers(y, p_best)}
    if live_db and Path(live_db).exists():
        ly, lp = live_picks(live_db)
        tiers['live_production_picks'] = {'picks': int(len(ly)), 'accuracy': round(float(((lp >= .5) == ly).mean()), 4),
                                          **confidence_tiers(ly, lp)}
    for r in selection:
        r.pop('_tpl')
    report = {
        'protocol': f'train < {VALID} (rolling-origin CV on {CV_SEASONS} for tuning), select on {VALID}, test once on {TEST}',
        'games': {'train': len(train), 'validation': len(valid), 'test': len(test)},
        'families': families, 'ablation_validation': ablation, 'helpful_families': helpful,
        'model_selection_validation': selection,
        'selected': {'features': best['features'], 'model': best['model']},
        'test': test_rows, 'paired_best_minus_production': paired,
        'promotion': {'promote': promote, 'accuracy_not_worse': bool(better_acc), 'log_loss_better': bool(better_ll),
                      'rule': 'held-out accuracy >= production AND held-out log loss better'},
        'confidence_tiers': tiers,
    }
    out = ROOT / 'docs' / 'model_study_2026_12.json'
    out.write_text(json.dumps(report, indent=2, default=float) + '\n')
    print(json.dumps({k: report[k] for k in ('games', 'selected', 'test', 'paired_best_minus_production', 'promotion')}, indent=2))
    for r in ablation:
        print(f"{r['feature_set']:<55} {r['validation']['accuracy']:.4f} {r['validation']['log_loss']:.4f} C={r['C']}")
    return report


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
