"""One-time switch of the winner model to the context-input recipe adopted in docs/WIN_MODEL_DIAGNOSIS_2026_12.md.

What it does (dry run unless --apply):
  1. Reads the active release (data + model) from data/active_model.json.
  2. Builds the production inputs plus the context inputs (nhl_context_features.add_context).
  3. Chooses the logistic regression strength C on the validation season (fit on earlier seasons only), exactly as the
     walk-forward study did, then trains/tests/refits it with the normal NHL.train_and_evaluate protocol.
  4. Safety check against the current model, each refit with its own inputs on the same games:
       - validation season (fit on earlier seasons): log loss must not be worse;
       - newest 150 completed games (fit on older games): log loss within the daily retrain's 0.002 tolerance.
  5. With --apply and a passed check: writes a new release folder and swaps data/active_model.json in one step
     (the old release stays as previous_* for rollback). Restart the app afterwards so it loads the new model.
After the switch, the normal daily retrain keeps using the context inputs automatically (app.py `_learn`).

Usage:  .venv/bin/python adopt_context_win_model.py            # check only
        .venv/bin/python adopt_context_win_model.py --apply    # check and switch
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from NHL import (FEATURE_VERSION, RECENT_CHECK_GAMES, RECENT_LOG_LOSS_TOLERANCE, assemble_dataset, build_goalie_features,
                 build_team_features, load_and_clean, model_inputs, predict_probabilities, train_and_evaluate)
from nhl_context_features import add_context, uses_context
from update_data import atomic_json, current_season

PROJECT_DIR = Path(__file__).resolve().parent
C_GRID = [0.003, 0.01, 0.03, 0.1, 1.0]


def logistic(c):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, max_iter=3000))


def seasons_for(data):
    counts = data.groupby('season').size()
    seasons = sorted(counts[(counts >= 500) & (counts.index < current_season())].index)
    if len(seasons) < 3:
        raise ValueError('At least three complete seasons are needed.')
    return seasons[-2], seasons[-1]  # validation, test (as NHL.train_and_evaluate)


def score(y, p):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return {'games': int(len(y)), 'accuracy': float(accuracy_score(y, p >= .5)),
            'log_loss': float(log_loss(y, p, labels=[0, 1]))}


def build(data_dir):
    game, teams, goalies, _ = load_and_clean(data_dir)
    base = assemble_dataset(game, build_team_features(game, teams), build_goalie_features(game, goalies))
    return base, add_context(base, game, teams, goalies)


def choose_c(context, validation):
    rows, columns = model_inputs(context)
    train, valid = rows[rows.season < validation], rows[rows.season == validation]
    losses = {c: score(valid.home_win, predict_probabilities(clone(logistic(c)).fit(train[columns], train.home_win),
                                                             None, valid[columns]))['log_loss'] for c in C_GRID}
    return min(losses, key=losses.get), losses


def compare(base, context, incumbent, template, validation):
    """Incumbent (own inputs) vs new recipe (context inputs) on the same validation and recent games."""
    result = {}
    for label, frame, model in (('current', base, incumbent['model']), ('new', context, template)):
        rows, columns = model_inputs(frame)
        train, valid = rows[rows.season < validation], rows[rows.season == validation]
        fitted = clone(model).fit(train[columns], train.home_win)
        ordered = rows.sort_values(['date_time_GMT', 'game_id'])
        recent = ordered[ordered.season == ordered.season.max()].tail(RECENT_CHECK_GAMES)
        older = ordered[ordered.date_time_GMT < recent.date_time_GMT.min()]
        recent_fit = clone(model).fit(older[columns], older.home_win)
        result[label] = {'validation': score(valid.home_win, predict_probabilities(fitted, None, valid[columns])),
                         'recent': score(recent.home_win, predict_probabilities(recent_fit, None, recent[columns])),
                         'validation_ids': sorted(valid.game_id.astype(int))[:3] + [len(valid)]}
    if result['current']['validation_ids'] != result['new']['validation_ids']:
        raise RuntimeError('The two recipes were not scored on the same games.')
    checks = {'validation_log_loss': result['new']['validation']['log_loss'] <= result['current']['validation']['log_loss'] + 1e-12,
              'recent_log_loss': result['new']['recent']['log_loss'] <= result['current']['recent']['log_loss'] + RECENT_LOG_LOSS_TOLERANCE}
    return {'accepted': bool(all(checks.values())), 'checks': checks, **result, 'validation_season': int(validation),
            'policy': 'context_switch_v1', 'test_used_for_promotion': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--apply', action='store_true', help='switch the active model when the check passes')
    args = parser.parse_args()
    pointer_path = PROJECT_DIR / 'data' / 'active_model.json'
    pointer = json.loads(pointer_path.read_text())
    data_dir, model_path = PROJECT_DIR / pointer['data_dir'], PROJECT_DIR / pointer['model']
    incumbent = joblib.load(model_path)
    if uses_context(incumbent.get('feature_version')):
        print('The active model already uses the context inputs. Nothing to do.')
        return
    if incumbent.get('feature_version') != FEATURE_VERSION or incumbent.get('scaler') is not None:
        raise SystemExit('The active model uses an unexpected recipe; review it by hand first.')
    base, context = build(data_dir)
    validation, test = seasons_for(context)
    c, losses = choose_c(context, validation)
    template = logistic(c)
    print(f'Validation season {validation}: chose C={c} (log loss by C: {losses})')
    check = compare(base, context, incumbent, template, validation)
    check['chosen_c'], check['c_log_losses'] = c, losses
    print(json.dumps({k: v for k, v in check.items() if k in ('accepted', 'checks', 'current', 'new')}, indent=1))
    parent = PROJECT_DIR / 'data' / 'releases'
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='iceedge-context-', dir=parent) as directory:
        staging = Path(directory)
        for item in data_dir.iterdir():
            if item.is_file() and item.suffix in ('.csv', '.json') and item.name != 'promotion.json':
                shutil.copy2(item, staging / item.name)
        train_and_evaluate(context, staging / 'nhl_model_final.joblib', template=template)
        atomic_json(check, staging / 'promotion.json')
        if not check['accepted']:
            raise SystemExit('Safety check failed: the current model stays active.')
        if not args.apply:
            print('Check passed. Dry run only: run again with --apply to switch.')
            return
        release = parent / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"
        os.replace(staging, release)
        os.makedirs(staging)  # TemporaryDirectory cleans up its (now empty) path
    atomic_json({'data_dir': str(release.relative_to(PROJECT_DIR)),
                 'model': str((release / 'nhl_model_final.joblib').relative_to(PROJECT_DIR)),
                 'previous_data_dir': pointer['data_dir'], 'previous_model': pointer['model']}, pointer_path)
    print(f'Switched to {release.relative_to(PROJECT_DIR)}. Restart the app to load it.')


if __name__ == '__main__':
    main()
