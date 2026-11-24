from unittest import TestCase
from sports import decision_winner


class DrawDecisionTests(TestCase):
    def test_balanced_football_match_can_select_draw(self):
        self.assertEqual(decision_winner({'home': .39, 'away': .35, 'draw': .26}, 'football'), 'draw')

    def test_rule_requires_both_thresholds(self):
        self.assertEqual(decision_winner({'home': .5, 'away': .24, 'draw': .26}, 'football'), 'home')
        self.assertEqual(decision_winner({'home': .38, 'away': .37, 'draw': .25}, 'football'), 'home')

    def test_other_sports_keep_argmax(self):
        self.assertEqual(decision_winner({'home': .39, 'away': .35, 'draw': .26}, 'nhl'), 'home')

    def test_eight_point_boundary_is_inclusive(self):
        self.assertEqual(decision_winner({'home': .4, 'away': .32, 'draw': .28}, 'football'), 'draw')
        self.assertEqual(decision_winner({'home': .40001, 'away': .32, 'draw': .27999}, 'football'), 'home')

    def test_confidence_is_probability_of_served_draw(self):
        from sports_validation import prediction_metrics
        pick = {'winner': 'draw', 'home_probability': .39, 'away_probability': .35, 'draw_probability': .26}
        metrics = prediction_metrics([(pick, 'draw')])
        self.assertEqual(metrics['accuracy'], 1.)
        self.assertEqual(metrics['confidence_bins'][0]['mean_confidence'], .26)
