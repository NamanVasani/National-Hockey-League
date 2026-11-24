"""Durable collection state and fail-closed, genuinely pregame NHL evidence."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

from nhl_pregame import RosterHTML, RosterRedirect, fetch_roster, parse_roster, roster_url
from urllib.request import Request, build_opener
from update_data import WEB_API_BASE, fetch_json

MAX_AGE = 300


def moment(value):
    if not isinstance(value,str): raise ValueError('A telemetry timestamp is missing or invalid.')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Telemetry timestamps must include a timezone.')
    return result


def complete_roster(raw, game, allow_finished=False):
    if not isinstance(raw,str):
        raise ValueError('No official playing-roster report is available.')
    result = parse_roster(raw, game, allow_finished=allow_finished)
    parser = RosterHTML(); parser.feed(raw); parser.close()
    tables = [table for table in parser.tables if table['rows'] and
              [cell['text'].strip() for cell in table['rows'][0]] == ['#', 'Pos', 'Name']]
    if 'Scratches' not in ' '.join(parser.text) or len(tables) != 4:
        raise ValueError('Official playing roster does not explicitly report both scratch lists.')
    for side, table in zip(('away', 'home'), tables[2:]):
        scratches = []
        for row in table['rows'][1:]:
            values = [' '.join(cell['text'].split()) for cell in row]
            if len(values) != 3 or not values[0].isdigit() or values[1] not in ('G', 'D', 'C', 'L', 'R') or not values[2]:
                raise ValueError('Invalid official scratched-player identity.')
            scratches.append({'number': int(values[0]), 'position': values[1], 'name': values[2]})
        active = {player['number'] for player in result[side]['players']}
        numbers = [player['number'] for player in scratches]
        if len(numbers) != len(set(numbers)) or active.intersection(numbers):
            raise ValueError('Active and scratched players overlap or are duplicated.')
        result[side]['scratches'] = scratches
    result['injury_diagnoses'] = 'Not supplied by the official playing-roster report.'
    return result


def audit_log(path):
    probes=[]; gaps=[]
    if Path(path).exists():
        for line in Path(path).read_text(errors='replace').splitlines():
            if not line.startswith('{'): continue
            try: record=json.loads(line)
            except ValueError: continue
            if record.get('checked_at'): probes.append(record['checked_at'])
    for a,b in zip(probes,probes[1:]):
        seconds=(moment(b)-moment(a)).total_seconds()
        if seconds>180: gaps.append({'since':a,'until':b,'seconds':seconds})
    return gaps


class Telemetry:
    def __init__(self, root):
        self.path = Path(root) / 'telemetry.sqlite3'
        self._log_imported=False

    @contextmanager
    def db(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        c = sqlite3.connect(self.path, timeout=15); c.row_factory = sqlite3.Row
        try:
            self.path.chmod(0o600)
            c.execute('PRAGMA journal_mode=WAL')
            c.executescript('''CREATE TABLE IF NOT EXISTS heartbeat (
                id INTEGER PRIMARY KEY CHECK(id=1), attempted_at TEXT, completed_at TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS gaps (
                id INTEGER PRIMARY KEY, since TEXT NOT NULL, until TEXT NOT NULL,
                status TEXT NOT NULL, detail TEXT, cursor_day TEXT, UNIQUE(since,until));
                CREATE TABLE IF NOT EXISTS observations (
                game_id TEXT NOT NULL, source TEXT NOT NULL, observed_at TEXT NOT NULL,
                start_time TEXT NOT NULL, usable_pregame INTEGER NOT NULL,
                sha256 TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(game_id,source,observed_at));''')
            with c:
                yield c
        finally:
            c.close()

    def begin(self, now=None):
        now = now or datetime.now(timezone.utc)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            previous = c.execute('SELECT * FROM heartbeat WHERE id=1').fetchone()
            if not self._log_imported:
                gaps=audit_log(self.path.parent.parent/'operations/local-service.log')
                for gap in gaps:
                    if not now-timedelta(days=3)<=moment(gap['until'])<=now: continue
                    c.execute('INSERT OR IGNORE INTO gaps(since,until,status) VALUES (?,?,?)',
                              (gap['since'],gap['until'],'recovering'))
                self._log_imported=True
            if previous and (now-moment(previous['attempted_at'])).total_seconds() > 180:
                c.execute('INSERT INTO gaps(since,until,status) VALUES (?,?,?)',
                          (previous['attempted_at'], now.isoformat(), 'recovering'))
            c.execute('INSERT INTO heartbeat VALUES (1,?,NULL,?) ON CONFLICT(id) DO UPDATE '
                      'SET attempted_at=excluded.attempted_at,error=excluded.error',
                      (now.isoformat(), 'Collection has not completed.'))

    def save(self, game, source, payload, now=None):
        if source not in ('landing','boxscore','roster','home_roster','away_roster') or not isinstance(payload,dict):
            raise ValueError('Unsupported or malformed telemetry source.')
        supplied_now=now
        now = now or datetime.now(timezone.utc)
        start = moment(game['start_time_utc'])
        usable = now < start and game['state'] in ('FUT', 'PRE') and game.get('time_confirmed') is not False
        if source in ('landing', 'boxscore'):
            if (str(payload.get('id')) != str(game['game_id']) or payload.get('gameType') != 2
                    or moment(payload['startTimeUTC']) != start
                    or any(payload.get(side+'Team', {}).get('abbrev') != game[side] for side in ('home', 'away'))):
                raise ValueError('Telemetry feed disagrees with the fixture identity or start.')
            usable &= payload.get('gameState') in ('FUT', 'PRE') and payload.get('gameScheduleState', 'OK') == 'OK'
        raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            observed = datetime.now(timezone.utc) if supplied_now is None else supplied_now
            usable &= observed < start
            c.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?)',
                      (str(game['game_id']), source, observed.isoformat(), start.isoformat(), int(usable),
                       hashlib.sha256(raw.encode()).hexdigest(), raw))

    def latest(self, game, source, now=None):
        now = now or datetime.now(timezone.utc)
        with self.db() as c:
            row = c.execute('SELECT * FROM observations WHERE game_id=? AND source=? '
                            'ORDER BY observed_at DESC LIMIT 1', (str(game['game_id']), source)).fetchone()
        if (row is None or not row['usable_pregame'] or moment(row['start_time']) != moment(game['start_time_utc'])
                or not 0 <= (now-moment(row['observed_at'])).total_seconds() <= MAX_AGE):
            raise ValueError(f'Missing or stale pregame telemetry: {source}.')
        if hashlib.sha256(row['payload'].encode()).hexdigest() != row['sha256']:
            raise ValueError('Telemetry observation checksum failed.')
        return json.loads(row['payload']), {'observed_at': row['observed_at'], 'sha256': row['sha256']}

    def preflight(self, game, now=None):
        now = now or datetime.now(timezone.utc)
        failures, sources, payloads = [], {}, {}
        if (game['state'] not in ('FUT', 'PRE') or moment(game['start_time_utc']) <= now
                or game.get('time_confirmed') is False or not game.get('model_eligible', True)):
            failures.append('Fixture is not a verified, unstarted regular-season game.')
        with self.db() as c:
            heartbeat = c.execute('SELECT * FROM heartbeat WHERE id=1').fetchone()
            recovering=c.execute("SELECT count(*) FROM gaps WHERE status='recovering'").fetchone()[0]
        if (heartbeat is None or heartbeat['error'] or not heartbeat['completed_at']
                or recovering or not 0 <= (now-moment(heartbeat['completed_at'])).total_seconds() <= 180):
            failures.append('Telemetry recovery or heartbeat is incomplete, failed or overdue.')
        for source in ('landing', 'boxscore', 'roster', 'home_roster', 'away_roster'):
            try:
                payloads[source], sources[source] = self.latest(game, source, now)
            except (ValueError, KeyError) as exc:
                failures.append(str(exc))
        evidence = None
        if 'roster' in payloads:
            try:
                evidence = complete_roster(payloads['roster']['html'], game)
            except (ValueError, KeyError) as exc:
                failures.append(str(exc))
        return {'passed': not failures, 'blockers': failures, 'sources': sources,
                'roster': evidence, 'payloads': payloads, 'checked_at': now.isoformat()}

    def audit(self):
        with self.db() as c:
            gaps=[dict(row) for row in c.execute('SELECT * FROM gaps ORDER BY since')]
            observations=[dict(row) for row in c.execute('SELECT game_id,source,observed_at,start_time,usable_pregame,sha256 FROM observations')]
        for gap in gaps:
            affected=sorted({row['game_id'] for row in observations
                             if moment(gap['since'])<=moment(row['start_time'])<=moment(gap['until'])})
            gap['affected_fixture_ids']=affected
            if gap['status']!='recovering':
                gap['status']='audited_with_irrecoverable_pregame_loss' if affected else 'recovered'
                gap['detail']=json.dumps({'irrecoverable_pregame_game_ids':affected})
        return {'checked_at':datetime.now(timezone.utc).isoformat(),'gaps':gaps,'observations':observations,
                'note':'Probe gaps indicate missing operational evidence. Later downloads cannot establish pregame availability.'}

    def collect(self, predictor):
        self.begin()
        now = datetime.now(timezone.utc); today = now.astimezone(ZoneInfo('America/New_York')).date()
        with self.db() as c:
            gaps = [dict(row) for row in c.execute("SELECT * FROM gaps WHERE status='recovering'")]
        days = {today, today+timedelta(days=1)}
        for gap in gaps:
            first = (datetime.fromisoformat(gap['cursor_day']).date() if gap['cursor_day'] else
                     moment(gap['since']).astimezone(ZoneInfo('America/New_York')).date())
            # Long downtime is audited in full; requests resume one league day per cycle.
            days.add(first)
        games, errors, retrospective = {}, [], []
        for day in sorted(days):
            try:
                for game in predictor.fixtures(day):
                    if game['game_type'] == 'Regular season':
                        games[str(game['game_id'])] = game
            except (ValueError, RuntimeError, OSError) as exc:
                errors.append(f'{day}: {exc}')
        for game in games.values():
            start = moment(game['start_time_utc'])
            future = start > datetime.now(timezone.utc) and game['state'] in ('FUT', 'PRE')
            if not future and not any(moment(g['since']) <= start <= moment(g['until']) for g in gaps):
                continue
            if not future:
                retrospective.append(str(game['game_id']))
            for source in ('landing', 'boxscore'):
                try:
                    payload = fetch_json(f'{WEB_API_BASE}/gamecenter/{game["game_id"]}/{source}', timeout=8)
                    self.save(game, source, payload)
                except (ValueError, RuntimeError, OSError, KeyError) as exc:
                    errors.append(f'{game["game_id"]}/{source}: {exc}')
            if not future:
                try:
                    request=Request(roster_url(game),headers={'User-Agent':'nhl-prediction/1.0','Accept':'text/html'})
                    with build_opener(RosterRedirect()).open(request,timeout=8) as response:
                        raw=response.read(1_000_001)
                    if len(raw)>1_000_000: raise ValueError('Roster report exceeds response limit.')
                    html=raw.decode('utf-8-sig'); complete_roster(html,game,allow_finished=True)
                    self.save(game,'roster',{'html':html,'availability':'retrospective_only'})
                except (ValueError,RuntimeError,OSError) as exc:
                    errors.append(f'{game["game_id"]}/retrospective_roster: {exc}')
                continue
            for side in ('home', 'away'):
                try:
                    payload = fetch_json(f'{WEB_API_BASE}/roster/{game[side]}/{game["season"]}', timeout=8)
                    players = [p for key in ('forwards', 'defensemen', 'goalies') for p in payload.get(key, [])]
                    if not players or len({p['id'] for p in players}) != len(players):
                        raise ValueError('Team roster is missing or contains duplicate identities.')
                    self.save(game, side+'_roster', payload)
                except (ValueError, RuntimeError, OSError, KeyError) as exc:
                    errors.append(f'{game["game_id"]}/{side}_roster: {exc}')
            if 0 < (start-datetime.now(timezone.utc)).total_seconds() <= 5400:
                try:
                    payload = fetch_roster(game)
                    self.save(game, 'roster', payload or {'html': None})
                except (ValueError, RuntimeError, OSError) as exc:
                    self.save(game, 'roster', {'html': None, 'error': str(exc)})
                    errors.append(f'{game["game_id"]}/roster: {exc}')
        with self.db() as c:
            completed = datetime.now(timezone.utc).isoformat()
            c.execute('UPDATE heartbeat SET completed_at=?,error=? WHERE id=1',
                      (completed, '; '.join(errors)[:2000] if errors else None))
            if not errors:
                for gap in gaps:
                    first = (datetime.fromisoformat(gap['cursor_day']).date() if gap['cursor_day'] else
                             moment(gap['since']).astimezone(ZoneInfo('America/New_York')).date())
                    until = moment(gap['until']).astimezone(ZoneInfo('America/New_York')).date()
                    lost=[str(game['game_id']) for game in games.values()
                          if moment(gap['since'])<=moment(game['start_time_utc'])<=moment(gap['until'])
                          and moment(game['start_time_utc'])<=datetime.now(timezone.utc)]
                    earlier=json.loads(gap['detail']).get('irrecoverable_pregame_game_ids',[]) if gap['detail'] else []
                    lost=sorted(set(lost+earlier))
                    if first < until:
                        next_day = datetime.combine(first+timedelta(days=1), datetime.min.time(), ZoneInfo('America/New_York'))
                        c.execute('UPDATE gaps SET cursor_day=?,detail=? WHERE id=?',
                                  (next_day.date().isoformat(), json.dumps({'irrecoverable_pregame_game_ids': lost}), gap['id']))
                    else:
                        c.execute('UPDATE gaps SET status=?,detail=? WHERE id=?',
                                  ('audited_with_irrecoverable_pregame_loss' if lost else 'recovered',
                                   json.dumps({'irrecoverable_pregame_game_ids': lost}), gap['id']))
        audit=self.audit()
        with self.db() as c:
            for gap in audit['gaps']:
                if gap['status']!='recovering':
                    c.execute('UPDATE gaps SET status=?,detail=? WHERE id=?',(gap['status'],gap['detail'],gap['id']))
        return {'checked_at': completed, 'errors': errors, 'irrecoverable_pregame_game_ids': retrospective,
                'fixtures': len(games), 'note': 'Post-start downloads are retrospective and cannot repair missing pregame observations.'}
