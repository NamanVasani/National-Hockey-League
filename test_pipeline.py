"""Small regression checks for leakage-sensitive and network-boundary logic."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

import auth
from NHL import build_team_features, calibration_error, resolve_team_id
from app import future_forecast_state, live_home_probability
from update_data import (current_season, fetch_json, normalized_game_timestamp,
                         parse_season, season_range, validate_season)


def test_seasons():
    assert validate_season('20252026') == 20252026
    assert season_range(20242025, 20262027) == [20242025, 20252026, 20262027]
    assert current_season(date(2026, 10, 4)) == 20262027
    for invalid in ('20252027', '2025', 'not-a-season'):
        try:
            validate_season(invalid)
        except ValueError:
            continue
        raise AssertionError(f'accepted invalid season: {invalid}')


def test_nhl_game_date_normalization():
    assert normalized_game_timestamp('2026-10-06') == '2026-10-06 12:00:00+00:00'
    assert normalized_game_timestamp('2026-10-06T00:00:00') == '2026-10-06 12:00:00+00:00'
    assert normalized_game_timestamp('2026-10-06T00:00:00Z') == '2026-10-06 12:00:00+00:00'


def test_pregame_features_do_not_see_current_result():
    games = pd.DataFrame({
        'game_id': [1, 2, 3, 4], 'date_time_GMT': pd.to_datetime(
            ['2025-10-01', '2025-10-03', '2025-10-05', '2025-10-07'], utc=True),
        'season': [20252026] * 4, 'type': ['R'] * 4,
    })
    rows = []
    for game_id, home_goals in enumerate((1, 2, 3, 100), start=1):
        rows.extend([
            {'game_id': game_id, 'team_id': 1, 'HoA': 'home', 'won': True,
             'goals': home_goals},
            {'game_id': game_id, 'team_id': 2, 'HoA': 'away', 'won': False,
             'goals': 0},
        ])
    teams = pd.DataFrame(rows)
    for column in ('shots', 'hits', 'pim', 'powerPlayOpportunities', 'powerPlayGoals',
                   'faceOffWinPercentage', 'giveaways', 'takeaways', 'blocked'):
        teams[column] = teams['goals']

    featured = build_team_features(games, teams)
    team_one = featured[featured['team_id'] == 1].sort_values('date_time_GMT')
    assert team_one.iloc[0]['pregame_elo'] == 1500
    assert team_one.iloc[3]['roll_goals'] == 2  # mean of 1, 2, 3; excludes current value 100
    assert team_one.iloc[3]['season_win_pct'] == 1


def test_calibration_metric():
    assert calibration_error([0, 1], [0.1, 0.9], bins=2) < 0.11


def test_official_result_and_goalie_shots():
    for finish in ('REG', 'OT', 'SO'):
        reports = {'summary': [], 'realtime': [], 'penalties': [], 'powerplay': [], 'goalies': []}
        for team_id, side, abbr, opponent in ((1, 'H', 'AAA', 'BBB'), (2, 'R', 'BBB', 'AAA')):
            key = {'gameId': 2025020001, 'teamId': team_id}
            reports['summary'].append({**key, 'teamFullName': abbr, 'gameDate': '2025-10-01',
                'homeRoad': side, 'opponentTeamAbbrev': opponent, 'wins': int(team_id == 1),
                'winsInRegulation': int(team_id == 1 and finish == 'REG'),
                'winsInShootout': int(team_id == 1 and finish == 'SO'),
                'goalsFor': 3 if team_id == 1 else 2, 'shotsForPerGame': 30, 'faceoffWinPct': .5})
            reports['realtime'].append({**key, 'hits': 10, 'blockedShots': 5, 'giveaways': 2, 'takeaways': 3})
            reports['penalties'].append({**key, 'penaltyMinutes': 4})
            reports['powerplay'].append({**key, 'ppOpportunities': 2, 'powerPlayGoalsFor': 1})
            reports['goalies'].append({'gameId': key['gameId'], 'playerId': team_id + 10,
                'teamAbbrev': abbr, 'gamesStarted': 1, 'saves': 27, 'ppSaves': 3, 'shSaves': 1,
                'evSaves': 23, 'shShotsAgainst': 1, 'evShotsAgainst': 25, 'ppShotsAgainst': 4,
                'savePct': .9, 'ppSavePct': .75, 'evSavePct': .92, 'wins': int(team_id == 1),
                'losses': int(team_id == 2)})
        games, teams, goalies, _ = parse_season(20252026, reports)
        assert games.iloc[0]['outcome'] == 'home win ' + finish
        assert teams['settled_in'].eq(finish).all()
        assert goalies['shots'].eq(30).all()
        assert goalies['savePercentage'].eq(90).all()


def test_network_allowlist():
    for url in ('http://api.nhle.com/stats', 'https://example.com/data'):
        try:
            fetch_json(url)
        except ValueError:
            continue
        raise AssertionError(f'accepted unsafe URL: {url}')


def test_reused_abbreviation_selects_current_team():
    team_info = pd.DataFrame({
        'team_id': [59, 68], 'abbreviation': ['UTA', 'UTA'],
        'teamName': ['Utah Hockey Club', 'Utah Mammoth'],
    })
    team_games = pd.DataFrame({
        'team_id': [59, 68],
        'date_time_GMT': pd.to_datetime(['2025-04-10', '2026-10-03'], utc=True),
    })
    assert resolve_team_id('UTA', team_info, team_games) == 68


def test_live_probability_moves_with_score_and_clock():
    with patch('app.trained_probability', return_value=None):
        tied = live_home_probability(.55, 2, 2, 2, 600, 'LIVE')
        early_lead = live_home_probability(.55, 3, 2, 1, 900, 'LIVE')
        late_lead = live_home_probability(.55, 3, 2, 3, 300, 'LIVE')
    assert .54 < tied < .56
    assert tied < early_lead < late_lead < 1
    assert live_home_probability(.55, 3, 2, 3, 0, 'OFF') == 1
    assert live_home_probability(.55, 2, 3, 3, 0, 'OFF') == 0
    with patch('app.trained_probability', return_value=.73) as live:
        assert live_home_probability(.55, 2, 1, 2, 600, 'LIVE') == .73
        live.assert_called_once_with(2, 1, 2, 600)


def test_future_forecasts_wait_for_daily_learning():
    today, tomorrow = date(2026, 10, 6), date(2026, 10, 7)
    assert future_forecast_state(tomorrow, [], set(), today) == 'ready'
    assert future_forecast_state(tomorrow, [{'game_id': 1, 'state': 'LIVE'}], set(), today) == 'waiting'
    finals = [{'game_id': 1, 'state': 'OFF'}, {'game_id': 2, 'state': 'OFF'}]
    assert future_forecast_state(tomorrow, finals, {1}, today) == 'learning'
    assert future_forecast_state(tomorrow, finals, {1, 2}, today) == 'ready'
    assert future_forecast_state(today, finals, set(), today) == 'ready'


def test_account_and_session_roundtrip():
    original = auth.DB_PATH
    try:
        with TemporaryDirectory() as directory:
            auth.DB_PATH = Path(directory) / 'accounts.sqlite3'
            created = auth.create_user('fan@example.test', 'strong-password-123')
            verified = auth.verify_user('FAN@example.test', 'strong-password-123')
            assert verified == created
            token = auth.issue_session(created['id'])
            assert auth.user_from_session(token) == created
            auth.end_session(token)
            assert auth.user_from_session(token) is None
            prediction = {
                'game_date': '2026-10-08', 'away': 'DET', 'home': 'WPG',
                'away_name': 'Detroit Red Wings', 'home_name': 'Winnipeg Jets',
                'winner': 'WPG', 'winner_name': 'Winnipeg Jets',
                'home_probability': .57,
            }
            frozen = auth.record_prediction(2026020001, prediction, 'FUT')
            prediction['winner'] = 'DET'
            assert auth.record_prediction(2026020001, prediction, 'LIVE') == frozen
            result = auth.finalize_prediction(2026020001, 'WPG')
            assert result['correct'] == 1
            assert auth.prediction_history()[0]['predicted_winner'] == 'WPG'
            prediction['game_date'] = '2026-10-09'
            prediction['winner'] = 'DET'
            prediction['winner_name'] = 'Detroit Red Wings'
            auth.record_prediction(2026020002, prediction, 'FUT')
            auth.finalize_prediction(2026020002, 'WPG')
            auth.record_prediction(2026020003, prediction, 'FUT')
            scoreboard = auth.prediction_scoreboard()
            assert scoreboard['total'] == {
                'success_points': 1, 'failure_points': 1, 'scored': 2,
                'pending': 1, 'accuracy': .5,
            }
            # 57% picks are below the 60% confident threshold.
            assert scoreboard['confident'] == {'threshold': .6, 'success_points': 0,
                'failure_points': 0, 'scored': 0, 'accuracy': None, 'settled': 2, 'coverage': 0.0}
            through_october_8 = auth.prediction_scoreboard(through_date='2026-10-08')
            assert [day['date'] for day in through_october_8['days']] == ['2026-10-08']
            refreshed = {**prediction, 'winner': 'WPG', 'winner_name': 'Winnipeg Jets'}
            auth.refresh_pending_prediction(2026020003, refreshed)
            assert auth.prediction_snapshot(2026020003)['predicted_winner'] == 'WPG'
            prediction['game_date'] = '2026-10-10'
            auth.record_prediction(2026020004, prediction, 'FUT')
            auth.finalize_prediction(2026020004, 'DET')
            with auth._db() as connection:
                connection.execute("UPDATE prediction_snapshots SET excluded_from_performance = 1 WHERE game_date IN (?, ?)",
                                   ('2026-10-09', '2026-10-10'))
            excluded = auth.prediction_scoreboard()
            assert [day['date'] for day in excluded['days']] == ['2026-10-08']
            assert excluded['total'] == {
                'success_points': 1, 'failure_points': 0, 'scored': 1,
                'pending': 0, 'accuracy': 1.0,
            }
            assert len(auth.prediction_history()) == 4
            assert auth.record_prediction(2026020002, prediction, 'OFF')['excluded_from_performance'] == 1
            assert auth.prediction_scoreboard() == excluded
            # Newly imported or reopened older games never enter current-model performance.
            for game_id, old_day in enumerate(('2026-10-04', '2026-10-05', '2026-10-06', '2026-10-07'), start=10):
                old_prediction = {**prediction, 'game_date': old_day}
                auth.record_prediction(game_id, old_prediction, 'FUT')
                auth.finalize_prediction(game_id, 'DET')
            assert auth.prediction_scoreboard() == excluded
            assert auth.prediction_scoreboard(through_date='2026-10-07')['days'] == []
            try:
                auth._verified_apple_profile('not-a-token', 'client', 'nonce')
            except auth.AuthError:
                pass
            else:
                raise AssertionError('accepted an invalid Apple identity token')
    finally:
        auth.DB_PATH = original


if __name__ == '__main__':
    test_seasons()
    test_pregame_features_do_not_see_current_result()
    test_calibration_metric()
    test_official_result_and_goalie_shots()
    test_network_allowlist()
    test_reused_abbreviation_selects_current_team()
    test_live_probability_moves_with_score_and_clock()
    test_future_forecasts_wait_for_daily_learning()
    test_account_and_session_roundtrip()
    print('pipeline checks: OK')
