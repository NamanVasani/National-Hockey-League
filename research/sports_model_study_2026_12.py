"""December 2026 winner-model study for the non-NHL sports (same honest protocol as the NHL study).

Per competition (completed matches in time order, the production test window kept identical):
  train      = first 66% of match days (hyper-parameters by rolling-origin CV at 40/53% inside it)
  validation = 66-80% (feature-set / model selection)
  test       = last 20% (touched once; everything refit on train+validation)
Production = clone of the competition's active released estimator, refit on train+validation with its
own feature version. Extra features are computed with the same "results of earlier days only" rule as
sports.feature_rows. Football is scored 3-way (home/draw/away). Writes docs/sports_model_study_2026_12.json.
Run:  .venv/bin/python research/sports_model_study_2026_12.py <sports data dir> [<picks sqlite copy>]
"""
import json
import math
import sqlite3
import sys
import warnings
from collections import defaultdict, deque
from datetime import datetime
from itertools import groupby
from pathlib import Path

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'research'))
import sports  # noqa: E402
from model_selection import fitting_data  # noqa: E402
from sports_validation import aligned_prediction  # noqa: E402
from model_study_2026_12 import wilson  # noqa: E402

MIN_GAMES = 800
COMPETITIONS = [('basketball', 'nba'), ('basketball', 'wnba'), ('football', 'eng.1'), ('football', 'esp.1'),
                ('football', 'ger.1'), ('football', 'ita.1'), ('football', 'fra.1'), ('football', 'uefa.champions'),
                ('football', 'uefa.europa'), ('football', 'uefa.europa.conf'), ('football', 'uefa.nations'),
                ('football', 'fifa.friendly'), ('tennis', 'atp'), ('tennis', 'wta'),
                ('volleyball', 'womens-college-volleyball'), ('volleyball', 'mens-college-volleyball'), ('rugby', '289234')]
EXTRA_NAMES = ['Margin Elo difference', 'Decayed margin form difference', 'Last-20 win share difference',
               'Surface-blended Elo difference']


def extra_rows(games, sport):
    """Extra pregame features, aligned row-for-row with sports.feature_rows (same day batching)."""
    mov, ewm, last20, surf, previous = {}, defaultdict(float), defaultdict(lambda: deque(maxlen=20)), {}, {}
    rows = []
    ordered = sorted(games, key=lambda g: (g['start_time_utc'], g['game_id']))
    for _, group in groupby(ordered, key=lambda g: g['start_time_utc'][:10]):
        batch = [g for g in group if g['state'] == 'OFF' and g.get('model_eligible', True)]
        for g in batch:  # features first: only results from earlier days are in the state
            if g.get('_model_target', True):
                h, a, s = g['home'], g['away'], g.get('surface', 'unknown')
                share = lambda t: sum(last20[t]) / len(last20[t]) if last20[t] else .5
                blend = lambda t: .5 * mov.get(t, 1500) + .5 * surf.get((t, s), mov.get(t, 1500))
                rows.append([(mov.get(h, 1500) - mov.get(a, 1500)) / 400, ewm[h] - ewm[a], share(h) - share(a),
                             (blend(h) - blend(a)) / 400 if s != 'unknown' else (mov.get(h, 1500) - mov.get(a, 1500)) / 400])
        for g in batch:
            h, a, s = g['home'], g['away'], g.get('surface', 'unknown')
            actual = 1. if g['winner'] == 'home' else 0. if g['winner'] == 'away' else .5
            margin = g['home_score'] - g['away_score']
            rh, ra = mov.get(h, 1500), mov.get(a, 1500)
            exp = 1 / (1 + 10 ** (-(rh - ra + (0 if g['neutral'] else 35)) / 400))
            k = 20 * (1 + math.log1p(abs(margin)) / 2) if sport != 'tennis' else 24
            mov[h], mov[a] = rh + k * (actual - exp), ra - k * (actual - exp)
            if s != 'unknown':
                sh, sa = surf.get((h, s), rh), surf.get((a, s), ra)
                d = 24 * (actual - 1 / (1 + 10 ** (-(sh - sa) / 400)))
                surf[(h, s)], surf[(a, s)] = sh + d, sa - d
            ewm[h] = .85 * ewm[h] + .15 * margin
            ewm[a] = .85 * ewm[a] - .15 * margin
            last20[h].append(actual); last20[a].append(1 - actual)
    return rows


