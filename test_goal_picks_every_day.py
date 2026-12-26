"""Every NHL game must get a pregame goal pick every day, and the site must show it (26 Dec 2026 fix).

Reproduces the gaps found on 26 Dec:
  1. after the goal model v2 switch (new release id) the Goal pages hid every pick saved under the old release;
  2. a missing pick near puck drop was silent (no alert) - now every run raises a loud ::error:: annotation;
  3. any merged code change to a fingerprinted file withheld EVERY goal pick ('unknown_pins') until a person noticed;
  4. a capture that failed once in a run waited for the next run (often cancelled) - now retried in the same run.
"""
from datetime import timedelta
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
from nhl_fixed_pair import FixedPair, fingerprints
import nhl_fixed_pair_repin
import nhl_goal_display
from test_nhl_five_hour import NOW, Clock

OLD, NEW = 'a' * 32, 'b' * 32


class Base(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); Clock.value = NOW
        self.game = {'game_id': 9, 'season': 20262027, 'game_type': 'Regular season', 'game_date': '2026-11-05',
                     'home': 'BOS', 'away': 'VGK', 'start_time_utc': (NOW + timedelta(hours=5, minutes=1)).isoformat(),
                     'state': 'FUT', 'time_confirmed': True, 'model_eligible': True}
        self.provider = Mock(); self.provider.fixtures_with_freshness.return_value = ([self.game], False)
        self.service = GoalPrediction(root=self.root, nhl_predictor=lambda: self.provider)
        self.engine = FixedPair(self.service)
        self.config = {'release': NEW, 'name': 'v2', 'data_cutoff': '2026-11-04',
                       'enabled_at': (NOW - timedelta(days=1)).isoformat(), 'capture_window_seconds': 28800}
        self.engine.runtime = Mock(return_value=(self.config, {}))
        self.engine.path.write_text('{}')  # enabled
        self.clock = patch('nhl_fixed_pair.datetime', Clock); self.clock.start(); self.addCleanup(self.clock.stop)

    def insert(self, release, game_id, day, status, captured_at=None, prediction=None, start=None):
        fixture = {**self.game, 'game_id': game_id, 'game_date': day,
                   'start_time_utc': (start or NOW + timedelta(hours=10)).isoformat()}
        with self.service.ledger() as db:
            self.engine.table(db)
            db.execute('INSERT INTO fixed_pair_picks VALUES (?,?,?,?,?,?,?,NULL,NULL,?)',
                       (release, str(game_id), day, json.dumps(fixture), json.dumps(prediction) if prediction else None,
                        captured_at, status, NOW.isoformat()))


class OldReleaseVisible(Base):
    def test_picks_saved_before_a_model_switch_stay_visible(self):
        self.insert(OLD, 1, '2026-12-22', 'exact', NOW.isoformat(), {'score': [3, 2]})
        self.insert(OLD, 2, '2026-12-22', 'missed', NOW.isoformat(), {'score': [2, 1]})
        self.assertEqual(self.engine.progress('2026-12-22')['records'], [])  # the bug: hidden after the switch
        shown = nhl_goal_display.progress(self.engine, '2026-12-22')
        self.assertEqual(len(shown['records']), 2)
        self.assertEqual({r['release'] for r in shown['records']}, {OLD})
        self.assertEqual(shown['summary']['settled'], 2)
        self.assertEqual(shown['summary']['successful'], 1)

    def test_current_release_wins_for_the_same_game_and_nothing_is_rewritten(self):
        self.insert(OLD, 5, '2026-12-26', 'missed_deadline')
        self.insert(NEW, 5, '2026-12-26', 'captured', NOW.isoformat(), {'score': [4, 2]})
        with self.service.ledger() as db:
            before = [tuple(r) for r in db.execute('SELECT * FROM fixed_pair_picks ORDER BY release')]
        shown = nhl_goal_display.progress(self.engine, '2026-12-26')
        self.assertEqual(len(shown['records']), 1)
        self.assertEqual(shown['records'][0]['release'], NEW)
        self.assertEqual(shown['records'][0]['result'], 'captured')
        with self.service.ledger() as db:
            self.assertEqual(before, [tuple(r) for r in db.execute('SELECT * FROM fixed_pair_picks ORDER BY release')])

    def test_api_uses_the_all_release_view(self):
        source = (Path(__file__).resolve().parent / 'app.py').read_text()
        self.assertIn('nhl_goal_display.progress(self.server.fixed_pair, day)', source)
        self.assertNotIn('self.server.fixed_pair.progress(day)', source)


