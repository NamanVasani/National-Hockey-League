"""Offline checks for the December 2026 study: no feature may see its own game or any later game."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent / 'research'))
import win_feature_families as wf  # noqa: E402
import model_study_2026_12 as study  # noqa: E402


def synthetic(n_games=60, seed=1):
    rng = np.random.default_rng(seed)
    games, teams, goalies = [], [], []
    for i in range(n_games):
        gid = 1000 + i
        home, away = rng.choice([1, 2, 3, 4], 2, replace=False)
        hg, ag = rng.integers(0, 6, 2)
        if hg == ag:
            hg += 1
        when = pd.Timestamp('2020-10-01', tz='UTC') + pd.Timedelta(days=i // 2, hours=i % 2)
        season = 20202021 if i < 40 else 20212022
        games.append({'game_id': gid, 'season': season, 'date_time_GMT': when, 'venue_time_zone_offset': -5 + home % 3,
                      'home_team_id': home, 'away_team_id': away})
        for team, side, g, ga in ((home, 'home', hg, ag), (away, 'away', ag, hg)):
            teams.append({'game_id': gid, 'team_id': team, 'HoA': side, 'won': g > ga,
                          'settled_in': 'OT' if i % 5 == 0 else 'REG', 'goals': g, 'shots': rng.integers(20, 40),
                          'powerPlayGoals': rng.integers(0, 2), 'powerPlayOpportunities': rng.integers(1, 5)})
            shots = int(rng.integers(20, 40))
            goalies.append({'game_id': gid, 'team_id': team, 'player_id': team * 10 + (i % 3 == 0),
                            'timeOnIce': 3600, 'shots': shots, 'saves': shots - ga})
    return pd.DataFrame(games), pd.DataFrame(teams), pd.DataFrame(goalies)


def all_features(game, teams, goalies):
    ts, fam = wf.team_families(wf.team_game_table(game, teams))
    cols = [c for v in fam.values() for c in v]
    team = ts.set_index(['game_id', 'team_id'])[cols].sort_index()
    data = game[['game_id', 'date_time_GMT', 'home_team_id', 'away_team_id']].copy()
    gf, deploy, oracle = wf.goalie_features(data, wf.goalie_frames(game, goalies))
    per_game = gf.set_index('game_id')[deploy + oracle].join(wf.margin_elo(ts)).join(wf.head_to_head(ts))
    return team, per_game


def test_changing_a_result_never_changes_that_game_or_earlier_features():
    game, teams, goalies = synthetic()
    team_a, game_a = all_features(game, teams, goalies)
    target = 1030
    teams2, goalies2 = teams.copy(), goalies.copy()
    rows = teams2.game_id == target
    teams2.loc[rows, ['goals', 'shots', 'powerPlayGoals']] = [[9, 60, 4], [0, 5, 0]]
    teams2.loc[rows, 'won'] = [True, False]
    goalies2.loc[goalies2.game_id == target, 'saves'] = 0
    team_b, game_b = all_features(game, teams2, goalies2)
    earlier = game.loc[game.game_id <= target, 'game_id']
    pd.testing.assert_frame_equal(team_a.loc[team_a.index.get_level_values(0).isin(earlier)],
                                  team_b.loc[team_b.index.get_level_values(0).isin(earlier)])
    pd.testing.assert_frame_equal(game_a.loc[earlier], game_b.loc[earlier])
    later = game.loc[game.game_id > target, 'game_id']
    assert not game_a.loc[later].equals(game_b.loc[later]), 'the change should reach later games'


def test_games_in_prior_days_excludes_current_game():
    dates = pd.Series(pd.to_datetime(['2021-01-01', '2021-01-02', '2021-01-03', '2021-01-10'], utc=True))
    assert list(wf._games_in_prior_days(dates)) == [0, 1, 2, 0]


def test_confidence_tiers_and_paired_bootstrap():
    y = np.array([1, 0] * 100)
    p = np.where(y == 1, .8, .2)
    tiers = study.confidence_tiers(y, p)
    assert tiers['top_k'][0]['accuracy'] == 1.0 and tiers['buckets'][-1]['games'] == 200
    diff = study.bootstrap(y, p, np.full(len(y), .6))
    assert diff['accuracy'] == 0.5 and diff['log_loss'] < 0


def test_sports_v4_matches_study_features_and_ignores_same_day_results():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from copy import deepcopy
    import sports
    import sports_model_study_2026_12 as sstudy
    from test_sports import match
    games = [match(i) for i in range(60)]
    rows = np.asarray(sports.feature_rows(games, 'football', 'sport_context_v4')[0])
    np.testing.assert_allclose(rows[:, 10:], np.asarray(sstudy.extra_rows(games, 'football')))
    changed = deepcopy(games)
    changed[30].update(home_score=99, winner='home')
    other = np.asarray(sports.feature_rows(changed, 'football', 'sport_context_v4')[0])
    np.testing.assert_allclose(rows[:31], other[:31])


if __name__ == '__main__':
    test_sports_v4_matches_study_features_and_ignores_same_day_results()
    test_changing_a_result_never_changes_that_game_or_earlier_features()
    test_games_in_prior_days_excludes_current_game()
    test_confidence_tiers_and_paired_bootstrap()
    print('Model study 2026-12 checks passed.')
