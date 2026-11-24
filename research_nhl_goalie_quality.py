"""Prior-only goalie shot-quality and 5-on-5 ablations; never activate a model."""
import argparse
from bisect import bisect_left
from collections import defaultdict, deque
from datetime import datetime, timezone
import gzip
import hashlib
from itertools import groupby
import json
from pathlib import Path
import re
import sys

import joblib
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from check_goal_predictions import CACHE
from goal_features import MIN_SAMPLES, score_day
from nhl_shot_quality import ROOT as SHOT_ROOT, SHOT_TYPES, modern_shots
from nhl_starter_model import aligned_stats
from research_nhl_plateau import ROOT as PLATEAU_ROOT, benchmark, feature_data, specifications, validate_forward_xg
from update_data import PROJECT_DIR, atomic_csv, atomic_json, current_season

ROOT = PROJECT_DIR/'data/research/nhl_goalie_quality'
SIDE_FEATURES = ['goalie_quality_residual_per100_attempts_35', 'goalie_quality_residual_per100_attempts_10',
    'goalie_log_verified_attempts_35', 'goalie_missing_quality_appearances_35',
    'five_on_five_xg_for_per_game', 'five_on_five_xg_against_per_game',
    'five_on_five_unblocked_for_per_game', 'five_on_five_unblocked_against_per_game']


def labelled_shots(payload, registry):
    """Preserve shot order; credit only explicitly present opposing roster goalies."""
    shots = modern_shots(payload, registry)
    plays = {}
    for play in payload['plays']:
        period = play.get('periodDescriptor', {})
        if (play.get('typeDescKey') in SHOT_TYPES and period.get('periodType') == 'REG'
                and period.get('number') in (1, 2, 3)):
            plays.setdefault(play['eventId'], play)
    if len(plays) != len(shots):
        raise ValueError('Shot situation labels do not align with the verified shot rows.')
    goalies = {row['playerId']:row['teamId'] for row in payload['rosterSpots'] if row.get('positionCode') == 'G'}
    empty, five = [], []
    for shot, play in zip(shots.itertuples(), plays.values()):
        code = play.get('situationCode', '')
        # Single-shooter situations in the official feed include zero skaters on one side.
        if not re.fullmatch(r'[01][0-6][0-6][01]', code):
            raise ValueError('Unverified manpower or goalie-presence code.')
        home_attack = shot.team_id == registry['homeTeamId']
        defending_team = registry['visitingTeamId'] if home_attack else registry['homeTeamId']
        present = code[0 if home_attack else 3] == '1'
        player = play.get('details', {}).get('goalieInNetId')
        if (present and (type(player) is not int or goalies.get(player) != defending_team)
                or not present and player is not None):
            raise ValueError('Goalie presence disagrees with the opposing goalie roster.')
        empty.append(not present); five.append(code == '1551')
    shots['empty_net'] = empty; shots['five_on_five'] = five
    return shots


def aggregate_quality(output, xg, provenance):
    team_rows, goalie_rows, rejected, source_hashes = [], [], {}, {}
    with threadpool_limits(limits=1):
        for season, selected in xg.groupby('season'):
            season = int(season); version = provenance['model_versions'][str(season)]
            path = SHOT_ROOT/'forward'/str(season)/'shot-model.joblib'
            if not path.is_file():path = SHOT_ROOT/'shot-model.joblib'
            if hashlib.sha256(path.read_bytes()).hexdigest() != version['artifact_sha256']:
                raise ValueError('Shot weights do not match the declared forward-trained version.')
            model = joblib.load(path)
            registry = {str(row['id']):row for row in json.loads((CACHE/f'{season}.json').read_text())['rows']}
            frames = []
            for game_id in sorted(set(selected.game_id.astype(str))):
                source = SHOT_ROOT/'official'/f'{game_id}.json.gz'
                try:
                    raw = source.read_bytes(); payload = json.loads(gzip.decompress(raw))
                    frame = labelled_shots(payload, registry[game_id])
                    frames.append(frame); source_hashes[game_id] = hashlib.sha256(raw).hexdigest()
                except (OSError, ValueError, KeyError) as error:
                    rejected[game_id] = str(error)[:180]
            if not frames:continue
            shots = pd.concat(frames, ignore_index=True)
            shots['xg'] = model.predict_proba(shots)[:,1]
            for game_id, frame in shots.groupby('game_id'):
                game = registry[str(game_id)]
                for side, team in (('home', game['homeTeamId']), ('away', game['visitingTeamId'])):
                    own = frame.loc[frame.team_id.eq(team) & frame.five_on_five]
                    other = frame.loc[~frame.team_id.eq(team) & frame.five_on_five]
                    team_rows.append({'game_id':str(game_id), 'side':side, 'xg_for':float(own.xg.sum()),
                        'xg_against':float(other.xg.sum()), 'attempts_for':len(own), 'attempts_against':len(other),
                        'shot_model_sha256':version['artifact_sha256']})
                for player, group in frame.loc[~frame.empty_net].groupby('goalie_id'):
                    goalie_rows.append({'game_id':str(game_id), 'player_id':int(player),
                        'xg':float(group.xg.sum()), 'goals':int(group.goal.sum()), 'attempts':len(group),
                        'shot_model_sha256':version['artifact_sha256']})
            print('Goalie quality and 5-on-5:', season, len(frames), 'verified games', flush=True)
    atomic_csv(pd.DataFrame(team_rows), output/'five-on-five.csv')
    atomic_csv(pd.DataFrame(goalie_rows), output/'goalie-quality.csv')
    atomic_json({'source_sha256':source_hashes, 'rejected':rejected,
        'shot_model_versions':provenance['model_versions'],
        'definition':'Geometry/type shot-quality residual over goalie-present unblocked attempts. Not an external GSAx model; 5-on-5 is per game, not per 60 minutes.'}, output/'quality-provenance.json')
    return pd.DataFrame(team_rows), pd.DataFrame(goalie_rows)