class MissingPickAlert(Base):
    def test_unpicked_game_near_puck_drop_is_reported(self):
        self.insert(NEW, 7, '2026-11-05', 'inference_failure', start=NOW + timedelta(hours=5, minutes=30))
        self.insert(NEW, 8, '2026-11-05', 'captured', NOW.isoformat(), {'score': [3, 2]},
                    start=NOW + timedelta(hours=5))
        self.insert(NEW, 10, '2026-11-06', 'scheduled', start=NOW + timedelta(hours=20))  # not due yet
        self.insert(NEW, 11, '2026-11-05', 'excluded', start=NOW + timedelta(hours=2))  # postponed game
        missing = nhl_goal_display.missing_picks(self.engine, 6, NOW)
        self.assertEqual([m['game_id'] for m in missing], ['7'])

    def test_actions_job_alert_step_fails_loudly(self):
        import actions_job
        self.insert(NEW, 7, '2026-11-05', 'missed_deadline', start=NOW + timedelta(hours=3))
        service = SimpleNamespace(fixed_pair=self.engine)
        with patch('builtins.print') as printed, self.assertLogs('actions_job', 'ERROR'):
            with self.assertRaises(RuntimeError):
                actions_job.goal_pick_alert(service, 6, NOW)
        self.assertIn('::error title=Goal pick missing::', printed.call_args[0][0])

    def test_actions_job_alert_is_quiet_when_all_picked(self):
        import actions_job
        self.insert(NEW, 8, '2026-11-05', 'captured', NOW.isoformat(), {'score': [3, 2]}, start=NOW + timedelta(hours=4))
        self.assertEqual(actions_job.goal_pick_alert(SimpleNamespace(fixed_pair=self.engine), 6, NOW), [])

    def test_pipeline_retries_and_alerts_in_the_same_run(self):
        import actions_job
        calls = []
        service = SimpleNamespace(
            catchup=None, capture_cycle=lambda: None, predictor=None,
            fixed_pair=SimpleNamespace(enabled=True, poll=lambda: calls.append('poll')),
            goals=SimpleNamespace(cycle=lambda stop: calls.append('goals'), training_cycle=lambda stop: None),
            daily_cycle=lambda capture: None, _learning_running=False, _live_learning_running=False)
        timings = {}
        with patch('catchup.CatchUp'), patch.object(actions_job, 'inputs_cycle'), \
                patch.object(actions_job, 'winner_feed_cycle'), patch.object(actions_job, 'score_history_stale', return_value=False), \
                patch.object(actions_job, 'goal_model_switch'), patch.object(actions_job, 'repin_fixed_pair'), \
                patch.object(actions_job, 'goal_pick_alert') as alert:
            actions_job.run_pipeline(service, 'cycle', timings)
        self.assertEqual(calls, ['poll', 'goals', 'poll'])
        self.assertIn('fixed_pair_retry', timings)
        self.assertTrue(alert.called)


class AutoRepinOnMain(TestCase):
    def setUp(self):
        temp = TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'fixed-pair.json'
        config = {'release': NEW, 'code_sha256': {'nhl_fixed_pair.py': 'old-unreviewed'}, 'model_sha256': 'w'}
        data = json.dumps(config).encode()
        self.path.write_bytes(data)
        self.path.with_suffix('.json.sha256').write_text(hashlib.sha256(data).hexdigest())

    def test_unknown_pins_off_main_still_withheld(self):
        self.assertEqual(nhl_fixed_pair_repin.repin(self.path, env={}), 'unknown_pins')
        env = {'GITHUB_ACTIONS': 'true', 'GITHUB_REF': 'refs/heads/fix/x', 'GITHUB_SHA': 'abc'}
        self.assertEqual(nhl_fixed_pair_repin.repin(self.path, env=env), 'unknown_pins')

    def test_merged_main_code_is_repinned_with_audit_trail(self):
        env = {'GITHUB_ACTIONS': 'true', 'GITHUB_REF': 'refs/heads/main', 'GITHUB_SHA': 'abc123'}
        self.assertEqual(nhl_fixed_pair_repin.repin(self.path, env=env), 'repinned_main')
        config = json.loads(self.path.read_bytes())
        self.assertEqual(config['code_sha256'], fingerprints())
        self.assertEqual(config['release'], NEW)
        self.assertEqual(config['model_sha256'], 'w')
        self.assertIn('abc123', config['code_changes'][-1]['reason'])
        self.assertEqual(self.path.with_suffix('.json.sha256').read_text(), hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(nhl_fixed_pair_repin.repin(self.path, env=env), 'current')


if __name__ == '__main__':
    main()