def logistic(c):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=3000))


def hgb():
    return HistGradientBoostingClassifier(max_leaf_nodes=7, learning_rate=.04, max_iter=200, min_samples_leaf=40,
                                          l2_regularization=5., random_state=42)


class Mean:
    def __init__(self, members):
        self.members = members

    def fit(self, x, y):
        self.fitted = [clone(m).fit(x, y) for m in self.members]
        self.classes_ = self.fitted[0].classes_
        return self

    def predict_proba(self, x):
        return np.mean([m.predict_proba(x) for m in self.fitted], axis=0)


def fit_score(template, x, y, tr, te, symmetric, classes):
    fx, fy = fitting_data(x[tr], y[tr], symmetric)
    model = template.fit(fx, fy) if isinstance(template, Mean) else clone(template).fit(fx, fy)
    return aligned_prediction(model, x[te], symmetric, classes)


def score(y, p, classes):
    idx = np.array([list(classes).index(v) for v in y])
    pt = np.clip(p[np.arange(len(y)), idx], 1e-6, 1)
    onehot = np.eye(len(classes))[idx]
    return {'accuracy': round(float((p.argmax(1) == idx).mean()), 4), 'log_loss': round(float(-np.log(pt).mean()), 4),
            'brier': round(float(((p - onehot) ** 2).sum(1).mean()), 4)}


def paired(y, pa, pb, classes, n=2000, seed=0):
    idx = np.array([list(classes).index(v) for v in y])
    hit = (pa.argmax(1) == idx).astype(float) - (pb.argmax(1) == idx).astype(float)
    ll = -np.log(np.clip(pa[np.arange(len(y)), idx], 1e-6, 1)) + np.log(np.clip(pb[np.arange(len(y)), idx], 1e-6, 1))
    draws = np.random.default_rng(seed).integers(0, len(y), (n, len(y)))
    ci = lambda v: [round(float(q), 4) for q in np.percentile(v[draws].mean(1), [2.5, 97.5])]
    return {'accuracy': round(float(hit.mean()), 4), 'accuracy_ci95': ci(hit),
            'log_loss': round(float(ll.mean()), 4), 'log_loss_ci95': ci(ll)}


def top_k(y, p, classes):
    idx = np.array([list(classes).index(v) for v in y])
    conf, hit = p.max(1), p.argmax(1) == idx
    order = np.argsort(-conf, kind='stable')
    out = []
    for k in (10, 30, 100):
        n = max(1, round(len(y) * k / 100))
        out.append({'top_percent': k, 'games': n, 'accuracy': round(float(hit[order[:n]].mean()), 4),
                    'ci95': wilson(int(hit[order[:n]].sum()), n)})
    return out


def live_record(db, sport, competition):
    if not db:
        return None
    con = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    rows = con.execute('SELECT prediction, result FROM picks WHERE sport=? AND competition=? AND result IS NOT NULL',
                       (sport, competition)).fetchall()
    hits = [json.loads(p).get('winner') == r for p, r in rows]
    return {'picks': len(hits), 'correct': int(sum(hits)), 'accuracy': round(sum(hits) / len(hits), 4) if hits else None,
            'ci95': wilson(int(sum(hits)), len(hits))}


