"""Resumable API-only NHL goal experiment; never activate a production model."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path

import joblib

from goal_prediction import eligible, train
from update_data import PROJECT_DIR, atomic_json, current_season, season_range
from nhl_goal_history import collect, normalize

ROOT = PROJECT_DIR / 'data/research/api_goals_20261105'


def run(root, first, last, download, walk_forward=False):
    seasons = season_range(first, last)
    if download:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda season: collect(season, root, refresh=season == current_season()), seasons))
    rows, hashes = [], {}
    for season in seasons:
        path = root / 'sources' / f'{season}.json'
        raw = path.read_bytes()
        hashes[str(season)] = hashlib.sha256(raw).hexdigest()
        rows.extend(normalize(json.loads(raw)))
    rows = eligible(rows)
    spec = {'source_sha256': hashes, 'first_season': first, 'last_season': last,
            'training_input': 'Official API JSON only; no CSV reads',
            'scope': 'Modern no-tie era regular season; playoffs excluded',
            'target': 'Both final scores exactly correct before the game',
            'selection': 'Existing train() candidates and validation guard; latest completed season test',
            'test_previously_examined': True, 'production_activation': False}
    atomic_json(spec, root/'experiment.json')
    print(f'Training on {len(rows)} verified API games', flush=True)
    model, report, predictions, history = train(rows, 'nhl')
    joblib.dump(model, root/'model.joblib')
    (root/'model.joblib').chmod(0o600)
    for name, value in [('history', history), ('test-predictions', predictions)]:
        (root/f'{name}.json.gz').write_bytes(gzip.compress(json.dumps(value).encode(), mtime=0))
    report.update(api_experiment=spec, artifact_sha256=hashlib.sha256((root/'model.joblib').read_bytes()).hexdigest())
    atomic_json(report, root/'report.json')
    if walk_forward:
        from goal_prediction import GoalPrediction
        from research_goal_prediction import evaluate
        incumbent, metadata, _, _ = GoalPrediction().load('nhl', 'nhl')
        incumbent = incumbent['pregame'] if isinstance(incumbent, dict) else incumbent
        study = evaluate(rows, incumbent)
        study.update(api_experiment=spec, reference_release=metadata['version'])
        atomic_json(study, root/'walk-forward.json')
    print(json.dumps({'model': report['name'], 'test': report['test'], 'test_end': report['test_end']}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--walk-forward', action='store_true', help='Evaluate the existing nine candidates across earlier seasons.')
    parser.add_argument('--first', type=int, default=20052006)
    parser.add_argument('--last', type=int, default=current_season())
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True, mode=0o700)
    run(args.root, args.first, args.last, args.download, args.walk_forward)
