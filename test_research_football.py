"""Small checks for leakage, outcome alignment and football-only research selection."""
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np

from research_football import choose, evaluate, goal_design, goal_probabilities, scoring_rows
from test_sports import match


class FootballResearchChecks(TestCase):
    def test_real_evaluation_report_is_finite_json_without_releasing_a_model(self):
        from sklearn.dummy import DummyClassifier
        from sklearn.linear_model import LogisticRegression
        from sports import SportsHub
        from update_data import atomic_json
        with TemporaryDirectory() as td, patch('sports_validation.candidates', return_value=[('lr', LogisticRegression())]):
            hub = SportsHub(td)
            directory = hub.directory('football', 'eng.1'); directory.mkdir(parents=True)
            atomic_json([match(i) for i in range(150)], directory / 'history.json')
            hub.fit('football', 'eng.1')
            manifest = (directory / 'active.json').read_bytes()
            models = {'scoring_logistic_C0.1': ('scoring', DummyClassifier()),
                      'scoring_histogram_7': ('scoring', DummyClassifier()), 'prior': ('base', DummyClassifier())}
            with patch('research_football.templates', return_value=models), patch('research_football.goal_probabilities',
                       side_effect=lambda history, fixtures, cutoff, alpha: np.full((len(fixtures), 3), 1 / 3)):
                row = evaluate(hub, 'eng.1')
            json.dumps(row, allow_nan=False)
            self.assertFalse(row['test_used_for_selection'])
            self.assertFalse(row['active_release_changed'])
            self.assertEqual((directory / 'active.json').read_bytes(), manifest)

    def test_scoring_features_use_previous_days_and_ignore_context_as_targets(self):
        games = [match(i) for i in range(4)]
        games[1].update(home=games[0]['home'], start_time_utc=games[0]['start_time_utc'], game_date=games[0]['game_date'])
        context = dict(match(10), _model_target=False)
        original = scoring_rows(games + [context])
        changed = deepcopy(games)
        changed[0].update(home_score=99, away_score=0, winner='home')
        other = scoring_rows(changed + [context])
        np.testing.assert_equal(original[:2], other[:2])
        self.assertEqual(len(original), 4)
        self.assertFalse(np.array_equal(original[-1], other[-1]))

    def test_selection_uses_accuracy_then_probability_error(self):
        y = np.array(['away', 'draw', 'home'])
        good = np.eye(3) * .8 + .2 / 3
        weak = np.tile([.4, .3, .3], (3, 1))
        selected, metrics = choose(y, {'weak': weak, 'good': good})
        self.assertEqual(selected, 'good')
        self.assertEqual(metrics['good']['accuracy'], 1.)
        softer = good * .8 + .2 / 3
        self.assertEqual(choose(y, {'soft': softer, 'good': good})[0], 'good')

    def test_goal_model_ignores_future_and_extra_time_goal_labels(self):
        games = [match(i) for i in range(60)]
        fixture = dict(match(70), home='new-home', away=games[-1]['away'])
        p = goal_probabilities(games, [fixture], '2024-03-01', .1)
        future = dict(match(100), home=fixture['home'], home_score=100, away_score=0)
        extra = dict(match(20), period=4, game_id='extra', home_score=100, away_score=0, winner='draw')
        q = goal_probabilities(games + [future, extra], [dict(fixture, winner='away', home_score=99)], '2024-03-01', .1)
        np.testing.assert_allclose(p, q, atol=1e-12)
        self.assertAlmostEqual(float(p.sum()), 1.)
        self.assertTrue(np.isfinite(p).all())

    def test_goal_design_handles_unseen_teams_and_neutral_matches(self):
        fixture = dict(match(0), home='unseen', away='known', neutral=True)
        design = goal_design([fixture], {'known': 0}).toarray()
        np.testing.assert_array_equal(design, [[0, 1, 0], [1, 0, 0]])


if __name__ == '__main__':
    main()
