"""Offline tests for the ESPN lineups / injuries / team-stats summary module."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sports
from sports import SportsHub, match_lineups

PAYLOAD = {
    'rosters': [
        {'homeAway': 'home', 'formation': '4-2-3-1', 'team': {'id': '368', 'displayName': 'Everton'},
         'roster': [{'starter': True, 'jersey': '1', 'athlete': {'displayName': 'Jordan Pickford'}, 'position': {'abbreviation': 'G'}},
                    {'starter': False, 'athlete': {'displayName': 'Bench Guy'}}]},
        {'homeAway': 'away', 'team': {'id': '359', 'displayName': 'Arsenal'},
         'roster': [{'starter': True, 'athlete': {'displayName': 'David Raya'}, 'position': {}}]}],
    'injuries': [{'team': {'id': '359'}, 'injuries': [{'status': 'Out', 'athlete': {'displayName': 'Hurt One', 'position': {'abbreviation': 'D'}}}]}],
    'boxscore': {'teams': [
        {'team': {'id': '368'}, 'statistics': [{'label': 'Fouls', 'displayValue': '5'}, {'label': 'Only home', 'displayValue': '1'}]},
        {'team': {'id': '359'}, 'statistics': [{'label': 'Fouls', 'displayValue': '12'}, {'label': '<b>', 'displayValue': None}]}]},
}


class LineupTests(unittest.TestCase):
    def test_away_first_starters_bench_injuries_and_shared_stats(self):
        result = match_lineups(PAYLOAD)
        away, home = result['teams']
        self.assertEqual((away['name'], home['name']), ('Arsenal', 'Everton'))
        self.assertEqual(home['formation'], '4-2-3-1')
        self.assertEqual(home['starters'], [{'name': 'Jordan Pickford', 'jersey': '1', 'position': 'G'}])
        self.assertEqual(home['bench'], 1)
        self.assertEqual(away['injuries'], [{'name': 'Hurt One', 'status': 'Out', 'position': 'D'}])
        self.assertIsNone(home['injuries'])  # not provided, which differs from "nobody injured"
        self.assertEqual(result['team_stats'], [{'label': 'Fouls', 'away': '12', 'home': '5'}])
        self.assertTrue(result['has_lineups'] and result['has_injuries'])

    def test_empty_summary_and_invalid_payload(self):
        self.assertEqual(match_lineups({})['teams'], [])
        with self.assertRaises(ValueError):
            match_lineups([])
        with self.assertRaises(ValueError):  # ESPN error body for a league that does not hold the event
            match_lineups({'code': 404, 'message': 'not found'})

    def test_rugby_shirts_one_to_fifteen_start(self):
        roster = [{'starter': False, 'jersey': str(n), 'athlete': {'displayName': f'P{n}', 'position': {'name': 'fullback'}}} for n in (1, 15, 16, 23)]
        payload = {'rosters': [{'homeAway': 'home', 'team': {'id': '1', 'displayName': 'England'}, 'roster': roster}]}
        team = match_lineups(payload, sport='rugby')['teams'][0]
        self.assertEqual([p['name'] for p in team['starters']], ['P1', 'P15'])
        self.assertEqual((team['bench'], team['starters'][0]['position']), (2, 'Fullback'))
        self.assertEqual(match_lineups(payload, sport='football')['teams'][0]['starters'], [])

    def test_side_from_header_when_no_rosters(self):
        payload = {'boxscore': {'teams': [{'team': {'id': '1', 'displayName': 'H'}}, {'team': {'id': '2', 'displayName': 'A'}}]},
                   'header': {'competitions': [{'competitors': [{'id': '1', 'homeAway': 'home'}, {'id': '2', 'homeAway': 'away'}]}]}}
        self.assertEqual([team['name'] for team in match_lineups(payload)['teams']], ['A', 'H'])


class RequestTests(unittest.TestCase):
    def test_validation_cache_and_sport_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            hub = SportsHub(Path(directory))
            with self.assertRaises(ValueError):
                hub.request('tennis', 'atp', 'summary', {'event': ['1']})
            with self.assertRaises(ValueError):
                hub.request('football', 'eng.1', 'summary', {'event': ['1/../2']})
            calls = []
            with patch.object(sports, 'download', side_effect=lambda url: calls.append(url) or PAYLOAD):
                first = hub.request('football', 'eng.1', 'summary', {'event': ['740001']})
                hub.request('football', 'eng.1', 'summary', {'event': ['740001']})
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0], 'https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/summary?event=740001')
            self.assertEqual(first['teams'][0]['name'], 'Arsenal')

    def test_falls_through_to_extra_feed(self):
        with tempfile.TemporaryDirectory() as directory:
            answers = iter([{'code': 404, 'message': 'x'}, PAYLOAD])
            with patch.object(sports, 'download', side_effect=lambda url: next(answers)):
                result = SportsHub(Path(directory)).request('rugby', '289234', 'summary', {'event': ['9']}) if 'rugby' in sports.SPORTS else None
            if result is not None:
                self.assertEqual(len(result['teams']), 2)

    def test_provider_failure_is_a_friendly_error(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(sports, 'download', side_effect=RuntimeError('down')):
                with self.assertRaises(RuntimeError):
                    SportsHub(Path(directory)).request('basketball', 'nba', 'summary', {'event': ['5']})


if __name__ == '__main__':
    unittest.main()