def prior_quality(games, appearances, starters, teams, goalies):
    team_lookup = {(str(row.game_id),row.side):[row.xg_for,row.xg_against,row.attempts_for,row.attempts_against]
                   for row in teams.itertuples()}
    quality = {(str(row.game_id),row.player_id):[row.xg,row.goals,row.attempts] for row in goalies.itertuples()}
    dated = sorted(appearances, key=lambda row:(row['gameDate'],row['gameId'],row['playerId']))
    days = [row['gameDate'] for row in dated]; by_player = defaultdict(list)
    for row in dated:by_player[row['playerId']].append(row)
    player_days = {key:[row['gameDate'] for row in rows] for key,rows in by_player.items()}
    league = np.asarray([quality.get((str(row['gameId']),row['playerId']),[0,0,0]) for row in dated])
    totals = np.vstack((np.zeros(3),np.cumsum(league,axis=0)))
    result = np.full((len(games),2,len(SIDE_FEATURES)),np.nan)
    forms = defaultdict(lambda:deque(maxlen=35))
    for day, batch in groupby(sorted(enumerate(games),key=lambda item:score_day(item[1],'nhl')),
                            key=lambda item:score_day(item[1],'nhl')):
        batch = list(batch); day = day.isoformat(); end = bisect_left(days,day)
        q = totals[end]-totals[max(0,end-1000)]; prior = (q[0]-q[1])/q[2] if q[2] else 0.
        for i, game in batch:
            pair = starters.get(str(game['game_id']),[None,None])
            for position, side in enumerate(('home','away')):
                player = pair[position]
                if player is not None:
                    stop = bisect_left(player_days.get(player,[]),day)
                    past = by_player.get(player,[])[max(0,stop-35):stop]
                    values = [quality.get((str(row['gameId']),player)) for row in past]
                    def residual(rows, strength):
                        total = np.sum([row for row in rows if row is not None],axis=0) if any(row is not None for row in rows) else np.zeros(3)
                        return 100*(total[0]-total[1]-prior*total[2])/(total[2]+strength),total[2]
                    long, exposure = residual(values,400); short,_ = residual(values[-10:],150)
                    result[i,position,:4] = [long,short,np.log1p(exposure),sum(row is None for row in values)]
                known = [row for row in forms[str(game[side])] if row is not None]
                if len(known)>=MIN_SAMPLES:result[i,position,4:] = np.mean(known,axis=0)
        for _, game in batch:
            for side in ('home','away'):
                forms[str(game[side])].append(team_lookup.get((str(game['game_id']),side)))
    return result.reshape(len(games),-1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT); parser.add_argument('--boosters',action='store_true')
    args = parser.parse_args(); output = args.output; output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (output/'results.json').exists():raise ValueError('Use a fresh directory for a new study.')
    if args.boosters:sys.path.insert(0,str(PLATEAU_ROOT/'vendor'))
    spec = specifications(args.boosters)
    spec['ridge_prior_context'] = {**spec['ridge_context'],'block':'prior_context'}
    atomic_json({'declared_at':datetime.now(timezone.utc).isoformat(),'specifications':spec,
        'features':SIDE_FEATURES,'shrinkage_attempts':[400,150],
        'evaluation':'Same nested chronological evaluation as research_nhl_plateau; revisited historical diagnostics, no promotion.'}, output/'experiment-spec.json')
    from goal_prediction import GoalPrediction
    _, report, history, _ = GoalPrediction().load('nhl','nhl')
    raw = (PROJECT_DIR/'data/goals/starters/training-stats.json').read_bytes(); rows = json.loads(raw)['rows']
    xg_path = SHOT_ROOT/'team-xg-forward.csv'; xg = pd.read_csv(xg_path)
    provenance = json.loads((SHOT_ROOT/'aggregation-forward.json').read_text()); validate_forward_xg(xg,provenance)
    teams, goalies = aggregate_quality(output,xg,provenance)
    data = feature_data(history,rows,xg); starters, appearances, _ = aligned_stats(data['games'],rows)
    quality = prior_quality(data['games'],appearances,starters,teams,goalies)
    data['blocks']['prior_context'] = data['blocks']['context']
    data['blocks']['context'] = np.column_stack((data['blocks']['context'],quality))
    complete = sorted(season for season in set(data['seasons'][data['supported']]) if season<current_season())
    result, records, predictions, (later_records,later_predictions) = benchmark(data,spec,complete[-4:-1],complete[-1],output)
    result.update({'source_release':report['version'],'goalie_input_sha256':hashlib.sha256(raw).hexdigest(),
        'xg_input_sha256':hashlib.sha256(xg_path.read_bytes()).hexdigest(),
        'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'quality_coverage':np.isfinite(quality).mean(axis=0).tolist(),
        'new_features':[side+'_'+name for side in ('home','away') for name in SIDE_FEATURES],
        'limits':[*result['limits'],'Shot model uses geometry/type only; this residual is an internal quality proxy, not established goalie talent.',
            '5-on-5 features are per-game counts; no strength-specific exposure minutes were supplied.']})
    atomic_json(result,output/'results.json')
    atomic_json({'games':records,'rates':{key:value.tolist() for key,value in predictions.items()},
        'later_games':later_records,'later_rates':{key:value.tolist() for key,value in later_predictions.items()}},output/'predictions.json')
    print(json.dumps({'selected':result['selected_before_later_test'],'probability_best':result['probability_best_family']},indent=2))


if __name__=='__main__':main()
