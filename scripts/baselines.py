"""Naive, bookmaker-free baselines for NHL winner prediction.

Uses only information available before puck drop, evaluated season by season
(time-ordered: every feature for a game comes from earlier games only).

    python scripts/baselines.py --data-dir data/processed --seasons 20242025 20252026
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

import pandas as pd


def load_games(data_dir):
    games = pd.read_csv(Path(data_dir) / 'game.csv', usecols=[
        'game_id', 'season', 'type', 'date_time_GMT', 'away_team_id', 'home_team_id', 'outcome'])
    games = games[games['type'] == 'R'].drop_duplicates('game_id')
    # Same target as NHL.py: the winner including overtime / shootout.
    games = games[games['outcome'].str.match(r'^(home|away) win(?:\s|$)', na=False)]
    games['home_won'] = games['outcome'].str.contains('home win')
    return games.sort_values(['date_time_GMT', 'game_id']).reset_index(drop=True)


def baselines(games, season):
    previous = games[games['season'] < season]
    prev_season = previous['season'].max()
    prev_points = defaultdict(lambda: [0, 0])
    for row in previous[previous['season'] == prev_season].itertuples():
        home_won = row.home_won
        prev_points[row.home_team_id][0] += home_won
        prev_points[row.away_team_id][0] += not home_won
        prev_points[row.home_team_id][1] += 1
        prev_points[row.away_team_id][1] += 1

    def prev_rate(team):
        wins, played = prev_points[team]
        return wins / played if played else .5

    current = games[games['season'] == season]
    record = defaultdict(lambda: [0, 0])
    hits = defaultdict(int)
    for row in current.itertuples():
        home_won = row.home_won
        hw, hp = record[row.home_team_id]
        aw, ap = record[row.away_team_id]
        home_rate = hw / hp if hp else prev_rate(row.home_team_id)
        away_rate = aw / ap if ap else prev_rate(row.away_team_id)
        hits['home'] += home_won
        hits['record'] += (home_rate >= away_rate) == home_won
        hits['previous'] += (prev_rate(row.home_team_id) >= prev_rate(row.away_team_id)) == home_won
        record[row.home_team_id] = [hw + home_won, hp + 1]
        record[row.away_team_id] = [aw + (not home_won), ap + 1]
    n = len(current)
    return {'season': int(season), 'games': n,
            'home_team_always_wins': hits['home'] / n,
            'better_season_to_date_record_wins': hits['record'] / n,
            'better_previous_season_record_wins': hits['previous'] / n}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--data-dir', default='data/processed')
    parser.add_argument('--seasons', nargs='+', type=int, default=[20242025, 20252026])
    args = parser.parse_args()
    games = load_games(args.data_dir)
    print(json.dumps([baselines(games, s) for s in args.seasons], indent=2))


if __name__ == '__main__':
    main()
