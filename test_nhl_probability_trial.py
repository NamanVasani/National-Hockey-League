"""Near-start captures, frozen corrections and prospective calibration evidence."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

import numpy as np

import auth
from goal_prediction import GoalPrediction
from nhl_distribution import score_distribution
from nhl_probability_trial import (candidate_distribution, capture, resolve, progress, load_protocol,
                                   TRIAL_FILE, diagnostics, source_fingerprints)
from test_nhl_pregame import NOW, Clock, fixture
from update_data import atomic_json


def protocol(root, matches=200):
    value = {'declared_at': (NOW-timedelta(days=1)).isoformat(), 'model_policy': 'test', 'model_name': 'ridge',
             'coefficients': [0.]*9, 'matches': matches, 'primary_horizon': '15_minutes', 'code_sha256': source_fingerprints()}
    path = Path(root)/TRIAL_FILE; atomic_json(value, path)
    path.with_suffix('.json.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())
    return value


def forecast(game):
    return {'home': game['home'], 'away': game['away'], 'score': [3, 2], 'expected': [3.2, 2.9],
            'model_policy': 'test', 'model_name': 'ridge', 'model_version': 'a'*32,
            'feature_date': game['game_date'], 'samples': {'home': 35, 'away': 35}}


class ProbabilityTrialChecks(TestCase):
    def test_candidate_preserves_point_probability_normalization_and_unbounded_support(self):
        reference = score_distribution([8., 4.], [9, 4])
        candidate = candidate_distribution([8., 4.], [9, 4], [0.]*9)
        self.assertAlmostEqual(candidate['point_probability'], reference['point_probability'])
        self.assertGreater(candidate['point_probability'], 0.)
        for side in ('home', 'away'):
            self.assertAlmostEqual(candidate['team_goals'][side]['five_plus_probability'], reference['team_goals'][side]['five_plus_probability'])
        corrected = candidate_distribution([8., 4.], [9, 4], [.1]*9)
        self.assertLessEqual(corrected['omitted_probability_bound'], 1e-8)
        self.assertEqual(corrected['calibration'], 'unverified')
        for bad in ([float('nan')]*9, [4.]*9, [0.]*8):
            with self.assertRaises(ValueError):
                candidate_distribution([3., 3.], [3, 2], bad)

    def test_horizon_capture_is_idempotent_separate_and_never_after_start(self):
        game = fixture()
        with TemporaryDirectory() as root, patch('nhl_probability_trial.datetime', Clock), patch.object(auth, 'pregame_evidence', return_value={'status': 'unavailable'}):
            protocol(root); service = GoalPrediction(root=root); service.predict = Mock(return_value=forecast(game))
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)', ('nhl', 'nhl', str(game['game_id']),
                    (NOW-timedelta(days=1)).isoformat(), game['start_time_utc'], '{"original":"fixed"}'))
            capture(service, game, NOW); capture(service, game, NOW)
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0], 1)
                self.assertEqual(connection.execute('SELECT payload FROM score_picks').fetchone()[0], '{"original":"fixed"}')
                row = dict(connection.execute('SELECT * FROM score_horizons').fetchone()); before = row['payload']
                resolve(connection, [{**game, 'state': 'OFF', 'home_score': 5, 'away_score': 1}])
                self.assertEqual(connection.execute('SELECT actual FROM score_horizons').fetchone()[0], '[5, 1]')
                self.assertEqual(connection.execute('SELECT payload FROM score_horizons').fetchone()[0], before)
                resolve(connection, [{**game, 'state': 'OFF', 'home_score': 4, 'away_score': 1}])
                self.assertEqual(connection.execute('SELECT actual FROM score_horizons').fetchone()[0], '[4, 1]')
                resolve(connection, [{**game, 'state': 'OFF', 'home_score': 4, 'away_score': 1,
                    'start_time_utc': (NOW+timedelta(minutes=11)).isoformat()}])
                self.assertIn('excluded', connection.execute('SELECT actual FROM score_horizons').fetchone()[0])
                resolve(connection, [{**game, 'state': 'OFF', 'home_score': 4, 'away_score': 1}])
                self.assertIn('excluded', connection.execute('SELECT actual FROM score_horizons').fetchone()[0])
            for minutes in (-1, 0, 4, 5, 16, 44, 45, 61):
                capture(service, {**game, 'game_id': game['game_id']+minutes+100,
                                  'start_time_utc': (NOW+timedelta(minutes=minutes)).isoformat()}, NOW)
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0], 1)
            result = progress(service)
            self.assertEqual(result['state'], 'collecting'); self.assertNotIn('fixed_review', result)
            self.assertEqual(result['cohorts']['15_minutes']['excluded'], 1)

    def test_capture_crossing_window_or_changed_policy_is_withheld(self):
        game = fixture()
        with TemporaryDirectory() as root, patch('nhl_probability_trial.datetime', Clock), patch.object(auth, 'pregame_evidence', return_value={'status': 'unavailable'}):
            protocol(root); service = GoalPrediction(root=root)
            service.predict = Mock(return_value={**forecast(game), 'model_policy': 'changed'})
            capture(service, game, NOW)
            service.predict.return_value = forecast(game)
            # Prediction started at T-10 but the actual commit clock is outside T-15.
            capture(service, {**game, 'start_time_utc': (NOW+timedelta(minutes=20)).isoformat()}, NOW+timedelta(minutes=10))
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0], 0)
            path = Path(root)/TRIAL_FILE; path.write_text(path.read_text()+' ')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                load_protocol(root)

    def test_probability_diagnostics_use_frozen_probabilities_and_outcomes_without_mutation(self):
        game = fixture(); value = forecast(game)
        value.update({'distribution': score_distribution(value['expected'], value['score']),
                      'candidate_distribution': candidate_distribution(value['expected'], value['score'], [0.]*9),
                      'probability_coefficients': [0.]*9})
        rows = [{'payload': json.dumps(value), 'actual': json.dumps(actual)} for actual in ([3, 2], [5, 0], [2, 4])]
        before = deepcopy(rows); reference = diagnostics(rows); candidate = diagnostics(rows, True)
        self.assertEqual(before, rows)
        self.assertAlmostEqual(reference['joint_log_loss'], candidate['joint_log_loss'], places=7)
        self.assertEqual(reference['events']['five_plus']['samples'], 6)
        self.assertEqual(reference['events']['exact_score']['observed_frequency'], 1/3)
        self.assertTrue(0 <= reference['team_range_coverage'] <= 1)
        self.assertGreater(reference['events']['five_plus']['brier'], 0)

    def test_fixed_review_uses_only_the_declared_first_cohort_and_does_not_promote(self):
        game = fixture()
        with TemporaryDirectory() as root:
            protocol(root, matches=2); service = GoalPrediction(root=root); declared = load_protocol(root)
            value = forecast(game)
            value.update({'distribution': score_distribution(value['expected'], value['score']),
                          'candidate_distribution': candidate_distribution(value['expected'], value['score'], [0.]*9),
                          'probability_coefficients': [0.]*9, 'input_evidence': {'status': 'unavailable'}})
            with service.ledger() as connection:
                for index, actual in enumerate(('[3,2]', '[2,3]', None)):
                    connection.execute('INSERT INTO score_horizons VALUES (?,?,?,?,?,?,?,?,?)',
                        ('nhl', 'nhl', str(game['game_id']+index), '15_minutes', NOW.isoformat(),
                         game['start_time_utc'], declared['sha256'], json.dumps(value), actual))
            before = progress(service)
            self.assertEqual(before['cohorts']['15_minutes']['captured'], 2)
            self.assertEqual(before['cohorts']['15_minutes']['settled'], 2)
            self.assertEqual(before['state'], 'fixed_review_ready')
            self.assertFalse(before['fixed_review']['supports_probability_improvement'])
            self.assertFalse(before['fixed_review']['auto_promotion'])
            with service.ledger() as connection:
                connection.execute('UPDATE score_horizons SET actual=? WHERE actual IS NULL', ('[15,0]',))
            after = progress(service)
            self.assertEqual(before['cohorts'], after['cohorts'])
            self.assertEqual(before['fixed_review'], after['fixed_review'])


if __name__ == '__main__':
    main()
