from unittest import TestCase
import numpy as np
from research_nhl_pairs import comparisons


class PairChecks(TestCase):
    def test_each_single_and_unordered_pair_once_with_equal_rate_weights(self):
        rates = {name: np.full((2, 2), value) for name, value in [('a', 1.), ('b', 3.), ('c', 5.)]}
        rows = list(comparisons(rates))
        self.assertEqual([names for names, _ in rows], [('a',), ('b',), ('c',), ('a', 'b'), ('a', 'c'), ('b', 'c')])
        for (_, values), expected in zip(rows, (1., 3., 5., 2., 3., 4.)):
            np.testing.assert_array_equal(values, np.full((2, 2), expected))
        self.assertEqual(rates['a'][0, 0], 1.)

    def test_triples_are_unique_and_use_three_equal_weights(self):
        rates = {name: np.full((2, 2), value) for name, value in [('a', 1.), ('b', 4.), ('c', 7.), ('d', 10.)]}
        rows = list(comparisons(rates, (3,)))
        self.assertEqual([names for names, _ in rows], [('a', 'b', 'c'), ('a', 'b', 'd'), ('a', 'c', 'd'), ('b', 'c', 'd')])
        for (_, values), expected in zip(rows, (4., 5., 6., 7.)):
            np.testing.assert_array_equal(values, np.full((2, 2), expected))
        self.assertEqual(len(list(comparisons({str(i): np.ones((1, 2)) for i in range(9)}, (3,)))), 84)
