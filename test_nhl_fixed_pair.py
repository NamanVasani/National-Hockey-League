from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import joblib

from goal_prediction import GoalPrediction
from nhl_fixed_pair import FixedPair, fingerprints
from test_nhl_five_hour import NOW, Clock


class FixedPairChecks(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);Clock.value=NOW
        self.game={'game_id':123,'season':20262027,'game_type':'Regular season','game_date':'2026-11-05',
                   'home':'BOS','away':'VGK','home_name':'Boston Bruins','away_name':'Vegas Golden Knights',
                   'start_time_utc':(NOW+timedelta(hours=5,minutes=1)).isoformat(),'state':'FUT',
                   'time_confirmed':True,'model_eligible':True}
        self.provider=Mock();self.provider.fixtures_with_freshness.return_value=([self.game],False)
        self.service=GoalPrediction(root=self.root,nhl_predictor=lambda:self.provider)
        self.engine=FixedPair(self.service)
        self.config={'release':'a'*32,'enabled_at':(NOW-timedelta(days=1)).isoformat()}
        self.engine.runtime=Mock(return_value=(self.config,{}))
        self.engine.forecast=Mock(return_value={'home':'BOS','away':'VGK','score':[3,2],'qualified':False})
        self.clock=patch('nhl_fixed_pair.datetime',Clock);self.clock.start();self.addCleanup(self.clock.stop)

    def observe(self, game=None, stale=False):
        self.engine.observe([game or self.game],stale,self.config,{})

    def row(self):
        with self.service.ledger() as db:
            return dict(db.execute('SELECT * FROM fixed_pair_picks').fetchone())

    def test_capture_immutable_and_actual_user_success_rule(self):
        self.observe();original=self.row()
        self.observe();self.assertEqual(self.row()['prediction'],original['prediction'])
        self.engine.forecast.assert_called_once()
        self.observe({**self.game,'state':'OFF','home_score':4,'away_score':2})
        self.assertEqual(self.row()['status'],'near_correct')
        self.observe({**self.game,'state':'OFF','home_score':4,'away_score':3})
        self.assertEqual(self.row()['status'],'missed')
        self.assertEqual(self.row()['prediction'],original['prediction'])

    def test_early_late_stale_and_unconfirmed_never_capture(self):
        Clock.value=NOW-timedelta(minutes=3);self.observe();self.assertIsNone(self.row()['captured_at'])
        Clock.value=NOW;self.observe(stale=True);self.assertIsNone(self.row()['captured_at'])
        self.observe({**self.game,'time_confirmed':False});self.assertEqual(self.row()['status'],'excluded')
        self.observe();self.assertIsNone(self.row()['captured_at'])

    def test_late_fixture_is_not_backfilled(self):
        self.observe(stale=True);Clock.value=NOW+timedelta(minutes=2)
        self.observe();self.assertEqual(self.row()['status'],'missed_deadline')
        self.assertIsNone(self.row()['captured_at'])

    def test_recovered_feed_clears_stale_label_without_early_capture(self):
        Clock.value=NOW-timedelta(minutes=3)
        self.observe(stale=True);self.assertEqual(self.row()['status'],'stale_feed')
        self.observe();self.assertEqual(self.row()['status'],'scheduled')
        self.assertIsNone(self.row()['reason']);self.assertIsNone(self.row()['captured_at'])
        Clock.value=NOW+timedelta(minutes=2)
        self.observe();self.assertEqual(self.row()['status'],'missed_deadline')
        self.observe();self.assertEqual(self.row()['status'],'missed_deadline')

    def test_inference_cannot_cross_deadline(self):
        def slow(*args):
            Clock.value=NOW+timedelta(minutes=2)
            return {'score':[3,2]}
        self.engine.forecast.side_effect=slow
        self.observe();self.assertIsNone(self.row()['captured_at'])

    def test_changed_fixture_during_inference_cannot_capture(self):
        self.provider.fixtures_with_freshness.return_value=([{**self.game,'home':'TOR'}],False)
        self.observe();self.assertIsNone(self.row()['captured_at'])

    def test_verification_after_lock_cannot_cross_deadline(self):
        calls=[]
        def verify(game):
            calls.append(game)
            if len(calls)==2:Clock.value=NOW+timedelta(minutes=2)
        self.engine.verify=verify
        self.observe();self.assertIsNone(self.row()['captured_at'])

    def test_capture_at_deadline_is_allowed(self):
        Clock.value=NOW+timedelta(minutes=1)
        self.observe();self.assertEqual(self.row()['status'],'captured')

    def test_changed_captured_identity_excluded_permanently(self):
        self.observe();self.observe({**self.game,'home':'TOR'})
        self.assertEqual(self.row()['status'],'excluded')
        self.observe();self.assertEqual(self.row()['status'],'excluded')

    def test_stale_final_cannot_settle(self):
        self.observe();self.observe({**self.game,'state':'OFF','home_score':3,'away_score':2},stale=True)
        self.assertIsNone(self.row()['actual'])

    def test_configuration_and_weight_checksums_are_enforced(self):
        engine=FixedPair(self.service);artifact=self.root/'model.joblib';joblib.dump({'test':True},artifact)
        config={'model':'data/test.joblib','model_sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),
                'code_sha256':fingerprints(),'qualified':False}
        engine.path.write_text(json.dumps(config));engine.path.with_suffix('.json.sha256').write_text(hashlib.sha256(engine.path.read_bytes()).hexdigest())
        with patch('nhl_fixed_pair.safe_path',return_value=artifact):
            engine.runtime();artifact.write_bytes(b'changed')
            with self.assertRaises(ValueError):engine.runtime()

    def test_selected_goal_pages_use_slim_client_without_long_messages(self):
        import app
        with patch('app.Path.is_file',return_value=True):
            for route in ('/goal-prediction','/goal-performance'):
                html=app.render_page(route)
                self.assertIn('/fixed-goals.js?v=2',html)
                self.assertIn('id="fixed-games"',html)
                self.assertNotIn('class="archive-intro"',html)
                self.assertNotIn('Exact-score forecasts require verified player inputs',html)
