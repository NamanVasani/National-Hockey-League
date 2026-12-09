"""Offline tests for the NHL game centre (goalie matchup, special teams, shots, injuries)."""
import unittest

from nhl_game_centre import GameCentre, Standings, build_game_centre, build_standings, team_injuries

LANDING_FUT = {
    'id': 2026020499, 'gameState': 'FUT', 'venue': {'default': 'KeyBank Center'},
    'awayTeam': {'abbrev': 'EDM', 'placeName': {'default': 'Edmonton'}, 'commonName': {'default': 'Oilers'}},
    'homeTeam': {'abbrev': 'MTL', 'placeName': {'default': 'Montréal'}, 'commonName': {'default': 'Canadiens'}},
    'matchup': {'goalieComparison': {
        'awayTeam': {'teamTotals': {'record': '22-7-4', 'gaa': 2.78, 'savePctg': .898},
                     'leaders': [{'name': {'default': 'D. Levi'}, 'record': '15-4-0', 'gamesPlayed': 19, 'gaa': 2.62, 'savePctg': .902, 'shutouts': 1}]},
        'homeTeam': {'teamTotals': {'record': '13-12-5'}, 'leaders': []}}}}
RAIL_FUT = {'seasonSeriesWins': {'awayTeamWins': 1, 'homeTeamWins': 0},
            'teamSeasonStats': {'awayTeam': {'ppPctg': .29, 'ppPctgRank': 2, 'pkPctg': .78},
                                'homeTeam': {'ppPctg': .16, 'ppPctgRank': 29, 'pkPctg': .73}}}
RAIL_OFF = {'teamGameStats': [{'category': 'sog', 'awayValue': 28, 'homeValue': 40},
                              {'category': 'powerPlay', 'awayValue': '2/7', 'homeValue': '2/5'},
                              {'category': 'hits', 'awayValue': None, 'homeValue': 3}],
            'shotsByPeriod': [{'periodDescriptor': {'number': 1, 'periodType': 'REG'}, 'away': 15, 'home': 13},
                              {'periodDescriptor': {'number': 4, 'periodType': 'OT'}, 'away': 1, 'home': 0}]}
BOX_OFF = {'playerByGameStats': {
    'awayTeam': {'goalies': [{'name': {'default': 'A. Hill'}, 'saves': 37, 'shotsAgainst': 40, 'savePctg': .925, 'starter': True, 'decision': 'W'},
                             {'name': {'default': 'Backup'}, 'saves': 0, 'shotsAgainst': 0, 'starter': False}]},
    'homeTeam': {'goalies': [{'name': {'default': 'J. Fowler'}, 'saves': 23, 'shotsAgainst': 27, 'starter': True}]}}}
INJURIES = {'injuries': [{'displayName': 'Montreal Canadiens', 'injuries': [
    {'status': 'Out', 'shortComment': 'knee', 'athlete': {'displayName': 'P. Player', 'position': {'abbreviation': 'D'}}}]},
    {'displayName': 'Edmonton Oilers', 'injuries': []}]}


class BuildTests(unittest.TestCase):
    def test_upcoming_game_has_goalies_special_teams_and_no_game_stats(self):
        result = build_game_centre(LANDING_FUT, RAIL_FUT, {}, INJURIES)
        self.assertEqual(result['goalie_matchup']['away']['goalies'][0]['name'], 'D. Levi')
        self.assertEqual(result['goalie_matchup']['home']['goalies'], [])
        self.assertEqual(result['special_teams'][0], {'key': 'ppPctg', 'label': 'Power play %', 'percent': True, 'away': .29, 'home': .16, 'away_rank': 2, 'home_rank': 29})
        self.assertIsNone(result['game_stats'])
        self.assertEqual(result['season_series'], {'away_wins': 1, 'home_wins': 0})
        self.assertEqual(result['home']['name'], 'Montréal Canadiens')

    def test_injuries_match_accented_names_and_empty_lists(self):
        result = build_game_centre(LANDING_FUT, RAIL_FUT, {}, INJURIES)
        self.assertEqual(result['injuries']['home'], [{'name': 'P. Player', 'position': 'D', 'status': 'Out', 'detail': 'knee'}])
        self.assertEqual(result['injuries']['away'], [])
        self.assertIsNone(team_injuries(None, 'X'))

    def test_final_game_stats_skip_bad_values_and_unused_backup(self):
        landing = {**LANDING_FUT, 'gameState': 'OFF', 'matchup': None}
        result = build_game_centre(landing, RAIL_OFF, BOX_OFF, None)
        self.assertEqual([row['key'] for row in result['game_stats']], ['sog', 'powerPlay'])
        self.assertEqual([row['period'] for row in result['shots_by_period']], ['P1', 'OT'])
        self.assertEqual([g['name'] for g in result['goalies_in_game']['away']], ['A. Hill'])
        self.assertIsNone(result['goalie_matchup'])
        self.assertIsNone(result['injuries'])

    def test_empty_payloads_do_not_crash(self):
        result = build_game_centre({}, {}, {}, None)
        self.assertEqual(result['state'], 'FUT')
        self.assertIsNone(result['special_teams'])


