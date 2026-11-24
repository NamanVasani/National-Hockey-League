"""Non-NHL data-policy, forward validation and serving regressions."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import json
import numpy as np
import brotli
import gzip
import table_tennis
from sklearn.linear_model import LogisticRegression
from sports import SportsHub, normalize, result_policy, feature_rows, train, FEATURE_VERSION
from sports_validation import promotion_decision, select_sport_models, prediction_metrics, fit_temperature, temperature_scale
from test_sports import match
from update_data import atomic_json


def payload(comp='atp', phase=None):
    a={'id':'1','type':'athlete','homeAway':'home','athlete':{'displayName':'A'},'score':'2','winner':True,'linescores':[{'winner':True},{'winner':True}]}
    b={'id':'2','type':'athlete','homeAway':'away','athlete':{'displayName':'B'},'score':'0','linescores':[]}
    event={'season':{'year':2026},'competitions':[{'id':'match1','date':'2026-10-22T12:00Z','status':{'type':{'completed':True,'shortDetail':'Final'}},'competitors':[a,b]}]}
    if phase:event['season'].update(type=1,slug=phase)
    return {'leagues':[{'slug':comp}],'events':[event]}


class RepairChecks(TestCase):
    def test_tennis_format_never_comes_from_regulation_periods(self):
        p=payload();m=p['events'][0]['competitions'][0]
        m['format']={'regulation':{'periods':5}}
        # Regulation periods are ignored; a tour event uses the best-of-three rule confirmed by a 2-0 final.
        self.assertEqual(normalize(p,'tennis','atp')[0]['best_of'],3)
        for value in (3,5):
            m['bestOf']=value
            self.assertEqual(normalize(p,'tennis','atp')[0]['best_of'],value)
        for value in ('3',True,7):
            m['bestOf']=value
            self.assertEqual(normalize(p,'tennis','atp')[0]['best_of'],3)

    def test_tennis_tournament_rule_requires_confirming_result(self):
        from sports import tennis_best_of
        slam={'game_type':'Wimbledon','state':'OFF','status_detail':'Final','home_score':3,'away_score':1}
        self.assertEqual(tennis_best_of(slam,'atp'),5)
        self.assertIsNone(tennis_best_of({**slam,'home_score':2},'atp'))          # contradicts best-of-five
        self.assertEqual(tennis_best_of({**slam,'home_score':2},'wta'),3)         # WTA slams are best-of-three
        self.assertIsNone(tennis_best_of({**slam,'status_detail':'Retired'},'atp'))
        self.assertEqual(tennis_best_of({'game_type':'US Open','state':'FUT'},'atp'),5)
        self.assertEqual(tennis_best_of({'game_type':'Paris Masters','state':'FUT'},'atp'),3)
        self.assertIsNone(tennis_best_of({'game_type':'Next Gen ATP Finals','state':'FUT'},'atp'))

    def test_selection_prefers_winner_accuracy_within_probability_guard(self):
        from sklearn.dummy import DummyClassifier
        from sports_validation import aligned_prediction
        x=np.zeros((180,10));x[:,1]=np.arange(180)
        y=np.where(x[:,1]%2,'home','away')
        dates=[match(i)['start_time_utc'] for i in range(len(y))]
        def predict(model, values, symmetric, classes):
            if not isinstance(model,DummyClassifier) or model.strategy=='prior':
                return aligned_prediction(model,values,symmetric,classes)
            correct=np.where(values[:,1]%2,1,0)
            confidence=.55 if model.strategy=='most_frequent' else .9
            if model.strategy=='uniform':
                correct=np.where(values[:,1]%10==0,1-correct,correct)
            p=np.full((len(values),2),1-confidence)
            p[np.arange(len(values)),correct]=confidence
            return p
        declared=[('accurate',DummyClassifier(strategy='most_frequent')),
                  ('probability',DummyClassifier(strategy='uniform'))]
        with patch('sports_validation.candidates',return_value=declared),patch('sports_validation.aligned_prediction',side_effect=predict):
            _,report=select_sport_models(x,y,dates)
            _,guarded=select_sport_models(x,y,dates,incumbent=DummyClassifier(strategy='uniform'),incumbent_x=x)
        self.assertEqual(report['selected_members'],['accurate'])
        self.assertEqual(report['selected_validation_accuracy'],1.)
        individual={row['model']:row['validation'] for row in report['individual_models']}
        self.assertLess(individual['probability']['log_loss'],individual['accurate']['log_loss'])
        self.assertLessEqual(report['selected_validation_log_loss'],min(
            row['log_loss'] for row in report['baseline_validation'].values()))
        self.assertEqual(guarded['selected_members'],['probability'])
        self.assertLessEqual(guarded['selected_validation_log_loss'],guarded['incumbent_validation_log_loss']+1e-9)

    def test_lower_accuracy_trial_refits_incumbent_instead_of_blocking_refresh(self):
        from sports_validation import OutcomeClassifier
        games=[match(i,'basketball') for i in range(150)]
        with patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            incumbent,estimator=train(games,'basketball')
        comparison=deepcopy(incumbent['comparison'])
        comparison.update(selected_validation_log_loss=.4,incumbent_validation_log_loss=.5,
                          selected_validation_accuracy=.6,incumbent_validation_accuracy=.7,
                          incumbent_test=comparison['selected_test'],incumbent_class_test=comparison['class_test'])
        with patch('sports.select_sport_models',return_value=(OutcomeClassifier(LogisticRegression(),('away','home')),comparison)):
            bundle,_=train(games,'basketball',incumbent,estimator)
        self.assertFalse(bundle['comparison']['feature_trial']['accepted'])
        self.assertEqual(bundle['comparison']['selected_validation_accuracy'],.7)
        self.assertEqual(bundle['comparison']['selected_validation_log_loss'],.5)
        self.assertEqual(bundle['comparison']['selected_test'],comparison['incumbent_test'])

    def test_better_probability_error_cannot_promote_lower_validation_accuracy(self):
        from sports_validation import VALIDATION_VERSION
        comparison={'selected_validation_log_loss':.5,'incumbent_validation_log_loss':.6,
                    'selected_validation_accuracy':.69,'incumbent_validation_accuracy':.7,
                    'validation_folds':[{}, {}, {}],
                    'baseline_validation':{'elo':{'log_loss':.6},'prior':{'log_loss':.7}}}
        candidate={'trained_through':'2026-01-01','validation_version':VALIDATION_VERSION,'comparison':comparison}
        incumbent={'trained_through':'2025-01-01'}
        decision=promotion_decision(candidate,incumbent)
        self.assertFalse(decision['accepted']);self.assertIn('winner accuracy',' '.join(decision['reasons']))
        comparison['selected_validation_accuracy']=.7
        self.assertTrue(promotion_decision(candidate,incumbent)['accepted'])
        comparison.pop('incumbent_validation_accuracy')
        self.assertFalse(promotion_decision(candidate,incumbent)['accepted'])
        candidate['validation_version']='forward_accuracy_blend_v4'
        self.assertFalse(promotion_decision(candidate,incumbent)['accepted'])

    def test_baseline_blend_preserves_draw_labels_and_matches_validation_probabilities(self):
        from sklearn.base import clone
        from sports_validation import OutcomeEnsemble, EloClassifier, aligned_prediction
        rng=np.random.default_rng(42);x=rng.normal(size=(120,10));classes=('away','draw','home')
        for outcomes in (['away','draw','home'],['away','home']):
            y=np.array(outcomes*(120//len(outcomes)))
            models=[('lr',LogisticRegression()),('elo',EloClassifier(classes))]
            blend=clone(OutcomeEnsemble(models,classes)).fit(x,y)
            expected=np.mean([aligned_prediction(clone(model).fit(x,y),x,False,classes) for _,model in models],axis=0)
            np.testing.assert_allclose(blend.predict_proba(x),expected,atol=1e-12)
            self.assertAlmostEqual(blend.estimators_[1].draw_rate_,(sum(y=='draw')+1)/(len(y)+3))

    def test_rescheduled_pick_is_unscored_in_board_archive_and_coverage(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=match(0,'tennis');p={'winner':'home','model_version':'original'}
            original_day=g['game_date'];g['game_date']='2024-01-02';g['start_time_utc']='2024-01-02T12:00:00+00:00'
            with h.ledger() as c:
                c.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',('tennis','atp',g['game_id'],original_day,json.dumps(p),None,'now'))
            self.assertEqual(h.recorded_predictions('tennis','atp',[g])[0]['pregame_result'],'not_scored')
            with patch.object(h,'board',return_value=([g],False)):
                board,_=h.estimates('tennis','atp',g['game_date'])
            self.assertEqual(board[0]['pregame_result'],'not_scored')
            coverage=h.coverage('tennis','atp',g['game_date'])
            self.assertEqual(coverage['predicted'],0);self.assertEqual(len(coverage['missing']),1)
            with h.ledger() as c:
                row=c.execute('SELECT prediction,result,game_date FROM picks').fetchone()
            self.assertEqual(json.loads(row['prediction']),p);self.assertEqual(row['game_date'],original_day)
            self.assertEqual(row['result'],'excluded')

    def test_stale_final_does_not_settle_predictions_or_live_observations(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=match(0);p={'winner':'home'}
            with h.ledger() as c:
                c.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',('football','eng.1',g['game_id'],g['game_date'],json.dumps(p),None,'now'))
                c.execute('INSERT INTO live_observations VALUES (?,?,?,?,?,?,?)',('football','eng.1',g['game_id'],'bucket','now','{}',None))
            with patch.object(h,'board',return_value=([g],True)):
                h.estimates('football','eng.1',g['game_date'])
            with h.ledger() as c:
                self.assertIsNone(c.execute('SELECT result FROM picks').fetchone()[0])
                self.assertIsNone(c.execute('SELECT result FROM live_observations').fetchone()[0])
            with patch.object(h,'board',return_value=([g],False)):
                h.estimates('football','eng.1',g['game_date'])
            with h.ledger() as c:self.assertEqual(c.execute('SELECT result FROM picks').fetchone()[0],g['winner'])

    def test_changed_participants_cannot_score_an_original_pick(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=match(0);p={'winner':'home','home':'different-team','away':g['away']}
            with h.ledger() as c:
                c.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',('football','eng.1',g['game_id'],g['game_date'],json.dumps(p),'home','now'))
                c.execute('INSERT INTO fixtures VALUES (?,?,?,?,?,?,?)',('football','eng.1',g['game_id'],g['game_date'],json.dumps(g),None,'now'))
            self.assertEqual(h.scores('football','eng.1')['summary']['scored'],0)
            self.assertEqual(h.coverage('football','eng.1',g['game_date'])['predicted'],0)
            self.assertEqual(h.recorded_predictions('football','eng.1',[g])[0]['pregame_result'],'not_scored')
            with patch.object(h,'board',return_value=([g],False)):
                board,_=h.estimates('football','eng.1',g['game_date'])
            self.assertEqual(board[0]['pregame_result'],'not_scored')
            with h.ledger() as c:self.assertEqual(c.execute('SELECT result FROM picks').fetchone()[0],'excluded')

    def test_corrected_final_updates_result_but_preserves_frozen_prediction(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=dict(match(0),winner='away');p={'winner':'home','model_version':'original'}
            with h.ledger() as c:
                c.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',('football','eng.1',g['game_id'],g['game_date'],json.dumps(p),'home','now'))
            with patch.object(h,'board',return_value=([g],False)):
                board,_=h.estimates('football','eng.1',g['game_date'])
            self.assertEqual(board[0]['pregame_result'],'false')
            with h.ledger() as c:
                row=c.execute('SELECT prediction,result FROM picks').fetchone()
            self.assertEqual(json.loads(row['prediction']),p);self.assertEqual(row['result'],'away')

    def test_retirement_without_explicit_winner_never_uses_set_lead(self):
        p=payload();m=p['events'][0]['competitions'][0];m['status']['type']['shortDetail']='Retired'
        m['competitors'][0].pop('winner')
        g=normalize(p,'tennis','atp')[0]
        self.assertIsNone(g['winner']);self.assertFalse(g['model_eligible'])
        m['competitors'][1]['winner']=True
        g=normalize(p,'tennis','atp')[0]
        self.assertEqual(g['winner'],'away');self.assertEqual(g['result_type'],'retired')

    def test_cancelled_source_correction_replaces_old_played_history(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);p=payload('nba');g=normalize(p,'basketball','nba')[0]
            d=h.directory('basketball','nba');d.mkdir(parents=True);atomic_json([g],d/'history.json')
            p['events'][0]['competitions'][0]['status']['type']['shortDetail']='Cancelled'
            with patch('sports.download',return_value=p),patch.object(h,'fit',return_value={'report':{}}):
                h.refresh('basketball','nba','2026-10-22','2026-10-23')
            saved=h.history('basketball','nba')
            self.assertEqual(len(saved),1);self.assertEqual(saved[0]['state'],'CANCELLED');self.assertFalse(saved[0]['model_eligible'])

    def test_capped_year_checks_earlier_days_for_missing_matches(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);seen=[]
            def get(url):
                seen.append(url);p=payload('nba');event=p['events'][0];event['season']['year']=2024
                day='01' if 'dates=20240101' in url else '02'
                event['competitions'][0].update(id='day'+day,date='2024-01-'+day+'T12:00Z')
                if 'dates=2024&' in url:p['events']=[event]*1000
                return p
            with patch('sports.download',side_effect=get),patch.object(h,'fit',return_value={'report':{}}):
                h.refresh('basketball','nba','2024-01-01','2024-01-02')
            self.assertEqual(len(seen),3)
            self.assertEqual({g['game_id'] for g in h.history('basketball','nba')},{'day01','day02'})

    def test_probability_calibration_requires_earlier_evidence_and_preserves_ranking(self):
        p=np.tile([.01,.99],(400,1));y=np.array(['home']*240+['away']*160);classes=np.array(['away','home'])
        self.assertEqual(fit_temperature(p[:20],y[:20],classes),1.)
        value=fit_temperature(p,y,classes);self.assertGreater(value,1.)
        q=temperature_scale(p,value)
        np.testing.assert_allclose(q.sum(axis=1),1.)
        np.testing.assert_equal(q.argmax(axis=1),p.argmax(axis=1))
        from model_selection import scores
        self.assertLess(scores(y,q,classes)['log_loss'],scores(y,p,classes)['log_loss'])

    def test_context_refresh_race_keeps_the_signature_of_the_actual_inputs(self):
        import hashlib
        with TemporaryDirectory() as td:
            h=SportsHub(td);path=h.directory('football','esp.1')/'history.json';path.parent.mkdir(parents=True)
            old=dict(match(0),game_id='foreign-old');new=dict(match(1),game_id='foreign-new')
            atomic_json([old],path);original=Path.read_bytes;changed=False
            def read(p):
                nonlocal changed
                raw=original(p)
                if p==path and not changed:
                    changed=True;atomic_json([new],path)
                return raw
            with patch.object(Path,'read_bytes',read):
                games,signature=h.training_history('football','eng.1',[match(2)])
            self.assertIn('foreign-old',{g['game_id'] for g in games})
            self.assertNotIn('foreign-new',{g['game_id'] for g in games})
            self.assertNotEqual(signature,h.context_signature('football','eng.1'))

    def test_overnight_live_capture_is_revisited_without_a_pregame_pick(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);old=(datetime.now(timezone.utc)-timedelta(days=1)).date().isoformat()
            g=dict(match(0),game_date=old)
            with h.ledger() as c:
                c.execute('INSERT INTO fixtures VALUES (?,?,?,?,?,?,?)',('football','eng.1','0',old,json.dumps(g),None,'now'))
                c.execute('INSERT INTO live_observations VALUES (?,?,?,?,?,?,?)',('football','eng.1','0','bucket','now','{}',None))
            with patch.object(h,'estimates',return_value=([],False)) as capture,patch.object(h,'prepare'):
                h.capture_competition('football','eng.1')
            self.assertIn(old,[call.args[2] for call in capture.call_args_list])

    def test_sign_in_preserves_sport_for_email_and_social_without_open_redirects(self):
        from io import BytesIO
        from types import SimpleNamespace
        import app,auth
        from production import WSGIHandler
        target='/performance?sport=basketball&competition=nba&day=2026-10-23'
        self.assertEqual(app.sport_return_destination(target),target)
        for unsafe in ('https://evil.test/?sport=tennis','//evil.test/?sport=tennis','http://[/?sport=tennis',
                       '/api/auth/logout?sport=tennis','/?sport=tennis&competition=nba','/?sport=tennis&team=bad%0d%0a'):
            self.assertIsNone(app.sport_return_destination(unsafe))
        service=app.LocalServer(('127.0.0.1',8000),app.AppHandler,SimpleNamespace(game_count=1,refreshed_at=None),False);service.server_port=8000
        env={'REQUEST_METHOD':'GET','PATH_INFO':'/performance','QUERY_STRING':'sport=basketball&competition=nba&day=2026-10-23',
             'HTTP_HOST':'127.0.0.1:8000','REMOTE_ADDR':'127.0.0.1','wsgi.input':BytesIO(b'')}
        try:
            response=WSGIHandler(env,service)
            self.assertTrue(dict(response.response_headers)['Location'].startswith('/login?next='))
            cookie=next(v.split(';')[0] for k,v in response.response_headers if k=='Set-Cookie')
            body=json.dumps({'email':'isolated@example.test','password':'not-a-real-account'}).encode()
            user={'id':'isolated','email':'isolated@example.test'}
            with patch.object(auth,'verify_user',return_value=user),patch.object(auth,'issue_session',return_value='isolated-token'):
                signed=WSGIHandler({**env,'PATH_INFO':'/api/auth/login','QUERY_STRING':'','REQUEST_METHOD':'POST',
                    'HTTP_COOKIE':cookie,'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(body)),'wsgi.input':BytesIO(body)},service)
            self.assertEqual(json.loads(signed.body)['redirect'],target)
            state='s'*32;nonce='n'*32
            with patch.object(auth,'consume_oauth_flow',return_value={'nonce':nonce,'linking_session':None}),\
                 patch.object(auth,'verified_profile',return_value={}),patch.object(auth,'verified_social_user',return_value=user),\
                 patch.object(auth,'issue_session',return_value='isolated-token'):
                social=WSGIHandler({**env,'PATH_INFO':'/api/auth/google/callback','QUERY_STRING':'state='+state+'&code=test',
                    'HTTP_COOKIE':cookie+'; '+app.OAUTH_COOKIE+'=google.'+state+'.'+nonce},service)
            self.assertEqual(dict(social.response_headers)['Location'],target)
        finally:service.server_close()

    def test_wtt_compression_limits_and_official_match_validation(self):
        raw=b'[{"ok": true}]'
        self.assertEqual(table_tennis.decode(b' \n'+raw,''),b' \n'+raw)
        self.assertEqual(table_tennis.decode(brotli.compress(raw),'br'),raw)
        self.assertEqual(table_tennis.decode(gzip.compress(raw),'gzip'),raw)
        with patch.object(table_tennis,'LIMIT',100),self.assertRaises(RuntimeError):
            table_tennis.decode(brotli.compress(b'x'*1000),'br')
        record={'subEventType':'Men Singles','match_card':{'eventId':'3251','documentCode':'TTEMSINGLES-----------FNL-000100----------',
            'resultStatus':'OFFICIAL','resultOverallScores':'3-1','matchDateTime':{'startDateUTC':'01/01/2024 12:00:00'},
            'competitiors':[{'competitorType':'H','competitiorId':'1','competitiorName':'A'},
                            {'competitorType':'A','competitiorId':'2','competitiorName':'B'}]}}
        event={'eventId':3251,'eventName':'Verified event'}
        games,bad=table_tennis.normalize([record],event,'MS');self.assertEqual(len(games),1);self.assertFalse(bad)
        self.assertEqual(games[0]['winner'],'home');self.assertEqual(games[0]['start_time_utc'],'2024-01-01T12:00:00+00:00')
        self.assertEqual(table_tennis.normalize([record],event,'WS'),([],[]))
        invalid=deepcopy(record);invalid['match_card']['eventId']='other'
        games,bad=table_tennis.normalize([invalid],event,'MS');self.assertFalse(games);self.assertEqual(len(bad),1)

    def test_live_observations_are_real_fresh_states_and_settle_by_match(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);now=datetime.now(timezone.utc)
            g=dict(match(0),state='LIVE',game_date=now.date().isoformat(),start_time_utc=(now-timedelta(minutes=1)).isoformat())
            with patch('sports.datetime',wraps=datetime) as clock:
                clock.now.return_value=now
                with patch.object(h,'board',return_value=([g],False)):
                    h.estimates('football','eng.1',g['game_date']);h.estimates('football','eng.1',g['game_date'])
                with patch.object(h,'board',return_value=([g],True)):h.estimates('football','eng.1',g['game_date'])
                final=dict(g,state='OFF',winner='home')
                with patch.object(h,'board',return_value=([final],False)):h.estimates('football','eng.1',g['game_date'])
            with h.ledger() as c:
                rows=c.execute('SELECT snapshot,result FROM live_observations').fetchall()
            self.assertEqual(len(rows),1);self.assertEqual(rows[0]['result'],'home')
            self.assertEqual(json.loads(rows[0]['snapshot'])['game_id'],g['game_id'])

    def test_rejected_candidate_keeps_the_active_pointer(self):
        from sklearn.dummy import DummyClassifier
        with TemporaryDirectory() as td,patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            h=SportsHub(td);games=[match(i) for i in range(150)];h.fit('football','eng.1',games)
            p=h.directory('football','eng.1')/'active.json';before=p.read_bytes()
            candidate={'sport':'football','feature_version':FEATURE_VERSION,'symmetric':False,'trained_through':'2000-01-01',
                       'report':{'test_accuracy':.1,'test_log_loss':9},'comparison':{}}
            fitted=DummyClassifier().fit(np.zeros((4,10)),['home','away','home','away'])
            with patch('sports.train',return_value=(candidate,fitted)):
                result=h.fit('football','eng.1',games)
            self.assertFalse(result['promotion']['accepted']);self.assertEqual(p.read_bytes(),before)

    def test_no_play_and_phase_are_explicit_without_erasing_history(self):
        p=payload();p['events'][0]['competitions'][0]['status']['type']['shortDetail']='Walkover'
        g=normalize(p,'tennis','atp')[0]
        self.assertFalse(g['model_eligible']);self.assertEqual(g['result_type'],'no_play');self.assertEqual(g['winner'],'home')
        g=result_policy(dict(match(sport='rugby'),game_id='292921',home_score=0,away_score=0,winner='draw'),'rugby')
        self.assertEqual(g['state'],'CANCELLED');self.assertFalse(g['model_eligible'])
        real=result_policy(dict(match(sport='rugby'),game_id='real',home_score=0,away_score=0,winner='draw'),'rugby')
        self.assertTrue(real['model_eligible'])
        g=normalize(payload('nba','preseason'),'basketball','nba')[0]
        self.assertEqual(g['season_phase'],'preseason');self.assertFalse(g['model_eligible'])

    def test_tennis_refresh_uses_daily_requests_and_deduplicates(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);seen=[]
            def get(url):
                self.assertNotIn('20261022-20261023',url);seen.append(url)
                p=payload();day='23' if '20261023' in url else '22'
                p['events'][0]['competitions'][0].update(id='day'+day,date='2026-10-'+day+'T12:00Z')
                return p
            with patch('sports.download',side_effect=get),patch.object(h,'fit',return_value={'report':{'ok':True}}):
                h.refresh('tennis','atp','2026-10-22','2026-10-23')
            self.assertEqual(len(seen),2)
            self.assertEqual(len(h.history('tennis','atp')),2)
            c=json.loads((h.directory('tennis','atp')/'coverage.json').read_text())
            self.assertEqual(c['verified_days'],['2026-10-22','2026-10-23'])

    def test_completed_collector_records_reach_history_even_if_source_omits_them(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=match(0,'tennis')
            with h.ledger() as c:c.execute('INSERT INTO fixtures VALUES (?,?,?,?,?,?,?)',('tennis','atp',g['game_id'],g['game_date'],json.dumps(g),None,'now'))
            with patch('sports.download',return_value={'leagues':[{'slug':'atp'}],'events':[]}),patch.object(h,'fit',return_value={'report':{}}):
                h.refresh('tennis','atp','2024-01-01','2024-01-01')
            self.assertEqual(h.history('tennis','atp')[0]['game_id'],g['game_id'])

    def test_frozen_inputs_survive_history_repairs_and_fail_closed_on_tampering(self):
        with TemporaryDirectory() as td,patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            h=SportsHub(td);d=h.directory('football','eng.1');d.mkdir(parents=True)
            games=[match(i) for i in range(150)];atomic_json(games,d/'history.json');h.fit('football','eng.1')
            day=datetime.now(timezone.utc).date().isoformat();p=h.predict('football','eng.1','0','3',day)
            for g in games:g['home_score']=100;g['winner']='away'
            atomic_json(games,d/'history.json');h._profile_cache.clear()
            q=h.predict('football','eng.1','0','3',day)
            self.assertEqual(p['home_probability'],q['home_probability']);self.assertEqual(p['input_features'],q['input_features'])
            b=h.model('football','eng.1');f=d/'releases'/b['_release']/'input-history.json.gz';f.write_bytes(b'broken');h._profile_cache.clear()
            with self.assertRaises(RuntimeError):h.predict('football','eng.1','0','3',day)

    def test_promotion_rejects_missing_evidence_and_older_cutoff(self):
        b={'trained_through':'2024-01-01','comparison':{}}
        self.assertFalse(promotion_decision(b)['accepted'])
        comparison={'selected_validation_log_loss':.5,'incumbent_validation_log_loss':.6,'validation_folds':[{}, {}, {}],
                    'baseline_validation':{'elo':{'log_loss':.6},'prior':{'log_loss':.7}}}
        b['comparison']=comparison
        self.assertTrue(promotion_decision(b)['accepted'])
        self.assertFalse(promotion_decision(b,{'trained_through':'2025-01-01'})['accepted'])
        comparison['selected_validation_log_loss']=.8
        self.assertFalse(promotion_decision(b)['accepted'])

    def test_test_labels_cannot_change_selection_or_promotion(self):
        rng=np.random.default_rng(10);x=rng.normal(size=(180,10));y=np.where(x[:,0]>0,'home','away')
        dates=[(datetime(2024,1,1,tzinfo=timezone.utc)+timedelta(days=i)).isoformat() for i in range(180)]
        with patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            _,a=select_sport_models(x,y,dates,symmetric=True)
            changed=y.copy();changed[144:]=np.where(y[144:]=='home','away','home')
            _,b=select_sport_models(x,changed,dates,symmetric=True)
        self.assertEqual(a['selected_members'],b['selected_members'])
        self.assertEqual(a['selected_validation_log_loss'],b['selected_validation_log_loss'])
        self.assertEqual(a['selected_validation_accuracy'],b['selected_validation_accuracy'])
        self.assertEqual(len(a['validation_folds']),3)
        self.assertEqual(len(a['configurations']),3)
        self.assertEqual({tuple(row['members']) for row in a['configurations']},
                         {('lr',),('lr','prior'),('lr','elo')})

    def test_rare_draws_do_not_require_fake_training_examples(self):
        games=[match(i,'football') for i in range(150)];games[-1]['winner']='draw'
        with patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            bundle,model=train(games,'football')
        self.assertEqual(list(model.classes_),['away','draw','home'])
        from model_selection import predicted
        p=predicted(model,np.zeros((1,len(bundle['features']))))
        self.assertAlmostEqual(float(p.sum()),1)
        self.assertTrue(np.isfinite(p).all())

    def test_context_has_no_future_or_same_day_result_leakage(self):
        own=[match(i) for i in range(5)];ctx=dict(match(0),_model_target=False,game_id='context')
        ctx.update(start_time_utc='2024-01-02T18:00:00+00:00',game_date='2024-01-02',home=own[1]['home'])
        combined=own+[ctx];a=feature_rows(combined,'football')[0]
        ctx['home_score']=99;ctx['winner']='away';b=feature_rows(own+[ctx],'football')[0]
        np.testing.assert_allclose(a[:2],b[:2]);self.assertFalse(np.allclose(a[2:],b[2:]))
        self.assertEqual(len(a),len(own))
        with TemporaryDirectory() as td:
            h=SportsHub(td)
            self.assertIn('esp.1',h.context_competitions('football','eng.1'))
            self.assertNotIn('fifa.world',h.context_competitions('football','eng.1'))

    def test_metrics_compare_only_frozen_baseline_cohorts(self):
        p={'winner':'home','home_probability':.7,'away_probability':.3,'baselines':{'elo':{'home':.6,'away':.4}}}
        old={'winner':'away','home_probability':.4,'away_probability':.6}
        m=prediction_metrics([(p,'home'),(old,'home')])
        self.assertEqual(m['scored'],2);self.assertEqual(m['baselines']['elo']['scored'],1)
        self.assertEqual(m['accuracy'],.5);self.assertLess(m['accuracy_interval95'][0],.5)
        self.assertEqual(sum(b['scored'] for b in m['confidence_bins']),2)

    def test_cancelled_picks_settle_excluded_without_rewriting_the_pick(self):
        with TemporaryDirectory() as td:
            h=SportsHub(td);g=dict(match(1,'rugby'),game_id='292921',winner='draw')
            p={'winner':'home','model_version':'original'}
            with h.ledger() as c:c.execute('INSERT INTO picks VALUES (?,?,?,?,?,?,?)',('rugby','164205',g['game_id'],g['game_date'],json.dumps(p),None,'now'))
            with patch.object(h,'board',return_value=([g],False)):h.estimates('rugby','164205',g['game_date'])
            with h.ledger() as c:row=c.execute('SELECT prediction,result FROM picks').fetchone()
            self.assertEqual(json.loads(row['prediction']),p);self.assertEqual(row['result'],'excluded')
            self.assertEqual(h.scores('rugby','164205')['excluded'],1)


if __name__=='__main__':main()


from unittest import skip


@skip('Rugby retired from the website on 2026-11-19 (user request); code kept for re-enabling.')
class ExtraFeedChecks(TestCase):
    def test_rugby_internationals_include_nations_championship_feed(self):
        from sports import feeds
        self.assertEqual(feeds('rugby', '289234'), ('289234', '17567'))
        self.assertEqual(feeds('rugby', '180659'), ('180659',))
        home={'id':'1','type':'team','homeAway':'home','team':{'id':'1','displayName':'England','abbreviation':'ENG'},'score':'45','winner':True}
        away={'id':'2','type':'team','homeAway':'away','team':{'id':'2','displayName':'Australia','abbreviation':'AUS'},'score':'22'}
        event={'season':{'year':2026},'competitions':[{'id':'m1','date':'2026-11-08T15:10Z','status':{'type':{'completed':True,'shortDetail':'FT'}},'competitors':[home,away]}]}
        payload={'leagues':[{'slug':'17567'}],'events':[event]}
        game=normalize(payload,'rugby','289234','17567')[0]
        self.assertEqual((game['provider_league'],game['home_score'],game['away_score']),('17567',45,22))
        with self.assertRaises(ValueError):
            normalize(payload,'rugby','180659','17567')   # not merged into Six Nations
        with self.assertRaises(ValueError):
            normalize(payload,'rugby','289234')           # wrong league for the primary feed


@skip('Rugby retired from the website on 2026-11-19 (user request); code kept for re-enabling.')
class OptionalFeedChecks(TestCase):
    def test_extra_league_failure_does_not_break_board(self):
        from unittest.mock import patch
        import sports
        hub = sports.SportsHub()
        main = {'leagues':[{'slug':'289234','calendar':[]}],'events':[]}
        def fake(url, headers=None):
            if '/17567/' in url:
                raise RuntimeError('gone')
            return main
        with patch.object(sports, 'download', side_effect=fake):
            games, stale = hub.board('rugby', '289234', '2026-01-05')
        self.assertEqual((games, stale), ([], False))
