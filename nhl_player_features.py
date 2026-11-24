"""Prior-only skater availability, goalie workload, shot quality and measured pairs."""
from collections import defaultdict, deque
from datetime import date
import gzip
import hashlib
from itertools import combinations
import json
from pathlib import Path
import re

import numpy as np

from goal_features import MIN_SAMPLES, score_day
from nhl_starter_model import FEATURES as GOALIE_FEATURES, GoalieHistory, normalize_name
from update_data import atomic_json

SIDE_FEATURES = ['active_skater_xg_per_game', 'active_skater_goals_per_game', 'missing_previous_skater_xg',
                 'available_previous_skater_fraction', 'xgf_per_60_regulation', 'xga_per_60_regulation',
                 'high_danger_xgf_per_60_regulation', 'high_danger_xga_per_60_regulation',
                 'retained_defensive_pair_fraction']
FEATURES = GOALIE_FEATURES + [side+'_'+key for side in ('home', 'away') for key in SIDE_FEATURES]


def name_key(value):
    return normalize_name(re.sub(r'\s+\([AC]\)$', '', value))


def roster_ids(evidence, team_payload):
    candidates = [p for key in ('forwards', 'defensemen', 'goalies') for p in team_payload.get(key, [])]
    lookup = defaultdict(list)
    for p in candidates:
        if (not isinstance(p,dict) or type(p.get('id')) is not int
                or not isinstance(p.get('firstName',{}).get('default'),str)
                or not isinstance(p.get('lastName',{}).get('default'),str)):
            raise ValueError('Official team roster has an invalid player identity.')
        if type(p.get('sweaterNumber')) is not int: continue
        name = p['firstName']['default']+' '+p['lastName']['default']
        lookup[(name_key(name), p['sweaterNumber'])].append(p)
    result = []
    for player in evidence['players']:
        matches = lookup[(name_key(player['name']), player['number'])]
        if len(matches) != 1 or type(matches[0].get('id')) is not int:
            raise ValueError('An active player does not resolve to one official NHL player ID.')
        result.append({**player, 'id': matches[0]['id']})
    return result


def shift_exposure(payload, roster, game_id):
    """Measure actual shared regulation ice time; no pairing is inferred from names."""
    rows = payload.get('data')
    if not isinstance(rows, list) or payload.get('total') != len(rows) or not rows:
        raise ValueError('Official shift chart is incomplete.')
    people = {p['playerId']: p for p in roster}
    intervals, seen = defaultdict(list), {}
    def clock(value):
        if not isinstance(value, str) or not re.fullmatch(r'\d{2}:\d{2}', value):
            raise ValueError('Invalid shift clock.')
        minute, second = map(int, value.split(':'))
        if second >= 60:
            raise ValueError('Invalid shift clock seconds.')
        return 60*minute+second
    for row in rows:
        if row.get('gameId') != int(game_id):
            raise ValueError('Shift belongs to a different game.')
        if row.get('typeCode') != 517 or row.get('period') not in (1, 2, 3):
            continue
        player = row.get('playerId')
        if player not in people or row.get('teamId') != people[player]['teamId']:
            raise ValueError('Shift player/team identity is not in the official playing roster.')
        start, end = clock(row['startTime']), clock(row['endTime'])
        if not 0 <= start <= end <= 1200 or clock(row['duration']) != end-start:
            raise ValueError('Invalid shift interval or duration.')
        key = player, row['period'], start, end
        signature = row.get('teamId')
        if key in seen:
            if seen[key] != signature:
                raise ValueError('Conflicting duplicate shift.')
            continue
        seen[key] = signature
        if end > start:
            offset = (row['period']-1)*1200
            intervals[player].append((start+offset, end+offset))
    if any(p not in intervals for p, row in people.items() if row['positionCode'] != 'G'):
        raise ValueError('Shift chart omits a playing skater.')
    for shifts in intervals.values():
        ordered = sorted(shifts)
        if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
            raise ValueError('A player has overlapping shifts.')
    pairs = defaultdict(float)
    for a, b in combinations([p for p in people if people[p]['positionCode'] == 'D'], 2):
        if people[a]['teamId'] != people[b]['teamId']:
            continue
        shared = sum(max(0, min(x[1], y[1])-max(x[0], y[0])) for x in intervals[a] for y in intervals[b])
        if shared:
            pairs[f'{min(a,b)}:{max(a,b)}'] = shared/60
    return {'minutes': {str(p): sum(b-a for a,b in rows)/60 for p,rows in intervals.items()},
            'defensive_pairs_minutes': dict(pairs), 'exposure': 'official regulation shifts, all strengths'}


