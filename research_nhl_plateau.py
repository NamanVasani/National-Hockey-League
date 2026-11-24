"""Read-only NHL feature ablations and nested season validation; never promote models."""
import argparse
from bisect import bisect_left
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from scipy.stats import skellam
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.multioutput import MultiOutputRegressor
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_features import FEATURE_NAMES, MIN_SAMPLES, score_day, score_features
from goal_performance import nhl_joint_probabilities, score_quality
from nhl_matchup_model import prior_xg
from nhl_starter_model import GoalieHistory, aligned_stats, read_stats
from research_goal_prediction import choose, scorecard
from update_data import PROJECT_DIR, atomic_json, current_season

ROOT = PROJECT_DIR/'data/research/nhl_plateau'
CONTEXT_NAMES = ['home_starter_vs_team_save', 'away_starter_vs_team_save',
    'home_goalie_quality_x_team_back_to_back', 'away_goalie_quality_x_team_back_to_back',
    'home_goalie_workload_x_back_to_back', 'away_goalie_workload_x_back_to_back',
    *[f'{side}_{name}' for side in ('home','away') for name in
      ('regulation_xgf_per60', 'regulation_xga_per60', 'finishing_above_xg', 'goals_saved_above_xg',
       'unblocked_attempts_per60', 'unblocked_attempts_against_per60')]]


def home_win_probability(rates):
    rates = np.asarray(rates, dtype=float)
    if rates.ndim != 2 or rates.shape[1] != 2 or not np.isfinite(rates).all() or (rates < 0).any():
        raise ValueError('Win probabilities require finite non-negative home/away rates.')
    rates = np.maximum(rates, 1e-8)
    probability = skellam.sf(0, rates[:,0], rates[:,1])/(1-skellam.pmf(0, rates[:,0], rates[:,1]))
    if not np.isfinite(probability).all() or ((probability < 0)|(probability > 1)).any():
        raise ValueError('The score model produced invalid win probabilities.')
    return probability


def win_metrics(actual, probability):
    actual, probability = np.asarray(actual), np.asarray(probability, dtype=float)
    if (actual.ndim != 2 or actual.shape[1] != 2 or probability.shape != (len(actual),)
            or not len(actual) or not np.isfinite(actual).all() or (actual < 0).any()
            or (actual != np.floor(actual)).any() or (actual[:,0] == actual[:,1]).any()
            or not np.isfinite(probability).all() or ((probability < 0)|(probability > 1)).any()):
        raise ValueError('Win scoring needs legal non-tied final scores and aligned probabilities.')
    home = actual[:,0] > actual[:,1]; clipped = np.clip(probability, 1e-15, 1-1e-15)
    indices = np.minimum((probability*10).astype(int),9)
    bins = [{'from':i/10,'to':(i+1)/10,'games':int((indices==i).sum()),
             'predicted':float(probability[indices==i].mean()),'observed':float(home[indices==i].mean())}
            for i in range(10) if (indices==i).any()]
    return {'win_brier':float(np.mean((probability-home)**2)),
            'win_log_loss':float(-np.mean(home*np.log(clipped)+(1-home)*np.log1p(-clipped))),
            'win_accuracy':float(((probability>=.5)==home).mean()),'reliability_bins':bins,
            'win_auc':float(roc_auc_score(home,probability)) if len(set(home))==2 else None,
            'mean_home_win_probability':float(probability.mean()),'observed_home_win_rate':float(home.mean()),
            'market':'full_game_moneyline_including_ot_so', 'calibration_verified':False}


def evaluate_rates(actual, rates):
    return {**scorecard(actual, rates), **win_metrics(actual, home_win_probability(rates))}


def season_masks(seasons, days, supported, season, window=3):
    years = np.asarray(seasons)//10000; year = season//10000
    training = supported & (years < year)
    if window is not None:
        training &= years >= year-window
        required = set(range(year-window,year))
        if set(years[training]) != required:
            raise ValueError('Training needs every strictly earlier season in the declared window.')
    testing = supported & (seasons == season)
    if training.sum() < 100 or not testing.any() or days[training].max() >= days[testing].min():
        raise ValueError('All fitted games must strictly precede the evaluated season.')
    return training, testing


