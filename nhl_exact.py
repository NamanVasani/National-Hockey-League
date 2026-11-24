"""Strict NHL exact-score inference, recovery collection and chronological research."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import json
import logging
from pathlib import Path
import shutil
import threading
import time
import uuid
from zoneinfo import ZoneInfo

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_features import FEATURE_NAMES, MIN_SAMPLES, final_scores, score_day, score_features
from goal_performance import metrics, nhl_joint_probabilities
from nhl_exact_distribution import exact_forecast, final_grid
from nhl_player_features import FEATURES, PlayerHistory, cache_games, roster_ids, shift_exposure
from nhl_starter_model import aligned_stats, read_stats
from nhl_telemetry import Telemetry, moment
from update_data import PROJECT_DIR, WEB_API_BASE, atomic_json, fetch_json, current_season

POLICY='nhl_strict_exact_v1'
SOURCES=('nhl_exact.py','nhl_exact_distribution.py','nhl_player_features.py','nhl_telemetry.py','goal_features.py',
         'nhl_starter_model.py','nhl_shot_quality.py','nhl_distribution.py')


def fingerprints():
    return {name:hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in SOURCES}


LOADED_FINGERPRINTS=fingerprints()


def stage_parameters(outcomes):
    ties=[r for r in outcomes if r['settled_in'] in ('OT','SO')]
    def home_fraction(rows):
        return (sum(r['score'][0]>r['score'][1] for r in rows)+10)/(len(rows)+20)
    ot=[r for r in ties if r['settled_in']=='OT']; so=[r for r in ties if r['settled_in']=='SO']
    return {'shootout_given_tie':(len(so)+1)/(len(ties)+2),'home_ot':home_fraction(ot),'home_so':home_fraction(so)}


def parameters_for(rates, fitted):
    # Shared intensity changes with predicted regulation pace, preserving both marginals.
    return {**{k:fitted[k] for k in ('shootout_given_tie','home_ot','home_so')},
            'shared_fraction':float(min(.8,fitted['shared_fraction']*np.clip(sum(rates)/6,.5,1.5)))}


def scorecard(actual,rates,parameters):
    points=[]; probability=[]; five=[]
    for target,rate in zip(actual,rates):
        axis,mass,_,_=final_grid(rate,**parameters_for(rate,parameters))
        points.append(np.unravel_index(mass.argmax(),mass.shape))
        probability.append(float(mass[tuple(target.astype(int))]) if target.max()<len(axis) else 0.)
        five.append([mass[axis>=5,:].sum(),mass[:,axis>=5].sum()])
    point=np.asarray(points); result=metrics(actual,point,1)
    result['joint_log_loss']=float(-np.log(np.maximum(probability,np.finfo(float).tiny)).mean())
    result['five_plus_brier']=float(np.mean((np.asarray(five)-(actual>=5))**2))
    return result,point


def collect_history(service,fixtures,root):
    """Catch up completed history; no historical roster is promoted to pregame evidence."""
    from nhl_shot_quality import ROOT as SHOTS
    from nhl_starter_model import refresh_current
    from update_data import fetch_season_games,current_season
    from check_goal_predictions import CACHE,official_results
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    refresh_current(service.root/'starters')
    season=current_season(); registry=fetch_season_games(season); official_results(registry,season)
    atomic_json({'fetched_at':datetime.now(timezone.utc).isoformat(),'rows':registry},CACHE/f'{season}.json')
    history=service.load('nhl','nhl')[2]
    selected={}
    for team in {game[side] for game in fixtures for side in ('home','away')}:
        for game in [g for g in history if team in (g['home'],g['away'])][-35:]:
            selected[str(game['game_id'])]=game
    raw_shifts=root/'shift-sources'; shifts=root/'shifts'
    raw_shifts.mkdir(parents=True,exist_ok=True,mode=0o700); shifts.mkdir(exist_ok=True,mode=0o700)
    def one(game):
        key=str(game['game_id']); path=SHOTS/'official'/f'{key}.json.gz'
        if not path.exists():
            payload=fetch_json(f'{WEB_API_BASE}/gamecenter/{key}/play-by-play',timeout=12)
            from nhl_shot_quality import modern_shots
            modern_shots(payload,{'id':int(key),'season':game['season'],'homeScore':game['home_score'],
                'visitingScore':game['away_score'],'homeTeamId':payload['homeTeam']['id'],'visitingTeamId':payload['awayTeam']['id']})
            atomic_json(payload,root/f'.pbp-{key}.json')
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            temporary=path.with_suffix('.pending'); temporary.write_bytes(gzip.compress(json.dumps(payload).encode(),mtime=0)); temporary.replace(path)
            (root/f'.pbp-{key}.json').unlink()
        payload=json.loads(gzip.decompress(path.read_bytes()))
        target=shifts/f'{key}.json'
        if not target.exists():
            source=raw_shifts/f'{key}.json'
            if source.exists():
                raw=json.loads(source.read_text())
                try: shift_exposure(raw['payload'],payload['rosterSpots'],key)
                except ValueError:
                    previous=source.with_name(source.stem+'-'+hashlib.sha256(source.read_bytes()).hexdigest()[:12]+'.rejected.json')
                    if not previous.exists(): shutil.copyfile(source,previous)
                    raw={'source':raw['source'],'observed_at':datetime.now(timezone.utc).isoformat(),
                         'payload':fetch_json(raw['source'],timeout=12)}
                    atomic_json(raw,source)
            else:
                url=f'https://api.nhle.com/stats/rest/en/shiftcharts?cayenneExp=gameId={key}&limit=-1'
                raw={'source':url,'observed_at':datetime.now(timezone.utc).isoformat(),'payload':fetch_json(url,timeout=12)}
                atomic_json(raw,source)
            exposure=shift_exposure(raw['payload'],payload['rosterSpots'],key)
            atomic_json({**exposure,'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()},target)
        return key
    errors=[]; collected=0
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks={pool.submit(one,game):key for key,game in selected.items()}
        for task in as_completed(tasks):
            try: task.result(); collected+=1
            except (RuntimeError,ValueError,OSError,KeyError) as exc: errors.append({'game_id':tasks[task],'error':str(exc)})
    cache=cache_games(history,SHOTS/'official',root/'features',SHOTS)
    result={'selected_history_games':len(selected),'shift_games':collected,'errors':errors,'player_cache':cache}
    atomic_json(result,root/'history-collection.json')
    return result


class ExactEngine:
    def __init__(self,service):
        self.service=service; self.root=service.root/'exact'; self.telemetry=Telemetry(service.root)
        self._lock=threading.Lock(); self.checked=-60.; self.status={'state':'not_collected'}; self._runtime=None
        self._feature_lock=threading.Lock(); self._player_cache=None

    def cycle(self):
        if time.monotonic()-self.checked<60 or not self._lock.acquire(blocking=False):
            return self.status
        try:
            self.status=self.telemetry.collect(self.service.nhl_predictor())
            self.status.update(self.qualification_status())
            if self.status['model_state']=='invalid_forecasts_withheld':
                self.status['errors'].append(self.status['model_error'])
            self.status['state']='failed' if self.status['errors'] else 'collecting'
            atomic_json(self.status,self.root/'collection.json')
            return self.status
        except Exception as exc:
            self.status={'state':'failed','errors':[str(exc)],'checked_at':datetime.now(timezone.utc).isoformat()}
            raise
        finally:
            self.checked=time.monotonic(); self._lock.release()

    def runtime(self):
        manifest=self.root/'active.json'
        if not manifest.exists():
            raise ValueError('No correlated, player-aware model has passed the walk-forward and input-availability gates.')
        pointer=json.loads(manifest.read_text())
        import re
        if (not isinstance(pointer,dict) or not isinstance(pointer.get('release'),str)
                or not re.fullmatch(r'[a-f0-9]{32}',pointer['release'])):
            raise ValueError('Invalid exact-score release.')
        version=pointer['release']
        directory=self.service.directory('nhl','nhl')/'releases'/version
        raw=(directory/'report.json').read_bytes(); report=json.loads(raw)
        if (not isinstance(report,dict) or hashlib.sha256(raw).hexdigest()!=pointer.get('report_sha256')
                or report.get('qualified') is not True or report.get('version')!=version
                or report.get('policy')!=POLICY or report.get('code_sha256')!=fingerprints()
                or hashlib.sha256((directory/'model.joblib').read_bytes()).hexdigest()!=report.get('artifact_sha256')):
            raise ValueError('Exact-score release integrity or qualification failed.')
        if self._runtime and self._runtime[0]==version and self._runtime[2]!=report:
            raise ValueError('Exact-score release changed after loading.')
        if not self._runtime or self._runtime[0]!=version:
            self._runtime=version,joblib.load(directory/'model.joblib'),report
        return self._runtime[1:]

    def qualification_status(self):
        if not (self.root/'active.json').exists():
            return {'qualified_model_active':False,'model_state':'unqualified_forecasts_withheld',
                    'model_error':'No qualified exact-score model is active.'}
        try:
            self.runtime()
        except Exception:
            # Health endpoints must expose an unusable published model without leaking local paths.
            return {'qualified_model_active':False,'model_state':'invalid_forecasts_withheld',
                    'model_error':'Published exact-score model failed integrity or qualification checks.'}
        return {'qualified_model_active':True,'model_state':'qualified','model_error':None}

    def feature_inputs(self,game,preflight):
        active={side:roster_ids(preflight['roster'][side],preflight['payloads'][side+'_roster']) for side in ('home','away')}
        starters=[]
        for side in ('home','away'):
            match=[p['id'] for p in active[side] if p['position']=='G' and p['starter']]
            if len(match)!=1: raise ValueError('A unique confirmed starter is required per side.')
            starters.append(match[0])
        _,report,history,feature_builder=self.service.load('nhl','nhl')
        paths=(self.service.root/'starters/seasons',self.root/'features',self.root/'shifts')
        # Collectors replace source files atomically; directory times invalidate the cached history.
        def signature():
            return (report['version'],tuple(path.stat().st_mtime_ns if path.exists() else None for path in paths))
        with self._feature_lock:
            key=signature()
            if self._player_cache is None or self._player_cache[0]!=key:
                rows,_=read_stats(self.service.root/'starters'); _,appearances,_=aligned_stats(history,rows)
                self._player_cache=(key,PlayerHistory(history,self.root/'features',appearances,self.root/'shifts'))
            extra,details=self._player_cache[1].features(game,active,starters)
            if signature()!=key:
                self._player_cache=None
                raise ValueError('Player-history sources changed during feature construction; retry with fresh inputs.')
        base,samples=feature_builder(game)
        missing=[name for name,value in zip(FEATURES,extra) if not np.isfinite(value)]
        if min(samples.values())<MIN_SAMPLES: missing.append('30 verified prior team matches')
        return np.r_[base,extra], {'names':FEATURE_NAMES+FEATURES,
            'values':[float(x) if np.isfinite(x) else None for x in np.r_[base,extra]],
            'player_context':details,'missing_critical_features':missing,'samples':samples}

    def forecast(self,game):
        gate=self.telemetry.preflight(game)
        if not gate['passed']: raise ValueError('; '.join(gate['blockers']))
        model,report=self.runtime()
        if report['data_cutoff']>=score_day(game,'nhl').isoformat():
            raise ValueError('Exact model includes results too recent for this game.')
        vector,inputs=self.feature_inputs(game,gate)
        if inputs['missing_critical_features']:
            raise ValueError('Missing critical player features: '+', '.join(inputs['missing_critical_features']))
        with threadpool_limits(limits=1): rates=np.maximum(1e-8,model['rates'].predict([vector])[0])
        result=exact_forecast(rates,parameters_for(rates,report['parameters']))
        checked=self.telemetry.preflight(game)
        if not checked['passed'] or checked['sources']!=gate['sources']:
            raise ValueError('Telemetry changed or expired during inference; retry with fresh evidence.')
        return {**result,**{key:game[key] for key in ('home','away','home_name','away_name')},
            'date':game['start_time_utc'][:10],'feature_date':score_day(game,'nhl').isoformat(),
            'kind':'pregame','unit':'goals','model_version':report['version'],'model_policy':POLICY,
            'model_name':'player_ridge_bivariate_regulation_ot_so','data_cutoff':report['data_cutoff'],
            'samples':inputs['samples'],'feature_inputs':inputs,'pregame_evidence':{**gate['roster'],'used_by_model':True},
            'telemetry_sources':gate['sources'],'computed_at':datetime.now(timezone.utc).isoformat()}

    def dry_run(self,games):
        records=[]
        for game in games:
            gate=self.telemetry.preflight(game); blockers=list(gate['blockers']); prediction=None
            inputs={'names':FEATURE_NAMES+FEATURES,'values':None,'missing_critical_features':list(gate['blockers'])}
            try:
                if gate['passed']:
                    _,inputs=self.feature_inputs(game,gate)
                    blockers.extend('Missing feature: '+key for key in inputs['missing_critical_features'])
                self.runtime()
            except (ValueError,RuntimeError,OSError) as exc: blockers.append(str(exc))
            if not blockers:
                try: prediction=self.forecast(game)
                except (ValueError,RuntimeError,OSError) as exc: blockers.append(str(exc))
            records.append({'game_id':str(game['game_id']),'home':game['home'],'away':game['away'],
                'start_time_utc':game['start_time_utc'],'status':'forecast' if prediction else 'blocked',
                'blockers':blockers,'feature_inputs':inputs,'source_observations':gate['sources'],
                'prediction':prediction,'exact_score':prediction['score'] if prediction else None,
                'exact_match_probability':prediction['exact_match_probability'] if prediction else None,
                'expected_goal_error':prediction['expected_goal_error'] if prediction else None})
        return {'created_at':datetime.now(timezone.utc).isoformat(),'policy':POLICY,'games':records,
                'forecast_count':sum(r['prediction'] is not None for r in records),'blocked_count':sum(bool(r['blockers']) for r in records),
                'note':'Blocked fixtures have no invented probabilities or score. Dry runs never capture or overwrite picks.'}


def evaluate(service,output):
    if fingerprints()!=LOADED_FINGERPRINTS:
        raise ValueError('Scoring source changed during collection; rerun evaluation in a fresh process.')
    from goal_prediction import eligible
    from nhl_matchup_model import official_targets
    from check_goal_predictions import CACHE,official_results
    output=Path(output); output.mkdir(parents=True,exist_ok=True,mode=0o700)
    incumbent,source,history,_=service.load('nhl','nhl')
    values,actual,games,_=score_features(eligible(history),'nhl')
    regulation=official_targets(games,actual)
    outcomes={}
    for season in sorted({g['season'] for g in games}):
        outcomes.update(official_results(json.loads((CACHE/f'{season}.json').read_text())['rows'],season))
    rows,_=read_stats(service.root/'starters'); starters,appearances,_=aligned_stats(games,rows)
    root=service.root/'exact'; player_history=PlayerHistory(games,root/'features',appearances,root/'shifts')
    extra=np.full((len(games),len(FEATURES)),np.nan); available=np.zeros(len(games),dtype=bool)
    for i,game in enumerate(games):
        path=root/'features'/f'{game["game_id"]}.json'
        if path.exists() and str(game['game_id']) in starters:
            cached=json.loads(path.read_text()); active={}
            for side in ('home','away'):
                active[side]=[{'id':int(p),'position':v['position']} for p,v in cached['teams'][side]['players'].items()]
            extra[i],_=player_history.features(game,active,starters[str(game['game_id'])]); available[i]=True
    augmented=np.column_stack((values,extra)); seasons=np.array([g['season'] for g in games])
    days=np.array([score_day(g,'nhl').isoformat() for g in games],dtype='datetime64[D]')
    supported=(values[:,3]>=MIN_SAMPLES)&(values[:,7]>=MIN_SAMPLES)
    complete=sorted(s for s in set(seasons[available&supported]) if s<current_season())
    if len(complete)<5: raise ValueError('Five completed seasons with player context are required for nested walk-forward validation.')
    validation=complete[-4:-1]; test=complete[-1]; folds=[]; candidate_parts=[]; reference_parts=[]; targets=[]; day_parts=[]
    template=incumbent['pregame'] if isinstance(incumbent,dict) else incumbent
    def rate_model(alpha):
        return make_pipeline(SimpleImputer(strategy='median',add_indicator=True,keep_empty_features=True),StandardScaler(),Ridge(alpha=alpha))
    def fit_rates(training,testing,alpha):
        model=rate_model(alpha); model.fit(augmented[training],regulation[training]); return model,np.maximum(1e-8,model.predict(augmented[testing]))
    def stage(training): return stage_parameters([outcomes[str(g['game_id'])] for g,ok in zip(games,training) if ok])
    def one_fold(season):
        inner=complete[complete.index(season)-1]
        training=supported&available&(seasons<inner); tuning=supported&available&(seasons==inner)
        testing=supported&available&(seasons==season)
        if min(training.sum(),tuning.sum(),testing.sum())<100: raise ValueError('Insufficient supported games in a chronological fold.')
        choices=[]; stages=stage(training)
        for alpha in (10,100):
            _,rates=fit_rates(training,tuning,alpha)
            for shared in (0.,.10,.25):
                params={**stages,'shared_fraction':shared}; score,_=scorecard(actual[tuning],rates,params)
                choices.append((score['exact_match_accuracy'],-score['joint_log_loss'],alpha,shared))
        _,_,alpha,shared=max(choices)
        before=supported&available&(seasons<season); model,rates=fit_rates(before,testing,alpha)
        params={**stage(before),'shared_fraction':shared}; candidate,points=scorecard(actual[testing],rates,params)
        ref=clone(template); full=supported&(seasons<season); ref.fit(values[full],actual[full])
        ref_rates=np.maximum(1e-8,ref.predict(values[testing])); ref_points=final_scores(ref_rates,'nhl')
        reference=metrics(actual[testing],ref_points,1)
        reference['joint_log_loss']=float(-np.log(np.maximum(nhl_joint_probabilities(ref_rates,actual[testing]),np.finfo(float).tiny)).mean())
        return model,params,testing,candidate,reference,points,ref_points,alpha
    with threadpool_limits(limits=1):
        for season in validation:
            model,params,mask,candidate,reference,points,ref_points,alpha=one_fold(season)
            folds.append({'season':int(season),'inner_validation_season':int(complete[complete.index(season)-1]),
                'alpha':alpha,'parameters':params,'candidate':candidate,'reference':reference})
            candidate_parts.append(points); reference_parts.append(ref_points); targets.append(actual[mask]); day_parts.append(days[mask])
            print('Walk-forward exact',season,candidate['exact_match_accuracy'],reference['exact_match_accuracy'],flush=True)
        y=np.concatenate(targets); cp=np.concatenate(candidate_parts); rp=np.concatenate(reference_parts)
        candidate=metrics(y,cp,1); reference=metrics(y,rp,1)
        groups=np.concatenate(day_parts).astype(int)//7; unique=np.unique(groups)
        deltas=(cp==y).all(axis=1).astype(float)-(rp==y).all(axis=1)
        grouped=[deltas[groups==g] for g in unique]; rng=np.random.default_rng(42)
        sums=np.array([g.sum() for g in grouped]); counts=np.array([len(g) for g in grouped])
        sampled=rng.integers(0,len(unique),size=(2000,len(unique)))
        interval=np.quantile(sums[sampled].sum(axis=1)/counts[sampled].sum(axis=1),[.025,.975]).tolist()
        checks={'exact_hit_gain_lower_bound_positive':interval[0]>0,'goal_mae_not_worse':candidate['mae']<=reference['mae'],
            'joint_loss_not_worse':sum(f['candidate']['joint_log_loss']*f['candidate']['games'] for f in folds)<=sum(f['reference']['joint_log_loss']*f['reference']['games'] for f in folds),
            'complete_player_features':bool(np.isfinite(extra[supported&available&np.isin(seasons,validation)]).all()),
            'historical_pregame_availability_proven':False}
        # Qualification is decided before the later test, which cannot rescue a failure.
        qualified=all(checks.values())
        _,params,mask,test_candidate,test_reference,_,_,alpha=one_fold(test)
        final=supported&available; model=rate_model(alpha); model.fit(augmented[final],regulation[final])
    if fingerprints()!=LOADED_FINGERPRINTS:
        raise ValueError('Scoring source changed during validation; no candidate can be published.')
    version=uuid.uuid4().hex; directory=service.directory('nhl','nhl')/'releases'/version; directory.mkdir(mode=0o700)
    np.savez_compressed(directory/'walk-forward-inputs.npz',features=augmented,actual=actual,regulation=regulation,
                        game_ids=np.asarray([str(g['game_id']) for g in games]),days=days,available=available)
    joblib.dump({'rates':model},directory/'model.joblib'); (directory/'model.joblib').chmod(0o600)
    source_directory=service.directory('nhl','nhl')/'releases'/source['version']
    shutil.copyfile(source_directory/'history.json.gz',directory/'history.json.gz')
    (directory/'test-predictions.json.gz').write_bytes(gzip.compress(json.dumps({'validation_scores':cp.tolist(),'reference_scores':rp.tolist(),'actual':y.tolist()}).encode(),mtime=0))
    report={'policy':POLICY,'name':'player_ridge_bivariate_regulation_ot_so','sport':'nhl','competition':'nhl',
        'version':version,'data_cutoff':source['data_cutoff'],'source_release':source['version'],'feature_names':FEATURE_NAMES+FEATURES,
        'parameters':{**stage(final),'shared_fraction':params['shared_fraction']},'alpha':alpha,
        'validation_folds':folds,'validation':{'candidate':candidate,'reference':reference,'exact_hit_gain_interval':interval},
        'checks':checks,'qualified':qualified,'test_season':int(test),'test':{'candidate':test_candidate,'reference':test_reference},
        'selection':'Nested earlier-season joint exact-hit accuracy, then joint log loss. Test is descriptive only.',
        'test_used_for_qualification':False,'activated':False,'historical_player_context':'Retrospective, not a timestamped pregame claim.',
        'code_sha256':fingerprints(),'artifact_sha256':hashlib.sha256((directory/'model.joblib').read_bytes()).hexdigest(),
        'history_sha256':hashlib.sha256((directory/'history.json.gz').read_bytes()).hexdigest(),
        'walk_forward_inputs_sha256':hashlib.sha256((directory/'walk-forward-inputs.npz').read_bytes()).hexdigest(),
        'missing_feature_counts':{name:int((~np.isfinite(extra[available,i])).sum()) for i,name in enumerate(FEATURES)},
        'note':'No activation without complete critical features, demonstrably pregame input availability and a positive walk-forward exact-hit comparison. Historical periods were previously examined.'}
    atomic_json(report,directory/'report.json'); atomic_json(report,output/'walk-forward.json')
    return report


def activate(service,version):
    directory=service.directory('nhl','nhl')/'releases'/version
    import re
    if not re.fullmatch(r'[a-f0-9]{32}',version): raise ValueError('Invalid candidate release.')
    raw=(directory/'report.json').read_bytes(); report=json.loads(raw)
    if (report['policy']!=POLICY or not report['qualified'] or not all(report['checks'].values())
            or report['code_sha256']!=fingerprints()
            or hashlib.sha256((directory/'model.joblib').read_bytes()).hexdigest()!=report['artifact_sha256']):
        raise ValueError('Candidate is unqualified, stale or altered; activation refused.')
    atomic_json({'release':version,'report_sha256':hashlib.sha256(raw).hexdigest()},service.root/'exact/active.json')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collect',action='store_true'); parser.add_argument('--evaluate',action='store_true')
    parser.add_argument('--dry-run',action='store_true'); parser.add_argument('--activate')
    parser.add_argument('--output',type=Path,default=PROJECT_DIR/'data/operations/exact-hardening-20261103')
    args=parser.parse_args()
    from app import configured_predictor
    from goal_prediction import GoalPrediction
    predictor=configured_predictor(); service=GoalPrediction(nhl_predictor=lambda:predictor); engine=ExactEngine(service)
    today=datetime.now(ZoneInfo('America/New_York')).date()
    fixtures=([g for day in (today,today+timedelta(days=1)) for g in predictor.fixtures(day)
              if g['game_type']=='Regular season' and g['state'] in ('FUT','PRE')] if args.collect or args.dry_run else [])
    if args.collect:
        atomic_json(engine.cycle(),args.output/'telemetry-collection.json')
        atomic_json(collect_history(service,fixtures,engine.root),args.output/'history-collection.json')
    if args.evaluate: evaluate(service,args.output)
    if args.activate: activate(service,args.activate)
    if args.dry_run:
        engine.cycle()
        atomic_json(engine.telemetry.audit(),args.output/'telemetry-audit.json')
        result=engine.dry_run(fixtures); atomic_json(result,args.output/'dry-fire.json')
        print(json.dumps({'output':str(args.output/'dry-fire.json'),'forecasts':result['forecast_count'],'blocked':result['blocked_count']}))
