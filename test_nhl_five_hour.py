"""Prospective timing, immutable capture, pinned inputs and verified settlement."""
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase, main
from unittest.mock import Mock, patch

import joblib

from goal_prediction import GoalPrediction, model_policy
from nhl_five_hour import TRIAL_FILE, declare, forecast, load_protocol, observe, poll, progress

NOW = datetime(2026, 11, 5, 18, tzinfo=timezone.utc)
RELEASE = 'a' * 32


class Clock(datetime):
    value = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.value.astimezone(tz)


class FiveHourChecks(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = {'game_id': 2026020200, 'season': 20262027, 'game_type': 'Regular season',
                     'game_date': '2026-11-05', 'start_time_utc': (NOW + timedelta(hours=5, minutes=1)).isoformat(),
                     'state': 'FUT', 'time_confirmed': True, 'model_eligible': True,
                     'home': 'BOS', 'away': 'VGK', 'home_name': 'Boston', 'away_name': 'Vegas',
                     'home_score': 0, 'away_score': 0}
        self.provider = Mock()
        self.provider.fixtures_with_freshness.return_value = ([self.game], False)
        self.service = GoalPrediction(root=self.root, nhl_predictor=lambda: self.provider)
        directory = self.service.directory('nhl', 'nhl') / 'releases' / RELEASE
        directory.mkdir(parents=True)
        self.directory = directory
        history = [{**self.game, 'game_id': i, 'state': 'OFF', 'home_score': 3, 'away_score': 2,
                    'start_time_utc': (NOW - timedelta(days=40-i)).isoformat(),
                    'game_date': (NOW - timedelta(days=40-i)).date().isoformat()} for i in range(40)]
        joblib.dump(None, directory / 'model.joblib')
        (directory / 'history.json.gz').write_bytes(gzip.compress(json.dumps(history).encode()))
        report = {'version': RELEASE, 'sport': 'nhl', 'competition': 'nhl', 'policy': model_policy('nhl'),
                  'name': 'reference', 'training_source': 'official_nhl_api_json', 'data_cutoff': '2026-11-04',
                  'artifact_sha256': hashlib.sha256((directory / 'model.joblib').read_bytes()).hexdigest(),
                  'history_sha256': hashlib.sha256((directory / 'history.json.gz').read_bytes()).hexdigest()}
        (directory / 'report.json').write_text(json.dumps(report))
        Clock.value = NOW
        clock = patch('nhl_five_hour.datetime', Clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.protocol = declare(self.service, RELEASE)

    def result(self):
        return progress(self.service)

    def test_opt_in_and_protocol_are_immutable(self):
        with TemporaryDirectory() as root:
            service = GoalPrediction(root=root)
            observe(service, [self.game])
            self.assertEqual(progress(service), {'state': 'not_enabled'})
            self.assertFalse((Path(root) / 'predictions.sqlite3').exists())
        with self.assertRaisesRegex(ValueError, 'already declared'):
            declare(self.service, RELEASE)
        path = self.root / TRIAL_FILE
        path.write_text(path.read_text() + ' ')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            load_protocol(self.root)

    def test_window_boundaries_no_early_or_late_capture(self):
        for seconds, captured in ((121, False), (120, True), (1, True), (0, True), (-1, False)):
            with self.subTest(seconds=seconds):
                game = {**self.game, 'game_id': seconds + 1000,
                        'start_time_utc': (NOW + timedelta(hours=5, seconds=max(1, seconds))).isoformat()}
                # A deadline before declaration is ineligible; advance time to test late capture instead.
                Clock.value = NOW if seconds >= 0 else NOW + timedelta(seconds=2)
                self.provider.fixtures_with_freshness.return_value = ([game], False)
                if seconds == 0:
                    Clock.value = NOW + timedelta(seconds=1)
                observe(self.service, [game])
                records = {r['game_id']: r for r in self.result()['records']}
                self.assertEqual(bool(records[game['game_id']].get('score')), captured)
        Clock.value = NOW
        outside = {**self.game, 'game_id': 9000, 'start_time_utc': (NOW + timedelta(days=3, hours=5)).isoformat()}
        observe(self.service, [outside])
        self.assertNotIn(9000, [r['game_id'] for r in self.result()['records']])

    def test_inference_crossing_deadline_is_never_saved(self):
        real = forecast
        def slow(*args):
            value = real(*args)
            Clock.value = NOW + timedelta(minutes=2)
            return value
        with patch('nhl_five_hour.forecast', side_effect=slow):
            observe(self.service, [self.game])
        self.assertEqual(self.result()['summary']['captured'], 0)
        self.assertEqual(self.result()['records'][0]['result'], 'missed_deadline')

    def test_lock_wait_crossing_deadline_is_never_saved(self):
        real = self.provider.fixtures_with_freshness
        calls = []
        def refresh(day):
            calls.append(day)
            if len(calls) == 2:
                Clock.value = NOW + timedelta(minutes=2)
            return [self.game], False
        real.side_effect = refresh
        observe(self.service, [self.game])
        self.assertEqual(self.result()['summary']['captured'], 0)

    def test_first_capture_is_immutable_under_concurrency_and_retries(self):
        failures = []
        def run():
            try:
                observe(self.service, [self.game])
            except Exception as exc:
                failures.append(exc)
        workers = [threading.Thread(target=run) for _ in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(failures, [])
        first = self.result()['records'][0]
        with patch('nhl_five_hour.forecast', side_effect=AssertionError('must not infer again')):
            observe(self.service, [self.game])
        self.assertEqual(first, self.result()['records'][0])
        self.assertEqual(self.result()['summary']['captured'], 1)

    def test_model_and_history_stay_pinned_when_active_release_changes(self):
        (self.directory.parent.parent / 'active.json').write_text('{"release":"different"}')
        observe(self.service, [self.game])
        self.assertEqual(self.result()['records'][0]['model_version'], RELEASE)
        self.assertEqual(self.result()['records'][0]['data_cutoff'], '2026-11-04')

    def test_source_or_artifact_change_suspends_capture_even_with_warm_cache(self):
        with patch('nhl_five_hour.fingerprints', return_value={}):
            observe(self.service, [self.game])
        self.assertEqual(self.result()['records'][0]['result'], 'inference_failure')
        self.assertIn('source changed', self.result()['records'][0]['reason'])
        (self.directory / 'model.joblib').write_bytes(b'tampered')
        observe(self.service, [self.game])
        self.assertEqual(self.result()['summary']['captured'], 0)
        self.assertIn('checksum', self.result()['records'][0]['reason'])

    def test_stale_missing_history_and_failed_inference_are_visible_then_missed(self):
        observe(self.service, [self.game], stale=True)
        self.assertEqual(self.result()['records'][0]['result'], 'stale_feed')
        for message, status in (('Missing history for away team', 'missing_history'), ('model failed', 'inference_failure')):
            with patch('nhl_five_hour.forecast', side_effect=ValueError(message)):
                observe(self.service, [self.game])
            self.assertEqual(self.result()['records'][0]['result'], status)
        Clock.value = NOW + timedelta(minutes=2)
        observe(self.service, [self.game], stale=True)
        self.assertEqual(self.result()['records'][0]['result'], 'missed_deadline')

    def test_real_missing_history_and_unconfirmed_time_block_capture(self):
        unknown = {**self.game, 'away': 'TOR'}
        observe(self.service, [unknown])
        self.assertEqual(self.result()['records'][0]['result'], 'missing_history')
        unconfirmed = {**self.game, 'game_id': 888, 'time_confirmed': False}
        observe(self.service, [unconfirmed])
        self.assertEqual(self.result()['records'][1]['result'], 'excluded')

    def test_changed_fixture_during_inference_or_lock_is_withheld(self):
        for changed_at in (0, 1):
            with self.subTest(changed_at=changed_at):
                changed = {**self.game, 'away': 'TOR'}
                self.provider.fixtures_with_freshness.side_effect = (
                    [([changed], False)] if changed_at == 0 else [([self.game], False), ([changed], False)])
                observe(self.service, [self.game])
                self.assertEqual(self.result()['summary']['captured'], 0)

    def test_reschedule_excludes_original_without_replacing_forecast(self):
        observe(self.service, [self.game])
        original = self.result()['records'][0]['score']
        changed = {**self.game, 'start_time_utc': (NOW + timedelta(days=5)).isoformat()}
        observe(self.service, [changed])
        self.assertEqual(self.result()['records'][0]['result'], 'excluded')
        self.assertEqual(self.result()['records'][0]['score'], original)
        observe(self.service, [self.game])
        self.assertEqual(self.result()['records'][0]['result'], 'excluded')

    def test_settlement_uses_exact_and_near_correct_rule(self):
        observe(self.service, [self.game])
        score = self.result()['records'][0]['score']
        # Raise the winning score to preserve legal NHL finals in each scoring example.
        winner = 0 if score[0] > score[1] else 1
        near, missed = score.copy(), [value + 1 for value in score]
        near[winner] += 1
        for actual, expected in ((score, 'exact'), (near, 'near_correct'), (missed, 'missed')):
            self.service.record('nhl', 'nhl', [{**self.game, 'state': 'OFF', 'home_score': actual[0], 'away_score': actual[1]}])
            result = self.result()
            self.assertEqual(result['records'][0]['result'], expected)
            self.assertEqual(result['summary']['settled'], 1)
            self.assertEqual(result['summary']['exact_accuracy'], int(expected == 'exact'))
            self.assertEqual(result['summary']['combined_accuracy'], int(expected != 'missed'))
        with self.assertRaisesRegex(ValueError, 'invalid NHL final'):
            self.service.record('nhl', 'nhl', [{**self.game, 'state': 'OFF', 'home_score': 3, 'away_score': 3}])

    def test_worker_settles_prior_day_and_keeps_poll_failures_visible(self):
        observe(self.service, [self.game])
        Clock.value = NOW + timedelta(days=1)
        self.provider.fixtures_with_freshness.return_value = ([{**self.game, 'state': 'OFF', 'home_score': 3, 'away_score': 2}], False)
        poll(self.service)
        self.assertEqual(self.result()['summary']['settled'], 1)
        self.provider.fixtures_with_freshness.side_effect = RuntimeError('feed offline')
        poll(self.service)
        self.assertTrue(self.result()['poll_errors'])

    def test_board_and_performance_expose_separate_trial_without_qualifying_strict_model(self):
        board = self.service.board('nhl', 'nhl', self.game['game_date'])
        self.assertEqual(board['five_hour_trial']['summary']['captured'], 1)
        self.assertEqual(board['games'][0]['five_hour_prediction']['model_version'], RELEASE)
        self.assertIsNone(board['games'][0]['score_prediction'])
        performance = self.service.performance('nhl', 'nhl', self.game['game_date'])
        self.assertEqual(performance['five_hour_trial']['summary']['pending'], 1)
        self.assertEqual(performance['goal_count']['overall_summary']['recorded'], 0)
        self.assertEqual(performance['strict_exact']['overall_summary']['recorded'], 0)


if __name__ == '__main__':
    main()
