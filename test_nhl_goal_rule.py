"""NHL goal performance under the user's goal rule: true/false/pending/not predicted per day."""
import json
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone

from nhl_goal_display import shown_status
from nhl_goal_rule import performance, summarize


def row(game_id, day, status, prediction=None, actual=None, captured=True):
    fixture = {'away': 'BOS', 'home': 'DET', 'away_name': 'Boston', 'home_name': 'Detroit', 'start_time_utc': day + 'T23:00:00Z'}
    return {'game_id': game_id, 'game_date': day, 'fixture': json.dumps(fixture),
            'prediction': json.dumps({'score': prediction}) if prediction else None,
            'captured_at': day + 'T18:00:00+00:00' if captured and prediction else None,
            'status': status, 'actual': json.dumps(actual) if actual else None}


class GoalRuleChecks(unittest.TestCase):
    def test_days_and_overall(self):
        rows = [row('1', '2026-11-21', 'near_correct', [4, 2], [4, 1]),     # home wins, home exact -> true
                row('2', '2026-11-21', 'missed', [4, 2], [2, 3]),           # wrong winner -> false
                row('3', '2026-11-21', 'missed_deadline'),                  # not predicted
                row('4', '2026-11-22', 'captured', [2, 4]),                 # pending
                row('5', '2026-11-22', 'excluded')]                         # left out
        result = summarize(rows, '2026-11-21')
        self.assertEqual(result['overall'], {'success_points': 1, 'failure_points': 1, 'pending': 1, 'not_predicted': 1, 'accuracy': .5})
        self.assertEqual([r['result'] for r in result['records']], ['true', 'false', 'not_predicted'])
        self.assertEqual([d['date'] for d in result['days']], ['2026-11-22', '2026-11-21'])

    def test_release_change_keeps_every_saved_pick(self):
        # A new goal-model release must not hide the picks saved under the old one (24 Dec 2026).
        db = sqlite3.connect(':memory:')
        keys = ('game_id', 'game_date', 'fixture', 'prediction', 'captured_at', 'status', 'actual', 'release')
        db.execute(f'CREATE TABLE fixed_pair_picks ({", ".join(keys)})')
        saved = [{**row('1', '2026-12-23', 'near_correct', [4, 2], [4, 1]), 'release': 'old'},
                 {**row('2', '2026-12-23', 'missed', [4, 2], [2, 3]), 'release': 'old'},
                 {**row('3', '2026-12-10', 'scheduled'), 'release': 'old'},         # never saved, game long over
                 {**row('4', '2026-12-27', 'missed', [1, 4], [2, 3]), 'release': 'old'},
                 {**row('4', '2026-12-27', 'exact', [2, 3], [2, 3]), 'release': 'new'}]   # current release wins
        db.executemany(f'INSERT INTO fixed_pair_picks VALUES ({",".join("?" * len(keys))})',
                       [tuple(item[key] for key in keys) for item in saved])
        db.commit()
        before = db.total_changes

        class Service:
            @contextmanager
            def ledger(self):
                yield db

        overall = performance(Service(), 'new')['overall']
        self.assertEqual((overall['success_points'], overall['failure_points']), (2, 1))
        self.assertEqual((overall['not_predicted'], overall['pending']), (1, 0))
        self.assertEqual(db.total_changes, before, 'performance is read-only')

    def test_started_game_without_a_pick_is_not_waiting(self):
        now = datetime(2026, 12, 26, tzinfo=timezone.utc)
        self.assertEqual(shown_status(row('1', '2026-12-10', 'scheduled'), now), 'missed_deadline')
        self.assertEqual(shown_status(row('2', '2026-12-28', 'scheduled'), now), 'scheduled')
        self.assertEqual(shown_status(row('3', '2026-12-10', 'captured', [2, 4]), now), 'captured')


if __name__ == '__main__':
    unittest.main()
