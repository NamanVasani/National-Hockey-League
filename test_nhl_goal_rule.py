"""NHL goal performance under the user's goal rule: true/false/pending/not predicted per day."""
import json
import unittest

from nhl_goal_rule import summarize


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


if __name__ == '__main__':
    unittest.main()