def cache_games(games, source_root, output, xg_root):
    """Batch score only verified event histories with a shot model fitted earlier."""
    import joblib
    import pandas as pd
    from nhl_shot_quality import modern_shots
    from threadpoolctl import threadpool_limits
    output = Path(output); output.mkdir(parents=True, exist_ok=True, mode=0o700)
    by_season = defaultdict(list)
    for game in games:
        by_season[game['season']].append(game)
    failures, accepted = [], 0
    for season, batch in sorted(by_season.items()):
        report_path = Path(xg_root)/'forward'/str(season)/'report.json'
        artifact = report_path.with_name('shot-model.joblib')
        if not report_path.exists():
            report_path=Path(xg_root)/'shot-model-report.json'; artifact=report_path.with_name('shot-model.joblib')
            if not report_path.exists(): continue
        report = json.loads(report_path.read_text())
        trained_through=max(report['training_seasons']) if 'training_seasons' in report else report['trained_through_season']
        if trained_through>=season: continue
        if hashlib.sha256(artifact.read_bytes()).hexdigest() != report['artifact_sha256']:
            raise ValueError('Shot-quality model is not verified and strictly prior to its feature season.')
        model = joblib.load(artifact)
        frames, records = [], []
        for game in batch:
            key = str(game['game_id']); source = Path(source_root)/f'{key}.json.gz'
            target = output/f'{key}.json'
            if target.exists():
                accepted += 1; continue
            if not source.exists():
                continue
            try:
                raw = source.read_bytes(); payload = json.loads(gzip.decompress(raw))
                registry = {'id':int(key), 'season':season, 'homeScore':game['home_score'], 'visitingScore':game['away_score'],
                            'homeTeamId':payload['homeTeam']['id'], 'visitingTeamId':payload['awayTeam']['id']}
                if any(payload[side+'Team']['abbrev'] != game[side] for side in ('home','away')):
                    raise ValueError('Cached event team identity mismatch.')
                shots = modern_shots(payload, registry)
                if shots[['distance','angle']].isna().any().any():
                    raise ValueError('Shot-quality history has missing geometry.')
                events = [p for p in payload['plays'] if p.get('typeDescKey') in ('shot-on-goal','missed-shot','goal')
                          and p.get('periodDescriptor',{}).get('periodType') == 'REG']
                # Align through stable event IDs, never a positional join after deduplication.
                events = {p['eventId']:p for p in events}
                shots['player_id'] = [p['details'].get('shootingPlayerId', p['details'].get('scoringPlayerId')) for p in events.values()]
                roster = payload.get('rosterSpots', [])
                if any(sum(p['teamId']==payload[side+'Team']['id'] and p['positionCode']!='G' for p in roster) not in (17,18) for side in ('home','away')):
                    raise ValueError('Event playing roster is incomplete.')
                records.append((game, payload, raw, shots)); frames.append(shots)
            except (ValueError, KeyError, OSError) as exc:
                failures.append({'game_id':key,'error':str(exc)})
        if not frames:
            continue
        with threadpool_limits(limits=1):
            values = model.predict_proba(pd.concat(frames, ignore_index=True))[:,1]
        offset = 0
        for game, payload, raw, shots in records:
            shots['xg'] = values[offset:offset+len(shots)]; offset += len(shots)
            people = payload['rosterSpots']; teams = {}
            for side in ('home','away'):
                team_id = payload[side+'Team']['id']; own = shots[shots.team_id==team_id]; other = shots[shots.team_id!=team_id]
                players = {str(p['playerId']):{'position':p['positionCode'], 'name':p['firstName']['default']+' '+p['lastName']['default'],
                           'xg':float(own.loc[own.player_id==p['playerId'],'xg'].sum()),
                           'goals':int(own.loc[own.player_id==p['playerId'],'goal'].sum())}
                           for p in people if p['teamId']==team_id and p['positionCode']!='G'}
                teams[side] = {'players':players, 'xgf_per_60_regulation':float(own.xg.sum()),
                    'xga_per_60_regulation':float(other.xg.sum()),
                    'high_danger_xgf_per_60_regulation':float(own.loc[own.xg>=.2,'xg'].sum()),
                    'high_danger_xga_per_60_regulation':float(other.loc[other.xg>=.2,'xg'].sum())}
            atomic_json({'game_id':str(game['game_id']), 'day':score_day(game,'nhl').isoformat(), 'teams':teams,
                'roster':people, 'source_sha256':hashlib.sha256(raw).hexdigest(), 'shot_model_sha256':report['artifact_sha256'],
                'pregame_availability_proven':False, 'definition':'All-strength regulation xG per measured 60-minute completed game; high danger means shot xG >= 0.20.'},
                output/f'{game["game_id"]}.json')
            accepted += 1
        print('Player feature cache',season,accepted,'games',flush=True)
    return {'games':accepted,'failed':failures}


