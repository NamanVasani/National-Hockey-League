import unittest
from nhl_goal_tolerance import within_one


class WithinOne(unittest.TestCase):
    def test_counts_each_team_and_whole_match(self):
        rows = [('{"score":[3,2]}', '[4,1]'), ('{"score":[3,2]}', '[5,2]'), (None, '[1,0]')]
        self.assertEqual(within_one(rows), {'team_scores': 4, 'team_within_one': 3, 'team_rate': .75,
                                            'matches': 2, 'both_within_one': 1, 'match_rate': .5})

    def test_empty(self):
        self.assertIsNone(within_one([])['team_rate'])


if __name__ == '__main__':
    unittest.main()
