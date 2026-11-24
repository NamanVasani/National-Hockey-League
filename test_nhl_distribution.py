"""Probability normalization, marginal consistency, tails and live-score boundaries."""
from unittest import TestCase, main
import numpy as np
from goal_features import final_scores
from goal_performance import nhl_joint_probabilities
from nhl_distribution import probability_grid, score_distribution
from diagnose_goal_model import diagnose


class NHLDistributionChecks(TestCase):
    def test_diagnosis_separates_mean_rounding_from_legal_point_selection(self):
        rates = np.array([[3.2, 3.1], [4.5, 2.1]])
        points = final_scores(rates, 'nhl')
        report = diagnose([[5, 4], [0, 3]], rates, points)
        self.assertEqual(report['rounded_3_3_fraction'], .5)
        self.assertTrue(report['stored_points_match_decoder'])
        self.assertEqual(report['games'], 2)

    def test_probabilities_match_the_existing_joint_policy_and_keep_tail_mass(self):
        for rates in ([0., 0.], [3.2, 2.9], [8., 4.], [30., 15.]):
            home, away, mass, omitted = probability_grid(rates)
            self.assertAlmostEqual(float(mass.sum()), 1.)
            self.assertLessEqual(omitted, 1e-8)
            self.assertEqual(float(mass[home[:, None] == away[None, :]].sum()), 0.)
            point = final_scores([rates], 'nhl')[0]
            report = score_distribution(rates, point)
            self.assertAlmostEqual(report['point_probability'], nhl_joint_probabilities([rates], [point])[0], places=7)
            self.assertAlmostEqual(report['team_goals']['home']['five_plus_probability'], float(mass[home >= 5].sum()))
            self.assertAlmostEqual(report['total_goals']['seven_plus_probability'], float(mass[(home[:, None]+away[None, :]) >= 7].sum()))
            self.assertTrue(all(row['score'][0] != row['score'][1] for row in report['top_scores']))
            self.assertEqual(report['calibration'], 'unverified')

    def test_live_distribution_respects_already_scored_goals(self):
        rates, current = [1.2, .8], [5, 4]
        point = final_scores([[6.2, 4.8]], 'nhl', current=current)[0]
        report = score_distribution(rates, point, current)
        self.assertTrue(all(np.all(np.array(row['score']) >= current) for row in report['top_scores']))
        self.assertEqual(report['team_goals']['home']['five_plus_probability'], 1.)
        self.assertEqual(report['team_goals']['away']['shutout_probability'], 0.)
        self.assertAlmostEqual(report['total_goals']['seven_plus_probability'], 1.)
        for side, lower in zip(('home', 'away'), current):
            self.assertGreaterEqual(report['team_goals'][side]['range'][0], lower)

    def test_overtime_has_exactly_one_deciding_goal(self):
        report = score_distribution([.3, .2], [5, 4], [4, 4], sudden_death=True)
        self.assertEqual(report['total_goals']['range'], [9, 9])
        self.assertEqual(len(report['top_scores']), 2)
        self.assertTrue(all(sum(row['score']) == 9 and abs(row['score'][0]-row['score'][1]) == 1
                            for row in report['top_scores']))
        self.assertAlmostEqual(report['point_probability'], .6)
        self.assertEqual(report['omitted_probability_bound'], 0.)
        with self.assertRaises(ValueError):
            probability_grid([.3, .2], [4, 3], sudden_death=True)
        with self.assertRaises(ValueError):
            score_distribution([.3, .2], [6, 4], [4, 4], sudden_death=True)

    def test_invalid_values_and_excessive_work_are_rejected_without_clipping_scores(self):
        for rates, current in (([-1, 3], [0, 0]), ([np.nan, 3], [0, 0]), ([3, 3], [.5, 0]), ([3], [0, 0])):
            with self.assertRaises(ValueError):
                probability_grid(rates, current)
        with self.assertRaisesRegex(ValueError, 'too large'):
            probability_grid([10000, 10000])
        with self.assertRaises(ValueError):
            score_distribution([3, 3], [3, 3])


if __name__ == '__main__':
    main()
