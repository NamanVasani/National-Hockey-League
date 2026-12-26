"""Read-only NHL goal-prediction performance under the user's goal rule (winner-page layout).

The user's rule (2026-11-19): a goal prediction is correct when the team predicted to score more wins and one score
is exact or both are within ±1 (or both exact). Every fixed-pair row is classified:
  true / false  — saved before the game and settled against the official final
  pending       — saved (or still due) and the game has no final yet
  not_predicted — no prediction was saved before the deadline (counted separately, never as a success)
Excluded fixtures (participants or confirmed timing changed) are left out. Rows are only read; the pinned model,
its ledger and its own success measure are unchanged.
"""
import json

from score_decision import rule_success

NOT_PREDICTED = ('missed_deadline', 'inference_failure')


def classify(row):
    status = row['status']
    if status == 'excluded':
        return None
    if status in NOT_PREDICTED:
        return 'not_predicted'
    if row['captured_at'] and row['actual'] and row['prediction']:
        return 'true' if rule_success(json.loads(row['prediction'])['score'], json.loads(row['actual'])[:2]) else 'false'
    return 'pending'


def summarize(rows, day=None):
    days, records, games = {}, [], []
    for row in rows:
        result = classify(row)
        if result is None:
            continue
        # Display only (India dates, 21 Dec): one line per game so the page can regroup by the viewer's date.
        try:
            start = json.loads(row['fixture']).get('start_time_utc')
        except (TypeError, ValueError):
            start = None
        games.append({'date': row['game_date'], 'start_time_utc': start, 'result': result})
        entry = days.setdefault(row['game_date'], {'date': row['game_date'], 'success_points': 0, 'failure_points': 0,
                                                    'pending': 0, 'not_predicted': 0})
        entry[{'true': 'success_points', 'false': 'failure_points'}.get(result, result)] += 1
        if row['game_date'] == day:
            fixture = json.loads(row['fixture'])
            records.append({'game_id': row['game_id'], 'away': fixture['away'], 'home': fixture['home'],
                            'away_name': fixture.get('away_name', fixture['away']), 'home_name': fixture.get('home_name', fixture['home']),
                            'start_time_utc': fixture['start_time_utc'], 'captured_at': row['captured_at'],
                            'prediction': json.loads(row['prediction'])['score'] if row['prediction'] else None,
                            'actual': json.loads(row['actual']) if row['actual'] else None, 'status': row['status'],
                            'result': result})
    for entry in days.values():
        settled = entry['success_points'] + entry['failure_points']
        entry['accuracy'] = entry['success_points'] / settled if settled else None
    ordered = sorted(days.values(), key=lambda entry: entry['date'], reverse=True)
    success = sum(entry['success_points'] for entry in ordered)
    failure = sum(entry['failure_points'] for entry in ordered)
    return {'rule': 'The predicted winner wins, and one score is exact or both are within 1 goal.',
            'overall': {'success_points': success, 'failure_points': failure,
                        'pending': sum(entry['pending'] for entry in ordered),
                        'not_predicted': sum(entry['not_predicted'] for entry in ordered),
                        'accuracy': success / (success + failure) if success + failure else None},
            'days': ordered, 'games': games, 'records': sorted(records, key=lambda item: (item['start_time_utc'], item['game_id']))}


def performance(service, release, day=None):
    # Every release counts, one row per game (26 Dec 2026): a new goal-model release used to hide all earlier picks
    # here. Saved rows are only read; merging and the "no pick saved" status exist on screen only.
    from nhl_goal_display import merge_releases, shown_status
    keys = ('game_id', 'game_date', 'fixture', 'prediction', 'captured_at', 'status', 'actual', 'release')
    with service.ledger() as db:
        rows = db.execute(f'SELECT {", ".join(keys)} FROM fixed_pair_picks ORDER BY game_id').fetchall()
    merged = merge_releases([dict(zip(keys, row)) for row in rows], release)
    return summarize([{**row, 'status': shown_status(row)} for row in merged], day)
