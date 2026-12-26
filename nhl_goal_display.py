"""Read-only helpers around the fixed NHL goal-pick ledger (fixed_pair_picks). Writes nothing.

Why this file (26 Dec 2026): when goal model v2 went live on 24 Dec the fixed pair got a NEW release id, and
FixedPair.progress() only reads the current release, so every pick frozen under the old release (21-24 Dec) vanished
from the Goal pages ("0 games"). The saved rows were never changed; they were only hidden. This module shows every
release's rows (current release wins for the same game) and lists games that still have no frozen pick close to
puck drop, so each pipeline run can alert loudly instead of failing silently.
Kept outside nhl_fixed_pair.py on purpose: that file is fingerprinted, and editing it would withhold goal picks.
"""
from datetime import datetime, timedelta, timezone
import json

from nhl_five_hour import moment


def merge_releases(rows, current):
    """One row per game_id: the current release's row, else the most recently captured older-release row."""
    chosen = {}
    for row in rows:
        old = chosen.get(row['game_id'])
        if old is None:
            chosen[row['game_id']] = row
        elif old['release'] != current and (row['release'] == current
                                            or (row['captured_at'] or '') > (old['captured_at'] or '')):
            chosen[row['game_id']] = row
    order = {row['game_id']: index for index, row in enumerate(rows)}
    return sorted(chosen.values(), key=lambda row: order[row['game_id']])


def _record(row):
    return {**json.loads(row['fixture']), 'prediction': json.loads(row['prediction']) if row['prediction'] else None,
            'captured_at': row['captured_at'], 'result': row['status'], 'reason': row['reason'],
            'actual': json.loads(row['actual']) if row['actual'] else None, 'release': row['release']}


def progress(fixed_pair, day=None):
    """FixedPair.progress(day) with every release's saved picks shown (read-only)."""
    result = fixed_pair.progress(day)
    if result is None:
        return None
    current = result['release']
    with fixed_pair.service.ledger() as db:
        fixed_pair.table(db)
        if day:
            rows = db.execute('SELECT * FROM fixed_pair_picks WHERE game_date=? ORDER BY game_id', (day,)).fetchall()
        else:
            rows = db.execute('SELECT * FROM fixed_pair_picks ORDER BY game_date DESC,game_id DESC').fetchall()
        every = merge_releases(db.execute('SELECT * FROM fixed_pair_picks ORDER BY game_id').fetchall(), current)
    records = merge_releases(rows, current)
    result['records'] = [_record(row) for row in (records if day else records[:200])]
    counts = {}
    for row in every:
        counts[row['status']] = counts.get(row['status'], 0) + 1
    settled = sum(counts.get(key, 0) for key in ('exact', 'near_correct', 'missed'))
    successful = counts.get('exact', 0) + counts.get('near_correct', 0)
    result['summary'] = {**counts, 'settled': settled, 'successful': successful,
                         'success_rate': successful / settled if settled else None}
    return result


def missing_picks(fixed_pair, hours=6.0, now=None):
    """Current-release games starting within `hours` (or already past the 5-hour deadline) with no frozen pick."""
    config, _ = fixed_pair.runtime()
    now = now or datetime.now(timezone.utc)
    with fixed_pair.service.ledger() as db:
        fixed_pair.table(db)
        rows = db.execute('SELECT * FROM fixed_pair_picks WHERE release=? AND captured_at IS NULL AND status<>?',
                          (config['release'], 'excluded')).fetchall()
    missing = []
    for row in rows:
        start = moment(json.loads(row['fixture'])['start_time_utc'])
        if now <= start <= now + timedelta(hours=hours):
            missing.append({'game_id': row['game_id'], 'game_date': row['game_date'],
                            'start_time_utc': start.isoformat(), 'status': row['status'], 'reason': row['reason']})
    return missing
