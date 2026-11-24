"""Resume official recent-season play-by-play collection, one game at a time."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

import live_model
from update_data import atomic_csv, atomic_json, fetch_json, fetch_season_games, WEB_API_BASE


def validate_states(frame, game):
    required = ['game_id', 'season', 'bucket', *live_model.FEATURES, 'home_win']
    if not set(required).issubset(frame) or not np.isfinite(frame[required].to_numpy(dtype=float)).all():
        raise ValueError('Play-by-play states are incomplete or non-finite.')
    if (len(frame) < 6 or set(frame.game_id) != {int(game['id'])} or
            set(frame.season) != {int(game['season'])} or frame.bucket.duplicated().any()):
        raise ValueError('Play-by-play identity or bucket coverage mismatch.')
    home, away = game.get('homeScore'), game.get('visitingScore')
    if not isinstance(home, int) or not isinstance(away, int) or home == away:
        raise ValueError('Official final result is unavailable.')
    if not frame.home_win.eq(int(home > away)).all():
        raise ValueError('Play-by-play labels disagree with the official final result.')
    if (frame.seconds_left.lt(0).any() or frame.seconds_left.gt(3600).any() or
            ((frame.overtime == 0) & frame.seconds_left.eq(0)).any() or
            ((frame.overtime == 1) & frame.score_diff.ne(0)).any()):
        raise ValueError('Result-revealing final states are excluded.')
    return frame[required]


def collect(seasons, root=live_model.ROOT):
    directory = root / 'backfill'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    progress = {'started_at': datetime.now(timezone.utc).isoformat(), 'seasons': {}, 'complete': False}
    # Research caches are reused only after checking their identities and final labels.
    research = live_model.PROJECT / 'data' / 'evaluations' / 'live_cache'
    for season in seasons:
        target = directory / str(season)
        target.mkdir(exist_ok=True, mode=0o700)
        registry = target / 'registry.json'
        if registry.is_file():
            games = json.loads(registry.read_text())
        else:
            games = [game for game in fetch_season_games(season)
                     if game['gameType'] == 2 and game['gameStateId'] in (6, 7)]
            if not games:
                raise RuntimeError(f'No completed official regular-season games for {season}.')
            atomic_json(games, registry)
        item = progress['seasons'][str(season)] = {'official_games': len(games), 'collected': 0, 'failed_game_ids': []}
        frames = []
        for game in sorted(games, key=lambda row: (row['gameDate'], row['id'])):
            path = target / f'{game["id"]}.csv'
            cached = research / str(season) / path.name
            try:
                frame = None
                for source in (path, cached):
                    if source.is_file():
                        try:
                            frame = validate_states(pd.read_csv(source), game)
                            break
                        except (ValueError, KeyError):
                            continue
                if frame is None:
                    frame = validate_states(live_model.modern_snapshots(fetch_json(
                        f'{WEB_API_BASE}/gamecenter/{game["id"]}/play-by-play', timeout=15)), game)
                    time.sleep(.1)
                    source = None
                if source != path:
                    atomic_csv(frame, path)
                frames.append(frame)
                item['collected'] += 1
            except (RuntimeError, ValueError, KeyError) as error:
                item['failed_game_ids'].append(int(game['id']))
                print(f'{season} game {game["id"]} will retry: {error}', flush=True)
            if (item['collected'] + len(item['failed_game_ids'])) % 25 == 0:
                progress['updated_at'] = datetime.now(timezone.utc).isoformat()
                atomic_json(progress, directory / 'progress.json')
                print(f'{season}: {item["collected"]}/{len(games)} verified, {len(item["failed_game_ids"])} pending', flush=True)
        # Publish collected states independently of model activation; failed IDs remain explicit.
        if frames:
            atomic_csv(pd.concat(frames, ignore_index=True), target / 'states.csv')
        progress['updated_at'] = datetime.now(timezone.utc).isoformat()
        atomic_json(progress, directory / 'progress.json')
    progress['complete'] = all(not item['failed_game_ids'] and item['collected'] == item['official_games']
                               for item in progress['seasons'].values())
    atomic_json(progress, directory / 'progress.json')
    return progress


def merged_states(root=live_model.ROOT):
    frames = [pd.read_csv(root / 'snapshots.csv')]
    for path in sorted((root / 'backfill').glob('*/states.csv')):
        frames.append(pd.read_csv(path))
    return pd.concat(frames, ignore_index=True).drop_duplicates(['game_id', 'bucket'], keep='last')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect', action='store_true')
    parser.add_argument('--seasons', nargs='+', type=int, default=[year * 10000 + year + 1 for year in range(2020, 2026)])
    args = parser.parse_args()
    if not args.collect:
        parser.error('Use --collect; collection never activates a model.')
    from update_data import validate_season
    print(json.dumps(collect([validate_season(season) for season in args.seasons]), indent=2))
