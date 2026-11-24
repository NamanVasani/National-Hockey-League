from unittest import TestCase
import numpy as np
from nhl_distribution import probability_grid
from research_nhl_combined import combined_decision


class CombinedDecisionChecks(TestCase):
    def test_maximizes_the_actual_user_rule_over_every_legal_pair(self):
        for rates in ([0., 0.], [3.2, 3.1], [3.87, 2.63], [7.5, 1.2]):
            home, away, mass, _ = probability_grid(rates)
            point = combined_decision(rates)
            self.assertNotEqual(*point)
            def probability(pair):
                h, a = abs(home[:, None] - pair[0]), abs(away[None, :] - pair[1])
                success = ((h == 0) | (a == 0)) & (h <= 1) & (a <= 1)
                return mass[success].sum()
            for h in home:
                for a in away:
                    if h != a:
                        self.assertGreaterEqual(probability(point) + 1e-12, probability([h, a]))

    def test_invalid_rates_are_rejected(self):
        for rates in ([-1., 2.], [float('nan'), 2.], [2.], [float('inf'), 2.]):
            with self.assertRaises(ValueError):
                combined_decision(rates)