def study(directory, sport, competition, db):
    folder = Path(directory) / sport / competition
    history = json.loads((folder / 'history.json').read_text())
    games = [g for g in history if g['state'] == 'OFF' and g.get('model_eligible', True) and g.get('winner')]
    live = live_record(db, sport, competition)
    if len(games) < MIN_GAMES:
        return {'sport': sport, 'competition': competition, 'skipped': f'only {len(games)} completed matches', 'live': live}
    release = json.loads((folder / 'active.json').read_text())['release']
    production = joblib.load(folder / 'releases' / release / 'model.joblib')
    meta = json.loads((folder / 'releases' / release / 'model.json').read_text())
    version = meta.get('feature_version', 'legacy_v1')
    xp, y, dates, _ = sports.feature_rows(history, sport, version)
    xv3, y3, dates3, _ = sports.feature_rows(history, sport)
    extra = extra_rows(history, sport)
    assert len(xv3) == len(extra) == len(y3) and list(y3) == list(y) and dates3 == dates, 'feature cohorts differ'
    xp, xv3, extra, y = np.asarray(xp, float), np.asarray(xv3, float), np.asarray(extra, float), np.asarray(y)
    symmetric = sports.SPORTS.get(sport, sports.RETIRED_SPORTS.get(sport, {})).get('noun') == 'player'
    classes = np.array(['away', 'draw', 'home'] if sport in ('football', 'rugby') else ['away', 'home'])
    cut = lambda f: next(i for i, d in enumerate(dates) if d[:10] == dates[int(len(dates) * f)][:10])
    b40, b53, b66, b80 = cut(.4), cut(.53), cut(.66), cut(.8)
    assert dates[b66 - 1] < dates[b66] and dates[b80 - 1] < dates[b80] and dates[b66] <= dates[b80 - 1]
    tr, va, te, refit = np.arange(b66), np.arange(b66, b80), np.arange(b80, len(y)), np.arange(b80)
    sets = {'v3_features': xv3, 'v3_plus_extra': np.hstack([xv3, extra])}
    selection = []
    for name, x in sets.items():
        cv = {c: np.mean([score(y[np.arange(b, e)], fit_score(logistic(c), x, y, np.arange(b), np.arange(b, e), symmetric, classes), classes)['log_loss']
                          for b, e in ((b40, b53), (b53, b66))]) for c in (.01, .1, 1.)}
        c = min(cv, key=cv.get)
        for mname, tpl in ((f'logistic_C{c}', logistic(c)), ('hgb', hgb()), ('ensemble', Mean([logistic(c), hgb()]))):
            selection.append({'features': name, 'model': mname, '_tpl': tpl,
                              'validation': score(y[va], fit_score(tpl, x, y, tr, va, symmetric, classes), classes)})
    best = min(selection, key=lambda r: r['validation']['log_loss'])
    p_best = fit_score(best['_tpl'], sets[best['features']], y, refit, te, symmetric, classes)
    p_prod = fit_score(production, xp, y, refit, te, symmetric, classes)
    yt = y[te]
    prior = np.tile([(y[refit] == k).mean() for k in classes], (len(te), 1))
    sb, sp = score(yt, p_best, classes), score(yt, p_prod, classes)
    promote = sb['accuracy'] >= sp['accuracy'] and sb['log_loss'] < sp['log_loss']
    for r in selection:
        r.pop('_tpl')
    return {'sport': sport, 'competition': competition, 'games': {'train': len(tr), 'validation': len(va), 'test': len(te)},
            'test_start': dates[b80], 'production_feature_version': version, 'production_model': meta.get('name'),
            'test': {'always_most_common': score(yt, prior, classes) | {'accuracy': round(float((yt == classes[prior[0].argmax()]).mean()), 4)},
                     'production': sp, 'best_candidate': sb},
            'selected': {'features': best['features'], 'model': best['model']},
            'paired_best_minus_production': paired(yt, p_best, p_prod, classes),
            'confidence_top_k_production': top_k(yt, p_prod, classes),
            'promotion': {'promote': bool(promote), 'accuracy_not_worse': bool(sb['accuracy'] >= sp['accuracy']),
                          'log_loss_better': bool(sb['log_loss'] < sp['log_loss'])},
            'selection_validation': selection, 'live': live}


def main(directory, db=None, only=None):
    results = []
    for sport, competition in COMPETITIONS:
        if only and competition not in only:
            continue
        if not (Path(directory) / sport / competition / 'history.json').exists():
            continue
        r = study(directory, sport, competition, db)
        results.append(r)
        t = r.get('test', {})
        print(competition, r.get('skipped') or (t['production']['accuracy'], t['best_candidate']['accuracy'],
              t['production']['log_loss'], t['best_candidate']['log_loss'], r['promotion']['promote']), r['live'], flush=True)
    out = ROOT / 'docs' / 'sports_model_study_2026_12.json'
    out.write_text(json.dumps(results, indent=2, default=float) + '\n')
    return results


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None, sys.argv[3:] or None)
