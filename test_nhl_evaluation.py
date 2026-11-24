"""NHL holdouts must remain completed seasons even with many current-season games."""
from unittest import TestCase, main
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier

from goal_features import nhl_season_masks
import live_model
from update_data import current_season


class EvaluationChecks(TestCase):
    def setUp(self):
        clock = patch('goal_features.current_season',
                      side_effect=lambda day=None: current_season(day) if day else 20262027)
        clock.start()
        self.addCleanup(clock.stop)

    def test_current_season_is_outside_all_evaluation_masks(self):
        days = np.array(['2023-10-01', '2024-10-01', '2025-10-01'] + ['2026-10-01'] * 600)
        before, validation, test = nhl_season_masks(days, np.ones(len(days), dtype=bool))
        np.testing.assert_array_equal(np.flatnonzero(before), [0])
        np.testing.assert_array_equal(np.flatnonzero(validation), [1])
        np.testing.assert_array_equal(np.flatnonzero(test), [2])
        self.assertFalse((before | validation | test)[3:].any())

    def test_last_completed_season_is_kept_without_current_season_rows(self):
        days = np.array(['2023-10-01', '2024-10-01', '2025-10-01'])
        _, _, test = nhl_season_masks(days, np.ones(3, dtype=bool))
        np.testing.assert_array_equal(test, [False, False, True])
        with self.assertRaisesRegex(RuntimeError, 'three completed'):
            nhl_season_masks(days[1:], np.ones(2, dtype=bool))

    def test_live_winner_cannot_use_current_season_as_a_third_holdout(self):
        frame = pd.DataFrame({'game_id': np.arange(60),
            'season': np.repeat([20242025, 20252026, 20262027], 20),
            'home_win': np.arange(60) % 2,
            **{name: np.ones(60) for name in live_model.FEATURES}})
        with TemporaryDirectory() as root, patch('live_model.current_season', return_value=20262027):
            with self.assertRaisesRegex(RuntimeError, 'three seasons'):
                live_model.train(frame, root=root, promote=False)

    def test_live_winner_rejects_lower_accuracy_despite_improved_probability_loss(self):
        frame = pd.DataFrame({'game_id': np.arange(60),
            'season': np.repeat([20232024, 20242025, 20252026], 20),
            'home_win': np.arange(60) % 2,
            **{name: np.ones(60) for name in live_model.FEATURES}})
        frame['seconds_left'] = 1800
        model = DummyClassifier(strategy='prior')
        candidate = {'accuracy': .6, 'log_loss': .5, 'brier': .2, 'calibration_error': .05}
        reference = {**candidate, 'accuracy': .7, 'log_loss': .6, 'brier': .21}
        with TemporaryDirectory() as root, patch('live_model.current_season', return_value=20262027), \
                patch('live_model.HistGradientBoostingClassifier', return_value=model), \
                patch('live_model.metrics', side_effect=[candidate, candidate, reference] + [candidate] * 10):
            report = live_model.train(frame, root=Path(root), promote=False)
        guard = report['promotion']
        self.assertFalse(guard['accepted'])
        self.assertFalse(guard['checks']['accuracy'])
        self.assertTrue(guard['checks']['log_loss'])
        self.assertFalse(guard['test_used_for_promotion'])


if __name__ == '__main__':
    main()
