"""Read-only audit of real NHL capture timing and official final settlement."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from nhl_fixed_pair import fingerprints
from operations import PROJECT, digest, safe_path
from update_data import atomic_json, fetch_json

EVIDENCE = PROJECT/'data/operations/nhl-remaining-20261118'
# A game with no saved pick by its five-hour deadline can never get one once it has started. Such misses
# stay listed as errors for this grace period so a fresh failure stands out, then move to the separate
# "missed (unrecoverable)" list: still counted in captures_missing and shown, still excluded from accuracy.
UNRECOVERABLE_AFTER = timedelta(hours=24)


def grade(actual, predicted):
    errors = [abs(a-p) for a,p in zip(actual,predicted)]
    return 'exact' if errors == [0,0] else 'near_correct' if min(errors)==0 and max(errors)<=1 else 'missed'


def audit():
    now = datetime.now(timezone.utc)
    config_path = PROJECT/'data/goals/fixed-pair.json'
    config = json.loads(config_path.read_bytes())
    assert digest(config_path) == config_path.with_suffix('.json.sha256').read_text().strip()
    assert config['code_sha256'] == fingerprints()
    assert digest(safe_path(PROJECT,config['model'])) == config['model_sha256']
    baseline_path = EVIDENCE/'capture-baseline.json'
    baseline = json.loads(baseline_path.read_text()) if baseline_path.exists() else {}
    with sqlite3.connect('file:'+str(PROJECT/'data/goals/predictions.sqlite3')+'?mode=ro',uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM fixed_pair_picks WHERE release=? AND (game_date>=date('now','-7 day') OR status='captured') ORDER BY game_id",(config['release'],)).fetchall()
    feeds, records, errors, unrecoverable = {}, [], [], []
    for row in rows:
        fixture = json.loads(row['fixture'])
        start = datetime.fromisoformat(fixture['start_time_utc'].replace('Z','+00:00'))
        item = {'game_id':row['game_id'],'status':row['status'],'start_time_utc':start.isoformat(),
                'captured_at':row['captured_at'],'official_final_verified':False}
        item['capture_due'] = row['status'] != 'excluded' and now > start-timedelta(hours=5)
        item['capture_missing'] = item['capture_due'] and not row['captured_at']
        item['missed_unrecoverable'] = item['capture_missing'] and now >= start+UNRECOVERABLE_AFTER
        if item['missed_unrecoverable']:
            unrecoverable.append(row['game_id']+': missed (unrecoverable) - no saved forecast before five-hour deadline')
        elif item['capture_missing']:
            errors.append(row['game_id']+': no saved forecast before five-hour deadline')
        if row['captured_at']:
            remaining = (start-datetime.fromisoformat(row['captured_at'])).total_seconds()
            item['seconds_before_start'] = remaining
            window = int(config.get('capture_window_seconds', 120))
            if not 18000 <= remaining <= 18000 + window: errors.append(row['game_id']+': capture outside window')
            frozen = {key:row[key] for key in ('fixture','prediction','captured_at')}
            key = config['release']+':'+row['game_id']
            if key in baseline and baseline[key] != frozen: errors.append(row['game_id']+': frozen prediction changed')
            baseline.setdefault(key,frozen)
            if now >= start:
                day = row['game_date']
                if day not in feeds:
                    feeds[day] = fetch_json('https://api-web.nhle.com/v1/score/'+day,timeout=15)
                official = next((g for g in feeds[day]['games'] if str(g['id'])==row['game_id']),None)
                if official is None: errors.append(row['game_id']+': official fixture missing')
                elif official.get('gameState') in ('OFF','FINAL'):
                    assert official['homeTeam']['abbrev']==fixture['home'] and official['awayTeam']['abbrev']==fixture['away']
                    actual = [official['homeTeam']['score'],official['awayTeam']['score']]
                    assert all(type(v) is int and v>=0 for v in actual) and actual[0]!=actual[1]
                    expected = grade(actual,json.loads(row['prediction'])['score'])
                    item.update(official_final=actual,expected_result=expected)
                    item['official_final_verified'] = row['actual'] is not None and json.loads(row['actual'])==actual and row['status']==expected
                    if not item['official_final_verified']: errors.append(row['game_id']+': settlement awaiting worker or disagrees with official final')
        records.append(item)
    EVIDENCE.mkdir(parents=True,exist_ok=True)
    atomic_json(baseline,baseline_path)
    status = 'failed' if errors else 'missed_unrecoverable' if unrecoverable else 'ok'
    result = {'status':status,'checked_at':now.isoformat(),'release':config['release'],
              'captured':sum(bool(r['captured_at']) for r in records),
              'captures_due':sum(r['capture_due'] for r in records),
              'captures_missing':sum(r['capture_missing'] for r in records),
              'official_finals_verified':sum(r['official_final_verified'] for r in records),
              'results_pending':sum(bool(r['captured_at']) and not r['official_final_verified'] for r in records),
              'captures_missed_unrecoverable':len(unrecoverable),
              'errors':errors,'missed_unrecoverable':unrecoverable,'records':records}
    atomic_json(result,EVIDENCE/'capture-and-results-audit.json')
    print(json.dumps(result))
    return result


if __name__ == '__main__':
    assert grade([3,2],[3,2])=='exact'
    assert grade([4,2],[3,2])=='near_correct'
    assert grade([4,3],[3,2])=='missed'
    try:
        raise SystemExit(0 if audit()['status'] in ('ok','missed_unrecoverable') else 1)
    except (OSError,RuntimeError,ValueError,KeyError,AssertionError) as error:
        atomic_json({'status':'failed','checked_at':datetime.now(timezone.utc).isoformat(),
                     'error':str(error) or type(error).__name__},EVIDENCE/'capture-and-results-audit.json')
        raise
