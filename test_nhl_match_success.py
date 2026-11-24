from unittest import TestCase, main
import numpy as np
from goal_performance import nhl_match_success


class MatchSuccessChecks(TestCase):
    def test_exact_and_fallback_are_disjoint_and_require_one_exact_team(self):
        actual = [[4, 2], [4, 1], [4, 3], [3, 2], [5, 2], [3, 1], [5, 3], [4, 0]]
        report = nhl_match_success(actual, [[4, 2]] * len(actual))
        self.assertEqual((report['exact_correct'], report['near_correct'], report['missed']), (1, 4, 3))
        self.assertEqual(report['combined_accuracy'], 5 / 8)
        self.assertFalse(report['target_met_historically'])
        self.assertFalse(report['five_hour_prospective_verified'])

    def test_65_of_100_meets_only_the_historical_target(self):
        report = nhl_match_success([[4, 2]] * 65 + [[6, 0]] * 35, [[4, 2]] * 100)
        self.assertTrue(report['target_met_historically'])
        self.assertFalse(report['five_hour_prospective_verified'])

    def test_invalid_scores_are_not_silently_rounded(self):
        for actual in ([], [[4]], [[4, np.nan]], [[4, -1]], [[4, 1.5]]):
            with self.subTest(actual=actual), self.assertRaises(ValueError):
                nhl_match_success(actual, [[4, 2]])


if __name__ == '__main__':
    main()
