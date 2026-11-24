"""Forward-trained shot quality from existing local events and verified NHL feeds."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder
from threadpoolctl import threadpool_limits

from check_goal_predictions import CACHE
from update_data import PROJECT_DIR, WEB_API_BASE, atomic_csv, atomic_json, fetch_json, regular_season_rows

ROOT = PROJECT_DIR / 'data/goals/shot_quality'
SHOT_COLUMNS = ['game_id', 'team_id', 'goalie_id', 'distance', 'angle', 'shot_type', 'goal']
SHOT_TYPES = {'shot-on-goal', 'missed-shot', 'goal'}


def shot_type(value):
    return str(value).lower().replace(' shot', '').replace(' ', '-') if pd.notna(value) else 'unknown'


def geometry(x, y, attack_sign):
    if x is None or y is None or attack_sign is None or pd.isna(x) or pd.isna(y):
        return np.nan, np.nan
    if (isinstance(x, bool) or isinstance(y, bool) or not np.isfinite([x, y]).all()
            or abs(x) > 100 or abs(y) > 42.5):
        raise ValueError('Invalid shot coordinates.')
    dx = 89 - x * attack_sign
    return float(np.hypot(dx, y)), float(np.degrees(np.arctan2(abs(y), dx)))


def modern_shots(payload, registry):
    if (payload.get('id') != registry['id'] or payload.get('season') != registry['season']
            or payload.get('gameType') != 2 or payload.get('gameState') not in ('OFF', 'FINAL')
            or [payload.get('homeTeam', {}).get('score'), payload.get('awayTeam', {}).get('score')]
                != [registry['homeScore'], registry['visitingScore']]
            or payload.get('homeTeam', {}).get('id') != registry['homeTeamId']
            or payload.get('awayTeam', {}).get('id') != registry['visitingTeamId']):
        raise ValueError('Shot feed identity or final result disagrees with the official registry.')
    rows, seen, full_sog = [], {}, {registry['homeTeamId']: 0, registry['visitingTeamId']: 0}
    for play in payload.get('plays', []):
        if play.get('typeDescKey') not in SHOT_TYPES:
            continue
        period = play.get('periodDescriptor', {})
        if period.get('periodType') not in ('REG', 'OT'):
            continue
        identity = play.get('eventId')
        if type(identity) is not int:
            raise ValueError('Shot event needs a stable integer identifier.')
        if identity in seen:
            if seen[identity] != play:
                raise ValueError('Conflicting shot events; refusing arbitrary deduplication.')
            continue
        seen[identity] = play
        details = play.get('details', {})
        team = details.get('eventOwnerTeamId')
        if type(team) is not int or team not in full_sog:
            raise ValueError('Shot belongs to an unexpected team.')
        if play['typeDescKey'] in ('goal', 'shot-on-goal'):
            full_sog[team] += 1
        if period.get('periodType') != 'REG' or period.get('number') not in (1, 2, 3):
            continue
        defending = play.get('homeTeamDefendingSide')
        sign = (1 if defending == 'left' else -1) if defending in ('left', 'right') else None
        if team != registry['homeTeamId'] and sign is not None:
            sign *= -1
        distance, angle = geometry(details.get('xCoord'), details.get('yCoord'), sign)
        rows.append([registry['id'], team, details.get('goalieInNetId'), distance, angle,
                     shot_type(details.get('shotType')), int(play['typeDescKey'] == 'goal')])
    if not rows:
        raise ValueError('No verified regulation shot attempts.')
    for side in ('home', 'away'):
        team = payload[side + 'Team']
        if type(team.get('sog')) is not int or full_sog[team['id']] != team['sog']:
            raise ValueError('Incomplete play-by-play shot coverage.')
    return pd.DataFrame(rows, columns=SHOT_COLUMNS)


def collect(seasons, root=ROOT):
    directory = root / 'official'; directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    games = []
    for season in seasons:
        registry = json.loads((CACHE / f'{season}.json').read_text())['rows']
        games.extend(game for game in registry if game['gameType'] == 2 and game['gameStateId'] in (6, 7))
    def one(game):
        path = directory / f'{game["id"]}.json.gz'
        if path.is_file():
            try:
                payload = json.loads(gzip.decompress(path.read_bytes()))
                modern_shots(payload, game)
                return True, None
            except (OSError, ValueError):
                pass
        error = None
        for attempt in range(3):
            try:
                payload = fetch_json(f'{WEB_API_BASE}/gamecenter/{game["id"]}/play-by-play', timeout=20)
                modern_shots(payload, game)
                raw = gzip.compress(json.dumps(payload, separators=(',', ':')).encode(), mtime=0)
                with tempfile.NamedTemporaryFile('wb', dir=directory, delete=False) as output:
                    temporary = Path(output.name); output.write(raw)
                try:
                    os.replace(temporary, path)
                finally:
                    temporary.unlink(missing_ok=True)
                return True, None
            except (RuntimeError, ValueError, OSError) as exc:
                error = type(exc).__name__ + ': ' + str(exc)[:180]
                if attempt < 2:
                    time.sleep(attempt + 1)
        return False, {'game_id': game['id'], 'error': error}
    progress = {'started_at': datetime.now(timezone.utc).isoformat(), 'games': len(games), 'verified': 0, 'failed': []}
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {executor.submit(one, game): game for game in games}
        for future in as_completed(futures):
            try:
                success, error = future.result()
            except (OSError, ValueError) as exc:
                success, error = False, {'game_id': futures[future]['id'], 'error': str(exc)[:180]}
            progress['verified'] += int(success)
            if error:
                progress['failed'].append(error)
            if (progress['verified'] + len(progress['failed'])) % 100 == 0:
                atomic_json(progress, root / 'collection.json')
                print('Shot feeds:', progress['verified'], '/', len(games), 'failed', len(progress['failed']), flush=True)
    progress['complete'] = progress['verified'] == len(games) and bool(games)
    progress['finished_at'] = datetime.now(timezone.utc).isoformat()
    atomic_json(progress, root / 'collection.json')
    return progress


def legacy_shots(project=PROJECT_DIR):
    games = regular_season_rows(pd.read_csv(project / 'game.csv').drop_duplicates())
    if games.game_id.duplicated().any():
        raise ValueError('Conflicting legacy match metadata.')
    games = games.set_index('game_id')
    selected = []
    columns = ['play_id', 'game_id', 'team_id_for', 'event', 'secondaryType', 'x', 'y', 'period', 'periodType']
    for chunk in pd.read_csv(project / 'game_plays.csv', usecols=columns, chunksize=200_000):
        frame = chunk[chunk.event.isin(['Shot', 'Missed Shot', 'Goal']) & chunk.periodType.eq('REGULAR')
                      & chunk.period.isin([1, 2, 3]) & chunk.game_id.isin(games.index)].copy()
        frame['season'] = frame.game_id.map(games.season)
        # Earlier legacy seasons contain almost exclusively goals, not complete shots.
        frame = frame[frame.season.between(20102011, 20172018)]
        if len(frame):
            selected.append(frame)
    frame = pd.concat(selected, ignore_index=True).drop_duplicates()
    if frame.play_id.duplicated().any():
        raise ValueError('Conflicting local shot records require reconciliation.')
    records = []
    for row in frame.itertuples():
        game = games.loc[row.game_id]
        defending = game.home_rink_side_start
        if row.team_id_for not in (game.home_team_id, game.away_team_id):
            raise ValueError('Legacy shot has an unexpected team.')
        sign = (1 if defending == 'left' else -1) if defending in ('left', 'right') else None
        if row.period % 2 == 0 and sign is not None:
            sign *= -1
        if row.team_id_for != game.home_team_id and sign is not None:
            sign *= -1
        distance, angle = geometry(row.x, row.y, sign)
        records.append([row.game_id, row.team_id_for, None, distance, angle, shot_type(row.secondaryType),
                        int(row.event == 'Goal'), int(row.season)])
    return pd.DataFrame(records, columns=[*SHOT_COLUMNS, 'season'])


def make_shot_model():
    transform = ColumnTransformer([('geometry', 'passthrough', ['distance', 'angle']),
        ('type', OneHotEncoder(handle_unknown='ignore', sparse_output=False), ['shot_type'])])
    return make_pipeline(transform, HistGradientBoostingClassifier(max_iter=100, max_leaf_nodes=15,
        min_samples_leaf=100, l2_regularization=5, early_stopping=False, random_state=42))


def train_local(root=ROOT):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    source = root / 'legacy-shots.csv'
    if not source.exists():
        atomic_csv(legacy_shots(), source)
    frame = pd.read_csv(source)
    training, validation, testing = frame.season < 20162017, frame.season == 20162017, frame.season == 20172018
    if min(training.sum(), validation.sum(), testing.sum()) < 1000:
        raise ValueError('Insufficient chronological shot coverage.')
    model = make_shot_model()
    with threadpool_limits(limits=1):
        model.fit(frame.loc[training], frame.loc[training, 'goal'])
        reports = {}
        for name, mask in (('validation', validation), ('test', testing)):
            predicted = model.predict_proba(frame.loc[mask])[:, 1]
            actual = frame.loc[mask, 'goal']
            reports[name] = {'shots': int(mask.sum()), 'log_loss': float(log_loss(actual, predicted)),
                'brier': float(brier_score_loss(actual, predicted)), 'auc': float(roc_auc_score(actual, predicted)),
                'mean_xg': float(predicted.mean()), 'goal_rate': float(actual.mean())}
    joblib.dump(model, root / 'shot-model.joblib')
    report = {'policy': 'forward_local_geometry_xg_v1', 'trained_through_season': 20152016,
        'training_shots': int(training.sum()), 'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'artifact_sha256': hashlib.sha256((root / 'shot-model.joblib').read_bytes()).hexdigest(),
        **reports, 'features': ['distance', 'angle', 'shot_type'],
        'note': 'Research shot-quality model frozen before the 2016–17 season. Missing coordinates stay missing. '
                'Empty-net and manpower labels exist only for legacy goals and are deliberately excluded. '
                'This is not a confirmed-starter model or evidence of better team-score accuracy.'}
    atomic_json(report, root / 'shot-model-report.json')
    return report


def fit_forward_shots(history, season):
    if not len(history) or history.season.max() >= season or history.goal.nunique() != 2:
        raise ValueError('Shot-model fitting needs both outcomes strictly before its feature season.')
    model = make_shot_model()
    with threadpool_limits(limits=1):
        model.fit(history, history.goal)
    return model


def aggregate(seasons, root=ROOT, forward=False):
    report = json.loads((root / 'shot-model-report.json').read_text())
    if hashlib.sha256((root / 'shot-model.joblib').read_bytes()).hexdigest() != report['artifact_sha256']:
        raise ValueError('Shot-model checksum mismatch.')
    model = joblib.load(root / 'shot-model.joblib')
    results, missing, prior, versions = [], [], {}, {}
    with threadpool_limits(limits=1):
        for season in seasons:
            if season <= report['trained_through_season']:
                raise ValueError('Shot quality must be evaluated strictly after its fitted seasons.')
            earlier = sorted(prior)[-2:]
            model_hash = report['artifact_sha256']
            trained_through = report['trained_through_season']
            if forward and len(earlier) == 2:
                training = pd.concat([prior[item] for item in earlier], ignore_index=True)
                model = fit_forward_shots(training, season)
                target = root / 'forward' / str(season); target.mkdir(parents=True, exist_ok=True, mode=0o700)
                joblib.dump(model, target / 'shot-model.joblib')
                model_hash = hashlib.sha256((target / 'shot-model.joblib').read_bytes()).hexdigest()
                trained_through = max(earlier)
                atomic_json({'feature_season': season, 'training_seasons': earlier, 'artifact_sha256': model_hash,
                    'training_shots': len(training), 'features': ['distance', 'angle', 'shot_type']}, target / 'report.json')
            versions[str(season)] = {'artifact_sha256': model_hash, 'trained_through_season': trained_through}
            games = json.loads((CACHE / f'{season}.json').read_text())['rows']
            season_shots = []
            for game in games:
                if game['gameType'] != 2 or game['gameStateId'] not in (6, 7):
                    continue
                path = root / 'official' / f'{game["id"]}.json.gz'
                if not path.exists():
                    missing.append(game['id']); continue
                shots = modern_shots(json.loads(gzip.decompress(path.read_bytes())), game)
                shots['season'] = season
                shots['xg'] = model.predict_proba(shots)[:, 1]
                if forward:
                    season_shots.append(shots)
                for side, team in (('home', game['homeTeamId']), ('away', game['visitingTeamId'])):
                    selected = shots.team_id == team
                    results.append({'game_id': str(game['id']), 'side': side, 'team_id': team, 'season': season,
                        'xg_for': float(shots.loc[selected, 'xg'].sum()), 'xg_against': float(shots.loc[~selected, 'xg'].sum()),
                        'regulation_goals_for': int(shots.loc[selected, 'goal'].sum()),
                        'regulation_goals_against': int(shots.loc[~selected, 'goal'].sum()),
                        'attempts': int(selected.sum()), 'missing_geometry': int(shots.loc[selected, 'distance'].isna().sum()),
                        'shot_model_sha256': model_hash})
            if forward and season_shots:
                prior[season] = pd.concat(season_shots, ignore_index=True)
                for old in sorted(prior)[:-2]:
                    del prior[old]
            print('Shot quality aggregated', season, 'using model trained through', trained_through, flush=True)
    suffix = '-forward' if forward else ''
    atomic_csv(pd.DataFrame(results), root / f'team-xg{suffix}.csv')
    result = {'games': len(results) // 2, 'missing_game_ids': missing, 'complete': not missing and bool(results),
              'model_versions': versions, 'forward_trained': forward}
    atomic_json(result, root / f'aggregation{suffix}.json')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['train-local', 'collect', 'aggregate', 'aggregate-forward'])
    parser.add_argument('--seasons', type=int, nargs='+', default=list(range(2020, 2027)))
    args = parser.parse_args()
    seasons = [year * 10001 + 1 if year < 10000 else year for year in args.seasons]
    result = train_local() if args.action == 'train-local' else (collect(seasons) if args.action == 'collect'
        else aggregate(seasons, forward=args.action == 'aggregate-forward'))
    print(json.dumps(result, indent=2))
    if result.get('complete') is False:
        raise SystemExit(1)
