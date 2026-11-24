"""Physics and target boundaries for the isolated joint-score experiment."""
from unittest import TestCase, main
import numpy as np
from research_nhl_joint import probabilities, point_scores, regulation_targets


class JointExperimentChecks(TestCase):
    def test_distribution_normalizes_with_one_deciding_goal_and_no_score_cap(self):
        scores = np.array([(home, away) for home in range(36) for away in range(36) if home != away])
        for rate in ([0., 0.], [3., 3.], [8., 4.]):
            mass = probabilities(np.tile(rate, (len(scores), 1)), scores)
            self.assertAlmostEqual(float(mass.sum()), 1., places=6)
            best = point_scores([rate])[0]
            self.assertAlmostEqual(probabilities([rate], [best])[0], float(mass.max()))
        self.assertEqual(probabilities([[0., 0.]], [[1, 0]])[0], .5)
        self.assertGreater(max(point_scores([[8., 4.]])[0]), 3)
        with self.assertRaises(ValueError):
            probabilities([[3., 3.]], [[3, 3]])

    def test_overtime_labels_only_change_regulation_training_targets(self):
        games = [{'game_id': '1'}, {'game_id': '2'}, {'game_id': '3'}]
        actual = np.array([[3., 2.], [2., 3.], [5., 2.]])
        official = {str(index + 1): {'score': score.tolist(), 'settled_in': period}
                    for index, (score, period) in enumerate(zip(actual, ['SO', 'OT', 'REG']))}
        target = regulation_targets(games, actual, official)
        np.testing.assert_equal(target, [[2., 2.], [2., 2.], [5., 2.]])
        np.testing.assert_equal(actual, [[3., 2.], [2., 3.], [5., 2.]])
        with self.assertRaisesRegex(ValueError, 'matching verified'):
            regulation_targets(games, actual, {})


if __name__ == '__main__':
    main()