def context_features(games, base, goalie, context, xg):
    """Prior form only; all-strength regulation exposure is 60 minutes, not 5-on-5 time."""
    index = {name:i for i,name in enumerate(FEATURE_NAMES)}
    shots = np.array([row['shotsAgainst'] if row.get('stats_verified',True) else 0 for row in context.rows])
    saves = np.array([row['saves'] if row.get('stats_verified',True) else 0 for row in context.rows])
    shots, saves = np.r_[0,np.cumsum(shots)], np.r_[0,np.cumsum(saves)]
    differences, interactions, workload = [], [], []
    for game, vector, extra in zip(games, base, goalie):
        day = score_day(game,'nhl').isoformat(); end = bisect_left(context.days,day); start=max(0,end-1000)
        nshots=shots[end]-shots[start]; league=(saves[end]-saves[start])/nshots if nshots else .91
        delta=[]; fatigue=[]; work=[]
        for offset,side in ((0,'home'),(7,'away')):
            value=extra[offset]+league-vector[index[side+'_save_rate']]
            back_to_back=vector[index[side+'_back_to_back']]
            delta.append(value);fatigue.append(value*back_to_back)
            work.append(extra[offset+4]*back_to_back)
        differences.append(delta);interactions.append(fatigue);workload.append(work)
    quality = prior_xg(games, xg)
    required = ['game_id','side','attempts','xg_for','xg_against','regulation_goals_for','regulation_goals_against']
    if not set(required).issubset(xg):
        raise ValueError('Verified regulation xG and unblocked shot attempts are required.')
    mapped={(str(row.game_id),row.side):row for row in xg.itertuples()}
    forms=defaultdict(lambda:deque(maxlen=35)); attempts=np.full((len(games),2,2),np.nan)
    from itertools import groupby
    for _,batch in groupby(sorted(enumerate(games),key=lambda item:score_day(item[1],'nhl')),
                           key=lambda item:score_day(item[1],'nhl')):
        batch=list(batch)
        for i,game in batch:
            for j,side in enumerate(('home','away')):
                known=[row for row in forms[str(game[side])] if row is not None]
                if len(known)>=MIN_SAMPLES:
                    attempts[i,j]=np.mean(known,axis=0)
        for _,game in batch:
            for side,other in (('home','away'),('away','home')):
                row=mapped.get((str(game['game_id']),side)); opponent=mapped.get((str(game['game_id']),other))
                forms[str(game[side])].append([row.attempts,opponent.attempts] if row is not None and opponent is not None else None)
    combined=np.concatenate((quality,attempts),axis=2).reshape(len(games),-1)
    return np.column_stack((differences,interactions,workload,combined))


def feature_data(games, goalie_rows, xg):
    from goal_prediction import eligible
    base,actual,games,_=score_features(eligible(games),'nhl')
    starters,appearances,rejected=aligned_stats(games,goalie_rows); context=GoalieHistory(appearances)
    goalie=np.asarray([context.features(score_day(game,'nhl').isoformat(),starters.get(str(game['game_id']),[None,None])) for game in games])
    added=context_features(games,base,goalie,context,xg)
    blocks={'base':base,'starter':np.column_stack((base,goalie)),
            'context':np.column_stack((base,goalie,added))}
    supported=(base[:,3]>=MIN_SAMPLES)&(base[:,7]>=MIN_SAMPLES)
    known=np.isfinite(goalie).all(axis=1)
    return {'blocks':blocks,'actual':actual,'games':games,'seasons':np.array([game['season'] for game in games]),
            'days':np.array([score_day(game,'nhl').isoformat() for game in games],dtype='datetime64[D]'),
            'supported':supported,'known':known,'rejected_goalie_games':rejected,
            'context_coverage':np.isfinite(added).mean(axis=0).tolist()}


def validate_forward_xg(frame,provenance):
    if not provenance.get('forward_trained'):
        raise ValueError('Use annually forward-trained shot quality, not later retrospective weights.')
    for season,group in frame.groupby('season'):
        version=provenance['model_versions'].get(str(int(season)))
        if (not version or version['trained_through_season']>=int(season)
                or set(group.shot_model_sha256)!={version['artifact_sha256']}):
            raise ValueError('Every xG row must match a shot model fitted strictly before its feature season.')
    attempts=frame['attempts'].to_numpy(dtype=float)
    if not np.isfinite(attempts).all() or (attempts<0).any() or (attempts!=np.floor(attempts)).any():
        raise ValueError('Unblocked shot attempts must be finite, non-negative whole counts.')


