"""Where the NHL winner + goal models lack, and whether targeted fixes help (24 Dec 2026).

Strict walk-forward, no leakage:
  * Test periods: season 2025-26 (full) and 2026-27 to date.
  * Winner models are refitted every 7 days on ALL games that finished before that week; goal models
    are refitted every game day on games before that day. Every input is built from earlier games only
    (production features shift by one game; the new features below do the same).
  * Anything tuned (logistic C, sample-weight half-life, goal half-life, goalie weight) is chosen on 2024-25
    with models fitted on games before 2024-25. The two test periods choose nothing.
  * OLD = the live recipe (production + context inputs, logistic C from the active bundle, all seasons equal,
    team-strength Poisson half-life 120 days, rounded-expectation score pick).

Run:  .venv/bin/python research/model_fix_2026_12.py [--out DIR]
Writes model_fix_2026_12.json (numbers used in docs/MODEL_FIX_2026_12.md).
"""
import argparse
import json
import sys
import time
import warnings
from datetime import timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

warnings.filterwarnings('ignore')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import NHL  # noqa: E402
import nhl_context_features as cf  # noqa: E402
import nhl_goal_model as old_goal  # noqa: E402
import nhl_goal_model_v2 as new_goal  # noqa: E402
import nhl_win_adaptive as wa  # noqa: E402
from score_decision import rule_success  # noqa: E402

TUNE, TESTS = 20242025, (20252026, 20262027)
C_GRID = [0.003, 0.01, 0.03, 0.1]
HALF_LIFE_SEASONS = [None, 1.0, 2.0, 4.0]


# ------------------------------------------------------------------------------------------------ data
def build():
    pointer = json.loads((ROOT / 'data' / 'active_model.json').read_text())
    game, teams, goalies, _ = NHL.load_and_clean(ROOT / pointer['data_dir'])
    bundle = joblib.load(ROOT / pointer['model'])
    base = NHL.assemble_dataset(game, NHL.build_team_features(game, teams), NHL.build_goalie_features(game, goalies))
    ctx = cf.add_context(base, game, teams, goalies)
    rows, cols = NHL.model_inputs(ctx)
    rows = wa.add_adaptive(rows, game, teams, goalies)
    rows = rows.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)
    rows['day'] = pd.to_datetime(rows.date_time_GMT, utc=True).dt.tz_convert('America/New_York').dt.date
    goals = game.drop_duplicates('game_id').set_index('game_id')[['home_goals', 'away_goals']]
    rows = rows.join(goals, on='game_id')
    shots = teams.pivot_table(index='game_id', columns='HoA', values='shots', aggfunc='first')
    rows = rows.join(shots.rename(columns={'home': 'home_shots', 'away': 'away_shots'}), on='game_id')
    return rows, list(bundle['feat_cols']), bundle


# --------------------------------------------------------------------------------------------- winner
def logistic(c):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=3000))


