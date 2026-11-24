"""Chronology and validation-only selection checks for isolated NHL score research."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

import numpy as np
from sklearn.dummy import DummyRegressor

from goal_features import FEATURE_NAMES
from research_goal_prediction import choose, evaluate, fit_predict, main as research_main


class GoalResearchChecks(TestCase):
    def test_source_promotion_during_load_does_not_publish_a_mixed_snapshot(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            manifest = directory / 'active.json'
            manifest.write_text(json.dumps({'release': 'old'}))
            service = Mock()
            service.directory.return_value = directory
            def load(*args):
                manifest.write_text(json.dumps({'release': 'new'}))
                return None, {'version': 'new', 'history_sha256': 'hash', 'data_cutoff': '2026-01-01'}, [], None
            service.load.side_effect = load
            output = directory / 'report.json'
            with patch('research_goal_prediction.GoalPrediction', return_value=service), \
                    patch('research_goal_prediction.evaluate', return_value={}), \
                    patch('research_goal_prediction.OUTPUT', output):
                with self.assertRaisesRegex(RuntimeError, 'changed during research'):
                    research_main()
            self.assertFalse(output.exists())

    def test_training_cannot_overlap_or_follow_evaluation(self):
        values = np.ones((200, len(FEATURE_NAMES)))
        actual = np.tile([3, 2], (200, 1))
        days = np.arange('2020-01-01', '2020-07-19', dtype='datetime64[D]')
        train = np.arange(200) < 150
        test = ~train
        spec = (DummyRegressor(), np.arange(len(FEATURE_NAMES)), None, None)
        np.testing.assert_equal(fit_predict(spec, values, actual, days, train, test), np.tile([3, 2], (50, 1)))
        with self.assertRaisesRegex(ValueError, 'precede'):
            fit_predict(spec, values, actual, days, test, train)

    def test_variety_alone_does_not_pass_the_quality_gate(self):
        actual = np.tile([3, 2], (100, 1))
        selected, _, gate = choose(actual, {'incumbent': actual + .1, 'bigger_scores': actual + 4.1})
        self.assertEqual(selected, 'incumbent')
        self.assertFalse(gate['validation_supports_replacement'])

    def test_week_clusters_and_candidate_family_are_explicit(self):
        actual = np.tile([3, 2], (100, 1))
        days = np.arange('2020-01-01', '2020-04-10', dtype='datetime64[D]')
        _, _, gate = choose(actual, {'incumbent': actual + .1, 'other': actual + 4.1}, days)
        self.assertEqual(gate['resampling'], 'calendar_week_clusters')
        self.assertLess(gate['clusters'], len(actual))
        self.assertEqual(set(gate['candidate_family_intervals']), {'incumbent', 'other'})
        self.assertEqual(set(gate['guard_sensitivity_relative_allowance']), {'0.0', '0.005', '0.01'})

    def test_final_test_outcomes_do_not_choose_a_candidate(self):
        games = []
        for season in range(2016, 2022):
            for i in range(160):
                day = datetime(season, 9, 1, 12, tzinfo=timezone.utc) + timedelta(days=i)
                games.append({'game_id': str(len(games)), 'state': 'OFF', 'season': season * 10001 + 1,
                              'game_date': day.date().isoformat(), 'start_time_utc': day.isoformat(),
                              'home': 'a', 'away': 'b', 'home_name': 'A', 'away_name': 'B',
                              'home_score': 3 if i % 2 else 4, 'away_score': 2, 'neutral': False})
        specs = {'incumbent': (DummyRegressor(), np.arange(len(FEATURE_NAMES)), None, None),
                 'recent_attack_defence': (None, np.arange(len(FEATURE_NAMES)), None, None)}
        with patch('research_goal_prediction.candidates', return_value=specs):
            original = evaluate(games, None)
            changed = deepcopy(games)
            for game in changed:
                if game['season'] == original['test_season']:
                    game.update(home_score=20, away_score=10)
            later = evaluate(changed, None)
        self.assertEqual(original['selected'], later['selected'])
        self.assertEqual(original['validation'], later['validation'])
        self.assertEqual(original['quality_gate'], later['quality_gate'])
        self.assertNotEqual(original['test'], later['test'])
        self.assertFalse(original['test_used_for_selection'])


if __name__ == '__main__':
    main()
