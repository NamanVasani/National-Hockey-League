"""Offline checks of score forecasting, evaluation leakage and frozen records."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import app
from goal_prediction import GoalPrediction, eligible, score_features, train, WINDOW, MIN_SAMPLES
from score_service import ScoreService, train as strength_train
from goal_features import final_scores, score_day, FEATURE_NAMES
from goal_performance import metrics, intervals, nhl_rate_metrics, score_quality
from goal_live import live_score, remaining_fraction
from production import WSGIHandler
from sports import SPORTS
from test_sports import match


class GoalChecks(unittest.TestCase):
    def setUp(self):
        self.history = [match(index) for index in range(512)]

    def nhl_history(self):
        rows = []
        for index in range(512):
            year = 2020 + index // 128
            day = datetime(year, 10, 1, tzinfo=timezone.utc) + timedelta(days=index % 128)
            rows.append({**match(index, 'nhl'), 'start_time_utc': day.isoformat(),
                         'game_date': day.date().isoformat(), 'season': year * 10001 + 1})
        return rows

    def test_rolling_window_and_same_day_exclusion(self):
        games = [{**match(index), 'home': 'a', 'away': 'b', 'home_score': index, 'away_score': 1} for index in range(50)]
        first = {**games[-1], 'game_id': 'same-day', 'home_score': 999}
        rows, _, _, features = score_features(eligible([*games, first]))
        self.assertEqual(rows[-1, 0], np.mean(range(14, 49)))
        self.assertEqual(rows[-2, 0], rows[-1, 0])
        values, samples = features({**games[-1], 'start_time_utc': '2025-01-01T12:00:00+00:00'})
        self.assertEqual(samples, {'home': 35, 'away': 35})
        self.assertTrue(np.isfinite(values[:8]).all())

    def test_rolling_statistics_keep_only_finite_paired_measurements(self):
        games = []
        for i in range(41):
            games.append({**match(i, 'nhl'), 'home': 'a', 'away': 'b',
                'home_stats': {'shots': np.inf if i % 4 == 0 else float(i),
                    'pp_goals': np.nan if i % 3 == 0 else 1.,
                    'pp_chances': np.nan if i % 5 == 0 else 4.}})
        x, _, _, _ = score_features(games, 'nhl')
        shots = [float(i) for i in range(5, 40) if i % 4]
        self.assertEqual(x[-1, FEATURE_NAMES.index('home_shots_for')], np.mean(shots))
        self.assertEqual(x[-1, FEATURE_NAMES.index('home_power_play_rate')], .25)

    def test_nhl_training_and_serving_share_the_league_day(self):
        from unittest.mock import Mock
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 10, 28, 0, 30, tzinfo=timezone.utc).astimezone(tz)
        history = [{**match(i, 'nhl'), 'home': 'a', 'away': 'b', 'home_name': 'A', 'away_name': 'B',
            'start_time_utc': (datetime(2026, 9, 22, 12, tzinfo=timezone.utc) + timedelta(days=i)).isoformat(),
            'game_date': (datetime(2026, 9, 22) + timedelta(days=i)).date().isoformat(), 'season': 20262027} for i in range(35)]
        _, _, _, features = score_features(history, 'nhl')
        wrapped = Mock(wraps=features)
        with TemporaryDirectory() as root, patch('goal_prediction.datetime', Clock):
            service = GoalPrediction(root=root)
            service.load = Mock(return_value=(None, {'data_cutoff': '2026-10-26', 'version': 'test',
                'policy': 'nhl_league_day_score_35_v3', 'name': 'ridge'}, history, wrapped))
            fixture = {'game_date': '2026-10-27', 'start_time_utc': '2026-10-28T01:00:00+00:00'}
            forecast = service._predict_reference('nhl', 'nhl', 'a', 'b', '2026-10-28', fixture=fixture)
            self.assertEqual(forecast['date'], '2026-10-28')
            self.assertEqual(forecast['feature_date'], '2026-10-27')
            values, _ = features(wrapped.call_args.args[0])
            self.assertEqual(values[2], 1)
            self.assertEqual(values[FEATURE_NAMES.index('home_back_to_back')], 1)
            # Same league-day results must not enter another match's form across UTC midnight.
            later = [{**history[-1], 'game_id': str(100+i), 'game_date': '2026-10-27',
                      'start_time_utc': start, 'home_score': 99} for i, start in enumerate(
                          ('2026-10-27T23:00:00+00:00', '2026-10-28T01:00:00+00:00'))]
            rows, _, _, _ = score_features(eligible(history + later), 'nhl')
            np.testing.assert_equal(rows[-2], rows[-1])
        self.assertEqual(score_day({'start_time_utc': '2026-10-28T01:00:00Z'}, 'nhl').isoformat(), '2026-10-27')
        self.assertEqual(score_day({'start_time_utc': '2026-10-27T12:00:00Z', 'history_only': True}, 'nhl').isoformat(), '2026-10-27')
        self.assertEqual(score_day({'start_time_utc': '2018-10-05T00:00:00Z', 'history_only': True}, 'nhl').isoformat(), '2018-10-04')

    def test_live_scores_condition_only_the_remaining_goals(self):
        from unittest.mock import Mock
        game = {'home_score': 5, 'away_score': 4, 'period': 3, 'clock': '15:00'}
        prediction = {'expected': [3.6, 4.4]}
        self.assertEqual(live_score(game, 'nhl', 'nhl', prediction, [])['score'], [5, 4])
        learned = Mock()
        learned.predict.return_value = np.array([[.9, 1.1]])
        self.assertEqual(live_score(game, 'nhl', 'nhl', prediction, [], learned, 'live-version')['score'], [5, 4])

    def test_unverified_football_added_time_never_creates_a_forecast(self):
        for period, clock in ((2, "90'+1'"), (2, "90'"), (4, "120'+2'")):
            with self.assertRaisesRegex(ValueError, 'added time is unverified'):
                live_score({'home_score': 1, 'away_score': 0, 'period': period, 'clock': clock},
                           'football', 'eng.1', {'expected': [3., 2.]}, [])
        self.assertGreater(remaining_fraction({'period': 2, 'clock': "89'"}, 'football', 'eng.1'), 0)

    def test_board_hides_timing_exclusions_and_handles_missing_live_models(self):
        from unittest.mock import Mock
        now = datetime.now(timezone.utc)
        start = (now - timedelta(hours=1)).isoformat()
        payload = {'home': 'a', 'away': 'b', 'date': start[:10], 'score': [3, 2], 'expected': [3., 2.],
                   'samples': {'home': 35, 'away': 35}, 'model_version': 'test'}
        with TemporaryDirectory() as root:
            hub = Mock()
            service = GoalPrediction(hub=hub, root=root)
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)', ('football', 'eng.1', 'excluded',
                    (now-timedelta(minutes=30)).isoformat(), (now+timedelta(hours=1)).isoformat(), json.dumps(payload)))
            game = {'game_id': 'excluded', 'home': 'a', 'away': 'b', 'state': 'FUT', 'start_time_utc': start}
            hub.board.return_value = [game], False
            board = service.board('football', 'eng.1', start[:10])
            self.assertIsNone(board['games'][0]['score_prediction'])
            self.assertIn('excluded', board['games'][0]['score_error'])
            with service.ledger() as connection:
                connection.execute('UPDATE score_picks SET captured_at=?,actual=NULL', ((now-timedelta(hours=2)).isoformat(),))
            hub.board.return_value = [{**game, 'state': 'LIVE', 'home_score': 1, 'away_score': 0, 'period': 1, 'clock': "30'"}], False
            service.load = Mock(return_value=None)
            board = service.board('football', 'eng.1', start[:10])
            self.assertIsNone(board['games'][0]['score_prediction'])
            self.assertIn('No loadable score model', board['games'][0]['score_error'])

    def test_goal_cycle_reports_errors_and_continues_to_other_competitions(self):
        from unittest.mock import Mock
        class OneCycle(threading.Event):
            def wait(self, timeout=None):
                self.set()
                return True
        stop = OneCycle()
        service = GoalPrediction(hub=Mock())
        service.history = Mock(side_effect=[TypeError('invalid input'), []])
        service.record = Mock()
        service.fit = Mock(side_effect=lambda *args: stop.set())
        service.board = Mock(return_value={'feed_stale': False})
        sports = {'nhl': {'competitions': [('nhl', 'NHL')]}, 'football': {'competitions': [('eng.1', 'PL')]}}
        with patch('goal_prediction.SPORTS', sports), self.assertLogs('goal_prediction', level='WARNING'):
            service.training_cycle(stop)
        self.assertIn('invalid input', service._training_error)
        self.assertIsNotNone(service._training_checked)
        service.fit.assert_called_once_with('football', 'eng.1', [])
        stop.clear()
        service.history = Mock(return_value=[])
        service.fit = Mock(side_effect=lambda *args: stop.set())
        with patch('goal_prediction.SPORTS', {'nhl': sports['nhl']}):
            service.training_cycle(stop)
        self.assertIsNone(service._training_error)
        stop.clear()
        service.board.reset_mock()
        service.board.side_effect = [{'feed_stale': True}, {'feed_stale': False}]
        with patch('goal_prediction.SPORTS', {'nhl': sports['nhl']}), self.assertLogs('goal_prediction', level='WARNING'):
            service.cycle(stop)
        self.assertEqual(service.board.call_count, 2)
        self.assertIn('delayed', service._cycle_error)

    def test_failed_training_does_not_skip_capture_or_clear_the_failure(self):
        from unittest.mock import Mock
        class OneCycle(threading.Event):
            def wait(self, timeout=None):
                self.set()
                return True
        service = GoalPrediction(hub=Mock())
        service.history = Mock(return_value=[])
        service.record = Mock()
        service.fit = Mock(side_effect=RuntimeError('training failed'))
        service.board = Mock(return_value={'feed_stale': False})
        sports = {'nhl': {'competitions': [('nhl', 'NHL')]},
                  'football': {'competitions': [('eng.1', 'PL')]}}
        with patch('goal_prediction.SPORTS', sports), self.assertLogs('goal_prediction', level='WARNING'):
            service.training_cycle(OneCycle())
        with patch('goal_prediction.SPORTS', sports):
            service.cycle(OneCycle())
            service.cycle(OneCycle(), other_sports=True)
        self.assertEqual([call.args[:2] for call in service.board.call_args_list],
                         [('nhl', 'nhl'), ('nhl', 'nhl'), ('football', 'eng.1'), ('football', 'eng.1')])
        self.assertEqual(service._training_error, 'training failed')
        self.assertEqual(service._checked, {})

    def test_reader_uses_verified_release_while_a_new_fit_is_blocked(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        entered, release = threading.Event(), threading.Event()
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            original = service.fit('football', 'eng.1', self.history)
            def blocked(*args, **kwargs):
                entered.set()
                if not release.wait(5):
                    raise AssertionError('Test training was not released')
                return train(*args, **kwargs)
            with patch('goal_prediction.train', side_effect=blocked), ThreadPoolExecutor(max_workers=2) as pool:
                fitting = pool.submit(service.fit, 'football', 'eng.1', self.history + [match(512)])
                try:
                    self.assertTrue(entered.wait(3))
                    serving = pool.submit(service.load, 'football', 'eng.1')
                    self.assertEqual(serving.result(timeout=1)[1]['version'], original['version'])
                finally:
                    release.set()
                self.assertNotEqual(fitting.result(timeout=5)['version'], original['version'])

    def test_interrupted_release_write_keeps_the_verified_model_active(self):
        with TemporaryDirectory() as temporary:
            service = GoalPrediction(root=temporary)
            original = service.fit('football', 'eng.1', self.history)
            manifest = service.directory('football', 'eng.1') / 'active.json'
            before = manifest.read_bytes()
            changed = deepcopy(self.history)
            changed[-1]['home_score'] += 1
            with patch('goal_prediction.atomic_json', side_effect=OSError('disk write interrupted')):
                with self.assertRaises(OSError):
                    service.fit('football', 'eng.1', changed)
            self.assertEqual(manifest.read_bytes(), before)
            self.assertEqual(service.load('football', 'eng.1')[1]['version'], original['version'])

    def test_goal_ledger_readers_continue_during_writes_and_handles_close(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            with service.ledger() as connection:
                self.assertEqual(connection.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
                self.assertEqual(connection.execute('PRAGMA user_version').fetchone()[0], 2)
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute('SELECT 1')
            with service.ledger() as writer:
                writer.execute('BEGIN IMMEDIATE')
                writer.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                               ('nhl', 'nhl', 'uncommitted', 'now', 'later', '{}'))
                with service.ledger() as reader:
                    self.assertEqual(reader.execute('SELECT count(*) FROM score_picks').fetchone()[0], 0)

    def test_capture_never_calls_training_and_retries_both_fixture_days(self):
        from unittest.mock import Mock
        class OneCycle(threading.Event):
            def wait(self, timeout=None):
                self.set()
                return True
        service = GoalPrediction(hub=Mock())
        service.history = service.fit = Mock(side_effect=AssertionError('Capture attempted training'))
        service.board = Mock(side_effect=[RuntimeError('today feed unavailable'), {'feed_stale': False}])
        with patch('goal_prediction.SPORTS', {'nhl': {'competitions': [('nhl', 'NHL')]}}), \
                self.assertLogs('goal_prediction', level='WARNING'):
            service.cycle(OneCycle())
        self.assertEqual(service.board.call_count, 2)
        service.fit.assert_not_called()
        self.assertIn('today feed unavailable', service._cycle_error)

    def test_fit_rebuilds_corrupt_release_and_preserves_saved_forecasts(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            original = service.fit('football', 'eng.1', self.history)
            day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
            game = {**match(), 'state': 'FUT', 'start_time_utc': day + 'T12:00:00+00:00'}
            service.record('football', 'eng.1', [game])
            with service.ledger() as connection:
                saved = tuple(connection.execute('SELECT * FROM score_picks').fetchone())
            artifact = Path(root) / 'football/eng.1/releases' / original['version'] / 'model.joblib'
            damaged = artifact.read_bytes() + b'corruption'
            artifact.write_bytes(damaged)
            service._cache.clear()
            with self.assertRaisesRegex(RuntimeError, 'integrity'):
                service.load('football', 'eng.1')
            with self.assertLogs('goal_prediction', level='WARNING'), patch('goal_prediction.joblib.load') as load:
                rebuilt = service.fit('football', 'eng.1', self.history)
                load.assert_not_called()
            self.assertNotEqual(rebuilt['version'], original['version'])
            self.assertEqual(service.load('football', 'eng.1')[1]['version'], rebuilt['version'])
            self.assertEqual(artifact.read_bytes(), damaged)
            with service.ledger() as connection:
                self.assertEqual(tuple(connection.execute('SELECT * FROM score_picks').fetchone()), saved)

    def test_pregame_insert_rechecks_start_after_waiting_for_a_write_lock(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            with service.ledger():
                pass
            deadline = datetime.now(timezone.utc) + timedelta(seconds=1.5)
            locked, release = threading.Event(), threading.Event()
            errors = []
            def writer():
                try:
                    with sqlite3.connect(Path(root)/'predictions.sqlite3') as connection:
                        connection.execute('BEGIN IMMEDIATE')
                        locked.set()
                        release.wait(5)
                except Exception as exc:
                    errors.append(exc)
            writer_thread = threading.Thread(target=writer)
            def infer(*args, **kwargs):
                writer_thread.start()
                if not locked.wait(5):
                    raise AssertionError('Writer did not acquire the test lock')
                return {'home': 'a', 'away': 'b', 'date': deadline.date().isoformat(), 'score': [3, 2]}
            service.predict = Mock(side_effect=infer)
            game = {'game_id': 'race', 'home': 'a', 'away': 'b', 'state': 'FUT', 'start_time_utc': deadline.isoformat()}
            def record():
                try:
                    service.record('football', 'eng.1', [game])
                except Exception as exc:
                    errors.append(exc)
            worker = threading.Thread(target=record)
            worker.start()
            try:
                self.assertTrue(locked.wait(5))
                time.sleep(max(0, (deadline-datetime.now(timezone.utc)).total_seconds()) + .1)
            finally:
                release.set()
                worker.join(10)
                if writer_thread.ident is not None:
                    writer_thread.join(10)
            self.assertFalse(errors, errors)
            self.assertFalse(worker.is_alive())
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM score_picks').fetchone()[0], 0)

    def test_test_outcomes_do_not_select_model_or_interval(self):
        _, report, _, _ = train(self.history, 'football')
        changed = deepcopy(self.history)
        for game in changed:
            if game['start_time_utc'][:10] >= report['test_start']:
                game['home_score'] = 90
        _, after, _, _ = train(changed, 'football')
        self.assertEqual(report['name'], after['name'])
        self.assertEqual(report['validation'], after['validation'])
        self.assertEqual(report['interval_radius'], after['interval_radius'])
        self.assertEqual(report['test_games'], after['test_games'])
        self.assertNotEqual(report['test']['mae'], after['test']['mae'])

    def test_champions_league_serves_team_strength_and_other_competitions_do_not(self):
        from team_strength import TeamStrengthModel, TEAM_STRENGTH_COMPETITIONS
        self.assertEqual(TEAM_STRENGTH_COMPETITIONS, {('football', 'uefa.champions')})
        model, report, rows, _ = strength_train(self.history, 'football', competition='uefa.champions')
        self.assertIsInstance(model, TeamStrengthModel)
        self.assertEqual(report['name'], 'team_strength')
        self.assertIn('team_strength', report['validation'])
        self.assertTrue(rows)
        default = strength_train(self.history, 'football')[1]
        for competition in ('esp.1', 'ita.1', 'eng.1'):
            other, report, _, _ = strength_train(self.history, 'football', competition=competition)
            self.assertNotIsInstance(other, TeamStrengthModel)
            self.assertNotEqual(report['name'], 'team_strength')
            self.assertEqual(report['validation'], default['validation'])

    def test_team_strength_test_outcomes_do_not_select_parameters(self):
        _, report, _, _ = strength_train(self.history, 'football', competition='uefa.champions')
        changed = deepcopy(self.history)
        for game in changed:
            if game['start_time_utc'][:10] >= report['test_start']:
                game['home_score'] = 9
        _, after, _, _ = strength_train(changed, 'football', competition='uefa.champions')
        self.assertEqual(report['team_strength'], after['team_strength'])
        self.assertEqual(report['validation'], after['validation'])
        self.assertEqual(report['interval_radius'], after['interval_radius'])

    def test_team_strength_state_ignores_same_day_and_later_results(self):
        from team_strength import sequential_states
        games = eligible(self.history)
        index = 300
        day = games[index]['start_time_utc'][:10]
        changed = deepcopy(games)
        for game in changed:
            if game['start_time_utc'][:10] >= day:
                game['home_score'], game['away_score'] = 7, 0
        self.assertEqual(sequential_states(games, 10)[index], sequential_states(changed, 10)[index])

    def test_champions_league_release_serves_and_keeps_captured_picks(self):
        from team_strength import TeamStrengthModel
        with TemporaryDirectory() as root:
            service = ScoreService(root=root)
            day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
            game = {**match(), 'state': 'FUT', 'start_time_utc': day + 'T12:00:00+00:00'}
            with patch('score_service.uses_team_strength', return_value=False):
                old = service.fit('football', 'uefa.champions', self.history)
            self.assertNotEqual(old['name'], 'team_strength')
            service.record('football', 'uefa.champions', [game])
            with service.ledger() as connection:
                saved = tuple(connection.execute('SELECT * FROM score_picks').fetchone())
            service._cache.clear()
            self.assertEqual(service.load('football', 'uefa.champions')[1]['version'], old['version'])
            new = service.fit('football', 'uefa.champions', self.history)
            self.assertEqual(new['name'], 'team_strength')
            self.assertNotEqual(new['version'], old['version'])
            service._cache.clear()
            self.assertIsInstance(service.load('football', 'uefa.champions')[0], TeamStrengthModel)
            forecast = service.predict('football', 'uefa.champions', str(game['home']), str(game['away']), day)
            self.assertEqual(forecast['model_name'], 'team_strength')
            self.assertEqual(len(forecast['score']), 2)
            service.record('football', 'uefa.champions', [game])
            with service.ledger() as connection:
                self.assertEqual(tuple(connection.execute('SELECT * FROM score_picks').fetchone()), saved)
                self.assertEqual(connection.execute('SELECT count(*) FROM score_picks').fetchone()[0], 1)

    def test_metrics_do_not_confuse_tolerance_with_exact(self):
        result = metrics([[1, 2], [3, 4]], [[2, 2], [3, 3]], 1)
        self.assertEqual(result['exact_team_accuracy'], .5)
        self.assertEqual(result['within_tolerance_accuracy'], 1)
        self.assertEqual(result['exact_match_accuracy'], 0)
        self.assertFalse(result['exceeds_60_percent_exact'])
        low, high = intervals(np.array([2.4, .3]), np.array([1.1, 1]))
        np.testing.assert_equal(low, [2, 0]); np.testing.assert_equal(high, [3, 1])
        with self.assertRaises(ValueError): metrics([[1, 2]], [[np.nan, 1]], 1)

    def test_nhl_quality_guard_rejects_each_regression_and_invalid_rates(self):
        reference = {'mae': 1.4, 'poisson_deviance': 1.1, 'five_plus_brier': .16,
                     'joint_log_loss': 3.7, 'exact_match_accuracy': .07}
        for key in ('mae', 'poisson_deviance', 'five_plus_brier', 'joint_log_loss'):
            candidate = {**reference, 'exact_match_accuracy': .08, key: reference[key] + .01}
            self.assertFalse(score_quality(candidate, reference)['accepted'])
        self.assertFalse(score_quality({**reference, 'exact_match_accuracy': .06}, reference)['accepted'])
        self.assertTrue(score_quality({**reference, 'mae': 1.3, 'exact_match_accuracy': .08}, reference)['accepted'])
        with self.assertRaises(ValueError):
            score_quality({**reference, 'mae': np.nan}, reference)
        for bad in ([[np.nan, 2]], [[-1, 2]], [[1.5, 2]]):
            with self.assertRaises(ValueError):
                nhl_rate_metrics(bad, [[3., 2.]])
        with self.assertRaises(ValueError):
            nhl_rate_metrics([[3, 2]], [[-1., 2.]])

    def test_nhl_incumbent_is_refitted_and_later_results_cannot_choose_the_model(self):
        from sklearn.dummy import DummyRegressor
        history = self.nhl_history()
        previous = DummyRegressor().fit(np.zeros((1, len(FEATURE_NAMES))), [[99, 88]])
        incumbent = ({'pregame': previous, 'live': None}, {'name': 'previous_dummy'})
        _, report, _, _ = train(history, 'nhl', incumbent=incumbent)
        changed = deepcopy(history)
        for game in changed:
            if score_day(game, 'nhl').isoformat() >= report['test_start']:
                game.update(home_score=20, away_score=10)
        _, after, _, _ = train(changed, 'nhl', incumbent=incumbent)
        self.assertLess(report['validation']['incumbent']['mean_estimate_mae'], 2)
        self.assertEqual(report['validation'], after['validation'])
        self.assertEqual(report['quality_guard'], after['quality_guard'])
        self.assertEqual(report['name'], after['name'])
        self.assertFalse(report['quality_guard']['test_used_for_selection'])
        self.assertNotEqual(report['test'], after['test'])
        np.testing.assert_equal(previous.predict(np.zeros((1, len(FEATURE_NAMES)))), [[99, 88]])

    def test_nhl_report_separates_test_end_from_serving_data_cutoff(self):
        history = self.nhl_history()
        current = {**history[-1], 'game_id': 'current-season', 'season': 20262027,
                   'game_date': '2026-10-10', 'start_time_utc': '2026-10-10T12:00:00+00:00'}
        from update_data import current_season
        with patch('goal_features.current_season', side_effect=lambda day=None: current_season(day) if day else 20262027):
            _, report, predictions, _ = train([*history, current], 'nhl')
        self.assertEqual(report['data_cutoff'], '2026-10-10')
        self.assertEqual(report['test_end'], history[-1]['game_date'])
        self.assertLess(report['validation_end'], report['test_start'])
        self.assertLess(report['test_end'], report['data_cutoff'])
        self.assertNotIn('current-season', [row['game_id'] for row in predictions])

    def test_history_validation_and_exclusions(self):
        with self.assertRaises(ValueError): eligible([match(), {**match(), 'home_score': 20}])
        with self.assertRaises(ValueError): eligible([{**match(), 'home_score': -1}])
        self.assertEqual(len(eligible([match(), {**match(1), 'result_type': 'retired'}])), 1)

    def test_live_clock_updates_integer_scores(self):
        prediction = {'expected': [4., 2.]}
        game = {'home_score': 1, 'away_score': 0, 'period': 1, 'clock': '20:00'}
        start = live_score(game, 'nhl', 'nhl', prediction, [])
        later = live_score({**game, 'period': 3, 'clock': '10:00', 'home_score': 4}, 'nhl', 'nhl', prediction, [])
        self.assertTrue(all(value >= current for value, current in zip(start['score'], [1, 0])))
        self.assertTrue(all(value >= current for value, current in zip(later['score'], [4, 0])))
        self.assertNotEqual(start['score'][0], start['score'][1])
        self.assertTrue(all(type(value) is int for value in later['score']))
        self.assertEqual(later['kind'], 'live')
        self.assertEqual(remaining_fraction({'period': 2, 'clock': "45'+2'"}, 'football', 'eng.1'), 43 / 90)
        self.assertEqual(remaining_fraction({'period': 2, 'clock': "83'"}, 'rugby', '180659'), 0)
        self.assertEqual(remaining_fraction({'period': 4, 'clock': '6:00'}, 'basketball', 'nba'), .125)
        self.assertEqual(remaining_fraction({'period': 4, 'clock': '5:00'}, 'basketball', 'wnba'), .125)
        self.assertAlmostEqual(remaining_fraction({'period': 4, 'clock': '0.8'}, 'basketball', 'nba'), .8 / 2880)
        self.assertEqual(remaining_fraction({'period': 1, 'clock': "45'+3'"}, 'football', 'eng.1'), .5)
        for clock in ('', '99:00', '01:99'):
            with self.assertRaises(ValueError): live_score({**game, 'clock': clock}, 'nhl', 'nhl', prediction, [])
        for ending in ({**game, 'period': 3, 'clock': '00:00'}, {**game, 'period': 4, 'clock': '04:20'}):
            with self.assertRaisesRegex(ValueError, 'confirmed final'):
                live_score(ending, 'nhl', 'nhl', prediction, [])

    def test_learned_live_rates_use_observed_state_and_reject_invalid_outputs(self):
        from unittest.mock import Mock
        model = Mock()
        model.predict.return_value = np.array([[1.5, .5]])
        game = {'home_score': 4, 'away_score': 4, 'period': 3, 'clock': '10:00'}
        prediction = {'expected': [3., 2.], 'prior_rate': [3.5, 2.5]}
        result = live_score(game, 'nhl', 'nhl', prediction, [], model, 'live-version')
        self.assertEqual(model.predict.call_args.args[0], [[4., 4., 600., 0, 3.5, 2.5]])
        self.assertTrue(all(value >= 4 for value in result['score']))
        self.assertNotEqual(*result['score'])
        model.predict.return_value = np.array([[np.nan, 1.]])
        with self.assertRaisesRegex(RuntimeError, 'invalid remaining goals'):
            live_score(game, 'nhl', 'nhl', prediction, [], model, 'live-version')

    def test_live_sets_are_compatible_with_current_score(self):
        history = [{'home_score': 2, 'away_score': 0}, {'home_score': 2, 'away_score': 1},
                   {'home_score': 1, 'away_score': 2}, {'home_score': 3, 'away_score': 2}]
        prediction = {'expected': [1.8, 1.2]}
        game = {'home_score': 1, 'away_score': 1, 'best_of': 3}
        self.assertEqual(live_score(game, 'tennis', 'atp', prediction, history)['score'], [2, 1])
        with self.assertRaisesRegex(ValueError, 'winning set score'):
            live_score({**game, 'home_score': 2}, 'tennis', 'atp', prediction, history)
        with self.assertRaises(ValueError):
            live_score({**game, 'home_score': 4}, 'tennis', 'atp', prediction, history)

    def test_set_formats_are_required_and_live_start_uses_the_pregame_decoder(self):
        expected = [[.8, 1.6], [2.8, 1.6]]
        scores = final_scores(expected, 'tennis', best_of=[3, 5])
        self.assertEqual(scores.max(axis=1).tolist(), [2, 3])
        for best_of, rates in ((3, expected[0]), (5, expected[1])):
            pregame = final_scores([rates], 'tennis', best_of=best_of)[0].tolist()
            live = live_score({'home_score': 0, 'away_score': 0, 'best_of': best_of}, 'tennis', 'atp',
                              {'expected': rates}, [])
            self.assertEqual(live['score'], pregame)
        for best_of in (None, True, 7, '3', 3.0):
            with self.assertRaisesRegex(ValueError, 'verified best-of'):
                final_scores([[1., 2.]], 'tennis', best_of=best_of)
        with self.assertRaisesRegex(RuntimeError, 'verified best-of'):
            train(self.history, 'tennis')

    def test_set_evaluation_uses_each_fixtures_verified_format(self):
        history = [{**match(i, 'tennis'), 'best_of': 3 if i % 3 else 5,
                    'home_score': 2 if i % 3 else 3, 'away_score': i % 2} for i in range(512)]
        _, report, rows, _ = train(history, 'tennis')
        self.assertEqual(report['excluded_unknown_format_games'], 0)
        for row in rows:
            self.assertEqual(max(row['score']), history[int(row['game_id'])]['best_of'] // 2 + 1)

    def test_board_hides_unverified_legacy_tennis_pick_without_rewriting_it(self):
        from unittest.mock import Mock
        now = datetime.now(timezone.utc)
        start = (now + timedelta(hours=1)).isoformat()
        payload = {'home': 'a', 'away': 'b', 'date': start[:10], 'score': [3, 2],
                   'expected': [2.8, 2.1], 'samples': {'home': 35, 'away': 35}, 'model_version': 'legacy'}
        with TemporaryDirectory() as root:
            hub = Mock(); service = GoalPrediction(hub=hub, root=root)
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                    ('tennis', 'atp', 'old', now.isoformat(), start, json.dumps(payload)))
            game = {'game_id': 'old', 'home': 'a', 'away': 'b', 'state': 'FUT', 'start_time_utc': start}
            for best_of, message in ((None, 'verified best-of'), (3, 'saved forecast did not verify')):
                hub.board.return_value = [{**game, 'best_of': best_of}], False
                shown = service.board('tennis', 'atp', start[:10])['games'][0]
                self.assertIsNone(shown['score_prediction'])
                self.assertIn(message, shown['score_error'])
            with service.ledger() as connection:
                self.assertEqual(json.loads(connection.execute('SELECT payload FROM score_picks').fetchone()[0]), payload)

    def test_live_model_attribution_preserves_both_contributing_releases(self):
        from unittest.mock import Mock
        game = {'home_score': 1, 'away_score': 0, 'period': 2, 'clock': '10:00'}
        prediction = {'expected': [3., 2.], 'model_version': 'pregame-A'}
        learned = Mock(); learned.predict.return_value = np.array([[1., 1.]])
        result = live_score(game, 'nhl', 'nhl', prediction, [], learned, 'live-B')
        self.assertEqual(result['model_version'], 'live-B')
        self.assertEqual(result['pregame_model_version'], 'pregame-A')
        self.assertEqual(result['live_model_version'], 'live-B')
        fallback = live_score(game, 'nhl', 'nhl', prediction, [])
        self.assertEqual(fallback['model_version'], 'pregame-A')
        self.assertIsNone(fallback['live_model_version'])
        with self.assertRaisesRegex(ValueError, 'own release version'):
            live_score(game, 'nhl', 'nhl', prediction, [], learned)
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root); service.load = Mock(return_value=None)
            with service.ledger() as connection:
                for index, pregame in enumerate(('pregame-A', 'pregame-C')):
                    payload = {**result, 'pregame_model_version': pregame}
                    connection.execute('INSERT INTO score_live VALUES (?,?,?,?,?,?,?)',
                        ('nhl', 'nhl', str(index), datetime.now(timezone.utc).isoformat(),
                         datetime.now(timezone.utc).isoformat(), json.dumps(payload), json.dumps(result['score'])))
            self.assertEqual(len(service.performance('nhl', 'nhl')['live_models']), 2)

    def test_board_withholds_unvalidated_live_model_and_preserves_older_pregame_record(self):
        from unittest.mock import Mock
        now = datetime.now(timezone.utc); start = (now-timedelta(hours=1)).isoformat()
        prediction = {'home': 'a', 'away': 'b', 'date': start[:10], 'expected': [3., 2.], 'score': [3, 2],
                      'model_version': 'a'*32, 'samples': {'home': 35, 'away': 35}}
        game = {'game_id': 'active', 'home': 'a', 'away': 'b', 'state': 'LIVE', 'game_type': 'Regular season',
                'start_time_utc': start, 'home_score': 1, 'away_score': 0, 'period': 2, 'clock': '10:00'}
        with TemporaryDirectory() as root:
            predictor = Mock(); predictor.fixtures_with_freshness.return_value = [game], False
            service = GoalPrediction(nhl_predictor=lambda: predictor, root=root)
            learned = Mock(); learned.predict.return_value = np.array([[1., 1.]])
            service.load = Mock(return_value=({'live': learned}, {'version': 'b'*32}, [], None))
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                    ('nhl', 'nhl', 'active', (now-timedelta(hours=2)).isoformat(), start, json.dumps(prediction)))
            shown = service.board('nhl', 'nhl', start[:10])['games'][0]
            self.assertIsNone(shown['score_prediction'])
            self.assertIn('withheld',shown['score_error'])
            learned.predict.assert_not_called()
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT count(*) FROM score_live').fetchone()[0],0)
                self.assertEqual(json.loads(connection.execute('SELECT payload FROM score_picks').fetchone()[0]), prediction)

    def test_live_snapshot_bytes_invalidate_fit_cache_and_are_archived(self):
        import gzip, hashlib
        from unittest.mock import Mock
        from goal_prediction import model_policy
        with TemporaryDirectory() as root, patch('goal_prediction.PROJECT_DIR', Path(root)):
            path = Path(root) / 'data/live/snapshots.csv'; path.parent.mkdir(parents=True)
            path.write_bytes(b'first snapshot')
            service = GoalPrediction(root=Path(root) / 'goals')
            report = {'policy': model_policy('nhl'), 'sport': 'nhl', 'minimum_samples': 30}
            with patch('goal_prediction.train', side_effect=lambda games, sport, snapshots, incumbent=None:
                       (None, dict(report), [], games)) as trainer:
                first = service.fit('nhl', 'nhl', self.history)
                self.assertEqual(trainer.call_args.args[2], b'first snapshot')
                self.assertEqual(service.fit('nhl', 'nhl', self.history)['version'], first['version'])
                self.assertEqual(trainer.call_count, 1)
                path.write_bytes(b'second snapshot')
                second = service.fit('nhl', 'nhl', self.history)
                self.assertNotEqual(second['version'], first['version'])
                self.assertEqual(trainer.call_args.args[2], b'second snapshot')
                self.assertEqual(second['live_snapshot_sha256'], hashlib.sha256(b'second snapshot').hexdigest())
                archive = Path(root) / 'goals/nhl/nhl/releases' / second['version'] / 'live-snapshots.csv.gz'
                self.assertEqual(gzip.decompress(archive.read_bytes()), b'second snapshot')

    def test_real_fixture_board_and_separate_live_performance(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            hub = Mock()
            service = GoalPrediction(hub=hub, root=root)
            service.fit('football', 'eng.1', self.history)
            now = datetime.now(timezone.utc)
            game = {**match(), 'game_id': 'playing', 'state': 'LIVE', 'home_score': 1, 'away_score': 0,
                    'start_time_utc': (now - timedelta(minutes=30)).isoformat(), 'game_date': now.date().isoformat(),
                    'clock': "30'", 'period': 1}
            hub.board.return_value = [game], False
            data = service.board('football', 'eng.1', now.date().isoformat())
            prediction = data['games'][0]['score_prediction']
            self.assertEqual(prediction['kind'], 'live')
            self.assertNotIn('expected', prediction)
            self.assertNotIn('interval_low', prediction)
            self.assertTrue(all(type(value) is int for value in prediction['score']))
            self.assertEqual(service.performance('football', 'eng.1')['prospective']['recorded'], 0)
            with service.ledger() as connection:
                before = connection.execute('SELECT payload FROM score_live').fetchone()[0]
            hub.board.return_value = [{**game, 'home_score': 5, 'clock': "70'", 'period': 2}], False
            later = service.board('football', 'eng.1', now.date().isoformat())
            self.assertGreaterEqual(later['games'][0]['score_prediction']['score'][0], 5)
            with service.ledger() as connection:
                self.assertEqual(before, connection.execute('SELECT payload FROM score_live').fetchone()[0])
            hub.board.return_value = [{**game, 'state': 'OFF', 'home_score': 5, 'away_score': 1}], False
            final = service.board('football', 'eng.1', now.date().isoformat())
            self.assertIsNone(final['games'][0]['score_prediction'])
            self.assertEqual(service.performance('football', 'eng.1')['live']['settled'], 1)

    def test_nhl_probability_display_uses_frozen_rates_without_rewriting_the_pick(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            predictor = Mock()
            service = GoalPrediction(nhl_predictor=lambda: predictor, root=root)
            now = datetime.now(timezone.utc)
            start = now + timedelta(hours=4)
            game = {**match(), 'game_id': 'nhl-probability', 'state': 'FUT', 'game_type': 'Regular season',
                    'start_time_utc': start.isoformat(), 'game_date': score_day({'start_time_utc':start.isoformat()}, 'nhl').isoformat()}
            saved = {'home': game['home'], 'away': game['away'], 'score': [3, 2], 'expected': [3.2, 2.9],
                     'samples': {'home': 35, 'away': 35}, 'date': start.date().isoformat(), 'kind': 'pregame'}
            service.record = Mock()
            with service.ledger() as connection:
                payload = json.dumps(saved)
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                    ('nhl', 'nhl', game['game_id'], now.isoformat(), start.isoformat(), payload))
            predictor.fixtures_with_freshness.return_value = [game], False
            board = service.board('nhl', 'nhl', start.date().isoformat())
            result = board['games'][0]['score_prediction']
            self.assertIsNone(result)
            self.assertIn('telemetry',board['games'][0]['score_error'])
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT payload FROM score_picks').fetchone()[0], payload)

    def test_goal_count_tracking_is_frozen_and_grades_separately_with_overall_accuracy(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root); service.load = Mock(return_value=None)
            now = datetime.now(timezone.utc); start = now + timedelta(days=1)
            def game(identity, offset=0):
                moment = start + timedelta(days=offset)
                return {**match(), 'game_id':str(identity),'home':'a','away':'b','state':'FUT',
                    'start_time_utc':moment.isoformat(),'game_date':score_day({'start_time_utc':moment.isoformat()},'nhl').isoformat()}
            def forecast(fixture):
                return {'home':'a','away':'b','date':fixture['start_time_utc'][:10],
                    'feature_date':fixture['game_date'],'score':[3,2],'goal_count_estimate':[4,2],
                    'model_version':'a'*32,'samples':{'home':35,'away':35},'unit':'goals'}
            first=game(1); prediction=forecast(first)
            saved=service.record_goal_count(first,prediction)
            self.assertEqual(saved['score'],[4,2])
            self.assertEqual(service.record_goal_count(first,{**prediction,'goal_count_estimate':[6,1]}),saved)
            with service.ledger() as connection:
                original=json.dumps(prediction)
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                    ('nhl','nhl','1',now.isoformat(),first['start_time_utc'],original))
            second=game(2); pending=game(3,1); excluded=game(4)
            for fixture in (second,pending,excluded):service.record_goal_count(fixture,forecast(fixture))
            service.record('nhl','nhl',[{**first,'state':'OFF','home_score':4,'away_score':2},
                {**second,'state':'OFF','home_score':2,'away_score':1},{**excluded,'state':'CANCELLED'}])
            result=service.performance('nhl','nhl',first['game_date'])
            self.assertEqual(result['goal_count']['overall_summary'],{'recorded':4,'correct':1,'missed':1,'pending':1,'excluded':1,'accuracy':.5})
            self.assertEqual(result['goal_count']['summary']['recorded'],3)
            self.assertEqual(result['goal_count']['summary']['pending'],0)
            self.assertEqual(result['overall_summary']['missed'],1)
            self.assertEqual(result['goal_count']['recent'][0]['score'],[4,2])
            with service.ledger() as connection:
                self.assertEqual(connection.execute('SELECT payload FROM score_picks').fetchone()[0],original)
                self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0],4)
            empty=service.performance('nhl','nhl',pending['game_date'])['goal_count']['summary']
            self.assertIsNone(empty['accuracy']); self.assertEqual(empty['pending'],1)
            with self.assertRaisesRegex(ValueError,'settled or excluded'):
                service.record_goal_count(excluded,forecast(excluded))
            self.assertIsNone(service.record_goal_count({**first,'start_time_utc':(now-timedelta(seconds=1)).isoformat()},prediction))
            with self.assertRaises(ValueError):service.record_goal_count(game(5),{**prediction,'goal_count_estimate':[4.5,2]})

    def test_goal_count_performance_excludes_pre_start_games_without_deleting_them(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root); service.load = Mock(return_value=None)
            with service.ledger() as connection:
                for identity,start,actual in (('old','2026-11-02T00:00:00+00:00','[4,2]'),
                                              ('new','2026-11-03T00:00:00+00:00',None)):
                    payload={'home':'a','away':'b','date':start[:10],'score':[4,2], 'model_version':'a'*32}
                    connection.execute('INSERT INTO score_horizons VALUES (?,?,?,?,?,?,?,?,?)',
                        ('nhl','nhl',identity,'goal_count_first','2026-11-01T00:00:00+00:00',start,'a'*64,json.dumps(payload),actual))
            data=service.performance('nhl','nhl','2026-11-01')['goal_count']
            self.assertEqual(data['tracking_start'],'2026-11-02')
            self.assertEqual(data['overall_summary']['recorded'],1)
            self.assertEqual(data['overall_summary']['correct'],0)
            self.assertEqual(data['summary']['recorded'],0)
            self.assertEqual([day['date'] for day in data['days']],['2026-11-02'])
            with service.ledger() as connection:self.assertEqual(connection.execute('SELECT count(*) FROM score_horizons').fetchone()[0],2)

    def test_stale_board_never_captures_or_predicts(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            hub = Mock()
            service = GoalPrediction(hub=hub, root=root)
            game = {**match(), 'state': 'LIVE', 'clock': "60'", 'period': 2}
            hub.board.return_value = [game], True
            data = service.board('football', 'eng.1', datetime.now(timezone.utc).date().isoformat())
            self.assertTrue(data['feed_stale'])
            self.assertIsNone(data['games'][0]['score_prediction'])
            self.assertIn('Feed delayed', data['games'][0]['score_error'])
            self.assertEqual(service.performance('football', 'eng.1')['live']['recorded'], 0)

    def test_strict_exact_board_freezes_new_cohort_and_never_falls_back_to_legacy(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            now=datetime.now(timezone.utc); start=now+timedelta(hours=4)
            predictor=Mock(); service=GoalPrediction(nhl_predictor=lambda:predictor,root=root)
            game={**match(),'game_id':'strict','state':'FUT','game_type':'Regular season',
                  'start_time_utc':start.isoformat(),'time_confirmed':True}
            saved={'home':game['home'],'away':game['away'],'score':[3,2],
                   'expected':[3.2,2.9],'date':start.date().isoformat(),'kind':'pregame'}
            payload=json.dumps(saved)
            with service.ledger() as c:
                c.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                          ('nhl','nhl',game['game_id'],now.isoformat(),start.isoformat(),payload))
            fresh={**saved,'score':[4,2],'model_version':'a'*32,'telemetry_sources':{},
                   'feature_date':now.date().isoformat(),'exact_match_probability':.08,'expected_goal_error':1.3}
            service.record=Mock();service.predict=Mock(return_value=fresh)
            service.exact_engine().telemetry.preflight=Mock(return_value={'passed':True,'sources':{}})
            predictor.fixtures_with_freshness.return_value=[game],False
            shown=service.board('nhl','nhl',start.date().isoformat())['games'][0]
            self.assertEqual(shown['score_prediction']['score'],[4,2])
            service.predict.return_value={**fresh,'score':[5,2]}
            service.board('nhl','nhl',start.date().isoformat())
            with service.ledger() as c:
                self.assertEqual(json.loads(c.execute('SELECT payload FROM score_horizons').fetchone()[0])['score'],[4,2])
                self.assertEqual(c.execute('SELECT payload FROM score_picks').fetchone()[0],payload)
            service.predict.side_effect=ValueError('Critical telemetry missing')
            blocked=service.board('nhl','nhl',start.date().isoformat())['games'][0]
            self.assertIsNone(blocked['score_prediction']);self.assertIn('Critical telemetry',blocked['score_error'])
            service.predict.reset_mock();predictor.fixtures_with_freshness.return_value=[game],True
            stale=service.board('nhl','nhl',start.date().isoformat())['games'][0]
            self.assertIsNone(stale['score_prediction']);service.predict.assert_not_called()
            predictor.fixtures_with_freshness.return_value=[game],False
            service.predict.side_effect=None;service.predict.return_value=fresh
            service.exact_engine().telemetry.preflight.return_value={'passed':False,'sources':{}}
            changed=service.board('nhl','nhl',start.date().isoformat())['games'][0]
            self.assertIsNone(changed['score_prediction']);self.assertIn('write lock',changed['score_error'])

    def test_pregame_board_exposes_original_capture_time_and_keeps_forecast_fixed(self):
        from unittest.mock import Mock
        with TemporaryDirectory() as root:
            hub = Mock()
            service = GoalPrediction(hub=hub, root=root)
            service.fit('football', 'eng.1', self.history)
            day = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
            game = {**match(), 'state': 'FUT', 'game_id': 'pregame', 'start_time_utc': day + 'T18:00:00+00:00'}
            hub.board.return_value = [game], False
            before = service.board('football', 'eng.1', day)['games'][0]['score_prediction']
            self.assertEqual(before['kind'], 'pregame')
            self.assertLess(datetime.fromisoformat(before['captured_at']), datetime.fromisoformat(game['start_time_utc']))
            with patch.object(service, 'predict', side_effect=AssertionError('Frozen pregame forecast must not be regenerated')):
                after = service.board('football', 'eng.1', day)['games'][0]['score_prediction']
            self.assertEqual(before, after)

    def test_nhl_fixture_freshness_rejects_cached_fallback(self):
        import threading
        from unittest.mock import Mock
        predictor = app.Predictor.__new__(app.Predictor)
        predictor._cache_lock = threading.Lock()
        predictor.fixtures = Mock(return_value=[])
        predictor._feed_lock = app.defaultdict(threading.RLock)
        predictor._fixture_cache = {('2026-10-26', True): (90, [])}
        with patch.object(app.time, 'monotonic', return_value=100):
            self.assertFalse(predictor.fixtures_with_freshness('2026-10-26')[1])
            predictor._fixture_cache[('2026-10-26', True)] = (70, [])
            self.assertTrue(predictor.fixtures_with_freshness('2026-10-26')[1])

    def test_release_prediction_frozen_capture_and_corrections(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            report = service.fit('football', 'eng.1', self.history)
            self.assertEqual(service.fit('football', 'eng.1', self.history)['version'], report['version'])
            day = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
            game = {**match(), 'game_id': 'future', 'state': 'FUT', 'start_time_utc': day + 'T12:00:00+00:00', 'game_date': day}
            prediction = service.predict('football', 'eng.1', game['home'], game['away'], day)
            self.assertEqual(prediction['samples'], {'home': 35, 'away': 35})
            self.assertEqual(prediction['baseline_policy'], 'prior_attack_defence_legal_v1')
            self.assertEqual(len(prediction['baseline_score']), 2)
            service.record('football', 'eng.1', [game]); service.record('football', 'eng.1', [game])
            before = service.performance('football', 'eng.1')
            self.assertEqual(before['prospective']['recorded'], 1)
            with patch.object(service, 'predict', side_effect=AssertionError('Cannot recalculate a frozen pick')):
                service.record('football', 'eng.1', [{**game, 'state': 'OFF', 'home_score': 3, 'away_score': 2},
                    {**game, 'game_id': 'no-pregame', 'state': 'OFF'}])
            after = service.performance('football', 'eng.1')
            self.assertEqual(after['prospective']['settled'], 1)
            self.assertEqual(before['recent'][0]['expected'], after['recent'][0]['expected'])
            self.assertEqual(before['recent'][0]['captured_at'], after['recent'][0]['captured_at'])
            service.record('football', 'eng.1', [{**game, 'state': 'OFF', 'model_eligible': False}])
            self.assertEqual(service.performance('football', 'eng.1')['prospective']['excluded'], 1)
            with self.assertRaises(ValueError): service.predict('football', 'eng.1', game['home'], game['home'], day)
            with self.assertRaises(ValueError): service.predict('football', 'eng.1', game['home'], game['away'], '2024-01-01')
            artifact = Path(root) / 'football/eng.1/releases' / report['version'] / 'model.joblib'
            artifact.write_bytes(b'corrupt')
            with self.assertRaisesRegex(RuntimeError, 'integrity'):
                GoalPrediction(root=root).load('football', 'eng.1')

    def test_pages_and_authenticated_api(self):
        with TemporaryDirectory() as root:
            goals = GoalPrediction(root=root)
            goals.fit('football', 'eng.1', self.history)
            server = SimpleNamespace(server_port=8000, goals=goals, rate_limited=lambda _: False)
            environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': '/api/goals', 'HTTP_HOST': '127.0.0.1:8000',
                       'wsgi.input': BytesIO(), 'QUERY_STRING': 'sport=football&competition=eng.1&action=performance'}
            with patch.object(WSGIHandler, '_user', return_value={'id': 'test'}):
                response = WSGIHandler(environ, server)
                self.assertTrue(response.status.startswith('200'), response.body)
                self.assertEqual(json.loads(response.body)['report']['sport'], 'football')
                response = WSGIHandler({**environ, 'QUERY_STRING': environ['QUERY_STRING'] + '&date=2026-10-26'}, server)
                self.assertTrue(response.status.startswith('200'), response.body)
                self.assertEqual(json.loads(response.body)['date'], '2026-10-26')
                response = WSGIHandler({**environ, 'QUERY_STRING': environ['QUERY_STRING'] + '&action=status'}, server)
                self.assertTrue(response.status.startswith('400'))
                response = WSGIHandler({**environ, 'QUERY_STRING': 'sport=football&competition=nba'}, server)
                self.assertTrue(response.status.startswith('400'))
            with patch.object(WSGIHandler, '_user', return_value=None):
                self.assertTrue(WSGIHandler(environ, server).status.startswith('401'))
        for sport in SPORTS:
            for route in ('/goal-prediction', '/goal-performance'):
                html = app.render_page(route, sport)
                # NHL goal routes intentionally use the permanent fixed-model client when configured.
                fixed = sport == 'nhl' and (app.PROJECT_DIR/'data/goals/fixed-pair.json').is_file()
                self.assertIn('/fixed-goals.js?v=1' if fixed else '/goal-app.js?v=19', html)
                self.assertNotIn('id="goal-form"', html)
                self.assertNotIn('<script src="/app.js', html)
                self.assertNotIn('<script src="/sport-app.js', html)
                if sport != 'nhl': self.assertIn('href="/goal-prediction?sport=' + sport, html)

    def test_performance_day_team_metadata_and_exact_match_results(self):
        from zoneinfo import ZoneInfo
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            service.fit('nhl', 'nhl', self.nhl_history())
            tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).date().isoformat()
            start = tomorrow + 'T00:30:00+00:00'
            game = {**match(), 'game_id': 'late-game', 'state': 'FUT', 'start_time_utc': start, 'game_date': tomorrow}
            prediction = service._predict_reference('nhl', 'nhl', game['home'], game['away'], tomorrow)
            with patch.object(service,'predict',return_value=prediction):
                service.record('nhl', 'nhl', [game])
            service.record('nhl', 'nhl', [{**game, 'state': 'OFF', 'home_score': prediction['score'][0], 'away_score': prediction['score'][1]}])
            nhl_day = datetime.fromisoformat(start).astimezone(ZoneInfo('America/New_York')).date().isoformat()
            data = service.performance('nhl', 'nhl', nhl_day)
            self.assertEqual(data['summary']['correct'], 1)
            self.assertEqual(data['summary']['accuracy'], 1)
            self.assertEqual(data['recent'][0]['start_time_utc'], start)
            self.assertEqual(data['recent'][0]['game_day'], nhl_day)
            self.assertEqual(data['recent'][0]['result'], 'correct')
            self.assertEqual(service.performance('nhl', 'nhl', tomorrow)['summary']['recorded'], 0)

    def test_minimum_history_is_required_for_training_and_new_forecasts(self):
        with self.assertRaisesRegex(RuntimeError, '30 prior matches'):
            train([match(index) for index in range(160)], 'football')
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            history = self.history + [{**match(512), 'home': 'new', 'home_name': 'New participant'}]
            report = service.fit('football', 'eng.1', history)
            self.assertGreater(report['excluded_low_history_games'], 0)
            self.assertEqual(report['minimum_samples'], 30)
            with self.assertRaisesRegex(ValueError, 'at least 30'):
                service.predict('football', 'eng.1', 'new', '3', datetime.now(timezone.utc).date().isoformat())

    def test_legal_score_decoder_and_modern_nhl_target_validation(self):
        scores = final_scores([[3., 3.], [0., 0.], [4., 1.]], 'nhl')
        self.assertTrue((scores[:, 0] != scores[:, 1]).all())
        current = final_scores([[1., 1.]], 'nhl', current=[4, 4])[0]
        self.assertTrue((current >= [4, 4]).all())
        self.assertNotEqual(*current)
        with self.assertRaisesRegex(ValueError, 'cannot be tied'):
            train(self.history, 'nhl')

    def test_nhl_training_and_score_decoder_allow_more_than_three_goals(self):
        scores = final_scores([[4.6, 2.2], [6.8, 3.4], [9.2, 4.4]], 'nhl')
        np.testing.assert_equal(scores, [[4, 2], [6, 3], [9, 4]])
        history = [{**game, 'home_score': 8, 'away_score': 4} for game in self.nhl_history()]
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            report = service.fit('nhl', 'nhl', history)
            prediction = service._predict_reference('nhl', 'nhl', history[-1]['home'], history[-1]['away'],
                                         datetime.now(timezone.utc).date().isoformat())
            self.assertGreaterEqual(max(prediction['score']), 7)
            self.assertNotEqual(*prediction['score'])
            self.assertEqual(report['minimum_samples'], 30)

    def test_history_noon_dates_never_replace_real_capture_timing(self):
        payload = {'home': 'a', 'away': 'b', 'date': '2026-10-27', 'score': [3, 2],
                   'expected': [3., 2.], 'samples': {'home': 35, 'away': 35}}
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)',
                    ('nhl', 'nhl', 'test', '2026-10-26T23:00:00+00:00', '2026-10-27T00:30:00+00:00', json.dumps(payload)))
                connection.execute('INSERT INTO score_live VALUES (?,?,?,?,?,?,NULL)',
                    ('nhl', 'nhl', 'test', '2026-10-27T01:00:00+00:00', '2026-10-27T00:30:00+00:00', json.dumps(payload)))
            service.record('nhl', 'nhl', [{'game_id': 'test', 'home': 'a', 'away': 'b', 'state': 'OFF',
                'start_time_utc': '2026-10-26T12:00:00+00:00', 'game_date': '2026-10-26',
                'history_only': True, 'home_score': 3, 'away_score': 2}])
            with service.ledger() as connection:
                for table in ('score_picks', 'score_live'):
                    saved = connection.execute('SELECT * FROM ' + table).fetchone()
                    self.assertEqual(json.loads(saved['actual']), [3, 2])
                    self.assertEqual(saved['payload'], json.dumps(payload))
                    self.assertEqual(saved['start_time'], '2026-10-27T00:30:00+00:00')

    def test_new_model_refreshes_only_unstarted_legacy_picks_with_revision(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            service.fit('football', 'eng.1', self.history)
            day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
            game = {**match(), 'game_id': 'legacy', 'state': 'FUT', 'start_time_utc': day + 'T12:00:00+00:00'}
            old = {**service.predict('football', 'eng.1', game['home'], game['away'], day),
                   'samples': {'home': 10, 'away': 10}, 'window': 10}
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)', ('football', 'eng.1', 'legacy',
                    datetime.now(timezone.utc).isoformat(), game['start_time_utc'], json.dumps(old)))
            service.record('football', 'eng.1', [game])
            with service.ledger() as connection:
                saved = json.loads(connection.execute('SELECT payload FROM score_picks').fetchone()[0])
                archived = json.loads(connection.execute('SELECT payload FROM score_pick_revisions').fetchone()[0])
            self.assertEqual(saved['samples'], {'home': 35, 'away': 35})
            self.assertEqual(archived, old)

    def test_legacy_upgrade_preserves_settled_picks(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            day = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
            game = {**match(), 'game_id': 'settled', 'state': 'FUT', 'start_time_utc': day + 'T12:00:00+00:00'}
            payload = json.dumps({'home': game['home'], 'away': game['away'], 'date': day,
                                  'samples': {'home': 10, 'away': 10}, 'score': [3, 3]})
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,?)', ('football', 'eng.1', 'settled',
                    datetime.now(timezone.utc).isoformat(), game['start_time_utc'], payload, '[2, 1]'))
            with patch.object(service, 'predict', side_effect=AssertionError('Settled picks must stay frozen')):
                service.record('football', 'eng.1', [game])
            with service.ledger() as connection:
                saved = connection.execute('SELECT payload,actual FROM score_picks').fetchone()
                self.assertEqual(tuple(saved), (payload, '[2, 1]'))
                self.assertEqual(connection.execute('SELECT count(*) FROM score_pick_revisions').fetchone()[0], 0)

    def test_legacy_upgrade_preserves_originally_started_picks_after_rescheduling(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            now = datetime.now(timezone.utc)
            original_start = (now - timedelta(minutes=10)).isoformat()
            new_start = (now + timedelta(hours=1)).isoformat()
            game = {**match(), 'game_id': 'rescheduled', 'state': 'FUT', 'start_time_utc': new_start}
            payload = json.dumps({'home': game['home'], 'away': game['away'], 'date': new_start[:10],
                                  'samples': {'home': 10, 'away': 10}, 'score': [3, 3]})
            with service.ledger() as connection:
                connection.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,NULL)', ('tennis', 'atp', 'rescheduled',
                    (now - timedelta(hours=1)).isoformat(), original_start, payload))
            with patch.object(service, 'predict', side_effect=AssertionError('Originally started picks must stay frozen')):
                service.record('tennis', 'atp', [game])
            with service.ledger() as connection:
                saved = connection.execute('SELECT payload,start_time FROM score_picks').fetchone()
                self.assertEqual(tuple(saved), (payload, original_start))
                self.assertEqual(connection.execute('SELECT count(*) FROM score_pick_revisions').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
