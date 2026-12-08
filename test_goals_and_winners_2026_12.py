"""Tests for research/goals_and_winners_2026_12.py, including the no-leakage guarantee."""
import copy
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent / 'research'))
import goals_and_winners_2026_12 as gw  # noqa: E402


def fake_games(n_days=40, per_day=3, seed=1):
    rng = np.random.default_rng(seed)
    games, teams = [], [f'T{i}' for i in range(8)]
    for d in range(n_days):
        order = rng.permutation(teams)
        for j in range(per_day):
            games.append({'game_id': f'{d}-{j}', 'start_time_utc': f'2025-{1 + d // 28:02d}-{1 + d % 28:02d}T18:00:00+00:00',
                          'home': order[2 * j], 'away': order[2 * j + 1],
                          'home_score': int(rng.poisson(1.5)), 'away_score': int(rng.poisson(1.1))})
    return games


class Leakage(unittest.TestCase):
    def test_changing_a_result_never_changes_that_day_or_earlier_states(self):
        games = fake_games()
        before = gw.sequential_states(games, 10)
        target = 60                                     # a game in the middle of the season
        changed = copy.deepcopy(games)
        changed[target]['home_score'] += 7
        after = gw.sequential_states(changed, 10)
        day = gw.day_of(games[target])
        for i, game in enumerate(games):
            same = all(np.isclose(before[i][k], after[i][k], equal_nan=True) for k in before[i])
            if gw.day_of(game) <= day:
                self.assertTrue(same, f'state of game {i} used a same-day or future result')
        later = [i for i, g in enumerate(games) if gw.day_of(g) > day and games[target]['home'] in (g['home'], g['away'])]
        first = later[0]
        self.assertNotEqual((before[first]['home_for'], before[first]['away_for']),
                            (after[first]['home_for'], after[first]['away_for']), 'later games should see the change')

    def test_detector_catches_a_leaky_state(self):
        """Sanity check: a state that peeks at the same day must be caught by the comparison above."""
        games = fake_games()
        def leaky(gs):
            return [{'x': float(g['home_score'])} for g in gs]
        changed = copy.deepcopy(games); changed[60]['home_score'] += 7
        self.assertNotEqual(leaky(games)[60], leaky(changed)[60])


class Distributions(unittest.TestCase):
    def test_set_distribution_sums_to_one_and_has_legal_scores(self):
        for wins in (2, 3):
            dist = gw.set_distribution(0.6, wins)
            self.assertAlmostEqual(sum(dist.values()), 1.0, places=9)
            self.assertTrue(all(max(k) == wins and min(k) < wins for k in dist))

    def test_nhl_grid_has_no_ties_and_football_keeps_draws(self):
        nhl = gw.count_grid(3.1, 2.8, no_draw=True)
        self.assertAlmostEqual(nhl.sum(), 1.0)
        self.assertAlmostEqual(float(np.trace(nhl)), 0.0)
        football = gw.count_grid(1.4, 1.1, rho=-0.1)
        self.assertGreater(float(np.trace(football)), 0.2)

    def test_live_counts_only_graded_picks(self):
        import json, sqlite3, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'p.sqlite3'
            con = sqlite3.connect(db)
            con.execute('CREATE TABLE picks (sport, competition, game_id, game_date, prediction, result, captured_at)')
            pick = json.dumps({'winner': 'home', 'home_probability': .7, 'away_probability': .3})
            rows = [('tennis', 'atp', str(i), '', pick, r, '') for i, r in enumerate(['home', 'away', 'excluded', 'excluded', None])]
            con.executemany('INSERT INTO picks VALUES (?,?,?,?,?,?,?)', rows); con.commit(); con.close()
            live = gw.live_winners(db)['tennis/atp']
            self.assertEqual((live['graded'], live['correct'], live['excluded'], live['pending']), (2, 1, 2, 1))
            self.assertEqual(live['accuracy'], 0.5)


class TotalMeasures(unittest.TestCase):
    def test_only_graded_pairs_count_and_lines_are_fixed(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from goal_performance import total_measures
        pairs = [([1.6, 1.2], [2, 1]), ([1.0, 0.8], [3, 3]), ([1.2, 1.0], {'excluded': 'x'})]
        result = total_measures('football', 'eng.1', pairs)
        self.assertEqual((result['graded'], result['total_within'], result['over_under_graded'], result['over_under_correct']),
                         (2, 1, 2, 1))
        sets = total_measures('volleyball', 'womens-college-volleyball', [([2.6, 1.2], [3, 1])])
        self.assertEqual((sets['total_within'], sets['over_under_correct']), (1, 1))
        self.assertIsNone(total_measures('football', 'eng.1', [([1, 1], {'excluded': 'x'})]))


if __name__ == '__main__':
    unittest.main()
