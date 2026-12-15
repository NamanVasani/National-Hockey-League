"""Daily self-learning: recent-games gate, learning history and release cleanup."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

import NHL
import app


def frame(n=400, seed=0):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=n)
    return pd.DataFrame({'game_id': range(n), 'season': [20252026] * 200 + [20262027] * (n - 200),
                         'date_time_GMT': pd.date_range('2025-10-01', periods=n, freq='D'),
                         'x': x, 'home_win': (x + rng.normal(scale=.8, size=n) > 0).astype(int)})


def test_recent_quality_scores_newest_games():
    good = {'model': LogisticRegression()}
    result = NHL.recent_quality(frame(), good, good, games=150)
    assert result['checked'] and result['accepted'] and result['games'] == 150
    assert result['measurements']['candidate']['accuracy'] > result['measurements']['always_home']['accuracy']


def test_recent_quality_rejects_worse_candidate():
    from sklearn.dummy import DummyClassifier
    result = NHL.recent_quality(frame(), {'model': DummyClassifier(strategy='uniform', random_state=0)},
                                {'model': LogisticRegression()})
    assert result['checked'] and not result['accepted']


def test_recent_quality_skips_early_season():
    result = NHL.recent_quality(frame(n=230), {'model': LogisticRegression()}, {'model': LogisticRegression()})
    assert not result['checked'] and result['accepted']


def test_learning_history_round_trip():
    tmp_path = Path(tempfile.mkdtemp())
    path = tmp_path / 'history.jsonl'
    quality = {'accepted': False, 'measurements': {'candidate': {'accuracy': .6}},
               'recent': {'checked': True, 'games': 150, 'measurements': {'candidate': {'accuracy': .55},
                          'incumbent': {'accuracy': .6}, 'always_home': {'accuracy': .52}}}}
    app.record_learning(quality, [1, 2, 3], 1000, '2026-12-14', path=path)
    with path.open('a') as handle:
        handle.write('not json\n')
    rows = app.learning_history(path=path)
    assert len(rows) == 1 and rows[0]['accepted'] is False and rows[0]['new_games'] == 3
    assert rows[0]['recent_accuracy'] == .55 and json.loads(path.read_text().splitlines()[0])['data_cutoff'] == '2026-12-14'


def test_prune_keeps_newest_and_active():
    tmp_path = Path(tempfile.mkdtemp())
    names = [f'202612{day:02d}T000000-abc' for day in range(1, 21)]
    for name in names:
        (tmp_path / name).mkdir()
    (tmp_path / 'rejected-20261201T000000-x').mkdir()
    removed = app.prune_releases(tmp_path, keep={tmp_path / names[0]}, limit=5)
    left = sorted(p.name for p in tmp_path.iterdir())
    assert names[0] in left and all(name in left for name in names[-5:])
    assert 'rejected-20261201T000000-x' in left and len(removed) == 14


class SelfLearning(unittest.TestCase):
    pass


for _name, _fn in list(globals().items()):
    if _name.startswith('test_') and callable(_fn):
        def _make(fn):
            def method(self):
                with patch.object(NHL, 'model_inputs', lambda data: (data, ['x'])):
                    fn()
            return method
        setattr(SelfLearning, _name, _make(_fn))


if __name__ == '__main__':
    unittest.main()
