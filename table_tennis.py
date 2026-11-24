"""Verified public WTT adult-singles archives; live fixtures remain unavailable."""
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
import brotli
from update_data import atomic_json

HOST = 'wtt-web-frontdoor-cthahjeqhbh6aqe3.a01.azurefd.net'
BASE = 'https://' + HOST
LIMIT = 48 * 1024 * 1024
_cache_lock = threading.Lock()


def decode(raw, encoding):
    if len(raw) > LIMIT:
        raise RuntimeError('WTT response is too large.')
    if encoding == 'gzip':
        import zlib
        decoder = zlib.decompressobj(31)
        value = decoder.decompress(raw, LIMIT + 1)
        if len(value) > LIMIT or not decoder.eof:
            raise RuntimeError('WTT compressed response exceeds its limit or is truncated.')
        return value
    if encoding == 'br' or raw.lstrip()[:1] not in (b'{', b'[', b'\xef'):
        try:
            decoder = brotli.Decompressor()
            chunks = [decoder.process(raw, output_buffer_limit=LIMIT + 1)]
            total = len(chunks[0])
            while not decoder.is_finished():
                if total > LIMIT or decoder.can_accept_more_data():
                    raise RuntimeError('WTT Brotli response is oversized or truncated.')
                part = decoder.process(b'', output_buffer_limit=LIMIT + 1 - total)
                chunks.append(part); total += len(part)
            if total > LIMIT:
                raise RuntimeError('WTT Brotli response is too large.')
            return b''.join(chunks)
        except brotli.error as exc:
            raise RuntimeError('Invalid WTT compression.') from exc
    return raw


def normalize(records, event, competition):
    if not isinstance(records, list):
        raise RuntimeError('WTT archive must contain a match list.')
    expected = {'MS': 'Men Singles', 'WS': 'Women Singles'}[competition]
    games, rejected = {}, []
    for record in records:
        if record.get('subEventType') != expected:
            continue
        try:
            card = record['match_card']
            if not isinstance(card, dict) or card.get('resultStatus') != 'OFFICIAL':
                raise ValueError('Result is not official.')
            event_id = str(event['eventId'])
            if str(card['eventId']) != event_id:
                raise ValueError('Wrong event identity.')
            moment = datetime.strptime(card['matchDateTime']['startDateUTC'], '%m/%d/%Y %H:%M:%S').replace(tzinfo=timezone.utc)
            if moment > datetime.now(timezone.utc):
                raise ValueError('An official result has a future start time.')
            competitors = card['competitiors']
            sides = {person['competitorType']: person for person in competitors}
            if len(competitors) != 2 or set(sides) != {'H', 'A'}:
                raise ValueError('Singles match requires two distinct sides.')
            score = re.fullmatch(r'(\d+)\s*-\s*(\d+)', str(card.get('resultOverallScores') or card.get('overallScores') or ''))
            if not score or max(map(int, score.groups())) > 9:
                raise ValueError('Unverified final set score.')
            code = str(card['documentCode'])
            if not re.fullmatch(r'[A-Z0-9_-]{10,100}', code):
                raise ValueError('Invalid WTT match document.')
            scores = tuple(map(int, score.groups()))
            irm = ' '.join(str(person.get('irm') or '') for person in competitors).upper()
            walkover = any(word in irm for word in ('WO', 'W/O', 'WALK'))
            retired = 'RET' in irm
            g = {'game_id': 'wtt-' + event_id + '-' + hashlib.sha256(code.encode()).hexdigest()[:24],
                 'start_time_utc': moment.isoformat(), 'game_date': moment.date().isoformat(), 'season': moment.year,
                 'state': 'OFF', 'neutral': True, 'game_type': event['eventName'], 'venue': card.get('venueName', ''),
                 'clock': '', 'period': card.get('currentGameNumber', 0), 'time_confirmed': True,
                 'status_detail': 'Walkover' if walkover else 'Retired' if retired else 'Final',
                 'model_eligible': not walkover and scores[0] != scores[1],
                 'winner': 'home' if scores[0] > scores[1] else 'away' if scores[1] > scores[0] else None,
                 'home_score': scores[0], 'away_score': scores[1], 'surface': 'unknown', 'season_phase': 'tournament',
                 'event_id': event_id, 'best_of': card.get('matchConfig', {}).get('bestOfXGames'),
                 'source_url': 'https://worldtabletennis.com/eventInfo?eventId=' + event_id,
                 'source_api_url': BASE + '/websitearchivedresults/' + event_id + '/officialresult/officialresult.json'}
            for side, key in (('home', 'H'), ('away', 'A')):
                person = sides[key];identity = str(person['competitiorId']);name = person['competitiorName']
                if not re.fullmatch(r'\d{1,20}', identity) or not isinstance(name, str) or not 1 <= len(name) <= 150:
                    raise ValueError('Invalid player identity.')
                g[side], g[side + '_name'] = identity, name
                g[side + '_participant'] = {'id': identity, 'name': name, 'abbreviation': name, 'logo': None}
            if g['home'] == g['away']:
                raise ValueError('Duplicated player.')
            games[g['game_id']] = g
        except (KeyError, TypeError, ValueError) as exc:
            rejected.append({'document': record.get('documentCode'), 'reason': str(exc)[:160]})
    return list(games.values()), rejected