def specifications(boosters=False):
    result={'incumbent':{'kind':'ridge','block':'base','window':None,'grid':[{'alpha':10}]},
            'ridge_recent':{'kind':'ridge','block':'base','window':3,'grid':[{'alpha':10},{'alpha':100},{'alpha':1000}]},
            'starter_recent':{'kind':'ridge','block':'starter','window':3,'grid':[{'alpha':10},{'alpha':100},{'alpha':1000}]},
            'ridge_context':{'kind':'ridge','block':'context','window':3,'grid':[{'alpha':10},{'alpha':100},{'alpha':1000}]},
            'hist_poisson':{'kind':'hist','block':'context','window':3,'grid':[{'leaves':7},{'leaves':15}]}}
    if boosters:
        result.update({'xgboost':{'kind':'xgb','block':'context','window':3,'grid':[{'depth':2},{'depth':3}]},
                       'lightgbm':{'kind':'lgb','block':'context','window':3,'grid':[{'leaves':7},{'leaves':15}]}})
    return result


def estimator(spec,parameters):
    if spec['kind']=='ridge':
        return make_pipeline(SimpleImputer(strategy='median',add_indicator=True,keep_empty_features=True),
                             StandardScaler(),Ridge(alpha=parameters['alpha']))
    if spec['kind']=='hist':
        return MultiOutputRegressor(HistGradientBoostingRegressor(loss='poisson',max_iter=120,
            max_leaf_nodes=parameters['leaves'],min_samples_leaf=100,l2_regularization=10,
            learning_rate=.05,early_stopping=False,random_state=42))
    if spec['kind']=='xgb':
        from xgboost import XGBRegressor
        return MultiOutputRegressor(XGBRegressor(objective='count:poisson',tree_method='hist',n_estimators=150,
            max_depth=parameters['depth'],min_child_weight=50,reg_lambda=10,learning_rate=.05,
            subsample=.8,colsample_bytree=.8,n_jobs=1,random_state=42))
    if spec['kind']=='lgb':
        from lightgbm import LGBMRegressor
        return MultiOutputRegressor(LGBMRegressor(objective='poisson',n_estimators=150,num_leaves=parameters['leaves'],
            min_child_samples=100,reg_lambda=10,learning_rate=.05,subsample=.8,subsample_freq=1,
            colsample_bytree=.8,n_jobs=1,random_state=42,verbosity=-1,deterministic=True,force_col_wise=True))
    raise ValueError('Unknown declared model family.')


