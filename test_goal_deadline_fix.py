"""Every NHL match must get a goal pick before its deadline (24 Dec 2026 fix).

Covers the three gaps found:
  1. a stale-history failure kept retrying silently and the row ended as a bare 'missed_deadline' with no reason;
  2. the team-strength goal model refused history older than 3 days although it only needs finished results;
  3. a skipped/cancelled daily run left the score history behind, and cycle runs never retrained it;
  4. a reviewed code change would withhold every pick until the configuration was re-pinned.
"""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'deploy'))

from goal_prediction import GoalPrediction
import nhl_goal_model
import nhl_goal_model_v2
from nhl_fixed_pair import FixedPair, fingerprints
import nhl_fixed_pair_repin
from test_nhl_five_hour import NOW, Clock


def _history(days=400, start=date(2025, 10, 1)):
    teams = ['A', 'B', 'C', 'D', 'E', 'F']
    games = []
    for i in range(days):
        day = start + timedelta(days=i // 3)
        h, a = teams[i % 6], teams[(i + 1 + i // 6) % 6]
        if h == a:
            a = teams[(i + 2) % 6]
        games.append({'game_id': str(i), 'game_date': day.isoformat(), 'home': h, 'away': a, 'state': 'OFF',
                      'home_score': 3 + (i % 3 == 0), 'away_score': 2 + (i % 5 == 0) * 2,
                      'home_shots': 30.0, 'away_shots': 28.0})
    return [g for g in games if g['home_score'] != g['away_score']]


class DeadlineFix(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); Clock.value = NOW
        self.game = {'game_id': 9, 'season': 20262027, 'game_type': 'Regular season', 'game_date': '2026-11-05',
                     'home': 'BOS', 'away': 'VGK', 'start_time_utc': (NOW + timedelta(hours=5, minutes=1)).isoformat(),
                     'state': 'FUT', 'time_confirmed': True, 'model_eligible': True}
        self.provider = Mock(); self.provider.fixtures_with_freshness.return_value = ([self.game], False)
        self.service = GoalPrediction(root=self.root, nhl_predictor=lambda: self.provider)
        self.engine = FixedPair(self.service)
        self.config = {'release': 'b' * 32, 'enabled_at': (NOW - timedelta(days=1)).isoformat(), 'capture_window_seconds': 28800}
        self.engine.runtime = Mock(return_value=(self.config, {}))
        self.clock = patch('nhl_fixed_pair.datetime', Clock); self.clock.start(); self.addCleanup(self.clock.stop)

    def row(self):
        with self.service.ledger() as db:
            return dict(db.execute('SELECT * FROM fixed_pair_picks').fetchone())

    def test_missed_deadline_keeps_the_real_reason(self):
        self.engine.forecast = Mock(side_effect=ValueError('NHL input history is stale or includes this match day.'))
        with self.assertLogs('nhl_fixed_pair', 'WARNING'):
            self.engine.observe([self.game], False, self.config, {})
        self.assertEqual(self.row()['status'], 'inference_failure')
        Clock.value = NOW + timedelta(minutes=2)
        with self.assertLogs('nhl_fixed_pair', 'WARNING') as logs:
            self.engine.observe([self.game], False, self.config, {})
        row = self.row()
        self.assertEqual(row['status'], 'missed_deadline')
        self.assertIn('history is stale', row['reason'])
        self.assertTrue(any('missed deadline' in line for line in logs.output))

    def test_retry_inside_window_captures_after_a_failure(self):
        self.engine.forecast = Mock(side_effect=[ValueError('busy'), {'score': [3, 2]}])
        self.engine.observe([self.game], False, self.config, {})
        self.engine.observe([self.game], False, self.config, {})
        self.assertEqual(self.row()['status'], 'captured')

    def _forecast_with_history_age(self, age_days, policy):
        cutoff = date.fromisoformat(self.game['game_date']) - timedelta(days=age_days)
        report = {'data_cutoff': cutoff.isoformat(), 'version': 'r'}
        history = _history()
        features = lambda game: ([1.0, 2.0], {'home': 5, 'away': 5})  # few samples: fine for team strength
        self.service.load = Mock(return_value=(None, report, history, features))
        self.service.root = self.root
        self.provider.predict.return_value = {'home_probability': .58}
        return self.engine.forecast(self.game, {**self.config, 'goal_model': policy}, {})

    def test_team_strength_goal_model_accepts_week_old_history(self):
        for policy in (nhl_goal_model.POLICY, nhl_goal_model_v2.POLICY):
            payload = self._forecast_with_history_age(5, policy)
            self.assertEqual(payload['history_age_days'], 5)
            self.assertNotEqual(*payload['score'])
        with self.assertRaises(ValueError):
            self._forecast_with_history_age(8, nhl_goal_model.POLICY)
        with self.assertRaises(ValueError):  # the match day itself can never be in the history
            self._forecast_with_history_age(0, nhl_goal_model.POLICY)

    def test_v2_score_follows_the_winner_pick(self):
        payload = self._forecast_with_history_age(1, nhl_goal_model_v2.POLICY)
        self.assertGreater(payload['score'][0], payload['score'][1])  # winner model says home (58%)
        self.provider.predict.return_value = {'home_probability': .40}
        payload = self.engine.forecast(self.game, {**self.config, 'goal_model': nhl_goal_model_v2.POLICY}, {})
        self.assertLess(payload['score'][0], payload['score'][1])


class CatchUpTraining(TestCase):
    def test_stale_history_triggers_training_before_fixed_pair(self):
        import actions_job
        yesterday = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
        order = []
        service = SimpleNamespace(
            goals=SimpleNamespace(load=lambda *a: (None, {'data_cutoff': yesterday}, None, None),
                                  training_cycle=lambda stop: order.append('train'),
                                  cycle=lambda stop: order.append('goals')),
            fixed_pair=SimpleNamespace(enabled=True, poll=lambda: order.append('fixed_pair')),
            capture_cycle=lambda: None, daily_cycle=lambda capture: None,
            _learning_running=False, _live_learning_running=False)
        self.assertTrue(actions_job.score_history_stale(service))
        with patch.object(actions_job, 'inputs_cycle', lambda s: None), \
                patch.object(actions_job, 'repin_fixed_pair', lambda: order.append('repin')), \
                patch('catchup.CatchUp') as catchup:
            catchup.return_value.loop = lambda stop: None
            timings = {}
            actions_job.run_pipeline(service, 'cycle', timings)
        self.assertEqual(order[:3], ['train', 'repin', 'fixed_pair'])
        fresh = (datetime.now(timezone.utc)).date().isoformat()
        service.goals.load = lambda *a: (None, {'data_cutoff': fresh}, None, None)
        self.assertFalse(actions_job.score_history_stale(service))


class Repin(TestCase):
    def write(self, root, code):
        path = Path(root) / 'fixed-pair.json'
        data = json.dumps({'release': 'x' * 32, 'code_sha256': code}).encode()
        path.write_bytes(data); path.with_suffix('.json.sha256').write_text(hashlib.sha256(data).hexdigest())
        return path

    def test_only_the_reviewed_previous_pins_are_repinned(self):
        with TemporaryDirectory() as root:
            path = self.write(root, nhl_fixed_pair_repin.REVIEWED_PREVIOUS)
            self.assertEqual(nhl_fixed_pair_repin.repin(path), 'repinned')
            config = json.loads(path.read_text())
            self.assertEqual(config['code_sha256'], fingerprints())
            self.assertEqual(config['release'], 'x' * 32)  # same ledger, model and window
            self.assertEqual(nhl_fixed_pair_repin.repin(path), 'current')
            path = self.write(root, {'nhl_fixed_pair.py': 'something-else'})
            self.assertEqual(nhl_fixed_pair_repin.repin(path, env={}), 'unknown_pins')
            path.write_text('{"tampered": true}')
            self.assertEqual(nhl_fixed_pair_repin.repin(path), 'checksum_mismatch')


if __name__ == '__main__':
    main()
