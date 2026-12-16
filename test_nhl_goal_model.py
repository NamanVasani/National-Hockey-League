"""Checks for the NHL team-strength Poisson goal model."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import nhl_goal_model as gm


def synthetic(days=400, seed=1):
    rng = np.random.default_rng(seed)
    teams = ['T%d' % i for i in range(8)]
    strength = {t: (i - 3.5) * .08 for i, t in enumerate(teams)}
    games, start = [], date(2024, 10, 1)
    for d in range(days):
        order = rng.permutation(teams)
        for k in range(0, 8, 2):
            h, a = order[k], order[k + 1]
            hs = rng.poisson(np.exp(1.1 + .05 + strength[h] - strength[a]))
            as_ = rng.poisson(np.exp(1.1 + strength[a] - strength[h]))
            if hs == as_:
                hs += 1
            games.append({'game_id': f'{d}-{k}', 'state': 'OFF', 'game_date': (start + timedelta(days=d)).isoformat(),
                          'start_time_utc': (start + timedelta(days=d)).isoformat() + 'T23:00:00+00:00',
                          'home': h, 'away': a, 'home_score': int(hs), 'away_score': int(as_)})
    return games, start + timedelta(days=days)


class GoalModelChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.games, cls.today = synthetic()
        cls.params = gm.fit(cls.games, cls.today)

    def test_strength_order_and_home_ice(self):
        self.assertGreater(self.params['attack']['T7'], self.params['attack']['T0'])
        self.assertGreater(self.params['home_ice'], 0)

    def test_grid_has_no_ties_and_keeps_means(self):
        mass = gm.final_grid([3.4, 2.6])
        self.assertAlmostEqual(mass.sum(), 1.0)
        self.assertEqual(np.diag(mass).sum(), 0.0)
        axis = np.arange(mass.shape[0])
        self.assertAlmostEqual(mass.sum(1) @ axis, 3.4, places=2)

    def test_scores_vary_with_matchup(self):
        strong = gm.forecast(self.params, 'T7', 'T0')
        weak = gm.forecast(self.params, 'T0', 'T7')
        self.assertGreater(strong['score'][0], strong['score'][1])
        self.assertLess(weak['score'][0], weak['score'][1])
        picks = {tuple(gm.forecast(self.params, h, a)['score']) for h in self.params['attack'] for a in self.params['attack'] if h != a}
        self.assertGreater(len(picks), 2)
        self.assertTrue(all(h != a for h, a in picks))
        self.assertTrue(0 < strong['exact_match_probability'] < .3)

    def test_no_future_games_used(self):
        cut = self.today - timedelta(days=100)
        params = gm.fit(self.games, cut)
        used = sum(1 for g in self.games if cut - timedelta(days=gm.WINDOW_DAYS) <= gm._day(g) < cut)
        self.assertEqual(params['games'], used)

    def test_refresh_saves_and_reuses(self):
        with TemporaryDirectory() as root:
            first = gm.refresh(self.games, root, self.today)
            self.assertTrue(gm.store_path(root).is_file())
            self.assertEqual(gm.refresh(self.games, root, self.today), first)
            game = {'home': 'T1', 'away': 'T2', 'game_date': self.today.isoformat()}
            result = gm.predict_game(gm.load(root), game)
            self.assertEqual(len(result['back_to_back']), 2)
            self.assertEqual(Path(root, 'goal-model', 'current.json'), gm.store_path(root))


if __name__ == '__main__':
    unittest.main()
