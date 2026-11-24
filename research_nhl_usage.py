"""Measured skater usage and lineup-impact research; never changes live forecasts."""
import argparse
from collections import defaultdict,deque
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import date,datetime,timedelta,timezone
import gzip
import hashlib
from itertools import groupby
import json
from pathlib import Path
import tempfile
import time
from urllib.parse import urlencode

import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from goal_features import score_day
from goal_performance import metrics
from nhl_exact import scorecard,stage_parameters
from update_data import API_BASE,PROJECT_DIR,atomic_json,fetch_json

NAMES=[f'{side}_usage_{key}' for side in ('home','away') for key in
       ('projected_goals','projected_assists','projected_shots','missing_regular_goals',
        'missing_regular_assists','regular_toi_share','known_player_fraction',
        'projected_pp_goals','projected_pp_assists','missing_defender_toi_share')]
ROOT=PROJECT_DIR/'data/research/nhl_usage_20261103'
CODE_SHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def write_gzip(payload,path):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with tempfile.NamedTemporaryFile('wb',dir=path.parent,delete=False) as stream:
        temporary=Path(stream.name)
        try: stream.write(gzip.compress(json.dumps(payload,separators=(',',':')).encode(),mtime=0))
        except Exception:
            temporary.unlink(missing_ok=True);raise
    try: temporary.replace(path)
    finally: temporary.unlink(missing_ok=True)


