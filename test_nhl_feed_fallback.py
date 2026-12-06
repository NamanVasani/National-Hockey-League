"""Offline tests for the NHL season-registry fallback, retries and friendly feed errors."""
import io
from unittest.mock import patch
from urllib.error import HTTPError

import app
import update_data


def _club_game(game_id, state, home, away, home_score=None, away_score=None, game_type=2):
    home_team = {'id': home, 'abbrev': 'H'}
    away_team = {'id': away, 'abbrev': 'A'}
    if home_score is not None:
        home_team['score'], away_team['score'] = home_score, away_score
    return {'id': game_id, 'season': 20262027, 'gameType': game_type, 'gameDate': '2026-10-10',
            'gameState': state, 'homeTeam': home_team, 'awayTeam': away_team,
            'periodDescriptor': {'number': 3}}


def _rejected(*_args, **_kwargs):
    error = RuntimeError('Could not download registry: HTTP Error 400: Bad Request')
    error.__cause__ = HTTPError('u', 400, 'Bad Request', {}, io.BytesIO(b''))
    raise error


def test_registry_falls_back_to_club_schedules_on_http_400():
    schedules = {
        'TOR': [_club_game(2026020002, 'OFF', 10, 8, 2, 3), _club_game(2026020482, 'FUT', 10, 2)],
        'MTL': [_club_game(2026020002, 'OFF', 10, 8, 2, 3)],
    }
    with patch.object(update_data, '_fetch_season_games_stats', side_effect=_rejected), \
            patch.object(update_data, 'season_team_abbreviations', return_value=['MTL', 'TOR']), \
            patch.object(update_data, 'fetch_team_schedule', side_effect=lambda team, season, timeout=30: schedules[team]):
        rows = update_data.fetch_season_games(20262027)
    assert [row['id'] for row in rows] == [2026020002, 2026020482]
    final = rows[0]
    assert final['gameStateId'] == 7 and final['homeScore'] == 2 and final['visitingScore'] == 3
    assert final['homeTeamId'] == 10 and final['visitingTeamId'] == 8
    assert rows[1]['gameStateId'] == 1 and rows[1]['homeScore'] == 0


def test_fallback_fails_closed_when_a_club_is_missing():
    def schedule(team, season, timeout=30):
        if team == 'MTL':
            raise RuntimeError('timeout')
        return [_club_game(2026020002, 'OFF', 10, 8, 2, 3)]
    with patch.object(update_data, '_fetch_season_games_stats', side_effect=_rejected), \
            patch.object(update_data, 'season_team_abbreviations', return_value=['MTL', 'TOR']), \
            patch.object(update_data, 'fetch_team_schedule', side_effect=schedule):
        try:
            update_data.fetch_season_games(20262027)
        except RuntimeError as error:
            assert 'temporarily incomplete' in str(error)
        else:
            raise AssertionError('A partial registry must not be returned')


def test_other_registry_errors_are_not_masked():
    with patch.object(update_data, '_fetch_season_games_stats', side_effect=RuntimeError('incomplete')), \
            patch.object(update_data, 'fetch_season_games_from_club_schedules') as fallback:
        try:
            update_data.fetch_season_games(20262027)
        except RuntimeError as error:
            assert str(error) == 'incomplete'
        fallback.assert_not_called()


def test_transient_5xx_is_retried_then_succeeds():
    class Response:
        status = 200
        headers = type('H', (), {'get_content_type': staticmethod(lambda: 'application/json')})()
        def read(self, _limit):
            return b'{"ok": true}'
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
    outcomes = [HTTPError('u', 503, 'busy', {}, io.BytesIO(b'')), Response()]
    with patch.object(update_data, 'build_opener') as factory, patch.object(update_data.time, 'sleep') as sleep:
        factory.return_value.open.side_effect = outcomes
        assert update_data.fetch_json('https://api-web.nhle.com/v1/score/2026-12-07') == {'ok': True}
    sleep.assert_called_once()


def test_http_400_is_not_retried():
    with patch.object(update_data, 'build_opener') as factory, patch.object(update_data.time, 'sleep') as sleep:
        factory.return_value.open.side_effect = HTTPError('u', 400, 'bad', {}, io.BytesIO(b''))
        try:
            update_data.fetch_json('https://api-web.nhle.com/v1/score/2026-12-07')
        except RuntimeError as error:
            assert isinstance(error.__cause__, HTTPError)
        else:
            raise AssertionError('HTTP 400 must raise')
    sleep.assert_not_called()


def test_web_state_mapping_matches_statistics_api():
    assert update_data.WEB_GAME_STATE_IDS == {'FUT': 1, 'PRE': 2, 'LIVE': 3, 'CRIT': 4, 'FINAL': 6, 'OFF': 7}
    assert update_data.web_game_to_registry_row({'id': 1, 'gameState': '???'}, 20262027) is None


def test_team_list_fallback_uses_latest_season_clubs_only(tmp=None):
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / 'game.csv').write_text('season,home_team_id,away_team_id\n20102011,11,1\n20262027,1,59\n')
        (folder / 'team_info.csv').write_text('team_id,abbreviation\n1,NJD\n11,ATL\n59,UTA\n')
        assert update_data.recent_processed_team_abbreviations(folder) == ['NJD', 'UTA']
        assert update_data.recent_processed_team_abbreviations(folder / 'missing') == []
    with patch.object(update_data, 'fetch_standings', side_effect=RuntimeError('down')), \
            patch.object(update_data, 'recent_processed_team_abbreviations', return_value=[]):
        try:
            update_data.season_team_abbreviations(20262027)
        except RuntimeError as error:
            assert 'Retry shortly' in str(error)
        else:
            raise AssertionError('expected a fail-closed error')


def test_friendly_feed_error_hides_provider_details():
    raw = RuntimeError('Could not download https://api.nhle.com/x: HTTP Error 400: Bad Request')
    assert app.friendly_feed_error(raw) == app.FEED_UNAVAILABLE_MESSAGE
    assert app.friendly_feed_error(ValueError('Exactly one team parameter is required.')) == \
        'Exactly one team parameter is required.'


def test_only_update_data_queries_the_rejected_season_game_filter():
    # api.nhle.com /stats/rest/en/game rejects cayenneExp=season=... with HTTP 400. Every season match
    # list must go through update_data.fetch_season_games (which falls back to club schedules).
    import re
    from pathlib import Path
    pattern = re.compile(r"/game\?|'/game'|cayenneExp'?\s*[:=]\s*f?['\"]season=")
    offenders = [path.name for path in Path(__file__).resolve().parent.glob('*.py')
                 if not path.name.startswith('test_') and path.name != 'update_data.py'
                 and pattern.search(path.read_text(encoding='utf-8'))]
    assert offenders == [], offenders


if __name__ == '__main__':
    for name, check in list(globals().items()):
        if name.startswith('test_') and callable(check):
            check()
    print('NHL feed fallback checks passed.')
