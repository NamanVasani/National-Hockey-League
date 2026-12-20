"""Since Dec 2026 the NHL statistics API rejects per-game queries with HTTP 400; reports must be rebuilt
from the official game-centre feeds (api-web.nhle.com) with the same fields and values."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import nhl_starter_model
import nhl_web_stats
import update_data

GAME = 2026020550
REAL_FETCH_ONCE = update_data._fetch_json_once


def goalie(player, name, toi, starter, decision, ev, pp, sh, saves, shots, against):
    return {'playerId': player, 'name': {'default': name}, 'position': 'G', 'toi': toi, 'starter': starter,
            'decision': decision, 'evenStrengthShotsAgainst': ev, 'powerPlayShotsAgainst': pp,
            'shorthandedShotsAgainst': sh, 'saves': saves, 'shotsAgainst': shots, 'goalsAgainst': against, 'pim': 0}


def skater(player, giveaways, pim):
    return {'playerId': player, 'giveaways': giveaways, 'pim': pim}


# Real values of VGK 3-4 SJS (shootout), 16 Dec 2026, as cached from the statistics API before it broke.
BOXSCORE = {
    'id': GAME, 'season': 20262027, 'gameType': 2, 'gameDate': '2026-12-16', 'gameState': 'OFF',
    'gameOutcome': {'lastPeriodType': 'SO'},
    'homeTeam': {'id': 54, 'abbrev': 'VGK', 'score': 3, 'sog': 33,
                 'placeName': {'default': 'Vegas'}, 'commonName': {'default': 'Golden Knights'}},
    'awayTeam': {'id': 28, 'abbrev': 'SJS', 'score': 4, 'sog': 18,
                 'placeName': {'default': 'San Jose'}, 'commonName': {'default': 'Sharks'}},
    'playerByGameStats': {
        'homeTeam': {'forwards': [skater(1, 19, 4)], 'defense': [],
                     'goalies': [goalie(8478499, 'A. Hill', '64:46', True, 'O', '15/17', '0/1', '0/0', 15, 18, 3),
                                 goalie(8479394, 'C. Hart', '00:00', False, None, '0/0', '0/0', '0/0', 0, 0, 0)]},
        'awayTeam': {'forwards': [skater(2, 10, 6)], 'defense': [],
                     'goalies': [goalie(8482137, 'Y. Askarov', '65:00', True, 'W', '24/25', '6/8', '0/0', 30, 33, 3)]}},
}
RIGHT_RAIL = {'teamGameStats': [
    {'category': 'sog', 'homeValue': 33, 'awayValue': 18},
    {'category': 'faceoffWins', 'homeValue': '23/41', 'awayValue': '18/41'},
    {'category': 'powerPlay', 'homeValue': '2/3', 'awayValue': '1/2'},
    {'category': 'pim', 'homeValue': 4, 'awayValue': 6},
    {'category': 'hits', 'homeValue': 8, 'awayValue': 20},
    {'category': 'blockedShots', 'homeValue': 13, 'awayValue': 9},
    {'category': 'giveaways', 'homeValue': 22, 'awayValue': 12},
    {'category': 'takeaways', 'homeValue': 2, 'awayValue': 5},
]}
NAMES = {8478499: ('Adin', 'Hill'), 8482137: ('Yaroslav', 'Askarov')}
REGISTRY = [{'id': GAME, 'season': 20262027, 'gameType': 2, 'gameDate': '2026-12-16', 'gameStateId': 7,
             'homeTeamId': 54, 'visitingTeamId': 28, 'homeScore': 3, 'visitingScore': 4, 'period': 5},
            {'id': GAME + 1, 'season': 20262027, 'gameType': 2, 'gameDate': '2027-01-02', 'gameStateId': 1,
             'homeTeamId': 1, 'visitingTeamId': 2, 'homeScore': 0, 'visitingScore': 0, 'period': 1}]


def rejected(url):
    """What urllib raises for the statistics API today."""
    body = io.BytesIO(b'{"message":"Unsupported request (SEASON)"}')
    error = HTTPError(url, 400, 'Bad Request', {}, body)
    try:
        raise RuntimeError(f'Could not download {url}: {error}') from error
    except RuntimeError as wrapped:
        return wrapped


def fake_fetch(url, timeout=30):
    if '/stats/rest/' in url:
        raise rejected(url)
    if url.endswith(f'/gamecenter/{GAME}/boxscore'):
        return json.loads(json.dumps(BOXSCORE))
    if url.endswith(f'/gamecenter/{GAME}/right-rail'):
        return json.loads(json.dumps(RIGHT_RAIL))
    if '/player/' in url:
        first, last = NAMES[int(url.split('/player/')[1].split('/')[0])]
        return {'firstName': {'default': first}, 'lastName': {'default': last}}
    raise AssertionError(f'unexpected URL {url}')


class WebStatsFallback(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        nhl_web_stats.clear_memo()
        self.patches = [patch.object(update_data, '_fetch_json_once', fake_fetch),
                        patch.object(nhl_web_stats, 'fetch_season_games', lambda season, timeout=30: REGISTRY),
                        patch.object(nhl_web_stats, 'CACHE_DIR', Path(self.temp.name))]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()
        nhl_web_stats.clear_memo()
        self.temp.cleanup()

    def test_real_http_400_is_recognised_as_rejected_query(self):
        url = update_data.API_BASE + '/team/summary?cayenneExp=seasonId%3D20262027'
        body = io.BytesIO(b'{"message":"Unsupported request (SEASON)"}')

        class Opener:
            def open(self, request, timeout):
                raise HTTPError(url, 400, 'Bad Request', {}, body)
        with patch.object(update_data, '_fetch_json_once', REAL_FETCH_ONCE), \
                patch.object(update_data, 'build_opener', lambda *a: Opener()):
            with self.assertRaises(RuntimeError) as caught:
                update_data.fetch_json(url)
        self.assertIn('HTTP Error 400', str(caught.exception))
        self.assertTrue(update_data._is_rejected_filter(caught.exception))

    def test_team_reports_match_the_old_statistics_api_rows(self):
        summary = update_data.fetch_report('team/summary', 20262027)
        home = next(row for row in summary if row['teamId'] == 54)
        away = next(row for row in summary if row['teamId'] == 28)
        # Old statistics-API row for VGK in this game (cached 17 Dec 2026).
        self.assertEqual({k: home[k] for k in ('goalsFor', 'wins', 'otLosses', 'winsInRegulation', 'winsInShootout',
                                               'shotsForPerGame', 'faceoffWinPct', 'homeRoad', 'opponentTeamAbbrev',
                                               'teamFullName', 'gameDate')},
                         {'goalsFor': 3, 'wins': 0, 'otLosses': 1, 'winsInRegulation': 0, 'winsInShootout': 0,
                          'shotsForPerGame': 33.0, 'faceoffWinPct': 0.560975, 'homeRoad': 'H',
                          'opponentTeamAbbrev': 'SJS', 'teamFullName': 'Vegas Golden Knights', 'gameDate': '2026-12-16'})
        self.assertEqual((away['goalsFor'], away['winsInShootout']), (3, 1))  # shootout decider excluded
        realtime = update_data.fetch_report('team/realtime', 20262027)
        vgk = next(row for row in realtime if row['teamId'] == 54)
        self.assertEqual((vgk['hits'], vgk['blockedShots'], vgk['giveaways'], vgk['takeaways']), (8, 13, 19, 2))
        powerplay = next(row for row in update_data.fetch_report('team/powerplay', 20262027) if row['teamId'] == 54)
        self.assertEqual((powerplay['ppOpportunities'], powerplay['powerPlayGoalsFor']), (3, 2))

    def test_goalie_report_matches_saves_by_strength(self):
        rows = update_data.fetch_report('goalie/savesByStrength', 20262027)
        self.assertEqual([row['playerId'] for row in rows], [8478499, 8482137])  # unused backup left out
        askarov = rows[1]
        self.assertEqual({k: askarov[k] for k in ('evSaves', 'evShotsAgainst', 'ppSaves', 'ppShotsAgainst', 'shSaves',
                                                  'savePct', 'evSavePct', 'ppSavePct', 'shSavePct', 'gamesStarted',
                                                  'wins', 'losses', 'teamAbbrev')},
                         {'evSaves': 24, 'evShotsAgainst': 25, 'ppSaves': 6, 'ppShotsAgainst': 8, 'shSaves': 0,
                          'savePct': 0.909090, 'evSavePct': 0.96, 'ppSavePct': 0.75, 'shSavePct': None,
                          'gamesStarted': 1, 'wins': 1, 'losses': 0, 'teamAbbrev': 'SJS'})

    def test_parse_season_accepts_rebuilt_reports(self):
        reports = {name: update_data.fetch_report(path, 20262027) for name, path in update_data.REPORTS.items()}
        game, team, goalies, info = update_data.parse_season(20262027, reports)
        self.assertEqual(game.iloc[0]['outcome'], 'away win SO')
        self.assertEqual(sorted(team['pim']), [4, 6])
        self.assertEqual(sorted(info['abbreviation']), ['SJS', 'VGK'])
        self.assertEqual(len(goalies), 2)

    def test_final_games_are_cached_so_only_new_games_are_downloaded(self):
        update_data.fetch_report('team/summary', 20262027)
        self.assertTrue((Path(self.temp.name) / '20262027' / f'{GAME}.json').is_file())
        nhl_web_stats.clear_memo()
        def stats_api_only(url, timeout=30):
            if '/stats/rest/' in url:
                raise rejected(url)
            raise AssertionError('cached final games must not be downloaded again')
        with patch.object(update_data, '_fetch_json_once', stats_api_only):
            self.assertEqual(len(update_data.fetch_report('team/summary', 20262027)), 2)

    def test_starter_refresh_uses_rebuilt_goalie_summary(self):
        with tempfile.TemporaryDirectory() as root:
            result = nhl_starter_model.collect([20262027], root)
            self.assertEqual(result['failed'], [])
            cached = json.loads((Path(root) / 'seasons' / '20262027.json').read_text())
        self.assertIn('api-web.nhle.com', cached['payload']['rebuilt_from'])
        askarov = next(row for row in cached['payload']['data'] if row['playerId'] == 8482137)
        self.assertEqual((askarov['goalieFullName'], askarov['timeOnIce'], askarov['savePct']),
                         ('Yaroslav Askarov', 3900, 0.90909))

    def test_other_errors_are_not_masked(self):
        def broken(url, timeout=30):
            raise RuntimeError(f'Could not download {url}: timed out')
        with patch.object(update_data, '_fetch_json_once', broken):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                update_data.fetch_report('team/summary', 20262027)

    def test_unpublished_game_statistics_fail_clearly(self):
        def partial(url, timeout=30):
            if url.endswith('/right-rail'):
                return {'teamGameStats': []}
            return fake_fetch(url, timeout)
        with patch.object(update_data, '_fetch_json_once', partial):
            with self.assertRaisesRegex(RuntimeError, 'not published yet'):
                update_data.fetch_report('team/summary', 20262027)


if __name__ == '__main__':
    unittest.main()
