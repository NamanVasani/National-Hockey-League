"""Strict gates, durable restart recovery, exact decisions and explicit tie resolution."""
from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import Mock,patch

import numpy as np
import joblib
from sklearn.dummy import DummyRegressor

from nhl_exact import ExactEngine,activate,fingerprints,parameters_for,stage_parameters
from nhl_exact_distribution import exact_forecast,final_grid
from nhl_player_features import PlayerHistory,roster_ids,shift_exposure
from nhl_telemetry import Telemetry,complete_roster,moment
from test_nhl_pregame import fixture,roster_html


def full_report():
    return roster_html().replace('* Starting Lineup in Bold',
        'Scratches<table><tr><td>#</td><td>Pos</td><td>Name</td></tr></table>'
        '<table><tr><td>#</td><td>Pos</td><td>Name</td></tr></table>* Starting Lineup in Bold')


class ExactChecks(TestCase):
    def test_manifest_existence_does_not_imply_a_qualified_goal_model(self):
        from goal_prediction import GoalPrediction
        with TemporaryDirectory() as root:
            provider=SimpleNamespace(fixtures_with_freshness=lambda day:([],False))
            service=GoalPrediction(nhl_predictor=lambda:provider,root=Path(root))
            service.load=Mock(return_value=None);service.record=Mock()
            engine=service.exact_engine()
            absent=service.status('nhl','nhl')
            self.assertFalse(absent['qualified_model_active'])
            self.assertEqual(absent['model_state'],'unqualified_forecasts_withheld')
            engine.root.mkdir(parents=True)
            manifest=engine.root/'active.json'
            for raw in ('{}','[]','null','{"release":17}','{"release":"../"}','{'):
                with self.subTest(raw=raw):
                    manifest.write_text(raw)
                    with self.assertRaises(ValueError):engine.runtime()
                    status=service.status('nhl','nhl')
                    board=service.board('nhl','nhl','2026-11-05')
                    for result in (status,board):
                        self.assertFalse(result['qualified_model_active'])
                        self.assertEqual(result['model_state'],'invalid_forecasts_withheld')
            engine.telemetry.collect=Mock(return_value={'errors':[]})
            collected=engine.cycle()
            self.assertEqual(collected['state'],'failed')
            self.assertFalse(collected['qualified_model_active'])

    def test_qualification_rechecks_report_and_artifact_integrity(self):
        with TemporaryDirectory() as root:
            service=SimpleNamespace(root=Path(root),directory=lambda *_:Path(root)/'nhl/nhl')
            engine=ExactEngine(service);engine.root.mkdir(parents=True)
            version='a'*32;folder=service.directory()/'releases'/version;folder.mkdir(parents=True)
            model=DummyRegressor(strategy='constant',constant=[3,2]).fit([[0]],[[3,2]])
            artifact=folder/'model.joblib';joblib.dump({'rates':model},artifact)
            report={'qualified':True,'version':version,'policy':'nhl_strict_exact_v1',
                    'code_sha256':fingerprints(),'artifact_sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()}
            def publish(value):
                raw=json.dumps(value).encode();(folder/'report.json').write_bytes(raw)
                (engine.root/'active.json').write_text(json.dumps({'release':version,
                    'report_sha256':hashlib.sha256(raw).hexdigest()}))
            publish(report)
            self.assertTrue(engine.qualification_status()['qualified_model_active'])
            loaded=engine.runtime()
            self.assertIs(engine.runtime()[0],loaded[0])
            publish({**report,'parameters':{'home_ot':.9}})
            with self.assertRaisesRegex(ValueError,'changed after loading'):engine.runtime()
            self.assertFalse(engine.qualification_status()['qualified_model_active'])
            replacement=DummyRegressor(strategy='constant',constant=[5,1]).fit([[0]],[[5,1]])
            joblib.dump({'rates':replacement},artifact)
            publish({**report,'artifact_sha256':hashlib.sha256(artifact.read_bytes()).hexdigest()})
            with self.assertRaisesRegex(ValueError,'changed after loading'):engine.runtime()
            self.assertFalse(engine.qualification_status()['qualified_model_active'])
            joblib.dump({'rates':model},artifact)
            for changed in ({**report,'qualified':False},{**report,'version':'b'*32},[],{}):
                with self.subTest(report=changed):
                    publish(changed)
                    self.assertFalse(engine.qualification_status()['qualified_model_active'])
                    with self.assertRaises(ValueError):engine.runtime()
            publish(report)
            (folder/'report.json').write_text(json.dumps({**report,'qualified':False}))
            self.assertFalse(engine.qualification_status()['qualified_model_active'])
            publish(report)
            artifact.write_bytes(artifact.read_bytes()+b'corrupt')
            self.assertFalse(engine.qualification_status()['qualified_model_active'])

    def test_blocked_board_preserves_only_valid_frozen_goal_estimates(self):
        from goal_prediction import GoalPrediction
        now = datetime.now(timezone.utc)
        start = now + timedelta(days=1)
        game = {**fixture(), 'game_type': 'Regular season', 'state': 'FUT', 'start_time_utc': start.isoformat()}
        with TemporaryDirectory() as directory:
            provider = SimpleNamespace(fixtures_with_freshness=lambda day: ([game], False))
            service = GoalPrediction(nhl_predictor=lambda: provider, root=Path(directory))
            service.record = Mock()
            service.predict = Mock(side_effect=ValueError('No qualified exact-score model'))
            for score, captured, actual, visible in (
                    ([4, 2], now, None, True),
                    ([4, 2], start, None, False),
                    ([4, 2], now, {'reason': 'excluded'}, False),
                    ([4.5, 2], now, None, False)):
                with self.subTest(score=score, captured=captured, actual=actual):
                    with service.ledger() as connection:
                        connection.execute('INSERT OR REPLACE INTO score_horizons VALUES (?,?,?,?,?,?,?,?,?)',
                            ('nhl', 'nhl', str(game['game_id']), 'goal_count_first', captured.isoformat(), start.isoformat(),
                             'original-protocol', json.dumps({'score': score}), json.dumps(actual) if actual else None))
                    result = service.board('nhl', 'nhl', start.date().isoformat())
                    self.assertFalse(result['qualified_model_active'])
                    self.assertIsNone(result['games'][0]['score_prediction'])
                    self.assertEqual(bool(result['games'][0]['archived_goal_prediction']), visible)
                    if visible:
                        self.assertEqual(result['games'][0]['archived_goal_prediction']['score'], [4, 2])
                    with service.ledger() as connection:
                        self.assertEqual(connection.execute('SELECT COUNT(*) FROM score_horizons').fetchone()[0], 1)

    def test_correlated_mass_is_legal_normalized_and_conserves_ot_so_ties(self):
        axis,mass,tail,stages=final_grid([3.4,2.7],.2,.4,.6,.45)
        self.assertAlmostEqual(mass.sum(),1,places=11)
        self.assertTrue(np.all(np.diag(mass)==0)); self.assertLess(tail,1e-8)
        self.assertAlmostEqual(sum(stages[k] for k in ('regulation','overtime','shootout')),1,places=9)
        _,independent,_,_=final_grid([3.4,2.7],0,.4,.6,.45)
        self.assertFalse(np.allclose(mass,independent))
        for inputs in (([np.nan,3],.2,.4,.5,.5),([3,3],1,.4,.5,.5),([3,3],.2,-1,.5,.5)):
            with self.assertRaises(ValueError): final_grid(*inputs)

    def test_zero_regulation_goals_resolve_to_one_decider_not_a_tie(self):
        _,mass,_,stages=final_grid([0,0],.2,1,.5,1)
        self.assertEqual(mass[1,0],1); self.assertEqual(stages['shootout'],1)
        _,mass,_,stages=final_grid([0,0],.2,0,0,.5)
        self.assertEqual(mass[0,1],1); self.assertEqual(stages['overtime'],1)

    def test_exact_point_probability_and_expected_error_come_from_same_joint_mass(self):
        parameters={'shared_fraction':.2,'shootout_given_tie':.4,'home_ot':.55,'home_so':.5}
        result=exact_forecast([4.6,2.2],parameters)
        axis,mass,_,_=final_grid([4.6,2.2],**parameters)
        self.assertEqual(result['score'],list(np.unravel_index(mass.argmax(),mass.shape)))
        self.assertAlmostEqual(result['exact_match_probability'],mass.max())
        h,a=result['score']; risk=(mass*(abs(axis[:,None]-h)+abs(axis[None,:]-a))).sum()/2
        self.assertAlmostEqual(result['expected_goal_error'],risk)
        self.assertEqual(result['score_distribution']['point_probability'],result['exact_match_probability'])
        high=exact_forecast([9.2,4.4],parameters); self.assertGreater(max(high['score']),3)

    def test_stage_fitting_uses_separate_ot_and_so_outcomes(self):
        fitted=stage_parameters([{'settled_in':'REG','score':[9,0]},{'settled_in':'OT','score':[3,2]},
                                  {'settled_in':'SO','score':[1,2]}])
        self.assertEqual(fitted['shootout_given_tie'],.5)
        self.assertGreater(fitted['home_ot'],.5); self.assertLess(fitted['home_so'],.5)
        self.assertGreater(parameters_for([5,5],{**fitted,'shared_fraction':.2})['shared_fraction'],
                           parameters_for([2,2],{**fitted,'shared_fraction':.2})['shared_fraction'])

    def test_complete_roster_requires_explicit_scratches(self):
        result=complete_roster(full_report(),fixture())
        self.assertEqual(result['home']['scratches'],[])
        self.assertEqual(result['home']['starting_goalie']['number'],19)
        with self.assertRaisesRegex(ValueError,'scratch'): complete_roster(roster_html(),fixture())
        with self.assertRaises(ValueError): complete_roster(None,fixture())

    def test_missing_stale_withdrawn_and_post_start_inputs_block_inference(self):
        game=fixture(); now=moment(game['start_time_utc'])-timedelta(minutes=10)
        payload={'id':game['game_id'],'gameType':2,'startTimeUTC':game['start_time_utc'],'gameState':'FUT',
                 'homeTeam':{'abbrev':game['home']},'awayTeam':{'abbrev':game['away']}}
        with TemporaryDirectory() as root:
            store=Telemetry(root); store.begin(now)
            self.assertFalse(store.preflight(game,now)['passed'])
            with store.db() as c: c.execute('UPDATE heartbeat SET completed_at=?,error=NULL',(now.isoformat(),))
            for source in ('landing','boxscore'): store.save(game,source,payload,now)
            store.save(game,'roster',{'html':full_report()},now)
            for source in ('home_roster','away_roster'): store.save(game,source,{'forwards':[]},now)
            self.assertTrue(store.preflight(game,now)['passed'])
            store.save(game,'roster',{'html':None},now+timedelta(seconds=1))
            self.assertFalse(store.preflight(game,now+timedelta(seconds=1))['passed'])
            store.save(game,'roster',{'html':full_report()},now+timedelta(seconds=2))
            self.assertFalse(store.preflight(game,now+timedelta(minutes=6))['passed'])
            after=moment(game['start_time_utc'])+timedelta(seconds=1)
            store.save(game,'roster',{'html':full_report()},after)
            with store.db() as c:
                row=c.execute("SELECT * FROM observations WHERE source='roster' ORDER BY observed_at DESC LIMIT 1").fetchone()
            self.assertEqual(row['usable_pregame'],0)
            self.assertFalse(store.preflight(game,after)['passed'])
            with self.assertRaises(ValueError): store.save(game,'landing',{**payload,'id':1},now)

    def test_restart_records_persistent_gap_and_keeps_recovery_blocking(self):
        now=datetime(2026,11,2,18,tzinfo=timezone.utc)
        with TemporaryDirectory() as root:
            Telemetry(root).begin(now); rebooted=Telemetry(root); rebooted.begin(now+timedelta(hours=8))
            with rebooted.db() as c:
                gaps=c.execute('SELECT * FROM gaps').fetchall()
                self.assertEqual(len(gaps),1); self.assertEqual(gaps[0]['status'],'recovering')
            self.assertTrue(any('recovery' in x.lower() for x in rebooted.preflight(fixture(),now+timedelta(hours=8))['blockers']))

    def test_checksum_corruption_cannot_reach_inference(self):
        now=moment(fixture()['start_time_utc'])-timedelta(minutes=10)
        with TemporaryDirectory() as root:
            store=Telemetry(root);store.save(fixture(),'roster',{'html':full_report()},now)
            with store.db() as c: c.execute("UPDATE observations SET payload='{}'")
            with self.assertRaisesRegex(ValueError,'checksum'):store.latest(fixture(),'roster',now)

    def test_gate_is_checked_before_loading_or_running_a_model(self):
        with TemporaryDirectory() as root:
            engine=ExactEngine(SimpleNamespace(root=Path(root)))
            engine.runtime=Mock(side_effect=AssertionError('must not load model'))
            with self.assertRaises(ValueError): engine.forecast(fixture())
            engine.runtime.assert_not_called()

    def test_unqualified_model_does_not_rebuild_player_history(self):
        with TemporaryDirectory() as root:
            engine=ExactEngine(SimpleNamespace(root=Path(root)))
            engine.telemetry.preflight=Mock(return_value={'passed':True})
            engine.runtime=Mock(side_effect=ValueError('No qualified model'))
            engine.feature_inputs=Mock(side_effect=AssertionError('Unneeded history rebuild'))
            with self.assertRaisesRegex(ValueError,'No qualified'):engine.forecast(fixture())
            engine.feature_inputs.assert_not_called()

    def test_player_history_cache_reuses_and_invalidates_atomic_source_updates(self):
        from update_data import atomic_json
        from nhl_player_features import FEATURES
        with TemporaryDirectory() as root:
            report={'version':'one'}
            builder=Mock();builder.features.return_value=(np.ones(len(FEATURES)),{})
            service=SimpleNamespace(root=Path(root),load=Mock(return_value=(None,report,[],
                lambda game:(np.ones(70),{'home':35,'away':35}))))
            engine=ExactEngine(service)
            evidence={'roster':{'home':{},'away':{}},'payloads':{'home_roster':{},'away_roster':{}}}
            roster=[{'id':1,'position':'G','starter':True}]
            with patch('nhl_exact.roster_ids',return_value=roster),patch('nhl_exact.read_stats',return_value=([],{})), \
                    patch('nhl_exact.aligned_stats',return_value=({},[],{})),patch('nhl_exact.PlayerHistory',return_value=builder) as constructor:
                first=engine.feature_inputs(fixture(),evidence)[0]
                np.testing.assert_equal(first,engine.feature_inputs(fixture(),evidence)[0])
                self.assertEqual(constructor.call_count,1)
                (engine.root/'features').mkdir(parents=True)
                atomic_json({'updated':True},engine.root/'features'/'source.json')
                engine.feature_inputs(fixture(),evidence)
                self.assertEqual(constructor.call_count,2)
                report['version']='two';engine.feature_inputs(fixture(),evidence)
                self.assertEqual(constructor.call_count,3)
                def changed(*_):
                    atomic_json({'updated':False},engine.root/'features'/'second.json')
                    return np.ones(len(FEATURES)),{}
                builder.features.side_effect=changed
                with self.assertRaisesRegex(ValueError,'sources changed'):engine.feature_inputs(fixture(),evidence)
                self.assertIsNone(engine._player_cache)

    def test_successful_exact_path_reports_both_metrics_and_rechecks_input_freshness(self):
        with TemporaryDirectory() as root:
            engine=ExactEngine(SimpleNamespace(root=Path(root))); game=fixture()
            gate={'passed':True,'sources':{'roster':{'sha256':'a'*64}},'roster':{'status':'confirmed'}}
            engine.telemetry.preflight=Mock(return_value=gate)
            engine.feature_inputs=Mock(return_value=(np.ones(102),{'samples':{'home':35,'away':35},'missing_critical_features':[]}))
            model=Mock();model.predict.return_value=np.array([[3.4,2.7]])
            report={'data_cutoff':'2026-11-01','version':'a'*32,'parameters':{'shared_fraction':.2,
                    'shootout_given_tie':.4,'home_ot':.55,'home_so':.5}}
            engine.runtime=Mock(return_value=({'rates':model},report))
            result=engine.forecast(game)
            self.assertGreater(result['exact_match_probability'],0)
            self.assertGreater(result['expected_goal_error'],0)
            self.assertEqual(result['decision_policy'],'maximum_joint_exact_probability_v1')
            self.assertTrue(result['pregame_evidence']['used_by_model'])
            engine.telemetry.preflight.side_effect=[gate,{**gate,'passed':False}]
            with self.assertRaisesRegex(ValueError,'expired'):engine.forecast(game)

    def test_unqualified_activation_is_refused_and_dry_run_never_fabricates_scores(self):
        with TemporaryDirectory() as root:
            service=SimpleNamespace(root=Path(root),directory=lambda *_:Path(root)/'nhl/nhl')
            engine=ExactEngine(service);result=engine.dry_run([fixture()])
            self.assertEqual(result['blocked_count'],1);self.assertIsNone(result['games'][0]['exact_score'])
            self.assertIsNone(result['games'][0]['exact_match_probability'])
            version='a'*32;folder=service.directory()/'releases'/version;folder.mkdir(parents=True)
            (folder/'report.json').write_text(json.dumps({'policy':'nhl_strict_exact_v1','qualified':False}))
            with self.assertRaisesRegex(ValueError,'unqualified'):activate(service,version)
            self.assertFalse((Path(root)/'exact/active.json').exists())

    def test_shift_pairs_are_measured_and_bad_identity_or_overlap_is_rejected(self):
        roster=[{'playerId':p,'teamId':1,'positionCode':'D'} for p in (10,11)]
        rows=[{'gameId':123,'typeCode':517,'period':1,'playerId':p,'teamId':1,
               'startTime':'00:00','endTime':'01:00','duration':'01:00'} for p in (10,11)]
        result=shift_exposure({'total':2,'data':rows},roster,123)
        self.assertEqual(result['defensive_pairs_minutes']['10:11'],1)
        with self.assertRaises(ValueError):shift_exposure({'total':2,'data':rows},roster,124)
        broken=[*rows,{**rows[0],'startTime':'00:30','endTime':'01:30'}]
        with self.assertRaisesRegex(ValueError,'overlapping'):shift_exposure({'total':3,'data':broken},roster,123)

if __name__=='__main__':main()
