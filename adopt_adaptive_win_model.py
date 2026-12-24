"""Switch the live winner model to the NEW recipe (model version adaptive_v1), or roll it back (owner approved 24 Dec 2026).

NEW recipe (docs/MODEL_FIX_2026_12.md, walk-forward 62.1% this season vs 60.7% for the old one):
  inputs = production + context inputs + nhl_win_adaptive.ALL_COLUMNS (season-following home advantage, fast in-season
  Elo, EW goal difference, last-10 wins, power play %, penalty kill %, team save %, shot share);
  model  = nhl_win_adaptive.SeasonWeightedLogistic (C=0.03, seasons weighted by age, half-life 4 seasons).

Where it runs: the active model lives in the private pipeline state, so deploy/actions_job.py calls switch() after it
pulls the state and before it builds the app. Safe on every run:
  * data/winner_switch.json records the outcome ('adopted', 'rejected', 'rolled_back'); once it exists the switch is
    never tried again, so a rejected check or a rollback is never undone by a later run;
  * only the reviewed live recipe (production + context inputs) is replaced; anything else is left alone;
  * the safety check of adopt_context_win_model.compare must pass (validation-season log loss not worse; newest 150
    games within the daily retrain's tolerance), otherwise the current model stays;
  * the old release is copied to data/releases/rollback-pre-adaptive (never pruned, shipped in the state) and named
    in data/winner_rollback.json, so the old model stays loadable however many daily retrains follow.
Picks already saved are not touched; unplayed picks are re-made by the normal "older model" rule before puck drop.

Roll back: set the GitHub repository variable ICEEDGE_WINNER_MODEL=previous (the next run calls rollback()),
or locally: python adopt_adaptive_win_model.py --rollback
Usage:      python adopt_adaptive_win_model.py [--apply]     # check only / check and switch
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import shutil

import joblib

from NHL import assemble_dataset, build_goalie_features, build_team_features, load_and_clean, train_and_evaluate
from adopt_context_win_model import compare, seasons_for
from nhl_context_features import add_context, uses_context
from nhl_win_adaptive import SeasonWeightedLogistic, add_adaptive_inputs, uses_adaptive
from update_data import atomic_json

PROJECT_DIR = Path(__file__).resolve().parent
ROLLBACK_FOLDER = 'rollback-pre-adaptive'


def _paths(project):
    data = Path(project) / 'data'
    return data / 'active_model.json', data / 'winner_switch.json', data / 'winner_rollback.json', data / 'releases'


def build(data_dir):
    game, teams, goalies, _ = load_and_clean(data_dir)
    base = assemble_dataset(game, build_team_features(game, teams), build_goalie_features(game, goalies))
    context = add_context(base, game, teams, goalies)
    return context, add_adaptive_inputs(context, game, teams)


def switch(project=PROJECT_DIR, apply=True, log=print):
    """Returns 'already_decided', 'already_adaptive', 'unexpected_recipe', 'checked', 'rejected' or 'adopted'."""
    project = Path(project)
    pointer_path, record_path, rollback_path, parent = _paths(project)
    if record_path.is_file():
        return 'already_decided'
    pointer = json.loads(pointer_path.read_text())
    data_dir, model_path = project / pointer['data_dir'], project / pointer['model']
    incumbent = joblib.load(model_path)  # our own trained bundle from the private state (as adopt_context_win_model)
    if uses_adaptive(incumbent.get('feature_version')):
        return 'already_adaptive'
    if not uses_context(incumbent.get('feature_version')) or incumbent.get('scaler') is not None:
        return 'unexpected_recipe'
    context, adaptive = build(data_dir)
    validation, _ = seasons_for(adaptive)
    template = SeasonWeightedLogistic()
    check = compare(context, adaptive, incumbent, template, validation)
    check.update(policy='adaptive_switch_v1', recipe={'C': template.C, 'half_life_seasons': template.half_life_seasons})
    log(json.dumps({k: check[k] for k in ('accepted', 'checks', 'current', 'new')}))
    now = datetime.now(timezone.utc)
    if not check['accepted']:
        if apply:
            atomic_json({'status': 'rejected', 'at': now.isoformat(), 'check': check}, record_path)
        return 'rejected'
    if not apply:
        return 'checked'
    parent.mkdir(parents=True, exist_ok=True)
    release = parent / f'{now:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}'
    staging = parent / f'.staging-{release.name}'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    for item in data_dir.iterdir():
        if item.is_file() and item.suffix in ('.csv', '.json') and item.name != 'promotion.json':
            shutil.copy2(item, staging / item.name)
    train_and_evaluate(adaptive, staging / 'nhl_model_final.joblib', template=template)
    atomic_json(check, staging / 'promotion.json')
    backup = parent / ROLLBACK_FOLDER
    if not backup.exists():
        shutil.copytree(data_dir, backup)
    staging.rename(release)
    atomic_json({'data_dir': f'data/releases/{ROLLBACK_FOLDER}',
                 'model': f'data/releases/{ROLLBACK_FOLDER}/{model_path.name}',
                 'feature_version': incumbent.get('feature_version'), 'saved_at': now.isoformat(),
                 'from_release': pointer['data_dir']}, rollback_path)
    atomic_json({'data_dir': str(release.relative_to(project)),
                 'model': str((release / 'nhl_model_final.joblib').relative_to(project)),
                 'previous_data_dir': pointer['data_dir'], 'previous_model': pointer['model']}, pointer_path)
    atomic_json({'status': 'adopted', 'at': now.isoformat(), 'release': release.name,
                 'model_version': adaptive.attrs['feature_version'],
                 'check': check}, record_path)
    return 'adopted'


def rollback(project=PROJECT_DIR):
    """Point the app back at the pre-switch model: 'no_rollback', 'already_previous' or 'rolled_back'."""
    project = Path(project)
    pointer_path, record_path, rollback_path, _ = _paths(project)
    if not rollback_path.is_file():
        return 'no_rollback'
    saved = json.loads(rollback_path.read_text())
    pointer = json.loads(pointer_path.read_text())
    if pointer['data_dir'] == saved['data_dir']:
        return 'already_previous'
    if not (project / saved['model']).is_file():
        return 'no_rollback'
    atomic_json({'data_dir': saved['data_dir'], 'model': saved['model'],
                 'previous_data_dir': pointer['data_dir'], 'previous_model': pointer['model']}, pointer_path)
    atomic_json({'status': 'rolled_back', 'at': datetime.now(timezone.utc).isoformat(),
                 'from': pointer['data_dir']}, record_path)
    return 'rolled_back'


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--apply', action='store_true', help='switch the active model when the check passes')
    parser.add_argument('--rollback', action='store_true', help='go back to the model saved before the switch')
    args = parser.parse_args()
    print(rollback() if args.rollback else switch(apply=args.apply))


if __name__ == '__main__':
    main()