def collect(fetch, cache, competition, start, end):
    from datetime import date, timedelta
    start, end = date.fromisoformat(str(start)), date.fromisoformat(str(end))
    end = min(end, datetime.now(timezone.utc).date() - timedelta(days=1))
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    def cached(filename, url, ttl):
        p = cache / filename
        if p.is_file() and time.time() - p.stat().st_mtime < ttl:
            return json.loads(p.read_text())
        value = fetch(url)
        if not isinstance(value, list):
            raise RuntimeError('WTT returned a malformed public archive or calendar.')
        atomic_json(value, p)
        return value
    with _cache_lock:
        events = cached('events.json', BASE + '/websitestaticapifiles/general/wtt_upcoming_only_events_list.json', 3600)
        selected = []
        for event in events:
            if not isinstance(event, dict) or not str(event.get('eventId', '')).isdigit():
                raise RuntimeError('WTT calendar contains an invalid event identity.')
            subs = json.loads(event.get('subEvents') or '[]')
            adult = any(s.get('subEventName') in ("Men's Singles", "Women's Singles") for s in subs)
            if adult and event.get('startDateTime', '')[:10] <= end.isoformat() and event.get('endDateTime', '')[:10] >= start.isoformat():
                selected.append(event)
        if not selected:
            raise RuntimeError('No verified WTT adult-singles events cover the requested period.')
        games, unavailable, rejected = {}, [], []
        for event in sorted(selected, key=lambda row: row['startDateTime']):
            identity = str(event['eventId'])
            url = BASE + '/websitearchivedresults/' + identity + '/officialresult/officialresult.json'
            try:
                rows = cached('event-' + identity + '.json', url, 86400)
                if not rows:
                    raise RuntimeError('Official archive is empty.')
                values, errors = normalize(rows, event, competition)
                rejected.extend({'event_id': identity, **error} for error in errors)
                for game in values:
                    if start.isoformat() <= game['game_date'] <= end.isoformat():
                        games[game['game_id']] = game
            except RuntimeError as exc:
                if getattr(exc.__cause__, 'code', None) in (401, 403, 429):
                    raise RuntimeError('WTT denied access or reached its request limit; collection stopped.') from exc
                unavailable.append({'event_id': identity, 'reason': str(exc)[:160]})
        if not games:
            raise RuntimeError('No verified official WTT match results were available; previous history was preserved.')
    return list(games.values()), {'source': 'Official WTT full archives', 'requested_start': start.isoformat(),
        'requested_end': end.isoformat(), 'events_checked': len(selected), 'unavailable_events': unavailable,
        'rejected_records': rejected, 'history_only': True, 'live_schedule_connected': False,
        'note': 'Covered WTT adult singles archives only. Live and upcoming fixtures are not connected. Unavailable archives are not assumed complete.'}
