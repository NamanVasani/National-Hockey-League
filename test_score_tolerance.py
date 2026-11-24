import unittest
from score_tolerance import summarize


class ScoreTolerance(unittest.TestCase):
    def test_uses_saved_tolerance_and_skips_unscored(self):
        rows = [('{"score":[110,120],"tolerance":10,"unit":"points"}', '[95,125]'),
                ('{"score":[100,100],"tolerance":10,"unit":"points"}', '[105,90]'),
                ('{"score":[1,1],"tolerance":10}', '{"reason":"cancelled"}'),
                ('{"score":[1,1]}', '[1,1]')]
        r = summarize(rows)
        self.assertEqual((r['sides'], r['sides_within'], r['matches'], r['both_within']), (4, 3, 2, 1))
        self.assertEqual((r['tolerance'], r['unit']), (10, 'points'))

    def test_empty(self):
        self.assertIsNone(summarize([])['side_rate'])


if __name__ == '__main__':
    unittest.main()
