"""Offline checks for the win-model study helpers (no data files needed)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent / 'research'))
import win_model_study as study  # noqa: E402


def test_paired_difference_and_interval():
    y = np.array([1, 0] * 200)
    perfect, coin = y.astype(float), np.full(len(y), 0.6)
    result = study.paired_difference(y, perfect, coin)
    assert result['difference'] == 0.5 and result['ci95'][0] > 0.4
    low, high = study.accuracy_interval(y, coin)
    assert low <= 0.5 <= high


def test_margin_elo_uses_only_prior_games():
    rows = []
    for gid, (season, hg, ag) in enumerate([(1, 5, 0), (1, 4, 1), (2, 0, 3)], start=1):
        rows += [{'game_id': gid, 'date_time_GMT': f'2020-01-0{gid}', 'season': season, 'HoA': 'home',
                  'team_id': 1, 'goals': hg, 'won': hg > ag},
                 {'game_id': gid, 'date_time_GMT': f'2020-01-0{gid}', 'season': season, 'HoA': 'away',
                  'team_id': 2, 'goals': ag, 'won': ag > hg}]
    pre = study.margin_elo(pd.DataFrame(rows))
    assert pre[1] == 0.0  # first game: no information yet
    assert 0 < pre[2] < pre[3] / study.SEASON_CARRY + 1e-9  # grows from game 1, regressed at new season


if __name__ == '__main__':
    test_paired_difference_and_interval()
    test_margin_elo_uses_only_prior_games()
    print('Win model study checks passed.')
