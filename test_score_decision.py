"""The user's goal-prediction rule and the published-pick decision layer."""
import unittest

from score_decision import aligned_pick, decide, football_pick, rule_success


class RuleChecks(unittest.TestCase):
    def test_user_examples(self):
        self.assertTrue(rule_success((5, 3), (4, 2)))   # 1.2 both within ±1, predicted winner wins
        self.assertTrue(rule_success((5, 3), (6, 4)))
        self.assertTrue(rule_success((5, 3), (5, 1)))   # 1.1 one exact, winner right
        self.assertTrue(rule_success((5, 3), (8, 3)))
        self.assertTrue(rule_success((5, 3), (5, 3)))   # 1.3 exact
        self.assertFalse(rule_success((5, 3), (3, 5)))  # wrong winner
        self.assertFalse(rule_success((5, 3), (5, 5)))  # one exact but a draw: winner did not win
        self.assertFalse(rule_success((5, 3), (7, 1)))  # winner right but both off by 2
        self.assertTrue(rule_success((1, 1), (2, 2)))   # predicted draw, drawn within ±1
        self.assertFalse(rule_success((1, 1), (2, 1)))


class BasketballRuleChecks(unittest.TestCase):
    def test_points_translation(self):
        self.assertTrue(rule_success((112, 105), (115, 98), sport='basketball'))   # home within ±5, winner right
        self.assertTrue(rule_success((112, 105), (120, 110), sport='basketball'))  # both within ±10
        self.assertFalse(rule_success((112, 105), (100, 106), sport='basketball')) # wrong winner
        self.assertFalse(rule_success((112, 105), (125, 93), sport='basketball'))  # both off by more than ±10/±5


class DecisionChecks(unittest.TestCase):
    def test_nhl_untouched(self):
        payload = {'score': [4, 2], 'expected': [3.1, 2.9]}
        self.assertIs(decide('nhl', payload, {'winner': 'away'}), payload)

    def test_set_sports_follow_the_winner_model(self):
        self.assertEqual(aligned_pick('tennis', [2, 1], 'away'), [1, 2])
        self.assertEqual(aligned_pick('volleyball', [3, 1], 'home'), [3, 1])
        out = decide('tennis', {'score': [2, 0]}, {'winner': 'away'})
        self.assertEqual(out['score'], [0, 2])
        self.assertEqual(out['model_score'], [2, 0])

    def test_points_sports_keep_total_and_flip_winner(self):
        pick = aligned_pick('basketball', [112, 108], 'away')
        self.assertLess(pick[0], pick[1])
        self.assertEqual(sum(pick), 220)

    def test_football_picks_are_realistic(self):
        pick, _ = football_pick([1.5, 1.1], {'home': .45, 'draw': .28, 'away': .27})
        self.assertLessEqual(max(pick), 2)

    def test_football_pick_is_legal_and_follows_strong_favourite(self):
        pick, chance = football_pick([2.4, .6], {'home': .75, 'draw': .15, 'away': .1})
        self.assertGreater(pick[0], pick[1])
        self.assertTrue(0 < chance <= 1)
        payload = decide('football', {'score': [1, 1], 'expected': [2.4, .6]}, {'home_probability': .75, 'draw_probability': .15, 'away_probability': .1, 'winner': 'home'})
        self.assertEqual(payload['decision_policy'], 'user_rule_decision_v2')
        self.assertEqual(payload['model_score'], [1, 1])



class LimitedHistoryChecks(unittest.TestCase):
    def test_only_history_shortfalls_use_the_fallback(self):
        from score_decision import LIMITED
        self.assertTrue(LIMITED.search('Insufficient history: need at least 30 prior matches per participant; home has 35, away has 25.'))
        self.assertTrue(LIMITED.search('Both participants need historical scores in this competition.'))
        self.assertFalse(LIMITED.search('Choose distinct participants and today or a future date.'))
        self.assertFalse(LIMITED.search('The score model includes results too recent for this forecast date.'))


class RescheduleChecks(unittest.TestCase):
    def test_voided_future_pick_is_replaced_and_kept_in_history(self):
        import json, sqlite3, tempfile
        from contextlib import contextmanager
        from datetime import datetime, timedelta, timezone
        from pathlib import Path
        from score_decision import decision_goal_prediction
        directory = tempfile.mkdtemp()
        path = Path(directory) / 'ledger.sqlite3'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE score_picks (sport, competition, game_id, captured_at, start_time, payload, actual)')
            db.execute('CREATE TABLE score_pick_revisions (sport, competition, game_id, captured_at, start_time, payload, actual, superseded_at)')
            void = json.dumps({'excluded': 'Fixture participants, date or pregame timing changed.'})
            db.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,?)', ('volleyball', 'w', '1', 'x', 'y', '{"score":[3,0]}', void))
            db.execute('INSERT INTO score_picks VALUES (?,?,?,?,?,?,?)', ('volleyball', 'w', '2', 'x', 'y', '{"score":[3,1]}', '[3,1]'))

        class Base:
            hub = None
            def record(self, *args): pass
            @contextmanager
            def ledger(self):
                connection = sqlite3.connect(path); connection.row_factory = sqlite3.Row
                with connection: yield connection
                connection.close()
            def predict(self, *args, **kwargs): return {'score': [1, 3]}

        engine = decision_goal_prediction(Base)()
        future = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
        games = [{'game_id': '1', 'state': 'FUT', 'start_time_utc': future, 'home': 'a', 'away': 'b'},
                 {'game_id': '2', 'state': 'FUT', 'start_time_utc': future, 'home': 'c', 'away': 'd'}]
        engine.record('volleyball', 'w', games)
        with sqlite3.connect(path) as db:
            rows = dict(db.execute('SELECT game_id, actual FROM score_picks').fetchall())
            payload = json.loads(db.execute("SELECT payload FROM score_picks WHERE game_id='1'").fetchone()[0])
            history = db.execute('SELECT count(*) FROM score_pick_revisions').fetchone()[0]
        self.assertIsNone(rows['1'])
        self.assertEqual(payload['score'], [1, 3])
        self.assertEqual(rows['2'], '[3,1]')  # settled result untouched
        self.assertEqual(history, 1)


if __name__ == '__main__':
    unittest.main()