class PlayerHistory:
    def __init__(self, games, feature_root, goalie_rows, shift_root):
        self.games = sorted(games, key=lambda g:(score_day(g,'nhl'),str(g['game_id'])))
        self.root, self.shift_root = Path(feature_root), Path(shift_root)
        self.goalies = GoalieHistory(goalie_rows)
        self._reset()

    def _reset(self):
        self.forms=defaultdict(lambda:deque(maxlen=35)); self.players=defaultdict(lambda:deque(maxlen=35))
        self.previous={}; self.pairs=defaultdict(lambda:deque(maxlen=35)); self.index=0; self.day=''

    def features(self, game, active, starters):
        day = score_day(game,'nhl').isoformat()
        if day<self.day:
            self._reset()
        self.day=day
        forms,players,previous,pair_history=self.forms,self.players,self.previous,self.pairs
        while self.index<len(self.games):
            old=self.games[self.index]
            if score_day(old,'nhl').isoformat() >= day:
                break
            self.index+=1
            path = self.root/f'{old["game_id"]}.json'
            cached = json.loads(path.read_text()) if path.exists() else None
            for side in ('home','away'):
                team = old[side]; values = cached['teams'][side] if cached else None
                forms[team].append(values)
                if values:
                    previous[team] = set(values['players'])
                    for player,value in values['players'].items():
                        players[player].append(value)
                shift_path = self.shift_root/f'{old["game_id"]}.json'
                pairs = json.loads(shift_path.read_text()).get('defensive_pairs_minutes') if shift_path.exists() else None
                # Attribute each pair to the playing roster from that same historical game.
                own_pairs = ({pair: minutes for pair, minutes in pairs.items()
                              if all(player in values['players'] for player in pair.split(':'))}
                             if values and pairs is not None else None)
                pair_history[team].append(own_pairs)
        values = self.goalies.features(day, starters).tolist(); details = {}
        for side in ('home','away'):
            team = game[side]; roster = [p for p in active[side] if p['position']!='G']; ids = {str(p['id']) for p in roster}
            history = forms[team]; known = [r for r in history if r]
            last = previous.get(team,set())
            rates = {p:np.mean([[r['xg'],r['goals']] for r in players[p]],axis=0) for p in ids|last if players[p]}
            complete = all(p in rates for p in ids) and len(known)>=MIN_SAMPLES
            offence = np.sum([rates[p] for p in ids],axis=0).tolist() if complete else [np.nan,np.nan]
            missing = sum(rates[p][0] for p in last-ids if p in rates) if complete else np.nan
            retained = len(last&ids)/len(last) if last else np.nan
            quality = [np.mean([r[key] for r in known]) if len(known)>=MIN_SAMPLES else np.nan for key in SIDE_FEATURES[4:8]]
            pairs = [p for p in pair_history[team] if p]
            own_defenders = {str(p['id']) for p in roster if p['position']=='D'}
            numerator = denominator = 0.
            for pairs_row in pairs:
                for pair,minutes in pairs_row.items():
                    a,b=pair.split(':')
                    denominator += minutes
                    if a in own_defenders and b in own_defenders:
                        numerator += minutes
            pair_fraction = numerator/denominator if len(pairs)>=MIN_SAMPLES and denominator>0 else np.nan
            extra = [*offence,missing,retained,*quality,pair_fraction]; values.extend(extra)
            details[side] = {'active_player_ids':sorted(map(int,ids)), 'starting_goalie_id':starters[0 if side=='home' else 1],
                             'verified_team_history_games':len(known),'verified_pair_history_games':len(pairs),
                             'unknown_active_player_ids':[int(p) for p in ids if p not in rates]}
        vector=np.asarray(values,dtype=float)
        assert len(vector)==len(FEATURES)
        return vector, details
