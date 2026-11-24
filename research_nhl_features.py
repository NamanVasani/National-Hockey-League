"""Feature-only NHL ablations; fixed scoring rules, no production activation."""
import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
import gzip
import hashlib
from itertools import groupby
import json
from pathlib import Path

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_features import FEATURE_NAMES, score_day
from goal_performance import metrics
from nhl_exact import scorecard, stage_parameters
from update_data import PROJECT_DIR, atomic_json

WINDOW_KEYS=('gf','ga','shots','shots_against','xgf','xga')
SHORT_NAMES=[f'short_{side}_{key}_{window}' for side in ('home','away')
             for window in (5,10,20) for key in WINDOW_KEYS]+[
    f'short_{side}_{key}' for side in ('home','away')
    for key in ('power_play_10','penalty_kill_concession_10','finishing_above_xg_10','gf_5_minus_20')]


def prior_features(games,feature_root):
    """All games on one league day see the same earlier state."""
    forms=defaultdict(lambda:deque(maxlen=35)); result=np.full((len(games),len(SHORT_NAMES)),np.nan)
    def mean(rows,key,minimum):
        values=[r[key] for r in rows if np.isfinite(r[key])]
        return float(np.mean(values)) if len(values)>=minimum else np.nan
    def ratio(rows,a,b):
        pairs=[(r[a],r[b]) for r in rows if np.isfinite(r[a]) and np.isfinite(r[b])]
        denominator=sum(v[1] for v in pairs)
        return sum(v[0] for v in pairs)/denominator if len(pairs)>=5 and denominator>0 else np.nan
    ordered=sorted(enumerate(games),key=lambda item:score_day(item[1],'nhl'))
    for _,batch in groupby(ordered,key=lambda item:score_day(item[1],'nhl')):
        batch=list(batch)
        for index,game in batch:
            values=[]; extras=[]
            for side in ('home','away'):
                past=list(forms[str(game[side])]); last10=past[-10:]
                for window in (5,10,20):
                    values.extend(mean(past[-window:],key,max(3,window//2)) for key in WINDOW_KEYS)
                extras.extend([ratio(last10,'pp_goals','pp_chances'),ratio(last10,'pp_against','pk_chances'),
                    mean(last10,'finishing',5),mean(past[-5:],'gf',3)-mean(past[-20:],'gf',10)])
            result[index]=values+extras
        for _,game in batch:
            path=Path(feature_root)/f'{game["game_id"]}.json'
            quality=json.loads(path.read_text())['teams'] if path.exists() else {}
            for side,other in (('home','away'),('away','home')):
                stats=game.get(side+'_stats') or {}; q=quality.get(side,{})
                xgf=q.get('xgf_per_60_regulation',np.nan)
                regulation_goals=sum(p['goals'] for p in q['players'].values()) if q.get('players') else np.nan
                forms[str(game[side])].append({'gf':game[side+'_score'],'ga':game[other+'_score'],
                    'shots':stats.get('shots',np.nan),'shots_against':stats.get('shots_against',np.nan),
                    'xgf':xgf,'xga':q.get('xga_per_60_regulation',np.nan),
                    'finishing':regulation_goals-xgf,
                    'pp_goals':stats.get('pp_goals',np.nan),'pp_chances':stats.get('pp_chances',np.nan),
                    'pp_against':stats.get('pp_goals_against',np.nan),'pk_chances':stats.get('pp_chances_against',np.nan)})
    return result


def matchup_interactions(values,names):
    index={name:i for i,name in enumerate(names)}; columns=[]; labels=[]
    for side,other in (('home','away'),('away','home')):
        def column(key):return values[:,index[key]]
        columns.extend([column(side+'_xgf_per_60_regulation')*column(other+'_xga_per_60_regulation'),
            column(side+'_active_skater_xg_per_game')*column(other+'_save_above_league_35'),
            column(side+'_power_play_rate')*column(other+'_opponent_power_play_rate')])
        labels.extend([side+'_xg_attack_x_opponent_defence',side+'_active_xg_x_opponent_goalie',side+'_power_play_matchup'])
    return np.column_stack(columns),labels


def main(output):
    root=PROJECT_DIR/'data/goals'; source=PROJECT_DIR/'data/operations/exact-hardening-20261103/walk-forward.json'
    report=json.loads(source.read_text()); release=root/'nhl/nhl/releases'/report['version']
    matrix=release/'walk-forward-inputs.npz'
    if hashlib.sha256(matrix.read_bytes()).hexdigest()!=report['walk_forward_inputs_sha256']:
        raise ValueError('Frozen input matrix failed its checksum.')
    output=Path(output); output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (output/'experiment-spec.json').exists():raise ValueError('Use a fresh directory; an evaluated feature study cannot be overwritten.')
    spec={'declared_at':datetime.now(timezone.utc).isoformat(),'primary':'joint exact-score hit rate',
        'alpha':100,'shared_fraction':.10,'target':'regulation goals','validation_seasons':[20222023,20232024,20242025],
        'variants':['team_control','plus_goalie','plus_skater_availability','plus_shot_quality','plus_all_measured',
                    'plus_short_windows','plus_all_short_and_matchups'],
        'decision':'same joint-score mode and explicit OT/SO decoder for all learned variants',
        'constant_baseline':'most frequent exact final pair on each strictly earlier training cohort',
        'later_test_used':False,'auto_activation':False,'family_adjustment':'Bonferroni 95% paired week-block intervals over six feature additions',
        'source_matrix_sha256':report['walk_forward_inputs_sha256'],'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'limits':['Historical periods have been examined; exploratory results are not a fresh blind test.',
                  'Player lineups in the source matrix are retrospective; pregame availability is not established.',
                  'Defensive-pair columns are omitted because historical measurements are entirely missing.']}
    atomic_json(spec,output/'experiment-spec.json')
    (output/'analysis-code.py').write_bytes(Path(__file__).read_bytes())
    with np.load(matrix,allow_pickle=False) as stored:
        x=stored['features']; actual=stored['actual']; target=stored['regulation']; ids=stored['game_ids']; days=stored['days']; available=stored['available']
    history=json.loads(gzip.decompress((release/'history.json.gz').read_bytes())); lookup={str(g['game_id']):g for g in history}
    games=[lookup[str(key)] for key in ids]; seasons=np.asarray([g['season'] for g in games])
    if x.shape[1]!=102 or len(ids)!=len(x):raise ValueError('Unexpected frozen feature schema.')
    short=prior_features(games,root/'exact/features'); interactions,interaction_names=matchup_interactions(x,report['feature_names'])
    team=np.arange(70); goalie=np.arange(70,84); skater=np.r_[84:88,93:97]; quality=np.r_[88:92,97:101]
    measured=np.r_[team,goalie,skater,quality]
    matrices={'team_control':x[:,team],'plus_goalie':x[:,np.r_[team,goalie]],
        'plus_skater_availability':x[:,np.r_[team,skater]],'plus_shot_quality':x[:,np.r_[team,quality]],
        'plus_all_measured':x[:,measured],'plus_short_windows':np.column_stack((x[:,team],short)),
        'plus_all_short_and_matchups':np.column_stack((x[:,measured],short,interactions))}
    supported=available&(x[:,3]>=30)&(x[:,7]>=30)
    all_points=defaultdict(list); all_actual=[]; all_days=[]; all_ids=[]; folds=[]
    from check_goal_predictions import CACHE,official_results
    outcomes={}
    for season in sorted(set(seasons)):
        outcomes.update(official_results(json.loads((CACHE/f'{season}.json').read_text())['rows'],int(season)))
    with threadpool_limits(limits=1):
        for season in spec['validation_seasons']:
            training=supported&(seasons<season); testing=supported&(seasons==season)
            if min(training.sum(),testing.sum())<100:raise ValueError('Too few matched games for a fold.')
            parameters={**stage_parameters([outcomes[str(key)] for key,ok in zip(ids,training) if ok]),'shared_fraction':.10}
            fold={'season':season,'training_games':int(training.sum()),'testing_games':int(testing.sum()),'models':{}}
            pairs,counts=np.unique(actual[training],axis=0,return_counts=True)
            constant=np.tile(pairs[counts.argmax()],(testing.sum(),1));all_points['constant_score'].append(constant)
            fold['constant_score']={**metrics(actual[testing],constant,1),'chosen_home_away':pairs[counts.argmax()].tolist()}
            for name,values in matrices.items():
                model=make_pipeline(SimpleImputer(strategy='median',add_indicator=True,keep_empty_features=True),StandardScaler(),Ridge(alpha=100))
                model.fit(values[training],target[training]); rates=np.maximum(1e-8,model.predict(values[testing]))
                card,points=scorecard(actual[testing],rates,parameters);fold['models'][name]=card;all_points[name].append(points)
                print('Feature comparison',season,name,round(card['exact_match_accuracy']*100,3),flush=True)
            folds.append(fold);all_actual.append(actual[testing]);all_days.append(days[testing]);all_ids.extend(ids[testing].tolist())
    y=np.concatenate(all_actual); points={name:np.concatenate(rows) for name,rows in all_points.items()}
    results={name:metrics(y,prediction,1) for name,prediction in points.items()}
    groups=np.concatenate(all_days).astype(int)//7; unique=np.unique(groups);rng=np.random.default_rng(42)
    sampled=rng.integers(0,len(unique),size=(2000,len(unique)))
    denominator=np.asarray([(groups==g).sum() for g in unique])[sampled].sum(axis=1)
    reference=(points['team_control']==y).all(axis=1).astype(float)
    intervals={}
    for name,prediction in points.items():
        if name in ('team_control','constant_score'):continue
        delta=(prediction==y).all(axis=1)-reference
        totals=np.asarray([delta[groups==g].sum() for g in unique])
        intervals[name]=np.quantile(totals[sampled].sum(axis=1)/denominator,[.05/(2*6),1-.05/(2*6)]).tolist()
    for name in matrices:
        results[name]['joint_log_loss']=sum(f['models'][name]['joint_log_loss']*f['testing_games'] for f in folds)/len(y)
    best=max(matrices,key=lambda name:(results[name]['exact_match_accuracy'],-results[name]['joint_log_loss']))
    result={'created_at':datetime.now(timezone.utc).isoformat(),'folds':folds,'validation':results,
        'family_adjusted_exact_gain_intervals':intervals,'best_descriptive_variant':best,'activated':False,
        'later_test_scored':False,'new_feature_names':SHORT_NAMES+interaction_names,
        'new_feature_missing_fraction':dict(zip(SHORT_NAMES+interaction_names,
            (~np.isfinite(np.column_stack((short,interactions))[supported&np.isin(seasons,spec['validation_seasons'])])).mean(axis=0).tolist())),
        'spec_sha256':hashlib.sha256((output/'experiment-spec.json').read_bytes()).hexdigest(),'limits':spec['limits']}
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest()!=spec['code_sha256']:raise ValueError('Feature study code changed during evaluation.')
    atomic_json(result,output/'results.json')
    (output/'paired-predictions.json.gz').write_bytes(gzip.compress(json.dumps({'game_ids':all_ids,'actual':y.tolist(),
        'points':{k:v.tolist() for k,v in points.items()}}).encode(),mtime=0))
    print(json.dumps({'output':str(output/'results.json'),'best_descriptive_variant':best,'activated':False}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,
        default=PROJECT_DIR/'data/research/nhl_features_20261103');args=parser.parse_args();main(args.output)
