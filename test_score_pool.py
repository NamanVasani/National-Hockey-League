"""Pooled score-model history: small tournaments borrow related competitions; nothing else changes."""
import unittest

from score_pool import POOLS, ScoreHistoryHub, pooled_history


class FakeHub:
    def __init__(self, data):
        self.data, self.calls = data, []

    def history(self, sport, competition):
        self.calls.append((sport, competition))
        return [dict(game) for game in self.data.get((sport, competition), [])]

    def board(self, sport, competition, day):
        return ['board', sport, competition, day], False


def game(game_id):
    return {'game_id': game_id}


class ScorePoolChecks(unittest.TestCase):
    def test_pooled_competition_merges_related_history_without_duplicates(self):
        hub = FakeHub({('football', 'uefa.nations'): [game(1), game(2)],
                       ('football', 'fifa.friendly'): [game(2), game(3)],
                       ('football', 'uefa.euroq'): [game(4)]})
        ids = [g['game_id'] for g in pooled_history(hub, 'football', 'uefa.nations')]
        self.assertEqual(ids[:2], [1, 2])  # own history first
        self.assertEqual(sorted(ids), [1, 2, 3, 4])

    def test_unpooled_competitions_and_nhl_are_unchanged(self):
        hub = FakeHub({('football', 'eng.1'): [game(1)], ('football', 'esp.1'): [game(2)]})
        self.assertEqual(pooled_history(hub, 'football', 'eng.1'), [game(1)])
        self.assertEqual(hub.calls, [('football', 'eng.1')])
        self.assertNotIn(('nhl', 'nhl'), POOLS)
        self.assertFalse(any(sport == 'nhl' for sport, _ in POOLS))

    def test_hub_view_delegates_everything_else(self):
        hub = FakeHub({})
        view = ScoreHistoryHub(hub)
        self.assertEqual(view.board('football', 'eng.1', '2026-11-19')[0], ['board', 'football', 'eng.1', '2026-11-19'])

    def test_every_pool_contains_its_own_competition(self):
        for (sport, competition), pool in POOLS.items():
            self.assertIn(competition, pool, (sport, competition))


if __name__ == '__main__':
    unittest.main()
