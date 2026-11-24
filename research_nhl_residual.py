"""Chronologically cross-fitted corrections to Ridge, without production changes."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_performance import score_quality
from nhl_shot_quality import ROOT as SHOT_ROOT
from nhl_starter_model import aligned_stats
from research_goal_prediction import choose
from research_nhl_goalie_quality import prior_quality
from research_nhl_plateau import feature_data, season_masks, estimator, evaluate_rates, validate_forward_xg
from update_data import PROJECT_DIR, atomic_json, current_season

ROOT = PROJECT_DIR/'data/research/nhl_residual'


def earlier_baseline(data, seasons):
    rates = np.full_like(data['actual'],np.nan,dtype=float)
    spec = {'kind':'ridge'}
    for season in seasons:
        training,testing = season_masks(data['seasons'],data['days'],data['supported'],season,None)
        model = estimator(spec,{'alpha':10})
        model.fit(data['blocks']['base'][training],data['actual'][training])
        rates[testing] = np.maximum(model.predict(data['blocks']['base'][testing]),0)
    if not np.isfinite(rates[np.isin(data['seasons'],seasons)&data['supported']]).all():
        raise ValueError('Every residual target requires a finite out-of-fold baseline forecast.')
    return rates


def corrected_rates(data, baseline, features, training, testing, alpha, weight):
    result = baseline[testing].copy()
    usable = np.isfinite(features).all(axis=1)&np.isfinite(baseline).all(axis=1)&data['known']
    fit = training & usable; predict = testing & usable
    if not weight or fit.sum()<100 or not predict.any():return result,int(fit.sum())
    if data['days'][fit].max() >= data['days'][testing].min():
        raise ValueError('Residual fitting must strictly precede the forecast period.')
    # Baseline rates in these targets were fitted before their own season, never in-sample.
    model = make_pipeline(StandardScaler(),Ridge(alpha=alpha))
    values = np.column_stack((baseline,features))
    model.fit(values[fit],data['actual'][fit]-baseline[fit])
    local = usable[testing]
    result[local] = np.maximum(0,result[local]+weight*model.predict(values[predict]))
    if not np.isfinite(result).all():raise ValueError('Residual correction produced invalid rates.')
    return result,int(fit.sum())


def evaluate(data, baseline, blocks, validation_seasons, test_season, output):
    seasons,days,supported = (data[key] for key in ('seasons','days','supported'))
    evaluation = supported & data['known']; details=[]; combined={'incumbent':[]}
    combined.update({key:[] for key in blocks}); targets=[]; dates=[]
    def fold(season):
        year = int(season)//10000; inner = [(year-2)*10001+1,(year-1)*10001+1]
        testing = evaluation & (seasons==season); training = supported & (seasons//10000>=year-3) & (seasons<season)
        values = {'incumbent':baseline[testing]}; choices={}
        for name,features in blocks.items():
            candidates=[]
            for alpha in (100,1000,10000):
                for weight in (0.,.1,.25,.5,1.):
                    predicted=[]; actual=[]
                    for item in inner:
                        fit = supported & (seasons//10000>=year-3) & (seasons<item)
                        mask = evaluation & (seasons==item)
                        forecast,_ = corrected_rates(data,baseline,features,fit,mask,alpha,weight)
                        predicted.append(forecast); actual.append(data['actual'][mask])
                    loss = evaluate_rates(np.concatenate(actual),np.concatenate(predicted))['joint_log_loss']
                    candidates.append((loss,alpha,weight))
            _,alpha,weight = min(candidates)
            values[name],count = corrected_rates(data,baseline,features,training,testing,alpha,weight)
            choices[name] = {'alpha':alpha,'weight':weight,'residual_training_games':count}
        return values,testing,{'season':int(season),'training_seasons':list(range(year-3,year)),
            'inner_validation_seasons':inner,'choices':choices,'games':int(testing.sum())}
    for season in validation_seasons:
        predictions,mask,detail = fold(season); details.append(detail)
        for name,rates in predictions.items():combined[name].append(rates)
        targets.append(data['actual'][mask]); dates.append(days[mask])
        print('Cross-fitted residual validation',season,flush=True)
    actual = np.concatenate(targets); combined = {name:np.concatenate(parts) for name,parts in combined.items()}
    _,_,uncertainty = choose(actual,combined,np.concatenate(dates))
    metrics = {name:evaluate_rates(actual,rates) for name,rates in combined.items()}
    guards = {name:{**score_quality(value,metrics['incumbent'])['checks'],
        **{key:value[key]<=metrics['incumbent'][key] for key in ('joint_log_loss','win_brier','win_log_loss')}}
        for name,value in metrics.items() if name!='incumbent'}
    qualified = [name for name,checks in guards.items() if all(checks.values()) and uncertainty['candidate_family_intervals'][name][0]>0]
    winner = min(qualified,key=lambda name:(-metrics[name]['exact_match_accuracy'],metrics[name]['mae'])) if qualified else 'incumbent'
    decision = {'selected':winner,'validation':metrics,'checks':guards,'uncertainty':uncertainty}
    atomic_json(decision,output/'validation-decision.json')
    later,mask,later_detail = fold(test_season)
    result = {**decision,'folds':details,'later_historical_test':{**later_detail,
        'metrics':{name:evaluate_rates(data['actual'][mask],rates) for name,rates in later.items()}},
        'activated':False,'test_used_for_selection':False,
        'limits':['Previously inspected historical periods; no fresh blind accuracy claim.',
            'Historical starters are conditional retrospective identities, not verified pregame availability.',
            'Quality residuals use geometry/type xG and per-game 5-on-5 values, not established goalie talent or exposure-adjusted rates.']}
    return result,combined,later


def main():
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument('--output',type=Path,default=ROOT)
    args = parser.parse_args(); output = args.output; output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (output/'experiment-spec.json').exists():raise ValueError('Use a fresh study directory.')
    atomic_json({'declared_at':datetime.now(timezone.utc).isoformat(),'alpha':[100,1000,10000],
        'weights':[0,.1,.25,.5,1],'blocks':['starter_residual','quality_residual'],
        'baseline':'Expanding Ridge alpha 10; every correction-training baseline rate is predicted out-of-fold before its season.',
        'correction_training':'Three prior seasons, only finite known inputs; fewer than 100 eligible rows or unavailable inputs fall back to Ridge.',
        'tuning':'First outer training season -> second; first two -> third. Joint loss tuning, unchanged final quality gate.'},output/'experiment-spec.json')
    from goal_prediction import GoalPrediction
    _,report,history,_ = GoalPrediction().load('nhl','nhl')
    goalie_source = PROJECT_DIR/'data/goals/starters/training-stats.json'
    rows = json.loads(goalie_source.read_text())['rows']; xg = pd.read_csv(SHOT_ROOT/'team-xg-forward.csv')
    validate_forward_xg(xg,json.loads((SHOT_ROOT/'aggregation-forward.json').read_text()))
    data = feature_data(history,rows,xg); starters,appearances,_ = aligned_stats(data['games'],rows)
    quality_root = PROJECT_DIR/'data/research/nhl_goalie_quality_v2'
    quality = prior_quality(data['games'],appearances,starters,pd.read_csv(quality_root/'five-on-five.csv'),
                            pd.read_csv(quality_root/'goalie-quality.csv'))
    blocks = {'starter_residual':data['blocks']['starter'][:,70:],
              'quality_residual':np.column_stack((data['blocks']['context'][:,70:],quality))}
    complete = sorted(season for season in set(data['seasons'][data['supported']]) if season<current_season())
    validation_seasons,test_season = complete[-4:-1],complete[-1]
    needed = [year*10001+1 for year in range(validation_seasons[0]//10000-3,test_season//10000+1)]
    with threadpool_limits(limits=1):
        baseline = earlier_baseline(data,needed)
        result,validation,later = evaluate(data,baseline,blocks,validation_seasons,test_season,output)
    result.update({'source_release':report['version'],'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'input_sha256':{str(path.relative_to(PROJECT_DIR)):hashlib.sha256(path.read_bytes()).hexdigest() for path in
            (goalie_source,SHOT_ROOT/'team-xg-forward.csv',quality_root/'five-on-five.csv',quality_root/'goalie-quality.csv')}})
    atomic_json(result,output/'results.json')
    atomic_json({'validation':{key:value.tolist() for key,value in validation.items()},
        'later':{key:value.tolist() for key,value in later.items()}},output/'predictions.json')
    print(json.dumps({'selected':result['selected'],'guards':result['checks']},indent=2))


if __name__=='__main__':main()
