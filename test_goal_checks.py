"""Checks for official target interpretation and honest saved-forecast diagnostics."""
from copy import deepcopy
import json
from unittest import TestCase, main

import numpy as np
import pandas as pd

from check_goal_predictions import frozen_records, official_results
from goal_performance import nhl_joint_probabilities, nhl_joint_metrics
from update_data import regular_season_rows


class GoalDiagnosticChecks(TestCase):
    def test_postseason_round_robin_cannot_enter_regular_season_features(self):
        games = pd.DataFrame({'game_id': [2019020001, 2019030001, 2019030016, 2019020002],
                              'type': ['R', 'R', 'R', 'P']})
        self.assertEqual(regular_season_rows(games).game_id.tolist(), [2019020001])
        self.assertEqual(len(games), 4)

    def test_joint_probabilities_normalize_without_tied_finals_or_a_score_ceiling(self):
        scores = np.array([(home, away) for home in range(31) for away in range(31) if home != away])
        for rate in ([1.2, 3.7], [0., 0.], [8., 4.]):
            values = nhl_joint_probabilities(np.tile(rate, (len(scores), 1)), scores)
            self.assertTrue(np.isfinite(values).all())
            self.assertAlmostEqual(float(values.sum()), 1., places=6)
        self.assertGreater(nhl_joint_probabilities([[8., 4.]], [[9, 4]])[0], 0)
        with self.assertRaisesRegex(ValueError, 'cannot be tied'):
            nhl_joint_probabilities([[3., 3.]], [[3, 3]])

    def test_joint_score_metrics_keep_forecast_confidence_and_accuracy_distinct(self):
        result = nhl_joint_metrics([[3, 2], [2, 3]], [[3., 2.], [3., 2.]], [[3, 2], [3, 2]])
        self.assertEqual(result['chosen_score_observed_frequency'], .5)
        self.assertLess(result['chosen_score_mean_probability'], .5)
        self.assertGreater(result['joint_log_loss'], 0)

    def test_official_targets_validate_season_and_post_regulation_scores(self):
        row = {'id': 1, 'season': 20252026, 'gameType': 2, 'gameStateId': 7, 'homeScore': 3,
               'visitingScore': 2, 'period': 5, 'homeTeamId': 1, 'visitingTeamId': 2, 'gameDate': '2026-01-01'}
        self.assertEqual(official_results([row], 20252026)['1']['settled_in'], 'SO')
        for changed in ({'season': 20242025}, {'period': 9}, {'homeScore': 4}, {'homeScore': 2}):
            with self.assertRaises(ValueError):
                official_results([{**row, **changed}], 20252026)
        self.assertEqual(official_results([{**row, 'gameStateId': 1}], 20252026), {})

    def test_horizons_and_baselines_do_not_backfill_or_rewrite_old_records(self):
        payload = {'score': [3, 2], 'expected': [3.2, 2.8], 'prior_rate': [3., 3.],
                   'samples': {'home': 35, 'away': 35}, 'baseline_score': [3, 2],
                   'baseline_policy': 'prior_attack_defence_legal_v1'}
        record = {'game_id': '1', 'start_time': '2026-01-03T00:00:00+00:00',
                  'captured_at': '2026-01-01T00:00:00+00:00', 'payload': json.dumps(payload), 'actual': '[3,2]'}
        records = [record, {**record, 'captured_at': record['start_time']}, {**record, 'actual': None}]
        original = deepcopy(records)
        result = frozen_records(records)
        self.assertEqual(records, original)
        self.assertEqual(result['settled_supported'], 1)
        self.assertEqual(result['horizon_cohorts']['24_hours_or_more']['exact_match_accuracy'], 1.)
        self.assertEqual(result['actual_deployed_forecasts']['prospective_baseline_matches'], 1)
        self.assertEqual(result['excluded'], {'late_capture': 1, 'pending': 1})
        self.assertIn('not a preregistered baseline', result['actual_deployed_forecasts']['posthoc_baseline']['note'])
        payload['model_version'] = 'release'
        payload['model_policy'], payload['model_name'] = 'policy', 'ridge'
        current = {**record, 'payload': json.dumps(payload)}
        protocol = {'model_policy': 'policy', 'model_name': 'ridge', 'baseline_policy': 'prior_attack_defence_legal_v1',
                    'declared_at': '2026-01-01T00:00:00+00:00', 'matches': 2}
        result = frozen_records([current, {**current, 'game_id': '2', 'actual': None}], protocol)['declared_trial']
        self.assertEqual(result['captured_matches'], 2)
        self.assertEqual(result['settled_matches'], 1)
        self.assertFalse(result['ready_for_fixed_review'])
        finished = frozen_records([current, {**current, 'game_id': '2'}], protocol)['declared_trial']
        self.assertTrue(finished['ready_for_fixed_review'])
        self.assertEqual(finished['fixed_review']['paired_exact_accuracy_gain'], 0.)
        self.assertFalse(finished['fixed_review']['auto_promotion'])


if __name__ == '__main__':
    main()
