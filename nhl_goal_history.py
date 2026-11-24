"""Official API JSON history used only by NHL goal training."""
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np

from check_goal_predictions import official_results
from update_data import (REPORTS, atomic_json, current_season, fetch_report,
                         fetch_season_games, parse_season, season_range)


def collect(season, root, refresh=False):
    path = Path(root) / 'sources' / f'{season}.json'
    if path.exists() and not refresh:
        return path
    registry = fetch_season_games(season)
    reports = {name: fetch_report(endpoint, season) for name, endpoint in REPORTS.items()}
    payload = {'season': season, 'fetched_at': datetime.now(timezone.utc).isoformat(),
               'registry': registry, 'reports': reports, 'source': 'https://api.nhle.com/stats/rest/en'}
    normalize(payload)
    atomic_json(payload, path)
    return path


def normalize(payload):
    season = payload['season']
    official = official_results(payload['registry'], season)
    games, teams, goalies, people = parse_season(season, payload['reports'])
    if set(games.game_id.astype(str)) != set(official):
        raise ValueError(f'{season}: statistics and completed regular-season registry differ')
    if not official:
        return []
    people = people.set_index('team_id').to_dict('index')
    team = teams.set_index(['game_id', 'team_id']).to_dict('index')
    nets = goalies.groupby(['game_id', 'team_id'])[['saves', 'shots']].sum(min_count=1).to_dict('index')
    rows = []
    for game in games.itertuples():
        verified = official[str(game.game_id)]
        if [game.home_team_id, game.away_team_id] != [verified['home_id'], verified['away_id']]:
            raise ValueError('API participant identity mismatch')
        reported = [game.home_goals, game.away_goals]
        # Team statistics exclude the shootout decider; the official final includes it.
        if verified['settled_in'] == 'SO' and reported[0] == reported[1]:
            reported[int(verified['score'][1] > verified['score'][0])] += 1
        if reported != verified['score']:
            raise ValueError(f'{game.game_id}: API score sources disagree')
        row = {'game_id': str(game.game_id), 'season': season, 'state': 'OFF',
               'history_source': 'official_nhl_api_json',
               'game_date': verified['day'], 'start_time_utc': verified['day']+'T12:00:00+00:00',
               'history_only': True, 'time_confirmed': False, 'neutral': None,
               'home_score': verified['score'][0], 'away_score': verified['score'][1]}
        for side, other in [('home', 'away'), ('away', 'home')]:
            identity = getattr(game, side+'_team_id'); opponent = getattr(game, other+'_team_id')
            own, against = team[(game.game_id, identity)], team[(game.game_id, opponent)]
            net = nets.get((game.game_id, identity), {})
            row[side] = str(people[identity]['abbreviation'])
            row[side+'_name'] = str(people[identity]['teamName'])
            row[side+'_stats'] = {'shots': own['shots'], 'shots_against': against['shots'],
                'pp_goals': own['powerPlayGoals'], 'pp_chances': own['powerPlayOpportunities'],
                'pp_goals_against': against['powerPlayGoals'], 'pp_chances_against': against['powerPlayOpportunities'],
                'saves': net.get('saves', np.nan), 'goalie_shots': net.get('shots', np.nan),
                'faceoffs': own['faceOffWinPercentage'], 'scored_goals': own['goals'],
                **{key: own[key] for key in ('hits', 'blocked', 'pim', 'giveaways', 'takeaways')}}
        rows.append(row)
    return rows


def history(root):
    """Reuse completed seasons; refresh ongoing API history at most hourly."""
    rows = []
    last = current_season()
    now = datetime.now(timezone.utc)
    for season in season_range(20052006, last):
        path = Path(root) / 'sources' / f'{season}.json'
        payload = json.loads(path.read_text()) if path.exists() else None
        if payload is not None and payload.get('season') != season:
            raise ValueError('API cache belongs to another season.')
        refresh = payload is None
        if payload is not None:
            observed = datetime.fromisoformat(payload['fetched_at'])
            if observed.tzinfo is None or observed > now:
                raise ValueError('Invalid API history observation time.')
            refresh = ((now - observed).total_seconds() >= 3600 if season == last else
                       observed < datetime(season % 10000, 7, 1, tzinfo=timezone.utc))
        if refresh:
            path = collect(season, root, refresh=True)
            payload = json.loads(path.read_text())
        rows.extend(normalize(payload))
    return rows