def benchmark(data,specs,validation_seasons,test_season,output=None):
    blocks,actual,seasons,days,supported=(data[key] for key in ('blocks','actual','seasons','days','supported'))
    evaluation=supported & data['known']; cache={}; fold_details=[]
    def forecast(name,parameters,season,outer_floor=None):
        spec=specs[name]
        window=season//10000-outer_floor if outer_floor is not None and spec['window'] is not None else spec['window']
        key=name,json.dumps(parameters,sort_keys=True),int(season),window
        if key not in cache:
            training,_=season_masks(seasons,days,supported,season,window)
            testing=evaluation & (seasons==season)
            if not testing.any():
                raise ValueError('The evaluated season has no verified historical starter cohort.')
            model=estimator(spec,parameters)
            model.fit(blocks[spec['block']][training],actual[training])
            rates=np.maximum(model.predict(blocks[spec['block']][testing]),0)
            if rates.shape!=(testing.sum(),2) or not np.isfinite(rates).all():
                raise ValueError('A declared candidate produced invalid goal rates.')
            cache[key]=rates
        return cache[key]
    def outer(season):
        year=season//10000; inner=[item*10001+1 for item in (year-2,year-1)]
        inner_actual=np.concatenate([actual[evaluation&(seasons==item)] for item in inner])
        choices={}; inner_predictions={}
        for name,spec in specs.items():
            trials=[]
            for parameters in spec['grid']:
                rates=np.concatenate([forecast(name,parameters,item,year-3) for item in inner])
                loss=float(-np.log(np.maximum(nhl_joint_probabilities(rates,inner_actual),np.finfo(float).tiny)).mean())
                trials.append((loss,parameters,rates))
            best=min(enumerate(trials),key=lambda item:(item[1][0],item[0]))[1]
            choices[name]=best[1];inner_predictions[name]=best[2]
        boost=[name for name in specs if specs[name]['kind']!='ridge']
        winner=min(boost,key=lambda name:evaluate_rates(inner_actual,inner_predictions[name])['joint_log_loss']) if boost else 'ridge_context'
        weights=[0.,.25,.5,.75,1.]
        weight=min(weights,key=lambda value:evaluate_rates(inner_actual,
            (1-value)*inner_predictions['ridge_context']+value*inner_predictions[winner])['joint_log_loss'])
        predictions={name:forecast(name,choices[name],season) for name in specs}
        predictions['temporal_rate_blend']=(1-weight)*predictions['ridge_context']+weight*predictions[winner]
        anchor_weight=min([0.,.1,.25,.5,1.],key=lambda value:evaluate_rates(inner_actual,
            (1-value)*inner_predictions['incumbent']+value*inner_predictions[winner])['joint_log_loss'])
        predictions['anchored_rate_blend']=(1-anchor_weight)*predictions['incumbent']+anchor_weight*predictions[winner]
        training,testing=season_masks(seasons,days,supported,season,3); testing &= evaluation
        home_prior=float((actual[training,0]>actual[training,1]).mean())
        details={'season':int(season),'training_seasons':list(range(year-3,year)),
                 'inner_validation_seasons':[int(item) for item in inner],'selected_parameters':choices,
                 'inner_training_seasons':[list(range(year-3,item//10000)) for item in inner],
                 'blend_booster':winner,'blend_boost_weight':weight,'games':int(testing.sum()),
                 'anchor_boost_weight':anchor_weight,
                 'context_coverage':np.isfinite(blocks['context'][testing,84:]).mean(axis=0).tolist() if blocks['context'].shape[1]>84 else [],
                 'training_games':int(training.sum()),'evaluation_coverage':float(testing.sum()/sum(supported&(seasons==season))),
                 'preseason_home_win_prior':home_prior,
                 'metrics':{name:evaluate_rates(actual[testing],rates) for name,rates in predictions.items()}}
        if details['evaluation_coverage']<.95:
            raise ValueError('Less than 95% historical starter coverage; do not compare a selectively observed cohort.')
        return predictions,testing,details
    predictions=defaultdict(list);targets=[];validation_days=[];prior=[]
    with threadpool_limits(limits=1):
        for season in validation_seasons:
            values,testing,detail=outer(season);fold_details.append(detail)
            for name,rates in values.items():predictions[name].append(rates)
            targets.append(actual[testing]);validation_days.append(days[testing]);prior.extend([detail['preseason_home_win_prior']]*testing.sum())
            print('Completed outer validation',season,flush=True)
        targets=np.concatenate(targets);predictions={name:np.concatenate(parts) for name,parts in predictions.items()}
        selected,_,uncertainty=choose(targets,predictions,np.concatenate(validation_days))
        validation={name:evaluate_rates(targets,rates) for name,rates in predictions.items()}
        checks={name:{**score_quality(metrics,validation['incumbent'])['checks'],
                      **{key:metrics[key]<=validation['incumbent'][key] for key in ('joint_log_loss','win_brier','win_log_loss')}}
                for name,metrics in validation.items() if name!='incumbent'}
        eligible=[name for name in checks if all(checks[name].values()) and uncertainty['candidate_family_intervals'][name][0]>0]
        selected=min(eligible,key=lambda name:(-validation[name]['exact_match_accuracy'],validation[name]['mae'],name)) if eligible else 'incumbent'
        decision={'selected_before_later_test':selected,'validation':validation,'checks':checks,'uncertainty':uncertainty,
                  'preseason_home_win_baseline':win_metrics(targets,np.asarray(prior)),
                  'coin_flip_baseline':win_metrics(targets,np.full(len(targets),.5))}
        if output is not None:atomic_json(decision,Path(output)/'validation-decision.json')
        later,testing,later_detail=outer(test_season)
    result={'created_at':datetime.now(timezone.utc).isoformat(),**decision,'folds':fold_details,
            'later_historical_test':later_detail,'test_used_for_selection':False,'activated':False,
            'probability_best_family':min(validation,key=lambda name:validation[name]['joint_log_loss']),
            'limits':['Historical starter identities are retrospective, not verified pregame availability.',
                      'Historical periods have already been examined; these are diagnostic prequential tests, not a fresh blind test.',
                      'Three-season windows apply to research candidates; the incumbent expanding-window control is retained.',
                      'All-strength regulation xG/Fenwick rates are not 5-on-5 rates or score-adjusted Corsi.',
                      'No accuracy gain is established by unit tests or by a more varied set of modal scores.']}
    records=[]
    for season in validation_seasons:
        mask=evaluation&(seasons==season)
        for i in np.flatnonzero(mask):
            records.append({'game_id':str(data['games'][i]['game_id']),'home':data['games'][i]['home'],
                'away':data['games'][i]['away'],'actual':actual[i].tolist(),'league_day':str(days[i])})
    later_records=[{'game_id':str(data['games'][i]['game_id']),'home':data['games'][i]['home'],
                   'away':data['games'][i]['away'],'actual':actual[i].tolist(),'league_day':str(days[i])}
                   for i in np.flatnonzero(testing)]
    return result,records,predictions,(later_records,later)


def market_comparison(records,predictions,quotes,fixtures,bookmaker=None):
    required={'game_id','bookmaker','quoted_at','captured_at','home_decimal','away_decimal','market','home','away'}
    if not required.issubset(quotes):raise ValueError('Odds need paired decimal prices, identities, market and both timestamps.')
    if not len(quotes):return {'available':False,'reason':'No real odds snapshots were supplied.'}
    if quotes.duplicated(['game_id','bookmaker','quoted_at','captured_at']).any():raise ValueError('Ambiguous duplicate odds snapshots.')
    if not quotes.market.eq('full_game_moneyline_including_ot_so').all():raise ValueError('Regulation and full-game markets cannot be mixed.')
    books=sorted(quotes.bookmaker.unique())
    if bookmaker is None and len(books)!=1:raise ValueError('Choose one bookmaker before comparing multiple books.')
    bookmaker=bookmaker or books[0]; probability=[]; indices=[]
    for index,game in enumerate(records):
        start=fixtures.get(game['game_id'])
        if start is None:continue
        cutoff=datetime.fromisoformat(start.replace('Z','+00:00'))-timedelta(minutes=15)
        if cutoff.tzinfo is None:raise ValueError('Verified fixtures require timezone-aware starts.')
        rows=[]
        for row in quotes[(quotes.game_id.astype(str)==game['game_id'])&(quotes.bookmaker==bookmaker)].itertuples():
            if (row.home,row.away)!=(game['home'],game['away']):raise ValueError('Odds teams do not match the verified game.')
            quoted=datetime.fromisoformat(row.quoted_at.replace('Z','+00:00'));captured=datetime.fromisoformat(row.captured_at.replace('Z','+00:00'))
            if quoted.tzinfo is None or captured.tzinfo is None:raise ValueError('Odds timestamps require timezones.')
            prices=np.asarray([row.home_decimal,row.away_decimal],dtype=float)
            if not np.isfinite(prices).all() or (prices<=1).any():raise ValueError('Invalid decimal odds.')
            if quoted<=captured<=cutoff and cutoff-quoted<=timedelta(hours=1):rows.append((quoted,captured,prices))
        if rows:
            prices=max(rows,key=lambda row:row[:2])[2];implied=1/prices
            probability.append(float(implied[0]/implied.sum()));indices.append(index)
    if not indices:return {'available':False,'reason':'No eligible pre-forecast quotes matched this cohort.'}
    actual=np.asarray([records[i]['actual'] for i in indices])
    return {'available':True,'games':len(indices),'bookmaker':bookmaker,'cutoff_minutes':15,
            'vig_method':'proportional normalization of paired inverse decimal prices',
            'market':win_metrics(actual,np.asarray(probability)),
            'models_on_identical_games':{name:win_metrics(actual,home_win_probability(rates[indices])) for name,rates in predictions.items()},
            'limitation':'Input capture timestamps are source-declared. This historical match is not proof of archived operational availability.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--boosters',action='store_true')
    parser.add_argument('--odds',type=Path);parser.add_argument('--bookmaker')
    parser.add_argument('--output',type=Path,default=ROOT);args=parser.parse_args();output=args.output
    output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if args.boosters:sys.path.insert(0,str(ROOT/'vendor'))
    specs=specifications(args.boosters)
    plan={'specifications':specs,
        'inner_split_rule':'Recent candidates tune only within the three outer training seasons: first season -> second, first two -> third. The fixed expanding-history incumbent is a separate untuned control.',
        'selection':'Nested earlier-season tuning by joint log loss; final earlier-validation guard and family-adjusted exact-score interval.',
        'blend':'Convex rate blend weights 0/.25/.5/.75/1 selected only from inner chronological predictions.',
        'anchor_blend':'Expanding incumbent plus inner-selected booster; weights 0/.1/.25/.5/1 selected only on inner chronological predictions.',
        'production_changes':False}
    plan_path=output/'experiment-spec.json'
    if plan_path.exists():
        previous=json.loads(plan_path.read_text())
        if {key:value for key,value in previous.items() if key!='declared_at'}!=plan:
            raise ValueError('Do not change the declared candidate family in an existing study.')
    else:atomic_json({'declared_at':datetime.now(timezone.utc).isoformat(),**plan},plan_path)
    from goal_prediction import GoalPrediction
    service=GoalPrediction();_,report,history,_=service.load('nhl','nhl')
    raw=(PROJECT_DIR/'data/goals/starters/training-stats.json').read_bytes();goalie_rows=json.loads(raw)['rows']
    xg_path=PROJECT_DIR/'data/goals/shot_quality/team-xg-forward.csv';xg_raw=xg_path.read_bytes()
    from io import BytesIO
    xg=pd.read_csv(BytesIO(xg_raw));provenance=json.loads((xg_path.parent/'aggregation-forward.json').read_text())
    validate_forward_xg(xg,provenance)
    data=feature_data(history,goalie_rows,xg)
    complete=sorted(season for season in set(data['seasons'][data['supported']]) if season<current_season())
    result,records,predictions,(later_records,later_predictions)=benchmark(data,specs,complete[-4:-1],complete[-1],output)
    result.update({'source_release':report['version'],'goalie_input_sha256':hashlib.sha256(raw).hexdigest(),
        'xg_input_sha256':hashlib.sha256(xg_raw).hexdigest(),'new_features':CONTEXT_NAMES,
        'analysis_code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'experiment_spec_sha256':hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        'context_coverage':dict(zip(CONTEXT_NAMES,data['context_coverage'])),'goalie_identity_rejections':data['rejected_goalie_games'],
        'versions':{name:importlib.metadata.version(name) for name in ('numpy','scipy','scikit-learn')},
        'market_benchmark':{'available':False,'reason':'No timestamped moneyline odds were supplied; no market scores are fabricated.'}})
    if args.boosters:
        import xgboost,lightgbm
        result['versions'].update(xgboost=xgboost.__version__,lightgbm=lightgbm.__version__)
    if args.odds:
        quotes=pd.read_csv(args.odds,dtype={'game_id':str});fixtures={}
        for game in [*records,*later_records]:
            if game['game_id'] not in set(quotes.game_id):continue
            path=PROJECT_DIR/'data/goals/shot_quality/official'/f'{game["game_id"]}.json.gz'
            if not path.is_file():continue
            payload=json.loads(gzip.decompress(path.read_bytes()))
            if (str(payload['id'])!=game['game_id'] or payload['homeTeam']['abbrev']!=game['home']
                    or payload['awayTeam']['abbrev']!=game['away']
                    or [payload['homeTeam']['score'],payload['awayTeam']['score']]!=game['actual']):
                raise ValueError('Official fixture cache failed odds-join identity verification.')
            fixtures[game['game_id']]=payload['startTimeUTC']
        result['market_benchmark']={'validation':market_comparison(records,predictions,quotes,fixtures,args.bookmaker),
                                   'later_historical_test':market_comparison(later_records,later_predictions,quotes,fixtures,args.bookmaker)}
        result['market_input_sha256']=hashlib.sha256(args.odds.read_bytes()).hexdigest()
    atomic_json(result,output/'results.json')
    atomic_json({'games':records,'rates':{name:rates.tolist() for name,rates in predictions.items()},
                 'later_games':later_records,'later_rates':{name:rates.tolist() for name,rates in later_predictions.items()}},output/'validation-predictions.json')
    print(json.dumps({'selected':result['selected_before_later_test'],'probability_best':result['probability_best_family'],
                      'market':result['market_benchmark'],'results':str(output/'results.json')},indent=2))


if __name__=='__main__':main()