def fetch_window(report,season,since,until):
    """Bound date ranges and verify every page; broad queries can report only 10,000."""
    rows=[];pages=[];offset=0;total=None;page_size=-1
    while total is None or offset<total:
        query=urlencode({'isAggregate':'false','isGame':'true','start':offset,'limit':page_size,
            'sort':json.dumps([{'property':'gameId','direction':'ASC'},{'property':'playerId','direction':'ASC'}]),
            'cayenneExp':f'seasonId={season} and gameTypeId=2 and gameDate>="{since}" and gameDate<"{until}"'})
        url=f'{API_BASE}/skater/{report}?{query}'
        for attempt in range(3):
            try: payload=fetch_json(url,timeout=20);break
            except RuntimeError:
                if attempt==2:raise
                time.sleep(attempt+1)
        data,count=payload.get('data'),payload.get('total')
        if not isinstance(data,list) or type(count) is not int or count<0:
            raise ValueError('Malformed official skater page.')
        if count>=10000:
            if (until-since).days<=1:raise ValueError('Skater query remains capped for a single day.')
            middle=since+timedelta(days=(until-since).days//2)
            a,pa=fetch_window(report,season,since,middle);b,pb=fetch_window(report,season,middle,until)
            return a+b,pa+pb
        if total is not None and count!=total:raise ValueError('Skater page total changed during collection.')
        total=count
        if offset==0:page_size=max(1,len(data))
        if len(data)!=min(page_size,total-offset):raise ValueError('Official skater page is incomplete.')
        for row in data:
            day=date.fromisoformat(row['gameDate'])
            if (not since<=day<until or type(row.get('gameId')) is not int
                    or not str(row['gameId']).startswith(str(season)[:4]+'02')
                    or type(row.get('playerId')) is not int or row['playerId']<=0
                    or row.get('homeRoad') not in ('H','R') or row.get('gamesPlayed')!=1
                    or not row.get('teamAbbrev') or row.get('teamAbbrev')==row.get('opponentTeamAbbrev')
                    or row.get('positionCode') not in ('D','C','L','R')):
                raise ValueError('Skater identity, date or game type is invalid.')
        rows.extend(data);pages.append({'url':url,'rows':len(data),
            'sha256':hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()})
        offset+=len(data)
    keys=[(r['gameId'],r['playerId']) for r in rows]
    if len(keys)!=len(set(keys)) or keys!=sorted(keys):
        raise ValueError('Skater pages are duplicated or not in the requested stable order.')
    return rows,pages


def joined_rows(summary,timing):
    def lookup(rows):
        result={(r['gameId'],r['playerId']):r for r in rows}
        if len(result)!=len(rows):raise ValueError('Duplicate official skater appearance.')
        return result
    scores,exposures=lookup(summary),lookup(timing);result=[]
    for key in sorted(set(scores)|set(exposures)):
        a,b=scores.get(key),exposures.get(key);source=a or b
        valid=bool(a and b)
        if valid:
            identity=('gameDate','teamAbbrev','opponentTeamAbbrev','homeRoad','positionCode')
            if any(a[k]!=b[k] for k in identity):raise ValueError('Scoring and ice-time identities disagree.')
            counts=('goals','assists','shots','points','ppGoals','ppPoints')
            seconds=('timeOnIce','evTimeOnIce','ppTimeOnIce','shTimeOnIce','otTimeOnIce')
            valid=all(type(a.get(k)) is int and a[k]>=0 for k in counts)
            valid &= all(type(b.get(k)) is int and 0<=b[k]<=3900 for k in seconds)
            if valid:
                valid &= (a['goals']+a['assists']==a['points'] and a['ppGoals']<=a['goals']
                    and a['ppPoints']<=a['points'] and a['ppGoals']<=a['ppPoints']
                    and b['evTimeOnIce']+b['ppTimeOnIce']+b['shTimeOnIce']==b['timeOnIce']
                    and b['otTimeOnIce']<=b['timeOnIce'] and b['timeOnIce']>0
                    and isinstance(a.get('timeOnIcePerGame'),(int,float))
                    and np.isfinite(a['timeOnIcePerGame']) and abs(a['timeOnIcePerGame']-b['timeOnIce'])<1e-6)
        row={k:source[k] for k in ('gameId','playerId','gameDate','teamAbbrev','opponentTeamAbbrev','homeRoad','positionCode')}
        row['stats_verified']=bool(valid)
        if valid:row.update({**{k:a[k] for k in ('goals','assists','shots','ppGoals','ppPoints')},
                             **{k:b[k] for k in ('timeOnIce','ppTimeOnIce')}})
        result.append(row)
    return result


def collect(root):
    tasks=[]
    for year in range(2018,2025):
        season=year*10001+1
        for month in range(1,13):
            since=date(year if month>=7 else year+1,month,1)
            until=date(since.year+(month==12),1 if month==12 else month+1,1)
            tasks.append((season,since,until))
    def one(item):
        season,since,until=item;path=root/'sources'/f'{season}-{since}.json.gz'
        if path.exists():
            saved=json.loads(gzip.decompress(path.read_bytes()))
            if (saved['season'],saved['since'],saved['until'])!=(season,str(since),str(until)):
                raise ValueError('Cached skater source window identity mismatch.')
            rows=joined_rows(saved['summary'],saved['timeonice'])
        else:
            summary,sp=fetch_window('summary',season,since,until)
            timing,tp=fetch_window('timeonice',season,since,until)
            rows=joined_rows(summary,timing)
            write_gzip({'season':season,'since':str(since),'until':str(until),'summary':summary,'timeonice':timing,
                'pages':sp+tp,'observed_at':datetime.now(timezone.utc).isoformat(),'historical_pregame_availability_proven':False},path)
        print('Skater source',season,since,len(rows),'appearances',flush=True)
        return rows,{'file':path.name,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'appearances':len(rows)}
    rows=[];sources=[];errors=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures={pool.submit(one,item):item for item in tasks}
        for task in as_completed(futures):
            try:values,source=task.result();rows.extend(values);sources.append(source)
            except (ValueError,RuntimeError,OSError,KeyError) as exc:errors.append({'window':str(futures[task]),'error':str(exc)})
    keys=[(r['gameId'],r['playerId']) for r in rows]
    if len(keys)!=len(set(keys)):raise ValueError('Source windows overlap or contain duplicate appearances.')
    result={'created_at':datetime.now(timezone.utc).isoformat(),'sources':sources,'failed':errors,
        'appearances':len(rows),'withheld_measurements':sum(not r['stats_verified'] for r in rows),'complete':not errors}
    if errors:
        atomic_json(result,root/'collection.json')
        raise ValueError('Some skater source windows failed; retry collection before evaluating.')
    write_gzip({'rows':sorted(rows,key=lambda r:(r['gameDate'],r['gameId'],r['playerId']))},root/'appearances.json.gz')
    result['appearances_sha256']=hashlib.sha256((root/'appearances.json.gz').read_bytes()).hexdigest()
    atomic_json(result,root/'collection.json')
    return result


def read_appearances(root,collection):
    path=root/'appearances.json.gz'
    if hashlib.sha256(path.read_bytes()).hexdigest()!=collection.get('appearances_sha256'):
        raise ValueError('Processed skater appearances failed their checksum.')
    return json.loads(gzip.decompress(path.read_bytes()))['rows']


def usage_features(games,rows,feature_root):
    appearances=defaultdict(list)
    for row in rows:appearances[str(row['gameId'])].append(row)
    players=defaultdict(lambda:deque(maxlen=35));league=defaultdict(lambda:deque(maxlen=2000));teams=defaultdict(lambda:deque(maxlen=20))
    prior_cache={};rate_cache={};player_cache={}
    result=np.full((len(games),len(NAMES)),np.nan);identity_failures=[]
    def player_value(player,position):
        group='D' if position=='D' else 'F'
        if (player,group) in player_cache:return player_cache[player,group]
        if group not in prior_cache:
            reference=list(league[group])
            prior_cache[group]=(reference,sum(r['timeOnIce']/60 for r in reference),sum(r['ppTimeOnIce']/60 for r in reference))
        reference,total_minutes,pp_minutes=prior_cache[group]
        if not reference:return None
        history=list(players[player]);valid=[r for r in history if r['stats_verified']]
        recent=[r for r in history[-10:] if r['stats_verified']]
        if not total_minutes>0:return None
        minutes=sum(r['timeOnIce']/60 for r in valid);pp=sum(r['ppTimeOnIce']/60 for r in valid)
        def rate(key):
            numerator=lambda r:r['ppPoints']-r['ppGoals'] if key=='ppAssists' else r[key]
            is_pp=key.startswith('pp');prior_exposure=pp_minutes if is_pp else total_minutes
            if prior_exposure<=0:return np.nan
            if (group,key) not in rate_cache:rate_cache[group,key]=sum(numerator(r) for r in reference)/prior_exposure
            prior=rate_cache[group,key]
            exposure=pp if is_pp else minutes;strength=60 if is_pp else 300
            return (sum(numerator(r) for r in valid)+strength*prior)/(exposure+strength)
        expected=float(np.average([r['timeOnIce']/60 for r in recent],weights=np.arange(1,len(recent)+1))) if recent else total_minutes/len(reference)
        expected_pp=float(np.average([r['ppTimeOnIce']/60 for r in recent],weights=np.arange(1,len(recent)+1))) if recent else pp_minutes/len(reference)
        value={'minutes':expected,'goals':rate('goals'),'assists':rate('assists'),'shots':rate('shots'),
                'pp_goals':rate('ppGoals'),'pp_assists':rate('ppAssists'),'pp_minutes':expected_pp,'known':len(valid)>=3}
        player_cache[player,group]=value
        return value
    ordered=sorted(enumerate(games),key=lambda x:score_day(x[1],'nhl'))
    for _,batch in groupby(ordered,key=lambda x:score_day(x[1],'nhl')):
        batch=list(batch)
        prior_cache.clear();rate_cache.clear();player_cache.clear()
        for index,game in batch:
            path=Path(feature_root)/f'{game["game_id"]}.json'
            if not path.exists():continue
            cached=json.loads(path.read_text());values=[]
            for side in ('home','away'):
                active=cached['teams'][side]['players'];pool=defaultdict(float);positions={}
                past=[r for r in teams[game[side]] if r['complete']]
                if len(past)<10:values.extend([np.nan]*10);continue
                for old in past:
                    for player,r in old['players'].items():
                        pool[player]+=r['timeOnIce']/60/len(past);positions[player]=r['positionCode']
                scores={p:player_value(p,info['position']) for p,info in active.items()}
                if any(v is None for v in scores.values()):values.extend([np.nan]*10);continue
                expected_team_minutes=sum(sum(r['timeOnIce']/60 for r in old['players'].values()) for old in past)/len(past)
                normalizer=expected_team_minutes/sum(r['minutes'] for r in scores.values())
                offence=[sum(r[key]*r['minutes']*normalizer for r in scores.values()) for key in ('goals','assists','shots')]
                missing={p:player_value(p,positions[p]) for p in pool if p not in active}
                absent=[sum(v[key]*pool[p] for p,v in missing.items() if v) for key in ('goals','assists')]
                all_minutes=sum(pool.values());defender_minutes=sum(m for p,m in pool.items() if positions[p]=='D')
                values.extend([*offence,*absent,sum(m for p,m in pool.items() if p in active)/all_minutes,
                    sum(r['known'] for r in scores.values())/len(scores),
                    sum(r['pp_goals']*r['pp_minutes'] for r in scores.values()),
                    sum(r['pp_assists']*r['pp_minutes'] for r in scores.values()),
                    sum(m for p,m in pool.items() if positions[p]=='D' and p not in active)/defender_minutes if defender_minutes else np.nan])
            result[index]=values
        for _,game in batch:
            by_side={'home':{},'away':{}}
            for r in appearances[str(game['game_id'])]:
                side='home' if r['homeRoad']=='H' else 'away';other='away' if side=='home' else 'home'
                if (r['gameDate']!=score_day(game,'nhl').isoformat() or r['teamAbbrev']!=game[side] or r['opponentTeamAbbrev']!=game[other]):
                    identity_failures.append({'game_id':str(game['game_id']),'player_id':r['playerId']});continue
                player=str(r['playerId']);by_side[side][player]=r;players[player].append(r)
                if r['stats_verified']:league['D' if r['positionCode']=='D' else 'F'].append(r)
            for side in ('home','away'):
                data=by_side[side]
                complete=len(data) in (17,18) and all(r['stats_verified'] for r in data.values())
                teams[game[side]].append({'complete':complete,'players':data})
    return result,identity_failures


def evaluate(root,output):
    output=Path(output);output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (output/'experiment-spec.json').exists():raise ValueError('Use a new output directory; never overwrite a declared study.')
    collection=json.loads((root/'collection.json').read_text())
    if not collection['complete']:raise ValueError('Skater input collection is incomplete.')
    rows=read_appearances(root,collection)
    for source in collection['sources']:
        if hashlib.sha256((root/'sources'/source['file']).read_bytes()).hexdigest()!=source['sha256']:
            raise ValueError('Skater source snapshot failed its checksum.')
    source=json.loads((PROJECT_DIR/'data/operations/exact-hardening-20261103/walk-forward.json').read_text())
    release=PROJECT_DIR/'data/goals/nhl/nhl/releases'/source['version'];matrix=release/'walk-forward-inputs.npz'
    if hashlib.sha256(matrix.read_bytes()).hexdigest()!=source['walk_forward_inputs_sha256']:raise ValueError('Frozen matrix checksum failed.')
    spec={'declared_at':datetime.now(timezone.utc).isoformat(),'code_sha256':CODE_SHA256,'source_matrix_sha256':source['walk_forward_inputs_sha256'],
        'alpha':100,'shared_fraction':.10,'validation_seasons':[20222023,20232024,20242025],
        'primary':'joint exact-score hit rate','variants':['team_control','old_availability','usage_only','old_plus_usage','old_plus_usage_matchup'],
        'rate_shrinkage_minutes':300,'power_play_rate_shrinkage_minutes':60,'player_window':35,'usage_window':10,'regular_pool_window':20,
        'comparison':'All variants use the same games, training dates and regulation/OT/SO decoder. Three usage additions compare with old_availability.',
        'limits':['Historical inputs and validation periods have been inspected; no fresh blind accuracy claim.',
                  'Active lineups are retrospective conditional inputs; pregame publication timing is not established.',
                  'Counts and ice time include overtime and all strengths; no regulation-only xG/60 is inferred from total ice time.'],
        'activated':False,'later_test_scored':False}
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest()!=CODE_SHA256:raise ValueError('Usage code changed before evaluation.')
    atomic_json(spec,output/'experiment-spec.json');(output/'analysis-code.py').write_bytes(Path(__file__).read_bytes())
    with np.load(matrix,allow_pickle=False) as data:
        x=data['features'];actual=data['actual'];target=data['regulation'];ids=data['game_ids'];days=data['days'];available=data['available']
    history=json.loads(gzip.decompress((release/'history.json.gz').read_bytes()));lookup={str(g['game_id']):g for g in history};games=[lookup[str(key)] for key in ids]
    usage,failures=usage_features(games,rows,PROJECT_DIR/'data/goals/exact/features');seasons=np.asarray([g['season'] for g in games])
    if failures:
        atomic_json({'identity_rejections':failures},output/'input-rejections.json')
        raise ValueError('Skater identities disagree with frozen game history; resolve source mismatches before fitting.')
    team=np.arange(70);old=np.r_[team,84:88,93:97];base=x[:,old]
    interactions=np.column_stack((usage[:,0]*x[:,5]/x[:,9],usage[:,10]*x[:,1]/x[:,9]))
    variants={'team_control':x[:,team],'old_availability':base,'usage_only':np.column_stack((x[:,team],usage)),
        'old_plus_usage':np.column_stack((base,usage)),'old_plus_usage_matchup':np.column_stack((base,usage,interactions))}
    supported=available&(x[:,3]>=30)&(x[:,7]>=30);parts=defaultdict(list);ys=[];ds=[];keys=[];folds=[]
    from check_goal_predictions import CACHE,official_results
    outcomes={}
    for season in sorted(set(seasons)):outcomes.update(official_results(json.loads((CACHE/f'{season}.json').read_text())['rows'],int(season)))
    with threadpool_limits(limits=1):
        for season in spec['validation_seasons']:
            before=supported&(seasons<season);after=supported&(seasons==season)
            if min(before.sum(),after.sum())<100:raise ValueError('Insufficient comparable games.')
            parameters={**stage_parameters([outcomes[str(key)] for key,ok in zip(ids,before) if ok]),'shared_fraction':.10}
            fold={'season':season,'training_games':int(before.sum()),'testing_games':int(after.sum()),'models':{}}
            for name,values in variants.items():
                model=make_pipeline(SimpleImputer(strategy='median',add_indicator=True,keep_empty_features=True),StandardScaler(),Ridge(alpha=100))
                model.fit(values[before],target[before]);rates=np.maximum(1e-8,model.predict(values[after]));card,points=scorecard(actual[after],rates,parameters)
                fold['models'][name]=card;parts[name].append(points);print('Usage comparison',season,name,card['exact_match_accuracy'],flush=True)
            folds.append(fold);ys.append(actual[after]);ds.append(days[after]);keys.extend(ids[after].tolist())
    y=np.concatenate(ys);points={k:np.concatenate(v) for k,v in parts.items()};cards={k:metrics(y,v,1) for k,v in points.items()}
    groups=np.concatenate(ds).astype(int)//7;unique=np.unique(groups);rng=np.random.default_rng(42)
    sampled=rng.integers(0,len(unique),size=(2000,len(unique)));counts=np.asarray([(groups==g).sum() for g in unique]);reference=(points['old_availability']==y).all(axis=1).astype(float)
    intervals={}
    for name in ('usage_only','old_plus_usage','old_plus_usage_matchup'):
        delta=(points[name]==y).all(axis=1)-reference;totals=np.asarray([delta[groups==g].sum() for g in unique])
        intervals[name]=np.quantile(totals[sampled].sum(axis=1)/counts[sampled].sum(axis=1),[.05/6,1-.05/6]).tolist()
    for name in variants:cards[name]['joint_log_loss']=sum(f['models'][name]['joint_log_loss']*f['testing_games'] for f in folds)/len(y)
    mask=supported&np.isin(seasons,spec['validation_seasons'])
    result={'created_at':datetime.now(timezone.utc).isoformat(),'validation':cards,'folds':folds,
        'family_adjusted_exact_gain_intervals':intervals,'feature_names':NAMES,'missing_fraction':dict(zip(NAMES,(~np.isfinite(usage[mask])).mean(axis=0).tolist())),
        'identity_rejections':failures,'source_appearances':collection['appearances'],'withheld_measurements':collection['withheld_measurements'],
        'best_descriptive_variant':max(cards,key=lambda name:(cards[name]['exact_match_accuracy'],-cards[name]['joint_log_loss'])),
        'activated':False,'later_test_scored':False,'limits':spec['limits'],'spec_sha256':hashlib.sha256((output/'experiment-spec.json').read_bytes()).hexdigest()}
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest()!=CODE_SHA256:raise ValueError('Usage code changed during evaluation.')
    atomic_json(result,output/'results.json');write_gzip({'game_ids':keys,'actual':y.tolist(),'points':{k:v.tolist() for k,v in points.items()}},output/'paired-predictions.json.gz')
    print(json.dumps({'output':str(output/'results.json'),'best':result['best_descriptive_variant'],'activated':False}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--collect',action='store_true');parser.add_argument('--evaluate',action='store_true')
    parser.add_argument('--root',type=Path,default=ROOT);parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.collect:collect(args.root)
    if args.evaluate:evaluate(args.root,args.output or args.root/'study')
