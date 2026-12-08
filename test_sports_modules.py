"""Tests for the match-centre (form + head-to-head) and computed standings modules."""
import unittest

from sports import matchup_summary, standings_table


def game(day, home, away, hs, as_, season=2026, eligible=True):
    winner = 'home' if hs > as_ else 'away' if as_ > hs else 'draw'
    return {'game_date': day, 'season': season, 'home': home, 'away': away, 'home_name': home.upper(), 'away_name': away.upper(),
            'home_score': hs, 'away_score': as_, 'winner': winner, 'model_eligible': eligible, 'state': 'OFF'}


HISTORY = [game('2026-01-01', 'a', 'b', 2, 1), game('2026-01-08', 'b', 'a', 1, 1), game('2026-01-15', 'a', 'c', 0, 3),
           game('2026-01-22', 'c', 'b', 2, 2, eligible=False), game('2026-02-01', 'a', 'b', 0, 5)]


class MatchupTests(unittest.TestCase):
    def test_no_leakage_of_match_day_or_later(self):
        result = matchup_summary(HISTORY, 'a', 'b', '2026-02-01')
        self.assertEqual(result['head_to_head_total'], {'meetings': 2, 'home_wins': 1, 'away_wins': 0, 'draws': 1})
        self.assertTrue(all(line['game_date'] < '2026-02-01' for line in result['home']['last'] + result['head_to_head']))

    def test_form_is_newest_first_and_skips_ineligible(self):
        result = matchup_summary(HISTORY, 'a', 'b', '2026-03-01')
        self.assertEqual([line['result'] for line in result['home']['last']], ['L', 'L', 'D', 'W'])
        self.assertEqual(len(result['away']['last']), 3)  # the ineligible c-b game is excluded

    def test_empty_history(self):
        self.assertEqual(matchup_summary([], 'a', 'b', '2026-01-01')['head_to_head_total']['meetings'], 0)


class StandingsTests(unittest.TestCase):
    def test_football_points_and_order(self):
        rows = standings_table(HISTORY, 'football', 2026)['rows']
        self.assertEqual([row['id'] for row in rows], ['b', 'a', 'c'])
        b = rows[0]
        self.assertEqual((b['played'], b['wins'], b['draws'], b['losses'], b['points']), (3, 1, 1, 1, 4))
        self.assertEqual(b['form'], ['L', 'D', 'W'])

    def test_rugby_and_win_rate_sports(self):
        self.assertEqual(standings_table(HISTORY, 'rugby', 2026)['rows'][0]['points'], 6)
        rows = standings_table(HISTORY, 'basketball', 2026)['rows']
        self.assertIsNone(rows[0]['points'])
        self.assertEqual(rows[0]['id'], 'c')

    def test_other_season_empty(self):
        self.assertEqual(standings_table(HISTORY, 'football', 2025)['rows'], [])


class RequestValidationTests(unittest.TestCase):
    def test_request_rejects_bad_parameters(self):
        import tempfile
        from pathlib import Path
        from sports import SportsHub
        with tempfile.TemporaryDirectory() as directory:
            hub = SportsHub(Path(directory))
            with self.assertRaises(ValueError):
                hub.request('basketball', 'nba', 'matchup', {'home': ['a'], 'away': ['a'], 'before': ['2026-01-01']})
            with self.assertRaises(ValueError):
                hub.request('basketball', 'nba', 'standings', {'season': ['26']})
            self.assertEqual(hub.request('basketball', 'nba', 'standings', {'season': ['2026']})['rows'], [])


if __name__ == '__main__':
    unittest.main()
