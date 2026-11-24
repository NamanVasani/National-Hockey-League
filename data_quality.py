"""Describe source drift without deleting history or changing model features."""
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from NHL import BASE_STATS


def report(games, teams, goalies, team_info):
    flags = []
    if games.game_id.duplicated().any() or teams.duplicated(['game_id', 'team_id']).any():
        flags.append('Duplicate game or team identities')
    known_teams = set(team_info.team_id)
    if not set(teams.team_id).issubset(known_teams):
        flags.append('Team IDs missing from the official team mapping')
    pairs = set(zip(teams.game_id, teams.team_id))
    if not set(zip(goalies.game_id, goalies.team_id)).issubset(pairs):
        flags.append('Goalie game/team IDs do not match a recorded team')
    goalie_ids = pd.to_numeric(goalies.player_id, errors='coerce')
    if (~np.isfinite(goalie_ids) | goalie_ids.le(0) | goalie_ids.mod(1).ne(0)).any():
        flags.append('Invalid or missing goalie identities')
    # Keep reporting duplicate identities without multiplying rows or rewriting source data.
    rows = teams.merge(games[['game_id', 'season', 'date_time_GMT']].drop_duplicates('game_id'),
                       on='game_id', how='left', validate='many_to_one')
    if rows.season.isna().any():
        flags.append('Team rows have no matching official game')
    summaries, changes = {}, []
    columns = [name for name in BASE_STATS if name in rows]
    previous = None
    for season, frame in rows.groupby('season', sort=True):
        summary = {}
        for name in columns:
            values = pd.to_numeric(frame[name], errors='coerce').astype(float)
            missing = ~np.isfinite(values)
            clean = values[~missing]
            summary[name] = {'mean': None if clean.empty else float(clean.mean()),
                'std': None if clean.empty else float(clean.std(ddof=0)),
                'missing_rate': float(missing.mean())}
            if previous and len(frame) >= 100:
                before, after = summaries[previous]['features'][name], summary[name]
                ratio, shifted = None, None
                if before['mean'] is not None and after['mean'] is not None:
                    ratio = after['mean'] / before['mean'] if before['mean'] else None
                    shifted = abs(after['mean'] - before['mean']) / max(before['std'], .01)
                if ((shifted is not None and shifted >= 1) or (ratio is not None and (ratio >= 1.75 or ratio <= 1 / 1.75))
                        or after['missing_rate'] > before['missing_rate'] + .05):
                    changes.append({'feature': name, 'previous_season': previous, 'season': int(season),
                        'mean_ratio': ratio, 'standardized_mean_shift': shifted,
                        'missing_rate_change': after['missing_rate'] - before['missing_rate']})
        summaries[str(int(season))] = {'team_games': len(frame), 'features': summary}
        previous = str(int(season))
    latest = rows.sort_values(['date_time_GMT', 'game_id']).tail(400)
    rolling = {}
    for name in columns:
        values = pd.to_numeric(latest[name], errors='coerce').astype(float)
        missing = ~np.isfinite(values)
        clean = values[~missing]
        rolling[name] = {'mean': None if clean.empty else float(clean.mean()),
                         'missing_rate': float(missing.mean())}
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'identity_flags': flags,
            'season_distributions': summaries, 'distribution_alerts': changes,
            'latest_200_games': rolling,
            'status': 'review' if flags or changes else 'ok',
            'policy': 'Review alerts before changing features. Distribution changes do not establish their cause. History is retained.'}