def fit(template, train, cols, half_life=None, now_season=None):
    model = clone(template)
    if half_life is None:
        return model.fit(train[cols], train.home_win)
    age = (now_season // 10000) - (train.season // 10000)
    weight = np.power(.5, age.to_numpy() / half_life)
    return model.fit(train[cols], train.home_win, logisticregression__sample_weight=weight)


def walk_forward(rows, template, cols, season, half_life=None, step_days=7):
    test = rows[rows.season == season]
    out = pd.Series(np.nan, index=test.index)
    days = sorted(test.day.unique())
    start = days[0]
    while start <= days[-1]:
        end = start + timedelta(days=step_days)
        block = test[(test.day >= start) & (test.day < end)]
        if len(block):
            train = rows[rows.day < start]
            assert train.day.max() < block.day.min()  # no game from the scored week is ever in training
            model = fit(template, train, cols, half_life, season)
            out.loc[block.index] = model.predict_proba(block[cols])[:, 1]
        start = end
    return out


def tune(rows, cols):
    train, valid = rows[rows.season < TUNE], rows[rows.season == TUNE]
    best = None
    for c in C_GRID:
        for h in HALF_LIFE_SEASONS:
            p = fit(logistic(c), train, cols, h, TUNE).predict_proba(valid[cols])[:, 1]
            loss = log_loss(valid.home_win, p)
            if best is None or loss < best[0]:
                best = (loss, c, h)
    return {'log_loss': best[0], 'C': best[1], 'half_life_seasons': best[2]}


def win_metrics(frame, p):
    y = frame.home_win.to_numpy()
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    pick_home = p >= .5
    hit = pick_home == y.astype(bool)
    conf = np.maximum(p, 1 - p)
    coin = conf < .55
    teams = {}
    for side, picked in (('home_team_id', pick_home), ('away_team_id', ~pick_home)):
        for team, h in zip(frame[side], hit):
            teams.setdefault(int(team), []).append(h)
    return {'games': int(len(y)), 'accuracy': round(float(hit.mean()), 4),
            'log_loss': round(float(log_loss(y, p, labels=[0, 1])), 4), 'brier': round(float(brier_score_loss(y, p)), 4),
            'home_pick_rate': round(float(pick_home.mean()), 4), 'home_win_rate': round(float(y.mean()), 4),
            'coin_flip_share': round(float(coin.mean()), 4),
            'coin_flip_accuracy': round(float(hit[coin].mean()), 4) if coin.any() else None,
            'per_team_accuracy': {t: round(float(np.mean(v)), 3) for t, v in sorted(teams.items())},
            'per_team_spread': round(float(np.std([np.mean(v) for v in teams.values()])), 4)}


# ---------------------------------------------------------------------------------------------- goals
def goal_games(rows):
    return [{'game_id': str(r.game_id), 'game_date': r.day.isoformat(), 'home': str(r.home_team_id),
             'away': str(r.away_team_id), 'home_score': int(r.home_goals), 'away_score': int(r.away_goals),
             'state': 'OFF', 'season': int(r.season),
             'home_shots': float(r.home_shots) if r.home_shots == r.home_shots else None,
             'away_shots': float(r.away_shots) if r.away_shots == r.away_shots else None} for r in rows.itertuples()]


def goal_walk(rows, season, predict, win_prob=None):
    """predict(history_games, as_of, fixture_rows, win_prob) -> list of [h, a] picks; refit each game day."""
    games = goal_games(rows)
    by_day = {}
    for g, r in zip(games, rows.itertuples()):
        by_day.setdefault(r.day, []).append((g, r))
    picks = {}
    history = []
    for day in sorted(by_day):
        today = by_day[day]
        if today[0][1].season == season:
            fixtures = [g for g, _ in today]
            probs = [None if win_prob is None else float(win_prob[r.Index]) for _, r in today]
            assert all(h['game_date'] < day.isoformat() for h in history[-50:])
            for (g, r), score in zip(today, predict(history, day, fixtures, probs)):
                picks[r.Index] = score
        history.extend(g for g, _ in today)
    return picks


def goal_metrics(rows, picks, win_p=None):
    idx = sorted(picks)
    pred = np.array([picks[i] for i in idx]); act = rows.loc[idx, ['home_goals', 'away_goals']].to_numpy()
    err = np.abs(pred - act)
    winner = (pred[:, 0] > pred[:, 1]) == (act[:, 0] > act[:, 1])
    return {'games': len(idx), 'exact': round(float((err == 0).all(1).mean()), 4),
            'owner_rule': round(float(np.mean([rule_success(p, a) for p, a in zip(pred, act)])), 4),
            'team_within_1': round(float((err <= 1).mean()), 4), 'both_within_1': round(float((err <= 1).all(1).mean()), 4),
            'mae': round(float(err.mean()), 4), 'score_winner_accuracy': round(float(winner.mean()), 4)}


def old_predict(history, day, fixtures, _probs):
    params = old_goal.fit(history, day)
    rest = old_goal.back_to_back(history + fixtures)
    out = []
    for g in fixtures:
        e = old_goal.rates(params, g['home'], g['away'], rest[(g['game_id'], 'home')], rest[(g['game_id'], 'away')])
        out.append(old_goal.pick(old_goal.final_grid(e)))
    return out


def new_predictor(half_life, goalie_weight, rule_pick=True, follow_winner=True):
    def predict(history, day, fixtures, probs):
        params = new_goal.fit(history, day, half_life=half_life, goalie_weight=goalie_weight)
        out = []
        for g, p in zip(fixtures, probs):
            f = new_goal.forecast(params, g, history_rest=history, home_win_probability=p if follow_winner else None,
                                  rule_pick=rule_pick)
            out.append(f['score'])
        return out
    return predict


# ----------------------------------------------------------------------------------------------- main
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=ROOT / 'docs' / 'model_fix_2026_12.json')
    args = parser.parse_args()
    t0 = time.time()
    rows, old_cols, bundle = build()
    rows = rows[rows.season >= 20092010].reset_index(drop=True)
    print('data', rows.shape, round(time.time() - t0), 's', flush=True)
    old_c = float(bundle['model'].named_steps['logisticregression'].C)
    variants = {  # ablation, each step adds one fix on top of the previous
        'OLD (live recipe)': (old_cols, 'old'),
        '+ season-adaptive home advantage': (old_cols + wa.HOME_COLUMNS, 'tune'),
        '+ recency weighting (newer seasons count more)': (old_cols + wa.HOME_COLUMNS, 'tune_weight'),
        '+ fast team strength (in-season Elo, EW form)': (old_cols + wa.HOME_COLUMNS + wa.FAST_COLUMNS, 'tune_weight'),
        '+ goalie, special teams, rest/travel extras': (old_cols + wa.HOME_COLUMNS + wa.FAST_COLUMNS + wa.EXTRA_COLUMNS, 'tune_weight'),
    }
    result = {'protocol': __doc__, 'winner': {}, 'goals': {}, 'tuning': {}}
    probabilities = {}
    for name, (cols, mode) in variants.items():
        if mode == 'old':
            c, h = old_c, None
        else:
            grid = tune(rows, cols) if mode == 'tune_weight' else None
            if mode == 'tune':
                train, valid = rows[rows.season < TUNE], rows[rows.season == TUNE]
                losses = {c: log_loss(valid.home_win, fit(logistic(c), train, cols).predict_proba(valid[cols])[:, 1]) for c in C_GRID}
                c, h = min(losses, key=losses.get), None
            else:
                c, h = grid['C'], grid['half_life_seasons']
        result['tuning'][name] = {'C': c, 'half_life_seasons': h}
        result['winner'][name] = {}
        for season in TESTS:
            p = walk_forward(rows, logistic(c), cols, season, h)
            probabilities[(name, season)] = p
            result['winner'][name][str(season)] = win_metrics(rows.loc[p.index], p)
            m = result['winner'][name][str(season)]
            print(f'{name:55s} {season} acc {m["accuracy"]} ll {m["log_loss"]} home {m["home_pick_rate"]}/{m["home_win_rate"]} '
                  f'coin {m["coin_flip_share"]} ({round(time.time() - t0)}s)', flush=True)
    new_name = list(variants)[-1]
    # Goal model tuning on 2024-25 (half-life, goalie weight), then the ablation on the test periods.
    tune_rows = rows[rows.season <= TUNE]
    best = None
    for hl in (45., 90., 120.):
        for gw in (0., .5, 1.):
            picks = goal_walk(tune_rows, TUNE, new_predictor(hl, gw, rule_pick=True, follow_winner=False))
            score = goal_metrics(tune_rows, picks)['owner_rule']
            print('goal tune', hl, gw, score, flush=True)
            if best is None or score > best[0]:
                best = (score, hl, gw)
    result['tuning']['goal'] = {'half_life_days': best[1], 'goalie_weight': best[2], 'tune_owner_rule': best[0]}
    goal_variants = {
        'OLD (live: half-life 120 d, rounded expectation)': (old_predict, None),
        '+ owner-rule-optimal score pick': (new_predictor(120., 0., True, False), None),
        '+ score follows NEW winner pick': (new_predictor(120., 0., True, True), new_name),
        '+ tuned recency + goalie save% adjustment': (new_predictor(best[1], best[2], True, True), new_name),
    }
    for name, (predict, win_from) in goal_variants.items():
        result['goals'][name] = {}
        for season in TESTS:
            sub = rows[rows.season <= season]
            wp = probabilities[(win_from, season)] if win_from else None
            picks = goal_walk(sub, season, predict, wp)
            result['goals'][name][str(season)] = goal_metrics(sub, picks)
            print(f'{name:55s} {season} {result["goals"][name][str(season)]} ({round(time.time() - t0)}s)', flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1, default=str))
    pd.DataFrame({f'{n}|{s}': p for (n, s), p in probabilities.items()}).to_csv(args.out.with_suffix('.probabilities.csv'))
    print('wrote', args.out, round(time.time() - t0), 's')


if __name__ == '__main__':
    main()