class CacheTests(unittest.TestCase):
    def test_rejects_bad_ids_and_caches(self):
        calls = []
        def fetch(url, timeout):
            calls.append(url)
            return LANDING_FUT if url.endswith('/landing') else RAIL_FUT
        now = [0.0]
        centre = GameCentre(fetch=fetch, espn=lambda url: INJURIES, clock=lambda: now[0])
        for bad in ('abc', '1', '2026020499/../x', '9999020499'):
            with self.assertRaises(ValueError):
                centre.get(bad)
        centre.get('2026020499'); centre.get('2026020499')
        self.assertEqual(len(calls), 2)  # landing + right-rail once; no boxscore before puck drop
        now[0] = 10_000
        centre.get('2026020499')
        self.assertEqual(len(calls), 4)

    def test_espn_failure_is_soft(self):
        def broken(url):
            raise RuntimeError('down')
        centre = GameCentre(fetch=lambda url, timeout: LANDING_FUT if url.endswith('/landing') else RAIL_FUT, espn=broken)
        self.assertIsNone(centre.get('2026020499')['injuries'])


STANDINGS = {'standings': [
    {'teamAbbrev': {'default': 'BOS'}, 'teamName': {'default': 'Boston Bruins'}, 'conferenceName': 'Eastern', 'divisionName': 'Atlantic',
     'divisionSequence': 2, 'gamesPlayed': 30, 'wins': 15, 'losses': 10, 'otLosses': 5, 'points': 35, 'pointPctg': .583,
     'goalFor': 90, 'goalAgainst': 88, 'goalDifferential': 2, 'l10GamesPlayed': 10, 'l10Wins': 5, 'l10Losses': 4, 'l10OtLosses': 1,
     'streakCode': 'L', 'streakCount': 1},
    {'teamAbbrev': {'default': 'OTT'}, 'teamName': {'default': 'Ottawa Senators'}, 'conferenceName': 'Eastern', 'divisionName': 'Atlantic',
     'divisionSequence': 1, 'points': 45, 'l10GamesPlayed': 0},
    {'teamAbbrev': {'default': 'COL'}, 'conferenceName': 'Western', 'divisionName': 'Central', 'divisionSequence': 1, 'points': 50},
    {'teamAbbrev': {'default': 'BAD'}, 'points': None}]}


class StandingsTests(unittest.TestCase):
    def test_grouped_by_division_in_official_order(self):
        result = build_standings(STANDINGS)
        self.assertEqual(result['team_count'], 3)
        self.assertEqual([d['name'] for d in result['divisions']], ['Atlantic', 'Central'])
        atlantic = result['divisions'][0]['teams']
        self.assertEqual([t['abbrev'] for t in atlantic], ['OTT', 'BOS'])
        bos = atlantic[1]
        self.assertEqual((bos['points'], bos['last10'], bos['streak'], bos['goal_diff']), (35, '5-4-1', 'L1', 2))
        self.assertIsNone(atlantic[0]['last10'])
        self.assertEqual(result['divisions'][1]['teams'][0]['name'], 'COL')

    def test_empty_and_cache(self):
        self.assertEqual(build_standings(None)['divisions'], [])
        calls = []
        standings = Standings(fetch=lambda url, timeout: calls.append(url) or STANDINGS, clock=lambda: 0)
        standings.get('2026-12-09'); standings.get('2026-12-09')
        self.assertEqual(calls, ['https://api-web.nhle.com/v1/standings/2026-12-09'])
        with self.assertRaises(ValueError):
            standings.get('../now')


if __name__ == '__main__':
    unittest.main()
